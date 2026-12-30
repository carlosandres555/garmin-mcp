import time

import httpx
import pytest

from garmin_mcp import dashboard as d
from garmin_mcp.config import ServerConfig
from garmin_mcp.server import build_app

TOKEN = "t" * 43
PASSWORD = "correct horse battery"
DATA = {"today": "2030-01-02", "ts": 0, "no_fit": [1], "runs": [], "marker": "private-data"}


def _app(tmp_path, monkeypatch, password=PASSWORD):
    async def get(self):
        return DATA

    monkeypatch.setattr(d.Store, "get", get)
    return build_app(ServerConfig(bearer_token=TOKEN, port=0, public_hostname="garmin.example.com",
                                  rate_limit_per_minute=100, state_dir=tmp_path, dashboard_password=password))


@pytest.fixture
def app(tmp_path, monkeypatch):
    return _app(tmp_path, monkeypatch)


def _client(app, host="garmin.example.com"):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=f"https://{host}")


async def test_disabled_without_password(tmp_path, monkeypatch):
    async with _client(_app(tmp_path, monkeypatch, None)) as c:
        for path in d.PATHS:
            assert (await c.get(path)).status_code == 401


async def test_needs_login(app):
    async with _client(app) as c:
        assert (await c.get("/dashboard/")).headers["location"] == "/dashboard/login"
        r = await c.get("/dashboard/data.js")
        assert r.status_code == 401 and "private-data" not in r.text
        # The MCP token does not open the dashboard.
        r = await c.get("/dashboard/data.js", headers={"authorization": f"Bearer {TOKEN}"})
        assert r.status_code == 401


async def test_login_and_logout(app):
    async with _client(app) as c:
        r = await c.post("/dashboard/login", data={"password": PASSWORD})
        cookie = r.headers["set-cookie"].lower()
        assert r.status_code == 303
        assert all(x in cookie for x in ("httponly", "secure", "samesite=lax", "path=/dashboard"))
        page = await c.get("/dashboard/")
        assert page.status_code == 200 and "__NONCE__" not in page.text
        assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
        r = await c.get("/dashboard/data.js")
        assert "private-data" in r.text and "no_fit" not in r.text and r.headers["cache-control"] == "no-store"
        # The dashboard session does not open the MCP endpoint.
        assert (await c.post("/mcp", json={})).status_code == 401
        await c.post("/dashboard/logout")
        assert (await c.get("/dashboard/data.js")).status_code == 401


async def test_forged_and_expired_cookies(app, tmp_path):
    cfg = ServerConfig(bearer_token=TOKEN, port=0, public_hostname=None, rate_limit_per_minute=5,
                       state_dir=tmp_path, dashboard_password=PASSWORD)
    old = str(int(time.time()) - 10)
    future = str(int(time.time()) + 1000)
    expired = f"{old}.{d.Dashboard(cfg, None)._sign(old)}"
    for value in (expired, f"{future}.{'0' * 64}", f"{future}.", "x", ""):
        async with _client(app) as c:
            r = await c.get("/dashboard/data.js", headers={"cookie": f"{d.COOKIE}={value}"})
            assert r.status_code == 401


async def test_too_many_wrong_passwords(app):
    async with _client(app) as c:
        h = {"x-forwarded-for": "1.2.3.4"}
        codes = [(await c.post("/dashboard/login", data={"password": "nope"}, headers=h)).status_code for _ in range(9)]
        assert codes == [401] * 8 + [429]
        # Even the right password waits; another IP is not affected.
        assert (await c.post("/dashboard/login", data={"password": PASSWORD}, headers=h)).status_code == 429
        h = {"x-forwarded-for": "5.6.7.8"}
        assert (await c.post("/dashboard/login", data={"password": PASSWORD}, headers=h)).status_code == 303


async def test_host_and_body_limits(app):
    async with _client(app, "evil.example.com") as c:
        assert (await c.get("/dashboard/login")).status_code == 421
    async with _client(app) as c:
        assert (await c.post("/dashboard/login", content=b"a" * 5000)).status_code == 413


async def test_failed_sync_keeps_previous_data(tmp_path):
    def broken():
        raise RuntimeError("down")

    store = d.Store(broken, tmp_path / "x.json")
    assert await store.get() is None
    store._data = DATA
    assert await store.get() is DATA
    await store._task
    assert store._data is DATA


def test_zone_helpers():
    zones = [{"sport": "RUNNING", **{f"zone{i}Floor": 100 + i * 10 for i in range(1, 6)}}]
    assert d._zone_floors(zones) == [110, 120, 130, 140, 150]
    points = [{"t": 0, "hr": 90}, {"t": 10, "hr": 115}, {"t": 20, "hr": 155}, {"t": 30, "hr": 155}]
    assert d._zone_seconds(points, [110, 120, 130, 140, 150]) == [10, 0, 0, 0, 10]
    # Small daily shifts are ignored; a real change of zones is not.
    assert not d._moved([126, 141, 156], [127, 142, 157])
    assert d._moved([100, 120, 140], [126, 141, 156])
    assert not d._moved(None, [126])
