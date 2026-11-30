"""Request observability tests use in-memory apps and never contact an exporter."""
import asyncio
import io
import json
import logging
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

import billing.health as health
from billing.health import router as health_router
from billing.observability import HttpMetrics, JsonEventFormatter, ObservabilityMiddleware
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter


def test_http_metrics_expose_only_route_templates_and_bounded_labels():
    metrics = HttpMetrics()
    metrics.observe("/v1/jobs", "GET", 200, 0.12)
    metrics.observe("/v1/jobs", "GET", 503, 0.7)
    metrics.observe("/v1/accounts/{account_id}", "POST", 403, 0.01)
    output = metrics.render()

    assert 'route="/v1/jobs",method="GET",status_class="2xx"' in output
    assert 'route="/v1/jobs",method="GET",status_class="5xx"' in output
    assert 'route="/v1/accounts/{account_id}",method="POST",status_class="4xx"' in output
    assert 'le="0.25"' in output
    assert "acct_secret" not in output
    assert "authorization" not in output


def test_middleware_generates_request_id_and_logs_only_safe_route_metadata():
    stream = io.StringIO()
    logger = logging.getLogger("test.billing.observability.safe")
    logger.handlers.clear()
    logger.propagate = False
    logger.setLevel(logging.INFO)
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonEventFormatter())
    logger.addHandler(handler)
    metrics = HttpMetrics()

    async def inner(scope, receive, send):
        await send({
            "type": "http.response.start",
            "status": 403,
            "headers": [(b"content-type", b"application/json")],
        })
        await send({"type": "http.response.body", "body": b'{"detail":"denied"}'})

    middleware = ObservabilityMiddleware(inner, metrics=metrics, logger=logger)
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/v1/accounts/acct_secret",
        "query_string": b"token=query_secret",
        "headers": [(b"authorization", b"Bearer header_secret")],
        "route": SimpleNamespace(path="/v1/accounts/{account_id}"),
    }
    sent = []

    async def send(message):
        sent.append(message)

    asyncio.run(middleware(scope, lambda: None, send))
    response_headers = dict(sent[0]["headers"])
    assert len(response_headers[b"x-request-id"]) == 32
    row = json.loads(stream.getvalue())
    assert row["route"] == "/v1/accounts/{account_id}"
    assert row["status_code"] == 403
    assert row["status_class"] == "4xx"
    assert row["request_id"] == response_headers[b"x-request-id"].decode()
    assert "acct_secret" not in stream.getvalue()
    assert "query_secret" not in stream.getvalue()
    assert "header_secret" not in stream.getvalue()
    assert "authorization" not in stream.getvalue()
    assert "trace_id" not in row
    assert 'status_class="4xx"' in metrics.render()


def test_readiness_is_sanitized_and_metrics_endpoint_is_scrapable(monkeypatch):
    class Connection:
        async def fetchval(self, query):
            return 1

        async def close(self):
            return None

    async def available(_):
        return Connection()

    async def unavailable(_):
        raise RuntimeError("postgresql://user:secret@db.example/private")

    app = FastAPI()
    app.include_router(health_router)
    client = TestClient(app)
    monkeypatch.setattr(health, "acquire_connection", available)
    assert client.get("/health/live").json() == {"status": "ok"}
    assert client.get("/health/ready").json() == {"status": "ok"}

    monkeypatch.setattr(health, "acquire_connection", unavailable)
    response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json() == {"status": "not_ready", "dependency": "postgresql"}
    assert "secret" not in response.text
    assert "db.example" not in response.text

    scraped = client.get("/metrics")
    assert scraped.status_code == 200
    assert scraped.headers["content-type"].startswith("text/plain; version=0.0.4")
    assert "ubr_http_requests_total" in scraped.text



def test_metrics_endpoint_is_hidden_in_hosted_mode_and_token_protected(monkeypatch):
    app = FastAPI()
    app.include_router(health_router)
    client = TestClient(app)
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("VERCEL_ENV", "production")
    monkeypatch.delenv("OBSERVABILITY_METRICS_TOKEN", raising=False)

    assert client.get("/metrics").status_code == 404

    secret = "m" * 40
    monkeypatch.setenv("OBSERVABILITY_METRICS_TOKEN", secret)
    assert client.get("/metrics").status_code == 404
    response = client.get("/metrics", headers={"Authorization": f"Bearer {secret}"})
    assert response.status_code == 200
    assert "ubr_http_requests_total" in response.text



def test_middleware_creates_w3c_parented_opentelemetry_span_without_exporting():
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    logger = logging.getLogger("test.billing.observability.trace")
    logger.handlers.clear()
    logger.addHandler(logging.NullHandler())
    logger.propagate = False

    async def inner(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    middleware = ObservabilityMiddleware(
        inner,
        metrics=HttpMetrics(),
        logger=logger,
        tracer=provider.get_tracer("test"),
    )
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/v1/jobs",
        "query_string": b"",
        "headers": [
            (b"traceparent", b"00-11111111111111111111111111111111-2222222222222222-01"),
            (b"baggage", b"account_id=must-not-be-used"),
        ],
        "route": SimpleNamespace(path="/v1/jobs"),
    }
    sent = []

    async def send(message):
        sent.append(message)

    try:
        asyncio.run(middleware(scope, lambda: None, send))
        spans = exporter.get_finished_spans()
        assert len(spans) == 1
        span = spans[0]
        assert f"{span.context.trace_id:032x}" == "11111111111111111111111111111111"
        assert span.name == "http.server"
        assert span.attributes["http.request.method"] == "GET"
        assert span.attributes["http.route"] == "/v1/jobs"
        assert span.attributes["http.response.status_code"] == 200
        assert "account_id" not in str(span.attributes)
    finally:
        provider.shutdown()
