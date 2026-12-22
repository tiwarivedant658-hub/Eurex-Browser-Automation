# Security Policy

## Safe-by-Default Execution

This framework automates browser interactions, including simulated financial order workflows against the local Eurex T7 sandbox (`http://127.0.0.1:8765/`) and DemoStore e-commerce sandbox (`http://127.0.0.1:8766/`).

- Default mode is **`DRY_RUN`** (read-only / fill-and-validate; commits are blocked in both Python and Chromium).
- **`SIMULATION`** mode only permits origins explicitly listed in `SIMULATION_ALLOWED_ORIGINS`.
- **`LIVE`** mode fails closed unless `LIVE_ALLOWED_DOMAINS` is explicitly configured **and** the operator types `CONFIRM` for each transaction.
- **Not financial advice:** This repository is for educational, testing, and authorized automation use. Verify all regulatory, exchange, and risk requirements before connecting to any non-sandbox environment.

## Never Commit Secrets or Session State

Before pushing any branch or opening a pull request, ensure the following remain excluded (covered by `.gitignore`):

- `.env` (API keys, platform credentials, TOTP seeds)
- `profiles/` (persistent Chromium cookies, local storage, authenticated sessions)
- `logs/`, `reports/`, `workspaces/`, `qa_work/`, `t7_work/` (runtime artifacts, downloads, DOM dumps, screenshots, transaction journal)

If a credential or API key is ever accidentally committed, **revoke and rotate it immediately** with the provider — removing it in a later commit does not erase Git history.

## Authentication, MFA & Prompt Injection

- The framework does **not** bypass authentication, OTP, MFA, CAPTCHA, or website access controls. It pauses for manual human completion via `pause_for_manual_action`.
- Webpage HTML and extracted text are framed as untrusted data (`<untrusted_page_data>`); critical trading limits and confirmation checks are enforced outside the LLM by `core/safety_guard.py` and the Chromium CDP layer.

## Reporting a Vulnerability

If you discover a security issue (such as a `SafetyGuard` bypass, secret-redaction gap, or domain-allowlist leak), please report it privately using **GitHub Security Advisories** ("Report a vulnerability" in the repository's **Security** tab) rather than opening a public issue. Include reproduction steps against the local sandbox without real credentials.
