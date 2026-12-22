"""Common interface for platform adapters (T7, e-commerce, dashboards, brokers)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from pathlib import Path
from typing import Any

from browser_use import Tools

from config import AppConfig, ExecutionMode
from core.context_manager import ContextManager
from core.safety_guard import SafetyGuard
from core.verifier import Verifier
from models.execution_plan import ExecutionPlan
from models.execution_result import DownloadVerification, ExecutionResult, ValidationCheck
from models.intent import ExecutionIntent, PlatformType


class BasePlatformAdapter(ABC):
    """Contract allowing new web platforms to be plugged in without changing core logic."""

    platform_type: PlatformType
    display_name: str

    @abstractmethod
    def detect_platform(self, query: str, url: str | None = None) -> float:
        """Return relevance score in [0.0, 1.0]."""

    @abstractmethod
    def get_default_url(self, config: AppConfig) -> str:
        """Return configured default URL for this platform."""

    @abstractmethod
    def build_auth_instructions(self, intent: ExecutionIntent) -> str:
        """Instructions for checking/reusing auth sessions or pausing for MFA/OTP."""

    @abstractmethod
    def build_navigation_instructions(self, intent: ExecutionIntent, target_url: str) -> str:
        """Instructions for opening and stabilizing the platform UI."""

    @abstractmethod
    def build_search_and_filter_instructions(self, intent: ExecutionIntent) -> str:
        """Instructions for semantic search and dynamic filtering."""

    @abstractmethod
    def build_output_schema(self, intent: ExecutionIntent) -> type:
        """Return the Pydantic output schema for Browser Use Agent structured output."""

    @abstractmethod
    def prepare_action(self, intent: ExecutionIntent, context: ContextManager) -> dict[str, Any]:
        """Validate/normalize action parameters using verified context without inventing values."""

    @abstractmethod
    def validate_transaction(
        self,
        intent: ExecutionIntent,
        observed_state: dict[str, Any],
        safety_guard: SafetyGuard,
    ) -> list[ValidationCheck]:
        """Run deterministic domain validation checks."""

    @abstractmethod
    def build_agent_task(
        self,
        intent: ExecutionIntent,
        plan: ExecutionPlan,
        mode: ExecutionMode,
        context: ContextManager,
        target_url: str,
    ) -> str:
        """Assemble semantic, safety-scoped instructions for the Browser Use Agent."""

    @abstractmethod
    def populate_and_verify_result(
        self,
        *,
        result: ExecutionResult,
        intent: ExecutionIntent,
        structured_output: Any,
        downloads: list[DownloadVerification],
        verifier: Verifier,
        context: ContextManager,
        prior_order_ids: set[str],
    ) -> ExecutionResult:
        """Extract observed domain records and apply deterministic assertions."""

    def suggest_recovery(self, step_id: str, error: str) -> str:
        """Return domain-aware recovery guidance."""
        return "Rediscover elements via Accessibility.getFullAXTree using role, visible label, and screenshot context."

    def get_custom_tools(
        self,
        *,
        safety_guard: SafetyGuard,
        context: ContextManager,
        mode: ExecutionMode,
        workspace: Path,
        reports_dir: Path,
        task_nonce: str,
        confirm_cb: Callable[[str], bool] | None = None,
        pause_cb: Callable[[str, str], bool] | None = None,
        evidence_paths: list[dict[str, Any]] | None = None,
        verified_downloads: list[dict[str, Any]] | None = None,
        manual_pause_events: list[dict[str, str]] | None = None,
    ) -> Tools:
        """Build Tools instance populated with shared + domain-specific actions."""
        from tools.browser_actions import register_browser_tools
        from tools.validation_tools import register_validation_tools

        tools = Tools()
        register_validation_tools(tools, safety_guard=safety_guard, context=context)
        register_browser_tools(
            tools,
            workspace=workspace,
            reports_dir=reports_dir,
            context=context,
            confirm_cb=confirm_cb,
            pause_cb=pause_cb,
            evidence_paths=evidence_paths,
            verified_downloads=verified_downloads,
            manual_pause_events=manual_pause_events,
        )
        return tools
