"""Gateway API tests: idempotency, ordering, validation, degradation."""
import pytest

from .conftest import make_event


def test_submit_event_created(client, stub):
    resp = client.post("/events", json=make_event())
    assert resp.status_code == 201
    assert resp.json()["eventId"] == "evt-1"
    assert len(stub.applied) == 1  # applied downstream exactly once


def test_duplicate_submission_is_idempotent(client, stub):
    first = client.post("/events", json=make_event())
    replay = client.post("/events", json=make_event())
    assert first.status_code == 201
    assert replay.status_code == 200
    assert replay.json() == first.json()
    assert len(stub.applied) == 1  # replay never reached the account service


def test_events_listed_chronologically_despite_arrival_order(client):
    client.post("/events", json=make_event("e3", ts="2026-05-17T00:00:00Z"))
    client.post("/events", json=make_event("e1", ts="2026-05-15T00:00:00Z"))
    client.post("/events", json=make_event("e2", ts="2026-05-16T00:00:00Z"))
    ids = [e["eventId"] for e in client.get("/events?account=acct-1").json()]
    assert ids == ["e1", "e2", "e3"]


def test_timestamps_normalized_across_timezones(client):
    # +02:00 offset: 09:00+02:00 is 07:00Z, i.e. EARLIER than 08:00Z.
    client.post("/events", json=make_event("late", ts="2026-05-15T08:00:00Z"))
    client.post("/events", json=make_event("early", ts="2026-05-15T09:00:00+02:00"))
    ids = [e["eventId"] for e in client.get("/events?account=acct-1").json()]
    assert ids == ["early", "late"]


def test_get_event_by_id(client):
    client.post("/events", json=make_event(metadata={"source": "mainframe-batch"}))
    body = client.get("/events/evt-1").json()
    assert body["metadata"] == {"source": "mainframe-batch"}


def test_get_missing_event_404(client):
    assert client.get("/events/nope").status_code == 404


@pytest.mark.parametrize(
    "bad",
    [
        make_event(type="TRANSFER"),
        make_event(amount=0),
        make_event(amount=-1),
        {k: v for k, v in make_event().items() if k != "accountId"},
        make_event(ts="yesterday-ish"),
    ],
)
def test_validation_rejected_with_422(client, bad):
    assert client.post("/events", json=bad).status_code == 422


def test_balance_proxied_from_account_service(client):
    assert client.get("/accounts/acct-1/balance").json()["balance"] == 42.5


# --- graceful degradation: account service down ---------------------------

def test_post_returns_503_and_event_not_stored(client, stub):
    stub.fail = True
    resp = client.post("/events", json=make_event())
    assert resp.status_code == 503
    assert "unavailable" in resp.json()["error"].lower()
    # Nothing was stored locally, so a later retry starts clean:
    assert client.get("/events/evt-1").status_code == 404


def test_reads_still_work_when_account_service_down(client, stub):
    client.post("/events", json=make_event())  # stored while healthy
    stub.fail = True
    assert client.get("/events/evt-1").status_code == 200
    assert client.get("/events?account=acct-1").status_code == 200


def test_balance_returns_503_when_account_service_down(client, stub):
    stub.fail = True
    resp = client.get("/accounts/acct-1/balance")
    assert resp.status_code == 503
    assert "unavailable" in resp.json()["error"].lower()


def test_health_reports_downstream_state(client, stub):
    stub.fail = True
    body = client.get("/health").json()
    assert body["database"] == "up"
    assert body["accountService"] == "down"
