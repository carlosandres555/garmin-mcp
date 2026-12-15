"""ASGI middleware: rate limiting + mandatory bearer token, in front of MCP."""

from __future__ import annotations

import json
import logging
import secrets
import time
from collections import defaultdict, deque

from starlette.types import ASGIApp, Receive, Scope, Send

log = logging.getLogger(__name__)


def _client_ip(scope: Scope) -> str:
    """Real client IP behind the tunnel (the server only listens on 127.0.0.1).

    Tailscale Funnel and Cloudflare Tunnel append the client IP to the END of X-Forwarded-For.
    Only that last value is used: earlier values (or headers like CF-Connecting-IP) can be forged
    by the client to dodge the rate limit.
    """
    headers = dict(scope.get("headers", []))
    if xff := headers.get(b"x-forwarded-for"):
        return xff.decode("latin-1").split(",")[-1].strip()
    client = scope.get("client")
    return client[0] if client else "unknown"


async def _send_json(send: Send, status: int, body: dict, extra_headers: list[tuple[bytes, bytes]] = ()) -> None:
    payload = json.dumps(body).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(payload)).encode()),
                        *extra_headers],
        }
    )
    await send({"type": "http.response.body", "body": payload})


class SecurityMiddleware:
    """Reject with 429 when the per-IP limit is exceeded and with 401 when the bearer token does not match."""

    def __init__(self, app: ASGIApp, *, bearer_token: str, rate_limit_per_minute: int = 60,
                 public_paths: tuple[str, ...] = ("/health",)):
        self.app = app
        self._expected = f"Bearer {bearer_token}".encode()
        self._limit = rate_limit_per_minute
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._public = public_paths

    def _rate_limited(self, ip: str) -> bool:
        now = time.monotonic()
        q = self._hits[ip]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= self._limit:
            return True
        q.append(now)
        if len(self._hits) > 10_000:  # avoid unbounded growth during a scan
            self._hits = defaultdict(deque, {k: v for k, v in self._hits.items() if v})
        return False

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)  # lifespan, etc.
            return

        ip = _client_ip(scope)
        if self._rate_limited(ip):
            log.warning("Rate limit exceeded (ip=%s)", ip)
            await _send_json(send, 429, {"error": "too_many_requests"}, [(b"retry-after", b"60")])
            return

        if scope["path"] in self._public:
            await self.app(scope, receive, send)
            return

        auth = b""
        for name, value in scope.get("headers", []):
            if name == b"authorization":
                auth = value
                break
        if not secrets.compare_digest(auth, self._expected):
            # The received header is never logged.
            log.warning("Rejected request without a valid token (ip=%s path=%s)", ip, scope["path"])
            await _send_json(send, 401, {"error": "unauthorized"}, [(b"www-authenticate", b"Bearer")])
            return

        await self.app(scope, receive, send)
