"""Structured intent schemas produced from natural language user queries."""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

from config import ExecutionMode


class PlatformType(str, Enum):
    """Supported browser target platforms."""

    EUREX_T7 = "eurex_t7"
    ECOMMERCE = "ecommerce"
    FINANCIAL_DASHBOARD = "financial_dashboard"
    STOCK_TRADING = "stock_trading"
    GENERIC_WEB = "generic_web"


class ActionType(str, Enum):
    """Canonical intent action types across platforms."""

    LOGIN = "login"
    SEARCH = "search"
    FILTER = "filter"
    READ_MARKET_DATA = "read_market_data"
    LIST_ORDERS = "list_orders"
    PLACE_ORDER = "place_order"
    MODIFY_ORDER = "modify_order"
    CANCEL_ORDER = "cancel_order"
    CANCEL_ALL_ORDERS = "cancel_all_orders"
    EXPORT_TRADES = "export_trades"
    EXPORT_ORDERS = "export_orders"
    READ_AUDIT_LOG = "read_audit_log"
    COMPARE_PRODUCTS = "compare_products"
    ADD_TO_CART = "add_to_cart"
    PREPARE_CHECKOUT = "prepare_checkout"
    COMPLETE_PURCHASE = "complete_purchase"
    EXTRACT_DATA = "extract_data"
    NAVIGATE = "navigate"
    MULTI_STEP = "multi_step"
    CLARIFY = "clarify"
    UNKNOWN = "unknown"


class RiskLevel(str, Enum):
    """Transaction/operation risk classification."""

    READ_ONLY = "read_only"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class OrderSide(str, Enum):
    """Trading order side."""

    BUY = "Buy"
    SELL = "Sell"


class OrderType(str, Enum):
    """Trading order type."""

    LIMIT = "Limit"
    MARKET = "Market"


class OrderValidity(str, Enum):
    """Trading order time-in-force validity."""

    GFD = "GFD"
    GTC = "GTC"
    IOC = "IOC"
    FOK = "FOK"


class OrderState(str, Enum):
    """Explicit order lifecycle states — accepted != filled."""

    SUBMITTED = "submitted"
    ACCEPTED = "accepted"
    OPEN = "open"
    PARTIALLY_FILLED = "partially_filled"
    FILLED = "filled"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    EXPIRED = "expired"
    UNKNOWN = "unknown"


class TransactionParams(BaseModel):
    """Optional transaction fields extracted strictly from user text or verified context.

    Every field defaults to None so nothing is ever fabricated.
    """

    side: OrderSide | None = None
    order_type: OrderType | None = None
    validity: OrderValidity | None = None
    price: float | None = None
    quantity: int | None = None
    account: str | None = None
    client_id: str | None = None
    inv_dec_id: str | None = None
    exec_dec_id: str | None = None
    cross_id: str | None = None
    order_id: str | None = None
    new_quantity: int | None = None
    new_price: float | None = None
    currency: str | None = None
    max_budget: float | None = None
    min_price: float | None = None
    size: str | None = None
    color: str | None = None
    brand: str | None = None
    product_category: str | None = None
    delivery_address: str | None = None


class SubInstruction(BaseModel):
    """Individual step/instruction inside a multi-instruction natural language query."""

    sequence: int = Field(ge=1)
    action_type: ActionType
    description: str
    target_entity: str | None = None
    filters: dict[str, Any] = Field(default_factory=dict)
    transaction_parameters: TransactionParams | None = None


class ExecutionIntent(BaseModel):
    """Structured execution intent parsed from a user query."""

    raw_query: str
    platform: PlatformType = PlatformType.GENERIC_WEB
    target_url: str | None = None
    objective: str
    action_type: ActionType = ActionType.UNKNOWN
    target_entity: str | None = None
    search_parameters: dict[str, Any] = Field(default_factory=dict)
    filters: dict[str, Any] = Field(default_factory=dict)
    transaction_parameters: TransactionParams = Field(default_factory=TransactionParams)
    sub_instructions: list[SubInstruction] = Field(default_factory=list)
    authentication_required: bool = False
    execution_environment: ExecutionMode = ExecutionMode.DRY_RUN
    risk_classification: RiskLevel = RiskLevel.READ_ONLY
    expected_outcome: str = ""
    missing_mandatory_info: list[str] = Field(default_factory=list)
    ambiguities: list[str] = Field(default_factory=list)
    requires_clarification: bool = False
    requires_user_confirmation: bool = False
    reference_to_previous: str | None = None
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    notes: str | None = None

    def is_mutating_financial(self) -> bool:
        """Return True if this intent creates, modifies, cancels, or purchases something."""
        mutating = {
            ActionType.PLACE_ORDER,
            ActionType.MODIFY_ORDER,
            ActionType.CANCEL_ORDER,
            ActionType.CANCEL_ALL_ORDERS,
            ActionType.COMPLETE_PURCHASE,
            ActionType.PREPARE_CHECKOUT,
        }
        if self.action_type in mutating:
            return True
        return any(sub.action_type in mutating for sub in self.sub_instructions)

    def is_purchase_or_order(self) -> bool:
        """Return True if this intent commits a new trade or purchase."""
        commit_actions = {ActionType.PLACE_ORDER, ActionType.COMPLETE_PURCHASE}
        if self.action_type in commit_actions:
            return True
        return any(sub.action_type in commit_actions for sub in self.sub_instructions)
