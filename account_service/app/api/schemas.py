"""Request/response schemas (the HTTP contract).

Wire format is camelCase (per the assignment's payload examples);
internally everything is snake_case. The alias generator does the
translation so it can't drift field by field.
"""
from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel


class CamelModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, from_attributes=True
    )


class TransactionRequest(CamelModel):
    event_id: str = Field(min_length=1)
    type: Literal["CREDIT", "DEBIT"]
    amount: Decimal = Field(gt=0)
    currency: str = Field(min_length=1)
    event_timestamp: datetime

    def normalized_timestamp(self) -> str:
        """Normalize to a UTC ISO 8601 string so timestamps from mixed
        timezones sort correctly as plain strings. Naive input is
        assumed to be UTC."""
        ts = self.event_timestamp
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return ts.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class TransactionResponse(CamelModel):
    event_id: str
    account_id: str
    type: str
    amount: float
    currency: str
    event_timestamp: str


class BalanceResponse(CamelModel):
    account_id: str
    balance: float


class AccountDetailsResponse(CamelModel):
    account_id: str
    balance: float
    transaction_count: int
    recent_transactions: list[TransactionResponse]
