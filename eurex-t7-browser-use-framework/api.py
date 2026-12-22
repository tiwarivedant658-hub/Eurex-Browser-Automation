"""Optional FastAPI facade exposing the core Orchestrator for future frontend integration.

Install optional extras (`pip install fastapi uvicorn`) to serve:
    uvicorn api:app --reload
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from agents.orchestrator import Orchestrator
from config import ExecutionMode, load_config

try:
    from fastapi import FastAPI, HTTPException
    from pydantic import BaseModel

    _HAS_FASTAPI = True
except ImportError:
    _HAS_FASTAPI = False


if _HAS_FASTAPI:
    cfg = load_config()
    orchestrator = Orchestrator(cfg)
    app = FastAPI(title="Autonomous Browser Automation API", version="1.0.0")

    class ExecuteRequest(BaseModel):
        query: str
        mode: ExecutionMode = ExecutionMode.DRY_RUN
        headless: bool = True
        target_url: str | None = None

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "default_mode": cfg.safety.default_mode.value,
            "stopped": orchestrator.safety_guard.is_stopped(),
            "adapters": orchestrator.registry.list_platforms(),
        }

    @app.post("/execute")
    async def execute_query(req: ExecuteRequest) -> dict[str, Any]:
        # API is fail-closed: LIVE/real-money confirmations cannot be bypassed via unconfirmed HTTP call
        result = await orchestrator.process_query(
            req.query,
            mode=req.mode,
            headless=req.headless,
            target_url_override=req.target_url,
            confirm_cb=None,
            pause_cb=None,
        )
        return result.model_dump(mode="json")

    @app.post("/stop")
    def emergency_stop() -> dict[str, str]:
        orchestrator.trigger_stop("Triggered via /stop API endpoint")
        return {"status": "stopped"}

    @app.get("/history")
    def history() -> list[dict[str, Any]]:
        return list(orchestrator.context.task_history)

    @app.get("/reports/{task_id}")
    def get_report(task_id: str) -> dict[str, Any]:
        matches = sorted(Path(cfg.reports_dir).glob(f"report_*_{task_id}.json"))
        if not matches:
            raise HTTPException(status_code=404, detail=f"Report for {task_id} not found")
        return json.loads(matches[-1].read_text(encoding="utf-8"))
else:
    app = None  # type: ignore[assignment]
