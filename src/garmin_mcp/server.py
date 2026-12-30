"""MCP server (streamable-http) exposing read-only Garmin Connect tools."""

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
        "Read-only access to the Garmin Connect data of this server's owner. "
        "Dates are YYYY-MM-DD in the user's local time. Distances in meters, durations in seconds, "
        "speeds in m/s unless the field name says otherwise; paces are min/km. "
        "To analyze a session: call list_activities to find its id, then get_activity."
    ),
)
READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)


def tool(fn):
    """Register a read-only tool; expected errors reach Claude with their reason."""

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
        raise ValueError("start_date must be on or before end_date")
    if (end - start).days > 92:
        raise ValueError("Maximum range is 93 days per request")
    return start.isoformat(), end.isoformat()


@tool
async def list_activities(
    start_date: str | None = None, end_date: str | None = None, limit: int = 20, activity_type: str | None = None
) -> dict[str, Any]:
    """List activities (id, date, type, distance, duration, pace, avg/max HR, time in HR zones).

    start_date/end_date: YYYY-MM-DD (default: last 14 days).
    activity_type: optional filter, e.g. "running".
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
    """Full analysis of one session: summary (pace, HR, cadence, power, running dynamics, training
    effect), interval summary (active/recovery), every lap with its workout step, time in each HR zone,
    and the planned workout if there was one."""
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
        except Exception:  # corrupt or unexpected FIT: continue without laps/zones
            log.warning("Could not parse the FIT file of activity %s", activity_id)
    return build_activity(detail, fit, None if isinstance(workouts, BaseException) else workouts)


@tool
async def get_activity_streams(activity_id: int, every_seconds: int = 10) -> dict[str, Any]:
    """Time series from the original FIT file: HR, speed/pace, cadence, altitude, distance, power.

    every_seconds: sampling interval (5-120, default 10) to keep responses small.
    """
    blob = await client().download_activity(activity_id)
    parsed = await asyncio.to_thread(parse_fit, blob, max(5, min(every_seconds, 120)))
    return parsed["streams"]


@tool
async def get_sleep(start_date: str | None = None, end_date: str | None = None) -> dict[str, Any]:
    """Sleep summary per night (default: last 7 days)."""
    start, end = _range(start_date, end_date, 7)
    if start == end:
        return {"date": start, "sleep": compact(await client().get_daily_sleep(start))}
    return {"start_date": start, "end_date": end, "sleep": compact(await client().get_sleep_summaries(start, end))}


@tool
async def get_hrv(start_date: str | None = None, end_date: str | None = None) -> dict[str, Any]:
    """Overnight HRV per day (default: last 7 days)."""
    start, end = _range(start_date, end_date, 7)
    return {"start_date": start, "end_date": end, "hrv": compact(await client().get_hrv_summaries(start, end))}


@tool
async def get_daily_summary(start_date: str | None = None, end_date: str | None = None) -> dict[str, Any]:
    """Daily HR (min/max/resting), steps, calories, intensity minutes, stress, Body Battery and
    respiration (default: last 7 days)."""
    start, end = _range(start_date, end_date, 7)
    return {"start_date": start, "end_date": end, "daily": compact(await client().get_daily_summaries(start, end))}


@tool
async def get_user_zones() -> dict[str, Any]:
    """Configured heart rate zones and how they are calculated."""
    return {"heart_rate_zones": compact(await client().get_heart_rate_zones())}


async def health(_: Request) -> JSONResponse:
    return JSONResponse({"status": "ok"})


def build_app(cfg: ServerConfig):
    from .dashboard import PATHS, Dashboard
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
    public_paths = ("/health",)
    if cfg.dashboard_password:  # these paths check their own password and session cookie
        dashboard = Dashboard(cfg, client)
        for path in PATHS:
            app.add_route(path, dashboard.handle, methods=["GET", "POST"])
        public_paths += PATHS
    return SecurityMiddleware(app, bearer_token=cfg.bearer_token, rate_limit_per_minute=cfg.rate_limit_per_minute,
                              public_paths=public_paths)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # do not log per-request URLs/headers
    cfg = ServerConfig.from_env()
    load_garmin_api_key()  # fail fast if the key is missing
    log.info("Listening on 127.0.0.1:%d/mcp (public host: %s)", cfg.port, cfg.public_hostname or "none")
    # Localhost only: the tunnel is the only way in from outside.
    uvicorn.run(build_app(cfg), host="127.0.0.1", port=cfg.port, proxy_headers=False, access_log=False)


if __name__ == "__main__":
    main()
