"""Domain models for the Event Gateway."""
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class EventRecord:
    event_id: str
    account_id: str
    type: str  # "CREDIT" or "DEBIT"
    amount: Decimal
    currency: str
    event_timestamp: str  # normalized ISO 8601 UTC string
    metadata: dict | None = None
