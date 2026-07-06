"""Application factory: builds and wires the layers together.

This is the only place that knows about all three layers. Tests call
create_app() with a fresh in-memory database for full isolation.
"""
import os

from fastapi import FastAPI

from .api.routes import router
from .observability import RequestContextMiddleware, RequestMetrics, configure_logging
from .repository.transactions import TransactionRepository
from .services.accounts import AccountService


def create_app(db_path: str | None = None) -> FastAPI:
    configure_logging("account-service")
    repository = TransactionRepository(db_path or os.getenv("DB_PATH", ":memory:"))
    metrics = RequestMetrics()
    app = FastAPI(title="Account Service")
    app.state.account_service = AccountService(repository)
    app.state.metrics = metrics
    app.add_middleware(RequestContextMiddleware, metrics=metrics)
    app.include_router(router)
    return app


app = create_app()
