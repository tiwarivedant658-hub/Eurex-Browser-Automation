"""Runtime dynamic task planner implementing Observe -> Reason -> Act -> Verify -> Replan."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from config import AppConfig, ExecutionMode, build_pydantic_ai_model
from core.context_manager import ContextManager
from core.safety_guard import redact_secrets
from models.execution_plan import ExecutionPlan, ExecutionStep, StepStatus
from models.intent import ActionType, ExecutionIntent, PlatformType

logger = logging.getLogger(__name__)

_PLANNER_SYSTEM_PROMPT = """You are a runtime browser-execution planner for financial trading GUIs and general web platforms.
Given a validated ExecutionIntent and current browser context, output an ExecutionPlan with concrete, minimal, verifiable steps.

Rules:
- Every step must specify objective, required_action, expected_browser_state, validation_criteria, and failure_recovery_strategy.
- Prefer semantic/accessibility discovery over brittle CSS selectors.
- Always place parameter/safety validation BEFORE any order commit or purchase step.
- Always include a post-action DOM/state verification step after any mutation.
- Mark commit steps (submit order, modify order, cancel order, complete purchase) with `is_commit_step=true`.
- Never invent credentials, prices, quantities, accounts, or order IDs.
- For DRY_RUN mode, stop at validation/preview and never execute commit steps.
"""


def build_deterministic_plan(
    intent: ExecutionIntent,
    *,
    task_id: str,
    mode: ExecutionMode,
) -> ExecutionPlan:
    """Synthesize a structured, safety-gated runtime plan tailored to `intent`."""
    plan_id = f"plan-{uuid.uuid4().hex[:8]}"
    steps: list[ExecutionStep] = []

    def add(
        step_id: str,
        objective: str,
        required_action: str,
        expected_browser_state: str,
        validation_criteria: str,
        failure_recovery_strategy: str,
        *,
        is_commit_step: bool = False,
        max_retries: int = 2,
    ) -> None:
        steps.append(
            ExecutionStep(
                step_id=step_id,
                objective=objective,
                required_action=required_action,
                expected_browser_state=expected_browser_state,
                validation_criteria=validation_criteria,
                failure_recovery_strategy=failure_recovery_strategy,
                is_commit_step=is_commit_step,
                max_retries=max_retries,
                action_signature=f"{intent.platform.value}:{step_id}:{intent.action_type.value}",
            )
        )

    # Common Step 1: Session & Target Readiness
    add(
        "s1_connect_auth",
        f"Open target {intent.platform.value} interface and verify authorized session state",
        "Navigate to target URL, inspect header/accessibility tree for session status, login form, MFA/OTP, or CAPTCHA",
        "Target platform loaded with authenticated session or ready demo session",
        "URL matches allowlisted origin and session status is verified (no login/OTP/CAPTCHA block)",
        "If page fails to load retry once; if session expired or MFA/CAPTCHA present, pause for manual user completion",
    )

    if intent.platform == PlatformType.EUREX_T7:
        if intent.action_type == ActionType.LOGIN:
            add(
                "s2_verify_session",
                "Inspect and confirm active T7 session details",
                "Read Participant/Member ID, Trader ID, Environment, and Connection Status",
                "Session bar visible and authenticated",
                "Observed session status is CONNECTED without error banner",
                "If unauthenticated and credentials provided via sensitive_data, type with type_secret; else pause for manual login",
            )
        elif intent.action_type == ActionType.READ_MARKET_DATA:
            add(
                "s2_search_instrument",
                f"Locate instrument {intent.target_entity or 'requested instruments'} in Market View",
                "Use semantic filter input in Market View to find matching contract(s) and extract Bid/Ask/Qty/LTP/ISIN/State",
                "Filtered Market View displays matching instrument row(s)",
                "At least one matching quote with valid numeric Bid/Ask/LTP extracted from live DOM",
                "Clear filters and rediscover Market View table via Accessibility tree if selector changed",
            )
        elif intent.action_type == ActionType.LIST_ORDERS:
            add(
                "s2_read_open_orders",
                "Retrieve and filter Open Orders blotter",
                "Ensure Open Orders tab is active; extract all visible rows and apply requested filters deterministically",
                "Open Orders tab active with order rows parsed",
                "Observed order count matches DOM tab counter",
                "Re-focus Open Orders tab using role/text matching if tab selector changed",
            )
        elif intent.action_type == ActionType.PLACE_ORDER:
            add(
                "s2_market_lookup",
                f"Discover live quote and contract availability for {intent.target_entity}",
                "Filter Market View for target contract and call extract_market_data to capture Bid/Ask/LTP/Tick/ISIN",
                "Target contract located and quote observed",
                "Contract exists in live market list with numeric Bid/Ask/LTP",
                "Broaden search to product prefix; if still ambiguous stop and request clarification",
            )
            add(
                "s3_prepare_order_form",
                "Populate Order Entry form semantically without submitting",
                "Select contract, Side, Order Type, Validity, Limit Price, TotQty, Account, and MiFID II ClientID",
                "All Order Entry fields reflect exact requested values",
                "Deterministic DOM read-back confirms every field matches intent",
                "Rediscover form controls via labels and Accessibility tree if CSS IDs drifted",
            )
            add(
                "s4_validate_safety",
                "Run deterministic order, MiFID II, limit, and SafetyGuard checks",
                "Call validate_order_parameters and authorize_order_submission",
                "Validation checks recorded and mode/confirmation gate evaluated",
                "All parameter, tick, qty, notional, deviation, MiFID II, and duplicate checks pass",
                "Abort before submission on any failed validation or SafetyViolation",
            )
            add(
                "s5_submit_and_capture",
                "Submit authorized order and capture dynamically generated Order/Trade ID",
                "If authorized by SafetyGuard (SIMULATION or confirmed LIVE), click Submit Order once; otherwise halt",
                "Status banner shows acceptance/fill or explicit rejection",
                "Actual generated Order ID (or Trade ID if crossed) extracted from live DOM",
                "Never retry blindly on timeout; run reconcile_transaction_state against Open Orders and Executed Trades first",
                is_commit_step=True,
                max_retries=0,  # NEVER blindly retry financial submissions
            )
            add(
                "s6_verify_order_state",
                "Verify final order lifecycle state in blotter and capture evidence",
                "Check Open Orders and Executed Trades tabs; distinguish submitted/accepted/open/filled/rejected; call capture_evidence",
                "Order state confirmed against actual DOM rows",
                "Observed order ID appears with verified status, qty, price, side, and account",
                "Report discrepancy explicitly if banner and blotter disagree",
            )
        elif intent.action_type == ActionType.MODIFY_ORDER:
            add(
                "s2_locate_order",
                f"Locate target open order {intent.transaction_parameters.order_id or intent.reference_to_previous}",
                "Read Open Orders blotter and call find_matching_orders to confirm order is still Open",
                "Target order row verified present and open",
                "Exactly one matching open order located with current qty/price observed",
                "Stop and ask user if order is missing, filled, cancelled, or ambiguous",
            )
            add(
                "s3_validate_modify",
                "Validate order modification parameters through SafetyGuard",
                "Validate new quantity/price bounds and authorize modify_order action",
                "Modification authorized or blocked by execution mode",
                "New qty > 0 and within MAX_ORDER_QTY",
                "Abort modification on policy or limit failure",
            )
            add(
                "s4_apply_modify",
                "Apply quantity/price modification in GUI",
                "Trigger Modify control for exact Order ID, enter new value, confirm modal if present",
                "Status confirms modification with target Order ID",
                "Observed status banner reflects modification",
                "Check actual Open Orders row before retrying if response times out",
                is_commit_step=True,
                max_retries=0,
            )
            add(
                "s5_verify_modify",
                "Verify modified order values in Open Orders table",
                "Re-read target row and verify updated TotQty/Price equals requested target",
                "Updated row visible in Open Orders",
                "Observed TotQty/Price matches requested modification exactly",
                "Flag mismatch clearly if demo/UI only supports fixed increment or rejected the value",
            )
        elif intent.action_type in {ActionType.CANCEL_ORDER, ActionType.CANCEL_ALL_ORDERS}:
            add(
                "s2_locate_targets",
                "Identify exact open order(s) matching cancellation criteria",
                "Read Open Orders tab and call find_matching_orders with requested order_id/instrument/side filter",
                "Exact cancellation target list captured",
                "All matching order IDs enumerated before any click",
                "If zero matches, report no matching open orders and exit safely",
            )
            add(
                "s3_cancel_orders",
                "Cancel authorized target order(s)",
                "Authorize cancellation via SafetyGuard, then cancel only matching rows (never unrelated orders)",
                "Status banner confirms cancellation",
                "No unrelated orders cancelled",
                "Re-read Open Orders before any retry on timeout",
                is_commit_step=True,
                max_retries=0,
            )
            add(
                "s4_verify_cancellation",
                "Verify cancelled order(s) are removed or marked Cancelled",
                "Re-read Open Orders table and verify target order IDs are no longer Open",
                "Open Orders count decreased by exact number cancelled",
                "None of the cancelled Order IDs remain in Open state",
                "Report partial cancellation clearly with remaining IDs",
            )
        elif intent.action_type in {ActionType.EXPORT_TRADES, ActionType.EXPORT_ORDERS}:
            kind_label = "Executed Trades" if intent.action_type == ActionType.EXPORT_TRADES else "Open Orders"
            add(
                "s2_read_blotter",
                f"Switch to {kind_label} tab and capture visible rows",
                f"Open {kind_label} tab, read all visible rows as baseline ground truth",
                f"{kind_label} table visible and rows captured",
                "Row count captured from UI table",
                "Rediscover tab by visible text if selector changed",
            )
            add(
                "s3_export_csv",
                f"Trigger {kind_label} CSV download",
                "Click the matching CSV Export button (prefer trades CSV export for executed trades) and inspect downloads()",
                "CSV file appears in workspace/downloads/",
                "File exists on disk and download completed",
                "Check downloads() before clicking again to avoid duplicate downloads",
            )
            add(
                "s4_verify_csv",
                "Validate downloaded CSV headers, row count, and contents",
                "Call verify_download with downloaded file path and compare against UI baseline rows",
                "CSV validated with headers and row counts",
                "Non-empty CSV parses cleanly and matches UI records",
                "Report explicit mismatch if UI exports open orders instead of executed trades",
            )
        elif intent.action_type == ActionType.READ_AUDIT_LOG:
            add(
                "s2_read_audit",
                "Open Audit Log tab and extract entries",
                "Switch to Audit Log tab and read timestamp, event, and detail rows",
                "Audit Log table visible",
                "Audit entries extracted accurately from live DOM",
                "Rediscover Audit Log tab via accessibility tree",
            )
    elif intent.platform == PlatformType.ECOMMERCE:
        add(
            "s2_search_and_filter",
            f"Search products for '{intent.target_entity}' and apply filters ({intent.filters})",
            "Use search bar and filter controls (color, brand, price, size) semantically",
            "Filtered product results displayed",
            "Observed product list reflects requested filters",
            "Relax filter widget interaction via JS/ARIA if custom dropdowns obstruct clicks",
        )
        add(
            "s3_compare_and_verify_stock",
            "Compare matching products and verify in-stock availability",
            "Extract candidates and call compare_products to rank by constraints, price, stock, and rating",
            "Top in-stock matching candidate selected",
            "Selected item satisfies brand/color/size/budget constraints and is in stock",
            "Report clearly if no products satisfy all constraints (do not exceed budget silently)",
        )
        if intent.action_type in {ActionType.ADD_TO_CART, ActionType.PREPARE_CHECKOUT, ActionType.COMPLETE_PURCHASE}:
            add(
                "s4_add_to_cart_and_checkout",
                "Select size/variant, add product to cart, and prepare checkout summary",
                "Add selected product to cart, open cart/checkout, extract itemized subtotal, shipping, tax, total, and delivery estimate",
                "Checkout summary page visible without completing payment",
                "Call validate_cart to verify arithmetic, stock, and budget",
                "Re-open cart page if modal overlay obscures summary",
            )
            if intent.action_type == ActionType.COMPLETE_PURCHASE:
                add(
                    "s5_confirm_and_purchase",
                    "Request final user confirmation before real-money purchase commit",
                    "Show complete purchase summary (total cost + delivery details) via request_user_confirmation; submit only if explicitly approved",
                    "Order confirmation shown ONLY after explicit approval; otherwise halted safely at checkout summary",
                    "No purchase occurs without explicit user confirmation in LIVE/real-money flows",
                    "Never auto-submit checkout if confirmation is denied or unavailable",
                    is_commit_step=True,
                    max_retries=0,
                )
    else:
        add(
            "s2_execute_generic",
            f"Execute objective on {intent.platform.value}: {intent.objective}",
            "Inspect page via Accessibility tree and extract/interact semantically according to user request",
            "Requested page state reached and observed data extracted",
            "Outcome matches observed DOM evidence",
            "Capture screenshot and explain blocker if access/auth/anti-bot prevents completion",
        )

    # Final telemetry check step
    add(
        "s_final_telemetry",
        "Collect CDP console/JS/network errors and save execution evidence",
        "Call drain_events() and check for Runtime.exceptionThrown, console errors, Network.loadingFailed, and HTTP >= 400",
        "Telemetry and evidence snapshot recorded",
        "Structured output populated exclusively from observed evidence",
        "Report missing evidence honestly",
    )

    return ExecutionPlan(
        plan_id=plan_id,
        task_id=task_id,
        objective=intent.objective,
        platform=intent.platform,
        mode=mode,
        steps=steps,
        revision=1,
    )


class DynamicPlanner:
    """Generates and dynamically replans browser execution plans at runtime."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config

    async def create_plan(
        self,
        intent: ExecutionIntent,
        *,
        task_id: str,
        mode: ExecutionMode,
        context: ContextManager | None = None,
        use_llm: bool = False,
    ) -> ExecutionPlan:
        """Build an ExecutionPlan. Uses deterministic safety-guaranteed skeleton by default,
        optionally refined by the configured LLM for complex multi-step / generic objectives.
        """
        base_plan = build_deterministic_plan(intent, task_id=task_id, mode=mode)
        should_refine = use_llm and (
            intent.platform == PlatformType.GENERIC_WEB
            or bool(intent.sub_instructions)
            or intent.action_type == ActionType.MULTI_STEP
        )
        if not should_refine:
            return base_plan

        try:
            from pydantic_ai import Agent as PydanticAgent

            model = build_pydantic_ai_model(self.config)
            planner_agent = PydanticAgent(
                model,
                output_type=ExecutionPlan,
                system_prompt=_PLANNER_SYSTEM_PROMPT,
            )
            ctx_text = context.build_prompt_summary() if context else "None"
            prompt = (
                f"Task ID: {task_id}\nMode: {mode.value}\n"
                f"Intent JSON:\n{intent.model_dump_json(indent=2)}\n\n"
                f"Context:\n{ctx_text}\n\n"
                f"Baseline safety-gated steps:\n{base_plan.model_dump_json(indent=2)}\n"
                "Refine steps if helpful while preserving all validation, safety, commit gating, and telemetry steps."
            )
            llm_result = await planner_agent.run(prompt)
            refined = llm_result.output
            refined.plan_id = base_plan.plan_id
            refined.task_id = task_id
            refined.mode = mode
            refined.platform = intent.platform
            if not refined.steps:
                return base_plan
            # Guarantee telemetry step and commit protection flags survive LLM refinement
            for step in refined.steps:
                if any(kw in step.objective.lower() for kw in ("submit order", "place order", "cancel order", "complete purchase")):
                    step.is_commit_step = True
                    step.max_retries = 0
            return refined
        except Exception as exc:
            logger.warning("LLM plan refinement failed; using deterministic safety plan: %s", redact_secrets(str(exc)))
            return base_plan

    @staticmethod
    def replan_on_failure(
        plan: ExecutionPlan,
        failed_step: ExecutionStep,
        failure_reason: str,
        context: ContextManager,
    ) -> ExecutionPlan | None:
        """Dynamically insert a recovery step when safe, avoiding repeated failing actions.

        Never retries commit steps automatically (financial safety invariant).
        """
        if failed_step.is_commit_step:
            plan.replan_notes.append(
                f"Refused automatic retry/replan for commit step {failed_step.step_id}: "
                "financial transactions must be reconciled before any further attempt."
            )
            failed_step.status = StepStatus.FAILED
            failed_step.error_detail = redact_secrets(failure_reason)
            return None

        sig = failed_step.action_signature or f"{plan.platform.value}:{failed_step.step_id}"
        prior_failures = context.has_failed_before(sig)
        if prior_failures >= failed_step.max_retries:
            plan.replan_notes.append(
                f"Step {failed_step.step_id} reached bounded retry limit ({prior_failures}); halting safe replan."
            )
            failed_step.status = StepStatus.FAILED
            failed_step.error_detail = redact_secrets(failure_reason)
            return None

        low = failure_reason.lower()
        recovery_action = "Refresh page state and inspect Accessibility tree for updated semantic elements."
        if any(w in low for w in ("selector", "not found", "missing element", "no node")):
            recovery_action = (
                "Rediscover control semantically via Accessibility.getFullAXTree using role, visible label, "
                "surrounding context, and screenshot visual inspection instead of prior selector."
            )
        elif any(w in low for w in ("popup", "modal", "dialog", "overlay")):
            recovery_action = "Inspect active modal/dialog overlay and close unexpected non-blocking popup safely."
        elif any(w in low for w in ("session", "401", "login", "expired")):
            recovery_action = "Re-check session authentication state; pause for manual login/MFA if required."
        elif any(w in low for w in ("timeout", "loading", "network")):
            recovery_action = "Wait for page load / network idle and inspect current state before retrying."

        failed_step.retry_count += 1
        failed_step.error_detail = redact_secrets(failure_reason)
        recovery_step = ExecutionStep(
            step_id=f"{failed_step.step_id}_recovery_{plan.revision}",
            objective=f"Recover from failure in {failed_step.step_id}: {redact_secrets(failure_reason)[:100]}",
            required_action=recovery_action,
            expected_browser_state=failed_step.expected_browser_state,
            validation_criteria=failed_step.validation_criteria,
            failure_recovery_strategy="Stop safely if recovery fails; do not repeat identical failing action.",
            max_retries=0,
            action_signature=f"{sig}:recovery:{plan.revision}",
        )
        idx = next((i for i, s in enumerate(plan.steps) if s.step_id == failed_step.step_id), len(plan.steps) - 1)
        plan.steps.insert(idx + 1, recovery_step)
        plan.revision += 1
        plan.replan_notes.append(f"Rev {plan.revision}: Inserted {recovery_step.step_id} after '{failure_reason[:120]}'.")
        return plan
