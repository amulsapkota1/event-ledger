"""HTTP layer: parse/validate requests, delegate to the service, shape responses.

No business logic here — routes should read like a table of contents.
"""
from fastapi import APIRouter, Request, Response, status
from fastapi.responses import PlainTextResponse

from ..domain import Transaction
from ..services.accounts import AccountService
from .schemas import (
    AccountDetailsResponse,
    BalanceResponse,
    TransactionRequest,
    TransactionResponse,
)

router = APIRouter()


def _service(request: Request) -> AccountService:
    return request.app.state.account_service


@router.post(
    "/accounts/{account_id}/transactions",
    response_model=TransactionResponse,
    status_code=status.HTTP_201_CREATED,
)
def apply_transaction(
    account_id: str, body: TransactionRequest, request: Request, response: Response
):
    txn = Transaction(
        event_id=body.event_id,
        account_id=account_id,
        type=body.type,
        amount=body.amount,
        currency=body.currency,
        event_timestamp=body.normalized_timestamp(),
    )
    record, created = _service(request).apply_transaction(txn)
    if not created:
        # Replay: idempotent no-op, return the original record.
        response.status_code = status.HTTP_200_OK
    return record


@router.get("/accounts/{account_id}/balance", response_model=BalanceResponse)
def get_balance(account_id: str, request: Request):
    return BalanceResponse(
        account_id=account_id, balance=_service(request).get_balance(account_id)
    )


@router.get("/accounts/{account_id}", response_model=AccountDetailsResponse)
def get_account(account_id: str, request: Request):
    return _service(request).get_account(account_id)


@router.get("/health")
def health(request: Request):
    db_ok = _service(request).ping()
    return {
        "status": "ok" if db_ok else "degraded",
        "service": "account-service",
        "database": "up" if db_ok else "down",
    }


@router.get("/metrics")
def metrics(request: Request):
    return PlainTextResponse(
        request.app.state.metrics.to_prometheus(),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )
