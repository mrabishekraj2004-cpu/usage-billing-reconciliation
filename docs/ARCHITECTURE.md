# Usage Billing Reconciliation — Architecture and implementation status

## Current implementation and boundaries

This document began as a Step 1 design blueprint. The repository now contains an implemented synthetic-data demo: one FastAPI application, a dependency-free HTML/CSS/JavaScript dashboard, PostgreSQL migrations, seed and demo scripts, and CI workflows. The UI is not a TypeScript/Vite application.

The proposed `step5-verification` branch contains the OIDC and account-isolation changes under review in [PR #1](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/pull/1). The default `main` branch remains the earlier baseline until that PR is merged. On the proposal branch, hosted authentication defaults to OIDC and fails closed when provider settings are missing; synthetic bearer tokens are accepted only in explicit local/test modes. API reads and writes are scoped to the account claim. Migration `002_account_owned_pricing.sql` makes pricing account-owned and refuses ambiguous legacy backfills.

The implemented billing slice supports versioned pricing model v1 for unit, tiered, volume, allowance, package, and commitment rates, with discounts, integer-minor-unit credits, and prorated period fees. Rates and quantities use Decimal; binary floating-point inputs are rejected. Charges round once with ROUND_HALF_UP at the explicit currency minor-unit exponent. Pricing is selected by event occurrence time and half-open effective intervals. Migration `003_versioned_pricing.sql` adds immutable pricing model/version/terms fields while legacy rows default to unit model v1. Migration `004_bitemporal_reconciliation.sql` records system time for accounts, events, prices, and invoice lines; supports immutable price supersession; and stores immutable account-scoped reconciliation snapshots for `as_known_at` requests. The system preserves issued invoice rows, records approved corrections separately, and requires reviewers to reconfirm stale proposal hashes. Migration 005 adds immutable balanced double-entry journals, tenant-scoped accounting periods, close events, and full reversal transactions. Migration 006 adds a PostgreSQL-backed asynchronous import/reconciliation queue with transactional outbox, inbox deduplication, worker leases, import checkpoints, bounded retries, and dead-letter records. Migration 007 adds per-account versioned `WRONG_RATE` rules and approval policies, proposal maker identity, multi-reviewer approval tasks, an API inbox, and audited escalation. The Python SDK, tenant-scoped job pagination, signed approval/rejection webhook delivery, and deterministic journal CSV export are implemented in Phase 8. Direct ERP posting and hosted identity/database verification remain future work. Auth0 and Neon are not configured in the hosted Vercel project, so hosted sign-in and database-backed billing have not been verified.

The sections below describe the implemented data model and the design contract. The [12-phase execution plan](EXECUTION_PLAN.md) distinguishes verified behavior from later-phase targets. This repository is a demonstration, not a production accounting platform.

## Phase 5 journal and accounting periods

Migration `005_double_entry_journal.sql` adds a tenant-scoped chart of accounts, UTC calendar-month accounting periods, immutable period-close events, ledger transaction headers, and immutable posting lines. Reviewer approval writes its decision, approved adjustment, audit row, and balanced journal in one database transaction. Deferred PostgreSQL constraints require each committed journal to have at least two lines and positive, equal debit and credit totals.

A unique economic-effect key binds a journal to one adjustment. A reversal is a new transaction with original account codes and debit/credit sides swapped; the original journal remains unchanged. Reversal keys and the original-transaction relationship prevent duplicate reversals. Approval and reversal require an open period; closing is a one-way transition. Migration 005 backfills existing approved adjustments as balanced journals and leaves historical periods open for review.

Verified coverage includes balanced posting, closed-period denial without approval or ledger mutation, full and idempotent reversal, rejection of unbalanced journals, immutable posted rows, and tenant-scoped ledger reads. See [Phase 5 verification](PHASE5_LEDGER_REVIEW.md). This is a demo ledger: it does not post to an ERP or provide a complete accounting chart.

## Phase 6 asynchronous pipeline

Migration `006_async_pipeline.sql` adds account-scoped job, outbox, inbox, and dead-letter tables. The API inserts a job and its first ready event in one transaction; the `Idempotency-Key` is unique per account and a payload mismatch returns `409`. Import jobs are limited to 100 records and checkpoint progress after each record. Reconciliation jobs reuse the existing authoritative reconciliation service.

The worker claims ready events using PostgreSQL `FOR UPDATE SKIP LOCKED` and a five-minute lease. Inbox rows deduplicate event delivery. A crashed worker can reclaim an expired lease; source imports are safe to replay through existing natural-key and digest checks. Transient failures get at most five attempts with exponential backoff capped at 60 seconds; non-retryable request errors and exhausted attempts are recorded as dead letters. Job status reads filter by both job ID and the authenticated account.

Verified tests cover idempotent job creation, mismatched-key rejection, import checkpoint completion, account-isolated job reads, asynchronous reconciliation totals, replay without duplicate financial adjustments, and retry exhaustion without persisting exception text. The queue is PostgreSQL-backed and does not require a managed broker. It has no priority/fairness policy, administrative retry UI, or retention policy yet; multi-worker concurrency and capacity are deferred to Phase 10.

## Phase 7 versioned rules and approval workflow

Migration `007_versioned_rules_approvals.sql` records immutable account-scoped reconciliation-rule and approval-policy versions. A finding stores the rule version and digest used to classify it. Rule lookup filters by both the event's occurrence time and the requested `as_known_at` cutoff. New accounts receive a historical default rule with a current recorded time, so past reports do not claim a rule was known before account creation.

A proposal captures its account, maker, rule version, and digest. Approval tasks snapshot the policy version, value threshold, required reviewer count, and escalation deadline. A maker cannot review their own proposal; a reviewer can cast one vote; large adjustments require two distinct approvals by default, while lower-value proposals keep the one-reviewer flow. Only the final required approval creates the adjustment and balanced journal, in the same transaction as the terminal decision. Rule and policy administration is limited to the account's `billing_admin` role. The reviewer inbox filters on account ID. Cross-account finding lookups return a concealed `404`.

The worker changes overdue tasks from pending to escalated and appends an audit entry once. Escalation does not send email or external notifications. The current rule framework implements only `WRONG_RATE`, and approval policy currency must match the account's configured currency. The dashboard has no dedicated multi-step approval inbox; the inbox is currently an API. High-value multi-reviewer enforcement and escalation are covered by PostgreSQL tests.

See [Phase 7 verification](PHASE7_WORKFLOW_REVIEW.md) for the exact tested revision and CI runs.
## Phase 8 platform APIs, webhooks, and ERP export

The existing `/v1` API retains explicit idempotency keys on import/reconciliation jobs and reviewer decisions, and proposal-hash optimistic concurrency returns `409` until a person reconfirms the refreshed hash. Phase 8 adds `GET /v1/jobs` with account-scoped keyset pagination (default 50, maximum 100) using an opaque cursor over `created_at,job_id`. Every page query includes the authenticated `account_id`.

The `sdks/python/usage_billing` client wraps import jobs, reconciliation jobs, job reads, paginated job lists, and reviewer decisions. It requires caller-supplied idempotency keys, exposes API error status/payload, and does not retry decisions or stale hashes automatically.

Migration `008_signed_webhooks.sql` stores account-scoped subscriptions and delivery jobs. Approval and rejection enqueue versioned events inside the same PostgreSQL transaction as the decision and, for approval, the journal. The server derives each account signing key from a server-only HMAC master secret; no signing key is stored in the database. Destinations require HTTPS and an exact configured hostname. The sender resolves and pins a public address, verifies TLS against the hostname, and does not follow redirects. Retries are bounded and delivery status is durable. Receivers should deduplicate using the signed event ID / `Idempotency-Key`.

The feature is opt-in. CI uses a mock sender and never makes a webhook request. Hosted delivery remains disabled until a server-only `WEBHOOK_SIGNING_SECRET` and `WEBHOOK_ALLOWED_HOSTS` are configured. Secret rotation currently supports one active key ID at a time.

The CSV ERP adapter exports only balanced, posted, tenant-scoped journal rows. It formats the journal for downstream ingestion but does not connect to or post into an ERP. See [Phase 8 verification](PHASE8_PLATFORM_API_REVIEW.md).
## Phase 9 observability and reliability

The ASGI middleware in billing/observability.py records a generated request ID, OpenTelemetry trace ID when sampled, HTTP method, registered route template, status class, and duration. Its JSON formatter emits an allowlisted field set; it does not log request bodies, query strings, bearer tokens, account IDs, database URLs, or exception messages. Trace context accepts W3C traceparent/tracestate only; baggage is not copied into spans.

The /metrics endpoint exposes in-process Prometheus request counters and latency buckets with bounded route, method, and status-class labels. The endpoint is public in local/test mode when no token is configured. In hosted Vercel runtimes it is hidden unless OBSERVABILITY_METRICS_TOKEN is configured, and any configured token is checked with constant-time comparison. /health/live is a process probe; /health/ready checks PostgreSQL and returns only a sanitized status.

OpenTelemetry spans are emitted through the SDK only when an OTLP trace endpoint is explicitly configured. Non-local endpoints require HTTPS and URLs cannot contain credentials, query strings, or fragments. CI does not configure an exporter or contact a collector. The Prometheus alert rules and Grafana dashboard in ops/ are artifacts, not deployed services. The initial 99.5% monthly availability and 500 ms p95 targets are objectives, not measured SLOs. Metrics remain process-local, so production aggregation, retention, alert routing, and multi-instance visibility still require a secured collector or monitoring backend.

See [Phase 9 verification](PHASE9_OBSERVABILITY_REVIEW.md) and the [observability and recovery runbook](runbooks/observability-and-recovery.md).

## Phase 10 verification

The existing PostgreSQL suite covers account isolation, importer/reviewer authorization, concurrent approval, migration regressions, replay, idempotency, and ledger balance. Phase 10 adds Hypothesis properties for Decimal unit rounding, nonnegative monotonic charges, discount/credit bounds, and fail-closed fuzzing of nested pricing terms. A two-worker race claims one import job once, leaving one source event, one completed inbox record, and one attempt.

The strict CI also performs a read-only loopback-only load smoke against GET /v1/jobs. The Phase 10 run made 40 requests at concurrency 8: 40 returned 200, p50 was 11.65 ms, p95 was 33.79 ms, and max was 35.43 ms on that GitHub runner. This is a small CI smoke measurement, not a capacity benchmark or production SLO result. See [Phase 10 verification](PHASE10_VERIFICATION.md).

## Boundaries and flow

```mermaid
flowchart TD
  S["Synthetic source files"] --> I["Ingestion"]
  I --> D[("PostgreSQL ledger")]
  P["Pricing resolver"] --> R["Reconciler"]
  D --> P
  D --> R
  R --> D
  D --> E["Evidence service"]
  D --> V["Review API"]
  E --> V
  V --> A["Approval service"]
  A --> D
  V --> UI["HTML/CSS/JavaScript dashboard"]
  E --> AI["AI investigator"]
  AI --> V
```

Ingestion validates and stores immutable source records and import receipts. Pricing resolves exactly one version using occurrence time. Reconciliation deterministically computes line totals and findings; evidence reports source links and provenance strength. Review creates or reads a proposal without changing the invoice. Approval authenticates the reviewer and atomically records a decision, an adjustment, and audit evidence. The audit ledger records imports, reconciliation, proposal creation, and decisions with actor, time, action, subject, and payload digest. The AI investigator reads evidence and suggests explanations only.

## Exact synthetic fixture

All timestamps are ISO 8601 UTC; intervals are `[effective_from, effective_to)`. Source `demo`, issuer `demo_issuer`, account `acct_demo`, plan `standard`, meter `api_call`, currency `USD`. Invoice `inv_jul_001` was issued/exported at `2026-07-02T09:00:00Z` and remains immutable.

| Record | ID | Occurred / effective | Arrived / effective end | Quantity | Unit rate | Billed | Expected | Signed difference |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| Retired rate | `rate_old` | `2026-01-01T00:00:00Z` | `2026-07-01T00:00:00Z` | — | USD 0.020000 | — | — | — |
| Current rate | `rate_new` | `2026-07-01T00:00:00Z` | open | — | USD 0.015000 | — | — | — |
| Late event → issued line `line_wrong` | `evt_late` | `2026-07-01T00:05:00Z` | `2026-07-03T12:00:00Z` | 1,250 | — | USD 25.00 | USD 18.75 | USD -6.25 |
| Control event → issued line `line_correct` | `evt_control` | `2026-07-01T01:00:00Z` | `2026-07-01T01:05:00Z` | 1,000 | — | USD 15.00 | USD 15.00 | USD 0.00 |

`line_wrong` and `line_correct` each reference their event's source and external event ID; their external line IDs equal the shown IDs. The wrong line may carry `export_rate_id=rate_old` in the primary fixture, which confirms application of the retired rate. A second fixture variant omits that field to test inference. `line_correct` carries `export_rate_id=rate_new`. The issued invoice total is USD 40.00; the correction preview is one credit of USD -6.25, yielding a *net after adjustment* of USD 33.75 while the issued total stays USD 40.00. The wrong line yields `f_wrong` (`WRONG_RATE`), proposal `p_wrong`, and approved adjustment `adj_wrong`; the control produces no finding or proposal.

Independent arithmetic: `1250 × 0.020000 = 25.000000 → 2500 cents`; `1250 × 0.015000 = 18.750000 → 1875 cents`; `1875 - 2500 = -625 cents`. `1000 × 0.015000 = 15.000000 → 1500 cents`. The occurrence times are both at or after the new rate's inclusive start; the late arrival occurs after invoice issue and cannot change rate selection.

## Model and integrity rules

All primary keys below are opaque text IDs in the fixture and UUID-compatible opaque identifiers in production. Foreign keys are mandatory where indicated. Timestamps use `timestamptz` in UTC; money is integer minor units (`BIGINT`) with a currency code, and rates/quantities are `NUMERIC(20,6)`. No binary floating point. Model v1 calculates each line with Decimal and rounds once using an explicit supported-currency minor-unit exponent. Unknown currency codes fail closed. Never round a unit rate or intermediate product.

| Entity | Key and relationships | Required fields and replay constraints |
| --- | --- | --- |
| `accounts` | `account_id` PK | `plan_id`, `currency`, `recorded_at`; immutable fixture identity. |
| `usage_events` | `event_pk` PK, `account_id` FK; `UNIQUE(account_id, source, external_event_id)` | `meter`, `occurred_at`, `arrived_at`, `recorded_at`, `quantity > 0`, canonical `payload_digest`; immutable after acceptance. |
| `pricing_versions` | `rate_id` PK, `account_id` FK | `meter`, `currency`, half-open `effective_from`/`effective_to`, `recorded_at`, optional `supersedes_rate_id`, `unit_rate >= 0`, `pricing_model`, `model_version`, `pricing_terms JSONB`, `payload_digest`; immutable and account-owned. Root-rate intervals have GiST exclusion; corrections append a superseding row. The importer serializes overlap checks and rejects unresolved active overlap; shared `plan_id` metadata never selects rates. |
| `issued_invoice_lines` | `line_pk` PK, `account_id` FK; `UNIQUE(account_id,issuer,invoice_id,external_line_id)` | `event_source`, `external_event_id`, `meter`, `quantity`, `currency`, `billed_minor`, `issued_at`, `recorded_at`, optional `export_rate_id`, `payload_digest`; immutable, including billed amount. An issuer invoice may contain lines for several accounts; reads and reconciliation return only the authenticated account's projection. Event link can resolve after import. |
| `import_receipts` | `receipt_id` PK | source key, digest, disposition (`accepted`, `duplicate`, `conflict`), time, diagnostic; records every submission including conflicts. |
| `reconciliation_results` | `line_pk` PK/FK | `status` (`matched`, `wrong_rate`, `blocked_missing_event`, `blocked_missing_rate`, `blocked_ambiguous_rate`, `blocked_mismatch`), expected cents/rate when available, deterministic input digest. Upsert only when source snapshot changes. |
| `reconciliation_runs` | `run_id` PK, `account_id` FK | Immutable `as_known_at` snapshot header with invoice identity, input digest, totals, and idempotent unique key. |
| `reconciliation_run_lines` | `(run_id,line_pk)` PK; composite tenant-scoped FKs to run, invoice line, and selected price | Immutable per-line status, selected rate, issued/expected/difference minor units, and source digest. |
| `findings` | `finding_id` PK, `line_pk` FK; `UNIQUE(line_pk,rule_code)` | `rule_code=WRONG_RATE`, linked `event_pk`, `rate_id`, billed/expected/difference cents, `evidence_digest`, `created_at`; stable identity for a line and rule; no finding for correct or blocked lines. Fixture ID `f_wrong`. |
| `adjustment_proposals` | `proposal_id` PK, `finding_id` FK; `UNIQUE(correction_key)` | `correction_scope`, signed amount, currency, billed/expected snapshot, immutable `proposal_hash`, status (`proposed`, `approved`, `rejected`); fixture `p_wrong`. |
| `approval_records` | `decision_id` PK, `proposal_id` FK `UNIQUE` | `decision` (`approved`/`rejected`), reviewer principal, decision time, request key, proposal hash; `UNIQUE(request_key)`. No second decision for one proposal. |
| `approved_adjustments` | `adjustment_id` PK, `proposal_id` FK `UNIQUE`, `decision_id` FK `UNIQUE` | `correction_scope UNIQUE`, signed cents, currency, created time; immutable; fixture `adj_wrong`. Only an approved decision creates one. |
| `audit_entries` | `audit_id` PK | append-only actor, action, subject, timestamp, source/decision digest, correlation ID; decision transaction includes its audit entry. |

A historical reconciliation may include an aware UTC `as_known_at` cutoff. Migration 004's `recorded_at` columns distinguish system knowledge time from event occurrence, price effective time, and invoice issue time. Price corrections append a new immutable row with `supersedes_rate_id`; a prior rate remains selectable before the correction was recorded. The API stores one immutable run and its line results keyed by tenant, invoice, cutoff, and source digest. Historical reads do not update the live `reconciliation_results` view. Existing rows receive the migration transaction time as their retained-history baseline; the repository cannot reconstruct system history from before migration 004.

The pricing exclusion requires `btree_gist` for equality fields. Deny updates/deletes of accepted source records and approved ledger entries at the service layer and via database privileges/trigger policy in implementation. On an exact duplicate external key and equal canonical digest, return `duplicate` and keep the original row; on a different digest, return `conflict`, retain both receipt and original row, and exclude the conflicting payload. A conflicting invoice or rate key follows the same rule; an overlapping but differently keyed rate is rejected. Canonical digest includes normalized field names, UTC timestamps, decimal scale, currency, and source identity, but excludes arrival/processing metadata when it is transport metadata; `arrived_at` is fixed on first acceptance. Conflicts are based on billing content, including `occurred_at`, quantity, and event dimensions. Do not silently pick a winner.

An issued line without its event is `blocked_missing_event`; import order is irrelevant once all accepted records exist. A late event is valid even if `arrived_at > issued_at`. The resolver uses `usage_events.occurred_at`, never arrival, invoice issue, or processing time. At the exact effective boundary, the new version wins and the retired version ends. Zero matches yields `blocked_missing_rate`; more than one yields `blocked_ambiguous_rate` and an operator diagnostic, even though the exclusion constraint should prevent it. Quantity, meter, account, or currency mismatch between event and line yields `blocked_mismatch`; no price finding or automatic proposal. A rerun after missing data arrives replaces the blocked result. Equivalent accepted inputs produce the same line result, finding scope, rates, cents, and proposal key regardless of arrival order or repeat submissions. Processing timestamps and receipt counts can differ and are not part of economic equality.

Define `difference_minor = expected_minor - billed_minor`: a negative number means overcharge and a credit; positive means undercharge and a debit. The proposed adjustment equals that signed difference. A finding is identified by `(line_pk, WRONG_RATE)` and retains a stable `finding_id`; evidence updates only with an explicit new catalog revision workflow outside this MVP. The correction scope is `(line_pk, WRONG_RATE)`. The economic correction key is SHA-256 of a canonical encoding of `(correction_scope, currency, billed_minor, expected_minor)`; two drafts with the same key are one proposal even if explanatory prose or rate provenance differs. Only one approved adjustment may exist per correction scope, so a changed expected charge cannot quietly approve a second correction. Such a case needs an explicit future reversal/revision workflow.

## Evidence and review

Evidence includes the immutable invoice export row and digest, linked event and digest with occurrence/arrival timestamps, account/plan/meter, both rate intervals and digests, resolver decision, arithmetic and rounding trace, and any export rate reference. `export_rate_id=rate_old` plus a matching retired-rate calculation confirms that the export identifies the retired version. Without a rate reference or comparable pricing provenance, USD 25.00 matching `1250 × 0.020000` supports only **“consistent with retired rate”**; it does not prove which rate the invoice engine selected. The deterministic discrepancy and correction remain valid if the accepted rate catalog is authoritative. Label missing provenance and other possible causes plainly in the UI/API.

The AI investigator interface accepts a finding ID and an evidence digest, reads only the evidence service response, and returns ranked hypotheses `{cause, confidence, supporting_evidence_ids, counterevidence_ids, explanation, provenance_label}`. A missing-provenance hypothesis must say “inferred”. Require cited IDs to be members of the supplied evidence bundle; reject invented IDs and strip unsafe text before display. Store a model/version and generated-at timestamp as non-authoritative audit metadata if drafts are retained. AI output cannot change the selected rate, cents, proposal hash, state, or approval; the deterministic resolver and authorized reviewer own those actions. The MVP may use a deterministic stub for this optional explanatory panel so the core demo does not depend on an external model.

## Versioned service contract

JSON decimal values are strings and timestamps are UTC ISO 8601. Money is `{currency,minor:integer}`; no client-side money calculations. Rate imports may include `pricing_model`, `model_version` (currently 1), and model-specific `pricing_terms`; omitted model fields retain legacy unit-rate behavior. All mutations require authenticated actor context, and approval requires `billing_reviewer` authorization for the account. IDs below match the fixture; error objects use `{code,message,details}`. A request with malformed fields returns 422, unauthorized 401, forbidden 403; no partial mutation for a single record.

| Operation | Input | Output / errors |
| --- | --- | --- |
| `POST /v1/imports` | `{kind:account|event|rate|invoice_line, records:[...]}` with source IDs, fields and optional export rate ID; each record processed transactionally | Per-record `{id,disposition:accepted|duplicate|conflict,receipt_id}`; conflict has `reason` and 409-equivalent item status. Invalid record has 422-equivalent item status. A batch may have mixed outcomes. |
| `POST /v1/reconciliations` | `{invoice_id:"inv_jul_001",issuer:"demo_issuer"}` | `{results:[{line_pk,status,selected_rate_id,expected_minor,billed_minor,difference_minor,finding_id?}],totals:{issued_minor:4000,expected_minor:3375,difference_minor:-625}}`; blocked lines make `expected_minor` and aggregate expected/difference `null`, with `blocked_count`. Repeating returns the same economic values. |
| `GET /v1/invoices/{issuer}/{invoice_id}` | Invoice issuer and ID in the path | Account-scoped read model with issued line results, proposal and decision state, separate approved adjustments, issued/expected/difference/net totals, and `approved_adjustment_count`; 404 unknown invoice, 403 out-of-scope account. This Step 4 addition lets the dashboard recover persisted state after reload. |
| `GET /v1/findings/{finding_id}` | `f_wrong` | Finding, line/event/rate IDs, signed cents, evidence digest and provenance label; 404 unknown. `GET /v1/findings/{id}/evidence` returns cited source rows, digests, math trace, and provenance strength. |
| `POST /v1/findings/{id}/proposals` | `{expected_evidence_digest}` | `{proposal_id:"p_wrong",correction_key,proposal_hash,status:"proposed",amount_minor:-625,currency:"USD",issued_minor:4000,net_after_adjustment_minor:3375}`; repeated call returns existing proposal. 409 stale evidence, 422 blocked/zero finding. |
| `POST /v1/proposals/{id}/decisions` | `{decision:"approve"|"reject",request_key,expected_proposal_hash}` | Approval: `{status:"approved",decision_id,adjustment_id:"adj_wrong",amount_minor:-625}`; rejection: `{status:"rejected",decision_id,adjustment_id:null}`. Same approved proposal, including a retry with a new request key, returns the existing approved result without a new decision/adjustment. 409 stale hash, opposite terminal decision, reused request key on another proposal, or correction scope already approved by a different proposal. |
| `POST /v1/findings/{id}/investigations` | `{evidence_digest}` | Ranked cited draft and provenance label; 409 stale evidence, 503 optional investigator unavailable. No economic mutation. |

`proposed → approved` and `proposed → rejected` are the only decision transitions. Terminal states cannot change. Authenticate even on replay; a retry of the same terminal decision reads the committed result. Approval locks the proposal row (`SELECT ... FOR UPDATE`), verifies its hash and proposed status, inserts the decision and adjustment, updates proposal status, and appends audit in one database transaction. The unique proposal, request key, decision-per-proposal, and adjustment-per-scope constraints are the final race guards. On a uniqueness conflict, roll back and read the winning transaction: return it only if it is the same proposal and decision; otherwise 409. Do not send external financial effects in this transaction; the approved adjustment ledger is the demo's final record.

```mermaid
sequenceDiagram
  participant C as Dashboard
  participant I as Ingestion
  participant R as Reconciler
  participant P as Pricing resolver
  participant D as PostgreSQL ledger
  participant V as Review API
  participant A as Approval service
  C->>I: Import rates, invoice lines, events
  I->>D: Insert immutable records and receipts
  C->>R: Reconcile inv_jul_001
  R->>P: Resolve evt_late at occurred_at
  P->>D: Read rate_new interval
  D-->>P: USD 0.015000
  P-->>R: rate_new
  R->>D: Upsert f_wrong and line results
  R-->>C: 2500 billed, 1875 expected, -625
  C->>V: Preview f_wrong
  V->>D: Get or create p_wrong
  V-->>C: Credit -625, invoice unchanged
  C->>A: Approve p_wrong with request key
  A->>D: Lock, insert decision and adj_wrong, audit, commit
  A-->>C: Approved adj_wrong
  C->>I: Replay same inputs
  I->>D: Record duplicate receipts only
  C->>R: Reconcile inv_jul_001 again
  R-->>C: Same finding and totals
  C->>A: Repeat approval
  A->>D: Read committed approval
  A-->>C: Same adj_wrong; count = 1
```

### Current scope limits and later phases

One event maps to one invoice line in this MVP; split usage, credits already present on invoices, and taxes need separate rules. The invoice's `export_rate_id` is optional, so the unprovenanced variant intentionally uses inference wording. Approval creates a local adjustment ledger entry, not an ERP posting. Tiered, volume, allowance, package, commitment, discount, credit, proration, currency-exponent pricing, bitemporal snapshots, and superseding price corrections are implemented on the review branch. Double-entry journals/reversals, asynchronous workers, enterprise approval thresholds, SDKs, signed webhooks, and ERP adapters remain later-phase work.
