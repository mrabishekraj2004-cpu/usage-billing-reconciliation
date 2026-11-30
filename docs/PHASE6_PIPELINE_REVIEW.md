# Phase 6 verification: asynchronous ingestion and reconciliation

**Status:** Complete for source and tests at `67da10b0f60c2177dd6ee2a332a9330d98e29ead` on `step5-verification`, PR #1. The documentation commit is separate and does not change tested application code.

## 1. Outcome

Added authenticated asynchronous import and reconciliation endpoints backed by PostgreSQL jobs and a transactional outbox. Worker claims are tenant-scoped and leased; imports checkpoint after each record. Duplicate idempotency keys return the existing job when the payload matches and return `409` when it differs. Transient failures retry at most five times; terminal failures create dead-letter records.

## 2. Files changed

- `migrations/006_async_pipeline.sql` — tenant-scoped jobs, outbox, inbox, dead letters, content immutability guards, and worker indexes.
- `billing/pipeline.py` — idempotent enqueue, digest verification, and safe job response.
- `billing/pipeline_routes.py` — importer-only asynchronous imports, account-authenticated reconciliation jobs, and account-scoped job reads.
- `billing/app.py` — registers the asynchronous routes.
- `scripts/worker.py` — leased worker, checkpoints, retry scheduling, and `--once` mode.
- `tests/test_backend.py` — job idempotency, import checkpoint, tenant read isolation, reconciliation, replay, retry, and dead-letter tests.

## 3. Architecture decisions

- PostgreSQL is the durable queue; job and initial outbox event commit together.
- Inbox entries track event processing and make repeated delivery identifiable. PostgreSQL `SKIP LOCKED` plus a five-minute lease lets multiple workers claim different events while expired work can be reclaimed.
- Imports checkpoint after each record. If a worker crashes between applying an import and saving its checkpoint, the repeated source write follows the existing natural-key/digest idempotency behavior.
- Reconciliation jobs call the same server-side reconciliation route/service as synchronous API calls; authoritative amounts remain computed by existing Decimal/integer-minor-unit logic.
- Per-account idempotency keys reject payload changes. Job status retrieval filters on both job ID and the authenticated account.
- Retries are bounded to five attempts with exponential delay capped at 60 seconds. Stored/logged failure data is a safe code, not exception text or connection credentials.

## 4. Migration

Added `migrations/006_async_pipeline.sql`. It creates tenant-scoped `pipeline_jobs`, `pipeline_outbox`, `pipeline_inbox`, and `pipeline_dead_letters`, with composite tenant foreign keys, due-work indexes, immutable event/job identity guards, and an immutable terminal-state guard. No data backfill was needed.

## 5. Tests and exact commands executed

Strict PostgreSQL GitHub Actions on source/test revision `67da10b0f60c2177dd6ee2a332a9330d98e29ead` ran:

- `python -m scripts.migrate`
- `DATABASE_URL="$TEST_DATABASE_URL" python -m scripts.migrate`
- `python -m scripts.seed`
- `python -m scripts.demo`
- `python -m pytest -q -rs` — **60 passed, 0 failed, 0 skipped**, one deprecation warning.

The browser workflow ran `python -u -m scripts.step4_browser_checks` against the same revision and disposable PostgreSQL database.

## 6. Observed results and CI evidence

- [Strict PostgreSQL CI run 46124791788](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46124791788) — success; 60 passed, 0 failed, 0 skipped.
- [Browser workflow run 46124791803](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46124791803) — success.
- PostgreSQL integration tests verified import job replay produces one source event, changed payload under the same idempotency key returns 409, account-mismatched job lookup returns 404, queued reconciliation reports issued 4,000 and difference −625 minor units, and transient failures reach a dead-letter after five attempts without storing exception text.
- Browser verification on the same commit confirmed importer decision denial (**403**, no decision/adjustment), stale reviewer click (**409**, no decision/adjustment), then refreshed-hash approval (**200**) with exactly one **−625-cent** adjustment.

## 7. Remaining risks and limits

- The worker is a PostgreSQL poller; it has no external broker, priority/fairness controls, admin retry interface, or retention policy. Multi-worker stress and capacity checks remain in Phase 10.
- Job payloads are retained in PostgreSQL. A production deployment needs an explicit data classification, retention, and deletion policy for job inputs and results.
- Hosted Auth0 and Neon are still unconfigured; hosted sign-in and database-backed billing remain unverified.
- PR #1 is open and unmerged; default branch and hosting resources are unchanged.

## 8. Next phase

Phase 7: versioned reconciliation rules and maker-checker approvals with thresholds, escalation, and append-only decision history.