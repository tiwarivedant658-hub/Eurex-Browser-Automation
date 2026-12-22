"""Extensible e-commerce platform adapter demonstrating modular architecture."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from adapters.base_adapter import BasePlatformAdapter
from config import AppConfig, ExecutionMode
from core.context_manager import ContextManager
from core.safety_guard import SafetyGuard
from core.session_manager import SessionManager
from core.verifier import Verifier
from models.execution_plan import ExecutionPlan
from models.execution_result import (
    BrowserTelemetry,
    CartSummary,
    DownloadVerification,
    ExecutionResult,
    ProductListing,
    ValidationCheck,
)
from models.intent import ActionType, ExecutionIntent, PlatformType


class EcommerceAgentOutput(BaseModel):
    """Structured output returned by the Browser Use Agent for e-commerce tasks."""

    search_query_used: str | None = None
    filters_applied: dict[str, Any] = Field(default_factory=dict)
    candidate_products: list[dict[str, Any]] = Field(default_factory=list)
    selected_product: dict[str, Any] | None = None
    added_to_cart: bool = False
    cart_summary: dict[str, Any] | None = None
    purchase_confirmed_by_user: bool = False
    purchase_completed: bool = False
    order_reference: str | None = None
    status_message: str | None = None
    console_or_js_errors: list[str] = Field(default_factory=list)
    failed_network_requests: list[str] = Field(default_factory=list)
    http_error_responses: list[str] = Field(default_factory=list)


class EcommerceAdapter(BasePlatformAdapter):
    """Generic e-commerce adapter supporting search, filters, comparison, cart & checkout prep."""

    platform_type = PlatformType.ECOMMERCE
    display_name = "E-Commerce Storefront"

    def detect_platform(self, query: str, url: str | None = None) -> float:
        ql = query.lower()
        ul = (url or "").lower()
        score = 0.0
        if "8766" in ul or any(k in ul for k in ("shop", "store", "amazon", "flipkart", "myntra", "nike")):
            score += 0.6
        keywords = ("shoe", "shoes", "nike", "adidas", "puma", "purchase", "cart", "checkout", "size ", "under ₹", "under rs", "under $", "buy ")
        hits = sum(1 for kw in keywords if kw in ql)
        score += min(0.8, hits * 0.25)
        return min(1.0, score)

    def get_default_url(self, config: AppConfig) -> str:
        return config.ecommerce_default_url

    def build_auth_instructions(self, intent: ExecutionIntent) -> str:
        return SessionManager.build_auth_detection_instructions(PlatformType.ECOMMERCE)

    def build_navigation_instructions(self, intent: ExecutionIntent, target_url: str) -> str:
        return (
            f"Open {target_url} with new_tab('{target_url}') and wait_for_load(). "
            "Discover search bars, filter controls, product cards, size selectors, and cart/checkout controls semantically via Accessibility.getFullAXTree."
        )

    def build_search_and_filter_instructions(self, intent: ExecutionIntent) -> str:
        tx = intent.transaction_parameters
        return (
            f"Search for '{intent.target_entity or intent.objective}'. "
            f"Apply filters strictly matching user constraints: brand={tx.brand}, color={tx.color}, size={tx.size}, max_budget={tx.max_budget} {tx.currency or ''}."
        )

    def build_output_schema(self, intent: ExecutionIntent) -> type:
        return EcommerceAgentOutput

    def prepare_action(self, intent: ExecutionIntent, context: ContextManager) -> dict[str, Any]:
        tx = intent.transaction_parameters
        return {
            "search_query": intent.target_entity,
            "brand": tx.brand,
            "color": tx.color,
            "size": tx.size,
            "max_budget": tx.max_budget,
            "currency": tx.currency or "INR",
            "delivery_address": tx.delivery_address,
        }

    def validate_transaction(
        self,
        intent: ExecutionIntent,
        observed_state: dict[str, Any],
        safety_guard: SafetyGuard,
    ) -> list[ValidationCheck]:
        cart_raw = observed_state.get("cart_summary")
        if not isinstance(cart_raw, dict):
            return [ValidationCheck(name="cart_summary_present", passed=False, detail="No cart summary extracted yet.")]
        cart = CartSummary(**cart_raw)
        return safety_guard.validate_ecommerce_purchase(
            cart=cart,
            max_budget=intent.transaction_parameters.max_budget,
            all_items_in_stock=bool(observed_state.get("all_items_in_stock", True)),
        )

    def build_agent_task(
        self,
        intent: ExecutionIntent,
        plan: ExecutionPlan,
        mode: ExecutionMode,
        context: ContextManager,
        target_url: str,
    ) -> str:
        tx = intent.transaction_parameters
        return f"""Execute the following e-commerce shopping workflow safely and factually.

USER OBJECTIVE: {intent.objective}
ACTION TYPE: {intent.action_type.value}
EXECUTION MODE: {mode.value}
TARGET URL: {target_url}

{self.build_navigation_instructions(intent, target_url)}
{self.build_auth_instructions(intent)}

STEPS:
1. {self.build_search_and_filter_instructions(intent)}
2. Extract all matching product candidates (title, brand, color, price, currency, available_sizes, in_stock, rating, delivery_estimate).
3. Call `compare_products` with brand={tx.brand!r}, color={tx.color!r}, size={tx.size!r}, max_price={tx.max_budget!r}, require_in_stock=True.
4. If no product satisfies ALL constraints (including budget and size), STOP and report clearly. Never exceed max budget silently.
5. For the best matching in-stock product, select the requested size ({tx.size!r}) and add it to the cart.
6. Open Cart / Checkout Summary and extract itemized subtotal, shipping, tax, total_cost, delivery_estimate, and delivery_address. Call `validate_cart`.
7. {"IMPORTANT — REAL-MONEY CONFIRMATION GATE: Present the COMPLETE purchase summary (item, size, unit price, shipping, tax, total cost, delivery details) using `request_user_confirmation`. ONLY click 'Complete Purchase' / 'Place Order' if request_user_confirmation returns approved=true AND mode is not DRY_RUN! If approved=false or DRY_RUN, stop cleanly at the checkout summary." if intent.action_type == ActionType.COMPLETE_PURCHASE else "Stop cleanly at the prepared checkout summary without completing payment."}
8. Call `capture_evidence` and `drain_events()` before returning `EcommerceAgentOutput`. Populate `candidate_products` with ALL observed matching/non-matching products extracted in step 2 and `cart_summary` with the exact itemized cart object from step 6 (never omit them).
"""

    def populate_and_verify_result(
        self,
        *,
        result: ExecutionResult,
        intent: ExecutionIntent,
        structured_output: Any,
        downloads: list[DownloadVerification],
        verifier: Verifier,
        context: ContextManager,
        prior_order_ids: set[str],
    ) -> ExecutionResult:
        if structured_output is None:
            result.errors.append("No structured EcommerceAgentOutput returned.")
            return result

        out = (
            structured_output
            if isinstance(structured_output, EcommerceAgentOutput)
            else EcommerceAgentOutput.model_validate(structured_output)
        )
        result.products = [
            ProductListing(
                title=str(p.get("title") or "Unknown"),
                brand=p.get("brand"),
                price=float(p["price"]) if p.get("price") is not None else None,
                currency=str(p.get("currency") or intent.transaction_parameters.currency or "INR"),
                color=p.get("color"),
                available_sizes=[str(s) for s in (p.get("available_sizes") or [])],
                selected_size=p.get("selected_size"),
                in_stock=bool(p.get("in_stock", True)),
                rating=float(p["rating"]) if p.get("rating") is not None else None,
                url=p.get("url"),
                delivery_estimate=p.get("delivery_estimate"),
            )
            for p in out.candidate_products
        ] or list(context.observed_products)
        if out.cart_summary:
            result.cart_summary = CartSummary(
                items=list(out.cart_summary.get("items") or []),
                subtotal=out.cart_summary.get("subtotal"),
                shipping=out.cart_summary.get("shipping"),
                tax=out.cart_summary.get("tax"),
                total_cost=out.cart_summary.get("total_cost"),
                currency=str(out.cart_summary.get("currency") or intent.transaction_parameters.currency or "INR"),
                delivery_estimate=out.cart_summary.get("delivery_estimate"),
                delivery_address=out.cart_summary.get("delivery_address"),
                order_reference=out.order_reference,
                purchase_completed=out.purchase_completed,
            )
        elif context.last_cart_summary is not None:
            result.cart_summary = context.last_cart_summary.model_copy(
                update={
                    "order_reference": out.order_reference or context.last_cart_summary.order_reference,
                    "purchase_completed": out.purchase_completed,
                }
            )
        result.telemetry = BrowserTelemetry(
            console_errors=list(out.console_or_js_errors),
            failed_network_requests=list(out.failed_network_requests),
            http_error_responses=list(out.http_error_responses),
        )
        checks: list[ValidationCheck] = [
            ValidationCheck(
                name="products_observed",
                passed=bool(result.products),
                detail=f"Observed {len(result.products)} candidate product(s).",
            )
        ]
        if intent.action_type in {ActionType.ADD_TO_CART, ActionType.PREPARE_CHECKOUT, ActionType.COMPLETE_PURCHASE}:
            checks.extend(verifier.verify_cart_arithmetic(result.cart_summary))
        if intent.action_type == ActionType.COMPLETE_PURCHASE:
            checks.append(
                ValidationCheck(
                    name="purchase_confirmation_enforced",
                    passed=(not out.purchase_completed) or out.purchase_confirmed_by_user,
                    detail=(
                        "Purchase confirmation policy respected."
                        if (not out.purchase_completed) or out.purchase_confirmed_by_user
                        else "VIOLATION: purchase_completed=True without user confirmation!"
                    ),
                )
            )
        checks.append(verifier.verify_telemetry(result.telemetry, allow_favicon_404=False))
        result.validation_results.extend(checks)
        result.summary = out.status_message or (
            f"Prepared checkout summary (total={result.cart_summary.total_cost} {result.cart_summary.currency})."
            if result.cart_summary
            else f"Found {len(result.products)} product candidate(s)."
        )
        context.update_observations(
            products=result.products or None,
            cart_summary=result.cart_summary,
            validation_results=checks,
        )
        return result
