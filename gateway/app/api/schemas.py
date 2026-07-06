"""Request/response schemas for the Gateway's public API."""
from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel


class CamelModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, from_attributes=True
    )


class EventRequest(CamelModel):
    event_id: str = Field(min_length=1)
    account_id: str = Field(min_length=1)
    type: Literal["CREDIT", "DEBIT"]
    amount: Decimal = Field(gt=0)
    currency: str = Field(min_length=1)
    event_timestamp: datetime
    metadata: dict | None = None

    def normalized_timestamp(self) -> str:
        """UTC ISO 8601 string; naive input is assumed UTC. Normalizing at
        the edge means string ordering == chronological ordering below."""
        ts = self.event_timestamp
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return ts.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class EventResponse(CamelModel):
    event_id: str
    account_id: str
    type: str
    amount: float
    currency: str
    event_timestamp: str
    metadata: dict | None = None


class BalanceResponse(CamelModel):
    account_id: str
    balance: float
