"""General browser-support custom actions: market extraction, confirmation, evidence, download checks, manual auth pause."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from browser_use import ActionResult, Tools
from pydantic import BaseModel, Field

from core.context_manager import ContextManager
from core.safety_guard import redact_object, redact_secrets
from core.verifier import verify_csv_download
from models.execution_result import MarketQuote


class ExtractMarketDataInput(BaseModel):
    quotes: list[dict[str, Any]] = Field(description="Observed market rows with contract, bid, ask, ltp, isin, etc.")


class UserConfirmationInput(BaseModel):
    summary: str = Field(description="Exact transaction/purchase summary including price, quantity, fees, delivery or account details.")
    action_label: str = Field(default="confirm_transaction")


class CaptureEvidenceInput(BaseModel):
    label: str = Field(description="Short artifact label, e.g. 'post_submit_orders'")
    data: dict[str, Any] = Field(description="Observed redacted DOM/state snapshot to persist as JSON evidence")


class VerifyDownloadInput(BaseModel):
    filename_or_path: str = Field(description="Downloaded filename inside workspace/downloads or full path")
    expected_headers: list[str] | None = None
    min_rows: int = 0


class ManualPauseInput(BaseModel):
    reason: str = Field(description="otp | mfa | captcha | login_required")
    instructions: str = Field(description="Clear instructions for the human operator")


def register_browser_tools(
    tools: Tools,
    *,
    workspace: Path,
    reports_dir: Path,
    context: ContextManager,
    confirm_cb: Callable[[str], bool] | None = None,
    pause_cb: Callable[[str, str], bool] | None = None,
    evidence_paths: list[dict[str, Any]] | None = None,
    verified_downloads: list[dict[str, Any]] | None = None,
    manual_pause_events: list[dict[str, str]] | None = None,
) -> None:
    """Register reusable custom Browser Use actions."""

    @tools.action(
        "Store normalized live market quotes extracted from Market View into verified task context.",
        param_model=ExtractMarketDataInput,
    )
    def extract_market_data(params: ExtractMarketDataInput) -> ActionResult:
        quotes: list[MarketQuote] = []
        for q in params.quotes:
            contract = str(q.get("contract") or "").strip()
            if not contract:
                continue
            quotes.append(
                MarketQuote(
                    product=q.get("product"),
                    contract=contract,
                    isin=q.get("isin"),
                    instrument_type=q.get("type") or q.get("instrument_type"),
                    currency=q.get("currency"),
                    market_state=q.get("state") or q.get("market_state"),
                    bid_qty=int(q["bid_qty"]) if q.get("bid_qty") not in (None, "") else (int(q["bidQty"]) if q.get("bidQty") not in (None, "") else None),
                    bid=float(q["bid"]) if q.get("bid") not in (None, "") else None,
                    ask=float(q["ask"]) if q.get("ask") not in (None, "") else None,
                    ask_qty=int(q["ask_qty"]) if q.get("ask_qty") not in (None, "") else (int(q["askQty"]) if q.get("askQty") not in (None, "") else None),
                    ltp=float(q["ltp"]) if q.get("ltp") not in (None, "") else None,
                    tick_size=float(q["tick"]) if q.get("tick") not in (None, "") else (float(q["tick_size"]) if q.get("tick_size") not in (None, "") else None),
                )
            )
        context.update_observations(quotes=quotes)
        return ActionResult(
            extracted_content=json.dumps({"recorded": len(quotes), "quotes": [x.model_dump(mode="json") for x in quotes]})
        )

    @tools.action(
        "Request explicit human confirmation before committing a real-money purchase or LIVE transaction. Defaults to DENIED if non-interactive.",
        param_model=UserConfirmationInput,
    )
    def request_user_confirmation(params: UserConfirmationInput) -> ActionResult:
        safe_summary = redact_secrets(params.summary)
        if confirm_cb is None:
            return ActionResult(
                extracted_content=json.dumps({"approved": False, "reason": "No interactive confirmation channel available (fail-closed)."}),
                error="Confirmation required but running non-interactively; transaction halted.",
            )
        approved = bool(confirm_cb(safe_summary))
        return ActionResult(
            extracted_content=json.dumps(
                {
                    "approved": approved,
                    "action_label": params.action_label,
                    "message": "User explicitly confirmed." if approved else "User declined; DO NOT commit transaction.",
                }
            )
        )

    @tools.action(
        "Persist a redacted JSON evidence snapshot of observed page/table state.",
        param_model=CaptureEvidenceInput,
    )
    def capture_evidence(params: CaptureEvidenceInput) -> ActionResult:
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        safe_label = "".join(c if c.isalnum() or c in "-_" else "_" for c in params.label)[:40] or "evidence"
        out_dir = reports_dir / "evidence"
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"{ts}_{safe_label}.json"
        redacted = redact_object(params.data)
        path.write_text(json.dumps(redacted, indent=2, default=str), encoding="utf-8")
        if evidence_paths is not None:
            evidence_paths.append({"kind": "json_state", "path": str(path), "description": params.label, "redacted": True})
        return ActionResult(extracted_content=json.dumps({"saved": str(path), "redacted": True}))

    @tools.action(
        "Verify a downloaded CSV file exists, is non-empty, parses cleanly, and matches expected headers/row count.",
        param_model=VerifyDownloadInput,
    )
    def verify_download(params: VerifyDownloadInput) -> ActionResult:
        candidate = Path(params.filename_or_path)
        if not candidate.exists():
            dl_dir = workspace / "downloads"
            candidate = dl_dir / candidate.name
        ver = verify_csv_download(
            candidate,
            expected_headers=params.expected_headers,
            min_rows=params.min_rows,
        )
        if verified_downloads is not None:
            verified_downloads.append(ver.model_dump(mode="json"))
        return ActionResult(
            extracted_content=ver.model_dump_json(),
            error=ver.error if not ver.valid else None,
        )

    @tools.action(
        "Pause cleanly for manual OTP, MFA, CAPTCHA, or login completion (never bypass authentication/anti-bot controls).",
        param_model=ManualPauseInput,
    )
    def pause_for_manual_action(params: ManualPauseInput) -> ActionResult:
        if manual_pause_events is not None:
            manual_pause_events.append({"reason": params.reason, "instructions": redact_secrets(params.instructions)})
        if pause_cb is not None:
            resumed = bool(pause_cb(params.reason, redact_secrets(params.instructions)))
            return ActionResult(
                extracted_content=json.dumps({"resumed": resumed, "reason": params.reason})
            )
        return ActionResult(
            extracted_content=json.dumps(
                {
                    "resumed": False,
                    "paused_for": params.reason,
                    "instructions": redact_secrets(params.instructions),
                }
            ),
            error=f"Manual intervention required ({params.reason}): {redact_secrets(params.instructions)}",
        )
