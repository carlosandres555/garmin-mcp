"""Garmin Connect Personal API client.

Endpoints taken from Garmin's official client (Apache 2.0):
https://github.com/garmin/connect-personal-api-python
See docs/endpoints.md.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import time
from datetime import date
from pathlib import Path
from typing import Any

import httpx

BASE_URL = os.environ.get("GARMIN_PERSONAL_API_BASE_URL", "https://personal.connectapi.garmin.com").rstrip("/")
TOKEN_PATH = "/personalapitoken-service/personal-api/personal-api-key/token"
# Renew the token when less than 1 hour is left (it lasts 24 h; there are no refresh tokens).
REFRESH_WINDOW_SECONDS = 60 * 60

log = logging.getLogger(__name__)


class GarminError(RuntimeError):
    def __init__(self, status: int, path: str, detail: str = ""):
        super().__init__(f"Garmin returned {status} for {path}" + (f": {detail[:200]}" if detail else ""))
        self.status = status
        self.path = path


def _jwt_exp(token: str) -> float:
    """Read the JWT `exp` claim (signature not verified: only used to know when to renew)."""
    try:
        payload = token.split(".")[1]
        data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return float(data["exp"])
    except (IndexError, KeyError, ValueError, TypeError):
        # If it is not a readable JWT, assume 23 h to be safe.
        return time.time() + 23 * 3600


class TokenManager:
    """Exchange the personal API key for an access token and cache it (memory + 0600 file)."""

    def __init__(self, api_key: str, http: httpx.AsyncClient, cache_file: Path | None = None):
        self._api_key = api_key
        self._http = http
        self._cache_file = cache_file
        self._fingerprint = hashlib.sha256(f"{BASE_URL}\0{api_key}".encode()).hexdigest()
        self._token: str | None = None
        self._expires_at = 0.0
        self._lock = asyncio.Lock()
        self._load_cache()

    def _load_cache(self) -> None:
        if not self._cache_file or not self._cache_file.is_file():
            return
        try:
            data = json.loads(self._cache_file.read_text(encoding="utf-8"))
            if data.get("fingerprint") == self._fingerprint:
                self._token = data["access_token"]
                self._expires_at = float(data["expires_at"])
        except (OSError, ValueError, KeyError):
            log.warning("Invalid token cache; ignoring it")

    def _save_cache(self) -> None:
        if not self._cache_file:
            return
        self._cache_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(self._cache_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(
                {"fingerprint": self._fingerprint, "access_token": self._token, "expires_at": self._expires_at}, f
            )

    @property
    def expires_at(self) -> float:
        return self._expires_at

    async def get(self, *, force: bool = False) -> str:
        async with self._lock:
            if not force and self._token and self._expires_at - time.time() > REFRESH_WINDOW_SECONDS:
                return self._token
            log.info("Requesting a new access token from Garmin")
            r = await self._http.post(
                BASE_URL + TOKEN_PATH,
                headers={"Accept": "*/*", "Authorization": f"ApiKey {self._api_key}"},
            )
            if r.status_code != 200:
                # The response body is not included in case it echoes credentials.
                raise GarminError(r.status_code, TOKEN_PATH, "could not obtain a token (expired or revoked API key?)")
            self._token = r.text.strip()
            self._expires_at = _jwt_exp(self._token)
            self._save_cache()
            log.info("New token; expires in %.1f h", (self._expires_at - time.time()) / 3600)
            return self._token


def _iso(d: str | date) -> str:
    return d.isoformat() if isinstance(d, date) else d


class GarminClient:
    def __init__(self, api_key: str, cache_file: Path | None = None, timeout: float = 30.0):
        self._http = httpx.AsyncClient(timeout=timeout, follow_redirects=False)
        self.tokens = TokenManager(api_key, self._http, cache_file)

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _request(self, path: str, params: dict[str, Any] | None = None, accept: str = "application/json"):
        for attempt in (1, 2):
            token = await self.tokens.get(force=attempt == 2)
            r = await self._http.get(
                BASE_URL + path,
                params=params,
                headers={"Accept": accept, "Authorization": f"Bearer {token}"},
            )
            # A token can be invalidated before its exp: retry once with a fresh one.
            if r.status_code == 401 and attempt == 1:
                log.info("401 from Garmin; renewing token and retrying")
                continue
            if r.status_code >= 400:
                raise GarminError(r.status_code, path, r.text)
            return r
        raise AssertionError("unreachable")

    async def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        r = await self._request(path, params)
        return r.json() if r.content else None

    # --- Activities ---
    async def search_activities(
        self, *, start: int = 0, limit: int = 20, start_date: str | None = None, end_date: str | None = None,
        activity_type: str | None = None,
    ) -> Any:
        params: dict[str, Any] = {"start": start, "limit": limit}
        if start_date:
            params["startDate"] = start_date
        if end_date:
            params["endDate"] = end_date
        if activity_type:
            params["activityType"] = activity_type
        return await self.get("/activitylist-service/activities/search/activities", params)

    async def get_activity(self, activity_id: int) -> Any:
        return await self.get(f"/activity-service/activity/{int(activity_id)}")

    async def get_activity_workouts(self, activity_id: int) -> Any:
        return await self.get(f"/activity-service/activity/{int(activity_id)}/workouts")

    async def download_activity(self, activity_id: int) -> bytes:
        r = await self._request(
            f"/download-service/files/activity/{int(activity_id)}",
            accept="application/zip, application/x-zip-compressed, application/octet-stream",
        )
        return r.content

    # --- Health ---
    async def get_sleep_summaries(self, start: str, end: str) -> Any:
        return await self.get(
            "/sleep-service/sleep/dailySleepSummariesByDate", {"startDate": start, "endDate": end}
        )

    async def get_daily_sleep(self, day: str) -> Any:
        return await self.get("/sleep-service/sleep/dailySleep", {"date": day})

    async def get_hrv_summaries(self, start: str, end: str) -> Any:
        return await self.get(f"/hrv-service/hrv/daily/{start}/{end}")

    async def get_daily_summaries(self, start: str, end: str) -> Any:
        return await self.get("/usersummary-service/v2/dailysummaries", {"startDate": start, "endDate": end})

    async def get_heart_rate_zones(self) -> Any:
        return await self.get("/biometric-service/heartRateZones/v2")

    async def get_vo2max(self, start: str, end: str) -> Any:
        return await self.get(f"/metrics-service/metrics/maxmet/daily/{start}/{end}")

    async def get_profile_settings(self) -> Any:
        return await self.get("/userprofile-service/userprofile/settings")
