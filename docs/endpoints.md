# Endpoints de la Garmin Personal API usados

Fuentes:
- [Personal API FAQ](https://developer.garmin.com/gc-developer-program/personal/personal-faq/) (token)
- [Cliente oficial de Garmin, Apache 2.0](https://github.com/garmin/connect-personal-api-python) (rutas)
- [Swagger oficial](https://developer.garmin.com/gc-developer-program/personal/swagger-docs/) (referencia completa)

Base URL: `https://personal.connectapi.garmin.com`

## Autenticación

| | |
|---|---|
| Obtener token | `POST /personalapitoken-service/personal-api/personal-api-key/token` con header `Authorization: ApiKey <clave>` |
| Respuesta | El access token (JWT) como texto plano; la expiración está en el claim `exp` |
| Duración | 24 h o hasta que expire la clave. No hay refresh token: se pide otro |
| Uso | `Authorization: Bearer <token>` en cada GET |

## Datos

| Uso en este repo | Request |
|---|---|
| `list_activities` | `GET /activitylist-service/activities/search/activities?start&limit[&startDate&endDate&activityType&activitySubType]` |
| `get_activity` | `GET /activity-service/activity/{activityId}` |
| `get_activity` (workouts) | `GET /activity-service/activity/{activityId}/workouts` |
| `get_activity_streams` | `GET /download-service/files/activity/{activityId}` (ZIP con el `.fit` original) |
| `get_sleep` (1 día) | `GET /sleep-service/sleep/dailySleep?date=YYYY-MM-DD` |
| `get_sleep` (rango) | `GET /sleep-service/sleep/dailySleepSummariesByDate?startDate&endDate` |
| `get_hrv` | `GET /hrv-service/hrv/daily/{start}/{end}` |
| `get_daily_summary` | `GET /usersummary-service/v2/dailysummaries?startDate&endDate` |
| `get_daily_summary` (Body Battery) | `GET /wellness-service/wellness/bodyBattery/reports/daily?startDate&endDate` |
| `get_user_zones` | `GET /biometric-service/heartRateZones/v2` |

Otros disponibles, sin usar todavía: estrés, pasos, hidratación, peso, nutrición, FC diaria, VO2 máx, edad física, SpO2 y perfil. La lista completa está en el cliente oficial.

## Confirmado con datos reales (`scripts/probe.py`)

- **Token:** la respuesta es un JWT en texto plano; `exp` es 24 h después. Si falta el header o está mal formado, Garmin responde `400 {"error":"Authentication missing"}`.
- **Lista de actividades:** es un array JSON. Trae `activityId`, `averageSpeed`, `averageHR`, `averageRunningCadenceInStepsPerMinute` y también `hrTimeInZone_1..5` (en segundos).
- **Detalle de actividad:** las métricas están en `summaryDTO`. `splitSummaries` agrupa por `splitType` (`INTERVAL_ACTIVE`, `INTERVAL_RECOVERY`, `RWD_RUN`, `RWD_WALK`, `RWD_STAND`). **No trae vueltas individuales.**
- **Vueltas y zonas:** se sacan del FIT original:
  - mensajes `lap`: `intensity`, `wkt_step_index`, `avg_heart_rate`, `avg_running_cadence`, `avg_stance_time`, etc.
  - mensaje `time_in_zone` con `reference_mesg == "session"`: `time_in_hr_zone` y `hr_zone_high_boundary`.
- **Cadencia en el FIT:** ciclos/min por pierna. Pasos/min = (`avg_running_cadence` + `avg_fractional_cadence`) × 2.
- **Workouts:** `/workouts` devuelve los pasos planificados (`stepIndex`, `intensity`, `durationType`, `targetType`...). `stepIndex` coincide con `wkt_step_index` de las vueltas.
- **Sueño:** las noches sin datos vienen con todos los campos en `null`.
- **Límites de rate:** no documentados; no los hemos alcanzado.

Privacidad: las respuestas incluyen nombre, foto de perfil y coordenadas GPS. `shape.compact()` los elimina antes de enviarlos a Claude.
