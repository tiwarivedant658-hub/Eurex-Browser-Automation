"""Dynamic runtime execution plan models."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum

from pydantic import BaseModel, Field

from config import ExecutionMode
from models.intent import PlatformType


class StepStatus(str, Enum):
    """Lifecycle status of an execution plan step."""

    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"
    BLOCKED = "blocked"
    AWAITING_CONFIRMATION = "awaiting_confirmation"


class ExecutionStep(BaseModel):
    """Single dynamically planned browser execution step."""

    step_id: str
    objective: str
    required_action: str
    expected_browser_state: str
    validation_criteria: str
    failure_recovery_strategy: str
    status: StepStatus = StepStatus.PENDING
    retry_count: int = Field(default=0, ge=0)
    max_retries: int = Field(default=2, ge=0)
    observed_outcome: str | None = None
    error_detail: str | None = None
    duration_s: float = 0.0
    is_commit_step: bool = False
    action_signature: str | None = None


class ExecutionPlan(BaseModel):
    """Complete dynamic plan supporting Observe -> Reason -> Act -> Verify -> Replan."""

    plan_id: str
    task_id: str
    objective: str
    platform: PlatformType
    mode: ExecutionMode
    steps: list[ExecutionStep] = Field(default_factory=list)
    revision: int = Field(default=1, ge=1)
    replan_notes: list[str] = Field(default_factory=list)
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def mark_step(
        self,
        step_id: str,
        status: StepStatus,
        observed_outcome: str | None = None,
        error_detail: str | None = None,
        duration_s: float | None = None,
    ) -> None:
        """Update status and observed evidence for a step."""
        for step in self.steps:
            if step.step_id == step_id:
                step.status = status
                if observed_outcome is not None:
                    step.observed_outcome = observed_outcome
                if error_detail is not None:
                    step.error_detail = error_detail
                if duration_s is not None:
                    step.duration_s = duration_s
                return

    def get_step(self, step_id: str) -> ExecutionStep | None:
        for step in self.steps:
            if step.step_id == step_id:
                return step
        return None
