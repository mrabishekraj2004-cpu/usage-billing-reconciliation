# Phase 2 verification: modular backend foundation

**Outcome:** Complete on the proposal branch; not merged or deployed.  
**Source revision tested:** [`4393a89`](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/commit/4393a89b2d748e486f63cd37cd7dc79990f0733d)  
**Proposal:** [PR #1](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/pull/1), branch `step5-verification`.  
**Default branch:** `main` remains at `93802b96`; no hosting or production configuration changed.

## 1. Outcome

The FastAPI entrypoint now delegates HTTP operations to a router and separates pure billing-domain helpers, application services, and tenant-aware PostgreSQL query helpers. Request contracts, runtime configuration, shared error responses, authentication, and async connection pooling are in dedicated modules. The migration runner takes a PostgreSQL session-level advisory lock before checking or applying ordered migrations.

The existing billing behavior is preserved: event occurrence time selects the effective price, monetary calculations still use Decimal and integer minor units, imported records and issued invoice lines remain unchanged, and approvals still create separate adjustments.

## 2. Files changed

- `billing/app.py`, `billing/routes.py` — minimal ASGI entrypoint and versioned API routes.
- `billing/domain.py` — canonicalization, effective-rate lookup, IDs, and Decimal-to-minor-unit calculation.
- `billing/services.py` — import and reconciliation operations.
- `billing/repositories.py` — audit writes, finding lookups, and evidence queries.
- `billing/contracts.py`, `billing/config.py`, `billing/errors.py` — strict request envelopes, typed settings, and structured HTTP/validation errors.
- `billing/database.py`, `billing/security.py` — per-event-loop asyncpg pool leases and extracted fail-closed identity/role checks.
- `scripts/migrate.py` — serialize migration checks and DDL with a stable PostgreSQL advisory lock.
- `tests/test_contracts.py`, `tests/test_migrate.py`, `tests/test_backend.py`, `tests/test_auth.py` — contract, migration-lock, preserved regression, and security coverage.
- `README.md`, `docs/EXECUTION_PLAN.md`, `docs/PHASE1_SECURITY_REVIEW.md` — current structure, evidence, and phase status.

## 3. Architecture decisions

- Routes use an `APIRouter`; `billing.app` now owns process setup, middleware, lifespan, and static dashboard mounting.
- Service functions receive a database connection factory rather than importing the ASGI app. Repository functions keep tenant checks next to scoped lookups.
- Pool ownership is keyed by running event loop. This preserves isolation when tests or ASGI clients create separate loops around the same app.
- Settings are loaded and validated through Pydantic. Pool size and command timeout are environment-configurable.
- Request validation rejects unknown top-level fields. Source row fields are still normalized by the domain import validator.
- A session-level advisory lock prevents simultaneous migration runners from both observing a migration as unapplied. It is released on success and failure; connection close also releases it if the process is interrupted.

## 4. Migrations

No schema migration was added in Phase 2. Existing migrations `001_initial.sql` and `002_account_owned_pricing.sql` were applied to fresh demo and isolated test databases in CI. The new lock protects migration execution without changing schema or ledger data.

## 5. Tests and exact commands

The [strict PostgreSQL workflow](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46114876926) passed on source revision `4393a89`. It ran:

- `node --test tests/test_browser_auth.mjs`
- `python -m scripts.migrate` against the demo database and the isolated test database
- `python -m scripts.seed`
- `python -m scripts.demo` and persisted API/database assertions
- `python -m pytest -q -rs`, with CI configured to fail on skipped tests

Result: **42 passed, 0 failed, 0 skipped**; one Starlette/httpx deprecation warning.

The [browser workflow](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46114876942) ran `python -u -m scripts.step4_browser_checks` against disposable PostgreSQL, FastAPI, and Chromium.

## 6. Observed results

- Importer approval returned HTTP `403`; decision and adjustment counts remained zero.
- The first reviewer click returned HTTP `409 stale_proposal`; the page showed the refreshed hash and required another explicit click.
- The second click returned HTTP `200` using the refreshed hash and created one decision and one `adj_wrong` adjustment of `-625` minor units.
- API and database assertions showed the issued invoice at `4000` minor units and net after the one adjustment at `3375` minor units.

## 7. Remaining risks

- The current pricing path is still USD unit-rate only. Tier, allowance, commitment, discount, credit, proration, and multi-currency support are not implemented.
- Import batch records use typed request envelopes, while detailed source-row fields remain domain-normalized rather than represented by individual Pydantic row models.
- The suite emits one Starlette/httpx deprecation warning. No test was skipped.
- The PR remains open. These changes are not yet on `main` or in the hosted deployment.

## 8. Next phase

Phase 3 expands pricing models and currencies. The pricing engine must retain exact Decimal calculations, currency-specific minor-unit scales, event occurrence-time selection, and reproducible price versions.
