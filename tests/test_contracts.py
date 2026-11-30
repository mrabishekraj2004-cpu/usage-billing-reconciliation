"""Pure request-contract and configuration tests; no database is required."""
import pytest
from pydantic import ValidationError

from billing.config import get_settings
from billing.contracts import (
    DecisionRequest,
    ImportBatchRequest,
    ReconciliationRequest,
)


def test_versioned_request_contracts_validate_and_reject_unknown_fields():
    request = ReconciliationRequest(issuer="demo_issuer", invoice_id="inv_jul_001")
    assert request.model_dump() == {"issuer": "demo_issuer", "invoice_id": "inv_jul_001", "as_known_at": None}

    with pytest.raises(ValidationError):
        ReconciliationRequest(issuer="demo_issuer", invoice_id="inv_jul_001", as_known_at="2026-11-28T12:00:00")

    with pytest.raises(ValidationError):
        DecisionRequest(
            decision="approve",
            request_key="request-1",
            expected_proposal_hash="hash-1",
            unexpected=True,
        )

    with pytest.raises(ValidationError):
        ImportBatchRequest(kind="not-a-source", records=[])


def test_pool_configuration_is_typed_and_rejects_invalid_bounds(monkeypatch):
    monkeypatch.setenv("DB_POOL_MIN_SIZE", "2")
    monkeypatch.setenv("DB_POOL_MAX_SIZE", "6")
    settings = get_settings()
    assert (settings.db_pool_min_size, settings.db_pool_max_size) == (2, 6)

    monkeypatch.setenv("DB_POOL_MAX_SIZE", "1")
    with pytest.raises(ValueError, match="DB_POOL_MAX_SIZE"):
        get_settings()



def test_telemetry_configuration_is_opt_in_and_rejects_unsafe_endpoints(monkeypatch):
    for name in (
        "OTEL_EXPORTER_OTLP_ENDPOINT",
        "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
        "OTEL_SERVICE_NAME",
        "OTEL_TRACE_SAMPLE_RATIO",
        "OBSERVABILITY_METRICS_TOKEN",
    ):
        monkeypatch.delenv(name, raising=False)
    settings = get_settings()
    assert settings.otel_exporter_otlp_endpoint == ""
    assert settings.otel_exporter_otlp_traces_endpoint == ""
    assert settings.otel_trace_sample_ratio == 0.1

    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "http://collector.example/v1/traces")
    with pytest.raises(ValueError, match="HTTPS"):
        get_settings()

    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "https://user:secret@collector.example/v1/traces")
    with pytest.raises(ValueError, match="credentials"):
        get_settings()

    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "https://collector.example/v1/traces")
    monkeypatch.setenv("OTEL_TRACE_SAMPLE_RATIO", "1.5")
    with pytest.raises(ValueError, match="OTEL_TRACE_SAMPLE_RATIO"):
        get_settings()



def test_metrics_token_must_be_strong_when_configured(monkeypatch):
    monkeypatch.setenv("OBSERVABILITY_METRICS_TOKEN", "short")
    with pytest.raises(ValueError, match="OBSERVABILITY_METRICS_TOKEN"):
        get_settings()
