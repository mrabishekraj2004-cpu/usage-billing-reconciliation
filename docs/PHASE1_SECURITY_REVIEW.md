# Phase 1 verification: baseline, security, and tenant isolation

**Outcome:** Complete on the proposal branch; not merged or deployed.  
**Default branch:** `main` at `93802b96e691977cf87ba1244c28bfd2880c99e6` (unchanged).  
**Proposal:** [PR #1](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/pull/1), branch `step5-verification`.  
**Code head verified:** [`da6f156`](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/commit/da6f156eb7c30fd65f14e70370118cf7ea70bebc). The PR workflows tested merge candidate `3f5ef87`, combining that head with current `main`.
**Verification record:** [documentation commit `620148f`](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/commit/620148f50c71c79368dc6078f43fdbca18a3fcc7); this documentation-only commit does not change the code tested above.

## 1. Outcome

Reconciled the existing proposal branch with current `main`, retained its OIDC/account-scope implementation and migration, corrected stale documentation, fixed the browser harness flow, and closed a hosted-auth gap. Vercel production and preview deployments now reject `local` and `test` authentication modes even if those values are configured; local and Vercel development retain explicit local/test behavior. OIDC remains the hosted default and missing Auth0 settings fail closed.

The default `main` branch remains unchanged. Security changes on this proposal branch are not deployed behavior.

## 2. Files changed

- `billing/app.py` — reject synthetic auth modes in hosted Vercel production and preview runtimes, including the public auth configuration endpoint.
- `tests/test_auth.py` — cover hosted token denial and public-config denial for both local and test modes.
- `scripts/step4_browser_checks.py` — enter the sample workspace and navigate to Reconciliation before opening the Evidence view.
- `.github/workflows/step4-browser-verification.yml` — run browser verification for relevant pull-request changes, as well as manual dispatch.
- `README.md` — update the tested CI evidence and clarify hosted synthetic-token restrictions.
- `docs/ARCHITECTURE.md` — replace the stale TypeScript-client diagram label.
- `docs/EXECUTION_PLAN.md` — record the 12-phase plan and Phase 1 completion.
- `docs/PHASE1_SECURITY_REVIEW.md` — this review and its exact evidence.

## 3. Architecture decisions

The work keeps the existing FastAPI/PostgreSQL and HTML/CSS/JavaScript demo shape. It reuses the proposal branch's Auth0 OIDC, account-scoped API operations, and account-owned pricing instead of reimplementing those controls on `main`. Vercel's `VERCEL=1` marker blocks local/test modes unless `VERCEL_ENV=development`; the OIDC path verifies RS256 signatures, issuer, audience, expiry, subject, role, and account claims. Importer and reviewer permissions are distinct, and source reads/writes are scoped to the authenticated account.

A scan of 36 tracked text files found no high-confidence private-key, AWS access-key, GitHub-token, or live Stripe-key patterns and no tracked secret-named files. This scan covers the current tree, not repository history.

## 4. Migrations

No new Phase 1 schema migration was added. Existing migration `002_account_owned_pricing.sql` from the proposal branch was applied by strict PostgreSQL CI; it scopes prices to accounts, rejects ambiguous legacy backfills, and adds account-specific overlap constraints. Migration history was preserved.

## 5. Tests and exact commands

The [strict PostgreSQL workflow](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46111909065) passed on PR head `da6f156` / merge candidate `3f5ef87`. It ran:

- `node --test tests/test_browser_auth.mjs`
- `python -m scripts.migrate` against both demo and isolated test databases
- `python -m scripts.seed`
- `python -m scripts.demo` plus persisted API/database assertions
- `python -m pytest -q -rs`

Result: **38 passed, 0 failed, 0 skipped**; one Starlette deprecation warning.

The [browser workflow](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46111909083) ran `python -u -m scripts.step4_browser_checks` against disposable PostgreSQL and FastAPI services and passed.

## 6. Observed results

- Importer approval returned HTTP `403`; decision and adjustment counts stayed at zero and the proposal remained pending.
- The first reviewer approval returned HTTP `409 stale_proposal`; the dashboard displayed the refreshed hash and required a second explicit click.
- The second click returned HTTP `200`, submitted that refreshed hash, and created exactly one decision and one `adj_wrong` adjustment for `-625` minor units.
- The API/DB demo assertions preserved the issued invoice at `4000` minor units and showed the `-625` correction yields `3375` minor units net.
- Hosted synthetic-token denial is covered by the new backend regression tests for Vercel production and preview.

## 7. Remaining risks

Auth0 and Neon are not configured in the Vercel project, so hosted sign-in, hosted database access, and the live billing walkthrough remain unverified. Vercel SSO and hosting resources were not changed. The secret scan was not a historical Git-history audit. The PR is open and must be reviewed/merged separately before its controls apply to `main`.

## 8. Next phase

Phase 2 is complete on source head [`4393a89`](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/commit/4393a89b2d748e486f63cd37cd7dc79990f0733d); see [PHASE2_ARCHITECTURE_REVIEW.md](PHASE2_ARCHITECTURE_REVIEW.md). Phase 3 is next: expand the current USD unit-rate pricing path into a versioned Decimal-based pricing engine.
