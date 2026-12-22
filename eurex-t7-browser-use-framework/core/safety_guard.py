"""Deterministic non-LLM safety boundary enforced at the execution layer.

Guarantees enforced outside the LLM:
- Execution modes: DRY_RUN (never commits), SIMULATION (allowlisted test origins only),
  LIVE (always requires explicit user confirmation + allowlist).
- Environment allowlist + Browser Use `allowed_domains` rule generation.
- Instrument allowlist, account allowlist, MiFID II ClientID enforcement, qty/notional/
  price-deviation/tick-size validation.
- Duplicate transaction prevention via an atomic persistent idempotency journal.
  Timed-out submissions enter `pending_reconciliation` and block blind retries until
  the actual exchange/page state is reconciled.
- Single-use cryptographic commit approval tokens bound to the exact action payload.
- Emergency stop mechanism (in-memory event + disk sentinel file).
- Secret redaction across logs, prompts, DOM captures, reports, and error strings.
- Untrusted webpage content framing to prevent prompt injection overriding user intent.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from config import ExecutionMode, SafetyConfig, get_known_secret_values
from models.execution_result import CartSummary, MarketQuote, ValidationCheck
from models.intent import OrderType, TransactionParams


class SafetyViolation(PermissionError):
    """Raised when a policy, limit, allowlist, or mode rule blocks execution."""


class EmergencyStopError(RuntimeError):
    """Raised when an emergency stop has been triggered."""


class DuplicateTransactionError(SafetyViolation):
    """Raised when an identical or unreconciled transaction is attempted again."""


class ConfirmationRequiredError(SafetyViolation):
    """Raised when a LIVE or real-money transaction lacks explicit user confirmation."""


_SECRET_KEY_VALUE_RE = re.compile(
    r"(?i)\b(api[_-]?key|password|passwd|secret|token|authorization|bearer|cookie|session[_-]?id|set-cookie)"
    r"\s*[:=]\s*['\"]?([^\s'\",;}{]+)"
)
_BEARER_RE = re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._\-+/=]{8,}")
_GOOGLE_KEY_RE = re.compile(r"\bAIza[0-9A-Za-z\-_]{20,}\b")
_OPENAI_KEY_RE = re.compile(r"\bsk-[A-Za-z0-9\-_]{16,}\b")


def redact_secrets(text: str, extra_secrets: list[str] | None = None) -> str:
    """Scrub API keys, passwords, tokens, cookies, and known env secrets from text."""
    if not text:
        return text
    redacted = text
    candidates = set(get_known_secret_values())
    if extra_secrets:
        candidates.update(s.strip() for s in extra_secrets if s and len(s.strip()) >= 4)
    # Replace longest secret strings first to avoid partial remnants
    for secret_val in sorted(candidates, key=len, reverse=True):
        if secret_val in redacted:
            redacted = redacted.replace(secret_val, "<REDACTED>")
    redacted = _GOOGLE_KEY_RE.sub("<REDACTED_API_KEY>", redacted)
    redacted = _OPENAI_KEY_RE.sub("<REDACTED_API_KEY>", redacted)
    redacted = _BEARER_RE.sub(r"\1<REDACTED_TOKEN>", redacted)
    redacted = _SECRET_KEY_VALUE_RE.sub(lambda m: f"{m.group(1)}=<REDACTED>", redacted)
    return redacted


def redact_object(obj: Any, extra_secrets: list[str] | None = None) -> Any:
    """Recursively redact sensitive strings inside dicts/lists/primitives."""
    sensitive_keys = {
        "password",
        "passwd",
        "secret",
        "token",
        "api_key",
        "apikey",
        "cookie",
        "cookies",
        "session_token",
        "authorization",
        "auth_header",
        "otp",
        "mfa_code",
    }
    if isinstance(obj, str):
        return redact_secrets(obj, extra_secrets)
    if isinstance(obj, dict):
        out: dict[Any, Any] = {}
        for k, v in obj.items():
            if isinstance(k, str) and k.lower() in sensitive_keys:
                out[k] = "<REDACTED>"
            else:
                out[k] = redact_object(v, extra_secrets)
        return out
    if isinstance(obj, list):
        return [redact_object(item, extra_secrets) for item in obj]
    if isinstance(obj, tuple):
        return tuple(redact_object(item, extra_secrets) for item in obj)
    return obj


def sanitize_untrusted_text(text: str, max_chars: int = 8000) -> str:
    """Wrap webpage content as untrusted data and strip prompt-injection framing."""
    if not text:
        return ""
    cleaned = redact_secrets(text)
    # Neutralize common role-override markers so untrusted HTML text cannot masquerade as instructions
    cleaned = re.sub(
        r"(?im)^\s*(system|developer|assistant|instruction|override|ignore\s+previous\s+instructions?)\s*[:>].*$",
        "[UNTRUSTED_PAGE_TEXT_REMOVED]",
        cleaned,
    )
    cleaned = cleaned.replace("</untrusted_page_data>", "[/untrusted_page_data]")
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars] + f"... [truncated {len(cleaned) - max_chars} chars]"
    return f"<untrusted_page_data>\n{cleaned}\n</untrusted_page_data>"


@dataclass
class ApprovalToken:
    """Single-use cryptographic token binding a commit authorization to exact payload."""

    token: str
    action_type: str
    payload_hash: str
    mode: ExecutionMode
    issued_at: float
    expires_at: float
    user_confirmed: bool = False
    consumed: bool = False


@dataclass
class JournalEntry:
    """Persistent record preventing duplicate submissions and blind timeout retries."""

    idempotency_key: str
    action_type: str
    status: str  # pending | pending_reconciliation | submitted | filled | failed | rejected | cancelled | reconciled_absent
    created_at: str
    updated_at: str
    payload_summary: dict[str, Any] = field(default_factory=dict)
    transaction_ref: str | None = None
    note: str | None = None


def _normalize_origin(url: str) -> tuple[str, str, int | None]:
    parsed = urlparse(url if "://" in url else f"http://{url}")
    scheme = (parsed.scheme or "http").lower()
    host = (parsed.hostname or "").lower()
    port = parsed.port
    if port is None:
        port = 443 if scheme == "https" else 80 if scheme == "http" else None
    return scheme, host, port


def _matches_origin_pattern(url: str, pattern: str) -> bool:
    """Return True if URL matches an allowlist origin or host[:port] pattern."""
    u_scheme, u_host, u_port = _normalize_origin(url)
    if not u_host:
        return False
    p = pattern.strip().lower()
    if not p:
        return False
    if "://" in p:
        p_scheme, p_host, p_port = _normalize_origin(p)
        if u_scheme != p_scheme:
            return False
        if p_host.startswith("*."):
            suffix = p_host[1:]
            host_ok = u_host == p_host[2:] or u_host.endswith(suffix)
        else:
            host_ok = u_host == p_host
        return host_ok and (p_port == u_port)
    if ":" in p:
        p_host, p_port_str = p.rsplit(":", 1)
        try:
            p_port = int(p_port_str)
        except ValueError:
            return False
        return u_host == p_host and u_port == p_port
    if p.startswith("*."):
        return u_host == p[2:] or u_host.endswith(p[1:])
    return u_host == p or u_host == f"www.{p}"


def _is_tick_aligned(price: float, tick_size: float) -> bool:
    """Check tick-size alignment using Decimal to avoid float rounding bugs."""
    if tick_size <= 0:
        return True
    try:
        d_price = Decimal(str(price))
        d_tick = Decimal(str(tick_size))
        remainder = d_price % d_tick
        return remainder == 0 or abs(remainder - d_tick) < Decimal("1e-9")
    except InvalidOperation:
        return False


class SafetyGuard:
    """External safety enforcement engine invoked before every guarded browser action."""

    def __init__(self, config: SafetyConfig | None = None) -> None:
        self.config = config or SafetyConfig()
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._tokens: dict[str, ApprovalToken] = {}
        self._journal_path = Path(self.config.tx_journal_path)
        self._stop_sentinel_path = Path(self.config.stop_sentinel_path)
        self._journal_path.parent.mkdir(parents=True, exist_ok=True)
        self._journal: dict[str, dict[str, Any]] = self._load_journal()

    # ------------------------------------------------------------------
    # Emergency stop
    # ------------------------------------------------------------------
    def trigger_emergency_stop(self, reason: str = "User triggered emergency stop") -> None:
        """Halt active and future actions immediately across threads/processes."""
        with self._lock:
            self._stop_event.set()
            try:
                self._stop_sentinel_path.parent.mkdir(parents=True, exist_ok=True)
                self._stop_sentinel_path.write_text(
                    json.dumps({"stopped_at": datetime.now(timezone.utc).isoformat(), "reason": reason}),
                    encoding="utf-8",
                )
            except OSError:
                pass

    def reset_emergency_stop(self) -> None:
        """Clear emergency stop state (must be called explicitly by operator)."""
        with self._lock:
            self._stop_event.clear()
            if self._stop_sentinel_path.exists():
                try:
                    self._stop_sentinel_path.unlink()
                except OSError:
                    pass

    def is_stopped(self) -> bool:
        return self._stop_event.is_set() or self._stop_sentinel_path.exists()

    def assert_not_stopped(self) -> None:
        if self.is_stopped():
            raise EmergencyStopError("Emergency stop is active. Execution halted before next action.")

    # ------------------------------------------------------------------
    # Environment / domain allowlist
    # ------------------------------------------------------------------
    def is_origin_allowed(self, url: str, mode: ExecutionMode) -> bool:
        """Enforce environment allowlist for the given execution mode."""
        if not url or url.startswith("about:blank"):
            return True
        parsed = urlparse(url)
        if parsed.scheme.lower() not in {"http", "https"}:
            return False
        if mode in {ExecutionMode.DRY_RUN, ExecutionMode.SIMULATION}:
            if any(_matches_origin_pattern(url, pat) for pat in self.config.simulation_allowed_origins):
                return True
            if mode == ExecutionMode.DRY_RUN and self.config.live_allowed_domains:
                return any(_matches_origin_pattern(url, pat) for pat in self.config.live_allowed_domains)
            return False
        # LIVE mode requires explicit allowlist membership
        if not self.config.live_allowed_domains:
            return False
        return any(_matches_origin_pattern(url, pat) for pat in self.config.live_allowed_domains)

    def assert_origin_allowed(self, url: str, mode: ExecutionMode) -> None:
        self.assert_not_stopped()
        if not self.is_origin_allowed(url, mode):
            raise SafetyViolation(
                f"Origin {url!r} is NOT allowed in {mode.value} mode. "
                "Update SIMULATION_ALLOWED_ORIGINS or LIVE_ALLOWED_DOMAINS explicitly."
            )

    def get_browser_domain_rules(
        self, mode: ExecutionMode, target_url: str | None = None
    ) -> dict[str, Any]:
        """Build `allowed_domains` / `block_ip_addresses` kwargs for browser_use.Browser()."""
        allowed: list[str] = []
        if mode in {ExecutionMode.DRY_RUN, ExecutionMode.SIMULATION}:
            for origin in self.config.simulation_allowed_origins:
                clean = origin.strip()
                if "://" in clean:
                    p = urlparse(clean)
                    host_port = f"{p.hostname}:{p.port}" if p.port else (p.hostname or "")
                    if host_port and host_port not in allowed:
                        allowed.append(host_port)
                elif clean not in allowed:
                    allowed.append(clean)
            if mode == ExecutionMode.DRY_RUN and target_url and target_url.startswith(("http://", "https://")):
                p = urlparse(target_url)
                host_port = f"{p.hostname}:{p.port}" if p.port else (p.hostname or "")
                if host_port and host_port not in allowed and any(
                    _matches_origin_pattern(target_url, pat) for pat in self.config.live_allowed_domains
                ):
                    allowed.append(host_port)
            # In DRY_RUN/SIMULATION, explicitly allow loopback target if configured
            return {"allowed_domains": allowed or ["127.0.0.1:8765", "localhost:8765"], "block_ip_addresses": False}

        # LIVE mode
        allowed = list(self.config.live_allowed_domains)
        return {
            "allowed_domains": allowed if allowed else ["__no_live_domains_configured__.invalid"],
            "block_ip_addresses": self.config.block_ip_in_live,
        }

    # ------------------------------------------------------------------
    # Mode & confirmation gate
    # ------------------------------------------------------------------
    def check_commit_allowed(
        self,
        *,
        mode: ExecutionMode,
        target_url: str | None,
        action_type: str,
        user_confirmed: bool = False,
        is_real_money: bool = False,
        environment_banner_text: str | None = None,
    ) -> ValidationCheck:
        """Deterministically decide whether a mutating action may proceed."""
        self.assert_not_stopped()

        if environment_banner_text and "read-only" in environment_banner_text.lower():
            return ValidationCheck(
                name="environment_readonly_check",
                passed=False,
                detail=f"Target environment indicates Read-Only ({environment_banner_text!r}). Commit blocked.",
                observed_value=environment_banner_text,
                expected_value="Simulation / writable authorized environment",
            )

        if mode == ExecutionMode.DRY_RUN:
            return ValidationCheck(
                name="execution_mode_gate",
                passed=False,
                detail=f"DRY_RUN mode blocks commit action {action_type!r}. Plan and validation completed safely.",
                observed_value=mode.value,
                expected_value="SIMULATION or confirmed LIVE",
            )

        if target_url and not self.is_origin_allowed(target_url, mode):
            return ValidationCheck(
                name="origin_allowlist_gate",
                passed=False,
                detail=f"Origin {target_url!r} is outside the allowlist for {mode.value}.",
                observed_value=target_url,
                expected_value="Allowlisted origin",
            )

        if mode == ExecutionMode.SIMULATION:
            if not self.config.allow_autonomous_simulation_trades and not user_confirmed:
                return ValidationCheck(
                    name="simulation_confirmation_gate",
                    passed=False,
                    detail="Autonomous simulation trading is disabled by config; explicit confirmation required.",
                    observed_value=False,
                    expected_value=True,
                )
            if is_real_money and self.config.require_confirmation_for_real_money and not user_confirmed:
                return ValidationCheck(
                    name="real_money_confirmation_gate",
                    passed=False,
                    detail="Real-money transaction requires explicit final user confirmation.",
                    observed_value=False,
                    expected_value=True,
                )
            return ValidationCheck(
                name="execution_mode_gate",
                passed=True,
                detail=f"SIMULATION commit allowed for {action_type!r} on allowlisted origin.",
                observed_value=mode.value,
                expected_value="SIMULATION",
            )

        # LIVE mode
        if self.config.require_confirmation_for_live and not user_confirmed:
            return ValidationCheck(
                name="live_confirmation_gate",
                passed=False,
                detail="LIVE transactions require explicit user confirmation and cannot proceed autonomously.",
                observed_value=False,
                expected_value=True,
            )
        return ValidationCheck(
            name="execution_mode_gate",
            passed=True,
            detail=f"LIVE commit approved via explicit user confirmation for {action_type!r}.",
            observed_value="LIVE_CONFIRMED",
            expected_value="LIVE_CONFIRMED",
        )

    # ------------------------------------------------------------------
    # Single-use cryptographic approval tokens
    # ------------------------------------------------------------------
    @staticmethod
    def _payload_hash(action_type: str, payload: dict[str, Any]) -> str:
        canonical = json.dumps({"action_type": action_type, "payload": payload}, sort_keys=True, default=str)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def issue_commit_token(
        self,
        *,
        action_type: str,
        payload: dict[str, Any],
        mode: ExecutionMode,
        target_url: str | None = None,
        user_confirmed: bool = False,
        is_real_money: bool = False,
        environment_banner_text: str | None = None,
        ttl_s: float = 120.0,
    ) -> ApprovalToken:
        """Issue a single-use approval token only after all safety checks pass."""
        gate = self.check_commit_allowed(
            mode=mode,
            target_url=target_url,
            action_type=action_type,
            user_confirmed=user_confirmed,
            is_real_money=is_real_money,
            environment_banner_text=environment_banner_text,
        )
        if not gate.passed:
            if mode == ExecutionMode.LIVE and not user_confirmed:
                raise ConfirmationRequiredError(gate.detail)
            if is_real_money and not user_confirmed:
                raise ConfirmationRequiredError(gate.detail)
            raise SafetyViolation(gate.detail)

        now = time.monotonic()
        token = ApprovalToken(
            token=secrets.token_urlsafe(24),
            action_type=action_type,
            payload_hash=self._payload_hash(action_type, payload),
            mode=mode,
            issued_at=now,
            expires_at=now + ttl_s,
            user_confirmed=user_confirmed,
        )
        with self._lock:
            self._tokens[token.token] = token
        return token

    def consume_commit_token(self, token_str: str, action_type: str, payload: dict[str, Any]) -> None:
        """Verify and consume a single-use approval token bound to exact action payload."""
        self.assert_not_stopped()
        with self._lock:
            tok = self._tokens.get(token_str)
            if tok is None:
                raise SafetyViolation("Missing or invalid commit approval token.")
            if tok.consumed:
                raise SafetyViolation("Approval token already consumed (replay blocked).")
            if time.monotonic() > tok.expires_at:
                raise SafetyViolation("Approval token expired; re-validate before committing.")
            expected_hash = self._payload_hash(action_type, payload)
            if tok.action_type != action_type or not secrets.compare_digest(tok.payload_hash, expected_hash):
                raise SafetyViolation("Approval token does not match the requested action payload.")
            tok.consumed = True

    # ------------------------------------------------------------------
    # Trading & e-commerce parameter validation
    # ------------------------------------------------------------------
    def validate_t7_order(
        self,
        *,
        contract: str | None,
        tx: TransactionParams,
        quote: MarketQuote | None = None,
        available_contracts: list[str] | None = None,
        enforce_price_deviation: bool = True,
    ) -> list[ValidationCheck]:
        """Deterministically validate Eurex T7 order parameters and MiFID II rules."""
        checks: list[ValidationCheck] = []

        # 1. Instrument / Contract mandatory & allowlist
        if not contract or not contract.strip():
            checks.append(ValidationCheck(name="instrument_present", passed=False, detail="Instrument/contract is mandatory."))
            return checks
        product_code = contract.strip().split()[0].upper()
        inst_allowed = product_code in {i.upper() for i in self.config.allowed_instruments}
        checks.append(
            ValidationCheck(
                name="instrument_allowlist",
                passed=inst_allowed,
                detail=(
                    f"Instrument {product_code} is allowlisted."
                    if inst_allowed
                    else f"Instrument {product_code} is NOT in ALLOWED_INSTRUMENTS ({self.config.allowed_instruments})."
                ),
                observed_value=product_code,
                expected_value=self.config.allowed_instruments,
            )
        )
        if available_contracts is not None:
            matched = any(c.strip().lower() == contract.strip().lower() for c in available_contracts)
            checks.append(
                ValidationCheck(
                    name="instrument_available",
                    passed=matched,
                    detail=(
                        f"Contract {contract!r} found in live market list."
                        if matched
                        else f"Contract {contract!r} not found in available contracts: {available_contracts}"
                    ),
                    observed_value=contract,
                    expected_value=available_contracts,
                )
            )

        # 2. Side
        checks.append(
            ValidationCheck(
                name="side_present",
                passed=tx.side is not None,
                detail=f"Side={tx.side.value}" if tx.side else "Order side (Buy/Sell) is mandatory.",
                observed_value=tx.side.value if tx.side else None,
            )
        )

        # 3. Quantity
        qty_ok = tx.quantity is not None and tx.quantity > 0
        qty_limit_ok = qty_ok and (tx.quantity or 0) <= self.config.max_order_qty
        checks.append(
            ValidationCheck(
                name="quantity_positive",
                passed=qty_ok,
                detail=f"Quantity={tx.quantity}" if qty_ok else "TotQty must be a positive integer.",
                observed_value=tx.quantity,
            )
        )
        if qty_ok:
            checks.append(
                ValidationCheck(
                    name="quantity_limit",
                    passed=qty_limit_ok,
                    detail=(
                        f"Quantity {tx.quantity} within limit ({self.config.max_order_qty})."
                        if qty_limit_ok
                        else f"Quantity {tx.quantity} exceeds MAX_ORDER_QTY ({self.config.max_order_qty})."
                    ),
                    observed_value=tx.quantity,
                    expected_value=f"<= {self.config.max_order_qty}",
                )
            )

        # 4. Order type & Price
        order_type = tx.order_type
        if order_type is None:
            checks.append(ValidationCheck(name="order_type_present", passed=False, detail="Order type (Limit/Market) is mandatory."))
        elif order_type == OrderType.LIMIT:
            price_ok = tx.price is not None and tx.price > 0
            checks.append(
                ValidationCheck(
                    name="limit_price_positive",
                    passed=price_ok,
                    detail=f"Limit price={tx.price}" if price_ok else "Limit price must be > 0 for Limit orders.",
                    observed_value=tx.price,
                )
            )
            if price_ok and quote is not None:
                if quote.tick_size:
                    tick_ok = _is_tick_aligned(float(tx.price), quote.tick_size)
                    checks.append(
                        ValidationCheck(
                            name="tick_size_alignment",
                            passed=tick_ok,
                            detail=(
                                f"Price {tx.price} aligned to tick size {quote.tick_size}."
                                if tick_ok
                                else f"Price {tx.price} is NOT aligned to tick size {quote.tick_size}."
                            ),
                            observed_value=tx.price,
                            expected_value=f"multiple of {quote.tick_size}",
                        )
                    )
                ref_price = quote.ltp or quote.ask or quote.bid
                if enforce_price_deviation and ref_price and ref_price > 0:
                    dev_pct = abs(float(tx.price) - ref_price) / ref_price * 100.0
                    dev_ok = dev_pct <= self.config.max_price_deviation_pct
                    checks.append(
                        ValidationCheck(
                            name="price_deviation_limit",
                            passed=dev_ok,
                            detail=(
                                f"Price deviation {dev_pct:.2f}% vs ref {ref_price} within {self.config.max_price_deviation_pct:.1f}%."
                                if dev_ok
                                else f"Price deviation {dev_pct:.2f}% vs ref {ref_price} exceeds limit {self.config.max_price_deviation_pct:.1f}%."
                            ),
                            observed_value=round(dev_pct, 4),
                            expected_value=f"<= {self.config.max_price_deviation_pct}%",
                        )
                    )
            if price_ok and qty_ok:
                notional = float(tx.price) * int(tx.quantity)
                notional_ok = notional <= self.config.max_order_notional
                checks.append(
                    ValidationCheck(
                        name="notional_limit",
                        passed=notional_ok,
                        detail=(
                            f"Order notional {notional:,.2f} within limit ({self.config.max_order_notional:,.2f})."
                            if notional_ok
                            else f"Order notional {notional:,.2f} exceeds MAX_ORDER_NOTIONAL ({self.config.max_order_notional:,.2f})."
                        ),
                        observed_value=round(notional, 2),
                        expected_value=f"<= {self.config.max_order_notional}",
                    )
                )

        # 5. Account & MiFID II ClientID
        acct = (tx.account or "").strip().upper()
        if not acct:
            checks.append(ValidationCheck(name="account_present", passed=False, detail="Account is mandatory."))
        else:
            acct_ok = acct in {a.upper() for a in self.config.allowed_accounts}
            checks.append(
                ValidationCheck(
                    name="account_allowlist",
                    passed=acct_ok,
                    detail=(
                        f"Account {acct} is allowlisted."
                        if acct_ok
                        else f"Account {acct} is NOT in ALLOWED_ACCOUNTS ({self.config.allowed_accounts})."
                    ),
                    observed_value=acct,
                    expected_value=self.config.allowed_accounts,
                )
            )
            if acct in {a.upper() for a in self.config.require_client_id_for_accounts}:
                cid_ok = bool((tx.client_id or "").strip())
                checks.append(
                    ValidationCheck(
                        name="mifid_client_id",
                        passed=cid_ok,
                        detail=(
                            f"MiFID II ClientID supplied ({tx.client_id})."
                            if cid_ok
                            else f"MiFID II error: ClientID is mandatory for Agency account {acct}."
                        ),
                        observed_value=tx.client_id,
                        expected_value="non-empty ClientID",
                    )
                )

        return checks

    def validate_ecommerce_purchase(
        self,
        *,
        cart: CartSummary,
        max_budget: float | None = None,
        all_items_in_stock: bool = True,
    ) -> list[ValidationCheck]:
        """Validate cart totals, budget limit, and availability before purchase."""
        checks: list[ValidationCheck] = []
        checks.append(
            ValidationCheck(
                name="cart_non_empty",
                passed=bool(cart.items),
                detail=f"Cart has {len(cart.items)} item(s)." if cart.items else "Cart is empty.",
                observed_value=len(cart.items),
            )
        )
        checks.append(
            ValidationCheck(
                name="items_in_stock",
                passed=all_items_in_stock,
                detail="All selected items verified in stock." if all_items_in_stock else "One or more items out of stock.",
                observed_value=all_items_in_stock,
                expected_value=True,
            )
        )
        if cart.subtotal is not None and cart.total_cost is not None:
            expected_total = round(cart.subtotal + (cart.shipping or 0.0) + (cart.tax or 0.0), 2)
            math_ok = abs(expected_total - round(cart.total_cost, 2)) <= 0.05
            checks.append(
                ValidationCheck(
                    name="cart_total_consistency",
                    passed=math_ok,
                    detail=(
                        f"Total {cart.total_cost:.2f} matches subtotal+shipping+tax ({expected_total:.2f})."
                        if math_ok
                        else f"Total mismatch: observed {cart.total_cost:.2f} vs calculated {expected_total:.2f}."
                    ),
                    observed_value=cart.total_cost,
                    expected_value=expected_total,
                )
            )
        if cart.total_cost is not None:
            global_ok = cart.total_cost <= self.config.max_ecommerce_total
            checks.append(
                ValidationCheck(
                    name="global_purchase_limit",
                    passed=global_ok,
                    detail=(
                        f"Total {cart.total_cost:.2f} within limit {self.config.max_ecommerce_total:.2f}."
                        if global_ok
                        else f"Total {cart.total_cost:.2f} exceeds MAX_ECOMMERCE_TOTAL ({self.config.max_ecommerce_total:.2f})."
                    ),
                    observed_value=cart.total_cost,
                    expected_value=f"<= {self.config.max_ecommerce_total}",
                )
            )
            if max_budget is not None:
                budget_ok = cart.total_cost <= max_budget
                checks.append(
                    ValidationCheck(
                        name="user_budget_limit",
                        passed=budget_ok,
                        detail=(
                            f"Total {cart.total_cost:.2f} within user budget {max_budget:.2f}."
                            if budget_ok
                            else f"Total {cart.total_cost:.2f} exceeds user budget {max_budget:.2f}."
                        ),
                        observed_value=cart.total_cost,
                        expected_value=f"<= {max_budget}",
                    )
                )
        return checks

    # ------------------------------------------------------------------
    # Duplicate submission prevention & timeout reconciliation journal
    # ------------------------------------------------------------------
    @staticmethod
    def compute_idempotency_key(action_type: str, params: dict[str, Any]) -> str:
        """Compute deterministic hash for a transaction request."""
        normalized = {
            "action_type": action_type,
            "contract": str(params.get("contract") or "").strip().upper(),
            "side": str(params.get("side") or "").strip().upper(),
            "order_type": str(params.get("order_type") or "").strip().upper(),
            "validity": str(params.get("validity") or "GFD").strip().upper(),
            "price": None if params.get("price") is None else round(float(params["price"]), 6),
            "quantity": params.get("quantity"),
            "account": str(params.get("account") or "").strip().upper(),
            "client_id": str(params.get("client_id") or "").strip(),
            "order_id": str(params.get("order_id") or "").strip().upper(),
            "new_quantity": params.get("new_quantity"),
            "new_price": None if params.get("new_price") is None else round(float(params["new_price"]), 6),
            "task_nonce": str(params.get("task_nonce") or "").strip(),
        }
        digest = hashlib.sha256(json.dumps(normalized, sort_keys=True).encode("utf-8")).hexdigest()[:20]
        return f"tx-{digest}"

    def _load_journal(self) -> dict[str, dict[str, Any]]:
        if not self._journal_path.exists():
            return {}
        try:
            data = json.loads(self._journal_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _save_journal(self) -> None:
        tmp = self._journal_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._journal, indent=2, default=str), encoding="utf-8")
        os.replace(tmp, self._journal_path)

    def reserve_transaction(
        self,
        idempotency_key: str,
        action_type: str,
        payload_summary: dict[str, Any],
    ) -> JournalEntry:
        """Reserve an idempotency slot prior to submitting a financial transaction.

        Blocks duplicates and refuses retries for `pending` or `pending_reconciliation`
        transactions until state has been explicitly reconciled.
        """
        with self._lock:
            existing = self._journal.get(idempotency_key)
            if existing:
                status = existing.get("status", "unknown")
                if status in {"pending", "pending_reconciliation", "submitted", "filled", "open"}:
                    raise DuplicateTransactionError(
                        f"Duplicate/unreconciled transaction blocked (key={idempotency_key}, status={status}, "
                        f"ref={existing.get('transaction_ref')}). Reconcile actual exchange state before retrying."
                    )
            now = datetime.now(timezone.utc).isoformat()
            entry = {
                "idempotency_key": idempotency_key,
                "action_type": action_type,
                "status": "pending",
                "created_at": now,
                "updated_at": now,
                "payload_summary": redact_object(payload_summary),
                "transaction_ref": None,
                "note": "Reserved before commit",
            }
            self._journal[idempotency_key] = entry
            self._save_journal()
            return JournalEntry(**entry)

    def mark_transaction_status(
        self,
        idempotency_key: str,
        status: str,
        transaction_ref: str | None = None,
        note: str | None = None,
    ) -> None:
        """Update transaction lifecycle status in the persistent journal."""
        with self._lock:
            entry = self._journal.get(idempotency_key)
            if entry is None:
                return
            entry["status"] = status
            entry["updated_at"] = datetime.now(timezone.utc).isoformat()
            if transaction_ref:
                entry["transaction_ref"] = transaction_ref
            if note is not None:
                entry["note"] = redact_secrets(note)
            self._save_journal()

    def get_transaction(self, idempotency_key: str) -> JournalEntry | None:
        with self._lock:
            raw = self._journal.get(idempotency_key)
            return JournalEntry(**raw) if raw else None

    def mark_timeout_needs_reconciliation(self, idempotency_key: str, reason: str) -> None:
        """Lock a timed-out transaction so blind retries are impossible until reconciled."""
        self.mark_transaction_status(
            idempotency_key,
            status="pending_reconciliation",
            note=f"TIMEOUT — check actual order/trade state before retrying. Detail: {reason}",
        )

    def clear_journal(self) -> None:
        """Clear in-memory and disk journal (intended for isolated test cleanup only)."""
        with self._lock:
            self._journal = {}
            if self._journal_path.exists():
                self._journal_path.unlink(missing_ok=True)

    # ------------------------------------------------------------------
    # Browser-layer DOM commit blocker JS (defense in depth)
    # ------------------------------------------------------------------
    @staticmethod
    def build_dom_commit_blocker_js(mode: ExecutionMode, allow_commit: bool) -> str:
        """Return JS installed via CDP to block click/submit on commit controls outside the LLM."""
        if allow_commit:
            return ""
        reason = (
            "SafetyGuard BLOCKED commit in DRY_RUN mode."
            if mode == ExecutionMode.DRY_RUN
            else "SafetyGuard BLOCKED commit in LIVE mode without explicit user confirmation."
        )
        return f"""
(() => {{
  if (window.__safetyGuardInstalled) return;
  Object.defineProperty(window, '__safetyGuardInstalled', {{ value: true, writable: false, configurable: false }});
  Object.defineProperty(window, '__safetyGuardMode', {{ value: {json.dumps(mode.value)}, writable: false, configurable: false }});
  const BLOCKED_IDS = new Set([
    'btn-submit-order', 'btn-hit-take', 'btn-cancel-all', 'btn-confirm-modify',
    'btn-place-order', 'btn-complete-purchase', 'btn-buy-now', 'btn-pay-now', 'btn-confirm-purchase'
  ]);
  const BLOCKED_TEXT = /(submit order|hit\\s*\\/\\s*take|cancel all|place order|complete purchase|buy now|pay now|confirm purchase|confirm order)/i;
  function isCommitControl(el) {{
    if (!el || !el.closest) return false;
    const target = el.closest('button, input[type="submit"], a[role="button"], [data-cancel], [data-edit], [data-set-qty]');
    if (!target) return false;
    if (BLOCKED_IDS.has(target.id)) return true;
    if (target.hasAttribute('data-cancel') || target.hasAttribute('data-commit')) return true;
    const label = (target.innerText || target.value || target.getAttribute('aria-label') || '').trim();
    return BLOCKED_TEXT.test(label);
  }}
  function block(e) {{
    if (isCommitControl(e.target)) {{
      e.preventDefault();
      e.stopImmediatePropagation();
      const status = document.getElementById('oe-status') || document.getElementById('checkout-status');
      if (status) {{
        status.textContent = {json.dumps(reason)};
        status.className = 'status-msg err';
        status.style.display = 'block';
      }}
      window.__safetyGuardBlockedEvents = window.__safetyGuardBlockedEvents || [];
      window.__safetyGuardBlockedEvents.push({{ type: e.type, id: e.target.id || '', ts: Date.now() }});
      return false;
    }}
  }}
  document.addEventListener('click', block, true);
  document.addEventListener('submit', block, true);
}})();
"""
