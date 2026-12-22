"""
run.py
------
Primary launcher for the Autonomous Browser Automation Framework.

By default, launches the interactive natural-language CLI (`main.py`).
Pass `--legacy` to access the original standalone example scripts.

Usage:
    python run.py
    python run.py --legacy
"""

from __future__ import annotations

import asyncio
import os
import sys

from config import has_configured_api_key, load_config


def print_banner() -> None:
    print("""
╔══════════════════════════════════════════════════════════╗
║   Autonomous Browser Automation — Eurex T7 Framework     ║
╚══════════════════════════════════════════════════════════╝
""")


def print_legacy_menu() -> None:
    print("Choose a legacy script to run:\n")
    print("  [1] Basic Search Agent     — Google search + summarize")
    print("  [2] Web Scraper Agent      — Scrape Hacker News / GitHub")
    print("  [3] Form Automation Agent  — Fill forms & login flows")
    print("  [4] Custom Actions Agent   — Agent with custom Python tools")
    print("  [5] Multi-Tab Agent        — Research across multiple tabs")
    print("  [6] Eurex T7 Trader GUI    — Local T7 demo + order automation")
    print("  [7] Eurex T7 QA Suite      — Upgraded qa_t7_eurex.py")
    print("  [0] Exit\n")


async def run_legacy_agent(choice: str) -> None:
    if choice == "1":
        from agent_basic import main as entry
    elif choice == "2":
        from agent_scraper import main as entry
    elif choice == "3":
        from agent_form import main as entry
    elif choice == "4":
        from agent_custom_actions import main as entry
    elif choice == "5":
        from agent_multi_tab import main as entry
    elif choice == "6":
        from agent_t7_eurex import main as entry
        await asyncio.to_thread(entry)
        return
    elif choice == "7":
        from qa_t7_eurex import main as entry
        await asyncio.to_thread(entry)
        return
    else:
        print("Invalid choice.")
        return

    await entry()


def check_env() -> None:
    """Check that .env exists and has at least one usable API key."""
    if not os.path.exists(".env"):
        print("WARNING: No .env file found. Copy .env.example to .env and add your API key.\n")
        sys.exit(1)
    cfg = load_config()
    if not has_configured_api_key(cfg):
        print("WARNING: No valid API key found in .env. Please add at least one LLM API key.\n")
        sys.exit(1)


def main() -> None:
    if "--legacy" in sys.argv:
        sys.argv.remove("--legacy")
        print_banner()
        check_env()
        print_legacy_menu()
        choice = input("Enter your choice (0-7): ").strip()
        if choice == "0":
            print("Goodbye!")
            return
        asyncio.run(run_legacy_agent(choice))
        return

    # Default: launch the natural-language autonomous CLI
    from main import main as nl_main

    nl_main()


if __name__ == "__main__":
    main()
