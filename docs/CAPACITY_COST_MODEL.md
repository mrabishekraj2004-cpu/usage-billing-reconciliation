# Capacity and cost model

## Evidence

The Phase 10 verification record reports a synthetic 40-request smoke run at concurrency 8 with a p95 response time of 33.79 ms. The Phase 11 delivery-head CI run recorded 40/40 HTTP 200 responses at concurrency 8, p95 52.1 ms, and maximum 53.21 ms (see PHASE11_PRODUCTION_DELIVERY.md). These are CI smoke measurements on test infrastructure, not production benchmarks, service-level objectives, or sustained throughput results.

The application defaults to a PostgreSQL pool of 1–10 connections per process. Serverless concurrency multiplies that ceiling, so production pool sizes must be capped against the Neon connection limit and Vercel function concurrency. The pooled Neon endpoint is the intended runtime connection. Migration and backup commands should use a direct connection.

## Initial capacity posture

| Area | Current setting or observation | Operational limit |
| --- | --- | --- |
| Request body | 1 MiB default; configurable from 1 KiB to 10 MiB | Keep provider and gateway limits aligned; raise only for a reviewed use case |
| Import batch | Up to 100 records per request | Larger imports should use the durable job pipeline |
| Database compute | Neon project capped at 0.25 CU; migrated endpoints are idle | Free plan default suspends after five minutes idle; custom intervals and production-branch protection are blocked by account limits. Resolve protection before traffic |
| Database pool | 1 minimum, 10 maximum per application process | Reduce for serverless deployments if concurrent cold starts approach the database connection cap |
| API latency | One synthetic smoke run at 33.79 ms p95 | Re-run with realistic payloads, concurrent workers, and the production topology before setting an SLO |
| Storage and backups | Empty synthetic database; no snapshots or backup destination; Free plan has no automated snapshot schedules; production is not eligible for a manual snapshot because it is non-root | Choose an encrypted backup target or paid plan, then define retention and RPO/RTO before accepting customer data |

## Cost drivers

- Vercel function duration, invocations, build minutes, and observability retention.
- Neon compute time, branch storage, data transfer, and point-in-time history.
- Encrypted backup storage and restore drills.
- CI scans, artifact retention, and dependency downloads.

The Neon project is currently on the account's Free plan and both migrated endpoints are suspended. Provider pricing and quota policies can change, so this document records architecture drivers rather than guaranteed prices. Check the current provider console before setting a production budget.

## Before production traffic

1. Run the Phase 10 load harness against a staging branch using representative payload sizes and concurrency.
2. Record p50/p95/p99 latency, errors, database pool wait time, compute scale, and storage growth.
3. Test at least 2x the expected peak request rate; record the bottleneck and safe operating limit.
4. Set pool sizes and function concurrency so the sum of open connections remains below the database cap with recovery headroom.
5. Define monthly budget alerts, data retention, backup retention, RPO, and RTO.
