"""Resiliency for the Gateway -> Account Service call.

Two cooperating patterns, applied as a decorator around the plain
client so the service layer never changes:

- Timeout + retry with exponential backoff + jitter: absorbs transient
  blips (a dropped connection, a slow GC pause). Retrying the POST is
  safe ONLY because the Account Service dedupes by eventId — retries
  can never double-apply a transaction.
- Circuit breaker: when the Account Service is genuinely down, retrying
  every request just adds load and latency. After N consecutive
  failures the breaker opens and requests fail fast with 503; after a
  cool-down one probe request is allowed through (half-open) to detect
  recovery.

Retries handle short outages; the breaker handles long ones.

`clock` and `sleep` are injectable so tests can run instantly.
"""
import logging
import random
import threading
import time

from .account_client import AccountServiceClient, AccountServiceUnavailable

logger = logging.getLogger("resilience")


class CircuitOpenError(AccountServiceUnavailable):
    """Subclasses AccountServiceUnavailable so the existing 503 handler
    applies — an open breaker IS the service being unavailable."""


class CircuitBreaker:
    CLOSED, OPEN, HALF_OPEN = "closed", "open", "half_open"

    def __init__(
        self,
        failure_threshold: int = 5,
        reset_timeout: float = 30.0,
        clock=time.monotonic,
    ):
        self._threshold = failure_threshold
        self._reset_timeout = reset_timeout
        self._clock = clock
        self._lock = threading.Lock()
        self._state = self.CLOSED
        self._consecutive_failures = 0
        self._opened_at = 0.0

    @property
    def state(self) -> str:
        with self._lock:
            return self._state

    def allow(self) -> bool:
        with self._lock:
            if self._state == self.CLOSED:
                return True
            if self._state == self.OPEN:
                if self._clock() - self._opened_at >= self._reset_timeout:
                    self._state = self.HALF_OPEN  # let one probe through
                    return True
                return False
            return False  # HALF_OPEN: a probe is already in flight

    def record_success(self) -> None:
        with self._lock:
            if self._state != self.CLOSED:
                logger.info("circuit breaker closed (probe succeeded)")
            self._state = self.CLOSED
            self._consecutive_failures = 0

    def record_failure(self) -> None:
        with self._lock:
            self._consecutive_failures += 1
            should_open = (
                self._state == self.HALF_OPEN
                or self._consecutive_failures >= self._threshold
            )
            if should_open and self._state != self.OPEN:
                self._state = self.OPEN
                logger.warning(
                    "circuit breaker opened after %d consecutive failures",
                    self._consecutive_failures,
                )
            if should_open:
                self._opened_at = self._clock()


class ResilientAccountClient:
    """Same interface as AccountServiceClient (duck-typed), so it drops
    into EventService unchanged — the decorator pattern."""

    def __init__(
        self,
        inner: AccountServiceClient,
        breaker: CircuitBreaker,
        attempts: int = 3,
        base_delay: float = 0.2,
        max_delay: float = 2.0,
        sleep=time.sleep,
    ):
        self._inner = inner
        self._breaker = breaker
        self._attempts = attempts
        self._base_delay = base_delay
        self._max_delay = max_delay
        self._sleep = sleep

    def apply_transaction(self, event) -> None:
        self._call("apply_transaction", lambda: self._inner.apply_transaction(event))

    def get_balance(self, account_id: str):
        return self._call("get_balance", lambda: self._inner.get_balance(account_id))

    def ping(self) -> bool:
        # Health checks bypass retry/breaker on purpose: they must report
        # the real state of the dependency, not the breaker's opinion.
        return self._inner.ping()

    def _call(self, op: str, fn):
        if not self._breaker.allow():
            raise CircuitOpenError(
                "circuit breaker is open; Account Service calls are suspended"
            )
        last_exc = None
        for attempt in range(1, self._attempts + 1):
            try:
                result = fn()
            except AccountServiceUnavailable as exc:
                last_exc = exc
                if attempt < self._attempts:
                    delay = min(
                        self._base_delay * (2 ** (attempt - 1)), self._max_delay
                    )
                    delay += random.uniform(0, delay / 2)  # jitter
                    logger.warning(
                        "%s failed (attempt %d/%d), retrying in %.2fs: %s",
                        op, attempt, self._attempts, delay, exc,
                    )
                    self._sleep(delay)
            else:
                self._breaker.record_success()
                return result
        # All attempts failed: one breaker failure per exhausted call
        # (not per attempt), so the threshold counts real outages.
        self._breaker.record_failure()
        raise last_exc
