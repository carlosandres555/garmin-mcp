"""Configuración: lee variables de entorno (y .env) sin exponer secretos."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_KEY_FILE = Path("~/.config/garmin/connect-personal-api-key").expanduser()
DEFAULT_STATE_DIR = Path("~/.config/garmin-mcp").expanduser()


class ConfigError(RuntimeError):
    pass


def _load_env() -> None:
    load_dotenv(PROJECT_ROOT / ".env", override=False)


def load_garmin_api_key() -> str:
    """Clave personal de Garmin: variable de entorno o archivo en ~/.config/garmin."""
    _load_env()
    key = os.environ.get("GARMIN_PERSONAL_API_KEY", "").strip()
    if key:
        return key
    key_file = Path(os.environ.get("GARMIN_API_KEY_FILE", DEFAULT_KEY_FILE)).expanduser()
    if key_file.is_file():
        if key_file.stat().st_mode & 0o077:
            raise ConfigError(f"{key_file} es legible por otros usuarios; ejecuta: chmod 600 {key_file}")
        key = key_file.read_text(encoding="utf-8").strip()
        if key:
            return key
    raise ConfigError(
        "No se encontró la clave de Garmin. Guárdala en "
        f"{DEFAULT_KEY_FILE} (chmod 600) o en GARMIN_PERSONAL_API_KEY dentro de .env"
    )


@dataclass(frozen=True)
class ServerConfig:
    bearer_token: str = field(repr=False)
    port: int
    public_hostname: str | None
    rate_limit_per_minute: int
    state_dir: Path

    @classmethod
    def from_env(cls) -> ServerConfig:
        _load_env()
        token = os.environ.get("MCP_BEARER_TOKEN", "").strip()
        if len(token) < 32:
            raise ConfigError(
                "MCP_BEARER_TOKEN falta o es muy corto. Genera uno con: "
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
        )
