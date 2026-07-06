"""Domain models for the Account Service.

Plain dataclasses, no framework imports. Both the service and repository
layers speak in these types, so neither depends on HTTP or SQL details.
"""
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class Transaction:
    event_id: str
    account_id: str
    type: str  # "CREDIT" or "DEBIT"
    amount: Decimal
    currency: str
    event_timestamp: str  # normalized ISO 8601 UTC string


@dataclass(frozen=True)
class AccountSummary:
    account_id: str
    balance: Decimal
    transaction_count: int
    recent_transactions: list[Transaction]
