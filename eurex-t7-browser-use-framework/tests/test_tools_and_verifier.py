"""Unit tests for custom Browser Use tools, Verifier, Adapters, and Reporting."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from adapters import create_default_registry
from config import ExecutionMode, SafetyConfig
from core.context_manager import ContextManager
from core.safety_guard import SafetyGuard
from core.verifier import Verifier, parse_order_state, verify_csv_download
from models.execution_result import ExecutionResult, OrderRecord, TaskStatus, TradeRecord
from models.intent import OrderState, PlatformType
from tools.reporting_tools import generate_execution_report
from tools.validation_tools import (
    CompareProductsInput,
    FindMatchingOrdersInput,
    compare_products_deterministic,
    filter_orders_deterministic,
)


class TestToolsVerifierAdapters(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)
        self.guard = SafetyGuard(
            SafetyConfig(
                tx_journal_path=self.tmp_path / "journal.json",
                stop_sentinel_path=self.tmp_path / ".stop",
            )
        )
        self.ctx = ContextManager()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_custom_tools_register_cleanly_on_browser_use_1_0_10(self) -> None:
        registry = create_default_registry()
        t7 = registry.get(PlatformType.EUREX_T7)
        assert t7 is not None
        tools = t7.get_custom_tools(
            safety_guard=self.guard,
            context=self.ctx,
            mode=ExecutionMode.SIMULATION,
            workspace=self.tmp_path,
            reports_dir=self.tmp_path / "reports",
            task_nonce="nonce-1",
        )
        names = {t.name for t in tools.functions}
        expected = {
            "validate_order_parameters",
            "find_matching_orders",
            "compare_products",
            "validate_cart",
            "extract_market_data",
            "request_user_confirmation",
            "capture_evidence",
            "verify_download",
            "pause_for_manual_action",
            "authorize_order_submission",
            "capture_order_id",
            "verify_order_status",
            "reconcile_transaction_state",
        }
        self.assertTrue(expected.issubset(names), f"Missing tools: {expected - names}")

    def test_order_state_distinction(self) -> None:
        self.assertEqual(parse_order_state("Submitted"), OrderState.SUBMITTED)
        self.assertEqual(parse_order_state("Accepted"), OrderState.ACCEPTED)
        self.assertEqual(parse_order_state("Open"), OrderState.OPEN)
        self.assertEqual(parse_order_state("Partially Filled"), OrderState.PARTIALLY_FILLED)
        self.assertEqual(parse_order_state("Executed"), OrderState.FILLED)
        self.assertEqual(parse_order_state("Rejected"), OrderState.REJECTED)
        self.assertEqual(parse_order_state("Cancelled"), OrderState.CANCELLED)

    def test_dynamic_order_id_verification_no_hardcoding(self) -> None:
        orders = [
            OrderRecord(order_id="T7-8842", contract="FGBL Dec26", side="Buy", qty=15, price=132.40, status=OrderState.OPEN)
        ]
        checks, oids, tids, state = Verifier.verify_order_submission(
            status_banner="Order submitted: T7-8842 (Buy 15 FGBL Dec26 @ 132.4).",
            orders=orders,
            trades=[],
            expected_contract="FGBL Dec26",
            expected_side="Buy",
            expected_qty=15,
            expected_price=132.40,
            prior_order_ids={"T7-1001"},
        )
        self.assertTrue(all(c.passed for c in checks))
        self.assertEqual(oids, ["T7-8842"])
        self.assertEqual(tids, [])
        self.assertEqual(state, OrderState.OPEN)

        # Immediate fill produces trade ID, not open order
        trades = [TradeRecord(trade_id="TRD-9001", contract="FGBL Dec26", side="Buy", exec_price=132.47, exec_qty=15)]
        _, oids2, tids2, state2 = Verifier.verify_order_submission(
            status_banner="Executed TRD-9001: Buy 15 FGBL Dec26 @ 132.47.",
            orders=[],
            trades=trades,
        )
        self.assertEqual(oids2, [])
        self.assertEqual(tids2, ["TRD-9001"])
        self.assertEqual(state2, OrderState.FILLED)

    def test_filter_orders_and_compare_products(self) -> None:
        orders = [
            {"id": "T7-1001", "contract": "FESX Dec26", "side": "Buy", "status": "Open"},
            {"id": "T7-1002", "contract": "FGBL Dec26", "side": "Sell", "status": "Open"},
        ]
        matched = filter_orders_deterministic(FindMatchingOrdersInput(orders=orders, instrument="FGBL", side="Sell"))
        self.assertEqual([m["id"] for m in matched], ["T7-1002"])

        products = [
            {"title": "Nike Rev 7", "brand": "Nike", "color": "Black", "price": 3695, "available_sizes": ["8", "9"], "in_stock": True, "rating": 4.5},
            {"title": "Nike Pegasus", "brand": "Nike", "color": "Black", "price": 8995, "available_sizes": ["9"], "in_stock": True, "rating": 4.9},
            {"title": "Nike Flex", "brand": "Nike", "color": "Black", "price": 3495, "available_sizes": ["9"], "in_stock": False, "rating": 4.2},
            {"title": "Nike Downshifter", "brand": "Nike", "color": "Black", "price": 4295, "available_sizes": ["9"], "in_stock": True, "rating": 4.7},
        ]
        comp = compare_products_deterministic(
            CompareProductsInput(products=products, brand="Nike", color="Black", size="9", max_price=5000)
        )
        self.assertEqual(comp["matched_count"], 2)
        self.assertEqual(comp["recommended"]["title"], "Nike Downshifter")

    def test_csv_verification_and_report_generation(self) -> None:
        csv_path = self.tmp_path / "t7_executed_trades.csv"
        csv_path.write_text("TradeID,Time,Contract,Side,ExecPrice,ExecQty\nTRD-5001,22:15:08,FDAX Dec26,Buy,21479.5,2\n", encoding="utf-8")
        ver = verify_csv_download(csv_path, expected_headers=["TradeID", "Contract", "Side"], min_rows=1)
        self.assertTrue(ver.valid)
        self.assertEqual(ver.row_count, 1)

        bad_ver = verify_csv_download(csv_path, expected_headers=["NonExistentColumn"])
        self.assertFalse(bad_ver.valid)

        res = ExecutionResult(
            task_id="task-rpt",
            query="Test query password=TopSecretValue123",
            mode=ExecutionMode.SIMULATION,
            platform=PlatformType.EUREX_T7,
            status=TaskStatus.COMPLETED,
            success=True,
            summary="Verified test execution",
            generated_order_ids=["T7-1055"],
            downloads=[ver],
        )
        json_path, html_path = generate_execution_report(res, self.tmp_path / "reports", write_html=True)
        self.assertTrue(json_path.exists())
        assert html_path is not None and html_path.exists()
        self.assertNotIn("TopSecretValue123", json_path.read_text(encoding="utf-8"))
        self.assertNotIn("TopSecretValue123", html_path.read_text(encoding="utf-8"))

    def test_adapter_registry_detection(self) -> None:
        registry = create_default_registry()
        self.assertEqual(registry.detect("Show open FGBL orders on T7").platform_type, PlatformType.EUREX_T7)
        self.assertEqual(registry.detect("Find black Nike shoes under ₹5,000, size 9").platform_type, PlatformType.ECOMMERCE)


if __name__ == "__main__":
    unittest.main()
