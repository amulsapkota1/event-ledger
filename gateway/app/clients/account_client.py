"""HTTP client for the Account Service.

The only place in the Gateway that knows the Account Service's URL or
wire format. The service layer sees plain method calls and typed
exceptions. Resiliency (timeout/retry/circuit breaker) will wrap this
in one place — here — without touching business logic.
"""
import logging
from decimal import Decimal

import httpx

from ..domain import EventRecord
from ..observability import TRACE_HEADER, trace_id_var

logger = logging.getLogger("account_client")


class AccountServiceUnavailable(Exception):
    """Connection failure, timeout, or 5xx — the caller should surface 503."""


class AccountServiceProtocolError(Exception):
    """Unexpected non-2xx reply — a contract bug, not an outage (→ 502)."""


class AccountServiceClient:
    def __init__(self, base_url: str, timeout: float = 2.0, transport=None):
        # trust_env=False: internal service calls must not be rerouted by
        # ambient proxy settings (HTTP_PROXY etc.) — a classic prod footgun.
        # `transport` is a test seam (httpx.MockTransport) — None in prod.
        self._client = httpx.Client(
            base_url=base_url, timeout=timeout, trust_env=False, transport=transport
        )

    def apply_transaction(self, event: EventRecord) -> None:
        resp = self._request(
            "POST",
            f"/accounts/{event.account_id}/transactions",
            json={
                "eventId": event.event_id,  # lets Account Service dedupe too
                "type": event.type,
                "amount": float(event.amount),
                "currency": event.currency,
                "eventTimestamp": event.event_timestamp,
            },
        )
        if resp.status_code not in (200, 201):
            raise AccountServiceProtocolError(
                f"apply_transaction returned {resp.status_code}: {resp.text}"
            )

    def get_balance(self, account_id: str) -> Decimal:
        resp = self._request("GET", f"/accounts/{account_id}/balance")
        if resp.status_code != 200:
            raise AccountServiceProtocolError(
                f"get_balance returned {resp.status_code}: {resp.text}"
            )
        return Decimal(str(resp.json()["balance"]))

    def ping(self) -> bool:
        try:
            return self._request("GET", "/health").status_code == 200
        except AccountServiceUnavailable:
            return False

    def _request(self, method: str, url: str, **kwargs) -> httpx.Response:
        # Propagate the current request's trace id so the Account Service
        # logs the same id — one traceable path across both services.
        headers = {TRACE_HEADER: trace_id_var.get()}
        try:
            resp = self._client.request(method, url, headers=headers, **kwargs)
        except httpx.HTTPError as exc:
            logger.warning("account-service call failed: %s %s (%s)", method, url, exc)
            raise AccountServiceUnavailable(str(exc)) from exc
        if resp.status_code >= 500:
            logger.warning("account-service returned %s for %s %s", resp.status_code, method, url)
            raise AccountServiceUnavailable(f"{url} returned {resp.status_code}")
        return resp
