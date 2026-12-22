"""Task-level memory and conversational follow-up context manager.

Stores strictly non-sensitive execution state so follow-up queries like
"Modify the first order's quantity to 20" or "Now cancel that order" resolve
reliably against verified observed entities.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.safety_guard import redact_object
from models.execution_plan import ExecutionStep
from models.execution_result import (
    CartSummary,
    MarketQuote,
    OrderRecord,
    ProductListing,
    TradeRecord,
    ValidationCheck,
)
from models.intent import ExecutionIntent, PlatformType


_ORDINAL_MAP = {
    "first": 0,
    "1st": 0,
    "second": 1,
    "2nd": 1,
    "third": 2,
    "3rd": 2,
    "fourth": 3,
    "4th": 3,
    "last": -1,
}


class ContextManager:
    """Maintains verified task-level context across conversational turns."""

    def __init__(self, persist_dir: Path | None = None, session_id: str | None = None) -> None:
        self.session_id = session_id or datetime.now(timezone.utc).strftime("sess-%Y%m%d-%H%M%S")
        self.persist_dir = persist_dir
        self.original_query: str | None = None
        self.last_intent: ExecutionIntent | None = None
        self.active_platform: PlatformType | None = None
        self.current_url: str | None = None
        self.completed_steps: list[dict[str, Any]] = []
        self.observed_quotes: list[MarketQuote] = []
        self.observed_orders: list[OrderRecord] = []
        self.observed_trades: list[TradeRecord] = []
        self.observed_products: list[ProductListing] = []
        self.last_cart_summary: CartSummary | None = None
        self.generated_order_ids: list[str] = []
        self.last_referenced_order_id: str | None = None
        self.validation_results: list[ValidationCheck] = []
        self.failure_history: list[dict[str, Any]] = []
        self.pending_operation: dict[str, Any] | None = None
        self.task_history: list[dict[str, Any]] = []

    def reset(self) -> None:
        """Clear conversational execution context."""
        self.original_query = None
        self.last_intent = None
        self.active_platform = None
        self.current_url = None
        self.completed_steps.clear()
        self.observed_quotes.clear()
        self.observed_orders.clear()
        self.observed_trades.clear()
        self.observed_products.clear()
        self.last_cart_summary = None
        self.generated_order_ids.clear()
        self.last_referenced_order_id = None
        self.validation_results.clear()
        self.failure_history.clear()
        self.pending_operation = None
        self.task_history.clear()

    def begin_task(self, query: str, intent: ExecutionIntent | None = None) -> None:
        self.original_query = query
        if intent is not None:
            self.last_intent = intent
            self.active_platform = intent.platform
            if intent.target_url:
                self.current_url = intent.target_url

    def record_step(self, step: ExecutionStep) -> None:
        self.completed_steps.append(
            redact_object(
                {
                    "step_id": step.step_id,
                    "objective": step.objective,
                    "status": step.status.value,
                    "observed_outcome": step.observed_outcome,
                    "error_detail": step.error_detail,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
            )
        )

    def record_failure(self, step_id: str, action_signature: str, reason: str) -> None:
        self.failure_history.append(
            redact_object(
                {
                    "step_id": step_id,
                    "action_signature": action_signature,
                    "reason": reason,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
            )
        )

    def has_failed_before(self, action_signature: str) -> int:
        return sum(1 for item in self.failure_history if item.get("action_signature") == action_signature)

    def update_observations(
        self,
        *,
        url: str | None = None,
        quotes: list[MarketQuote] | None = None,
        orders: list[OrderRecord] | None = None,
        trades: list[TradeRecord] | None = None,
        products: list[ProductListing] | None = None,
        cart_summary: CartSummary | None = None,
        generated_order_ids: list[str] | None = None,
        validation_results: list[ValidationCheck] | None = None,
    ) -> None:
        if url:
            self.current_url = url
        if quotes is not None and quotes:
            self.observed_quotes = list(quotes)
        if orders is not None:
            self.observed_orders = list(orders)
        if trades is not None and trades:
            self.observed_trades = list(trades)
        if products is not None and products:
            self.observed_products = list(products)
        if cart_summary is not None:
            self.last_cart_summary = cart_summary
        if generated_order_ids:
            for oid in generated_order_ids:
                if oid and oid not in self.generated_order_ids:
                    self.generated_order_ids.append(oid)
            self.last_referenced_order_id = generated_order_ids[-1]
        if validation_results is not None:
            self.validation_results.extend(validation_results)

    def record_task_summary(self, task_id: str, query: str, status: str, summary: str, order_ids: list[str]) -> None:
        self.task_history.append(
            redact_object(
                {
                    "task_id": task_id,
                    "query": query,
                    "status": status,
                    "summary": summary,
                    "order_ids": list(order_ids),
                    "platform": self.active_platform.value if self.active_platform else None,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
            )
        )
        if order_ids:
            self.last_referenced_order_id = order_ids[-1]
        self.persist()

    def resolve_order_reference(
        self,
        reference_text: str | None,
        *,
        instrument_hint: str | None = None,
        side_hint: str | None = None,
    ) -> tuple[OrderRecord | None, str | None]:
        """Resolve conversational references ("first order", "that order", "T7-1003") deterministically.

        Returns `(order_record, ambiguity_reason)`. Never guesses silently.
        """
        if not reference_text and not instrument_hint and not side_hint:
            return None, "No order ID or reference supplied."

        ref = (reference_text or "").strip()
        ref_lower = ref.lower()

        # 1. Explicit order ID match (e.g., T7-1003, ORD-42)
        explicit_id = re.search(r"\b([A-Za-z]{2,6}-\d+)\b", ref)
        if explicit_id:
            target_id = explicit_id.group(1).upper()
            for o in self.observed_orders:
                if o.order_id.upper() == target_id:
                    self.last_referenced_order_id = o.order_id
                    return o, None
            # Even if not yet refreshed in observed_orders, return explicit error/not found if list is populated
            if self.observed_orders:
                return None, f"Order {target_id} was not found among observed open orders: {[o.order_id for o in self.observed_orders]}"
            return OrderRecord(order_id=target_id, contract=instrument_hint or "UNKNOWN", side=side_hint or "UNKNOWN"), None

        # 2. Pronominal reference to last referenced/modified/created order ("that order", "it", "same order")
        if any(phrase in ref_lower for phrase in ("that order", "this order", "same order", "it", "previous order", "the order")):
            if self.last_referenced_order_id:
                for o in self.observed_orders:
                    if o.order_id.upper() == self.last_referenced_order_id.upper():
                        return o, None
                return None, (
                    f"Previously referenced order {self.last_referenced_order_id} is no longer in the verified open orders list. "
                    "Please refresh open orders or specify the Order ID."
                )
            if len(self.observed_orders) == 1:
                self.last_referenced_order_id = self.observed_orders[0].order_id
                return self.observed_orders[0], None
            return None, (
                "Reference 'that order' is ambiguous because no single order is tracked in context. "
                "Please specify the exact Order ID."
            )

        # 3. Filter candidate pool by instrument / side hints
        pool = list(self.observed_orders)
        if instrument_hint:
            hint_l = instrument_hint.strip().lower()
            pool = [o for o in pool if hint_l in o.contract.lower()]
        if side_hint:
            side_l = side_hint.strip().lower()
            pool = [o for o in pool if o.side.lower() == side_l]

        if not pool:
            return None, "No matching observed open orders in context. Run a list orders query first or specify the Order ID."

        # 4. Ordinal match ("first", "2nd", "last")
        for word, idx in _ORDINAL_MAP.items():
            if re.search(rf"\b{re.escape(word)}\b", ref_lower):
                try:
                    chosen = pool[idx]
                    self.last_referenced_order_id = chosen.order_id
                    return chosen, None
                except IndexError:
                    return None, f"Requested {word} order, but only {len(pool)} matching order(s) exist."

        if len(pool) == 1:
            self.last_referenced_order_id = pool[0].order_id
            return pool[0], None

        ids = ", ".join(f"{o.order_id} ({o.side} {o.qty} {o.contract})" for o in pool[:6])
        return None, f"Multiple matching orders found ({ids}). Please clarify which Order ID you mean."

    def build_prompt_summary(self) -> str:
        """Render a concise, secret-free summary of verified context for intent parsing/planning."""
        parts: list[str] = []
        if self.active_platform:
            parts.append(f"Active platform: {self.active_platform.value}")
        if self.current_url:
            parts.append(f"Current URL: {self.current_url}")
        if self.last_referenced_order_id:
            parts.append(f"Last referenced order ID: {self.last_referenced_order_id}")
        if self.generated_order_ids:
            parts.append(f"Generated order IDs this session: {self.generated_order_ids[-5:]}")
        if self.observed_orders:
            order_lines = [
                f"{idx + 1}. {o.order_id} {o.side} {o.qty} {o.contract} @ {o.price} (acct={o.account}, status={o.status.value})"
                for idx, o in enumerate(self.observed_orders[:10])
            ]
            parts.append("Observed open orders:\n" + "\n".join(order_lines))
        if self.observed_quotes:
            quote_lines = [
                f"- {q.contract}: bid={q.bid}, ask={q.ask}, ltp={q.ltp}"
                for q in self.observed_quotes[:8]
            ]
            parts.append("Observed market quotes:\n" + "\n".join(quote_lines))
        if self.pending_operation:
            parts.append(f"Pending operation: {json.dumps(redact_object(self.pending_operation))}")
        return "\n".join(parts) if parts else "No prior session context."

    def persist(self) -> Path | None:
        """Persist non-sensitive context snapshot to disk."""
        if not self.persist_dir:
            return None
        self.persist_dir.mkdir(parents=True, exist_ok=True)
        path = self.persist_dir / f"{self.session_id}.json"
        payload = redact_object(
            {
                "session_id": self.session_id,
                "active_platform": self.active_platform.value if self.active_platform else None,
                "current_url": self.current_url,
                "generated_order_ids": self.generated_order_ids,
                "last_referenced_order_id": self.last_referenced_order_id,
                "observed_orders": [o.model_dump(mode="json") for o in self.observed_orders],
                "observed_quotes": [q.model_dump(mode="json") for q in self.observed_quotes],
                "observed_trades": [t.model_dump(mode="json") for t in self.observed_trades],
                "completed_steps": self.completed_steps[-30:],
                "failure_history": self.failure_history[-20:],
                "task_history": self.task_history[-30:],
            }
        )
        path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
        return path
