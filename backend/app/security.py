"""API-key authentication, rate limiting and security headers."""
from __future__ import annotations

import hmac
import logging
import threading
import time
from collections import defaultdict, deque

from fastapi import Header, HTTPException, Request, status
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from .config import get_settings

log = logging.getLogger(__name__)


def require_api_key(
    request: Request,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> str:
    """Validate X-API-Key (constant-time compare). Disabled when API_KEYS is empty (dev)."""
    keys = get_settings().api_key_list
    if not keys:
        return "anonymous"
    supplied = x_api_key  # header only: keys in URLs end up in logs and browser history
    if supplied and any(hmac.compare_digest(supplied, k) for k in keys):
        return f"key:{supplied[:4]}…"
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or missing API key")


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Sliding-window limiter per API key / client IP (in-memory; use Redis for multi-instance)."""

    def __init__(self, app, per_minute: int):
        super().__init__(app)
        self.per_minute = per_minute
        self.hits: dict[str, deque] = defaultdict(deque)
        self.lock = threading.Lock()

    async def dispatch(self, request: Request, call_next):
        if self.per_minute <= 0 or not request.url.path.startswith("/api"):
            return await call_next(request)
        ident = request.headers.get("x-api-key") or (request.client.host if request.client else "unknown")
        now = time.monotonic()
        with self.lock:
            q = self.hits[ident]
            while q and now - q[0] > 60:
                q.popleft()
            if len(q) >= self.per_minute:
                return JSONResponse({"detail": "Rate limit exceeded"}, status_code=429,
                                    headers={"Retry-After": "60"})
            q.append(now)
        return await call_next(request)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        resp.headers.setdefault("Cache-Control", "no-store")
        return resp
