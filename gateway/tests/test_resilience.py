"""Unit tests for the circuit breaker and retry wrapper.

No real time passes: the breaker gets a fake clock and the retry
wrapper a recording sleep, so the whole suite runs in milliseconds.
"""
import pytest

from app.clients.account_client import (
    AccountServiceProtocolError,
    AccountServiceUnavailable,
)
from app.clients.resilience import (
    CircuitBreaker,
    CircuitOpenError,
    ResilientAccountClient,
)
from fastapi.testclient import TestClient

from app.main import create_app
from .conftest import StubAccountClient, make_event


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class FlakyInner:
    """Fails `failures` times, then succeeds."""

    def __init__(self, failures):
        self.remaining = failures
        self.calls = 0

    def apply_transaction(self, event):
        self.calls += 1
        if self.remaining > 0:
            self.remaining -= 1
            raise AccountServiceUnavailable("boom")


# --- circuit breaker state machine -----------------------------------------

def test_breaker_opens_after_threshold():
    b = CircuitBreaker(failure_threshold=3, reset_timeout=30, clock=FakeClock())
    for _ in range(3):
        assert b.allow()
        b.record_failure()
    assert b.state == "open"
    assert not b.allow()


def test_breaker_half_opens_after_timeout_and_closes_on_success():
    clock = FakeClock()
    b = CircuitBreaker(failure_threshold=1, reset_timeout=30, clock=clock)
    b.record_failure()
    assert not b.allow()
    clock.now = 31  # cool-down elapsed
    assert b.allow()  # the single half-open probe
    assert b.state == "half_open"
    assert not b.allow()  # no second probe while one is in flight
    b.record_success()
    assert b.state == "closed"


def test_breaker_reopens_when_probe_fails():
    clock = FakeClock()
    b = CircuitBreaker(failure_threshold=1, reset_timeout=30, clock=clock)
    b.record_failure()
    clock.now = 31
    assert b.allow()
    b.record_failure()  # probe failed
    assert b.state == "open"
    clock.now = 40  # cool-down restarted at t=31, not elapsed yet
    assert not b.allow()


def test_success_resets_consecutive_failure_count():
    b = CircuitBreaker(failure_threshold=3, clock=FakeClock())
    b.record_failure()
    b.record_failure()
    b.record_success()  # streak broken
    b.record_failure()
    b.record_failure()
    assert b.state == "closed"  # never reached 3 consecutive


# --- retry wrapper ----------------------------------------------------------

def _resilient(inner, breaker=None, attempts=3):
    sleeps = []
    client = ResilientAccountClient(
        inner,
        breaker or CircuitBreaker(clock=FakeClock()),
        attempts=attempts,
        sleep=sleeps.append,
    )
    return client, sleeps


def test_retries_then_succeeds():
    inner = FlakyInner(failures=2)
    client, sleeps = _resilient(inner)
    client.apply_transaction(None)
    assert inner.calls == 3
    assert len(sleeps) == 2
    assert sleeps[1] > sleeps[0] >= 0.2  # exponential backoff


def test_raises_after_attempts_exhausted():
    inner = FlakyInner(failures=99)
    client, _ = _resilient(inner)
    with pytest.raises(AccountServiceUnavailable):
        client.apply_transaction(None)
    assert inner.calls == 3


def test_exhausted_call_counts_once_toward_breaker():
    breaker = CircuitBreaker(failure_threshold=2, clock=FakeClock())
    client, _ = _resilient(FlakyInner(failures=99), breaker)
    with pytest.raises(AccountServiceUnavailable):
        client.apply_transaction(None)
    assert breaker.state == "closed"  # 3 attempts = 1 failure, not 3
    with pytest.raises(AccountServiceUnavailable):
        client.apply_transaction(None)
    assert breaker.state == "open"


def test_open_breaker_fails_fast_without_calling_inner():
    breaker = CircuitBreaker(failure_threshold=1, clock=FakeClock())
    breaker.record_failure()
    inner = FlakyInner(failures=0)
    client, sleeps = _resilient(inner, breaker)
    with pytest.raises(CircuitOpenError):
        client.apply_transaction(None)
    assert inner.calls == 0  # fail fast: no network attempt, no sleeps
    assert sleeps == []


def test_protocol_errors_are_not_retried():
    class BadContract:
        calls = 0

        def apply_transaction(self, event):
            self.calls += 1
            raise AccountServiceProtocolError("contract bug")

    inner = BadContract()
    client, _ = _resilient(inner)
    with pytest.raises(AccountServiceProtocolError):
        client.apply_transaction(None)
    assert inner.calls == 1  # a bug is not transient; retrying won't help


# --- breaker through the full API stack -------------------------------------

def test_breaker_opens_via_api_and_health_reports_it():
    stub = StubAccountClient()
    stub.fail = True
    breaker = CircuitBreaker(failure_threshold=2, reset_timeout=300)
    resilient = ResilientAccountClient(stub, breaker, attempts=1, sleep=lambda s: None)
    client = TestClient(create_app(db_path=":memory:", account_client=resilient, breaker=breaker))

    assert client.post("/events", json=make_event("e1")).status_code == 503
    assert client.post("/events", json=make_event("e2")).status_code == 503
    assert client.get("/health").json()["circuitBreaker"] == "open"
    # Fail-fast path also maps to 503:
    assert client.post("/events", json=make_event("e3")).status_code == 503
