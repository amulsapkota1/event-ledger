"""Account Service API tests: idempotency, balance math, validation."""
import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture()
def client():
    # Fresh in-memory database per test: full isolation.
    return TestClient(create_app(":memory:"))


def _event(event_id="evt-1", type="CREDIT", amount=150.00, ts="2026-05-15T14:02:11Z"):
    return {
        "eventId": event_id,
        "type": type,
        "amount": amount,
        "currency": "USD",
        "eventTimestamp": ts,
    }


def test_apply_transaction_created(client):
    resp = client.post("/accounts/acct-1/transactions", json=_event())
    assert resp.status_code == 201
    body = resp.json()
    assert body["eventId"] == "evt-1"
    assert body["accountId"] == "acct-1"
    assert body["amount"] == 150.0


def test_replay_is_idempotent(client):
    first = client.post("/accounts/acct-1/transactions", json=_event())
    replay = client.post("/accounts/acct-1/transactions", json=_event())
    assert first.status_code == 201
    assert replay.status_code == 200  # not created again
    assert replay.json() == first.json()
    balance = client.get("/accounts/acct-1/balance").json()["balance"]
    assert balance == 150.0  # applied exactly once


def test_replay_with_different_payload_returns_original(client):
    client.post("/accounts/acct-1/transactions", json=_event(amount=150.00))
    replay = client.post("/accounts/acct-1/transactions", json=_event(amount=999.99))
    assert replay.status_code == 200
    assert replay.json()["amount"] == 150.0  # first write wins
    assert client.get("/accounts/acct-1/balance").json()["balance"] == 150.0


def test_balance_is_credits_minus_debits(client):
    client.post("/accounts/acct-1/transactions", json=_event("e1", "CREDIT", 150.00))
    client.post("/accounts/acct-1/transactions", json=_event("e2", "DEBIT", 40.25))
    client.post("/accounts/acct-1/transactions", json=_event("e3", "CREDIT", 0.10))
    assert client.get("/accounts/acct-1/balance").json()["balance"] == 109.85


def test_balance_correct_regardless_of_arrival_order(client):
    # Later-timestamped debit arrives first.
    client.post("/accounts/acct-1/transactions", json=_event("e2", "DEBIT", 40.00, "2026-05-16T10:00:00Z"))
    client.post("/accounts/acct-1/transactions", json=_event("e1", "CREDIT", 100.00, "2026-05-15T10:00:00Z"))
    assert client.get("/accounts/acct-1/balance").json()["balance"] == 60.0


def test_unknown_account_has_zero_balance(client):
    assert client.get("/accounts/ghost/balance").json()["balance"] == 0.0


def test_account_details(client):
    client.post("/accounts/acct-1/transactions", json=_event("e1", "CREDIT", 100.00))
    client.post("/accounts/acct-1/transactions", json=_event("e2", "DEBIT", 30.00))
    body = client.get("/accounts/acct-1").json()
    assert body["balance"] == 70.0
    assert body["transactionCount"] == 2
    assert len(body["recentTransactions"]) == 2


@pytest.mark.parametrize(
    "bad_event",
    [
        _event(type="TRANSFER"),          # unknown type
        _event(amount=0),                 # zero amount
        _event(amount=-5),                # negative amount
        {k: v for k, v in _event().items() if k != "eventId"},  # missing field
        _event(ts="not-a-date"),          # bad timestamp
    ],
)
def test_validation_rejected_with_422(client, bad_event):
    resp = client.post("/accounts/acct-1/transactions", json=bad_event)
    assert resp.status_code == 422


def test_health(client):
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["database"] == "up"


def test_metrics_prometheus_format(client):
    client.get("/accounts/acct-1/balance")
    client.get("/accounts/acct-1/balance")
    resp = client.get("/metrics")
    assert resp.headers["content-type"].startswith("text/plain")
    assert "# TYPE http_requests_total counter" in resp.text
    assert ('http_requests_total{method="GET",'
            'route="/accounts/{account_id}/balance",status="200"} 2') in resp.text
