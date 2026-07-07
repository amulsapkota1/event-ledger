"""Application factory for the Gateway.

Wires repository + account client + service, and translates the
client's typed exceptions into HTTP responses in exactly one place —
routes and services never deal in status codes for downstream failures.
"""
import os

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .api.routes import router
from .clients.account_client import (
    AccountServiceClient,
    AccountServiceProtocolError,
    AccountServiceUnavailable,
)
from .clients.resilience import CircuitBreaker, ResilientAccountClient
from .observability import RequestContextMiddleware, RequestMetrics, configure_logging
from .ratelimit import RateLimitMiddleware, TokenBucket
from .repository.events import EventRepository
from .services.events import EventService


def create_app(
    db_path: str | None = None,
    account_service_url: str | None = None,
    account_client=None,  # test seam: inject a stub/fake client
    breaker: CircuitBreaker | None = None,
    rate_bucket: TokenBucket | None = None,  # test seam: tiny bucket
) -> FastAPI:
    configure_logging("gateway")
    repository = EventRepository(db_path or os.getenv("DB_PATH", ":memory:"))
    breaker = breaker or CircuitBreaker(
        failure_threshold=int(os.getenv("CB_FAILURE_THRESHOLD", "5")),
        reset_timeout=float(os.getenv("CB_RESET_SECONDS", "30")),
    )
    if account_client is None:
        account_client = ResilientAccountClient(
            AccountServiceClient(
                account_service_url
                or os.getenv("ACCOUNT_SERVICE_URL", "http://localhost:8001")
            ),
            breaker,
        )
    metrics = RequestMetrics()
    app = FastAPI(title="Event Gateway")
    app.state.event_service = EventService(repository, account_client)
    app.state.breaker = breaker
    app.state.metrics = metrics
    # Middleware order (outermost first at runtime): RequestContext wraps
    # RateLimit, so throttled 429s still get a trace id, a log line, and
    # a metrics entry.
    app.add_middleware(
        RateLimitMiddleware,
        bucket=rate_bucket
        or TokenBucket(
            capacity=int(os.getenv("RATE_LIMIT_BURST", "100")),
            refill_per_sec=float(os.getenv("RATE_LIMIT_RPS", "50")),
        ),
    )
    app.add_middleware(RequestContextMiddleware, metrics=metrics)
    app.include_router(router)

    @app.exception_handler(AccountServiceUnavailable)
    def unavailable(request: Request, exc: AccountServiceUnavailable):
        return JSONResponse(
            status_code=503,
            content={"error": "Account Service is unavailable", "detail": str(exc)},
        )

    @app.exception_handler(AccountServiceProtocolError)
    def protocol_error(request: Request, exc: AccountServiceProtocolError):
        return JSONResponse(
            status_code=502,
            content={"error": "Unexpected reply from Account Service", "detail": str(exc)},
        )

    return app


app = create_app()
