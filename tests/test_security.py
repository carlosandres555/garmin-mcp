import httpx
import pytest

from garmin_mcp.config import ServerConfig
from garmin_mcp.server import build_app

TOKEN = "t" * 43


@pytest.fixture
def app(tmp_path):
    cfg = ServerConfig(bearer_token=TOKEN, port=0, public_hostname="garmin.example.com",
                       rate_limit_per_minute=5, state_dir=tmp_path)
    return build_app(cfg)


async def _post(app, headers):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8765") as c:
        return await c.post("/mcp", headers={"accept": "application/json, text/event-stream", **headers},
                            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})


async def test_no_token_401(app):
    assert (await _post(app, {})).status_code == 401


async def test_wrong_token_401(app):
    assert (await _post(app, {"authorization": "Bearer nope"})).status_code == 401


async def test_rate_limit_429(app):
    codes = [(await _post(app, {"x-forwarded-for": "1.2.3.4"})).status_code for _ in range(7)]
    assert codes[:5] == [401] * 5 and codes[5:] == [429, 429]


async def test_health_without_token(app):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as c:
        assert (await c.get("/health")).status_code == 200


async def test_rate_limit_uses_unforgeable_xff_ip(app):
    # The client forges an IP at the start of XFF; the proxy appends the real one at the end.
    codes = [(await _post(app, {"x-forwarded-for": f"9.9.9.{i}, 5.6.7.8"})).status_code for i in range(7)]
    assert codes[5:] == [429, 429]
