"""Integration: real Gateway app -> real Account Service process.

The Account Service runs as a genuine subprocess (its own interpreter,
its own database), so this exercises the actual HTTP contract, the
resiliency wrapper, and cross-service trace propagation.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.observability import TRACE_HEADER

from .conftest import make_event

PORT = 8901
ACCOUNT_SERVICE_DIR = Path(__file__).resolve().parents[2] / "account_service"


@pytest.fixture(scope="module")
def as_log_path(tmp_path_factory):
    return tmp_path_factory.mktemp("logs") / "account_service.log"


@pytest.fixture(scope="module")
def account_service(as_log_path):
    with open(as_log_path, "w") as log_file:
        proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app",
             "--port", str(PORT), "--no-access-log"],
            cwd=ACCOUNT_SERVICE_DIR,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            # Unbuffered so log lines are readable while it runs.
            env={**os.environ, "PYTHONUNBUFFERED": "1"},
        )
    base = f"http://localhost:{PORT}"
    deadline = time.time() + 15
    with httpx.Client(trust_env=False) as probe:
        while time.time() < deadline:
            try:
                if probe.get(f"{base}/health").status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.2)
        else:
            proc.kill()
            pytest.fail("account service did not become healthy")
    yield base
    proc.terminate()
    proc.wait(timeout=5)


@pytest.fixture(scope="module")
def gateway(account_service):
    app = create_app(db_path=":memory:", account_service_url=account_service)
    return TestClient(app)


def test_full_flow_across_both_services(gateway, account_service):
    # Submit out of order, with a replay in the middle.
    r1 = gateway.post("/events", json=make_event(
        "evt-2", type="DEBIT", amount=40.25, ts="2026-05-16T10:00:00Z",
        metadata={"source": "mainframe-batch", "batchId": "B-9042"}))
    r2 = gateway.post("/events", json=make_event(
        "evt-1", amount=150.00, ts="2026-05-15T14:02:11Z"))
    replay = gateway.post("/events", json=make_event(
        "evt-1", amount=150.00, ts="2026-05-15T14:02:11Z"))
    assert (r1.status_code, r2.status_code, replay.status_code) == (201, 201, 200)

    # Chronological listing regardless of arrival order.
    ids = [e["eventId"] for e in gateway.get("/events?account=acct-1").json()]
    assert ids == ["evt-1", "evt-2"]

    # Both services agree on the balance; the replay applied nothing.
    via_gateway = gateway.get("/accounts/acct-1/balance").json()["balance"]
    with httpx.Client(trust_env=False) as direct:
        via_account = direct.get(
            f"{account_service}/accounts/acct-1/balance").json()["balance"]
    assert via_gateway == via_account == 109.75


def test_trace_id_propagates_into_account_service_logs(gateway, as_log_path):
    trace_id = "integration-trace-99"
    resp = gateway.post(
        "/events",
        json=make_event("evt-trace", amount=1, ts="2026-05-17T00:00:00Z"),
        headers={TRACE_HEADER: trace_id},
    )
    assert resp.status_code == 201
    assert resp.headers[TRACE_HEADER] == trace_id  # echoed by the gateway

    # The Account Service (separate process!) must have logged a JSON
    # line carrying the same trace id for its part of the request.
    deadline = time.time() + 5
    matching = []
    while time.time() < deadline and not matching:
        lines = as_log_path.read_text().splitlines()
        matching = [
            json.loads(line) for line in lines
            if line.startswith("{") and trace_id in line
        ]
        if not matching:
            time.sleep(0.2)
    assert matching, "trace id never appeared in account-service logs"
    entry = matching[0]
    assert entry["service"] == "account-service"
    assert entry["traceId"] == trace_id
