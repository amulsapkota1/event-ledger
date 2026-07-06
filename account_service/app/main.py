"""Application factory: builds and wires the layers together.

This is the only place that knows about all three layers. Tests call
create_app() with a fresh in-memory database for full isolation.
"""
import os

from fastapi import FastAPI

from .api.routes import router
from .repository.transactions import TransactionRepository
from .services.accounts import AccountService


def create_app(db_path: str | None = None) -> FastAPI:
    repository = TransactionRepository(db_path or os.getenv("DB_PATH", ":memory:"))
    app = FastAPI(title="Account Service")
    app.state.account_service = AccountService(repository)
    app.include_router(router)
    return app


app = create_app()
