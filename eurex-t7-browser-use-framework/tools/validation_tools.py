"""Deterministic validation, filtering, and comparison tools for Browser Use agents."""

from __future__ import annotations

import json
from typing import Any

from browser_use import ActionResult, Tools
from pydantic import BaseModel, Field

from core.context_manager import ContextManager
from core.safety_guard import SafetyGuard
from models.execution_result import CartSummary, MarketQuote, OrderRecord, ProductListing
from models.intent import OrderSide, OrderType, OrderValidity, TransactionParams


class ValidateOrderInput(BaseModel):
    contract: str = Field(description="Exact contract name, e.g. 'FGBL Dec26'")
    side: str = Field(description="'Buy' or 'Sell'")
    order_type: str = Field(default="Limit", description="'Limit' or 'Market'")
    validity: str = Field(default="GFD", description="'GFD', 'GTC', 'IOC', or 'FOK'")
    price: float | None = Field(default=None, description="Limit price (required for Limit orders)")
    quantity: int = Field(description="Order TotQty (positive integer)")
    account: str = Field(description="Account code, e.g. 'A1', 'P1', 'M1'")
    client_id: str | None = Field(default=None, description="MiFID II ClientID (mandatory for A1)")
    observed_bid: float | None = None
    observed_ask: float | None = None
    observed_ltp: float | None = None
    tick_size: float | None = None
    available_contracts: list[str] | None = None


class FindMatchingOrdersInput(BaseModel):
    orders: list[dict[str, Any]] = Field(description="Observed open order rows extracted from the DOM")
    order_id: str | None = None
    instrument: str | None = None
    side: str | None = None
    status: str | None = None


class CompareProductsInput(BaseModel):
    products: list[dict[str, Any]] = Field(description="Observed product candidates extracted from the page")
    brand: str | None = None
    color: str | None = None
    size: str | None = None
    max_price: float | None = None
    require_in_stock: bool = True


class ValidateCartInput(BaseModel):
    items: list[dict[str, Any]]
    subtotal: float | None = None
    shipping: float | None = None
    tax: float | None = None
    total_cost: float | None = None
    currency: str = "INR"
    delivery_estimate: str | None = None
    delivery_address: str | None = None
    max_budget: float | None = None
    all_items_in_stock: bool = True


def _parse_side(raw: str) -> OrderSide | None:
    low = raw.strip().lower()
    if low == "buy":
        return OrderSide.BUY
    if low == "sell":
        return OrderSide.SELL
    return None


def _parse_order_type(raw: str) -> OrderType | None:
    low = raw.strip().lower()
    if low == "limit":
        return OrderType.LIMIT
    if low == "market":
        return OrderType.MARKET
    return None


def _parse_validity(raw: str) -> OrderValidity:
    try:
        return OrderValidity(raw.strip().upper())
    except ValueError:
        return OrderValidity.GFD


def filter_orders_deterministic(params: FindMatchingOrdersInput) -> list[dict[str, Any]]:
    """Pure deterministic filter over observed order rows."""
    matches: list[dict[str, Any]] = []
    for row in params.orders:
        oid = str(row.get("order_id") or row.get("id") or "").strip()
        contract = str(row.get("contract") or "").strip()
        side = str(row.get("side") or "").strip()
        status = str(row.get("status") or "Open").strip()
        if params.order_id and oid.upper() != params.order_id.strip().upper():
            continue
        if params.instrument and params.instrument.strip().lower() not in contract.lower():
            continue
        if params.side and side.lower() != params.side.strip().lower():
            continue
        if params.status and params.status.strip().lower() not in status.lower():
            continue
        matches.append(row)
    return matches


def compare_products_deterministic(params: CompareProductsInput) -> dict[str, Any]:
    """Deterministically filter & rank observed e-commerce products."""
    matched: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for raw in params.products:
        reasons: list[str] = []
        title = str(raw.get("title") or "")
        brand = str(raw.get("brand") or "")
        color = str(raw.get("color") or "")
        price = raw.get("price")
        sizes = [str(s).upper() for s in (raw.get("available_sizes") or [])]
        in_stock = bool(raw.get("in_stock", True))

        if params.require_in_stock and not in_stock:
            reasons.append("out_of_stock")
        if params.brand and params.brand.lower() not in f"{brand} {title}".lower():
            reasons.append(f"brand_mismatch({brand!r})")
        if params.color and params.color.lower() not in f"{color} {title}".lower():
            reasons.append(f"color_mismatch({color!r})")
        if params.size and sizes and params.size.strip().upper() not in sizes:
            reasons.append(f"size_unavailable({params.size})")
        if params.max_price is not None and price is not None and float(price) > params.max_price:
            reasons.append(f"over_budget({price} > {params.max_price})")

        if reasons:
            rejected.append({"title": title, "price": price, "reasons": reasons})
        else:
            matched.append(raw)

    # Sort best matches: higher rating first, then lower price
    matched.sort(key=lambda p: (-(float(p.get("rating") or 0.0)), float(p.get("price") or 1e12)))
    return {
        "matched_count": len(matched),
        "matched": matched,
        "recommended": matched[0] if matched else None,
        "rejected": rejected,
    }


def register_validation_tools(
    tools: Tools,
    *,
    safety_guard: SafetyGuard,
    context: ContextManager,
) -> None:
    """Register deterministic validation tools on a browser-use 1.0.10 Tools instance."""

    @tools.action(
        "Deterministically validate Eurex T7 order parameters, MiFID II rules, tick size, qty/notional/deviation limits.",
        param_model=ValidateOrderInput,
    )
    def validate_order_parameters(params: ValidateOrderInput) -> ActionResult:
        tx = TransactionParams(
            side=_parse_side(params.side),
            order_type=_parse_order_type(params.order_type),
            validity=_parse_validity(params.validity),
            price=params.price,
            quantity=params.quantity,
            account=params.account,
            client_id=params.client_id,
        )
        quote = None
        if any(v is not None for v in (params.observed_bid, params.observed_ask, params.observed_ltp, params.tick_size)):
            quote = MarketQuote(
                contract=params.contract,
                bid=params.observed_bid,
                ask=params.observed_ask,
                ltp=params.observed_ltp,
                tick_size=params.tick_size,
            )
        checks = safety_guard.validate_t7_order(
            contract=params.contract,
            tx=tx,
            quote=quote,
            available_contracts=params.available_contracts,
        )
        context.update_observations(validation_results=checks)
        all_ok = all(c.passed for c in checks)
        payload = {
            "valid": all_ok,
            "checks": [c.model_dump(mode="json") for c in checks],
            "failed": [c.detail for c in checks if not c.passed],
        }
        if all_ok:
            return ActionResult(extracted_content=json.dumps(payload))
        return ActionResult(extracted_content=json.dumps(payload), error="; ".join(payload["failed"]))

    @tools.action(
        "Filter observed open orders deterministically by order_id, instrument, side, or status.",
        param_model=FindMatchingOrdersInput,
    )
    def find_matching_orders(params: FindMatchingOrdersInput) -> ActionResult:
        matches = filter_orders_deterministic(params)
        parsed: list[OrderRecord] = []
        for m in params.orders:
            oid = str(m.get("order_id") or m.get("id") or "")
            if oid:
                parsed.append(
                    OrderRecord(
                        order_id=oid,
                        contract=str(m.get("contract") or ""),
                        side=str(m.get("side") or ""),
                        account=str(m.get("account") or "") or None,
                        price=float(m["price"]) if m.get("price") not in (None, "", "MKT") else None,
                        qty=int(m["qty"]) if m.get("qty") not in (None, "") else None,
                        client_id=str(m.get("client_id") or m.get("clientId") or "") or None,
                    )
                )
        if parsed:
            context.update_observations(orders=parsed)
        return ActionResult(
            extracted_content=json.dumps({"match_count": len(matches), "matches": matches})
        )

    @tools.action(
        "Filter and rank observed e-commerce products by brand, color, size, budget, and stock availability.",
        param_model=CompareProductsInput,
    )
    def compare_products(params: CompareProductsInput) -> ActionResult:
        comparison = compare_products_deterministic(params)
        listings: list[ProductListing] = []
        for raw in params.products:
            if raw.get("title"):
                listings.append(
                    ProductListing(
                        title=str(raw["title"]),
                        brand=raw.get("brand"),
                        price=float(raw["price"]) if raw.get("price") is not None else None,
                        currency=str(raw.get("currency") or "INR"),
                        color=raw.get("color"),
                        available_sizes=[str(s) for s in (raw.get("available_sizes") or [])],
                        in_stock=bool(raw.get("in_stock", True)),
                        rating=float(raw["rating"]) if raw.get("rating") is not None else None,
                        url=raw.get("url"),
                        delivery_estimate=raw.get("delivery_estimate"),
                    )
                )
        if listings:
            context.update_observations(products=listings)
        return ActionResult(extracted_content=json.dumps(comparison))

    @tools.action(
        "Validate shopping cart arithmetic (subtotal + shipping + tax == total), stock, and budget.",
        param_model=ValidateCartInput,
    )
    def validate_cart(params: ValidateCartInput) -> ActionResult:
        cart = CartSummary(
            items=params.items,
            subtotal=params.subtotal,
            shipping=params.shipping,
            tax=params.tax,
            total_cost=params.total_cost,
            currency=params.currency,
            delivery_estimate=params.delivery_estimate,
            delivery_address=params.delivery_address,
        )
        context.update_observations(cart_summary=cart)
        checks = safety_guard.validate_ecommerce_purchase(
            cart=cart,
            max_budget=params.max_budget,
            all_items_in_stock=params.all_items_in_stock,
        )
        context.update_observations(validation_results=checks)
        all_ok = all(c.passed for c in checks)
        payload = {"valid": all_ok, "checks": [c.model_dump(mode="json") for c in checks]}
        if all_ok:
            return ActionResult(extracted_content=json.dumps(payload))
        return ActionResult(
            extracted_content=json.dumps(payload),
            error="; ".join(c.detail for c in checks if not c.passed),
        )
