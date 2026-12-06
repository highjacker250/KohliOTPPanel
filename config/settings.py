"""Centralized configuration loader for Kohli OTP Bot and Mini App backend."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import List


PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _load_env_file(path: Path) -> None:
    """Load key=value pairs from a .env file without overriding existing env vars."""
    if not path.is_file():
        return
    try:
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value
    except OSError:
        pass


def load_project_env() -> None:
    """Load environment files in precedence order (root .env, config/.env)."""
    _load_env_file(PROJECT_ROOT / ".env")
    _load_env_file(PROJECT_ROOT / "config" / ".env")


load_project_env()


def _parse_int_list(raw: str, default: List[int]) -> List[int]:
    if not raw.strip():
        return list(default)
    result: List[int] = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            result.append(int(part))
        except ValueError:
            continue
    return result or list(default)


def _parse_str_list(raw: str) -> List[str]:
    return [item.strip() for item in raw.split(",") if item.strip()]


@dataclass(frozen=True)
class Settings:
    """Application settings shared between Telegram bot and Mini App backend."""

    bot_token: str
    admin_ids: List[int]
    webapp_url: str
    database_url: str
    miniapp_host: str
    miniapp_port: int
    session_ttl_seconds: int
    init_data_max_age_seconds: int
    db_path: Path
    data_dir: Path
    referral_hours: int
    allowed_origins: List[str]
    welcome_image_url: str
    require_postgres: bool = False

    @property
    def is_https_webapp(self) -> bool:
        return self.webapp_url.startswith("https://")


def get_settings() -> Settings:
    """Read current settings from environment variables."""
    load_project_env()
    data_dir = Path(os.getenv("DATA_DIR", str(PROJECT_ROOT))).resolve()
    db_path = Path(
        os.getenv("DB_PATH", str(PROJECT_ROOT / "database" / "kohli_otp.db"))
    ).resolve()
    raw_token = os.getenv("BOT_TOKEN", "").strip()
    if raw_token in {"replace_with_your_telegram_bot_token", "YOUR_BOT_TOKEN"}:
        raw_token = ""
    raw_webapp = (
        os.getenv("WEBAPP_URL", "").strip()
        or os.getenv("RENDER_EXTERNAL_URL", "").strip()
    ).rstrip("/")
    if raw_webapp in {"https://your-domain.example", "https://xxxx.trycloudflare.com"}:
        raw_webapp = ""
    elif raw_webapp and "://" not in raw_webapp and "." in raw_webapp:
        raw_webapp = f"https://{raw_webapp}"
    raw_port = os.getenv("PORT", "").strip() or os.getenv("MINIAPP_PORT", "8080").strip()
    require_pg = (
        os.getenv("REQUIRE_POSTGRES", "").strip().lower() in {"1", "true", "yes"}
        or os.getenv("RENDER", "").strip().lower() == "true"
        or bool(os.getenv("RENDER_SERVICE_ID", "").strip())
    )
    return Settings(
        bot_token=raw_token,
        admin_ids=_parse_int_list(os.getenv("ADMIN_IDS", "8912420883"), [8912420883]),
        webapp_url=raw_webapp,
        database_url=os.getenv("DATABASE_URL", "").strip(),
        miniapp_host=os.getenv("MINIAPP_HOST", "0.0.0.0").strip() or "0.0.0.0",
        miniapp_port=int(raw_port),
        session_ttl_seconds=int(os.getenv("SESSION_TTL_SECONDS", "86400")),
        init_data_max_age_seconds=int(os.getenv("INIT_DATA_MAX_AGE_SECONDS", "600")),
        db_path=db_path,
        data_dir=data_dir,
        referral_hours=max(1, int(os.getenv("REFERRAL_HOURS", "3"))),
        allowed_origins=_parse_str_list(os.getenv("ALLOWED_ORIGINS", "")),
        welcome_image_url=os.getenv(
            "WELCOME_IMAGE_URL",
            "https://i.ibb.co/Q3Vp6Z4H/the-shorekeeper-3840x2160-25523.jpg",
        ).strip(),
        require_postgres=require_pg,
    )
