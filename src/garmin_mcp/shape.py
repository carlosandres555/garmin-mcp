"""Da forma compacta a las respuestas de Garmin para que ocupen poco contexto en Claude.

Nombres de campo confirmados contra respuestas reales con `scripts/probe.py`.
Se eliminan datos innecesarios y sensibles: coordenadas GPS, nombre, foto de perfil, IDs de usuario.
"""

from __future__ import annotations

import re
from typing import Any

from .fit import pace

_SENSITIVE = re.compile(
    r"(latitude|longitude|^owner|profileimage|fullname|displayname|userprofile|^uuid$|activityuuid|^userInfoDto$)",
    re.IGNORECASE,
)


def compact(value: Any) -> Any:
    """Quita None, strings/listas/dicts vacíos y campos sensibles, recursivamente."""
    if isinstance(value, dict):
        out = {k: compact(v) for k, v in value.items() if not _SENSITIVE.search(k)}
        return {k: v for k, v in out.items() if v not in (None, "", [], {})}
    if isinstance(value, list):
        return [compact(v) for v in value if v is not None]
    return value


def _r(v: Any, nd: int = 1) -> Any:
    return round(v, nd) if isinstance(v, float) else v


def _type(t: Any) -> Any:
    return t.get("typeKey") if isinstance(t, dict) else t


def summarize_activity(a: dict[str, Any]) -> dict[str, Any]:
    """Fila de la lista de actividades."""
    zones = {f"z{i}": round(a[f"hrTimeInZone_{i}"]) for i in range(1, 6) if a.get(f"hrTimeInZone_{i}") is not None}
    summary = compact({
        "id": a.get("activityId"),
        "name": a.get("activityName"),
        "start_local": a.get("startTimeLocal"),
        "type": _type(a.get("activityType")),
        "distance_km": _r((a.get("distance") or 0) / 1000, 2) if a.get("distance") else None,
        "duration_s": _r(a.get("duration"), 0),
        "moving_s": _r(a.get("movingDuration"), 0),
        "avg_pace_min_km": pace(a.get("averageSpeed")),
        "avg_hr": _r(a.get("averageHR"), 0),
        "max_hr": _r(a.get("maxHR"), 0),
        "avg_cadence_spm": _r(a.get("averageRunningCadenceInStepsPerMinute"), 0),
        "elev_gain_m": _r(a.get("elevationGain"), 0),
        "training_effect": a.get("trainingEffectLabel"),
        "aerobic_te": a.get("aerobicTrainingEffect"),
        "training_load": _r(a.get("activityTrainingLoad"), 0),
        "laps": a.get("lapCount"),
        "hr_time_in_zone_s": zones,
    })
    return summary if "id" in summary else compact(a)


def _summary(s: dict[str, Any]) -> dict[str, Any]:
    return compact({
        "distance_km": _r((s.get("distance") or 0) / 1000, 2) if s.get("distance") else None,
        "duration_s": _r(s.get("duration"), 0),
        "moving_s": _r(s.get("movingDuration"), 0),
        "elapsed_s": _r(s.get("elapsedDuration"), 0),
        "avg_pace_min_km": pace(s.get("averageSpeed")),
        "avg_moving_pace_min_km": pace(s.get("averageMovingSpeed")),
        "grade_adjusted_pace_min_km": pace(s.get("avgGradeAdjustedSpeed")),
        "best_pace_min_km": pace(s.get("maxSpeed")),
        "avg_hr": _r(s.get("averageHR"), 0),
        "max_hr": _r(s.get("maxHR"), 0),
        "min_hr": _r(s.get("minHR"), 0),
        "avg_cadence_spm": _r(s.get("averageRunCadence"), 0),
        "max_cadence_spm": _r(s.get("maxRunCadence"), 0),
        "avg_power_w": _r(s.get("averagePower"), 0),
        "max_power_w": _r(s.get("maxPower"), 0),
        "normalized_power_w": _r(s.get("normalizedPower"), 0),
        "ground_contact_ms": _r(s.get("groundContactTime"), 0),
        "stride_length_cm": _r(s.get("strideLength"), 1),
        "vertical_osc_cm": _r(s.get("verticalOscillation"), 1),
        "vertical_ratio_pct": _r(s.get("verticalRatio"), 1),
        "elev_gain_m": _r(s.get("elevationGain"), 0),
        "elev_loss_m": _r(s.get("elevationLoss"), 0),
        "calories": _r(s.get("calories"), 0),
        "steps": s.get("steps"),
        "aerobic_te": s.get("trainingEffect"),
        "anaerobic_te": s.get("anaerobicTrainingEffect"),
        "training_effect_label": s.get("trainingEffectLabel"),
        "aerobic_te_message": s.get("aerobicTrainingEffectMessage"),
        "anaerobic_te_message": s.get("anaerobicTrainingEffectMessage"),
        "training_load": _r(s.get("activityTrainingLoad"), 0),
        "rpe": s.get("directWorkoutRpe"),
        "feel": s.get("directWorkoutFeel"),
        "body_battery_change": s.get("differenceBodyBattery"),
        "moderate_intensity_min": s.get("moderateIntensityMinutes"),
        "vigorous_intensity_min": s.get("vigorousIntensityMinutes"),
    })


def _split_summary(s: dict[str, Any]) -> dict[str, Any]:
    return compact({
        "type": s.get("splitType"),
        "count": s.get("noOfSplits"),
        "distance_m": _r(s.get("distance"), 0),
        "duration_s": _r(s.get("duration"), 0),
        "avg_pace_min_km": pace(s.get("averageSpeed")),
        "avg_hr": _r(s.get("averageHR"), 0),
        "max_hr": _r(s.get("maxHR"), 0),
        "avg_cadence_spm": _r(s.get("averageRunCadence"), 0),
        "avg_power_w": _r(s.get("averagePower"), 0),
    })


def _workout(w: dict[str, Any]) -> dict[str, Any]:
    return compact({
        "name": w.get("workoutName"),
        "sport": w.get("sport"),
        "steps": [
            compact({
                "step": st.get("stepIndex"),
                "name": st.get("name"),
                "intensity": st.get("intensity"),
                "duration": f"{st.get('durationValue')} ({st.get('durationType')})",
                "target": st.get("targetType"),
                "target_low": st.get("targetValueLow"),
                "target_high": st.get("targetValueHigh"),
                "notes": st.get("notes"),
            })
            for st in w.get("steps") or []
        ],
    })


def build_activity(detail: dict[str, Any], fit: dict[str, Any] | None, workouts: Any) -> dict[str, Any]:
    """Equivalente a las capturas de Garmin Connect: resumen, intervalos/vueltas y tiempo en zonas."""
    s = detail.get("summaryDTO") or {}
    out: dict[str, Any] = compact({
        "id": detail.get("activityId"),
        "name": detail.get("activityName"),
        "type": _type(detail.get("activityTypeDTO")),
        "start_local": s.get("startTimeLocal"),
        "timezone": (detail.get("timeZoneUnitDTO") or {}).get("timeZone"),
        "location": detail.get("locationName"),
        "summary": _summary(s),
        "interval_summary": [_split_summary(x) for x in detail.get("splitSummaries") or []],
    })
    if fit:
        out["hr_zones"] = fit.get("hr_zones")
        out["laps"] = fit.get("laps")
    if isinstance(workouts, list) and workouts:
        out["planned_workout"] = [_workout(w) for w in workouts]
        out["note"] = "laps[].workout_step corresponde a planned_workout[].steps[].step"
    return compact(out)
