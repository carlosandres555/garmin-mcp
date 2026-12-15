# Garmin Personal API endpoints used

Sources:
- [Personal API FAQ](https://developer.garmin.com/gc-developer-program/personal/personal-faq/) (token exchange)
- [Garmin's official Python client, Apache 2.0](https://github.com/garmin/connect-personal-api-python) (paths)
- [Official Swagger docs](https://developer.garmin.com/gc-developer-program/personal/swagger-docs/) (full reference)

Base URL: `https://personal.connectapi.garmin.com`

## Authentication

| | |
|---|---|
| Get a token | `POST /personalapitoken-service/personal-api/personal-api-key/token` with header `Authorization: ApiKey <key>` |
| Response | The access token (a JWT) as plain text; its expiry is the `exp` claim |
| Lifetime | 24 h or until the key expires. There is no refresh token: request a new one |
| Usage | `Authorization: Bearer <token>` on every GET |

## Data

| Used by | Request |
|---|---|
| `list_activities` | `GET /activitylist-service/activities/search/activities?start&limit[&startDate&endDate&activityType&activitySubType]` |
| `get_activity` | `GET /activity-service/activity/{activityId}` |
| `get_activity` (workouts) | `GET /activity-service/activity/{activityId}/workouts` |
| `get_activity`, `get_activity_streams` | `GET /download-service/files/activity/{activityId}` (ZIP with the original `.fit`) |
| `get_sleep` (one day) | `GET /sleep-service/sleep/dailySleep?date=YYYY-MM-DD` |
| `get_sleep` (range) | `GET /sleep-service/sleep/dailySleepSummariesByDate?startDate&endDate` |
| `get_hrv` | `GET /hrv-service/hrv/daily/{start}/{end}` |
| `get_daily_summary` | `GET /usersummary-service/v2/dailysummaries?startDate&endDate` |
| `get_user_zones` | `GET /biometric-service/heartRateZones/v2` |

Also available but not used yet: stress, steps, hydration, weight, nutrition, daily heart rate, VO2 max, fitness age, SpO2, Body Battery and profile. See the official client for the full list.

## Confirmed with real data (`scripts/probe.py`)

- **Token:** the response is a plain-text JWT whose `exp` is 24 h later. A missing or malformed header returns `400 {"error":"Authentication missing"}`.
- **Activity list:** a JSON array. It includes `activityId`, `averageSpeed`, `averageHR`, `averageRunningCadenceInStepsPerMinute` and also `hrTimeInZone_1..5` (seconds).
- **Activity detail:** metrics live in `summaryDTO`. `splitSummaries` groups by `splitType` (`INTERVAL_ACTIVE`, `INTERVAL_RECOVERY`, `RWD_RUN`, `RWD_WALK`, `RWD_STAND`). **It has no individual laps.**
- **Laps and zones come from the original FIT file:**
  - `lap` messages: `intensity`, `wkt_step_index`, `avg_heart_rate`, `avg_running_cadence`, `avg_stance_time`, etc.
  - the `time_in_zone` message with `reference_mesg == "session"`: `time_in_hr_zone` and `hr_zone_high_boundary`.
- **FIT cadence** is cycles/min per leg. Steps/min = (`avg_running_cadence` + `avg_fractional_cadence`) × 2.
- **Workouts:** `/workouts` returns the planned steps (`stepIndex`, `intensity`, `durationType`, `targetType`...). `stepIndex` matches the laps' `wkt_step_index`.
- **Sleep:** nights without data come back with every field set to `null`.
- **Rate limits:** not publicly documented; not hit so far.

Privacy: responses include your name, profile picture and GPS coordinates. `shape.compact()` strips them before anything is sent to Claude.
