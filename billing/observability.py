"""Low-cardinality HTTP metrics, safe JSON access logs, and opt-in OpenTelemetry traces."""
from __future__ import annotations

import json
import logging
import re
import sys
import threading
import time
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from opentelemetry import trace
from opentelemetry.trace import SpanKind, Status, StatusCode
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)
_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"}
_ROUTE_PATTERN = re.compile(r"^/[A-Za-z0-9_{}<>:./-]{0,127}$")
_PROPAGATOR = TraceContextTextMapPropagator()


class JsonEventFormatter(logging.Formatter):
    """Serialize only the explicit safe fields used by the request middleware."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            "level": record.levelname.lower(),
            "logger": record.name,
            "event": getattr(record, "event", "application.event"),
        }
        for key in ("request_id", "trace_id", "method", "route", "status_code", "status_class", "duration_ms", "error_type"):
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value
        return json.dumps(payload, separators=(",", ":"), ensure_ascii=True)


def _http_logger() -> logging.Logger:
    logger = logging.getLogger("billing.http")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(JsonEventFormatter())
        logger.addHandler(handler)
    return logger


class HttpMetrics:
    """Per-process request metrics with fixed route/method/status cardinality."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counts: dict[tuple[str, str, str], int] = defaultdict(int)
        self._sums: dict[tuple[str, str, str], float] = defaultdict(float)
        self._buckets: dict[tuple[str, str, str], list[int]] = defaultdict(lambda: [0] * len(_BUCKETS))

    @staticmethod
    def _labels(route: str, method: str, status_code: int) -> tuple[str, str, str]:
        safe_route = route if _ROUTE_PATTERN.fullmatch(route or "") else "unmatched"
        safe_method = method if method in _METHODS else "OTHER"
        status_class = f"{min(max(int(status_code) // 100, 1), 5)}xx"
        return safe_route, safe_method, status_class

    def observe(self, route: str, method: str, status_code: int, duration_seconds: float) -> None:
        labels = self._labels(route, method, status_code)
        duration = max(0.0, float(duration_seconds))
        with self._lock:
            self._counts[labels] += 1
            self._sums[labels] += duration
            for index, bound in enumerate(_BUCKETS):
                if duration <= bound:
                    self._buckets[labels][index] += 1

    @staticmethod
    def _escape(value: str) -> str:
        return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")

    def render(self) -> str:
        with self._lock:
            counts = sorted(self._counts.items())
            sums = dict(self._sums)
            buckets = {key: list(value) for key, value in self._buckets.items()}
        lines = [
            "# HELP ubr_http_requests_total Completed HTTP requests.",
            "# TYPE ubr_http_requests_total counter",
        ]
        for labels, count in counts:
            route, method, status_class = labels
            label_text = f'route="{self._escape(route)}",method="{method}",status_class="{status_class}"'
            lines.append(f"ubr_http_requests_total{{{label_text}}} {count}")
        lines.extend([
            "# HELP ubr_http_request_duration_seconds Request duration in seconds.",
            "# TYPE ubr_http_request_duration_seconds histogram",
        ])
        for labels, count in counts:
            route, method, status_class = labels
            label_text = f'route="{self._escape(route)}",method="{method}",status_class="{status_class}"'
            for index, bound in enumerate(_BUCKETS):
                lines.append(
                    f'ubr_http_request_duration_seconds_bucket{{{label_text},le="{bound:g}"}} {buckets[labels][index]}'
                )
            lines.append(f'ubr_http_request_duration_seconds_bucket{{{label_text},le="+Inf"}} {count}')
            lines.append(f"ubr_http_request_duration_seconds_sum{{{label_text}}} {sums[labels]:.9f}")
            lines.append(f"ubr_http_request_duration_seconds_count{{{label_text}}} {count}")
        return "\n".join(lines) + "\n"


METRICS = HttpMetrics()
_TRACE_PROVIDER = None
_TRACE_LOCK = threading.Lock()


def configure_tracing(settings: Any):
    """Install an OTLP trace exporter only when an explicit endpoint is configured."""
    global _TRACE_PROVIDER
    endpoint = settings.otel_exporter_otlp_traces_endpoint
    if not endpoint and settings.otel_exporter_otlp_endpoint:
        endpoint = settings.otel_exporter_otlp_endpoint.rstrip("/") + "/v1/traces"
    if not endpoint:
        return None
    with _TRACE_LOCK:
        if _TRACE_PROVIDER is not None:
            return _TRACE_PROVIDER
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
        from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased

        provider = TracerProvider(
            resource=Resource.create({"service.name": settings.otel_service_name}),
            sampler=ParentBased(TraceIdRatioBased(settings.otel_trace_sample_ratio)),
        )
        provider.add_span_processor(
            BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint, timeout=5))
        )
        trace.set_tracer_provider(provider)
        _TRACE_PROVIDER = provider
        return provider


def shutdown_tracing(provider: Any) -> None:
    if provider is None:
        return
    try:
        provider.force_flush(timeout_millis=2000)
    finally:
        provider.shutdown()


def _route_template(scope: dict[str, Any]) -> str:
    route = scope.get("route")
    template = getattr(route, "path", None)
    if isinstance(template, str) and _ROUTE_PATTERN.fullmatch(template):
        return template
    return "unmatched"


def _trace_parent(scope: dict[str, Any]):
    carrier: dict[str, str] = {}
    for name, value in scope.get("headers", []):
        if name.lower() in {b"traceparent", b"tracestate"}:
            try:
                carrier[name.decode("ascii").lower()] = value.decode("ascii")
            except UnicodeDecodeError:
                continue
    return _PROPAGATOR.extract(carrier=carrier)


class ObservabilityMiddleware:
    """ASGI middleware that records route templates and never serializes request data."""

    def __init__(self, app, metrics: HttpMetrics | None = None, logger: logging.Logger | None = None, tracer=None):
        self.app = app
        self.metrics = metrics or METRICS
        self.logger = logger or _http_logger()
        self.tracer = tracer or trace.get_tracer("usage_billing_reconciliation.http")

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        request_id = uuid.uuid4().hex
        method = scope.get("method", "OTHER").upper()
        if method not in _METHODS:
            method = "OTHER"
        response_status = 500
        error_type = None
        started = time.perf_counter()
        trace_id = None

        async def send_with_request_id(message):
            nonlocal response_status
            if message.get("type") == "http.response.start":
                response_status = int(message.get("status", 500))
                headers = [
                    (name, value)
                    for name, value in message.get("headers", [])
                    if name.lower() != b"x-request-id"
                ]
                headers.append((b"x-request-id", request_id.encode("ascii")))
                message = {**message, "headers": headers}
            await send(message)

        with self.tracer.start_as_current_span(
            "http.server", context=_trace_parent(scope), kind=SpanKind.SERVER
        ) as span:
            span.set_attribute("http.request.method", method)
            try:
                await self.app(scope, receive, send_with_request_id)
            except Exception as exc:
                error_type = type(exc).__name__
                response_status = 500
                span.set_status(Status(StatusCode.ERROR, "unhandled"))
                span.set_attribute("error.type", error_type)
                raise
            finally:
                route = _route_template(scope)
                duration = time.perf_counter() - started
                status_class = f"{min(max(response_status // 100, 1), 5)}xx"
                context = span.get_span_context()
                if context.is_valid:
                    trace_id = f"{context.trace_id:032x}"
                span.set_attribute("http.route", route)
                span.set_attribute("http.response.status_code", response_status)
                if response_status >= 500:
                    span.set_status(Status(StatusCode.ERROR, "server error"))
                self.metrics.observe(route, method, response_status, duration)
                self.logger.info(
                    "http request completed",
                    extra={
                        "event": "http.request.completed",
                        "request_id": request_id,
                        "trace_id": trace_id,
                        "method": method,
                        "route": route,
                        "status_code": response_status,
                        "status_class": status_class,
                        "duration_ms": round(duration * 1000, 3),
                        "error_type": error_type,
                    },
                )
