"""Interactive natural-language CLI for the Autonomous Browser Automation Framework.

Usage:
    python main.py
    python main.py --query "Show all open FGBL orders" --mode simulation --headless
    python main.py --mode simulation --headless
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from agents.orchestrator import Orchestrator
from config import ExecutionMode, has_configured_api_key, load_config
from models.execution_plan import ExecutionPlan
from models.execution_result import ExecutionResult, TaskStatus
from models.intent import ExecutionIntent


def _looks_like_shell_input(text: str) -> str | None:
    """Detect accidental PowerShell commands or comment lines pasted into the NL prompt."""
    stripped = text.strip()
    if stripped.startswith("#"):
        return "That looks like a comment line, not a natural-language task. Enter a plain-English request (or /help)."
    lower = stripped.lower()
    shell_prefixes = (
        ".\\.venv\\",
        "./.venv/",
        "python ",
        "python.exe ",
        "cd ",
        "pip ",
        "pytest ",
        "uvicorn ",
        "powershell ",
    )
    if any(lower.startswith(prefix) for prefix in shell_prefixes):
        return (
            "That looks like a PowerShell command pasted inside the interactive CLI prompt. "
            "Type `/quit` first to run it in PowerShell, or type a plain-English task directly "
            '(e.g., `Show all open FGBL orders`).'
        )
    return None


def _print_banner(mode: ExecutionMode, headless: bool, model: str) -> None:
    print("=" * 68)
    print("  Autonomous Browser Automation Framework — Eurex T7 & Extensible")
    print("=" * 68)
    print(f"  Mode: {mode.value}  |  Headless: {headless}  |  Model: {model}")
    print("  Commands: /mode dry_run|simulation|live  /headless on|off")
    print("            /status  /history  /export  /stop  /reset-stop")
    print("            /reset-context  /demo  /shop-demo  /help  /quit")
    print("  Tip: Enter plain English directly (or type /quit before running shell commands).")
    print("=" * 68)


def _display_intent(intent: ExecutionIntent) -> None:
    print("\n[1] Recognized Intent")
    print(f"    Platform : {intent.platform.value}")
    print(f"    Action   : {intent.action_type.value}  (risk={intent.risk_classification.value})")
    print(f"    Entity   : {intent.target_entity or '-'}")
    print(f"    Mode     : {intent.execution_environment.value}")
    tx = intent.transaction_parameters.model_dump(exclude_none=True)
    if tx:
        print(f"    Tx Params: {json.dumps(tx)}")
    if intent.filters:
        print(f"    Filters  : {json.dumps(intent.filters)}")
    if intent.reference_to_previous:
        print(f"    Ref Prev : {intent.reference_to_previous}")
    if intent.requires_clarification:
        print(f"    Missing  : {intent.missing_mandatory_info}")
        print(f"    Ambiguous: {intent.ambiguities}")


def _display_plan(plan: ExecutionPlan) -> None:
    print(f"\n[2] Generated Execution Plan ({plan.plan_id}, rev {plan.revision})")
    for i, step in enumerate(plan.steps, 1):
        tag = " [COMMIT]" if step.is_commit_step else ""
        print(f"    {i}. {step.step_id}{tag}: {step.objective}")


def _display_step(line: str) -> None:
    print(f"    [live] {line}")


def _display_result(result: ExecutionResult) -> None:
    print("\n" + "-" * 68)
    print(f"[Result] Status: {result.status.value.upper()} | Verified Success: {result.success} | Duration: {result.duration_s:.2f}s | Steps: {result.steps_taken}")
    print(f"         Summary: {result.summary}")
    if result.generated_order_ids:
        print(f"         Generated Order IDs: {', '.join(result.generated_order_ids)}")
    if result.generated_trade_ids:
        print(f"         Generated Trade IDs: {', '.join(result.generated_trade_ids)}")
    if result.quotes:
        print(f"         Quotes ({len(result.quotes)}):")
        for q in result.quotes[:5]:
            print(f"           - {q.contract}: Bid={q.bid} / Ask={q.ask} / LTP={q.ltp}")
    if result.orders:
        print(f"         Open Orders ({len(result.orders)}):")
        for o in result.orders[:8]:
            print(f"           - {o.order_id} | {o.side} {o.qty} {o.contract} @ {o.price} | {o.account} | {o.status.value}")
    if result.cart_summary:
        cs = result.cart_summary
        print(f"         Cart Summary: items={len(cs.items)}, subtotal={cs.subtotal}, shipping={cs.shipping}, tax={cs.tax}, total={cs.total_cost} {cs.currency}, delivery={cs.delivery_estimate}")
    if result.downloads:
        print("         Downloads:")
        for d in result.downloads:
            print(f"           - {d.filename}: valid={d.valid}, rows={d.row_count}, headers={d.headers}")
    if result.validation_results:
        print("         Validation Assertions:")
        for c in result.validation_results:
            mark = "PASS" if c.passed else "FAIL"
            print(f"           [{mark}] {c.name}: {c.detail}")
    if result.pending_questions:
        print("         Clarification Needed:")
        for q in result.pending_questions:
            print(f"           ? {q}")
    if result.warnings:
        for w in result.warnings:
            print(f"         [WARN] {w}")
    if result.errors:
        for e in result.errors:
            print(f"         [ERROR] {e}")
    if result.report_json_path:
        print(f"         JSON Report: {result.report_json_path}")
    if result.report_html_path:
        print(f"         HTML Report: {result.report_html_path}")
    print("-" * 68)


def _interactive_confirm(summary: str) -> bool:
    print("\n" + "!" * 68)
    print("  FINAL USER CONFIRMATION REQUIRED")
    print("!" * 68)
    print(summary)
    print("-" * 68)
    ans = input("Type CONFIRM to proceed, anything else to cancel: ").strip()
    return ans == "CONFIRM"


def _interactive_pause(reason: str, instructions: str) -> bool:
    print("\n" + "*" * 68)
    print(f"  MANUAL INTERVENTION REQUIRED ({reason.upper()})")
    print("*" * 68)
    print(instructions)
    ans = input("Complete the step in the browser window, then press Enter to resume (or type 'abort'): ").strip().lower()
    return ans != "abort"


async def _run_interactive(args: argparse.Namespace) -> int:
    cfg = load_config()
    mode = ExecutionMode(args.mode.upper()) if args.mode else cfg.safety.default_mode
    headless = args.headless if args.headless is not None else cfg.browser.headless
    orch = Orchestrator(cfg)

    if not has_configured_api_key(cfg) and not args.no_llm:
        print("WARNING: No valid LLM API key found in .env (e.g., GOOGLE_API_KEY).")
        print("Copy .env.example to .env and configure your key before running natural language queries.")
        return 1

    # One-shot mode
    if args.query:
        confirm_cb = _interactive_confirm if (sys.stdin.isatty() and not args.non_interactive) else None
        pause_cb = _interactive_pause if (sys.stdin.isatty() and not args.non_interactive) else None
        try:
            res = await orch.process_query(
                args.query,
                mode=mode,
                headless=headless,
                target_url_override=args.url,
                use_llm_parser=not args.no_llm,
                confirm_cb=confirm_cb,
                pause_cb=pause_cb,
                on_intent=_display_intent,
                on_plan=_display_plan,
                on_step=None,  # browser_use already logs live INFO lines to console
            )
            _display_result(res)
            return 0 if res.success or res.status in {TaskStatus.CLARIFICATION_NEEDED, TaskStatus.AWAITING_CONFIRMATION} else 1
        finally:
            orch.stop_demos()

    _print_banner(mode, headless, f"{cfg.llm.provider}:{cfg.llm.model}")
    try:
        while True:
            try:
                user_input = input(f"\n[{mode.value}] > ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\nExiting.")
                break
            if not user_input:
                continue

            shell_hint = _looks_like_shell_input(user_input)
            if shell_hint:
                print(f"[INFO] {shell_hint}")
                continue

            if user_input.startswith("/"):
                parts = user_input.split(maxsplit=1)
                cmd = parts[0].lower()
                arg = parts[1].strip() if len(parts) > 1 else ""
                if cmd in {"/quit", "/exit"}:
                    break
                if cmd == "/help":
                    _print_banner(mode, headless, f"{cfg.llm.provider}:{cfg.llm.model}")
                elif cmd == "/mode":
                    try:
                        mode = ExecutionMode(arg.upper())
                        print(f"Execution mode set to {mode.value}.")
                    except ValueError:
                        print("Valid modes: dry_run, simulation, live")
                elif cmd == "/headless":
                    if arg.lower() in {"on", "true", "1"}:
                        headless = True
                    elif arg.lower() in {"off", "false", "0"}:
                        headless = False
                    print(f"Headless mode: {headless}")
                elif cmd == "/status":
                    print(f"Mode={mode.value} | Headless={headless} | Stopped={orch.safety_guard.is_stopped()}")
                    print(orch.context.build_prompt_summary())
                elif cmd == "/history":
                    if not orch.context.task_history:
                        print("No tasks executed yet in this session.")
                    else:
                        for item in orch.context.task_history:
                            print(f"  - {item['task_id']} [{item['status']}] {item['query']} (orders={item['order_ids']})")
                elif cmd == "/export":
                    out = orch.context.persist()
                    print(f"Session context exported to: {out}")
                elif cmd == "/stop":
                    orch.trigger_stop("Operator issued /stop command")
                    print("EMERGENCY STOP ACTIVATED.")
                elif cmd == "/reset-stop":
                    orch.reset_stop()
                    print("Emergency stop cleared.")
                elif cmd == "/reset-context":
                    orch.context.reset()
                    print("Conversational context cleared.")
                elif cmd == "/demo":
                    url = orch.start_t7_demo()
                    print(f"Eurex T7 demo running at {url}")
                elif cmd == "/shop-demo":
                    url = orch.start_ecommerce_demo()
                    print(f"E-commerce demo running at {url}")
                else:
                    print(f"Unknown command: {cmd}. Type /help.")
                continue

            res = await orch.process_query(
                user_input,
                mode=mode,
                headless=headless,
                target_url_override=args.url,
                use_llm_parser=not args.no_llm,
                confirm_cb=_interactive_confirm,
                pause_cb=_interactive_pause,
                on_intent=_display_intent,
                on_plan=_display_plan,
                on_step=None,  # browser_use already logs live INFO lines to console
            )
            _display_result(res)
    finally:
        orch.stop_demos()
    return 0


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Autonomous Natural Language Browser Automation Framework")
    parser.add_argument("--query", type=str, help="Run a single natural language query and exit")
    parser.add_argument("--mode", choices=["dry_run", "simulation", "live"], help="Override EXECUTION_MODE")
    parser.add_argument("--headless", action=argparse.BooleanOptionalAction, default=None, help="Run browser headless/headed")
    parser.add_argument("--url", type=str, default=None, help="Explicit target URL override")
    parser.add_argument("--no-llm", action="store_true", help="Use offline heuristic intent parser instead of LLM")
    parser.add_argument("--non-interactive", action="store_true", help="Fail closed on confirmation/manual-auth prompts")
    return parser


def main() -> None:
    parser = build_arg_parser()
    args = parser.parse_args()
    raise SystemExit(asyncio.run(_run_interactive(args)))


if __name__ == "__main__":
    main()
