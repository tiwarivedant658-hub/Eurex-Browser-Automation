"""Reusable authentication and persistent browser session management.

Security guarantees:
- Retrieves credentials strictly from environment variables (or optional OS keyring).
- Passes secrets to browser-use 1.0.10 using domain-scoped `sensitive_data`, so
  secrets are typed via `type_secret()` and redacted from outputs.
- Never stores passwords, cookies, session tokens, or API keys in logs, context,
  or session metadata files.
- Detects auth/login forms, expired sessions, and OTP/MFA/CAPTCHA gates, pausing
  for manual user completion rather than bypassing controls.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from pydantic import BaseModel

from config import AppConfig
from models.intent import PlatformType


class SessionMetadata(BaseModel):
    """Non-sensitive session metadata persisted across runs."""

    platform: str
    profile_dir: str
    origin: str | None = None
    member_id: str | None = None
    trader_id: str | None = None
    username_hint: str | None = None
    authenticated: bool = False
    last_verified_at: str | None = None
    requires_manual_step: str | None = None


class SessionManager:
    """Manages persistent browser profiles, credential lookup, and auth detection."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.meta_dir = config.logs_dir / "sessions"
        self.meta_dir.mkdir(parents=True, exist_ok=True)

    def get_profile_dir(self, platform: PlatformType) -> Path:
        """Return a dedicated non-default Chromium profile dir for `platform`.

        Chrome 136+ refuses remote debugging on the default user profile directory,
        so each platform receives its own subdirectory under `profiles/`.
        """
        if self.config.browser.user_data_dir is not None:
            profile_dir = self.config.browser.user_data_dir
        else:
            profile_dir = self.config.profiles_dir / platform.value
        profile_dir.mkdir(parents=True, exist_ok=True)
        return profile_dir

    def _meta_path(self, platform: PlatformType) -> Path:
        return self.meta_dir / f"auth_{platform.value}.json"

    def load_metadata(self, platform: PlatformType) -> SessionMetadata:
        path = self._meta_path(platform)
        profile_dir = str(self.get_profile_dir(platform))
        if not path.exists():
            return SessionMetadata(platform=platform.value, profile_dir=profile_dir)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            meta = SessionMetadata(**data)
            meta.profile_dir = profile_dir
            return meta
        except (OSError, ValueError):
            return SessionMetadata(platform=platform.value, profile_dir=profile_dir)

    def save_metadata(
        self,
        platform: PlatformType,
        *,
        origin: str | None = None,
        member_id: str | None = None,
        trader_id: str | None = None,
        username_hint: str | None = None,
        authenticated: bool = False,
        requires_manual_step: str | None = None,
    ) -> SessionMetadata:
        """Persist strictly non-sensitive session status."""
        meta = SessionMetadata(
            platform=platform.value,
            profile_dir=str(self.get_profile_dir(platform)),
            origin=origin,
            member_id=member_id,
            trader_id=trader_id,
            username_hint=username_hint,
            authenticated=authenticated,
            last_verified_at=datetime.now(timezone.utc).isoformat() if authenticated else None,
            requires_manual_step=requires_manual_step,
        )
        self._meta_path(platform).write_text(meta.model_dump_json(indent=2), encoding="utf-8")
        return meta

    def get_t7_session_identifiers(self) -> dict[str, str]:
        """Return non-secret T7 member/trader session identifiers from env."""
        return {
            "member_id": (os.getenv("T7_MEMBER_ID") or "").strip(),
            "trader_id": (os.getenv("T7_TRADER_ID") or "").strip(),
        }

    def get_domain_scoped_secrets(self, platform: PlatformType, target_url: str | None) -> dict[str, dict[str, str]]:
        """Build browser-use 1.0.10 domain-scoped `sensitive_data` without exposing values.

        Only includes credentials bound strictly to the target origin (never global!).
        """
        if not target_url:
            return {}
        parsed = urlparse(target_url)
        if not parsed.scheme or not parsed.netloc:
            return {}
        origin = f"{parsed.scheme}://{parsed.netloc}"
        secrets_for_origin: dict[str, str] = {}

        prefix_map = {
            PlatformType.EUREX_T7: "T7",
            PlatformType.STOCK_TRADING: "BROKER",
            PlatformType.ECOMMERCE: "SHOP",
            PlatformType.FINANCIAL_DASHBOARD: "FIN",
        }
        prefix = prefix_map.get(platform)
        if prefix:
            user = (os.getenv(f"{prefix}_USERNAME") or "").strip()
            pwd = (os.getenv(f"{prefix}_PASSWORD") or "").strip()
            totp_seed = (os.getenv(f"{prefix}_TOTP_SEED") or "").strip()
            if user:
                secrets_for_origin[f"{prefix.lower()}_username"] = user
            if pwd:
                secrets_for_origin[f"{prefix.lower()}_password"] = pwd
            if totp_seed:
                # browser-use 1.0.10 automatically generates RFC 6238 TOTP for *_bu_2fa_code
                secrets_for_origin[f"{prefix.lower()}_bu_2fa_code"] = totp_seed

        # Optional OS keyring fallback (only if user installed `keyring`)
        if not secrets_for_origin and prefix:
            try:
                import keyring  # type: ignore[import-not-found]

                kr_pwd = keyring.get_password(f"browser-use-{platform.value}", os.getenv(f"{prefix}_USERNAME", "default"))
                if kr_pwd:
                    secrets_for_origin[f"{prefix.lower()}_password"] = kr_pwd
            except Exception:
                pass

        return {origin: secrets_for_origin} if secrets_for_origin else {}

    @staticmethod
    def build_auth_detection_instructions(platform: PlatformType) -> str:
        """Return instructions for detecting authenticated, expired, or MFA-gated sessions."""
        common = (
            "SESSION & AUTH CHECK:\n"
            "- First inspect whether the current page already shows an authenticated session before attempting login.\n"
            "- Look for session-expired banners, login forms, password inputs, OTP/MFA prompts, or CAPTCHA challenges.\n"
            "- If a password input exists AND credentials were supplied via sensitive_data, type them ONLY with "
            "type_secret(name, backendNodeId). NEVER print, echo, read back, or store credentials or cookies.\n"
            "- If an OTP, MFA prompt, hardware key prompt, or CAPTCHA challenge appears (and no automatic code applies), "
            "STOP immediately and call pause_for_manual_action describing what the user must complete manually. "
            "Do NOT attempt to bypass authentication or CAPTCHAs.\n"
        )
        if platform == PlatformType.EUREX_T7:
            return (
                common
                + "- On Eurex T7, check the header session status (e.g., CONNECTED / Participant / Trader ID). "
                "If Member ID / Trader ID differ from requested session values and a session banner exists, "
                "apply them only when authorized; do not guess credentials.\n"
            )
        return common

    @staticmethod
    def detect_manual_auth_gate(text: str) -> str | None:
        """Return a reason string if observed page text indicates OTP/MFA/CAPTCHA or expired login."""
        if not text:
            return None
        low = text.lower()
        checks = [
            ("captcha", ("verify you are human", "recaptcha", "hcaptcha", "cloudflare turnstile", "captcha")),
            ("mfa_or_otp", ("one-time password", "enter otp", "2fa code", "two-factor authentication", "authenticator app", "verification code")),
            ("session_expired", ("session expired", "please log in again", "re-authenticate", "unauthorized (401)")),
        ]
        for label, patterns in checks:
            if any(p in low for p in patterns):
                return label
        return None
