"""Configuration: reads environment variables (and .env) without exposing secrets."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

log = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_KEY_FILE = Path("~/.config/garmin/connect-personal-api-key").expanduser()
DEFAULT_STATE_DIR = Path("~/.config/garmin-mcp").expanduser()


class ConfigError(RuntimeError):
    pass


def _load_env() -> None:
    load_dotenv(PROJECT_ROOT / ".env", override=False)


def load_garmin_api_key() -> str:
    """Garmin personal API key: environment variable or file in ~/.config/garmin."""
    _load_env()
    key = os.environ.get("GARMIN_PERSONAL_API_KEY", "").strip()
    if key:
        return key
    key_file = Path(os.environ.get("GARMIN_API_KEY_FILE", DEFAULT_KEY_FILE)).expanduser()
    if key_file.is_file():
        if key_file.stat().st_mode & 0o077:
            raise ConfigError(f"{key_file} is readable by other users; run: chmod 600 {key_file}")
        key = key_file.read_text(encoding="utf-8").strip()
        if key:
            return key
    raise ConfigError(
        "Garmin API key not found. Save it to "
        f"{DEFAULT_KEY_FILE} (chmod 600) or set GARMIN_PERSONAL_API_KEY in .env"
    )


def _dashboard() -> dict:
    """Optional dashboard settings. A mistake here disables that part, never the MCP server."""
    out: dict = {}
    password = os.environ.get("DASHBOARD_PASSWORD", "").strip()
    if len(password) >= 12:
        out["dashboard_password"] = password
    elif password:
        log.error("DASHBOARD_PASSWORD must have at least 12 characters; the dashboard is disabled")
    if race := os.environ.get("DASHBOARD_RACE_DATE", "").strip():
        try:
            out["race_date"] = date.fromisoformat(race).isoformat()
        except ValueError:
            log.error("DASHBOARD_RACE_DATE must be YYYY-MM-DD; ignoring it")
    if (km := os.environ.get("DASHBOARD_RACE_KM", "").strip()) in ("10", "21", "42"):
        out["race_km"] = int(km)
    elif km:
        log.error("DASHBOARD_RACE_KM must be 10, 21 or 42; ignoring it")
    return out


@dataclass(frozen=True)
class ServerConfig:
    bearer_token: str = field(repr=False)
    port: int
    public_hostname: str | None
    rate_limit_per_minute: int
    state_dir: Path
    dashboard_password: str | None = field(default=None, repr=False)
    race_date: str | None = None
    race_km: int = 21

    @classmethod
    def from_env(cls) -> ServerConfig:
        _load_env()
        token = os.environ.get("MCP_BEARER_TOKEN", "").strip()
        if len(token) < 32:
            raise ConfigError(
                "MCP_BEARER_TOKEN is missing or too short. Generate one with: "
                'python3 -c "import secrets; print(secrets.token_urlsafe(32))"'
            )
        host = os.environ.get("PUBLIC_HOSTNAME", "").strip()
        host = host.removeprefix("https://").removeprefix("http://").rstrip("/") or None
        return cls(
            bearer_token=token,
            port=int(os.environ.get("MCP_PORT", "8765")),
            public_hostname=host,
            rate_limit_per_minute=int(os.environ.get("RATE_LIMIT_PER_MINUTE", "60")),
            state_dir=Path(os.environ.get("GARMIN_MCP_STATE_DIR", DEFAULT_STATE_DIR)).expanduser(),
            **_dashboard(),
        )
