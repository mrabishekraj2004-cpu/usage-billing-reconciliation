# Phase 8 — Platform API, SDK, webhook, and ERP export verification

**Status:** Complete for the local synthetic implementation.  
**Tested revision:** `2f635d8fea39d59ead3968144e057044d37383fe` on `step5-verification` (PR #1).  
**Default branch:** `main` was not changed.  
**Verification date:** 2026-11-28.

## Outcome

The `/v1` API now includes account-scoped keyset pagination for asynchronous jobs. Existing job creation continues to require idempotency keys; stale reviewer decisions still require a fresh proposal hash and a second click. A small synchronous Python client wraps those APIs without implicit retries. A CSV adapter exports only balanced posted journals and filters the transaction and postings by account.

Approval and rejection transitions enqueue versioned webhook events in the same transaction as their approval records; approved events are queued with the balanced journal. A background worker delivers queued events only when a signing secret and hostname allowlist are present. It signs canonical JSON with an account-derived HMAC key, pins a DNS-resolved public address, checks TLS for the configured hostname, and does not follow redirects. Delivery rows are tenant-scoped, immutable in payload, idempotent by account/subscription/event, and have bounded retries/dead-letter states. Tests use a mock sender; no external webhook or ERP endpoint was contacted.

## Files changed

- `billing/pipeline_routes.py` — `GET /v1/jobs` with opaque cursor pagination and account filtering.
- `sdks/python/usage_billing/client.py`, `sdks/python/usage_billing/__init__.py` — explicit bearer-token client for job APIs and reviewer decisions.
- `billing/erp.py`, `billing/routes.py` — deterministic, balanced journal CSV export route.
- `migrations/008_signed_webhooks.sql` — tenant-scoped subscriptions and delivery jobs, immutable payload/identity guards, attempt/status constraints.
- `billing/webhooks.py`, `billing/workflow_routes.py`, `billing/contracts.py` — strict subscriptions, exact HTTPS allowlisting, canonical HMAC signing, safe transport, and account-admin controls.
- `billing/config.py`, `scripts/worker.py` — server-only webhook configuration and opt-in durable dispatch.
- `tests/test_backend.py`, `tests/test_sdk.py`, `tests/test_webhooks.py` — pagination, ERP export, idempotency, subscription scope, event delivery, signature, and target validation.
- `README.md`, `docs/ARCHITECTURE.md`, `docs/EXECUTION_PLAN.md` — updated setup, API, and phase status.

## Architecture decisions

- The job cursor is opaque but not an authorization token; each page query still filters by the authenticated account. It orders by `created_at` and `job_id` so equal timestamps page deterministically.
- SDK methods accept idempotency keys from the caller and never automatically retry a decision or stale-hash response.
- The signing secret is read from runtime configuration, never stored in PostgreSQL. The delivery payload and its digest are immutable; status, attempt count, response code, and next retry time are workflow state.
- The destination must use HTTPS and an exact host in `WEBHOOK_ALLOWED_HOSTS`. DNS results must be public; the sender pins an address and retains hostname TLS verification. Redirects are not followed.
- Webhook delivery is at-least-once. The receiver must deduplicate the stable event ID/Idempotency-Key before applying any downstream effect.
- The ERP boundary exports the posted journal as CSV only. No external ERP API, credentials, or environment were available or contacted.

## Migration

Migration `008_signed_webhooks.sql` follows migrations 001–007. It adds account-owned subscription and delivery tables, event allowlists, stable event deduplication, immutable payload/identity constraints, bounded attempts, and retry/lease state. The strict workflow applies it to both the API demo database and isolated PostgreSQL test database, including the legacy migration regression. No deployed database or provider resource was modified.

## Verification commands and results

The [strict backend workflow](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46129345860) ran on this revision:

- `node --test tests/test_browser_auth.mjs`
- `python -m scripts.migrate` against demo and isolated test databases.
- `python -m scripts.seed` and `python -m scripts.demo`, followed by HTTP/PostgreSQL assertions.
- `python -m pytest -q -rs`; strict CI rejects any skipped tests.

**Result:** 81 passed, 0 failed, 0 skipped; one warning.

The [browser workflow](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46129345849) also passed on the same revision. The importer decision returned `403` with no state change; the stale proposal returned `409` with no decision or adjustment; the explicit second click submitted the refreshed hash and created exactly one `-625`-cent adjustment while leaving the issued invoice unchanged.

## Remaining risks

- The Python SDK is synchronous and does not include generated OpenAPI types or a JavaScript package.
- Pagination currently covers asynchronous jobs; large rule, approval, and audit histories need their own cursor endpoints.
- Only approval and rejection webhook event types are emitted. Delivery is opt-in and unverified against a real receiver; configured receiver behavior and secret rotation need hosted verification.
- Receiver-side idempotency is required because network delivery is at-least-once.
- The ERP adapter produces CSV but does not post to a provider or handle provider-specific acknowledgements.
- Hosted Auth0, Neon, webhook secrets, and hostname allowlists remain unconfigured. CI does not send external requests.
- No production infrastructure or deployment was changed.

## Next phase

Phase 9: structured logs, OpenTelemetry traces, metrics, SLO definitions, dashboards, alerts, and failure-recovery runbooks.