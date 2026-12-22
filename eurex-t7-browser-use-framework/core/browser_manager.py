"""Browser Use 1.0.10 lifecycle wrapper with stop monitoring and CDP safety guard.

Uses the verified `browser-use==1.0.10` public API:
- `Browser('chromium', headless=..., user_data_dir=..., allowed_domains=..., ...)`
- `Agent(task, llm=..., browser=..., tools=..., output_model_schema=..., sensitive_data=..., ...)`
- Live step streaming via `logging.getLogger('browser_use')` Handler
- Cancellation via `asyncio.Task.cancel()` for emergency stop (replaces removed `agent.stop()`)
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from browser_use import Agent, Browser, Tools

from config import AppConfig, ExecutionMode, build_browser_use_llm
from core.safety_guard import EmergencyStopError, SafetyGuard, redact_secrets


class _StepLogStreamHandler(logging.Handler):
    """Captures Browser Use 1.0.10 live INFO lines (`step N: ...`) safely redacted."""

    def __init__(self, on_step: Callable[[str], None] | None = None) -> None:
        super().__init__(level=logging.INFO)
        self._on_step = on_step
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = redact_secrets(record.getMessage())
            self.lines.append(msg)
            if self._on_step and (msg.startswith("step ") or msg.startswith("Task:") or "completed in " in msg):
                self._on_step(msg)
        except Exception:
            pass


class BrowserManager:
    """Manages local/configured Browser Use instances, CDP guards, and stop-safe runs."""

    def __init__(self, config: AppConfig, safety_guard: SafetyGuard) -> None:
        self.config = config
        self.safety_guard = safety_guard

    def create_browser(
        self,
        *,
        mode: ExecutionMode,
        target_url: str | None = None,
        user_data_dir: Path | None = None,
        headless: bool | None = None,
        keep_alive: bool | None = None,
    ) -> Browser:
        """Create a `browser_use.Browser` configured with domain allowlist & profile."""
        domain_rules = self.safety_guard.get_browser_domain_rules(mode, target_url)
        kind = self.config.browser.kind
        effective_headless = self.config.browser.headless if headless is None else headless
        effective_keep_alive = self.config.browser.keep_alive if keep_alive is None else keep_alive

        if kind == "chromium":
            kwargs: dict[str, Any] = {
                "headless": effective_headless,
                "keep_alive": effective_keep_alive,
                **domain_rules,
            }
            if user_data_dir is not None:
                kwargs["user_data_dir"] = str(user_data_dir)
            if self.config.browser.executable_path:
                kwargs["executable_path"] = self.config.browser.executable_path
            return Browser("chromium", **kwargs)

        if kind == "chrome":
            return Browser("chrome", keep_alive=effective_keep_alive, **domain_rules)

        # Fallback: cloud browser (only when explicitly configured)
        return Browser(keep_alive=effective_keep_alive, **domain_rules)

    async def install_dom_commit_guard(
        self,
        browser: Browser,
        *,
        mode: ExecutionMode,
        allow_commit: bool,
    ) -> bool:
        """Install browser-layer capture-phase commit blocker via CDP when commits are disallowed."""
        guard_js = self.safety_guard.build_dom_commit_blocker_js(mode, allow_commit)
        if not guard_js:
            return False
        try:
            await browser.start()
            cdp_fn = getattr(browser, "_cdp", None)
            if callable(cdp_fn):
                cdp = cdp_fn()
                cdp("Page.addScriptToEvaluateOnNewDocument", source=guard_js)
                cdp("Runtime.evaluate", expression=guard_js, returnByValue=True)
                return True
        except Exception as exc:
            logging.getLogger(__name__).warning(
                "Could not install CDP DOM commit guard (Python SafetyGuard remains active): %s",
                redact_secrets(str(exc)),
            )
        return False

    def create_agent(
        self,
        *,
        task: str,
        browser: Browser,
        tools: Tools | None = None,
        output_model_schema: Any = None,
        sensitive_data: dict[str, str | dict[str, str]] | None = None,
        extend_system_message: str | None = None,
        workspace: Path | None = None,
        judge: bool | None = None,
        judge_context: str | None = None,
        llm: Any = None,
    ) -> Agent:
        """Construct a browser-use 1.0.10 Agent with configured LLM and safety prompt."""
        model = llm if llm is not None else build_browser_use_llm(self.config)
        kwargs: dict[str, Any] = {
            "task": task,
            "llm": model,
            "browser": browser,
            "tools": tools,
            "output_model_schema": output_model_schema,
            "sensitive_data": sensitive_data,
            "extend_system_message": extend_system_message,
            "reasoning": self.config.llm.reasoning,
            "workspace": str(workspace) if workspace else None,
            "highlight_actions": self.config.browser.highlight_actions,
            "judge": self.config.browser.judge if judge is None else judge,
            "judge_context": judge_context,
        }
        if not self.config.browser.use_vision:
            kwargs["use_vision"] = False
        return Agent(**kwargs)

    async def run_agent_monitored(
        self,
        agent: Agent,
        *,
        mode: ExecutionMode,
        allow_commit: bool,
        max_steps: int | None = None,
        timeout_s: float | None = None,
        on_step: Callable[[str], None] | None = None,
    ) -> tuple[Any, list[str], bool]:
        """Run an Agent while monitoring emergency stop and capturing live step logs.

        Returns `(agent_history_list, captured_step_lines, dom_guard_installed)`.
        """
        self.safety_guard.assert_not_stopped()
        bu_logger = logging.getLogger("browser_use")
        handler = _StepLogStreamHandler(on_step=on_step)
        bu_logger.addHandler(handler)

        dom_guard_installed = False
        effective_steps = max_steps or self.config.browser.max_steps
        effective_timeout = timeout_s or self.config.browser.timeout_s

        try:
            if not allow_commit:
                dom_guard_installed = await self.install_dom_commit_guard(
                    agent.browser, mode=mode, allow_commit=False
                )

            run_task = asyncio.create_task(agent.run(max_steps=effective_steps, timeout=effective_timeout))
            while not run_task.done():
                if self.safety_guard.is_stopped():
                    run_task.cancel()
                    try:
                        await run_task
                    except asyncio.CancelledError:
                        pass
                    raise EmergencyStopError("Emergency stop triggered; Browser Use agent cancelled and stopped.")
                await asyncio.sleep(0.2)

            result = await run_task
            return result, handler.lines, dom_guard_installed
        finally:
            bu_logger.removeHandler(handler)
            if not agent.browser.keep_alive:
                try:
                    await agent.browser.stop()
                except Exception:
                    pass
