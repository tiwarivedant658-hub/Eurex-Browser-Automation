"""Single orchestrator turning natural language queries into verified browser executions."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from typing import Any

from adapters import AdapterRegistry, create_default_registry
from config import AppConfig, ExecutionMode, load_config
from core.browser_manager import BrowserManager
from core.context_manager import ContextManager
from core.executor import LocalDemoServer, TaskExecutor
from core.intent_parser import IntentParser
from core.planner import DynamicPlanner
from core.safety_guard import EmergencyStopError, SafetyGuard, redact_secrets
from core.session_manager import SessionManager
from core.verifier import Verifier
from models.execution_plan import ExecutionPlan
from models.execution_result import ExecutionResult, TaskStatus
from models.intent import ExecutionIntent, PlatformType

logger = logging.getLogger(__name__)


class Orchestrator:
    """Main entry point: Query -> Intent -> Safety/Clarification -> Plan -> Execute -> Verify -> Report."""

    def __init__(
        self,
        config: AppConfig | None = None,
        registry: AdapterRegistry | None = None,
        safety_guard: SafetyGuard | None = None,
    ) -> None:
        self.config = config or load_config()
        self.config.ensure_dirs()
        self.registry = registry or create_default_registry()
        self.safety_guard = safety_guard or SafetyGuard(self.config.safety)
        self.context = ContextManager(persist_dir=self.config.logs_dir / "sessions")
        self.session_manager = SessionManager(self.config)
        self.browser_manager = BrowserManager(self.config, self.safety_guard)
        self.intent_parser = IntentParser(self.config)
        self.planner = DynamicPlanner(self.config)
        self.verifier = Verifier()
        self.executor = TaskExecutor(
            config=self.config,
            safety_guard=self.safety_guard,
            session_manager=self.session_manager,
            browser_manager=self.browser_manager,
            context_manager=self.context,
            planner=self.planner,
            verifier=self.verifier,
        )
        self._demo_servers: dict[str, LocalDemoServer] = {}

    def start_t7_demo(self) -> str:
        """Start the local Eurex T7 simulation GUI if not already started."""
        if "t7" not in self._demo_servers:
            self._demo_servers["t7"] = LocalDemoServer(self.config.t7_demo_dir, self.config.t7_demo_port)
        return self._demo_servers["t7"].start()

    def start_ecommerce_demo(self) -> str:
        """Start the local E-commerce sandbox storefront if not already started."""
        if "shop" not in self._demo_servers:
            self._demo_servers["shop"] = LocalDemoServer(
                self.config.ecommerce_demo_dir, self.config.ecommerce_demo_port
            )
        return self._demo_servers["shop"].start()

    def stop_demos(self) -> None:
        for server in self._demo_servers.values():
            server.stop()
        self._demo_servers.clear()

    def trigger_stop(self, reason: str = "Stopped by user") -> None:
        self.safety_guard.trigger_emergency_stop(reason)

    def reset_stop(self) -> None:
        self.safety_guard.reset_emergency_stop()

    def resolve_target_url(self, intent: ExecutionIntent, adapter: Any | None) -> str | None:
        if intent.target_url:
            return intent.target_url
        if self.context.current_url and self.context.active_platform == intent.platform:
            return self.context.current_url
        if adapter is not None:
            return adapter.get_default_url(self.config)
        return None

    async def process_query(
        self,
        query: str,
        *,
        mode: ExecutionMode | None = None,
        headless: bool | None = None,
        target_url_override: str | None = None,
        use_llm_parser: bool = True,
        use_llm_planner: bool = False,
        auto_start_local_demo: bool = True,
        confirm_cb: Callable[[str], bool] | None = None,
        pause_cb: Callable[[str, str], bool] | None = None,
        on_intent: Callable[[ExecutionIntent], None] | None = None,
        on_plan: Callable[[ExecutionPlan], None] | None = None,
        on_step: Callable[[str], None] | None = None,
    ) -> ExecutionResult:
        """Process a single plain-English user request end-to-end."""
        task_id = f"task-{uuid.uuid4().hex[:8]}"
        effective_mode = mode or self.config.safety.default_mode

        try:
            self.safety_guard.assert_not_stopped()
        except EmergencyStopError as exc:
            return ExecutionResult(
                task_id=task_id,
                query=redact_secrets(query),
                mode=effective_mode,
                platform=PlatformType.GENERIC_WEB,
                status=TaskStatus.STOPPED,
                success=False,
                summary=str(exc),
                errors=[str(exc)],
            )

        # 1. Extract structured ExecutionIntent
        intent = await self.intent_parser.parse(
            query,
            mode=effective_mode,
            context=self.context,
            use_llm=use_llm_parser,
        )
        if target_url_override:
            intent.target_url = target_url_override
        # Cross-check adapter detection when LLM returned GENERIC_WEB
        adapter = self.registry.get(intent.platform)
        if adapter is None:
            detected = self.registry.detect(query, intent.target_url)
            if detected is not None:
                adapter = detected
                intent.platform = detected.platform_type

        self.context.begin_task(query, intent)
        if on_intent:
            on_intent(intent)

        # 2. Ask for clarification ONLY when mandatory info is missing or ambiguous
        if intent.requires_clarification:
            questions: list[str] = []
            if intent.missing_mandatory_info:
                questions.append("Missing mandatory parameter(s): " + ", ".join(intent.missing_mandatory_info))
            if intent.ambiguities:
                questions.append("Ambiguity to clarify: " + "; ".join(intent.ambiguities))
            return ExecutionResult(
                task_id=task_id,
                query=intent.raw_query,
                mode=effective_mode,
                platform=intent.platform,
                status=TaskStatus.CLARIFICATION_NEEDED,
                success=False,
                summary="Clarification needed before safe execution. No parameters were invented.",
                intent=intent,
                pending_questions=questions,
            )

        # 3. Resolve target URL & optionally start local demo server in SIMULATION/DRY_RUN
        target_url = self.resolve_target_url(intent, adapter)
        if not target_url:
            return ExecutionResult(
                task_id=task_id,
                query=intent.raw_query,
                mode=effective_mode,
                platform=intent.platform,
                status=TaskStatus.CLARIFICATION_NEEDED,
                success=False,
                summary="Target website URL is missing.",
                intent=intent,
                pending_questions=["Which target URL should I open for this task?"],
            )

        if auto_start_local_demo and effective_mode in {ExecutionMode.DRY_RUN, ExecutionMode.SIMULATION}:
            if intent.platform == PlatformType.EUREX_T7 and f":{self.config.t7_demo_port}" in target_url:
                if self.config.t7_demo_dir.exists():
                    self.start_t7_demo()
            elif intent.platform == PlatformType.ECOMMERCE and f":{self.config.ecommerce_demo_port}" in target_url:
                if self.config.ecommerce_demo_dir.exists():
                    self.start_ecommerce_demo()

        # 4. Generate dynamic runtime ExecutionPlan
        plan = await self.planner.create_plan(
            intent,
            task_id=task_id,
            mode=effective_mode,
            context=self.context,
            use_llm=use_llm_planner,
        )
        if on_plan:
            on_plan(plan)

        # 5. Execute LIVE confirmation pre-gate (hard external barrier!)
        if effective_mode == ExecutionMode.LIVE and intent.is_mutating_financial():
            if confirm_cb is None:
                return ExecutionResult(
                    task_id=task_id,
                    query=intent.raw_query,
                    mode=effective_mode,
                    platform=intent.platform,
                    status=TaskStatus.AWAITING_CONFIRMATION,
                    success=False,
                    summary="LIVE mutating action requires explicit user confirmation (none available).",
                    intent=intent,
                    plan=plan,
                    confirmation_prompt=f"LIVE {intent.action_type.value}: {intent.objective}",
                )

        # 6. Execute via Observe -> Reason -> Act -> Verify -> Replan loop
        return await self.executor.execute(
            intent=intent,
            plan=plan,
            adapter=adapter,
            mode=effective_mode,
            task_id=task_id,
            target_url=target_url,
            headless=headless,
            confirm_cb=confirm_cb,
            pause_cb=pause_cb,
            on_step=on_step,
        )
