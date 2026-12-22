# Autonomous Browser Automation Framework (Eurex T7 & Web Apps)

Talk to your browser in **plain English** — no coding selectors, XPath, or step-by-step click scripts needed.

This project uses **[`browser-use`](https://github.com/browser-use/browser-use) (`1.0.10`)** and **Google Gemini** to read your goal, make a safe step-by-step plan, click and type inside a real Chromium browser, double-check that everything actually worked, and save a clear report.

It comes with two ready-to-use local practice apps so you can try everything safely without risking real money:
1. **Eurex T7 Trader GUI Sandbox** (`http://127.0.0.1:8765/`) — futures/options trading screen
2. **DemoStore E-Commerce Sandbox** (`http://127.0.0.1:8766/`) — online shopping storefront

---

## Visual Preview

### 1. Eurex T7 Trader GUI Sandbox (`http://127.0.0.1:8765/`)
Market View (live Bid/Ask quotes & order book depth), Order Entry (with MiFID II `ClientID` field), and Open Orders / Executed Trades / Audit Log blotter.

![Eurex T7 Trader GUI Preview](docs/screenshots/t7_trader_gui.png)

### 2. Exact Order Modification Modal & Confirmation Banner
When the agent submits a simulated order, it reads the **actual Order ID** created on screen (never hardcoded). Clicking **Modify** opens a dialog to change the exact quantity or price (for example, `15 → 25`).

![Eurex T7 Order Modification Modal](docs/screenshots/t7_modify_modal.png)

### 3. Extensible E-Commerce Sandbox (`http://127.0.0.1:8766/`)
Shows how the same AI engine works on completely different websites: it searches, applies filters (brand, color, size, budget), skips out-of-stock items, adds the best match to the cart, calculates total cost, and **stops to ask you before buying**.

![DemoStore E-Commerce Preview](docs/screenshots/ecommerce_demo.png)

### 4. Auto-Generated HTML & JSON Execution Report
After every run, the framework saves a readable report in `reports/` with pass/fail checks, exact observed results, and secrets automatically hidden.

![Execution Report Preview](docs/screenshots/execution_report.png)

---

## How It Works (In Simple Steps)

```mermaid
flowchart LR
    A["You type plain English"] --> B["1. Understand Intent\n(checks missing details)"]
    B --> C["2. Safety Check\n(DRY_RUN / SIM / LIVE)"]
    C --> D["3. Make a Plan\n(step-by-step)"]
    D --> E["4. Drive Browser\n(click, type, download)"]
    E --> F["5. Verify & Report\n(real DOM check + HTML/JSON)"]
```

1. **Understand your request** — Turns plain English into structured details (platform, action, price, quantity, account, filters). If something important is missing (like price or MiFID II `ClientID`), it **asks you** instead of guessing.
2. **Enforce safety rules outside the AI** — Checks execution mode, allowed websites, quantity/budget limits, and duplicate orders *before* any button is clicked.
3. **Plan and adapt** — Builds a runtime plan. If a webpage changes its internal element IDs, the agent finds buttons and inputs by their **visible labels and accessibility roles** instead of crashing.
4. **Verify and report** — Never trusts the AI's word alone. It re-reads the webpage and downloaded CSV files, checks for browser/console errors, and writes a clean JSON + HTML report in `reports/`.

---

## Three Safety Modes

| Mode | What It Does | Best For |
|---|---|---|
| **`DRY_RUN`** *(default)* | Opens the page, fills fields, and checks rules — **cannot click Submit/Buy/Cancel** (blocked by both Python and the browser itself). | Exploring and testing safely |
| **`SIMULATION`** | Actually submits, modifies, cancels, and exports CSVs — **only on allowlisted local sandbox URLs** (`127.0.0.1:8765`, `127.0.0.1:8766`). | Practicing full workflows |
| **`LIVE`** | **Always pauses and asks you to type `CONFIRM`** before any real-money action, and only runs on domains listed in `LIVE_ALLOWED_DOMAINS`. | Authorized real platforms |

---

## Quick Start

### Step 1 — Clone & set up once

**Windows PowerShell:**
```powershell
git clone <your-repo-url>
cd <repo-folder>
.\setup.ps1
```

**macOS / Linux:**
```bash
git clone <your-repo-url>
cd <repo-folder>
bash setup.sh
```

This creates `.venv`, installs packages, downloads Chromium, creates folders (`reports`, `logs`, `profiles`, `workspaces`), and prepares `.env`.

Add your Gemini API key inside `.env`:
```env
GOOGLE_API_KEY=your_real_google_api_key
```

*(You can also switch `LLM_PROVIDER` to `openai`, `anthropic`, or `browser-use` in `.env`.)*

### Step 2 — Start the Assistant
Run this in **PowerShell**:
```powershell
.\.venv\Scripts\python.exe main.py
```

You will see a prompt like `[DRY_RUN] >`. Now type **plain English** (or `/` commands):

```text
/mode simulation
Show all open FGBL orders
Place a buy limit order for 15 FGBL Dec26 contracts at 132.40 using account A1 and ClientID CL-99881
Modify the first order's quantity to 25
Now cancel that order
Export today's executed trades into a CSV file
Find black Nike shoes under ₹5,000, size 9, and purchase them
```

> **Tip:** Type `/quit` first before pasting PowerShell commands (`python ...`, `cd ...`, etc.). If you forget, the CLI detects it locally and reminds you without calling the AI.

### Useful Commands Inside `main.py`

| Command | What It Does |
|---|---|
| `/mode dry_run` \| `/mode simulation` \| `/mode live` | Switch safety mode |
| `/headless on` \| `/headless off` | Hide or show the Chromium browser window |
| `/status` | See current mode, emergency stop status, and remembered orders |
| `/history` | View tasks you ran in this session |
| `/export` | Save session context to `logs/sessions/` |
| `/stop` / `/reset-stop` | Emergency stop / clear stop |
| `/reset-context` | Forget remembered orders/products from earlier turns |
| `/demo` | Start the Eurex T7 sandbox at `http://127.0.0.1:8765/` |
| `/shop-demo` | Start the DemoStore sandbox at `http://127.0.0.1:8766/` |
| `/quit` | Exit cleanly |

### Step 3 — Or Run a Single Command (One-Shot Mode)
Run this directly in **PowerShell**:
```powershell
# Ask one question and exit
.\.venv\Scripts\python.exe main.py --query "Show all open FGBL orders" --mode simulation --headless

# Run the upgraded Eurex T7 automated QA test suite
.\.venv\Scripts\python.exe qa_t7_eurex.py --headless --use-framework

# Open the old example scripts menu
.\.venv\Scripts\python.exe run.py --legacy
```

---

## What Each Folder Does

| Folder / File | Plain-English Purpose |
|---|---|
| `main.py` | The main chat-style CLI where you type plain-English requests |
| `run.py` | Launcher (opens `main.py`, or old scripts with `--legacy`) |
| `config.py` | Reads `.env` settings, safety limits, and LLM choice |
| `core/` | Brain & safety layer: intent parser, planner, browser manager, login/session helper, safety guard, verifier, memory |
| `adapters/` | Website-specific plug-ins (`eurex_t7.py` for T7 trading, `ecommerce.py` for shopping) — easy to add new sites |
| `tools/` | 13 deterministic helper actions (order validation, product comparison, cart math check, CSV verification, reports) |
| `models/` | Strict data blueprints (Pydantic) so AI inputs and outputs stay structured |
| `agents/` | Main orchestrator connecting everything together |
| `t7_eurex_demo/` | Local Eurex T7 practice trading website |
| `demos/ecommerce_demo/` | Local DemoStore practice shopping website |
| `docs/screenshots/` | Preview images used in this README |
| `reports/` | Saved HTML & JSON reports for every task |
| `logs/` | Redacted run logs & duplicate-order journal (`tx_journal.json`) |
| `tests/` | Automated unit, integration, and real Chromium browser tests |
| `qa_t7_eurex.py` | Full end-to-end QA suite for the T7 demo (no hardcoded Order IDs) |
| `api.py` | Optional FastAPI web API (`pip install fastapi uvicorn` → `uvicorn api:app --reload`) |
| `agent_*.py` | Original standalone demo scripts kept untouched |

---

## Safety & Privacy Built In

- **Never invents trading numbers** — If price, quantity, account, or `ClientID` is missing, it stops and asks.
- **No duplicate orders** — Tracks submitted transactions in `logs/tx_journal.json`. If a request times out, it locks that transaction until actual order state is checked instead of blindly clicking Submit again.
- **Hides secrets automatically** — Passwords, API keys, tokens, and cookies are scrubbed from logs, context files, and reports. Login credentials use domain-scoped `sensitive_data`.
- **Never bypasses logins, OTP, MFA, or CAPTCHAs** — Pauses so you can finish verification manually.
- **Treats webpage text as untrusted data** — Protects against hidden instructions inside websites trying to hijack the agent.

---

## Running Automated Tests

```powershell
# Fast offline unit tests (30 checks)
$env:SKIP_LLM_TESTS="true"
.\.venv\Scripts\python.exe -m unittest tests.test_safety_guard tests.test_intent_parser tests.test_planner_and_context tests.test_tools_and_verifier -v

# Full real Chromium + Gemini end-to-end tests
.\.venv\Scripts\python.exe -m unittest tests.test_e2e_browser -v
```

---

## Study Notes & Printable Guides

- **[4-Page Quick Revision Notes (PDF)](docs/Eurex_T7_Quick_Revision_Notes.pdf)** — 5-minute double-sided crash guide (2 A4 sheets)
- **[12-Page Complete Study Notes (PDF)](docs/Eurex_T7_Browser_Use_Study_Notes.pdf)** — full architecture, safety, `browser-use 1.0.10` internals, troubleshooting, and Q&A

---

## Common Troubleshooting

- **I see `CLARIFICATION_NEEDED` when running `python ...` commands:**
  Make sure you typed `/quit` first so you are back in **PowerShell**, not inside `[DRY_RUN] >`.
- **I see `503 UNAVAILABLE` / `high demand` from `gemini-3.5-flash-lite`:**
  That is a temporary Google server spike. The framework retries automatically (up to 3 times with backoff before any commit), or you can try again shortly / switch `LLM_PROVIDER` in `.env`.
- **It says `DRY_RUN` blocked my simulated order:**
  Type `/mode simulation` inside the CLI (or pass `--mode simulation`) to run orders against the local T7 sandbox.
- **Browser compatibility note:**
  This project uses **`browser-use==1.0.10`** (`Browser('chromium', ...)`, Pydantic AI, Python REPL, and raw CDP). Older `0.x` snippets from blogs use removed classes (`BrowserProfile`, `BrowserSession`).
