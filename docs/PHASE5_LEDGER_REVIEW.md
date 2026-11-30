# Phase 5 verification: immutable double-entry journal

**Status:** Complete for application source and tests at `3dda6fc9717574e99ed6e822009546431f075708` on branch `step5-verification` (PR #1). This report is documentation added after that tested revision.

## 1. Outcome

Reviewer approval now commits the approval record, approved adjustment, audit entry, and a balanced journal transaction atomically. Issued invoice rows remain unchanged. Corrections are separate adjustment and ledger records.

## 2. Files changed

- `billing/ledger.py` — period selection/locking, adjustment posting, and reversal posting.
- `billing/contracts.py` — period-close and reversal request contracts.
- `billing/routes.py` — atomic journal posting on approval, reviewer period close/reversal routes, and account-scoped ledger reads.
- `migrations/005_double_entry_journal.sql` — tenant-safe journal schema, period controls, immutability and balance constraints, and historical adjustment backfill.
- `tests/test_backend.py` — balance, closed-period, reversal, immutability, tenant-read, and authorization regressions.

## 3. Architecture decisions

- The adjustment projection remains separate from the immutable issued invoice.
- Journal values are integer minor units. A deferred database constraint verifies each committed journal has at least two lines, positive debit total, and equal debit and credit totals.
- Stable unique keys bind a journal to its adjustment; a reversal is a new transaction that swaps every original debit and credit line.
- Accounting periods are tenant-scoped UTC calendar months. Closing is one-way and recorded as an immutable event. Approval and reversal require an open period.
- A reversal is idempotent for an original transaction; the original postings are never edited.

## 4. Migration

Added `migrations/005_double_entry_journal.sql`. It adds account ownership to approved-adjustment projections, creates the chart of accounts, accounting periods and close events, journal headers and postings, backfills existing approved adjustments, then installs deferred balance and immutability constraints. Existing periods are left open for review.

## 5. Tests and exact commands executed

The strict PostgreSQL workflow ran on source/test commit `3dda6fc9717574e99ed6e822009546431f075708`:

- `python -m scripts.migrate`
- `DATABASE_URL="$TEST_DATABASE_URL" python -m scripts.migrate`
- `python -m scripts.seed`
- `python -m scripts.demo`
- `python -m pytest -q -rs` — **57 passed, 0 failed, 0 skipped** (one Starlette/httpx deprecation warning).

The browser workflow used its disposable PostgreSQL database and verified the dashboard/API on the same commit.

## 6. Observed results and CI evidence

- [Strict PostgreSQL CI run 46123110208](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46123110208) — success; 57 passed, 0 failed, 0 skipped.
- [Live browser run 46123110200](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46123110200) — success on the same source/test commit.
- Browser log: importer approval returned **403** with 0 decisions and 0 adjustments. A stale reviewer click returned **409** with 0 decisions and 0 adjustments; the refreshed proposal hash was displayed and required a second click. The second click returned **200**, recorded one decision, and created exactly one **−625-cent** adjustment.
- The canonical fixture still has an issued invoice total of **4,000 cents** and net amount of **3,375 cents** after that adjustment.

## 7. Remaining risks and limits

- Closing a period is irreversible through the current API. There is no reopen workflow or close-period reconciliation report.
- The demo chart of accounts is intentionally small, and there is no ERP export/posting adapter.
- Historical approved adjustments are backfilled into journals; the migration cannot reconstruct pre-migration journal history that never existed.
- Hosted Auth0 and Neon are still unconfigured; hosted sign-in and database-backed billing remain unverified.
- PR #1 is not merged. The default branch and hosting resources were not changed.

## 8. Next phase

Phase 6: durable asynchronous ingestion and reconciliation using tenant-scoped jobs, outbox/inbox records, bounded retries, dead-letter handling, checkpoints, and safe replay.