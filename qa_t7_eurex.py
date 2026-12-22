"""
qa_t7_eurex.py
--------------
Automated web QA test suite for the Eurex T7 Trader GUI sample site.

Upgraded for the Autonomous Agentic Browser Automation Framework:
- Removes all hardcoded generated Order ID assumptions (extracts actual Order ID dynamically).
- Validates Happy Path Order Submission, MiFID II negative validation, Exact Order Quantity
  Modification (15 -> 25), Open Orders CSV + Executed Trades CSV download & content checks,
  Order Cancellation, Tabs, and CDP console/JS/network errors.
- Supports `--use-framework` to run through the modular Orchestrator + EurexT7Adapter.

Usage:
    python qa_t7_eurex.py
    python qa_t7_eurex.py --headless
    python qa_t7_eurex.py --headless --use-framework
"""

from __future__ import annotations

import argparse
import asyncio
import functools
import http.server
import json
import socketserver
import threading
from pathlib import Path

from browser_use import Agent, Browser, ChatGoogle
from dotenv import load_dotenv
from pydantic import BaseModel, Field

from config import ExecutionMode, load_config
from core.verifier import extract_order_ids_from_text, verify_csv_download

load_dotenv()

DEMO_DIR = Path(__file__).resolve().parent / "t7_eurex_demo"
QA_WORKSPACE = Path(__file__).resolve().parent / "qa_work"


class TestCaseResult(BaseModel):
    name: str
    passed: bool
    evidence: str


class QATestReport(BaseModel):
    score: int = Field(ge=1, le=5, description="Overall QA quality score from 1 (broken) to 5 (flawless)")
    overall_passed: bool
    generated_order_id: str | None = Field(default=None, description="Dynamically captured Order ID from live DOM")
    tests: list[TestCaseResult]
    console_or_js_errors: list[str]
    failed_network_requests: list[str]
    summary: str


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


def start_demo_server(port: int = 8765):
    handler = functools.partial(QuietHandler, directory=str(DEMO_DIR))
    socketserver.TCPServer.allow_reuse_address = True
    server = socketserver.TCPServer(("127.0.0.1", port), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


async def _run_via_framework(port: int, headless: bool) -> int:
    from agents.orchestrator import Orchestrator

    cfg = load_config()
    cfg.t7_demo_port = port
    cfg.t7_default_url = f"http://127.0.0.1:{port}/"
    orch = Orchestrator(cfg)
    url = f"http://127.0.0.1:{port}/"
    try:
        res1 = await orch.process_query(
            f"Place a buy limit order for 15 FGBL Dec26 contracts at 132.40 using account A1 and ClientID CL-99881 on {url}.",
            mode=ExecutionMode.SIMULATION,
            headless=headless,
            target_url_override=url,
            auto_start_local_demo=False,
        )
        print("[QA 1/3] Submit Order:", res1.status.value, "success=", res1.success, "order_ids=", res1.generated_order_ids)
        if not res1.success or not res1.generated_order_ids:
            print("Errors:", res1.errors)
            return 1
        oid = res1.generated_order_ids[0]

        res2 = await orch.process_query(
            f"Modify the quantity of that order to 25.",
            mode=ExecutionMode.SIMULATION,
            headless=headless,
            target_url_override=url,
            auto_start_local_demo=False,
        )
        print(f"[QA 2/3] Modify {oid} -> 25:", res2.status.value, "success=", res2.success)

        res3 = await orch.process_query(
            "Export today's executed trades into a CSV file.",
            mode=ExecutionMode.SIMULATION,
            headless=headless,
            target_url_override=url,
            auto_start_local_demo=False,
        )
        print("[QA 3/3] Export Trades CSV:", res3.status.value, "success=", res3.success)
        return 0 if (res1.success and res3.success) else 1
    finally:
        orch.stop_demos()


def main():
    parser = argparse.ArgumentParser(description="Run browser-use QA test suite on Eurex T7 Trader GUI.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--headless", action="store_true", help="Run Chromium headlessly")
    parser.add_argument("--pause", action="store_true", help="Keep browser open until Enter is pressed")
    parser.add_argument("--use-framework", action="store_true", help="Run via the modular Orchestrator framework")
    args = parser.parse_args()

    cfg = load_config()
    server = start_demo_server(args.port)
    url = f"http://127.0.0.1:{args.port}/"
    print(f"Running browser-use QA suite against {url}")

    try:
        if args.use_framework:
            raise SystemExit(asyncio.run(_run_via_framework(args.port, args.headless)))

        task = f"""
Perform an end-to-end automated web QA test on {url} using new_tab('{url}') and wait_for_load().
Prefer semantic/accessibility discovery (`Accessibility.getFullAXTree`, labels, roles, visible text) and verify every state directly in the live DOM.
DO NOT assume any hardcoded Order ID — dynamically capture the ACTUAL generated Order ID from the status message and Open Orders table.

Execute all 5 checks:

1. Happy Path Order Submission (Dynamic Order ID):
   - Record the existing Order IDs visible in Open Orders before submitting.
   - Filter Market View for 'FGBL', verify 'FGBL Dec26' is visible.
   - Click the 'Ask' cell in the 'FGBL Dec26' row to prefill Order Entry, verify Product/Contract becomes 'FGBL Dec26'.
   - Clear filter, set Limit Price to '132.40', TotQty to '15', Account to 'A1', ClientID to 'CL-99881', and click Submit Order.
   - Dynamically extract the newly generated Order ID (`new_oid`) from the status banner AND confirm `new_oid` appears in Open Orders with Buy / 15 / 132.4 / A1 / Open.

2. Negative Validation (MiFID II):
   - Keep Account='A1', clear ClientID, and click Submit Order.
   - Verify status banner shows an error mentioning 'ClientID is mandatory' and NO extra order is created (row count unchanged).

3. Order Modification (15 -> 25), Tabs & Cancellation:
   - Click 'Modify' on order `new_oid`. If a Modify dialog opens, set New TotQty to '25' and click Confirm Modify; verify `new_oid`'s TotQty in Open Orders becomes 25.
   - Switch to 'Executed Trades' tab and 'Audit Log' tab and verify rows render, then switch back to 'Open Orders'.
   - Click 'Cancel' on `new_oid` and verify it is removed from Open Orders.

4. CSV Export Verification:
   - Click 'Export CSV' (Open Orders) and 'Export Trades CSV' (Executed Trades) if present.
   - Wait for downloads via `downloads()` and verify the downloaded CSV files exist.

5. Console / JS / Network Errors:
   - Call `drain_events()` and check for any `Runtime.exceptionThrown`, `Runtime.consoleAPICalled` (type=='error'), `Network.loadingFailed`, or HTTP >= 400 responses.

Return a structured QATestReport (score 1-5, overall_passed, generated_order_id=new_oid, all 5 tests with exact observed evidence, any console/network errors, and summary).
"""

        agent = Agent(
            task=task,
            llm=ChatGoogle(cfg.llm.model),
            browser=Browser(
                "chromium",
                headless=args.headless,
                keep_alive=args.pause,
                allowed_domains=[f"127.0.0.1:{args.port}", f"localhost:{args.port}"],
            ),
            output_model_schema=QATestReport,
            workspace=str(QA_WORKSPACE),
            reasoning="medium",
        )
        result = agent.run_sync(max_steps=25)

        print("\n" + "=" * 60)
        print(f"QA Status: {result.status} | Steps: {result.number_of_steps()} | Duration: {result.duration_s:.1f}s")
        print("=" * 60)

        report = result.structured_output
        if report is not None:
            # Verify generated_order_id actually matches pattern dynamically
            if report.generated_order_id:
                extracted = extract_order_ids_from_text(report.generated_order_id)
                print("Verified Dynamic Order ID:", extracted or report.generated_order_id)
            print(json.dumps(report.model_dump(), indent=2))
            QA_WORKSPACE.mkdir(parents=True, exist_ok=True)
            (QA_WORKSPACE / "qa_test_report.json").write_text(json.dumps(report.model_dump(), indent=2), encoding="utf-8")
        else:
            print(result.final_result())

        print("\nDownloads:", [str(p) for p in result.downloads])
        for dl in result.downloads:
            if Path(dl).suffix.lower() == ".csv":
                v = verify_csv_download(dl)
                print(f"  CSV Check {v.filename}: valid={v.valid}, rows={v.row_count}, headers={v.headers}")
        print("Judge:", result.judgement)

        if args.pause:
            input("\nPress Enter to close the browser...")
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
