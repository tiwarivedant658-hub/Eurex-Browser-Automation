"""Deterministic evidence-based verification utilities.

Never relies solely on an LLM's self-reported success claim. Validates actual
observed DOM records, order lifecycle transitions, downloaded CSV contents,
cart arithmetic, and CDP console/JS/network errors.
"""

from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Any

from models.execution_result import (
    BrowserTelemetry,
    CartSummary,
    DownloadVerification,
    OrderRecord,
    TradeRecord,
    ValidationCheck,
)
from models.intent import OrderState

_ORDER_ID_RE = re.compile(r"\b(T7-\d+|ORD-\d+)\b", re.IGNORECASE)
_TRADE_ID_RE = re.compile(r"\b(TRD-\d+)\b", re.IGNORECASE)


def parse_order_state(raw_status: str | None) -> OrderState:
    """Map raw status text to explicit lifecycle OrderState (accepted != filled)."""
    if not raw_status:
        return OrderState.UNKNOWN
    s = raw_status.strip().lower()
    if "partial" in s:
        return OrderState.PARTIALLY_FILLED
    if "filled" in s or "executed" in s or "traded" in s:
        return OrderState.FILLED
    if "cancel" in s:
        return OrderState.CANCELLED
    if "reject" in s:
        return OrderState.REJECTED
    if "expire" in s:
        return OrderState.EXPIRED
    if "open" in s or "working" in s or "active" in s:
        return OrderState.OPEN
    if "accept" in s:
        return OrderState.ACCEPTED
    if "submit" in s:
        return OrderState.SUBMITTED
    return OrderState.UNKNOWN


def extract_order_ids_from_text(text: str | None) -> list[str]:
    """Dynamically extract order IDs from observed status text (never hardcoded)."""
    if not text:
        return []
    return list(dict.fromkeys(m.upper() for m in _ORDER_ID_RE.findall(text)))


def extract_trade_ids_from_text(text: str | None) -> list[str]:
    """Dynamically extract trade IDs from observed status text."""
    if not text:
        return []
    return list(dict.fromkeys(m.upper() for m in _TRADE_ID_RE.findall(text)))


def verify_csv_download(
    path: str | Path,
    *,
    expected_headers: list[str] | None = None,
    min_rows: int = 0,
    expected_min_rows: int | None = None,
) -> DownloadVerification:
    """Verify a downloaded CSV file on disk, parse headers & rows, and return evidence."""
    p = Path(path)
    if not p.exists() or not p.is_file():
        return DownloadVerification(
            filename=p.name,
            path=str(p),
            exists=False,
            valid=False,
            error=f"File does not exist: {p}",
        )
    size = p.stat().st_size
    if size == 0:
        return DownloadVerification(
            filename=p.name,
            path=str(p),
            exists=True,
            size_bytes=0,
            valid=False,
            error="Downloaded file is empty (0 bytes).",
        )
    try:
        with p.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            headers = list(reader.fieldnames or [])
            rows = [dict(r) for r in reader]
    except Exception as exc:
        return DownloadVerification(
            filename=p.name,
            path=str(p),
            exists=True,
            size_bytes=size,
            valid=False,
            error=f"Failed to parse CSV: {exc}",
        )

    effective_min = expected_min_rows if expected_min_rows is not None else min_rows
    missing_headers = [
        h for h in (expected_headers or []) if h.lower() not in {x.lower() for x in headers}
    ]
    valid = bool(headers) and not missing_headers and len(rows) >= effective_min
    err = None
    if not headers:
        err = "CSV has no header row."
    elif missing_headers:
        err = f"Missing expected CSV column(s): {missing_headers}. Found: {headers}"
    elif len(rows) < effective_min:
        err = f"CSV has {len(rows)} row(s), fewer than expected minimum {effective_min}."

    return DownloadVerification(
        filename=p.name,
        path=str(p),
        exists=True,
        size_bytes=size,
        headers=headers,
        row_count=len(rows),
        sample_rows=rows[:5],
        valid=valid,
        error=err,
    )


class Verifier:
    """Deterministic post-action verifier for trading, e-commerce, and browser health."""

    @staticmethod
    def verify_order_submission(
        *,
        status_banner: str | None,
        orders: list[OrderRecord],
        trades: list[TradeRecord],
        expected_contract: str | None = None,
        expected_side: str | None = None,
        expected_qty: int | None = None,
        expected_price: float | None = None,
        prior_order_ids: set[str] | None = None,
    ) -> tuple[list[ValidationCheck], list[str], list[str], OrderState]:
        """Verify order submission outcome using actual observed DOM evidence."""
        checks: list[ValidationCheck] = []
        prior = {o.upper() for o in (prior_order_ids or set())}
        banner = (status_banner or "").strip()

        banner_order_ids = extract_order_ids_from_text(banner)
        banner_trade_ids = extract_trade_ids_from_text(banner)
        new_orders = [o for o in orders if o.order_id.upper() not in prior]

        # Check explicit rejection / validation error first
        if any(kw in banner.lower() for kw in ("error", "rejected", "invalid", "expired", "mandatory", "blocked")):
            state = OrderState.EXPIRED if "expired" in banner.lower() else OrderState.REJECTED
            checks.append(
                ValidationCheck(
                    name="submission_not_rejected",
                    passed=False,
                    detail=f"Submission rejected/blocked: {banner}",
                    observed_value=banner,
                )
            )
            return checks, banner_order_ids, banner_trade_ids, state

        # Case A: Immediately crossed / filled trade
        if banner_trade_ids and not banner_order_ids:
            tid = banner_trade_ids[0]
            matched_trade = next((t for t in trades if t.trade_id.upper() == tid), None)
            checks.append(
                ValidationCheck(
                    name="trade_execution_observed",
                    passed=matched_trade is not None,
                    detail=(
                        f"Executed trade {tid} confirmed in Executed Trades blotter."
                        if matched_trade
                        else f"Trade {tid} referenced in banner, not yet confirmed in Executed Trades list."
                    ),
                    observed_value=tid,
                )
            )
            return checks, [], banner_trade_ids, OrderState.FILLED

        # Case B: Resting order accepted / open
        discovered_ids = list(dict.fromkeys(banner_order_ids + [o.order_id.upper() for o in new_orders]))
        if not discovered_ids:
            checks.append(
                ValidationCheck(
                    name="dynamic_order_id_captured",
                    passed=False,
                    detail="No generated Order ID or Trade ID observed in status banner or Open Orders blotter.",
                    observed_value=banner or "<empty>",
                )
            )
            return checks, [], [], OrderState.UNKNOWN

        oid = discovered_ids[0]
        matched_order = next((o for o in orders if o.order_id.upper() == oid), None)
        checks.append(
            ValidationCheck(
                name="dynamic_order_id_captured",
                passed=True,
                detail=f"Dynamically captured Order ID {oid} from live DOM.",
                observed_value=oid,
            )
        )
        checks.append(
            ValidationCheck(
                name="order_visible_in_blotter",
                passed=matched_order is not None,
                detail=(
                    f"Order {oid} verified in Open Orders blotter (state={matched_order.status.value})."
                    if matched_order
                    else f"Order {oid} seen in status banner but NOT found in Open Orders blotter."
                ),
                observed_value=matched_order.status.value if matched_order else None,
                expected_value="open",
            )
        )
        if matched_order is not None:
            if expected_contract:
                ok = expected_contract.lower() in matched_order.contract.lower()
                checks.append(
                    ValidationCheck(
                        name="order_contract_match",
                        passed=ok,
                        detail=f"Contract observed={matched_order.contract!r}, expected={expected_contract!r}.",
                        observed_value=matched_order.contract,
                        expected_value=expected_contract,
                    )
                )
            if expected_side:
                ok = matched_order.side.lower() == expected_side.lower()
                checks.append(
                    ValidationCheck(
                        name="order_side_match",
                        passed=ok,
                        detail=f"Side observed={matched_order.side!r}, expected={expected_side!r}.",
                        observed_value=matched_order.side,
                        expected_value=expected_side,
                    )
                )
            if expected_qty is not None:
                ok = matched_order.qty == expected_qty
                checks.append(
                    ValidationCheck(
                        name="order_qty_match",
                        passed=ok,
                        detail=f"Qty observed={matched_order.qty}, expected={expected_qty}.",
                        observed_value=matched_order.qty,
                        expected_value=expected_qty,
                    )
                )
            if expected_price is not None and matched_order.price is not None:
                ok = abs(matched_order.price - expected_price) <= 1e-6
                checks.append(
                    ValidationCheck(
                        name="order_price_match",
                        passed=ok,
                        detail=f"Price observed={matched_order.price}, expected={expected_price}.",
                        observed_value=matched_order.price,
                        expected_value=expected_price,
                    )
                )
            return checks, discovered_ids, banner_trade_ids, matched_order.status
        return checks, discovered_ids, banner_trade_ids, OrderState.ACCEPTED

    @staticmethod
    def verify_order_modification(
        *,
        order_id: str,
        orders: list[OrderRecord],
        expected_qty: int | None = None,
        expected_price: float | None = None,
    ) -> list[ValidationCheck]:
        checks: list[ValidationCheck] = []
        matched = next((o for o in orders if o.order_id.upper() == order_id.upper()), None)
        checks.append(
            ValidationCheck(
                name="modified_order_exists",
                passed=matched is not None,
                detail=(
                    f"Order {order_id} present in Open Orders."
                    if matched
                    else f"Order {order_id} not found in Open Orders after modification."
                ),
                observed_value=order_id if matched else None,
            )
        )
        if matched is None:
            return checks
        if expected_qty is not None:
            checks.append(
                ValidationCheck(
                    name="modified_qty_verified",
                    passed=matched.qty == expected_qty,
                    detail=f"Order {order_id} TotQty observed={matched.qty}, expected={expected_qty}.",
                    observed_value=matched.qty,
                    expected_value=expected_qty,
                )
            )
        if expected_price is not None:
            ok = matched.price is not None and abs(matched.price - expected_price) <= 1e-6
            checks.append(
                ValidationCheck(
                    name="modified_price_verified",
                    passed=ok,
                    detail=f"Order {order_id} Price observed={matched.price}, expected={expected_price}.",
                    observed_value=matched.price,
                    expected_value=expected_price,
                )
            )
        return checks

    @staticmethod
    def verify_order_cancellation(
        *,
        target_order_ids: list[str],
        remaining_orders: list[OrderRecord],
    ) -> list[ValidationCheck]:
        still_open = [
            o.order_id
            for o in remaining_orders
            if o.order_id.upper() in {tid.upper() for tid in target_order_ids}
            and o.status not in {OrderState.CANCELLED, OrderState.REJECTED, OrderState.FILLED}
        ]
        return [
            ValidationCheck(
                name="cancelled_orders_absent",
                passed=len(still_open) == 0,
                detail=(
                    f"Verified {len(target_order_ids)} order(s) cancelled and removed from active Open Orders."
                    if not still_open
                    else f"Orders still open after cancel attempt: {still_open}"
                ),
                observed_value=still_open,
                expected_value=[],
            )
        ]

    @staticmethod
    def verify_cart_arithmetic(cart: CartSummary | None) -> list[ValidationCheck]:
        if cart is None:
            return [ValidationCheck(name="cart_observed", passed=False, detail="No cart summary observed.")]
        checks: list[ValidationCheck] = [
            ValidationCheck(
                name="cart_has_items",
                passed=bool(cart.items),
                detail=f"Observed {len(cart.items)} item(s) in cart.",
                observed_value=len(cart.items),
            )
        ]
        if cart.subtotal is not None and cart.total_cost is not None:
            expected = round(cart.subtotal + (cart.shipping or 0.0) + (cart.tax or 0.0), 2)
            checks.append(
                ValidationCheck(
                    name="cart_total_verified",
                    passed=abs(expected - round(cart.total_cost, 2)) <= 0.05,
                    detail=f"Observed total={cart.total_cost:.2f}, expected={expected:.2f}.",
                    observed_value=cart.total_cost,
                    expected_value=expected,
                )
            )
        return checks

    @staticmethod
    def verify_telemetry(telemetry: BrowserTelemetry, *, allow_favicon_404: bool = False) -> ValidationCheck:
        http_errors = [
            e
            for e in telemetry.http_error_responses
            if not (allow_favicon_404 and "favicon.ico" in e.lower() and "404" in e)
        ]
        issues = telemetry.console_errors + telemetry.js_exceptions + telemetry.failed_network_requests + http_errors
        return ValidationCheck(
            name="browser_telemetry_clean",
            passed=len(issues) == 0,
            detail="Zero console, JS exception, or network errors observed." if not issues else f"Observed {len(issues)} issue(s): {issues[:5]}",
            observed_value=issues,
            expected_value=[],
        )

    @staticmethod
    def summarize_evidence(checks: list[ValidationCheck], telemetry_check: ValidationCheck | None = None) -> tuple[bool, dict[str, Any]]:
        all_checks = list(checks) + ([telemetry_check] if telemetry_check else [])
        passed = sum(1 for c in all_checks if c.passed)
        failed = [c.name for c in all_checks if not c.passed]
        # Hard failure if any domain validation fails (even if LLM judge says true)
        domain_ok = all(c.passed for c in checks) if checks else True
        return domain_ok, {
            "total_checks": len(all_checks),
            "passed_checks": passed,
            "failed_checks": failed,
        }
