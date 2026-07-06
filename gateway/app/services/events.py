"""Business logic for event intake.

Owns the ordering decision for the write path:

    1. duplicate check (local)  →  replay returns stored record, no side effects
    2. apply to Account Service →  if this fails, nothing was written locally,
                                   so the client can safely retry later
    3. store locally

If step 3 races with a concurrent duplicate, INSERT OR IGNORE loses
gracefully and we return the stored record; the Account Service's own
event_id dedupe means the double call in step 2 did not double-apply.
"""
from decimal import Decimal

from ..domain import EventRecord
from ..repository.events import EventRepository


class EventService:
    # account_client is duck-typed: the plain AccountServiceClient, the
    # ResilientAccountClient wrapper, or a test stub all fit.
    def __init__(self, repository: EventRepository, account_client):
        self._repo = repository
        self._accounts = account_client

    def submit_event(self, event: EventRecord) -> tuple[EventRecord, bool]:
        """Returns (record, created). Raises AccountServiceUnavailable if
        the transaction could not be applied — in that case the event is
        NOT stored, keeping the two services consistent."""
        existing = self._repo.get(event.event_id)
        if existing is not None:
            return existing, False
        self._accounts.apply_transaction(event)
        if self._repo.insert(event):
            return event, True
        return self._repo.get(event.event_id), False

    def get_event(self, event_id: str) -> EventRecord | None:
        return self._repo.get(event_id)

    def list_events(self, account_id: str) -> list[EventRecord]:
        return self._repo.list_for_account(account_id)

    def get_balance(self, account_id: str) -> Decimal:
        return self._accounts.get_balance(account_id)

    def ping_db(self) -> bool:
        return self._repo.ping()

    def ping_account_service(self) -> bool:
        return self._accounts.ping()
