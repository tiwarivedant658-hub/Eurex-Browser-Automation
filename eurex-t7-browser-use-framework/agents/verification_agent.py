"""Verification helper combining deterministic assertions with Browser Use judge metadata."""

from __future__ import annotations

from typing import Any

from core.verifier import Verifier
from models.execution_result import BrowserTelemetry, ValidationCheck


class VerificationAgentHelper:
    """Normalizes Browser Use judge results and deterministic telemetry checks."""

    def __init__(self, verifier: Verifier) -> None:
        self.verifier = verifier

    @staticmethod
    def extract_judgement(bu_result: Any) -> dict[str, Any] | None:
        """Convert `result.judgement` (browser-use 1.0.10 Judgement) to plain dict."""
        judgement = getattr(bu_result, "judgement", None)
        if judgement is None:
            return None
        try:
            return judgement.model_dump(mode="json")
        except Exception:
            return {"raw": str(judgement)}

    def check_telemetry(self, telemetry: BrowserTelemetry, *, allow_favicon_404: bool = False) -> ValidationCheck:
        return self.verifier.verify_telemetry(telemetry, allow_favicon_404=allow_favicon_404)
