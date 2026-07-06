"""Trace propagation tests.

Two halves: the middleware (adopt or generate an id, echo it back) and
the outbound client (forward the id downstream). The end-to-end path is
also asserted in test_integration.py against a real Account Service.
"""
import httpx

from app.clients.account_client import AccountServiceClient
from app.observability import TRACE_HEADER, trace_id_var

from .conftest import make_event


def test_response_echoes_caller_trace_id(client):
    resp = client.post(
        "/events", json=make_event(), headers={TRACE_HEADER: "trace-abc-123"}
    )
    assert resp.headers[TRACE_HEADER] == "trace-abc-123"


def test_trace_id_generated_when_absent(client):
    resp = client.post("/events", json=make_event())
    assert len(resp.headers[TRACE_HEADER]) == 32  # uuid4 hex


def test_outbound_client_forwards_trace_header():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["trace"] = request.headers.get(TRACE_HEADER)
        return httpx.Response(200, json={"balance": 1.0, "accountId": "a1"})

    client = AccountServiceClient(
        "http://account-service", transport=httpx.MockTransport(handler)
    )
    token = trace_id_var.set("trace-forward-me")
    try:
        client.get_balance("a1")
    finally:
        trace_id_var.reset(token)
    assert seen["trace"] == "trace-forward-me"
