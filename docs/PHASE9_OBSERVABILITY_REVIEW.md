# Phase 9 — Observability and reliability review

**Status:** Complete for the local implementation and CI verification; hosted telemetry remains pending.  
**Tested source revision:** 2a2afeed55abe50b0606365860c6cb1c824fe7e6 on step5-verification (PR #1).  
**Default branch:** main remained at 93802b96e691977cf87ba1244c28bfd2880c99e6.  
**Verification date:** 2026-11-28.

## Outcome

Added privacy-filtered JSON HTTP request logs, generated request IDs, W3C traceparent/tracestate extraction, sampled OpenTelemetry server spans, process-local Prometheus request counters and latency histograms, liveness/readiness endpoints, hosted metrics-token enforcement, an importable Grafana dashboard, Prometheus alert rules, and a recovery runbook.

The trace exporter is opt-in. CI had no collector endpoint configured and sent no telemetry. The Grafana and alert files are templates; no monitoring service, hosted alert route, or provider was created. The 99.5% availability and 500 ms p95 latency targets are proposed objectives, not measured production results.

## Files changed

- billing/observability.py — safe JSON formatter, bounded metrics, W3C trace context, optional OTLP span exporter, and request middleware.
- billing/health.py — liveness, PostgreSQL readiness, and Prometheus endpoints; hosted /metrics is hidden unless a scrape token is configured.
- billing/config.py and requirements.txt — endpoint validation, sampling/service settings, strong metrics-token setting, and pinned OpenTelemetry API/SDK/OTLP HTTP packages.
- billing/app.py — middleware, health routes, and tracing lifecycle.
- tests/test_observability.py and tests/test_contracts.py — sensitive-field omission, low-cardinality metrics, health sanitization, hosted scrape-token access, settings validation, and in-memory W3C span propagation.
- tests/test_backend.py — replaced the flaky whole-CSV substring count with assertions on account-code and debit/credit columns; the check still requires exactly one balanced 625-cent journal.
- ops/grafana/usage-billing-api.json, ops/prometheus/alert-rules.yml — dashboard and alert templates.
- docs/runbooks/observability-and-recovery.md, README.md, docs/ARCHITECTURE.md, docs/EXECUTION_PLAN.md — objectives, configuration, operations, and phase status.

## Architecture decisions

- Logs contain only generated request ID, trace ID when sampled, method, route template, status, duration, and exception type. They omit raw URL, query, headers, body, tenant ID, and exception message.
- Metrics use fixed method/status classes and registered route templates, never tenant/account identifiers. They are process-local and are not durable across restarts or instances.
- W3C trace propagation accepts only traceparent and tracestate; baggage is ignored. OTLP export is disabled unless an endpoint is explicitly set.
- Hosted Vercel metrics require a configured bearer token of at least 32 bytes. The token is not logged. Liveness and readiness responses expose only process or PostgreSQL status.
- Dashboard and alert definitions are plain configuration artifacts; they do not provision a monitoring backend.

## Migrations

None. Observability configuration and metrics require no schema change.

## Verification commands and results

The [strict PostgreSQL workflow](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46131343367) ran on the tested source revision. It installed pinned dependencies, ran browser-auth checks, applied migrations to demo and isolated PostgreSQL databases, seeded and exercised the API, then ran python -m pytest -q -rs with skip rejection.

**Result:** 88 passed, 0 failed, 0 skipped; one pytest deprecation warning.

The [live browser workflow](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46131343344) ran on the same source revision and passed. It observed importer approval 403 with no decision or adjustment, stale proposal 409 with no mutation, and an explicit second click with the refreshed hash returning 200 and creating exactly one adj_wrong adjustment of -625 cents while the invoice remained unchanged.

The first Phase 9 CI attempt exposed a pre-existing flaky ERP CSV assertion that counted the digits 625 anywhere in rows, including random transaction IDs. The test now parses the CSV and asserts the account code and numeric debit/credit columns. The rerun on the tested revision passed.

## Remaining risks

- No OTLP collector, Prometheus server, Grafana instance, alert destination, or hosted telemetry endpoint was configured or contacted.
- Process-local metrics cannot provide reliable multi-instance SLO measurements.
- The current metrics cover HTTP volume and latency only; queue depth and webhook dead-letter counts still need instrumentation.
- The alert rules and SLO targets have not been evaluated against production traffic.
- No deployment or production configuration changed.

## Next phase

Phase 10: strengthen verification with property-based financial checks, tenant-security and concurrency coverage, fuzzing, migration/replay checks, browser verification, and a bounded load test.
