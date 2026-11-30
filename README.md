# Usage Billing Reconciliation

## 1. Project title and description

A synthetic billing operations demo for tracing invoice differences to usage events, effective-dated prices, evidence, and reviewer decisions. It preserves issued invoices and records approved corrections as separate adjustments.

The July fixture shows the rule in practice: 1,250 units were priced at the new $0.015 rate when they occurred, but arrived after the invoice was issued. The invoice retains the old $25.00 line and $15.00 control line, so the issued total stays **$40.00**. A separate **−$6.25** adjustment brings the net amount to **$33.75**.

## 2. Live deployment link

[Open the Vercel demo](https://usage-billing-reconciliation-demo.vercel.app/prototype/). The deployment is ready and protected by Vercel team SSO. A Neon project and migrated production/staging schemas are prepared, but the production database credential is not connected to Vercel and Auth0 values are missing. Hosted sign-in and database-backed actions remain unavailable. The page offers a synthetic sample-workspace preview.

## 3. Project overview and objectives

Usage providers can report events after an invoice has already been issued, and pricing can change between event time and arrival time. Replacing the invoice hides the original billed amount and weakens the audit trail.

This project imports account-scoped synthetic data, prices events by occurrence time, compares expected charges with issued lines, exposes the supporting evidence, and lets a reviewer approve or reject a correction. The invoice remains immutable; an approved correction is a separate ledger entry.

The [12-phase execution plan](docs/EXECUTION_PLAN.md) separates verified behavior from future targets. Phases 1–10 have verification records. Phase 11 delivery artifacts and schema preparation are complete; Neon branch protection, hosted credential wiring, GitHub environment protection, backups, and restore verification remain. Phase 12 handoff documents are prepared, with hosted and owner-dependent gates listed in [docs/PHASE12_HANDOFF.md](docs/PHASE12_HANDOFF.md).

## 4. Key features

- Import synthetic accounts, effective-dated rates, usage events, and invoice lines through the API.
- Reconcile invoice lines using event occurrence time and half-open pricing windows.
- Reconstruct historical results with `as_known_at`, immutable snapshots, recorded-time filters, and explicitly superseded price corrections.
- Calculate versioned unit, tiered, volume, allowance, package, and commitment prices, with discounts, credits, and prorated period fees.
- Use Decimal rates and quantities, reject binary floats, and round once to the configured currency minor unit; unknown currencies fail closed.
- Inspect evidence, provenance, calculation traces, and proposal hashes.
- Enforce separate importer and reviewer permissions and account-scoped reads and writes.
- Require a reviewer to reconfirm a proposal after a stale-hash `409`; the client does not approve the refreshed proposal automatically.
- Version `WRONG_RATE` reconciliation rules and approval policies per account; record who created each proposal, require a different reviewer, and require two reviewers above the configured value threshold.
- Provide an account-scoped reviewer inbox, rule and policy administration endpoints, and audited escalation status for overdue approvals.
- Page through asynchronous jobs with account-scoped keyset cursors; use the small Python SDK for import jobs, reconciliation jobs, job reads, and explicit reviewer decisions.
- Queue versioned approval/rejection webhooks with tenant-derived HMAC signatures, exact HTTPS host allowlisting, bounded retries, and an idempotency header.
- Export balanced posted journals through an account-scoped CSV adapter; it does not post to an external ERP.
- Record approved adjustments and audit entries separately from immutable invoices; post each approval as a balanced, append-only double-entry journal with accounting-period controls and full reversals.
- Support idempotent imports, decisions, and replay without duplicating adjustments.
- Queue account-scoped import and reconciliation jobs through a durable PostgreSQL outbox; workers use inbox deduplication, per-record checkpoints, bounded retries, and dead-letter records.
- Keep synthetic bearer tokens restricted to local/test mode; Vercel production and preview runtimes reject those modes and default to OIDC.
- Add privacy-filtered JSON request logs, request IDs, W3C trace propagation, optional OTLP traces, route-template HTTP metrics, and liveness/readiness checks.
- Verify Decimal pricing properties, nested pricing-input rejection, concurrent worker claims, tenant isolation, replay, migrations, and a local-only API load smoke.

## 5. Technology stack

| Layer | Technology |
| --- | --- |
| Frontend | Dependency-free HTML, CSS, and JavaScript |
| API | Python 3.12, FastAPI, asyncpg, OpenTelemetry API/SDK, OTLP HTTP traces (opt-in) |
| Verification | pytest, Hypothesis property/fuzz checks, PostgreSQL integration, Playwright browser checks |
| Database | PostgreSQL with `btree_gist` exclusion constraints and ordered SQL migrations |
| Identity | Auth0 OIDC access tokens, RS256 and JWKS validation |
| Hosting | Vercel; current project uses team SSO |
| Local development | Docker PostgreSQL and Python virtual environment |

Auth0 and Neon are intended provider integrations, but they are not configured in the current hosted deployment.

## 6. System architecture

The dashboard and API are served by the same FastAPI application. The dashed Auth0 and Neon links are intended hosted connections and are not configured in the current deployment.

```mermaid
flowchart TB
  Browser[Dashboard browser] -->|HTTPS pages and /v1 API| Vercel[Vercel FastAPI app]
  GitHub[GitHub source branch] -. source snapshot .-> Vercel
  Browser -->|OIDC sign-in, planned| Auth0[Auth0]
  Vercel -. token verification, planned .-> Auth0
  Vercel -. account-scoped SQL, planned .-> Neon[(Neon PostgreSQL)]
```

## 7. Software design diagrams

### UML domain model

```mermaid
classDiagram
direction TB
class Account {
  +account_id
  +plan_id
  +currency
}
class UsageEvent {
  +event_pk
  +occurred_at
  +arrived_at
  +quantity
}
class PricingVersion {
  +rate_id
  +effective_from
  +effective_to
  +unit_rate
}
class InvoiceLine {
  +line_pk
  +billed_minor
  +issued_at
  +immutable
}
class Finding {
  +finding_id
  +evidence_digest
  +difference_minor
}
Account "1" --> "*" UsageEvent : owns
Account "1" --> "*" PricingVersion : owns
Account "1" --> "*" InvoiceLine : owns
UsageEvent "1" --> "*" InvoiceLine : matched by
InvoiceLine "1" --> "0..1" Finding : may produce
```

### Database relationships

```mermaid
erDiagram
  ACCOUNTS ||--o{ USAGE_EVENTS : owns
  ACCOUNTS ||--o{ PRICING_VERSIONS : owns
  ACCOUNTS ||--o{ ISSUED_INVOICE_LINES : owns
  USAGE_EVENTS ||--o{ ISSUED_INVOICE_LINES : correlates
  ISSUED_INVOICE_LINES ||--|| RECONCILIATION_RESULTS : reconciles
```

```mermaid
erDiagram
  ISSUED_INVOICE_LINES ||--o{ FINDINGS : identifies
  FINDINGS ||--o{ ADJUSTMENT_PROPOSALS : proposes
  ADJUSTMENT_PROPOSALS ||--o| APPROVAL_RECORDS : decided_by
  APPROVAL_RECORDS ||--o| APPROVED_ADJUSTMENTS : records
```

`accounts`, `usage_events`, `pricing_versions`, `issued_invoice_lines`, `approval_records`, `approved_adjustments`, and `audit_entries` have immutability protections in the migrations. Pricing versions are owned by an account, not shared through `plan_id`.

### Infrastructure

```mermaid
flowchart LR
  User[Reviewer or importer] --> Browser[Dashboard]
  Browser --> Vercel[Vercel: FastAPI and static UI]
  GitHub[GitHub repository] -. deployment source .-> Vercel
  Vercel -. OIDC validation, not configured .-> Auth0[Auth0]
  Vercel -. SQL connection, not configured .-> Neon[(Neon PostgreSQL)]
```

## 8. Folder structure

The repository keeps application code, SQL migrations, operational templates, tests, and phase evidence in separate areas.

```text
.
├── .github/workflows/
├── auth0/
├── billing/
│   ├── app.py
│   ├── config.py
│   ├── contracts.py
│   ├── database.py
│   ├── domain.py
│   ├── erp.py
│   ├── errors.py
│   ├── health.py
│   ├── ledger.py
│   ├── observability.py
│   ├── pipeline.py
│   ├── pipeline_routes.py
│   ├── pricing.py
│   ├── repositories.py
│   ├── routes.py
│   ├── security.py
│   ├── services.py
│   ├── webhooks.py
│   ├── workflow.py
│   └── workflow_routes.py
├── docs/
│   ├── ARCHITECTURE.md
│   ├── EXECUTION_PLAN.md
│   ├── PHASE1_SECURITY_REVIEW.md
│   ├── ...
│   ├── PHASE9_OBSERVABILITY_REVIEW.md
│   ├── PHASE10_VERIFICATION.md
│   └── runbooks/
├── fixtures/
├── migrations/
│   ├── 001_initial.sql
│   ├── ...
│   ├── 007_approval_workflow.sql
│   └── 008_signed_webhooks.sql
├── ops/
│   ├── grafana/usage-billing-api.json
│   └── prometheus/alert-rules.yml
├── prototype/
├── scripts/
│   ├── load_check.py
├── sdks/python/usage_billing/
├── tests/
│   ├── test_auth.py
│   ├── test_backend.py
│   ├── test_financial_properties.py
│   ├── test_load_check.py
│   ├── test_observability.py
│   ├── test_pricing.py
│   ├── test_sdk.py
│   └── test_webhooks.py
├── main.py
├── requirements-browser.txt
└── requirements.txt
```

| Location | Purpose |
| --- | --- |
| .github/workflows/ | Strict PostgreSQL and browser verification |
| billing/ | FastAPI API, pricing, ledger, pipeline, approval, webhook, health, and observability code |
| docs/ | Architecture, nine phase reviews, execution plan, setup, walkthrough, and runbooks |
| migrations/ | Ordered PostgreSQL schema changes, from the initial schema through approval and signed webhooks |
| ops/ | Importable Grafana dashboard and Prometheus alert-rule templates |
| prototype/ | HTML, CSS, JavaScript, and browser OIDC client |
| sdks/python/usage_billing/ | Synchronous Python client with explicit idempotency inputs |
| scripts/ | Migration, seed, demo, browser checks, and worker entrypoints |
| tests/ | Pricing, auth, API, PostgreSQL, replay, SDK, webhook, and observability checks |

## 9. Installation and setup

Requirements: Python 3.12, Docker, and PostgreSQL 16+ with `btree_gist`. The commands below use PostgreSQL 18.

```powershell
py -3.12 -m venv .venv
.\\.venv\\Scripts\\python.exe -m pip install -r requirements.txt
docker run --name billing-demo -e POSTGRES_USER=demo -e POSTGRES_PASSWORD=demo -e POSTGRES_DB=billing -p 55432:5432 -d postgres:18
$env:BILLING_AUTH_MODE = 'local'
$env:DATABASE_URL = 'postgresql://demo:demo@127.0.0.1:55432/billing'
.\\.venv\\Scripts\\python.exe -m scripts.migrate
```

Start the API in one terminal:

```powershell
.\\.venv\\Scripts\\python.exe -m uvicorn billing.app:app --host 127.0.0.1 --port 8000
```

In a second terminal, set the same `BILLING_AUTH_MODE` and `DATABASE_URL`, then seed and serve the dashboard:

```powershell
.\\.venv\\Scripts\\python.exe -m scripts.seed
py -3.12 -m http.server 4173 --bind 127.0.0.1
```

Open `http://127.0.0.1:4173/prototype/`. For queued import/reconciliation requests, open another terminal with the same `DATABASE_URL` and `BILLING_AUTH_MODE` and run `python -m scripts.worker`; use `python -m scripts.worker --once` to process at most one ready job. FastAPI's local interactive API docs are at `http://127.0.0.1:8000/docs`.

## 10. Environment variables

Set provider values in the hosting environment or an authorized local shell. Never commit secrets or tokens.

| Variable | Use |
| --- | --- |
| `BILLING_AUTH_MODE` | `oidc` in hosted mode; `local` or `test` only for local/test runs. The current Vercel project sets `oidc`. |
| `PUBLIC_ORIGIN` | Exact HTTPS origin with no path, for example `https://<project>.vercel.app`. |
| `AUTH0_ISSUER` | Exact Auth0 issuer, including its trailing slash. |
| `AUTH0_AUDIENCE` | Auth0 API Identifier. |
| `AUTH0_CLIENT_ID` | Auth0 Single Page Application client ID; public configuration. |
| `DATABASE_URL` | PostgreSQL connection string. Use Neon’s pooled connection string for the hosted app. |
| `DB_POOL_MIN_SIZE` | Optional per-process asyncpg pool minimum; defaults to `1`. |
| `DB_POOL_MAX_SIZE` | Optional per-process asyncpg pool maximum; defaults to `10`. |
| `DB_COMMAND_TIMEOUT_SECONDS` | Optional PostgreSQL command timeout; defaults to `30`. |
| `AUTH0_JWKS_URL` | Optional; defaults to the JWKS endpoint derived from `AUTH0_ISSUER`. |
| `FRONTEND_ORIGINS` | Optional comma-separated CORS allowlist for local/test frontends. |
| `TEST_DATABASE_URL` | Disposable PostgreSQL database used by strict backend tests. |
| `REQUIRE_POSTGRES_TESTS` | Set to `1` in strict CI/local runs so database checks cannot silently skip. |
| `DEMO_IMPORTER_TOKEN`, `DEMO_REVIEWER_TOKEN` | Optional local/test synthetic tokens only. Never configure these in hosted mode. |
| `BILLING_SEED_TOKEN` | Temporary shell-only Auth0 importer token for seeding a hosted demo; do not store it in Vercel. |
| `WEBHOOK_SIGNING_SECRET` | Optional server-only HMAC master key; at least 32 bytes. Never store it in a subscription row or commit it. |
| `WEBHOOK_SIGNING_KEY_ID` | Optional non-secret key label included in signed event headers; defaults to `v1`. |
| `WEBHOOK_ALLOWED_HOSTS` | Exact comma-separated DNS host allowlist for outbound webhook URLs. Hostnames resolving to non-public addresses are rejected at send time. |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | Optional HTTPS OTLP base URL; the app appends `/v1/traces`. HTTP is accepted only for a local/test loopback endpoint. |
| `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` | Optional explicit HTTPS trace endpoint; takes precedence over the generic OTLP endpoint. |
| `OTEL_SERVICE_NAME` | Optional service label on exported spans; defaults to `usage-billing-reconciliation`. |
| `OTEL_TRACE_SAMPLE_RATIO` | Optional sampling fraction from `0` to `1`; defaults to `0.1`. No endpoint means no exporter or outbound telemetry. |
| `OBSERVABILITY_METRICS_TOKEN` | Optional strong bearer token (at least 32 bytes) for `/metrics`; required to expose metrics in hosted Vercel runtimes. Store in a secret manager. |

Hosted variables currently missing from Vercel include `PUBLIC_ORIGIN`, the Auth0 issuer/audience/client ID, and `DATABASE_URL`. `AUTH0_JWKS_URL` is optional. Signed webhook delivery remains disabled until its server-only signing secret and hostname allowlist are configured. `/metrics` stays hidden unless `OBSERVABILITY_METRICS_TOKEN` is set. No secret values are included here.

## 11. API documentation

Money fields use integer minor units (cents); quantities and rates use decimal strings; timestamps use UTC ISO 8601. Protected endpoints require `Authorization: Bearer <access-token>`. Import writes require `billing_importer`; decisions require `billing_reviewer`.

| Method and route | Purpose | Access |
| --- | --- | --- |
| `GET /health/live` | Process liveness probe | Public |
| `GET /health/ready` | PostgreSQL readiness probe with sanitized status | Public |
| `GET /metrics` | Prometheus HTTP request totals and latency buckets | Local/test by default; hosted Vercel requires `OBSERVABILITY_METRICS_TOKEN` |
| `GET /v1/config` | Public auth-mode and frontend/API configuration | Public |
| `GET /v1/session` | Return API-verified role and account | Importer or reviewer |
| `POST /v1/imports` | Import account, rate, event, or invoice-line records | Importer |
| `POST /v1/reconciliations` | Reconcile an invoice for the actor’s account; optional `as_known_at` creates/replays an immutable historical snapshot | Importer or reviewer |
| `GET /v1/invoices/{issuer}/{invoice_id}` | Read lines, proposal state, decisions, adjustments, and totals | Importer or reviewer |
| `GET /v1/findings/{finding_id}` | Read a scoped finding | Importer or reviewer |
| `GET /v1/findings/{finding_id}/evidence` | Read the evidence bundle and digest | Importer or reviewer |
| `POST /v1/findings/{finding_id}/investigations` | Request evidence-cited investigation hypotheses | Importer or reviewer |
| `POST /v1/findings/{finding_id}/proposals` | Create or recover an adjustment proposal | Importer or reviewer |
| `POST /v1/proposals/{proposal_id}/decisions` | Approve or reject a proposal | Reviewer only |

Reconcile the synthetic July invoice:

```sh
curl -X POST "$BASE_URL/v1/reconciliations" \
  -H "Authorization: Bearer $ACCESS_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"issuer":"demo_issuer","invoice_id":"inv_jul_001"}'
```

After reading the finding and evidence digest, preview a proposal:

```sh
curl -X POST "$BASE_URL/v1/findings/f_wrong/proposals" \
  -H "Authorization: Bearer $ACCESS_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"expected_evidence_digest":"<digest-from-evidence>"}'
```

Approve only with the proposal hash currently shown to the reviewer:

```sh
curl -X POST "$BASE_URL/v1/proposals/<proposal-id>/decisions" \
  -H "Authorization: Bearer $REVIEWER_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"decision":"approve","request_key":"<unique-request-id>","expected_proposal_hash":"<current-proposal-hash>"}'
```

Errors use `{code, message, details}`. A stale proposal hash returns `409`; the reviewer must reload and confirm the refreshed proposal in a new request. FastAPI's interactive docs are available at `/docs` when running locally.

### Asynchronous job API

- `POST /v1/jobs/imports` accepts an importer token, an `Idempotency-Key` header, and an import batch of up to 100 records. It returns **202** with a tenant-scoped job ID.
- `POST /v1/jobs/reconciliations` accepts an authenticated account actor, an `Idempotency-Key`, and the invoice request. It returns **202**.
- `GET /v1/jobs/{job_id}` returns status, checkpoint position, result, and safe error code only to an actor in that job's account.
- Start the worker with `python -m scripts.worker`; `python -m scripts.worker --once` processes at most one available outbox event. The worker uses PostgreSQL `SKIP LOCKED` leases, checkpoints imports after each record, retries transient failures up to five times with exponential backoff, and records terminal failures in the dead-letter table. Jobs and outbox messages are created in one transaction.

## Phase verification

Phase 5 source and tests were verified at commit `3dda6fc9717574e99ed6e822009546431f075708` on `step5-verification`: [strict PostgreSQL CI](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46123110208) passed with **57 passed, 0 failed, 0 skipped**; [browser workflow](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46123110200) passed importer denial and stale-proposal reconfirmation. Details are in [docs/PHASE5_LEDGER_REVIEW.md](docs/PHASE5_LEDGER_REVIEW.md).

Phase 6 source and tests were verified at commit `67da10b0f60c2177dd6ee2a332a9330d98e29ead`: [strict PostgreSQL CI](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46124791788) passed with **60 passed, 0 failed, 0 skipped**; [browser workflow](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46124791803) passed. Details are in [docs/PHASE6_PIPELINE_REVIEW.md](docs/PHASE6_PIPELINE_REVIEW.md).

## 12. Testing

| Evidence | Result |
| --- | --- |
| [Strict PostgreSQL CI on Phase 2 source head `4393a89`](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46114876926) | Passed: **42 passed, 0 failed, 0 skipped**; one Starlette/httpx deprecation warning. The run applied migrations to demo and isolated databases, ran the API/database assertions, and completed the full pytest suite. |
| [Browser workflow on Phase 2 source head `4393a89`](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46114876942) | Passed. Importer approval returned `403` with zero decision or adjustment changes. The first reviewer click returned `409` and refreshed the proposal hash; a second explicit click returned `200` and committed exactly one `adj_wrong` adjustment of **−$6.25**. The issued invoice remained **$40.00**, with **$33.75** net after adjustment. |
| [Strict PostgreSQL CI on Phase 3 source commit `5fa3171`](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46118408909) | Passed: **53 passed, 0 failed, 0 skipped**; one Starlette/httpx deprecation warning. Migration 003, the API smoke, pricing tests, pricing migration regression, and the full PostgreSQL suite passed. |
| [Browser workflow on Phase 3 source commit `5fa3171`](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46118408912) | Passed. Importer approval returned `403` without ledger changes. The first reviewer click returned `409`; the UI displayed the refreshed hash and required a second explicit click, which returned `200` and recorded exactly one `adj_wrong` adjustment of **−$6.25**. The invoice stayed **$40.00**, with **$33.75** net. |
| [Strict PostgreSQL CI on Phase 4 source commit `591602c`](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46121271916) | Passed: **55 passed, 0 failed, 0 skipped**; one Starlette/httpx deprecation warning. Migration 004, API/database demo, bitemporal event and rate-correction replay, and the full suite passed. |
| [Browser workflow on Phase 4 source commit `591602c`](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46121271915) | Passed. Importer approval returned `403` with no decisions or adjustments. The first reviewer click returned `409`, refreshed the proposal hash, and required a second click; the refreshed click returned `200` and produced exactly one `adj_wrong` adjustment of **−$6.25**. Invoice total stayed **$40.00**; net was **$33.75**. |
| [Strict PostgreSQL CI on Phase 5 source commit 3dda6fc](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46123110208) | Passed: **57 passed, 0 failed, 0 skipped**. Balanced journals, periods, reversals, and replay checks passed. |
| [Browser workflow on Phase 5 source commit 3dda6fc](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46123110200) | Passed; importer denial, stale-hash reconfirmation, and one-adjustment behavior passed. |
| [Strict PostgreSQL CI on Phase 6 source commit 67da10b](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46124791788) | Passed: **60 passed, 0 failed, 0 skipped**. Queue, outbox/inbox, retry, replay, and checkpoint verification passed. |
| [Browser workflow on Phase 6 source commit 67da10b](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46124791803) | Passed; importer denial and stale-hash second-click verification passed. |
| [Strict PostgreSQL CI on Phase 7 source commit a6c78c8](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46127783305) | Passed: **66 passed, 0 failed, 0 skipped**. Rule, maker-checker, threshold, escalation, and tenant-scope tests passed. |
| [Browser workflow on Phase 7 source commit a6c78c8](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46127783252) | Passed; importer denial and stale-hash reconfirmation behavior passed. |
| [Strict PostgreSQL CI on Phase 8 source commit 2f635d8](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46129345860) | Passed: **81 passed, 0 failed, 0 skipped**. Pagination, SDK, signed webhook mock delivery, ERP CSV, and tenant-scope tests passed. |
| [Browser workflow on Phase 8 source commit 2f635d8](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46129345849) | Passed; importer approval returned 403 with no mutation; stale approval returned 409, then the explicit refreshed-hash click committed one -625-cent adjustment. |
| [Strict PostgreSQL CI on Phase 9 source commit 2a2afeed](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46131343367) | Passed: **88 passed, 0 failed, 0 skipped**; one Starlette/httpx deprecation warning. This revision also verifies metrics-token protection and W3C OpenTelemetry context with an in-memory exporter. |
| [Browser workflow on Phase 9 source commit 2a2afeed](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46131343344) | Passed. Importer approval returned 403 with no mutation; stale approval returned 409 with no mutation; the refreshed-hash second click returned 200 and created exactly one adj_wrong adjustment of -625 cents. |
| [Strict PostgreSQL CI on Phase 10 source commit 013f7f69](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46132421824) | Passed: **99 passed, 0 failed, 0 skipped**; one Starlette/httpx deprecation warning. Includes 250-example Hypothesis properties/fuzzing, concurrent worker claim, migration/replay/tenant/concurrency suite, and the bounded load smoke. |
| [Browser workflow on Phase 10 source commit 013f7f69](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46132421893) | Passed. Importer approval returned 403 with no mutation; stale approval returned 409 with no mutation; the refreshed-hash second click returned 200 and created exactly one adj_wrong adjustment of -625 cents. |

Phase 4 workflows tested source commit `591602c` on PR #1. The PR remains open and `main` is unchanged; these results do not mean the changes are deployed.

To run the strict PostgreSQL suite locally, point `TEST_DATABASE_URL` at a disposable database, set `REQUIRE_POSTGRES_TESTS=1`, set `DATABASE_URL` to that test database for migrations, then run `python -m pytest -q`. Never use a production database for tests.

## 13. Deployment instructions

The current Vercel project serves the FastAPI entrypoint and `/prototype/` dashboard at the live URL above. It is SSO-protected, and Vercel SSO has not been disabled. The deployment is ready but is not a complete hosted integration: Auth0 and Neon are not configured, so OIDC login and database-backed API actions are unavailable.

To complete a hosted setup:

1. Create an Auth0 API using RS256 and a Single Page Application using Authorization Code with PKCE.
2. Configure the callback and logout URL as `https://usage-billing-reconciliation-demo.vercel.app/prototype/`; set the web origin to `https://usage-billing-reconciliation-demo.vercel.app`.
3. Add `auth0/billing-claims-action.js` to the Auth0 Login flow and assign `billing_role` and `billing_account_id` through administrator-managed `app_metadata`.
4. Create an isolated Neon database for synthetic data. Use its pooled string as `DATABASE_URL`; keep its direct connection string for migration administration.
5. Set the required Production variables above, run migrations against the isolated database, seed only the canonical fixture with an importer token, then deploy and verify sign-in and account permissions.

Never place database URLs, access tokens, or Auth0 secrets in source control. See [provider setup](docs/STEP5_PROVIDER_SETUP.md) for the detailed procedure.

## 14. Challenges and solutions

- **Late events and changed rates:** price by event occurrence time, not arrival time. Keep the issued invoice immutable and post the correction separately.
- **Cross-account leakage:** scope API reads/writes to the verified account claim and make pricing rows account-owned. The migration refuses ambiguous legacy pricing backfills.
- **Stale reviewer decisions:** bind approval to a proposal hash and lock the proposal during the transaction. A changed hash returns `409`, requiring a second reviewer action.
- **Duplicate imports or approvals:** use payload digests, idempotency/correction keys, request keys, and database uniqueness constraints to prevent duplicate ledger effects.
- **Hosted credentials:** default the API to OIDC and accept synthetic tokens only in explicit local/test mode.

## 15. Future improvements

- Configure Auth0 and Neon for the Vercel deployment, then verify hosted sign-in, importer/reviewer permissions, cross-account denial, and the full billing walkthrough.
- Connect a secured telemetry collector, import the Grafana dashboard and Prometheus rules, then measure the proposed SLOs against hosted traffic.
- Complete hosted staging, backup/restore, security-scan, and rollback verification after provider setup and explicit deployment approval.
- Capture real desktop and narrow-width screenshots and publish a short demo video.
- Add a license file and clarify redistribution terms.

## 16. Author and license

**Author:** Abishek Akash — [GitHub profile](https://github.com/mrabishekraj2004-cpu).

**License:** No `LICENSE` file is present in this repository yet; reuse and redistribution terms have not been specified.
