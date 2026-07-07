"""Structured logging, trace propagation, and request metrics.

This file is intentionally duplicated in both services rather than
shared: they must be independently deployable, and ~100 lines of
observability glue is cheaper than a shared package coupling their
release cycles.

Trace model (assignment minimum, OpenTelemetry-shaped):
- the edge service generates a trace id per incoming request unless the
  caller already supplied one in the X-Trace-Id header;
- the id lives in a ContextVar for the life of the request, so any log
  line emitted anywhere in any layer carries it automatically;
- outbound HTTP calls forward the header, giving one traceable path
  across services.
"""
import json
import logging
import threading
import time
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone

from starlette.middleware.base import BaseHTTPMiddleware

TRACE_HEADER = "X-Trace-Id"

# Request-scoped trace id, safe under async + threadpool execution.
trace_id_var: ContextVar[str] = ContextVar("trace_id", default="-")


class JsonFormatter(logging.Formatter):
    """Every log line becomes one JSON object: timestamp, level, service,
    traceId, message — plus request fields when present."""

    def __init__(self, service_name: str):
        super().__init__()
        self._service = service_name

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "timestamp": datetime.fromtimestamp(
                record.created, tz=timezone.utc
            ).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "service": self._service,
            "traceId": trace_id_var.get(),
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key in ("method", "path", "status", "durationMs"):
            value = getattr(record, key, None)
            if value is not None:
                entry[key] = value
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry)


def configure_logging(service_name: str) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter(service_name))
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(logging.INFO)


class RequestMetrics:
    """Custom metric: request count per (method, route, status).

    Uses the route *template* (e.g. /accounts/{account_id}/balance), not
    the raw path, to keep label cardinality bounded."""

    def __init__(self):
        self._lock = threading.Lock()
        self._counts: dict[tuple[str, str, int], int] = {}

    def record(self, method: str, route: str, status: int) -> None:
        key = (method, route, status)
        with self._lock:
            self._counts[key] = self._counts.get(key, 0) + 1

    def snapshot(self) -> list[dict]:
        with self._lock:
            return [
                {"method": m, "route": r, "status": s, "count": c}
                for (m, r, s), c in sorted(self._counts.items())
            ]

    def to_prometheus(self) -> str:
        """Render counters in the Prometheus exposition text format, so a
        Prometheus server can scrape /metrics directly."""
        lines = [
            "# HELP http_requests_total Total HTTP requests by method, route, and status.",
            "# TYPE http_requests_total counter",
        ]
        for row in self.snapshot():
            lines.append(
                'http_requests_total{{method="{method}",route="{route}",status="{status}"}} {count}'.format(**row)
            )
        return "\n".join(lines) + "\n"


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Adopts (or creates) the trace id, emits one structured access-log
    line per request, records the metric, and echoes X-Trace-Id back."""

    def __init__(self, app, metrics: RequestMetrics):
        super().__init__(app)
        self._metrics = metrics
        self._logger = logging.getLogger("access")

    async def dispatch(self, request, call_next):
        trace_id = request.headers.get(TRACE_HEADER) or uuid.uuid4().hex
        token = trace_id_var.set(trace_id)
        start = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            self._log(request, 500, start, logging.ERROR)
            trace_id_var.reset(token)
            raise
        self._log(request, response.status_code, start, logging.INFO)
        response.headers[TRACE_HEADER] = trace_id
        trace_id_var.reset(token)
        return response

    def _log(self, request, status: int, start: float, level: int) -> None:
        route = request.scope.get("route")
        route_path = route.path if route else request.url.path
        self._metrics.record(request.method, route_path, status)
        self._logger.log(
            level,
            "request handled",
            extra={
                "method": request.method,
                "path": str(request.url.path),
                "status": status,
                "durationMs": round((time.perf_counter() - start) * 1000, 2),
            },
        )
