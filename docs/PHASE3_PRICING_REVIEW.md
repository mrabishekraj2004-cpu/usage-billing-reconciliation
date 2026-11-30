# Phase 3 — Versioned pricing review

## Outcome

Complete on source commit [`5fa3171`](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/commit/5fa31711316bbcce639101919425a693f3e74bb3) on `step5-verification` (PR #1). The PR remains open; `main` was not changed and no deployment was performed.

The backend calculates versioned unit, tiered, volume, allowance, package, and commitment prices. Common terms support percentage discounts, credits in integer minor units, and prorated period fees. The engine rejects float inputs and unknown currencies, uses Decimal arithmetic, selects rates by usage occurrence time through the existing `[effective_from, effective_to)` resolver, and rounds once at the configured currency exponent.

The USD fixture behavior remains unchanged: the issued invoice stays **$40.00**, a separate adjustment is **−$6.25**, and the net is **$33.75**. The API integration test also imports and reconciles tiered JPY pricing with a prorated period fee.

## Files changed

- `billing/pricing.py` — Pydantic pricing terms, explicit currency precision registry, Decimal-only calculations, and proration.
- `billing/domain.py` — normalize and persist model/version/terms; reject floats and unsupported currencies; canonical JSON replay comparison.
- `billing/services.py` — reconcile using the selected versioned pricing row.
- `billing/repositories.py` — expose pricing model/terms and currency precision in evidence; verify retired-rate provenance with the same calculator.
- `migrations/003_versioned_pricing.sql` — pricing model/version/JSONB fields and currency-code checks; legacy rows default to unit v1.
- `tests/test_pricing.py` — pricing model, discount, credit, proration, currency exponent, and invalid-input coverage.
- `tests/test_backend.py` — tiered JPY API reconciliation and migration/replay regression through migration 003.

## Architecture decisions

- Engine versions are explicit; only pricing model version 1 is accepted.
- Model terms are stored as canonical JSONB. Existing rows migrate to unit model v1 with empty terms while immutable source data remains protected.
- Unit, allowance, and commitment models use `unit_rate`; tiered and volume models store rate bands; package terms store package size and package price.
- A prorated period fee requires offset-aware billing-period and active-interval boundaries. Period arithmetic uses half-open intervals and integer microseconds.
- Currency support uses an explicit code-to-minor-unit-exponent registry. Unknown codes fail closed.
- The dashboard still demonstrates the USD fixture; full multi-currency UX is not claimed.

## Migration

`migrations/003_versioned_pricing.sql` adds `pricing_model`, `model_version`, and `pricing_terms` to `pricing_versions`. PostgreSQL defaults existing rows to unit v1 and `{}` terms. Database checks accept uppercase three-letter codes; application validation enforces the supported registry and currency precision. Existing immutable-row triggers remain in place.

## Verification

- [Strict PostgreSQL CI](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46118408909) passed on commit `5fa3171`: **53 passed, 0 failed, 0 skipped**. Migrations ran on the demo and isolated PostgreSQL databases, API/database assertions passed, and `python -m pytest -q -rs` passed. One existing Starlette/httpx deprecation warning remains.
- [Browser workflow](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46118408912) passed on the same commit. Importer approval returned `403` without ledger changes. The first reviewer click returned stale-hash `409`; the refreshed hash required a second explicit click, which returned `200` and created exactly one `adj_wrong` adjustment for **−$6.25**. The invoice stayed **$40.00**, with **$33.75** net.
- The `push` backend run also passed: [run 46118404776](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46118404776).

## Remaining risks

- Pricing model v1 is backend logic; the dashboard does not yet provide a multi-currency pricing editor or UI coverage for every model.
- The current one-event/one-invoice-line model has not been load-tested for subscription-scale recurring billing.
- Historical source versions and reproducible as-known-then reconciliation are not implemented; that is Phase 4.
- Double-entry journals, reversals, asynchronous workers, and later phases remain unimplemented.

## Next phase

Phase 4: persist valid-time and recorded-time source history and add a reconciliation query that reproduces what the system knew at a selected historical time.