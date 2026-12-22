"""Unit tests for DynamicPlanner and ContextManager."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from config import ExecutionMode
from core.context_manager import ContextManager
from core.intent_parser import parse_intent_heuristic
from core.planner import DynamicPlanner, build_deterministic_plan
from models.execution_result import OrderRecord
from models.intent import OrderState, PlatformType


class TestPlannerAndContext(unittest.TestCase):
    def test_plan_marks_commit_step_with_zero_retries(self) -> None:
        intent = parse_intent_heuristic(
            "Place a buy limit order for 15 FGBL Dec26 contracts at 132.40 using account A1 and ClientID CL-99881.",
            default_mode=ExecutionMode.SIMULATION,
        )
        plan = build_deterministic_plan(intent, task_id="t-001", mode=ExecutionMode.SIMULATION)
        commit_steps = [s for s in plan.steps if s.is_commit_step]
        self.assertEqual(len(commit_steps), 1)
        self.assertEqual(commit_steps[0].max_retries, 0)
        # Validation step must precede commit step
        step_ids = [s.step_id for s in plan.steps]
        self.assertLess(step_ids.index("s4_validate_safety"), step_ids.index(commit_steps[0].step_id))

    def test_replan_inserts_recovery_and_refuses_commit_retry(self) -> None:
        intent = parse_intent_heuristic(
            "Place a buy limit order for 15 FGBL Dec26 contracts at 132.40 using account A1 and ClientID CL-99881.",
            default_mode=ExecutionMode.SIMULATION,
        )
        plan = build_deterministic_plan(intent, task_id="t-002", mode=ExecutionMode.SIMULATION)
        ctx = ContextManager()

        # Non-commit missing selector triggers semantic recovery step
        lookup_step = plan.get_step("s2_market_lookup")
        assert lookup_step is not None
        updated = DynamicPlanner.replan_on_failure(plan, lookup_step, "Element selector #market-search not found", ctx)
        self.assertIsNotNone(updated)
        self.assertEqual(plan.revision, 2)
        self.assertTrue(any("recovery" in s.step_id for s in plan.steps))

        # Commit step NEVER auto-replays
        commit_step = next(s for s in plan.steps if s.is_commit_step)
        refused = DynamicPlanner.replan_on_failure(plan, commit_step, "Timeout waiting for submit", ctx)
        self.assertIsNone(refused)

    def test_bounded_retry_limit_prevents_infinite_loop(self) -> None:
        intent = parse_intent_heuristic("Show all open FGBL orders.")
        plan = build_deterministic_plan(intent, task_id="t-003", mode=ExecutionMode.DRY_RUN)
        ctx = ContextManager()
        step = plan.steps[0]
        step.max_retries = 1
        ctx.record_failure(step.step_id, step.action_signature or "", "Network error")
        self.assertIsNone(DynamicPlanner.replan_on_failure(plan, step, "Network error again", ctx))

    def test_ambiguity_detected_in_context_resolution(self) -> None:
        ctx = ContextManager()
        ctx.update_observations(
            orders=[
                OrderRecord(order_id="T7-3001", contract="FGBL Dec26", side="Sell", qty=5, status=OrderState.OPEN),
                OrderRecord(order_id="T7-3002", contract="FGBL Dec26", side="Sell", qty=8, status=OrderState.OPEN),
            ]
        )
        order, err = ctx.resolve_order_reference("the sell order", instrument_hint="FGBL", side_hint="Sell")
        self.assertIsNone(order)
        self.assertIsNotNone(err)
        self.assertIn("Multiple matching orders", err or "")

        # Stale reference reported cleanly
        ctx.last_referenced_order_id = "T7-9999"
        order2, err2 = ctx.resolve_order_reference("that order")
        self.assertIsNone(order2)
        self.assertIn("no longer", (err2 or "").lower())

    def test_persisted_context_contains_no_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ctx = ContextManager(persist_dir=Path(tmp), session_id="s-test")
            ctx.active_platform = PlatformType.EUREX_T7
            ctx.record_failure("s1", "sig", "Auth failed password=MySecretPass999")
            path = ctx.persist()
            assert path is not None
            raw = path.read_text(encoding="utf-8")
            self.assertNotIn("MySecretPass999", raw)
            parsed = json.loads(raw)
            self.assertEqual(parsed["active_platform"], "eurex_t7")


if __name__ == "__main__":
    unittest.main()
