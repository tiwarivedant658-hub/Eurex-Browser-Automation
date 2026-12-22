"""Centralized configuration for the Autonomous Agentic Browser Automation Framework.

Loads settings from environment variables / `.env` without exposing secrets.
Supports switching LLM providers and models, browser execution flags, safety
limits, and environment allowlists purely via configuration.
"""

from __future__ import annotations

import os
from enum import Enum
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


class ExecutionMode(str, Enum):
    """Execution safety modes enforced outside the LLM."""

    DRY_RUN = "DRY_RUN"
    SIMULATION = "SIMULATION"
    LIVE = "LIVE"


def _parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_csv(value: str | None, default: list[str]) -> list[str]:
    if value is None or not value.strip():
        return list(default)
    return [item.strip() for item in value.split(",") if item.strip()]


def _parse_mode(value: str | None, default: ExecutionMode = ExecutionMode.SIMULATION) -> ExecutionMode:
    if not value or not value.strip():
        return default
    normalized = value.strip().upper()
    try:
        return ExecutionMode(normalized)
    except ValueError:
        return default


class SafetyConfig(BaseModel):
    """Non-LLM safety boundary parameters and transaction limits."""

    default_mode: ExecutionMode = ExecutionMode.DRY_RUN
    simulation_allowed_origins: list[str] = Field(
        default_factory=lambda: [
            "http://127.0.0.1:8765",
            "http://localhost:8765",
            "http://127.0.0.1:8766",
            "http://localhost:8766",
            "127.0.0.1:8765",
            "localhost:8765",
            "127.0.0.1:8766",
            "localhost:8766",
        ]
    )
    live_allowed_domains: list[str] = Field(default_factory=list)
    allowed_instruments: list[str] = Field(
        default_factory=lambda: ["FDAX", "FESX", "FGBL", "FGBM", "OESX", "FGBS", "FGBX", "FDXM"]
    )
    allowed_accounts: list[str] = Field(default_factory=lambda: ["A1", "P1", "M1"])
    require_client_id_for_accounts: list[str] = Field(default_factory=lambda: ["A1"])
    max_order_qty: int = Field(default=100, ge=1)
    max_order_notional: float = Field(default=5_000_000.0, gt=0)
    max_price_deviation_pct: float = Field(default=10.0, gt=0)
    max_ecommerce_total: float = Field(default=50_000.0, gt=0)
    allow_autonomous_simulation_trades: bool = True
    require_confirmation_for_live: bool = True
    require_confirmation_for_real_money: bool = True
    block_ip_in_live: bool = False
    tx_journal_path: Path = BASE_DIR / "logs" / "tx_journal.json"
    stop_sentinel_path: Path = BASE_DIR / "logs" / ".emergency_stop"


class LLMConfig(BaseModel):
    """LLM provider/model configuration compatible with browser-use 1.0.10."""

    provider: str = "google"
    model: str = "gemini-3.5-flash-lite"
    reasoning: str = "medium"
    temperature: float | None = None
    base_url: str | None = None


class BrowserConfig(BaseModel):
    """Browser runtime configuration aligned with browser_use.Browser (1.0.10)."""

    kind: str = "chromium"
    headless: bool = False
    keep_alive: bool = False
    executable_path: str | None = None
    user_data_dir: Path | None = None
    highlight_actions: bool = True
    use_vision: bool = True
    judge: bool = True
    max_steps: int = 25
    timeout_s: float = 180.0
    max_retries: int = 3


class AppConfig(BaseModel):
    """Top-level framework configuration."""

    base_dir: Path = BASE_DIR
    t7_demo_dir: Path = BASE_DIR / "t7_eurex_demo"
    ecommerce_demo_dir: Path = BASE_DIR / "demos" / "ecommerce_demo"
    reports_dir: Path = BASE_DIR / "reports"
    logs_dir: Path = BASE_DIR / "logs"
    profiles_dir: Path = BASE_DIR / "profiles"
    workspaces_dir: Path = BASE_DIR / "workspaces"
    t7_demo_port: int = 8765
    ecommerce_demo_port: int = 8766
    t7_default_url: str = "http://127.0.0.1:8765/"
    ecommerce_default_url: str = "http://127.0.0.1:8766/"
    llm: LLMConfig = Field(default_factory=LLMConfig)
    browser: BrowserConfig = Field(default_factory=BrowserConfig)
    safety: SafetyConfig = Field(default_factory=SafetyConfig)

    def ensure_dirs(self) -> None:
        """Create required runtime directories safely."""
        for directory in (
            self.reports_dir,
            self.logs_dir,
            self.logs_dir / "sessions",
            self.profiles_dir,
            self.workspaces_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)


def load_config() -> AppConfig:
    """Load framework configuration from environment variables and defaults."""
    load_dotenv(BASE_DIR / ".env", override=False)

    t7_port = int(os.getenv("T7_DEMO_PORT", "8765"))
    shop_port = int(os.getenv("ECOMMERCE_DEMO_PORT", "8766"))

    default_sim_origins = [
        f"http://127.0.0.1:{t7_port}",
        f"http://localhost:{t7_port}",
        f"http://127.0.0.1:{shop_port}",
        f"http://localhost:{shop_port}",
        f"127.0.0.1:{t7_port}",
        f"localhost:{t7_port}",
        f"127.0.0.1:{shop_port}",
        f"localhost:{shop_port}",
    ]

    provider = os.getenv("LLM_PROVIDER", "google").strip().lower()
    default_model = {
        "google": "gemini-3.5-flash-lite",
        "openai": "gpt-4o",
        "anthropic": "claude-sonnet-4-20250514",
        "browser-use": "bu-fast",
    }.get(provider, "gemini-3.5-flash-lite")

    user_data_env = os.getenv("BROWSER_USER_DATA_DIR", "").strip()
    user_data_dir = Path(user_data_env).expanduser().resolve() if user_data_env else None
    exec_path = os.getenv("BROWSER_EXECUTABLE_PATH", "").strip() or None
    base_url = os.getenv("LLM_BASE_URL", "").strip() or None

    cfg = AppConfig(
        t7_demo_port=t7_port,
        ecommerce_demo_port=shop_port,
        t7_default_url=os.getenv("T7_TARGET_URL", f"http://127.0.0.1:{t7_port}/").strip(),
        ecommerce_default_url=os.getenv("ECOMMERCE_TARGET_URL", f"http://127.0.0.1:{shop_port}/").strip(),
        llm=LLMConfig(
            provider=provider,
            model=os.getenv("LLM_MODEL", default_model).strip(),
            reasoning=os.getenv("LLM_REASONING", "medium").strip().lower(),
            base_url=base_url,
        ),
        browser=BrowserConfig(
            kind=os.getenv("BROWSER_KIND", "chromium").strip().lower(),
            headless=_parse_bool(os.getenv("BROWSER_HEADLESS"), default=False),
            keep_alive=_parse_bool(os.getenv("BROWSER_KEEP_ALIVE"), default=False),
            executable_path=exec_path,
            user_data_dir=user_data_dir,
            highlight_actions=_parse_bool(os.getenv("BROWSER_HIGHLIGHT_ACTIONS"), default=True),
            use_vision=_parse_bool(os.getenv("BROWSER_USE_VISION"), default=True),
            judge=_parse_bool(os.getenv("BROWSER_USE_JUDGE"), default=True),
            max_steps=int(os.getenv("AGENT_MAX_STEPS", "25")),
            timeout_s=float(os.getenv("AGENT_TIMEOUT_S", "180")),
            max_retries=int(os.getenv("MAX_STEP_RETRIES", "3")),
        ),
        safety=SafetyConfig(
            default_mode=_parse_mode(os.getenv("EXECUTION_MODE"), default=ExecutionMode.DRY_RUN),
            simulation_allowed_origins=_parse_csv(
                os.getenv("SIMULATION_ALLOWED_ORIGINS"), default_sim_origins
            ),
            live_allowed_domains=_parse_csv(os.getenv("LIVE_ALLOWED_DOMAINS"), []),
            allowed_instruments=_parse_csv(
                os.getenv("ALLOWED_INSTRUMENTS"),
                ["FDAX", "FESX", "FGBL", "FGBM", "OESX", "FGBS", "FGBX", "FDXM"],
            ),
            allowed_accounts=_parse_csv(os.getenv("ALLOWED_ACCOUNTS"), ["A1", "P1", "M1"]),
            require_client_id_for_accounts=_parse_csv(
                os.getenv("REQUIRE_CLIENT_ID_FOR_ACCOUNTS"), ["A1"]
            ),
            max_order_qty=int(os.getenv("MAX_ORDER_QTY", "100")),
            max_order_notional=float(os.getenv("MAX_ORDER_NOTIONAL", "5000000")),
            max_price_deviation_pct=float(os.getenv("MAX_PRICE_DEVIATION_PCT", "10")),
            max_ecommerce_total=float(os.getenv("MAX_ECOMMERCE_TOTAL", "50000")),
            allow_autonomous_simulation_trades=_parse_bool(
                os.getenv("ALLOW_AUTONOMOUS_SIMULATION_TRADES"), default=True
            ),
        ),
    )
    cfg.ensure_dirs()
    return cfg


def has_configured_api_key(config: AppConfig | None = None) -> bool:
    """Return True if at least one usable API key is present without exposing its value."""
    provider = config.llm.provider if config else os.getenv("LLM_PROVIDER", "google").lower()
    provider_keys = {
        "google": ("GOOGLE_API_KEY", "GEMINI_API_KEY"),
        "openai": ("OPENAI_API_KEY",),
        "anthropic": ("ANTHROPIC_API_KEY",),
        "browser-use": ("BROWSER_USE_API_KEY",),
    }
    candidates = list(provider_keys.get(provider, ())) + [
        "GOOGLE_API_KEY",
        "GEMINI_API_KEY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "BROWSER_USE_API_KEY",
        "DEEPSEEK_API_KEY",
    ]
    for env_name in candidates:
        val = (os.getenv(env_name) or "").strip()
        if val and not val.lower().startswith("your_"):
            return True
    return False


def build_browser_use_llm(config: AppConfig) -> Any:
    """Build a browser-use 1.0.10 compatible Chat* model instance from AppConfig."""
    from browser_use import ChatAnthropic, ChatBrowserUse, ChatGoogle, ChatOpenAI

    provider = config.llm.provider.lower()
    model_name = config.llm.model
    if provider == "google":
        return ChatGoogle(model=model_name)
    if provider == "openai":
        kwargs: dict[str, Any] = {"model": model_name}
        if config.llm.base_url:
            kwargs["base_url"] = config.llm.base_url
        if config.llm.temperature is not None:
            kwargs["temperature"] = config.llm.temperature
        return ChatOpenAI(**kwargs)
    if provider == "anthropic":
        return ChatAnthropic(model=model_name)
    if provider in {"browser-use", "browser_use", "bu"}:
        return ChatBrowserUse(model=model_name)
    raise ValueError(
        f"Unsupported LLM_PROVIDER={provider!r}. Choose one of: google, openai, anthropic, browser-use."
    )


def build_pydantic_ai_model(config: AppConfig) -> Any:
    """Return the underlying Pydantic AI Model object for direct structured LLM calls.

    Follows browser-use 1.0.10 MIGRATING.md (`llm.pydantic_model()`).
    """
    chat_llm = build_browser_use_llm(config)
    return chat_llm.pydantic_model()


def get_known_secret_values() -> list[str]:
    """Collect configured sensitive environment values strictly for output redaction."""
    secret_markers = ("KEY", "TOKEN", "SECRET", "PASSWORD", "PASSW", "CREDENTIAL", "COOKIE")
    values: list[str] = []
    for name, val in os.environ.items():
        if not val or len(val.strip()) < 4:
            continue
        if any(marker in name.upper() for marker in secret_markers):
            clean = val.strip()
            if not clean.lower().startswith("your_"):
                values.append(clean)
    return values
