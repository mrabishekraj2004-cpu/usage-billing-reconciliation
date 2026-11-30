"""Typed runtime configuration loaded from environment variables."""
import os
import re
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    database_url: str = "postgresql://demo@127.0.0.1:55432/postgres"
    billing_auth_mode: str = "oidc"
    auth0_issuer: str = ""
    auth0_audience: str = ""
    auth0_client_id: str = ""
    auth0_jwks_url: str = ""
    public_origin: str = ""
    frontend_origins: str | None = None
    api_base_url: str = "http://127.0.0.1:8000"
    demo_importer_token: str = "synthetic-importer-token"
    demo_reviewer_token: str = "synthetic-reviewer-token"
    demo_admin_token: str = "synthetic-admin-token"
    vercel: str = ""
    vercel_env: str = ""
    db_pool_min_size: int = 1
    db_pool_max_size: int = 10
    db_command_timeout_seconds: float = 30.0
    webhook_signing_secret: str = ""
    webhook_signing_key_id: str = "v1"
    webhook_allowed_hosts: tuple[str,...] = ()
    otel_exporter_otlp_endpoint: str = ""
    otel_exporter_otlp_traces_endpoint: str = ""
    otel_service_name: str = "usage-billing-reconciliation"
    otel_trace_sample_ratio: float = 0.1
    observability_metrics_token: str = ""
    max_request_body_bytes: int = Field(default=1_048_576, ge=1024, le=10_485_760)

    @classmethod
    def from_environment(cls) -> "Settings":
        settings = cls(
            database_url=os.environ.get(
                "DATABASE_URL",
                "postgresql://demo@127.0.0.1:55432/postgres",
            ).strip(),
            billing_auth_mode=os.environ.get("BILLING_AUTH_MODE", "oidc").strip().lower(),
            auth0_issuer=os.environ.get("AUTH0_ISSUER", "").strip(),
            auth0_audience=os.environ.get("AUTH0_AUDIENCE", "").strip(),
            auth0_client_id=os.environ.get("AUTH0_CLIENT_ID", "").strip(),
            auth0_jwks_url=os.environ.get("AUTH0_JWKS_URL", "").strip(),
            public_origin=os.environ.get("PUBLIC_ORIGIN", "").strip().rstrip("/"),
            frontend_origins=os.environ.get("FRONTEND_ORIGINS"),
            api_base_url=os.environ.get("API_BASE_URL", "http://127.0.0.1:8000").strip(),
            demo_importer_token=os.environ.get("DEMO_IMPORTER_TOKEN", "synthetic-importer-token"),
            demo_reviewer_token=os.environ.get("DEMO_REVIEWER_TOKEN", "synthetic-reviewer-token"),
            demo_admin_token=os.environ.get("DEMO_ADMIN_TOKEN", "synthetic-admin-token"),
            vercel=os.environ.get("VERCEL", "").strip(),
            vercel_env=os.environ.get("VERCEL_ENV", "").strip().lower(),
            db_pool_min_size=os.environ.get("DB_POOL_MIN_SIZE", "1"),
            db_pool_max_size=os.environ.get("DB_POOL_MAX_SIZE", "10"),
            db_command_timeout_seconds=os.environ.get("DB_COMMAND_TIMEOUT_SECONDS", "30"),
            webhook_signing_secret=os.environ.get("WEBHOOK_SIGNING_SECRET", ""),
            webhook_signing_key_id=os.environ.get("WEBHOOK_SIGNING_KEY_ID", "v1").strip(),
            webhook_allowed_hosts=tuple(
                host.strip().lower().rstrip(".")
                for host in os.environ.get("WEBHOOK_ALLOWED_HOSTS", "").split(",")
                if host.strip()
            ),
            otel_exporter_otlp_endpoint=os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip(),
            otel_exporter_otlp_traces_endpoint=os.environ.get("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "").strip(),
            otel_service_name=os.environ.get("OTEL_SERVICE_NAME", "usage-billing-reconciliation").strip(),
            otel_trace_sample_ratio=os.environ.get("OTEL_TRACE_SAMPLE_RATIO", "0.1"),
            observability_metrics_token=os.environ.get("OBSERVABILITY_METRICS_TOKEN", ""),
            max_request_body_bytes=os.environ.get("MAX_REQUEST_BODY_BYTES", "1048576"),
        )
        if settings.db_pool_min_size < 1:
            raise ValueError("DB_POOL_MIN_SIZE must be at least 1")
        if settings.db_pool_max_size < settings.db_pool_min_size:
            raise ValueError("DB_POOL_MAX_SIZE must be at least DB_POOL_MIN_SIZE")
        if settings.db_command_timeout_seconds <= 0:
            raise ValueError("DB_COMMAND_TIMEOUT_SECONDS must be positive")
        if settings.webhook_signing_secret and len(settings.webhook_signing_secret.encode('utf-8')) < 32:
            raise ValueError('WEBHOOK_SIGNING_SECRET must contain at least 32 bytes')
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", settings.webhook_signing_key_id):
            raise ValueError("WEBHOOK_SIGNING_KEY_ID has an invalid format")
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,128}", settings.otel_service_name):
            raise ValueError("OTEL_SERVICE_NAME has an invalid format")
        if not 0 <= settings.otel_trace_sample_ratio <= 1:
            raise ValueError("OTEL_TRACE_SAMPLE_RATIO must be between 0 and 1")
        if settings.observability_metrics_token and len(settings.observability_metrics_token.encode("utf-8")) < 32:
            raise ValueError("OBSERVABILITY_METRICS_TOKEN must contain at least 32 bytes")
        trace_endpoint = settings.otel_exporter_otlp_traces_endpoint
        generic_endpoint = settings.otel_exporter_otlp_endpoint
        if trace_endpoint and generic_endpoint:
            # The signal-specific standard variable takes precedence.
            generic_endpoint = ""
        for endpoint, is_generic in ((generic_endpoint, True), (trace_endpoint, False)):
            if not endpoint:
                continue
            parts = urlsplit(endpoint)
            if (
                parts.scheme not in {"https", "http"}
                or not parts.hostname
                or parts.username
                or parts.password
                or parts.query
                or parts.fragment
                or (is_generic and parts.path not in {"", "/"})
            ):
                raise ValueError("OpenTelemetry endpoint must be an absolute URL without credentials, query, or fragment")
            local_http = (
                parts.scheme == "http"
                and parts.hostname in {"localhost", "127.0.0.1", "::1"}
                and settings.billing_auth_mode in {"local", "test"}
                and settings.vercel != "1"
            )
            if parts.scheme != "https" and not local_http:
                raise ValueError("OpenTelemetry endpoints must use HTTPS outside local/test loopback")
        return settings


def get_settings() -> Settings:
    """Read validated settings without caching so tests and workers can override env."""
    return Settings.from_environment()
