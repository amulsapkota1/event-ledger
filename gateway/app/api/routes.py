"""HTTP layer for the Gateway. Routes stay thin; error translation for
Account Service failures lives in main.py's exception handlers."""
from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from fastapi.responses import PlainTextResponse

from ..domain import EventRecord
from ..services.events import EventService
from .schemas import BalanceResponse, EventRequest, EventResponse

router = APIRouter()


def _service(request: Request) -> EventService:
    return request.app.state.event_service


@router.post("/events", response_model=EventResponse, status_code=status.HTTP_201_CREATED)
def submit_event(body: EventRequest, request: Request, response: Response):
    event = EventRecord(
        event_id=body.event_id,
        account_id=body.account_id,
        type=body.type,
        amount=body.amount,
        currency=body.currency,
        event_timestamp=body.normalized_timestamp(),
        metadata=body.metadata,
    )
    record, created = _service(request).submit_event(event)
    if not created:
        response.status_code = status.HTTP_200_OK
    return record


@router.get("/events/{event_id}", response_model=EventResponse)
def get_event(event_id: str, request: Request):
    record = _service(request).get_event(event_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"event '{event_id}' not found")
    return record


@router.get("/events", response_model=list[EventResponse])
def list_events(request: Request, account: str = Query(min_length=1)):
    return _service(request).list_events(account)


@router.get("/accounts/{account_id}/balance", response_model=BalanceResponse)
def get_balance(account_id: str, request: Request):
    balance = _service(request).get_balance(account_id)
    return BalanceResponse(account_id=account_id, balance=balance)


@router.get("/health")
def health(request: Request):
    svc = _service(request)
    db_ok = svc.ping_db()
    downstream_ok = svc.ping_account_service()
    return {
        "status": "ok" if db_ok else "degraded",
        "service": "gateway",
        "database": "up" if db_ok else "down",
        "accountService": "up" if downstream_ok else "down",
        "circuitBreaker": request.app.state.breaker.state,
    }


@router.get("/metrics")
def metrics(request: Request):
    return PlainTextResponse(
        request.app.state.metrics.to_prometheus(),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )
