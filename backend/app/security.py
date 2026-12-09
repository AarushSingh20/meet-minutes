"""Launch hardening in one place: rate limits, request-size cap, security headers.

Everything here is plain ASGI (no extra packages). Limits live in memory, which is correct for
ONE server instance. If you ever run several instances, move the counters to Redis.
"""
import os
import re
import time
from collections import defaultdict, deque

from fastapi import HTTPException

SESSION_ID_RE = re.compile(r"^recording-\d{1,12}$")


def env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "") or default)
    except ValueError:
        return default


# ---------- rate limiting (sliding window) ----------

_hits: dict[tuple[str, str], deque] = defaultdict(deque)
_last_sweep = 0.0


def _sweep(now: float) -> None:
    """Forget keys that have been quiet for 10 minutes, so memory cannot grow forever."""
    global _last_sweep
    if now - _last_sweep < 300:
        return
    _last_sweep = now
    for k in [k for k, q in _hits.items() if not q or now - q[-1] > 600]:
        _hits.pop(k, None)


def allow(bucket: str, key: str, limit: int, per_seconds: int) -> bool:
    """True if this key may do one more `bucket` action; records it."""
    now = time.monotonic()
    _sweep(now)
    q = _hits[(bucket, key)]
    while q and now - q[0] > per_seconds:
        q.popleft()
    if len(q) >= limit:
        return False
    q.append(now)
    return True


def limit_user(bucket: str, user_id: int, limit: int, per_seconds: int = 3600) -> None:
    """For expensive per-user actions (PDF, regenerate minutes, retranscribe). Raises 429."""
    if not allow(bucket, f"u{user_id}", limit, per_seconds):
        raise HTTPException(429, "Too many requests. Please wait a bit and try again.")


# (bucket, max requests, per seconds), checked per client IP. First matching rule wins.
IP_RULES = [
    ("auth", "/auth/", 20, 60),
    ("api", "/sessions", 120, 60),
    ("api", "/me", 60, 60),
    ("page", "/", 300, 60),
]


def client_ip(scope) -> str:
    c = scope.get("client")
    return c[0] if c else "unknown"


class RateLimitMiddleware:
    def __init__(self, app):
        self.app = app
        self.scale = max(1, env_int("RATE_LIMIT_SCALE", 1))  # raise to loosen limits (e.g. for tests)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope["path"]
        if not path.startswith("/assets/"):
            for bucket, prefix, limit, per in IP_RULES:
                if path.startswith(prefix):
                    if not allow(bucket, client_ip(scope), limit * self.scale, per):
                        return await _reply(send, 429, b'{"detail":"Too many requests. Please slow down."}',
                                            [(b"retry-after", b"30")])
                    break
        await self.app(scope, receive, send)


# ---------- request body size ----------

class BodyLimitMiddleware:
    """Rejects oversized request bodies. Sign-in bodies are tiny; minutes/speakers can be bigger."""

    def __init__(self, app):
        self.app = app
        self.default = env_int("MAX_BODY_KB", 4096) * 1024
        self.auth = 16 * 1024

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        limit = self.auth if scope["path"].startswith("/auth/") else self.default
        declared = dict(scope["headers"]).get(b"content-length")
        if declared and declared.isdigit() and int(declared) > limit:
            return await _reply(send, 413, b'{"detail":"Request too large."}')
        seen = 0

        async def capped():
            nonlocal seen
            msg = await receive()
            if msg["type"] == "http.request":
                seen += len(msg.get("body", b""))
                if seen > limit:  # body without a honest Content-Length: cut the connection
                    return {"type": "http.disconnect"}
            return msg

        await self.app(scope, capped, send)


# ---------- security headers ----------

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self' blob:; "
       "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")

SECURITY_HEADERS = [
    (b"strict-transport-security", b"max-age=31536000; includeSubDomains"),
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=(), payment=()"),
    (b"cross-origin-opener-policy", b"same-origin"),
    (b"content-security-policy", CSP.encode()),
]


class SecurityHeadersMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        no_store = not scope["path"].startswith("/assets/")  # never let browsers/proxies cache user data

        async def send_with_headers(msg):
            if msg["type"] == "http.response.start":
                headers = [(k, v) for k, v in msg.get("headers", [])
                           if k.lower() not in {h for h, _ in SECURITY_HEADERS}]
                headers += SECURITY_HEADERS
                if no_store and not any(k.lower() == b"cache-control" for k, _ in headers):
                    headers.append((b"cache-control", b"no-store"))
                msg = {**msg, "headers": headers}
            await send(msg)

        await self.app(scope, receive, send_with_headers)


async def _reply(send, status: int, body: bytes, extra: list | None = None) -> None:
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), *(extra or [])]})
    await send({"type": "http.response.body", "body": body})