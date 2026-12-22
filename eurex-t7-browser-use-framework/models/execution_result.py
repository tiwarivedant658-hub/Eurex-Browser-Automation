"""Evidence-backed execution result, telemetry, and domain record models."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

from config import ExecutionMode
from models.execution_plan import ExecutionPlan
from models.intent import ExecutionIntent, OrderState, PlatformType


class TaskStatus(str, Enum):
    """Overall status of an orchestrated task run."""

    COMPLETED = "completed"
    CLARIFICATION_NEEDED = "clarification_needed"
    AWAITING_CONFIRMATION = "awaiting_confirmation"
    PAUSED_FOR_AUTH = "paused_for_auth"
    BLOCKED = "blocked"
    STOPPED = "stopped"
    FAILED = "failed"


class MarketQuote(BaseModel):
    """Observed market quote for a financial instrument."""

    product: str | None = None
    contract: str
    isin: str | None = None
    instrument_type: str | None = None
    currency: str | None = None
    market_state: str | None = None
    bid_qty: int | None = None
    bid: float | None = None
    ask: float | None = None
    ask_qty: int | None = None
    ltp: float | None = None
    tick_size: float | None = None
    expiry: str | None = None


class OrderRecord(BaseModel):
    """Observed order record with explicit lifecycle state."""

    order_id: str
    contract: str
    side: str
    order_type: str | None = None
    validity: str | None = None
    account: str | None = None
    price: float | None = None
    qty: int | None = None
    filled_qty: int | None = None
    client_id: str | None = None
    status: OrderState = OrderState.UNKNOWN
    raw_status: str | None = None


class TradeRecord(BaseModel):
    """Observed executed trade record."""

    trade_id: str
    timestamp: str | None = None
    contract: str
    side: str
    exec_price: float | None = None
    exec_qty: int | None = None
    account: str | None = None
    liquidity: str | None = None


class ProductListing(BaseModel):
    """Observed e-commerce product candidate."""

    title: str
    brand: str | None = None
    price: float | None = None
    currency: str = "INR"
    color: str | None = None
    available_sizes: list[str] = Field(default_factory=list)
    selected_size: str | None = None
    in_stock: bool = True
    rating: float | None = None
    url: str | None = None
    delivery_estimate: str | None = None
    sku: str | None = None


class CartSummary(BaseModel):
    """Observed cart and checkout summary prior to final purchase confirmation."""

    items: list[dict[str, Any]] = Field(default_factory=list)
    subtotal: float | None = None
    shipping: float | None = None
    tax: float | None = None
    total_cost: float | None = None
    currency: str = "INR"
    delivery_estimate: str | None = None
    delivery_address: str | None = None
    payment_method_hint: str | None = None
    order_reference: str | None = None
    purchase_completed: bool = False


class ValidationCheck(BaseModel):
    """Deterministic post-action or pre-action validation assertion."""

    name: str
    passed: bool
    detail: str
    observed_value: Any = None
    expected_value: Any = None


class BrowserTelemetry(BaseModel):
    """CDP-observed browser errors and failed network requests."""

    console_errors: list[str] = Field(default_factory=list)
    js_exceptions: list[str] = Field(default_factory=list)
    failed_network_requests: list[str] = Field(default_factory=list)
    http_error_responses: list[str] = Field(default_factory=list)


class EvidenceArtifact(BaseModel):
    """Pointer to a captured screenshot, DOM snapshot, or downloaded file."""

    kind: str  # screenshot | dom_snapshot | download | json_state
    path: str
    step_id: str | None = None
    description: str = ""
    redacted: bool = True
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class StepLogRecord(BaseModel):
    """Structured observability record for one execution step."""

    task_id: str
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    step_id: str
    browser_action: str
    observed_result: str
    validation_status: str  # passed | failed | skipped | pending | blocked
    retry_count: int = 0
    duration_s: float = 0.0
    transaction_ref: str | None = None
    error_details: str | None = None


class DownloadVerification(BaseModel):
    """Observed metadata from a verified downloaded file (e.g., CSV export)."""

    filename: str
    path: str
    exists: bool
    size_bytes: int = 0
    headers: list[str] = Field(default_factory=list)
    row_count: int = 0
    sample_rows: list[dict[str, Any]] = Field(default_factory=list)
    valid: bool = False
    error: str | None = None


class ExecutionResult(BaseModel):
    """Complete, strictly evidence-based execution report for a user query."""

    task_id: str
    query: str
    mode: ExecutionMode
    platform: PlatformType
    status: TaskStatus
    success: bool = False
    summary: str = ""
    intent: ExecutionIntent | None = None
    plan: ExecutionPlan | None = None
    validation_results: list[ValidationCheck] = Field(default_factory=list)
    generated_order_ids: list[str] = Field(default_factory=list)
    generated_trade_ids: list[str] = Field(default_factory=list)
    quotes: list[MarketQuote] = Field(default_factory=list)
    orders: list[OrderRecord] = Field(default_factory=list)
    trades: list[TradeRecord] = Field(default_factory=list)
    audit_entries: list[dict[str, Any]] = Field(default_factory=list)
    products: list[ProductListing] = Field(default_factory=list)
    cart_summary: CartSummary | None = None
    downloads: list[DownloadVerification] = Field(default_factory=list)
    evidence: list[EvidenceArtifact] = Field(default_factory=list)
    telemetry: BrowserTelemetry = Field(default_factory=BrowserTelemetry)
    step_logs: list[StepLogRecord] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    pending_questions: list[str] = Field(default_factory=list)
    confirmation_prompt: str | None = None
    started_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    completed_at: str | None = None
    duration_s: float = 0.0
    steps_taken: int = 0
    agent_judgement: dict[str, Any] | None = None
    report_json_path: str | None = None
    report_html_path: str | None = None
