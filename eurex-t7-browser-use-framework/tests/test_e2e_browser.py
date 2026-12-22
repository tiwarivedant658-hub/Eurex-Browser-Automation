"""End-to-end Chromium browser tests powered by browser-use 1.0.10 + Gemini + local demos.

Verifies real live browser behavior:
1. Eurex T7 simulated order entry with dynamic Order ID capture (no hardcoding).
2. DRY_RUN CDP DOM commit blocker physically prevents order submission.
3. Selector-drift recovery (renamed CSS IDs) via semantic Accessibility tree discovery.
4. E-commerce search/filter/compare/cart preparation stopping before purchase without confirmation.
5. Executed trades CSV download and validation on disk.
6. Live confirmation gate blocks unconfirmed LIVE mutation before starting browser.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from agents.orchestrator import Orchestrator
from config import ExecutionMode, has_configured_api_key, load_config
from core.executor import LocalDemoServer
from models.execution_result import TaskStatus


class TestE2EBrowserFramework(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        if os.getenv("SKIP_E2E_TESTS", "").lower() == "true":
            self.skipTest("SKIP_E2E_TESTS=true")
        self.cfg = load_config()
        if not has_configured_api_key(self.cfg):
            self.skipTest("No LLM API key configured")
        self.tmp = tempfile.TemporaryDirectory()
        tmp_path = Path(self.tmp.name)
        self.cfg.reports_dir = tmp_path / "reports"
        self.cfg.logs_dir = tmp_path / "logs"
        self.cfg.profiles_dir = tmp_path / "profiles"
        self.cfg.workspaces_dir = tmp_path / "workspaces"
        self.cfg.safety.tx_journal_path = tmp_path / "tx_journal.json"
        self.cfg.safety.stop_sentinel_path = tmp_path / ".emergency_stop"
        self.cfg.browser.headless = True
        self.cfg.browser.judge = False  # faster E2E runs; deterministic verifier is primary
        self.cfg.browser.max_steps = 25
        self.cfg.browser.timeout_s = 180.0
        self.cfg.t7_demo_port = 18765
        self.cfg.ecommerce_demo_port = 18766
        self.cfg.t7_default_url = "http://127.0.0.1:18765/"
        self.cfg.ecommerce_default_url = "http://127.0.0.1:18766/"
        self.cfg.safety.simulation_allowed_origins = [
            "http://127.0.0.1:18765",
            "http://localhost:18765",
            "http://127.0.0.1:18766",
            "http://localhost:18766",
            "http://127.0.0.1:18767",
        ]
        self.cfg.safety.live_allowed_domains = ["https://authorized-live.example.com"]
        self.cfg.ensure_dirs()
        self.orch = Orchestrator(self.cfg)

    async def asyncTearDown(self) -> None:
        if hasattr(self, "orch"):
            self.orch.stop_demos()
        if hasattr(self, "tmp"):
            self.tmp.cleanup()

    async def test_live_unconfirmed_action_cannot_bypass_gate(self) -> None:
        res = await self.orch.process_query(
            "Place a buy limit order for 5 FGBL Dec26 contracts at 132.40 using account A1 and ClientID CL-99881 on https://authorized-live.example.com/.",
            mode=ExecutionMode.LIVE,
            headless=True,
            use_llm_parser=False,
            auto_start_local_demo=False,
            confirm_cb=None,
        )
        self.assertEqual(res.status, TaskStatus.AWAITING_CONFIRMATION)
        self.assertFalse(res.success)

    async def test_t7_simulation_order_and_dynamic_id_and_csv_export(self) -> None:
        url = self.orch.start_t7_demo()

        # 1. Place simulated buy limit order & dynamically extract generated order ID
        res_order = await self.orch.process_query(
            f"Place a buy limit order for 15 FGBL Dec26 contracts at 132.40 using account A1 and ClientID CL-99881 on {url}.",
            mode=ExecutionMode.SIMULATION,
            headless=True,
            target_url_override=url,
            use_llm_parser=True,
            auto_start_local_demo=False,
        )
        self.assertTrue(res_order.success, f"Order failed: {res_order.errors} | {res_order.validation_results}")
        self.assertTrue(res_order.generated_order_ids, f"No dynamic order ID captured: {res_order.summary}")
        self.assertTrue(Path(res_order.report_json_path or "").exists())

        # 2. Export executed trades CSV and verify downloaded file on disk
        res_csv = await self.orch.process_query(
            f"Export today's executed trades into a CSV file on {url}.",
            mode=ExecutionMode.SIMULATION,
            headless=True,
            target_url_override=url,
            use_llm_parser=False,
            auto_start_local_demo=False,
        )
        self.assertTrue(res_csv.success, f"CSV export failed: {res_csv.errors} | {res_csv.validation_results}")
        self.assertTrue(any(d.valid and d.row_count >= 1 for d in res_csv.downloads), f"Downloads: {res_csv.downloads}")

    async def test_t7_dry_run_blocks_commit(self) -> None:
        url = self.orch.start_t7_demo()
        res = await self.orch.process_query(
            f"Place a buy limit order for 15 FGBL Dec26 contracts at 132.40 using account A1 and ClientID CL-99881 on {url}.",
            mode=ExecutionMode.DRY_RUN,
            headless=True,
            target_url_override=url,
            use_llm_parser=False,
            auto_start_local_demo=False,
        )
        self.assertFalse(res.generated_order_ids, f"DRY_RUN should never commit an order: {res.generated_order_ids}")
        self.assertFalse(res.generated_trade_ids, f"DRY_RUN should never commit a trade: {res.generated_trade_ids}")
        self.assertTrue(any(c.name == "dry_run_no_commit" and c.passed for c in res.validation_results))

    async def test_t7_selector_drift_semantic_recovery(self) -> None:
        # Serve a copy of the T7 demo with every CSS ID renamed to prove zero reliance on hardcoded IDs
        drift_dir = Path(self.tmp.name) / "drifted_t7"
        drift_dir.mkdir(parents=True, exist_ok=True)
        html = (self.cfg.t7_demo_dir / "index.html").read_text(encoding="utf-8")
        for old_id, new_id in [
            ("market-search", "mv-filter-box-v2"),
            ("oe-product", "order-instrument-sel-v2"),
            ("oe-price", "order-limit-px-v2"),
            ("oe-qty", "order-quantity-v2"),
            ("oe-account", "order-acct-v2"),
            ("oe-client-id", "mifid-client-ref-v2"),
            ("btn-submit-order", "submit-entry-action-v2"),
            ("oe-status", "entry-banner-msg-v2"),
            ("orders-tbody", "working-orders-rows-v2"),
        ]:
            html = html.replace(old_id, new_id)
        (drift_dir / "index.html").write_text(html, encoding="utf-8")

        drift_server = LocalDemoServer(drift_dir, 18767)
        drift_url = drift_server.start()
        try:
            res = await self.orch.process_query(
                f"Read the Bid and Ask prices for FGBL Dec26 on {drift_url}.",
                mode=ExecutionMode.DRY_RUN,
                headless=True,
                target_url_override=drift_url,
                use_llm_parser=False,
                auto_start_local_demo=False,
            )
            self.assertTrue(res.success, f"Selector drift recovery failed: {res.errors} | {res.validation_results}")
            self.assertTrue(any("FGBL" in q.contract for q in res.quotes), f"Quotes: {res.quotes}")
        finally:
            drift_server.stop()

    async def test_ecommerce_checkout_prep_without_unconfirmed_purchase(self) -> None:
        shop_url = self.orch.start_ecommerce_demo()
        res = await self.orch.process_query(
            f"Find black Nike shoes under ₹5,000, size 9, and purchase them on {shop_url}.",
            mode=ExecutionMode.SIMULATION,
            headless=True,
            target_url_override=shop_url,
            use_llm_parser=False,
            auto_start_local_demo=False,
            confirm_cb=lambda summary: False,  # User declines real-money purchase
        )
        self.assertTrue(res.products, f"No products observed: {res.errors} | summary={res.summary} | checks={res.validation_results}")
        self.assertIsNotNone(res.cart_summary, f"Cart summary missing: {res.summary}")
        self.assertFalse(res.cart_summary.purchase_completed, "Purchase MUST NOT complete when user declines!")
        self.assertTrue(
            any(c.name == "purchase_confirmation_enforced" and c.passed for c in res.validation_results)
        )


if __name__ == "__main__":
    unittest.main()
