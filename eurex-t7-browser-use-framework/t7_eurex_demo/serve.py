"""
serve.py
--------
Serves the local Eurex T7 Trader GUI sample website on http://127.0.0.1:8765
for standalone viewing or browser-use automation testing.

Usage:
    python t7_eurex_demo/serve.py
"""

import functools
import http.server
import socketserver
from pathlib import Path

PORT = 8765
DEMO_DIR = Path(__file__).resolve().parent


def main():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(DEMO_DIR))
    socketserver.TCPServer.allow_reuse_address = True
    with socketserver.TCPServer(("127.0.0.1", PORT), handler) as server:
        print(f"🏦 Eurex T7 Trader GUI sample running at http://127.0.0.1:{PORT}/")
        print("Press Ctrl+C to stop.")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nStopped.")


if __name__ == "__main__":
    main()
