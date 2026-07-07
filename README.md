# Event Ledger

Distributed microservices that ingest financial transaction events —
tolerating duplicate delivery and out-of-order arrival — and maintain
account balances, with distributed tracing, structured logging, and
resiliency on the cross-service call.

## Architecture

```
                          ┌──────────────────────┐
Browser / Client ──────►  │  Event Gateway API   │   port 8000 (public)
                          │  own SQLite ledger   │
                          └──────────┬───────────┘
                                     │ REST, X-Trace-Id header,
                                     │ timeout + retry + circuit breaker
                                     ▼
                          ┌──────────────────────┐
                          │  Account Service     │   port 8001 (internal)
                          │  own SQLite ledger   │
                          └──────────────────────┘
```

**Event Gateway** (`gateway/`) — public entry point. Validates events,
enforces idempotency, stores event records in its own database, and
calls the Account Service to apply each transaction. Serves event
lookups/listings from local data (they keep working when the Account
Service is down) and proxies balance queries.

**Account Service** (`account_service/`) — internal only. Owns account
state: applies transactions exactly once (it dedupes by `eventId` too,
which is what makes the Gateway's retries safe) and computes balances.

Each service is an independently runnable process with its own
in-memory SQLite database; they share nothing but the HTTP contract.

Both codebases use the same layering:

```
app/
├── api/          # HTTP: routes + request/response schemas
├── services/     # business rules (idempotency, ordering, consistency)
├── repository/   # persistence; the only layer containing SQL
├── clients/      # outbound HTTP (gateway only) + resiliency wrapper
├── domain.py     # plain dataclasses shared by the layers
├── observability.py  # JSON logging, trace context, request metrics
└── main.py       # app factory that wires the layers together
```

### Key design decisions

- **Idempotency is enforced by the database** — `eventId` is the primary
  key and inserts use `INSERT OR IGNORE`, so replays are atomic no-ops
  (no race-prone check-then-insert). Replays return `200` with the
  original record; first write wins.
- **Balances are computed on read** (`SUM(credits) − SUM(debits)`), so
  arrival order can never corrupt them; listings are ordered by
  `eventTimestamp`, normalized to UTC at the edge.
- **Money is stored as integer cents**, never floats.
- **Write-path ordering:** duplicate-check → apply downstream → store
  locally. If the Account Service call fails, nothing was stored, so the
  client can safely retry later — no "recorded but never applied" state.

## Prerequisites

- Docker + Docker Compose, **or** Python 3.10+

## Run with Docker Compose (preferred)

```bash
docker compose up --build
```

Gateway: http://localhost:8000 — Account Service: http://localhost:8001
(published for demo convenience; remove its `ports:` block in
`docker-compose.yml` to make it internal-only).

## Run manually

Terminal 1:
```bash
cd account_service
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --port 8001 --no-access-log
```

Terminal 2:
```bash
cd gateway
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --port 8000 --no-access-log
```

(`--no-access-log` silences uvicorn's plain-text access lines; the
services emit their own structured JSON access logs.)

## Try it

```bash
curl -X POST localhost:8000/events -H 'Content-Type: application/json' -d '{
  "eventId": "evt-001", "accountId": "acct-123", "type": "CREDIT",
  "amount": 150.00, "currency": "USD",
  "eventTimestamp": "2026-05-15T14:02:11Z",
  "metadata": {"source": "mainframe-batch", "batchId": "B-9042"}
}'
curl "localhost:8000/events?account=acct-123"     # chronological listing
curl localhost:8000/accounts/acct-123/balance     # proxied balance
curl localhost:8000/health                        # incl. breaker state
curl localhost:8000/metrics                       # Prometheus format
```

Every response carries an `X-Trace-Id` header. To follow one request
across both services:

```bash
docker compose logs | grep <trace-id>
```

## Run the tests

```bash
cd account_service && pip install -r requirements-dev.txt && pytest
cd gateway         && pip install -r requirements-dev.txt && pytest
```

50 tests: core behavior (idempotency, out-of-order, balance math,
validation), resiliency (breaker state machine on a fake clock,
fail-fast, no retry on non-transient errors), trace propagation, rate
limiting, and an integration suite that boots the Account Service as a
real subprocess and asserts the Gateway's trace id appears in its JSON
logs.

## Resiliency pattern: timeout + retry with backoff, inside a circuit breaker

The Gateway wraps every Account Service call with a 2s timeout and up
to 3 attempts with exponential backoff + jitter, and wraps that in a
circuit breaker (opens after 5 consecutively failed calls, half-open
probe after 30s; thresholds configurable via `CB_FAILURE_THRESHOLD` /
`CB_RESET_SECONDS`).

Why this combination: retries absorb *transient* faults (dropped
connection, momentary slowness) which are the common case, but retries
against a *dead* dependency only add load and latency — the breaker
detects that state and fails fast with a clear `503`, then probes for
recovery. Retrying the POST is safe only because the Account Service
dedupes by `eventId`; without downstream idempotency, a retry after a
timed-out-but-applied request would double-apply money. A bulkhead was
considered but adds the most value when several dependencies compete
for shared resources; with a single downstream dependency, timeout +
retry + breaker covers both failure modes with less machinery.

### Rate limiting (bonus)

The Gateway throttles with a token bucket (burst 100, refill 50 req/s;
`RATE_LIMIT_BURST` / `RATE_LIMIT_RPS`), returning `429` with a
`Retry-After` header when exhausted. `/health` and `/metrics` are
exempt so infrastructure probes are never throttled. The bucket is
global — production would key it per client and enforce at the edge
proxy, but the middleware shape is the same.

### Prometheus metrics (bonus)

`GET /metrics` on both services serves the Prometheus exposition
format (`http_requests_total{method,route,status}` counters), directly
scrapable by a Prometheus server. Routes are labeled by template
(`/accounts/{account_id}/balance`) to keep label cardinality bounded.

### Graceful degradation (Account Service down)

| Endpoint | Behavior |
|---|---|
| `POST /events` | `503` with a clear error; event **not** stored, safe to retry |
| `GET /events/{id}`, `GET /events?account=` | keep working (Gateway-local data) |
| `GET /accounts/{id}/balance` | `503` with a clear error |
| `GET /health` | reports `accountService: down` + breaker state |

## Known simplifications / next steps

- OpenTelemetry + Jaeger would replace the hand-rolled trace context
  with real spans and timing waterfalls (the header propagation model
  is already OTel-shaped).
- Currency is stored but not converted; balances assume one currency
  per account.
- In-memory SQLite means state resets on restart — per the assignment;
  a file path via `DB_PATH` enables persistence.
- Async fallback (queue events locally while the Account Service is
  down, replay on recovery) listed as a bonus — the write-path ordering
  was chosen so this could be added without changing the API.
