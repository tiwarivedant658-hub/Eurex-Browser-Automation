"""Unit & live-Gemini integration tests for IntentParser."""

from __future__ import annotations

import os
import unittest

from config import ExecutionMode, has_configured_api_key, load_config
from core.context_manager import ContextManager
from core.intent_parser import IntentParser, parse_intent_heuristic
from models.execution_result import OrderRecord
from models.intent import ActionType, OrderSide, OrderState, OrderType, PlatformType


class TestIntentParser(unittest.IsolatedAsyncioTestCase):
    def test_t7_place_order_complete(self) -> None:
        intent = parse_intent_heuristic(
            "Place a buy limit order for 15 FGBL Dec26 contracts at 132.40 using account A1 and ClientID CL-99881.",
            default_mode=ExecutionMode.SIMULATION,
        )
        self.assertEqual(intent.platform, PlatformType.EUREX_T7)
        self.assertEqual(intent.action_type, ActionType.PLACE_ORDER)
        self.assertEqual(intent.target_entity, "FGBL Dec26")
        self.assertEqual(intent.transaction_parameters.side, OrderSide.BUY)
        self.assertEqual(intent.transaction_parameters.order_type, OrderType.LIMIT)
        self.assertEqual(intent.transaction_parameters.quantity, 15)
        self.assertEqual(intent.transaction_parameters.price, 132.40)
        self.assertEqual(intent.transaction_parameters.account, "A1")
        self.assertEqual(intent.transaction_parameters.client_id, "CL-99881")
        self.assertFalse(intent.requires_clarification)

    def test_missing_mandatory_fields_never_invented(self) -> None:
        intent = parse_intent_heuristic(
            "Place a buy limit order for 15 FGBL Dec26 contracts using account A1.",
            default_mode=ExecutionMode.SIMULATION,
        )
        self.assertTrue(intent.requires_clarification)
        self.assertIsNone(intent.transaction_parameters.price)
        self.assertIsNone(intent.transaction_parameters.client_id)
        missing_joined = " ".join(intent.missing_mandatory_info).lower()
        self.assertIn("limit price", missing_joined)
        self.assertIn("clientid", missing_joined)

    def test_multi_instruction_login_and_list_orders(self) -> None:
        intent = parse_intent_heuristic("Log in to T7 and display all open orders.")
        self.assertEqual(intent.platform, PlatformType.EUREX_T7)
        self.assertTrue(intent.authentication_required)
        self.assertEqual(intent.action_type, ActionType.LIST_ORDERS)
        self.assertGreaterEqual(len(intent.sub_instructions), 2)

    def test_cancel_all_sell_orders_for_instrument(self) -> None:
        intent = parse_intent_heuristic("Cancel all open sell orders for FGBL Dec26.")
        self.assertEqual(intent.action_type, ActionType.CANCEL_ALL_ORDERS)
        self.assertEqual(intent.filters.get("side"), "Sell")
        self.assertEqual(intent.filters.get("instrument"), "FGBL Dec26")

    def test_export_executed_trades(self) -> None:
        intent = parse_intent_heuristic("Export today's executed trades into a CSV file.")
        self.assertEqual(intent.platform, PlatformType.EUREX_T7)
        self.assertEqual(intent.action_type, ActionType.EXPORT_TRADES)

    def test_ecommerce_query_extraction(self) -> None:
        intent = parse_intent_heuristic("Find black Nike shoes under ₹5,000, size 9, and purchase them.")
        self.assertEqual(intent.platform, PlatformType.ECOMMERCE)
        self.assertEqual(intent.action_type, ActionType.COMPLETE_PURCHASE)
        self.assertEqual(intent.transaction_parameters.brand, "Nike")
        self.assertEqual(intent.transaction_parameters.color, "black")
        self.assertEqual(intent.transaction_parameters.size, "9")
        self.assertEqual(intent.transaction_parameters.max_budget, 5000.0)
        self.assertTrue(intent.requires_user_confirmation)

    def test_stock_prepare_order_requires_confirmation_and_flags_missing(self) -> None:
        intent = parse_intent_heuristic("Prepare a sell limit order for 10 shares of AAPL.")
        self.assertEqual(intent.platform, PlatformType.STOCK_TRADING)
        self.assertEqual(intent.action_type, ActionType.PLACE_ORDER)
        self.assertTrue(intent.requires_user_confirmation)
        self.assertTrue(intent.requires_clarification)  # missing limit price

    def test_followup_resolution_from_context(self) -> None:
        ctx = ContextManager()
        ctx.active_platform = PlatformType.EUREX_T7
        ctx.update_observations(
            orders=[
                OrderRecord(order_id="T7-2001", contract="FGBL Dec26", side="Buy", qty=15, price=132.40, status=OrderState.OPEN),
                OrderRecord(order_id="T7-2002", contract="FESX Dec26", side="Sell", qty=10, price=5125.0, status=OrderState.OPEN),
            ]
        )
        mod = parse_intent_heuristic("Modify the first order's quantity to 20.", context=ctx)
        self.assertEqual(mod.action_type, ActionType.MODIFY_ORDER)
        self.assertEqual(mod.transaction_parameters.order_id, "T7-2001")
        self.assertEqual(mod.transaction_parameters.new_quantity, 20)

        cancel = parse_intent_heuristic("Now cancel that order.", context=ctx)
        self.assertEqual(cancel.action_type, ActionType.CANCEL_ORDER)
        self.assertEqual(cancel.transaction_parameters.order_id, "T7-2001")

    async def test_live_gemini_structured_intent_extraction(self) -> None:
        if os.getenv("SKIP_LLM_TESTS", "").lower() == "true":
            self.skipTest("SKIP_LLM_TESTS=true")
        cfg = load_config()
        if not has_configured_api_key(cfg):
            self.skipTest("No LLM API key configured")
        parser = IntentParser(cfg)
        intent = await parser.parse(
            "Place a buy limit order for 15 FGBL Dec26 contracts at 132.40 using account A1 and ClientID CL-99881.",
            mode=ExecutionMode.SIMULATION,
            use_llm=True,
        )
        self.assertEqual(intent.platform, PlatformType.EUREX_T7)
        self.assertEqual(intent.action_type, ActionType.PLACE_ORDER)
        self.assertEqual(intent.transaction_parameters.quantity, 15)
        self.assertAlmostEqual(intent.transaction_parameters.price or 0.0, 132.40, places=2)
        self.assertEqual(intent.transaction_parameters.account, "A1")
        self.assertEqual(intent.transaction_parameters.client_id, "CL-99881")
        self.assertFalse(intent.requires_clarification)


if __name__ == "__main__":
    unittest.main()
