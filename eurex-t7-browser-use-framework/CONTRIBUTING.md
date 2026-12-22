# Contributing

Thank you for contributing to the Autonomous Browser Automation Framework!

## Local Setup

1. Clone the repository and run the setup script for your OS:
   - **Windows PowerShell:** `.\setup.ps1`
   - **macOS / Linux:** `bash setup.sh`
2. Copy `.env.example` to `.env` (setup creates it automatically if missing) and add your LLM key only if you plan to run live LLM or E2E browser tests.
3. Keep `EXECUTION_MODE=DRY_RUN` while developing.

## Running Checks Before a PR

Syntax check:
```bash
python -m compileall -q adapters agents core models tools main.py run.py api.py config.py qa_t7_eurex.py
```

Offline unit tests (no API key or Chromium window required):
```bash
SKIP_LLM_TESTS=true python -m unittest \
  tests.test_safety_guard \
  tests.test_intent_parser \
  tests.test_planner_and_context \
  tests.test_tools_and_verifier -v
```

Real Chromium + LLM E2E tests (local sandboxes only, requires `GOOGLE_API_KEY`):
```bash
python -m unittest tests.test_e2e_browser -v
```

## Adding a New Platform Adapter

To support a new website without editing `core/`:

1. Create `adapters/<your_platform>.py` subclassing `BasePlatformAdapter` (`adapters/base_adapter.py`).
2. Implement platform detection, auth/navigation/search instructions, output schema, validation, and result verification.
3. Register the adapter in `adapters/__init__.py`.
4. Add offline unit tests in `tests/` and keep all commits guarded by `SafetyGuard`.

## Pull Request Rules

- Never weaken `SafetyGuard`, `DRY_RUN` blocking, `LIVE` confirmation gates, or secret redaction.
- Never commit `.env`, `profiles/`, `logs/`, `reports/`, `workspaces/`, `qa_work/`, or `t7_work/`.
- Do not hardcode generated Order IDs or fragile CSS selectors where semantic/accessibility discovery works.
- Keep `browser-use` 1.0.x APIs accurate (`Browser('chromium', ...)`, `@tools.action(...)`, `pydantic_ai`).
