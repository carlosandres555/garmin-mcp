"""Parseo del archivo FIT original (dentro del ZIP que entrega Garmin).

Extrae, en una sola pasada: vueltas (laps), tiempo en zonas de la sesión y series temporales.
No se exportan coordenadas GPS.
"""

from __future__ import annotations

import io
import zipfile
from datetime import datetime
from typing import Any

import fitdecode

# Campos estándar del mensaje `record` del SDK FIT -> nombre de salida.
_RECORD_FIELDS = {
    "heart_rate": "hr",
    "enhanced_speed": "speed_mps",
    "speed": "speed_mps",
    "cadence": "cadence",
    "enhanced_altitude": "alt_m",
    "altitude": "alt_m",
    "distance": "dist_m",
    "power": "power_w",
}


def _fit_bytes(blob: bytes) -> bytes:
    if blob[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            names = [n for n in z.namelist() if n.lower().endswith(".fit")]
            if not names:
                raise ValueError("El ZIP no contiene un archivo .fit")
            return z.read(names[0])
    return blob


def pace(speed_mps: Any) -> str | None:
    if not isinstance(speed_mps, (int, float)) or speed_mps <= 0.3:
        return None
    sec = round(1000 / speed_mps)
    return f"{sec // 60}:{sec % 60:02d}"


def _num(v: Any, nd: int = 1) -> Any:
    return round(v, nd) if isinstance(v, float) else v


def _v(frame: fitdecode.FitDataMessage, name: str) -> Any:
    return frame.get_value(name, fallback=None)


def _spm(frame: fitdecode.FitDataMessage, base: str, frac: str) -> float | None:
    """Cadencia de carrera en pasos/min (FIT la guarda en ciclos/min por pierna)."""
    c = _v(frame, base)
    if not isinstance(c, (int, float)):
        return None
    f = _v(frame, frac)
    return round((c + (f if isinstance(f, (int, float)) else 0)) * 2)


def _lap(i: int, f: fitdecode.FitDataMessage) -> dict[str, Any]:
    speed = _v(f, "enhanced_avg_speed") or _v(f, "avg_speed")
    lap = {
        "lap": i,
        "intensity": _v(f, "intensity"),
        "trigger": _v(f, "lap_trigger"),
        "workout_step": _v(f, "wkt_step_index"),
        "distance_m": _num(_v(f, "total_distance"), 0),
        "time_s": _num(_v(f, "total_timer_time"), 0),
        "pace_min_km": pace(speed),
        "avg_hr": _v(f, "avg_heart_rate"),
        "max_hr": _v(f, "max_heart_rate"),
        "cadence_spm": _spm(f, "avg_running_cadence", "avg_fractional_cadence") or _v(f, "avg_cadence"),
        "avg_power_w": _v(f, "avg_power"),
        "ground_contact_ms": _num(_v(f, "avg_stance_time")),
        "vertical_osc_mm": _num(_v(f, "avg_vertical_oscillation")),
        "vertical_ratio_pct": _num(_v(f, "avg_vertical_ratio")),
        "step_length_mm": _num(_v(f, "avg_step_length"), 0),
        "ascent_m": _v(f, "total_ascent"),
        "descent_m": _v(f, "total_descent"),
    }
    return {k: v for k, v in lap.items() if v is not None}


def _zones(f: fitdecode.FitDataMessage) -> dict[str, Any] | None:
    times = _v(f, "time_in_hr_zone")
    bounds = _v(f, "hr_zone_high_boundary")
    if not times or not bounds:
        return None
    # Convención FIT: zona 0 = por debajo de bounds[0]; zona i = (bounds[i-1], bounds[i]].
    zones = []
    for i, secs in enumerate(times):
        if secs is None:
            continue
        lo = bounds[i - 1] if 0 < i <= len(bounds) else None
        hi = bounds[i] if i < len(bounds) else None
        zones.append({"zone": i, "bpm_from": lo, "bpm_to": hi, "seconds": round(secs)})
    return {
        "method": _v(f, "hr_calc_type"),
        "max_hr": _v(f, "max_heart_rate"),
        "resting_hr": _v(f, "resting_heart_rate"),
        "threshold_hr": _v(f, "threshold_heart_rate"),
        "zones": [z for z in zones if z["seconds"] or 1 <= z["zone"] <= 5],
    }


def parse_fit(blob: bytes, every_seconds: int | None = None) -> dict[str, Any]:
    """Devuelve laps, zonas de la sesión y (si every_seconds) series submuestreadas."""
    laps: list[dict[str, Any]] = []
    zones: dict[str, Any] | None = None
    points: list[dict[str, Any]] = []
    t0: datetime | None = None
    last_kept = -(every_seconds or 0)

    with fitdecode.FitReader(io.BytesIO(_fit_bytes(blob))) as reader:
        for frame in reader:
            if not isinstance(frame, fitdecode.FitDataMessage):
                continue
            if frame.name == "lap":
                laps.append(_lap(len(laps) + 1, frame))
            elif frame.name == "time_in_zone" and _v(frame, "reference_mesg") == "session":
                zones = _zones(frame)
            elif frame.name == "record" and every_seconds:
                ts = _v(frame, "timestamp")
                if not isinstance(ts, datetime):
                    continue
                t0 = t0 or ts
                elapsed = int((ts - t0).total_seconds())
                if elapsed - last_kept < every_seconds:
                    continue
                point: dict[str, Any] = {"t": elapsed}
                for fit_name, out in _RECORD_FIELDS.items():
                    v = _v(frame, fit_name)
                    if out not in point and isinstance(v, (int, float)):
                        point[out] = _num(v, 2)
                if p := pace(point.get("speed_mps")):
                    point["pace"] = p
                points.append(point)
                last_kept = elapsed

    out: dict[str, Any] = {"laps": laps, "hr_zones": zones}
    if every_seconds:
        out["streams"] = {
            "start_utc": t0.isoformat() if t0 else None,
            "every_seconds": every_seconds,
            "fields": {"t": "segundos desde el inicio", "hr": "lpm", "speed_mps": "m/s", "pace": "min/km",
                       "cadence": "FIT crudo (carrera: ciclos/min por pierna, x2 = pasos/min)", "alt_m": "m",
                       "dist_m": "m acumulados", "power_w": "W"},
            "points": points,
        }
    return out
