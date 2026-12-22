"""Trading commit-boundary and order lifecycle custom actions for Browser Use."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from browser_use import ActionResult, Tools
from pydantic import BaseModel, Field

from config import ExecutionMode
from core.context_manager import ContextManager
from core.safety_guard import (
    ConfirmationRequiredError,
    DuplicateTransactionError,
    SafetyGuard,
    SafetyViolation,
)
from core.verifier import Verifier, extract_order_ids_from_text, extract_trade_ids_from_text, parse_order_state
from models.execution_result import OrderRecord, TradeRecord


class AuthorizeOrderInput(BaseModel):
    action_type: str = Field(description="place_order | modify_order | cancel_order | cancel_all_orders")
    target_url: str = Field(description="Current browser URL")
    contract: str | None = None
    side: str | None = None
    order_type: str | None = None
    validity: str = "GFD"
    price: float | None = None
    quantity: int | None = None
    account: str | None = None
    client_id: str | None = None
    order_id: str | None = None
    new_quantity: int | None = None
    new_price: float | None = None
    environment_banner_text: str | None = None
    summary_for_user: str = Field(description="Human-readable summary shown if confirmation is required")


class CaptureOrderIdInput(BaseModel):
    status_banner_text: str = Field(description="Exact observed text from the status banner")
    observed_orders: list[dict[str, Any]] = Field(default_factory=list)
    observed_trades: list[dict[str, Any]] = Field(default_factory=list)
    idempotency_key: str | None = None


class VerifyOrderStatusInput(BaseModel):
    order_id: str
    observed_orders: list[dict[str, Any]] = Field(default_factory=list)
    observed_trades: list[dict[str, Any]] = Field(default_factory=list)
    expected_state: str = Field(default="open", description="open | filled | cancelled | rejected | modified")
    expected_qty: int | None = None
    expected_price: float | None = None


class ReconcileTransactionInput(BaseModel):
    idempotency_key: str
    observed_orders: list[dict[str, Any]] = Field(default_factory=list)
    observed_trades: list[dict[str, Any]] = Field(default_factory=list)
    contract: str | None = None
    side: str | None = None
    quantity: int | None = None
    price: float | None = None


def register_trading_tools(
    tools: Tools,
    *,
    safety_guard: SafetyGuard,
    context: ContextManager,
    mode: ExecutionMode,
    task_nonce: str,
    confirm_cb: Callable[[str], bool] | None = None,
) -> None:
    """Register trading commit-gate, ID capture, verification, and reconciliation tools."""

    @tools.action(
        "MANDATORY before clicking Submit/Modify/Cancel on T7: checks execution mode, allowlist, limits, duplicate journal, and LIVE user confirmation.",
        param_model=AuthorizeOrderInput,
    )
    def authorize_order_submission(params: AuthorizeOrderInput) -> ActionResult:
        payload = {
            "contract": params.contract,
            "side": params.side,
            "order_type": params.order_type,
            "validity": params.validity,
            "price": params.price,
            "quantity": params.quantity,
            "account": params.account,
            "client_id": params.client_id,
            "order_id": params.order_id,
            "new_quantity": params.new_quantity,
            "new_price": params.new_price,
            "task_nonce": task_nonce,
        }
        user_confirmed = False
        if mode == ExecutionMode.LIVE and confirm_cb is not None:
            user_confirmed = bool(confirm_cb(params.summary_for_user))

        try:
            token = safety_guard.issue_commit_token(
                action_type=params.action_type,
                payload=payload,
                mode=mode,
                target_url=params.target_url,
                user_confirmed=user_confirmed,
                is_real_money=(mode == ExecutionMode.LIVE),
                environment_banner_text=params.environment_banner_text,
            )
            idem_key = safety_guard.compute_idempotency_key(params.action_type, payload)
            safety_guard.reserve_transaction(idem_key, params.action_type, payload)
            safety_guard.consume_commit_token(token.token, params.action_type, payload)
            context.pending_operation = {
                "idempotency_key": idem_key,
                "action_type": params.action_type,
                "contract": params.contract,
                "order_id": params.order_id,
            }
            return ActionResult(
                extracted_content=json.dumps(
                    {
                        "authorized": True,
                        "mode": mode.value,
                        "idempotency_key": idem_key,
                        "instruction": "Authorized for ONE single submission. Capture resulting Order/Trade ID immediately and never retry blindly on timeout.",
                    }
                )
            )
        except (ConfirmationRequiredError, DuplicateTransactionError, SafetyViolation) as exc:
            return ActionResult(
                extracted_content=json.dumps({"authorized": False, "reason": str(exc), "mode": mode.value}),
                error=str(exc),
            )

    @tools.action(
        "Dynamically extract actual generated Order ID or Trade ID from observed status text and blotter rows.",
        param_model=CaptureOrderIdInput,
    )
    def capture_order_id(params: CaptureOrderIdInput) -> ActionResult:
        oids = extract_order_ids_from_text(params.status_banner_text)
        tids = extract_trade_ids_from_text(params.status_banner_text)
        state = parse_order_state(params.status_banner_text)
        if not oids:
            for row in params.observed_orders:
                rid = str(row.get("order_id") or row.get("id") or "").strip().upper()
                if rid and rid not in context.generated_order_ids:
                    if rid not in {o.order_id.upper() for o in context.observed_orders}:
                        oids.append(rid)
        if oids:
            context.update_observations(generated_order_ids=oids)
        if params.idempotency_key:
            ref = oids[0] if oids else (tids[0] if tids else None)
            tx_status = "filled" if tids and not oids else ("submitted" if oids else "rejected")
            safety_guard.mark_transaction_status(
                params.idempotency_key,
                status=tx_status,
                transaction_ref=ref,
                note=params.status_banner_text[:200],
            )
            context.pending_operation = None
        return ActionResult(
            extracted_content=json.dumps(
                {
                    "order_ids": oids,
                    "trade_ids": tids,
                    "observed_state": state.value,
                }
            )
        )

    @tools.action(
        "Verify an order's observed lifecycle state (open/filled/cancelled/rejected) and qty/price in the live blotter.",
        param_model=VerifyOrderStatusInput,
    )
    def verify_order_status(params: VerifyOrderStatusInput) -> ActionResult:
        orders = [
            OrderRecord(
                order_id=str(o.get("order_id") or o.get("id") or ""),
                contract=str(o.get("contract") or ""),
                side=str(o.get("side") or ""),
                price=float(o["price"]) if o.get("price") not in (None, "", "MKT") else None,
                qty=int(o["qty"]) if o.get("qty") not in (None, "") else None,
                status=parse_order_state(str(o.get("status") or "Open")),
                raw_status=str(o.get("status") or ""),
            )
            for o in params.observed_orders
            if o.get("order_id") or o.get("id")
        ]
        exp = params.expected_state.strip().lower()
        if exp == "cancelled":
            checks = Verifier.verify_order_cancellation(
                target_order_ids=[params.order_id], remaining_orders=orders
            )
        elif exp == "modified":
            checks = Verifier.verify_order_modification(
                order_id=params.order_id,
                orders=orders,
                expected_qty=params.expected_qty,
                expected_price=params.expected_price,
            )
        else:
            trades = [
                TradeRecord(
                    trade_id=str(t.get("trade_id") or t.get("id") or ""),
                    contract=str(t.get("contract") or ""),
                    side=str(t.get("side") or ""),
                    exec_price=float(t["price"]) if t.get("price") not in (None, "") else None,
                    exec_qty=int(t["qty"]) if t.get("qty") not in (None, "") else None,
                )
                for t in params.observed_trades
                if t.get("trade_id") or t.get("id")
            ]
            match_o = next((o for o in orders if o.order_id.upper() == params.order_id.upper()), None)
            match_t = next((t for t in trades if t.trade_id.upper() == params.order_id.upper()), None)
            passed = (match_o is not None and match_o.status.value == exp) or (exp == "filled" and match_t is not None)
            from models.execution_result import ValidationCheck

            checks = [
                ValidationCheck(
                    name="order_status_verified",
                    passed=passed,
                    detail=f"Order {params.order_id} observed={(match_o.status.value if match_o else ('filled' if match_t else 'not_found'))}, expected={exp}.",
                )
            ]
        all_ok = all(c.passed for c in checks)
        payload = {"verified": all_ok, "checks": [c.model_dump(mode="json") for c in checks]}
        return ActionResult(
            extracted_content=json.dumps(payload),
            error=None if all_ok else "; ".join(c.detail for c in checks if not c.passed),
        )

    @tools.action(
        "Reconcile a timed-out/uncertain transaction against actual Open Orders and Executed Trades before any retry.",
        param_model=ReconcileTransactionInput,
    )
    def reconcile_transaction_state(params: ReconcileTransactionInput) -> ActionResult:
        found_order = None
        for row in params.observed_orders:
            c_ok = not params.contract or params.contract.lower() in str(row.get("contract") or "").lower()
            s_ok = not params.side or params.side.lower() == str(row.get("side") or "").lower()
            q_ok = params.quantity is None or row.get("qty") == params.quantity
            p_ok = params.price is None or (
                row.get("price") is not None and abs(float(row["price"]) - params.price) <= 1e-6
            )
            if c_ok and s_ok and q_ok and p_ok:
                found_order = row
                break
        found_trade = None
        if not found_order:
            for row in params.observed_trades:
                c_ok = not params.contract or params.contract.lower() in str(row.get("contract") or "").lower()
                s_ok = not params.side or params.side.lower() == str(row.get("side") or "").lower()
                q_ok = params.quantity is None or row.get("qty") == params.quantity
                if c_ok and s_ok and q_ok:
                    found_trade = row
                    break
        if found_order:
            ref = str(found_order.get("order_id") or found_order.get("id") or "")
            safety_guard.mark_transaction_status(params.idempotency_key, "open", transaction_ref=ref, note="Reconciled in Open Orders")
            return ActionResult(extracted_content=json.dumps({"reconciled": True, "already_exists": True, "order": found_order}))
        if found_trade:
            ref = str(found_trade.get("trade_id") or found_trade.get("id") or "")
            safety_guard.mark_transaction_status(params.idempotency_key, "filled", transaction_ref=ref, note="Reconciled in Executed Trades")
            return ActionResult(extracted_content=json.dumps({"reconciled": True, "already_exists": True, "trade": found_trade}))
        safety_guard.mark_transaction_status(params.idempotency_key, "reconciled_absent", note="Confirmed absent in orders and trades")
        return ActionResult(extracted_content=json.dumps({"reconciled": True, "already_exists": False}))
