"""Optional web dashboard at /dashboard/, behind its own password (never the MCP bearer token).

Disabled unless DASHBOARD_PASSWORD is set. Data is synced from Garmin on demand, cached in the state
directory and refreshed in the background when it is older than SYNC_SECONDS.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import html
import json
import logging
import os
import re
import secrets
import time
from collections import deque
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from starlette.requests import Request
from starlette.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response

from .config import ServerConfig
from .fit import parse_fit
from .garmin import GarminClient
from .security import _client_ip
from .shape import build_activity, summarize_activity

log = logging.getLogger(__name__)

PATHS = ("/dashboard", "/dashboard/", "/dashboard/login", "/dashboard/logout", "/dashboard/data.js")
PAGE = Path(__file__).parent / "static" / "dashboard.html"
COOKIE = "garmin_dash"
SESSION_SECONDS = 30 * 24 * 3600
SYNC_SECONDS = 15 * 60
RETRY_SECONDS = 60
DETAILED_RUNS = 30
WELLNESS_DAYS = 30
MAX_FORM_BYTES = 4096


# --- Data ---

def _zone_seconds(points: list[dict[str, Any]], floors: list[int]) -> list[int]:
    """Seconds in zones 1-5 from a sampled stream (time below zone 1 is not counted)."""
    out = [0] * 6
    for a, b in zip(points, points[1:]):
        if a.get("hr"):
            out[sum(a["hr"] >= f for f in floors)] += min(b["t"] - a["t"], 30)
    return out[1:]


def _zone_floors(zones: Any) -> list[int] | None:
    by_sport = {z.get("sport"): z for z in zones or [] if isinstance(z, dict)}
    z = by_sport.get("RUNNING") or by_sport.get("DEFAULT")
    floors = [z.get(f"zone{i}Floor") for i in range(1, 6)] if z else []
    return floors if floors and all(floors) else None


def _moved(a: list[int] | None, b: list[int] | None) -> bool:
    """True if the zones really changed; the daily resting HR alone shifts them by 1-2 bpm."""
    return bool(a and b and len(a) == len(b) and any(abs(x - y) > 5 for x, y in zip(a, b)))


def build_detail(detail: dict, blob: bytes, workouts: Any, floors: list[int] | None) -> dict[str, Any]:
    """One run with laps, HR targets and a 20 s stream. Raises ValueError if there is no FIT file."""
    fit = parse_fit(blob, 10)
    a = build_activity(detail, fit, workouts)
    points = fit["streams"]["points"]
    kept = points[::2]
    planned = a.get("planned_workout") or [{}]
    keys = ("distance_km", "duration_s", "avg_pace_min_km", "avg_hr", "max_hr", "training_load")
    out = {
        "id": a.get("id"),
        "n": a.get("name"),
        "d": str(a.get("start_local", "")).replace("T", " ")[:16],
        "sum": {k: a["summary"].get(k) for k in keys},
        "laps": [
            {"st": x.get("workout_step"), "m": x.get("distance_m") or 0, "s": x.get("time_s") or 0,
             "p": x.get("pace_min_km"), "hr": x.get("avg_hr")}
            for x in fit["laps"]
        ],
        "steps": [
            {"st": s.get("step"), "lo": s.get("target_low"), "hi": s.get("target_high")}
            for s in planned[0].get("steps", []) if s.get("target") == "HEART_RATE"
        ],
        "t": [p["t"] for p in kept],
        "hr": [p.get("hr") for p in kept],
        "sp": [round(p.get("speed_mps") or 0, 2) for p in kept],
    }
    # Garmin's stored zone times use the zones configured that day. If they changed, recalculate.
    stored = (fit.get("hr_zones") or {}).get("zones", [])
    recorded = [z["bpm_from"] for z in stored if 1 <= z["zone"] <= 5 and z.get("bpm_from")]
    out["floors"] = floors if _moved(recorded, floors) else recorded or floors
    if out["floors"] is not recorded and recorded:
        out["z"] = _zone_seconds(points, floors)
    return out


def _run(a: dict[str, Any]) -> dict[str, Any]:
    s = summarize_activity(a)
    z = s.get("hr_time_in_zone_s")
    return {
        "id": s.get("id"), "d": str(s.get("start_local", ""))[:16], "km": s.get("distance_km") or 0,
        "s": int(s.get("duration_s") or 0), "hr": s.get("avg_hr"), "sp": a.get("averageSpeed"),
        "z": [z.get(f"z{i}", 0) for i in range(1, 6)] if z else None,
        "native": s.get("training_load") is not None,
    }


def _days(daily: Any, sleep: Any, hrv: Any) -> list[dict[str, Any]]:
    rows = daily.get("data", []) if isinstance(daily, dict) else daily or []
    nights = {x["calendarDate"]: x for x in sleep or [] if x.get("sleepTimeSeconds")}
    hrvs = {x["calendarDate"]: x for x in (hrv or {}).get("hrvSummaries") or []}
    out = []
    for x in rows:
        k = x["calendarDate"]
        n = nights.get(k, {})
        out.append({
            "d": k,
            "rhr": (x.get("heartRate") or {}).get("restingValue"),
            "hrv": hrvs.get(k, {}).get("lastNightAvg"),
            "sl": n.get("sleepTimeSeconds"),
            "sc": ((n.get("sleepScores") or {}).get("overall") or {}).get("value"),
            "bbmax": (x.get("bodyBattery") or {}).get("maxValue"),
        })
    return sorted(out, key=lambda r: r["d"])


async def sync(client: GarminClient, previous: dict[str, Any] | None = None) -> dict[str, Any]:
    """Fetch everything the page needs, reusing the run details that were already processed."""
    today = date.today()
    raw: list[dict[str, Any]] = []
    for start in range(0, 5000, 100):
        page = await client.search_activities(start=start, limit=100)
        page = page if isinstance(page, list) else (page or {}).get("activityList") or []
        raw += page
        if len(page) < 100:
            break
    raw = [a for a in raw if "running" in str((a.get("activityType") or {}).get("typeKey"))]
    runs = [_run(a) for a in raw]

    first, last = (today - timedelta(days=WELLNESS_DAYS - 1)).isoformat(), today.isoformat()
    vo2_from = (today - timedelta(days=89)).isoformat()
    daily, sleep, hrv, vo2, zones = await asyncio.gather(
        client.get_daily_summaries(first, last), client.get_sleep_summaries(first, last),
        client.get_hrv_summaries(first, last), client.get_vo2max(vo2_from, last), client.get_heart_rate_zones(),
    )
    floors = _zone_floors(zones)

    details = {d["id"]: d for d in (previous or {}).get("det", []) if not _moved(d.get("floors"), floors)}
    no_fit = set(previous.get("no_fit", [])) if previous else set()
    recent = [r["id"] for r in runs[:DETAILED_RUNS]]
    for i in recent:
        if i in details or i in no_fit:
            continue
        try:
            blob = await client.download_activity(i)
            detail, workouts = await asyncio.gather(client.get_activity(i), client.get_activity_workouts(i))
            details[i] = await asyncio.to_thread(build_detail, detail, blob, workouts, floors)
        except ValueError:  # imported activities have no original FIT file
            no_fit.add(i)
        except Exception as e:  # one bad activity must not break the page; retried on the next sync
            log.warning("Could not load the detail of activity %s (%s)", i, type(e).__name__)
    det = [details[i] for i in recent if i in details]
    fixed = {d["id"]: d["z"] for d in det if d.get("z")}
    for r in runs:
        r["z"] = fixed.get(r["id"], r["z"])
    native = [r["d"] for r in runs if r.pop("native")]
    points = [x["generic"] for x in vo2 or [] if x.get("generic")]
    return {
        "today": last, "synced": datetime.now().strftime("%Y-%m-%d %H:%M"), "ts": time.time(),
        "runs": runs, "days": _days(daily, sleep, hrv), "det": det, "floors": floors,
        "vo2": [[p["calendarDate"], p["vo2MaxPreciseValue"]] for p in points if p.get("vo2MaxPreciseValue")],
        "native_since": min(native)[:10] if native else None, "no_fit": sorted(no_fit),
    }


class Store:
    """Serves the last good data at once and refreshes it in the background."""

    def __init__(self, client: Callable[[], GarminClient], cache_file: Path):
        self._client = client
        self._file = cache_file
        self._data: dict[str, Any] | None = None
        self._lock = asyncio.Lock()
        self._task: asyncio.Task | None = None
        self._tried = 0.0

    def _load(self) -> None:
        try:
            self._data = json.loads(self._file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass

    def _fresh(self) -> bool:
        d = self._data
        return bool(d and d["today"] == date.today().isoformat() and time.time() - d["ts"] < SYNC_SECONDS)

    async def refresh(self) -> None:
        async with self._lock:
            if self._fresh() or time.time() - self._tried < RETRY_SECONDS:
                return
            self._tried = time.time()
            self._data = await sync(self._client(), self._data)
            self._file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            tmp = self._file.with_suffix(".tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(self._data, f)
            tmp.replace(self._file)

    async def _refresh_quietly(self) -> None:
        try:
            await self.refresh()
        except Exception as e:
            log.warning("Dashboard sync failed; keeping the previous data (%s)", type(e).__name__)

    async def get(self) -> dict[str, Any] | None:
        if self._data is None:
            self._load()
        if self._data is None:
            await self._refresh_quietly()
        elif not self._fresh() and (self._task is None or self._task.done()):
            self._task = asyncio.create_task(self._refresh_quietly())
        return self._data


# --- Web ---

LOGIN = """<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Panel del corredor</title><style>
*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;padding:16px;color-scheme:dark;
background:linear-gradient(#3b2a35,#a14a45 60%,#f3a072);color:#f7f1ec;font:16px/1.5 system-ui,sans-serif}
form{background:#191615;border-radius:18px;padding:28px;width:100%;max-width:380px;display:grid;gap:14px}
h1{margin:0;font-size:28px;line-height:1.1}label{display:grid;gap:6px}p{margin:0;color:#ffb39c}
input,button{font:inherit;min-height:48px;border-radius:10px;padding:0 14px}
input{background:#2f2926;border:1px solid #6b605a;color:inherit;width:100%}
button{border:0;background:#f7f1ec;color:#191615;font-weight:650;cursor:pointer}
:focus-visible{outline:2px solid #1a9fb0;outline-offset:2px}</style></head><body>
<form method="post" action="/dashboard/login"><h1>Panel del corredor</h1>__ERROR__
<input type="text" name="username" value="panel" autocomplete="username" hidden>
<label for="password">Contraseña<input id="password" name="password" type="password"
autocomplete="current-password" required autofocus></label><button>Entrar</button></form></body></html>"""


class Dashboard:
    def __init__(self, cfg: ServerConfig, client: Callable[[], GarminClient]):
        self._password = (cfg.dashboard_password or "").encode()
        # Derived from both secrets: changing either one signs every device out.
        self._key = hashlib.sha256(b"garmin-dashboard\0" + cfg.bearer_token.encode() + b"\0" + self._password).digest()
        self._hosts = {"127.0.0.1", "localhost"} | ({cfg.public_hostname.lower()} if cfg.public_hostname else set())
        self._race = {"date": cfg.race_date, "km": cfg.race_km} if cfg.race_date else None
        self._fails: dict[str, deque[float]] = {}
        self.store = Store(client, cfg.state_dir / "dashboard.json")

    def _sign(self, value: str) -> str:
        return hmac.new(self._key, value.encode(), hashlib.sha256).hexdigest()

    def _signed_in(self, request: Request) -> bool:
        expires, _, sig = request.cookies.get(COOKIE, "").partition(".")
        if not re.fullmatch(r"[0-9]{1,12}", expires):
            return False
        return hmac.compare_digest(sig.encode(), self._sign(expires).encode()) and int(expires) > time.time()

    def _blocked(self, ip: str) -> bool:
        """8 wrong passwords per IP, or 200 in total, every 15 minutes."""
        cutoff = time.monotonic() - 15 * 60
        for k in list(self._fails):
            while self._fails[k] and self._fails[k][0] < cutoff:
                self._fails[k].popleft()
            if not self._fails[k]:
                del self._fails[k]
        return len(self._fails.get(ip, ())) >= 8 or sum(map(len, self._fails.values())) >= 200

    @staticmethod
    def _secure(r: Response, nonce: str = "") -> Response:
        script = f"'self' 'nonce-{nonce}'" if nonce else "'none'"
        r.headers.update({
            "cache-control": "no-store", "x-content-type-options": "nosniff", "x-frame-options": "DENY",
            "referrer-policy": "no-referrer", "cross-origin-resource-policy": "same-origin",
            "x-robots-tag": "noindex, nofollow",
            "content-security-policy": (
                f"default-src 'none'; script-src {script}; style-src 'unsafe-inline' https://fonts.googleapis.com; "
                "font-src https://fonts.gstatic.com; img-src data:; form-action 'self'; base-uri 'none'; "
                "frame-ancestors 'none'"
            ),
        })
        return r

    def _login_page(self, error: str = "", status: int = 200) -> Response:
        note = f'<p role="alert">{html.escape(error)}</p>' if error else ""
        return self._secure(HTMLResponse(LOGIN.replace("__ERROR__", note), status_code=status))

    async def handle(self, request: Request) -> Response:
        if (request.url.hostname or "").lower() not in self._hosts:
            return self._secure(PlainTextResponse("Invalid host", status_code=421))
        path, post = request.url.path, request.method == "POST"
        if path == "/dashboard/login":
            return await self._login(request) if post else self._login_page()
        if path == "/dashboard/logout":
            r = RedirectResponse("/dashboard/login", status_code=303)
            if post:
                r.delete_cookie(COOKIE, path="/dashboard")
            return self._secure(r)
        if post:
            return self._secure(PlainTextResponse("Method not allowed", status_code=405))
        if not self._signed_in(request):
            if path == "/dashboard/data.js":
                return self._secure(PlainTextResponse("Unauthorized", status_code=401))
            return self._secure(RedirectResponse("/dashboard/login", status_code=303))
        if path == "/dashboard":
            return self._secure(RedirectResponse("/dashboard/", status_code=303))
        if path == "/dashboard/data.js":
            data = await self.store.get()
            if data is None:
                return self._secure(PlainTextResponse("window.GARMIN=null;", media_type="text/javascript"))
            public = {k: v for k, v in data.items() if k not in ("no_fit", "ts")} | {"race": self._race, "live": True}
            return self._secure(PlainTextResponse(f"window.GARMIN={json.dumps(public)};", media_type="text/javascript"))
        nonce = secrets.token_urlsafe(16)
        page = PAGE.read_text(encoding="utf-8").replace("__NONCE__", nonce)
        return self._secure(HTMLResponse(page), nonce)

    async def _login(self, request: Request) -> Response:
        ip = _client_ip(request.scope)
        if self._blocked(ip):
            log.warning("Dashboard login blocked after too many attempts (ip=%s)", ip)
            return self._login_page("Demasiados intentos. Espera 15 minutos.", 429)
        body = b""
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_FORM_BYTES:
                return self._secure(PlainTextResponse("Too large", status_code=413))
        given = parse_qs(body.decode("utf-8", "replace")).get("password", [""])[0].strip().encode()
        if not hmac.compare_digest(given, self._password):
            self._fails.setdefault(ip, deque()).append(time.monotonic())
            log.warning("Wrong dashboard password (ip=%s)", ip)
            return self._login_page("Contraseña incorrecta.", 401)
        self._fails.pop(ip, None)
        expires = str(int(time.time()) + SESSION_SECONDS)
        r = RedirectResponse("/dashboard/", status_code=303)
        r.set_cookie(COOKIE, f"{expires}.{self._sign(expires)}", max_age=SESSION_SECONDS, path="/dashboard",
                     secure=True, httponly=True, samesite="lax")
        return self._secure(r)
