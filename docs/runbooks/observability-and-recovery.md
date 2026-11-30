# Observability and recovery runbook

## Signals and privacy

The API emits one JSON access event per HTTP request with a generated request ID, W3C trace ID when sampled, method, registered route template, status class, and duration. It does not log bodies, query strings, bearer tokens, account IDs, database URLs, or exception messages. The Prometheus endpoint exposes process-local HTTP totals and latency buckets with bounded route-template labels. /health/live indicates that the process responds; /health/ready runs a minimal PostgreSQL query.

OpenTelemetry spans are created for inbound HTTP requests. Export is off unless an OTLP traces endpoint is explicitly configured. Use TLS for non-local endpoints. No exporter endpoint or credentials are supplied by this repository, and CI uses none. The process-local metrics are useful for local review and single-process checks; aggregate them in a collector or Prometheus before relying on them for a multi-instance deployment.

## Service objectives and alert response

The initial targets are 99.5% monthly availability for /v1 requests excluding 4xx responses, and a 95th percentile latency below 500 ms for /v1 requests. These are goals, not measured production SLOs. The Prometheus rules in ops/prometheus/alert-rules.yml use a 10-minute error-rate window and a 5-minute latency window.

### Readiness or database alert

1. Check /health/live and /health/ready separately.
2. If liveness is healthy but readiness returns 503, inspect PostgreSQL availability, connection limits, migration state, and DB_POOL_MIN_SIZE / DB_POOL_MAX_SIZE.
3. Use the service logs’ request ID and trace ID to correlate failing API requests. Do not paste credentials or request bodies into incident notes.
4. Restore PostgreSQL connectivity, then confirm readiness returns 200 and the 5xx/latency alerts clear.
5. Do not edit or delete ledger rows to recover a database incident. Use the append-only reversal workflow for a committed financial correction.

### Elevated API errors or latency

1. Compare 5xx rate and p95 latency by route template. Use the request ID to find a single request in logs.
2. Check database readiness and connection pool saturation before changing worker concurrency.
3. If a migration is involved, stop new deployments, use the phase 11 rollback procedure, and preserve the failed deployment evidence.
4. Retry only operations with their documented idempotency key. Reviewer approval after a stale-hash 409 still requires a deliberate second action.

### Webhook delivery backlog or dead letters

1. Confirm the feature is intentionally enabled with WEBHOOK_SIGNING_SECRET and WEBHOOK_ALLOWED_HOSTS.
2. Inspect tenant-scoped delivery rows and their bounded retry/dead-letter state using an account-authorized administrative workflow.
3. Check the receiver status, exact hostname allowlist, TLS certificate, and DNS result. The sender rejects non-public addresses and redirects.
4. Re-enable a corrected subscription only after verifying the destination owner. Replay with the stable event ID; receivers must deduplicate because delivery is at-least-once.
5. Never copy the signing secret into logs, a subscription row, or an issue.

## Operational limits

No production collector, Prometheus server, Grafana instance, dashboard import, external alert route, or hosted readiness check has been configured or tested. The application metrics are in-memory and reset with a process restart. Before production use, select and secure a telemetry backend, define retention and access control, validate alert routing, and test restoration and incident ownership.
