"""
agent_t7_eurex.py
-----------------
Starts the local Eurex T7 Trader GUI sample website (http://127.0.0.1:8765)
and drives it using browser-use + Gemini.

Usage:
    python agent_t7_eurex.py
    python agent_t7_eurex.py --headless --no-pause
"""

import argparse
import functools
import http.server
import socketserver
import threading
from pathlib import Path
from dotenv import load_dotenv
from browser_use import Agent, Browser, ChatGoogle

load_dotenv()

DEMO_DIR = Path(__file__).resolve().parent / "t7_eurex_demo"


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass  # keep terminal output clean for agent logs


def start_demo_server(port: int = 8765):
    handler = functools.partial(QuietHandler, directory=str(DEMO_DIR))
    socketserver.TCPServer.allow_reuse_address = True
    server = socketserver.TCPServer(("127.0.0.1", port), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def main():
    parser = argparse.ArgumentParser(description="Run browser-use on the local Eurex T7 Trader GUI sample app.")
    parser.add_argument("--port", type=int, default=8765, help="Local port for the T7 demo web app")
    parser.add_argument("--headless", action="store_true", help="Run Chromium in headless mode")
    parser.add_argument("--no-pause", action="store_true", help="Exit immediately without waiting for Enter")
    args = parser.parse_args()

    server = start_demo_server(args.port)
    url = f"http://127.0.0.1:{args.port}/"
    print(f"🏦 Eurex T7 Trader GUI demo running at: {url}")

    try:
        agent = Agent(
            task=(
                f"Open {url} using new_tab(). Use js (with return) or browser clicks to: "
                "1) read the 'FGBL Dec26' Bid and Ask prices from Market View, "
                "2) in Order Entry, select 'FGBL Dec26' in #oe-product, set Side to 'Buy', "
                "Order Type to 'Limit', Limit / Price to 132.40, TotQty to 15, "
                "Account to 'A1', ClientID to 'CL-99881', "
                "3) click 'Submit Order' (#btn-submit-order), "
                "4) verify and return the confirmation message (#oe-status), the new row in Open Orders (#orders-tbody), "
                "and the FGBL Dec26 Bid/Ask prices."
            ),
            llm=ChatGoogle("gemini-3.5-flash-lite"),
            browser=Browser("chromium", headless=args.headless, keep_alive=not args.no_pause),
            workspace=str(Path(__file__).resolve().parent / "t7_work"),
            reasoning="medium",
        )
        result = agent.run_sync(max_steps=20)
        print("\n✅ Task Complete!")
        print("=" * 50)
        print("Status:", result.status)
        print("Steps:", result.number_of_steps())
        print("Result:\n", result.final_result())
        print("Workspace:", agent.workspace)

        if not args.no_pause:
            input("\nPress Enter to close the browser and stop the T7 demo server...")
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
