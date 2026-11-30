# Phase 7 — Versioned rules and approval workflow verification

**Status:** Complete for the local synthetic PostgreSQL implementation.  
**Tested revision:** `a6c78c80f2ad38d279a262b2cce48d8e73875763` on `step5-verification` (PR #1).  
**Default branch:** `main` was not changed.  
**Verification date:** 2026-11-28.

## Outcome

Rule and approval-policy versions are scoped to an account and immutable after insertion. Findings retain the version and digest of the rule used to classify them. New proposals record the maker and the rule metadata. The approval task snapshots its policy version and required number of reviewers. A maker cannot approve their own proposal, and duplicate reviewer votes are rejected. The default policy keeps small corrections to one approval and requires two distinct approvals above 100,000 USD cents. The adjustment and balanced journal are created only after the last required approval.

A reviewer inbox and billing-admin endpoints are available in the API. Overdue tasks move to an escalated state and add one audit entry. The worker update and the audit write run in one transaction. Cross-account finding and evidence lookups now return a concealed `404`.

## Files changed

- `migrations/007_versioned_rules_approvals.sql` — account-scoped rule and policy versions, finding/proposal ownership, maker identity, approval sequence/task tables, indexes, foreign keys, and immutable-row guards.
- `billing/workflow.py`, `billing/workflow_routes.py` — version resolution, approval task creation, account-admin APIs, reviewer inbox, and audited escalation.
- `billing/contracts.py` — strict, timezone-aware rule and policy requests.
- `billing/services.py`, `billing/routes.py`, `billing/repositories.py` — rule-based finding classification and account-scoped evidence, proposal, invoice, and decision paths.
- `billing/security.py`, `billing/config.py`, `billing/app.py`, `auth0/billing-claims-action.js` — billing-admin authorization for local/test and configured OIDC claims.
- `scripts/worker.py` — due-approval escalation processing.
- `tests/test_auth.py`, `tests/test_backend.py`, `scripts/step4_browser_checks.py` — admin-role, high-value maker-checker, escalation idempotency, tenant concealment, and distinct browser identities.
- `README.md`, `docs/ARCHITECTURE.md`, `docs/EXECUTION_PLAN.md` — current behavior and phase tracking.

## Architecture decisions

- Rule versions are immutable and selected by event occurrence time plus the historical knowledge cutoff. The default rule for a newly created account is effective from the start of retained history but recorded only when the account is created.
- Proposal authorship and rule inputs are immutable. Proposal status can move through the approval workflow; approval records and posted financial rows are append-only.
- The required reviewer count and policy version are snapshotted when the approval task is created. Later policy edits cannot change an in-flight task.
- Approval is serialized by locking the tenant-scoped proposal and task. The database enforces one vote per reviewer. A second approval is required only when the amount exceeds the policy threshold.
- Escalation updates and its audit event are tenant-scoped and atomic. A test-only cutoff parameter makes the time boundary deterministic without editing an immutable task deadline.

## Migration

Migration `007_versioned_rules_approvals.sql` follows migrations 001–006 and is included in both the API and isolated PostgreSQL test databases. It backfills historical finding ownership, proposal authorship when available, rule digests, approval sequence numbers, and approval tasks. Existing approved decisions and adjustments are retained as terminal workflow state. No deployed database was changed.

## Verification commands and results

The [strict backend workflow](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46127783305) on this revision ran:

- `node --test tests/test_browser_auth.mjs`
- `python -m scripts.migrate` against the demo database and the isolated test database.
- `python -m scripts.seed` and `python -m scripts.demo`, followed by HTTP and PostgreSQL assertions.
- `python -m pytest -q -rs`, with the workflow rejecting any skipped test.

**Result:** 66 passed, 0 failed, 0 skipped; one warning.

The [browser workflow](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46127783252) on the same revision ran `python -u -m scripts.step4_browser_checks` against FastAPI, PostgreSQL, and Chromium:

- Importer approval returned `403 forbidden`; proposal stayed proposed and decision/adjustment counts remained zero.
- The first reviewer click with a stale hash returned `409 stale_proposal`; no decision or adjustment was written and the UI required a second click.
- The second click submitted the refreshed hash, returned `200 approved`, and created exactly one `adj_wrong` adjustment for `-625` cents. The issued invoice remained unchanged.

## Remaining risks

- Only the `WRONG_RATE` rule is implemented; this is not yet a general pluggable rule engine.
- Approval-policy currencies currently must match the account's single configured currency.
- Escalation changes task state and records an audit entry but does not notify a person or external system.
- The approval inbox and rule/policy administration are API endpoints; the dashboard does not yet provide a complete multi-step reviewer/admin experience.
- CI uses synthetic identities and disposable PostgreSQL. Hosted Auth0 and Neon behavior still requires provider configuration and separate verification.
- No production resources or deployments were created or changed.

## Next phase

Phase 8: paginated platform APIs and client SDKs, idempotency and optimistic-concurrency contracts, signed webhook delivery, and an ERP adapter boundary.