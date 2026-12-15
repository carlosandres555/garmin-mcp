"""Servidor MCP (streamable-http) con tools de solo lectura sobre Garmin Connect."""

from __future__ import annotations

import asyncio
import functools
import logging
from datetime import date, timedelta
from typing import Any

import uvicorn
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.requests import Request
from starlette.responses import JSONResponse

from .config import ConfigError, ServerConfig, load_garmin_api_key
from .fit import parse_fit
from .garmin import GarminClient, GarminError
from .shape import build_activity, compact, summarize_activity

log = logging.getLogger("garmin_mcp")

mcp = MCPServer(
    name="garmin",
    instructions=(
        "Acceso de solo lectura a los datos de Garmin Connect del dueño de este servidor. "
        "Fechas en formato YYYY-MM-DD, hora local del usuario. Distancias en metros, "
        "duraciones en segundos, velocidades en m/s salvo que el campo diga otra cosa. "
        "Para analizar una sesión: list_activities para encontrar el id, luego get_activity."
    ),
)
READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)


def tool(fn):
    """Registra una tool de solo lectura; los errores previstos llegan a Claude con su motivo."""

    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        try:
            return await fn(*args, **kwargs)
        except (GarminError, ConfigError, ValueError) as e:
            raise ToolError(str(e)) from e

    return mcp.tool(annotations=READ_ONLY, structured_output=False)(wrapper)

_client: GarminClient | None = None


def client() -> GarminClient:
    global _client
    if _client is None:
        _client = GarminClient(load_garmin_api_key(), cache_file=ServerConfig.from_env().state_dir / "token.json")
    return _client


def _range(start_date: str | None, end_date: str | None, default_days: int) -> tuple[str, str]:
    end = date.fromisoformat(end_date) if end_date else date.today()
    start = date.fromisoformat(start_date) if start_date else end - timedelta(days=default_days - 1)
    if start > end:
        raise ValueError("start_date debe ser anterior o igual a end_date")
    if (end - start).days > 92:
        raise ValueError("Rango máximo: 93 días por consulta")
    return start.isoformat(), end.isoformat()


@tool
async def list_activities(
    start_date: str | None = None, end_date: str | None = None, limit: int = 20, activity_type: str | None = None
) -> dict[str, Any]:
    """Lista actividades (id, fecha, tipo, distancia, duración, ritmo, FC media/máx).

    start_date/end_date: YYYY-MM-DD (por defecto, últimos 14 días).
    activity_type: filtro opcional, p.ej. "running".
    """
    start, end = _range(start_date, end_date, 14)
    data = await client().search_activities(
        limit=max(1, min(limit, 100)), start_date=start, end_date=end, activity_type=activity_type
    )
    items = data if isinstance(data, list) else (data or {}).get("activityList", data)
    if isinstance(items, list):
        return {"start_date": start, "end_date": end, "activities": [summarize_activity(a) for a in items]}
    return {"start_date": start, "end_date": end, "raw": compact(data)}


@tool
async def get_activity(activity_id: int) -> dict[str, Any]:
    """Análisis completo de una sesión: resumen (ritmo, FC, cadencia, potencia, dinámica de carrera,
    training effect), resumen de intervalos (activo/recuperación), vueltas una por una con su paso del
    workout, tiempo en cada zona de FC y el workout planificado si lo hubo."""
    detail, blob, workouts = await asyncio.gather(
        client().get_activity(activity_id),
        client().download_activity(activity_id),
        client().get_activity_workouts(activity_id),
        return_exceptions=True,
    )
    if isinstance(detail, BaseException):
        raise detail
    fit = None
    if not isinstance(blob, BaseException):
        try:
            fit = await asyncio.to_thread(parse_fit, blob)
        except Exception:  # FIT corrupto o de formato inesperado: seguimos sin vueltas/zonas
            log.warning("No se pudo parsear el FIT de la actividad %s", activity_id)
    return build_activity(detail, fit, None if isinstance(workouts, BaseException) else workouts)


@tool
async def get_activity_streams(activity_id: int, every_seconds: int = 10) -> dict[str, Any]:
    """Series temporales del archivo FIT original: FC, velocidad/ritmo, cadencia, altitud, distancia, potencia.

    every_seconds: resolución del muestreo (5–120, por defecto 10) para no generar respuestas enormes.
    """
    blob = await client().download_activity(activity_id)
    parsed = await asyncio.to_thread(parse_fit, blob, max(5, min(every_seconds, 120)))
    return parsed["streams"]


@tool
async def get_sleep(start_date: str | None = None, end_date: str | None = None) -> dict[str, Any]:
    """Resumen de sueño por noche (por defecto, últimos 7 días)."""
    start, end = _range(start_date, end_date, 7)
    if start == end:
        return {"date": start, "sleep": compact(await client().get_daily_sleep(start))}
    return {"start_date": start, "end_date": end, "sleep": compact(await client().get_sleep_summaries(start, end))}


@tool
async def get_hrv(start_date: str | None = None, end_date: str | None = None) -> dict[str, Any]:
    """HRV nocturna por día (por defecto, últimos 7 días)."""
    start, end = _range(start_date, end_date, 7)
    return {"start_date": start, "end_date": end, "hrv": compact(await client().get_hrv_summaries(start, end))}


@tool
async def get_daily_summary(start_date: str | None = None, end_date: str | None = None) -> dict[str, Any]:
    """FC (mín/máx/reposo), pasos, calorías, minutos de intensidad, estrés, Body Battery y respiración
    por día (por defecto, últimos 7 días)."""
    start, end = _range(start_date, end_date, 7)
    return {"start_date": start, "end_date": end, "daily": compact(await client().get_daily_summaries(start, end))}


@tool
async def get_user_zones() -> dict[str, Any]:
    """Zonas de frecuencia cardiaca configuradas y su método de cálculo."""
    return {"heart_rate_zones": compact(await client().get_heart_rate_zones())}


async def health(_: Request) -> JSONResponse:
    return JSONResponse({"status": "ok"})


def build_app(cfg: ServerConfig):
    from .security import SecurityMiddleware

    hosts = ["127.0.0.1:*", "localhost:*", "[::1]:*"]
    origins = ["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*", "https://claude.ai"]
    if cfg.public_hostname:
        hosts.append(cfg.public_hostname)
        origins.append(f"https://{cfg.public_hostname}")
    app = mcp.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True, allowed_hosts=hosts, allowed_origins=origins
        ),
    )
    app.add_route("/health", health, methods=["GET"])
    return SecurityMiddleware(app, bearer_token=cfg.bearer_token, rate_limit_per_minute=cfg.rate_limit_per_minute)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # no loguear URLs/headers de cada request
    cfg = ServerConfig.from_env()
    load_garmin_api_key()  # falla rápido si no hay clave
    log.info("Escuchando en 127.0.0.1:%d/mcp (host público: %s)", cfg.port, cfg.public_hostname or "ninguno")
    # Solo localhost: el único acceso externo es a través del túnel.
    uvicorn.run(build_app(cfg), host="127.0.0.1", port=cfg.port, proxy_headers=False, access_log=False)


if __name__ == "__main__":
    main()
