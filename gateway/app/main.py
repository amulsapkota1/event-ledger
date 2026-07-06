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
from .repository.events import EventRepository
from .services.events import EventService


def create_app(
    db_path: str | None = None, account_service_url: str | None = None
) -> FastAPI:
    repository = EventRepository(db_path or os.getenv("DB_PATH", ":memory:"))
    client = AccountServiceClient(
        account_service_url
        or os.getenv("ACCOUNT_SERVICE_URL", "http://localhost:8001")
    )
    app = FastAPI(title="Event Gateway")
    app.state.event_service = EventService(repository, client)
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
