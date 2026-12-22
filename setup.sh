#!/usr/bin/env bash
# setup.sh — One-command setup for macOS / Linux
set -euo pipefail

echo "Setting up Autonomous Browser Automation Framework (Eurex T7)..."

PYTHON_BIN="${PYTHON_BIN:-python3}"

echo
echo "[1/5] Preparing virtual environment..."
if [ ! -d ".venv" ]; then
  "$PYTHON_BIN" -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate

echo
echo "[2/5] Installing Python packages..."
pip install --upgrade pip
pip install -r requirements.txt

echo
echo "[3/5] Installing Playwright Chromium browser..."
python -m playwright install chromium

echo
echo "[4/5] Creating runtime directories..."
mkdir -p reports logs logs/sessions profiles workspaces

if [ ! -f ".env" ]; then
  echo
  echo "[5/5] Creating .env from template..."
  cp .env.example .env
  echo "  .env created. Please open it and add your GOOGLE_API_KEY."
else
  echo
  echo "[5/5] .env already exists. Skipping."
fi

echo
echo "Setup complete!"
echo "  Interactive NL CLI : python main.py  (or: python run.py)"
echo "  Legacy menu        : python run.py --legacy"
echo "  Run unit tests     : SKIP_LLM_TESTS=true python -m unittest tests.test_safety_guard tests.test_intent_parser tests.test_planner_and_context tests.test_tools_and_verifier -v"
