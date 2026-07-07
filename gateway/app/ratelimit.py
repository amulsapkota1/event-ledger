"""Rate limiting for the Gateway (bonus): a global token bucket.

The bucket holds up to `capacity` tokens and refills at `refill_per_sec`.
Each request takes one token; an empty bucket means 429 + Retry-After.
This bounds the load a runaway client can push onto the Account Service.

Scope note: one global bucket keeps the demo honest and simple. In
production this would be keyed per client (API key / IP) and enforced at
the edge proxy; the middleware shape stays the same.

`clock` is injectable so tests control time.
"""
import threading
import time

from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

EXEMPT_PATHS = ("/health", "/metrics")  # infra probes must never be throttled


class TokenBucket:
    def __init__(self, capacity: int, refill_per_sec: float, clock=time.monotonic):
        self._capacity = capacity
        self._refill = refill_per_sec
        self._clock = clock
        self._tokens = float(capacity)
        self._last = clock()
        self._lock = threading.Lock()

    def try_acquire(self) -> bool:
        with self._lock:
            now = self._clock()
            self._tokens = min(
                self._capacity, self._tokens + (now - self._last) * self._refill
            )
            self._last = now
            if self._tokens >= 1:
                self._tokens -= 1
                return True
            return False


class RateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, bucket: TokenBucket):
        super().__init__(app)
        self._bucket = bucket

    async def dispatch(self, request, call_next):
        if request.url.path in EXEMPT_PATHS or self._bucket.try_acquire():
            return await call_next(request)
        return JSONResponse(
            status_code=429,
            content={"error": "rate limit exceeded, retry shortly"},
            headers={"Retry-After": "1"},
        )
