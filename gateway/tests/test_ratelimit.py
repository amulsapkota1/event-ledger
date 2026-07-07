"""Rate limiting tests: bucket math on a fake clock, plus API behavior."""
from fastapi.testclient import TestClient

from app.main import create_app
from app.ratelimit import TokenBucket

from .conftest import StubAccountClient, make_event


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


# --- bucket math -------------------------------------------------------------

def test_bucket_allows_burst_up_to_capacity():
    b = TokenBucket(capacity=3, refill_per_sec=1, clock=FakeClock())
    assert [b.try_acquire() for _ in range(4)] == [True, True, True, False]


def test_bucket_refills_over_time():
    clock = FakeClock()
    b = TokenBucket(capacity=2, refill_per_sec=1, clock=clock)
    b.try_acquire(), b.try_acquire()
    assert not b.try_acquire()  # empty
    clock.now = 1.5  # 1.5 tokens refilled
    assert b.try_acquire()
    assert not b.try_acquire()  # only 0.5 left


def test_bucket_never_exceeds_capacity():
    clock = FakeClock()
    b = TokenBucket(capacity=2, refill_per_sec=100, clock=clock)
    clock.now = 60  # a full minute of refill...
    assert [b.try_acquire() for _ in range(3)] == [True, True, False]  # still cap 2


# --- through the API ---------------------------------------------------------

def _throttled_client():
    # 2-request budget, no refill: deterministic 429 on the third call.
    bucket = TokenBucket(capacity=2, refill_per_sec=0, clock=FakeClock())
    return TestClient(create_app(
        db_path=":memory:", account_client=StubAccountClient(), rate_bucket=bucket
    ))


def test_third_request_throttled_with_retry_after():
    client = _throttled_client()
    assert client.post("/events", json=make_event("e1")).status_code == 201
    assert client.post("/events", json=make_event("e2")).status_code == 201
    resp = client.post("/events", json=make_event("e3"))
    assert resp.status_code == 429
    assert resp.headers["Retry-After"] == "1"
    assert "rate limit" in resp.json()["error"]


def test_health_and_metrics_exempt_from_limiting():
    client = _throttled_client()
    client.post("/events", json=make_event("e1"))
    client.post("/events", json=make_event("e2"))  # budget exhausted
    assert client.get("/health").status_code == 200
    assert client.get("/metrics").status_code == 200
