# Phase 4 — Bitemporal history verification

## 1. Outcome

**Complete** on source commit `591602c6f5f5adaf32447954a71f1d4d8ccc9757` on PR #1, branch `step5-verification`. The default `main` remains `93802b96e691977cf87ba1244c28bfd2880c99e6`.

Migration 004 adds system-recorded timestamps beside the existing event occurrence, price effective, and invoice issue times. Reconciliation accepts an optional aware `as_known_at` cutoff and writes immutable, tenant-scoped run and line snapshots. A late-arriving event or superseding price does not rewrite an earlier snapshot or the live result.

A price correction is a new immutable row that names the superseded rate. Earlier cutoffs still resolve the old row; the current view resolves the latest rate head. Unresolved overlapping active rates fail closed, with transaction-scoped serialization around the importer overlap check.

## 2. Files changed

- `billing/contracts.py` — aware, UTC-normalized `as_known_at` request field.
- `billing/domain.py` — optional rate supersession identity and legacy import compatibility.
- `billing/services.py` — historical data filters, superseding-rate resolution, and serialized interval conflict checks.
- `billing/routes.py` — idempotent historical reconciliation snapshots.
- `migrations/004_bitemporal_reconciliation.sql` — system time, tenant-safe history tables, price supersession constraints, and immutability triggers.
- `tests/test_backend.py`, `tests/test_contracts.py` — late-event history, price correction history, current-view preservation, and migration compatibility.
- `README.md`, `docs/ARCHITECTURE.md`, `docs/EXECUTION_PLAN.md` — implementation and evidence status.

## 3. Architecture decisions

- Keep business valid time explicit: events use `occurred_at`; prices use half-open `[effective_from,effective_to)`; invoices use `issued_at`.
- Use `recorded_at` for when an immutable source row became known. Price corrections append a superseding version rather than editing the earlier row.
- Use `as_known_at` to filter both system time and future event occurrence, then persist an immutable snapshot keyed by account, invoice, cutoff, and source digest.
- Enforce tenant ownership with composite foreign keys from snapshot lines to invoice lines and selected prices.
- Keep current reconciliation writes separate. Historical runs never replace live reconciliation results or findings.
- Contract terms remain embedded in immutable, effective-dated pricing versions; Phase 4 did not add a separate contracts table.

## 4. Migrations

Added `migrations/004_bitemporal_reconciliation.sql`. Existing rows receive the migration transaction time as their system-time baseline. The migration adds `recorded_at`, the supersession link, tenant-scoped snapshot tables, and update/delete rejection triggers. The migration regression test now upgrades its isolated legacy schema through migration 004 before exercising the current API.

## 5. Tests and exact CI commands

The backend workflow at the tested revision ran:

```sh
python -m scripts.migrate
DATABASE_URL="$TEST_DATABASE_URL" python -m scripts.migrate
python -m scripts.seed
python -m scripts.demo
python -m pytest -q -rs
```

Result: **55 passed, 0 failed, 0 skipped**. One Starlette/httpx deprecation warning was emitted.

- [Strict PostgreSQL verification run 46121271916](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46121271916)
- [Live browser verification run 46121271915](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46121271915)

The browser workflow verified importer denial `403` with no decision or adjustment mutations; first reviewer click `409` with refreshed hash; second explicit click `200`; exactly one `adj_wrong` adjustment of `-625` minor units; immutable `4000`-minor-unit invoice and `3375`-minor-unit net.

## 6. Remaining risks

- Rows imported before migration 004 receive the migration time as the earliest retained system-time point. Pre-migration “as known then” history is not recoverable.
- Price terms are versioned with pricing rows; there is no independent bitemporal contract entity yet.
- Hosted Auth0 and Neon are still unconfigured. No hosted behavior is claimed.
- The change is under PR review and has not been merged to `main`.

## 7. Next phase

Phase 5: replace the single-record adjustment projection with balanced, immutable double-entry journals; add period controls and full reversals; preserve exactly-once economic effects under concurrent approval and retries.
