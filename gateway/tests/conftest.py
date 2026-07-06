"""Shared fixtures: the Gateway is tested against stub account clients,
so these tests exercise Gateway behavior in isolation (the real
cross-service path is covered by test_integration.py)."""
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.clients.account_client import AccountServiceUnavailable
from app.main import create_app


class StubAccountClient:
    """Records apply_transaction calls; can be told to fail."""

    def __init__(self):
        self.applied = []
        self.fail = False

    def apply_transaction(self, event):
        if self.fail:
            raise AccountServiceUnavailable("stub: account service down")
        self.applied.append(event)

    def get_balance(self, account_id):
        if self.fail:
            raise AccountServiceUnavailable("stub: account service down")
        return Decimal("42.50")

    def ping(self):
        return not self.fail


@pytest.fixture()
def stub():
    return StubAccountClient()


@pytest.fixture()
def client(stub):
    return TestClient(create_app(db_path=":memory:", account_client=stub))


def make_event(event_id="evt-1", account="acct-1", type="CREDIT",
               amount=150.00, ts="2026-05-15T14:02:11Z", **extra):
    return {
        "eventId": event_id,
        "accountId": account,
        "type": type,
        "amount": amount,
        "currency": "USD",
        "eventTimestamp": ts,
        **extra,
    }
