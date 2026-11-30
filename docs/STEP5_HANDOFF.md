# Step 5 Hosted Demo Handoff

The dependency-free reviewer dashboard is integrated with FastAPI for the canonical synthetic invoice. The local walkthrough is in `prototype/README.md`; API routes and request/response fields are mapped in `STEP4_HANDOFF.md`.

Before a hosted demo:

- Serve the dashboard and FastAPI from one HTTPS Vercel origin. Set `PUBLIC_ORIGIN` to the exact Vercel-assigned `*.vercel.app` origin; OIDC mode uses it for the API URL and as the only CORS origin.
- Validate Auth0 API access tokens and enforce the administrator-managed `billing_importer` or `billing_reviewer` role plus account scope for every operation and finding/evidence read.
- Keep the invoice detail read model as the source for the immutable issued total, proposal state, adjustment count, and net amount. The browser must not calculate prices or decide approval eligibility.
- Configure a hosted PostgreSQL database and run migrations plus the canonical synthetic seed in an isolated demo environment.
- Complete the strict PostgreSQL suite and Step 4 gate, including the actual overlapping PostgreSQL approval test, before presenting verification as complete. **Satisfied** for commit `57e2ca14ca5ab0cdf48deca9a084ff8bb0c786aa`; the recorded successful runs are linked below.
- Capture screenshots at desktop and narrow widths after the hosted flow is verified. Do not use production customer or payment data in the portfolio demo.

The deterministic investigator is sufficient for the demo; the external AI provider is not required. If enabled later, configure its credentials in the hosting secret store and label its verification separately.

## Step 5 initial readiness record - 2026-11-23

### Step 4 prerequisite

Step 4 is complete for commit `57e2ca14ca5ab0cdf48deca9a084ff8bb0c786aa` (`57e2ca1`). The [strict backend run 45070292817](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/45070292817) passed with `REQUIRE_POSTGRES_TESTS=1` and 12 passed, 0 failed, 0 skipped. The [browser run 45070650709](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/45070650709) passed the importer 403 and stale-proposal 409/second-click checks against a disposable PostgreSQL database and FastAPI.

### Source readiness findings

- `FRONTEND_ORIGINS` is configurable, but the current default only permits the two localhost dashboard origins.
- `billing.app.actor()` accepts the synthetic importer and reviewer tokens. No deployment identity provider is configured.
- The invoice detail route requires an actor and checks the actor's account. The finding and evidence GET routes currently have no actor dependency; apply the same account scope before using real accounts.
- No billing-specific Vercel project or Neon database was found in the connected account resources. No hosting origin, PostgreSQL host, or identity provider has been selected.
- The deterministic investigator is sufficient for the demo. Hosted verification can remain independent of any live external AI provider.

### Acceptance status

| Handoff criterion | Initial status |
| --- | --- |
| Step 4 strict PostgreSQL and browser gates | **Complete** for commit `57e2ca1`; run records above. |
| Static dashboard and FastAPI host, with exact-origin CORS allowlist | **Waiting on host and origin selection.** |
| Deployment identity provider and account-scoped invoice, finding, and evidence reads | **Not ready.** Select the provider and claim/account mapping; finding and evidence reads still need authorization. |
| Isolated hosted PostgreSQL, migrations, and canonical synthetic seed | **Waiting on database provider and project.** Use synthetic fixture data only. |
| Desktop and narrow screenshots after hosted end-to-end verification | **Pending** hosting and browser verification. |
| Live external AI provider | **Optional**; the deterministic investigator is the default acceptance path. |

## Implementation update - 2026-11-23

The selected provider path is Vercel for the same-origin dashboard/API, Neon PostgreSQL, and Auth0 OIDC. Local code now includes the Auth0 authorization-code/PKCE browser flow, API-side RS256/JWKS token validation, administrator-assigned namespaced role/account claims, and account-scoped reads and operations. See [provider settings](STEP5_PROVIDER_SETUP.md).

### Import authorization remediation

Pricing is now account-owned in migration `002_account_owned_pricing.sql`; reconciliation and evidence lookup use the invoice account and cannot select rates by shared `plan_id`. The migration stops safely if legacy shared pricing cannot be assigned to exactly one account, and unchanged migrated rates remain duplicates on replay despite their legacy payload digests. Issuer invoices can contain several accounts: reconciliation, invoice snapshots, and proposal totals return only the caller's account projection. `POST /v1/imports` requires `billing_importer`, validates the account on every source record before writing, and rejects reviewer requests before touching source, receipt, or audit tables. The dashboard uses the API-verified `GET /v1/session` role: importer replay writes canonical records; reviewer replay skips imports and refreshes reconciliation, then retries only an already approved decision.

PostgreSQL regressions now cover two accounts sharing the same plan label with isolated rates, mixed-account invoice projections, duplicate imports after the 001-to-002 rate migration, reviewer denial across each source record kind, and transactional rollback for ambiguous legacy pricing. Step 4 browser workflow and browser check code remain preserved.

| Handoff criterion | Current status |
| --- | --- |
| Step 4 strict PostgreSQL and browser gates | **Complete** for commit `57e2ca1`; run records above. |
| One-origin Vercel dashboard and FastAPI implementation | **Prepared locally.** Root FastAPI entrypoint and dashboard/fixture routes are in place; no deployment has been made. |
| Auth0 OIDC validation and account authorization | **Prepared locally.** Missing or invalid identity claims fail closed; source imports require importer role and account scope; rates are account-owned; Auth0 assignments still need to be configured after the user supplies a tenant. |
| Isolated Neon PostgreSQL and canonical synthetic seed | **Not provisioned.** The provider settings are documented; no database was created. |
| Local tests | **Partial.** JavaScript syntax and Auth0 Action checks pass. Python/PostgreSQL tests are blocked because Python 3.12 is not installed, Docker's Linux engine is unavailable, and `127.0.0.1:55432` has no PostgreSQL listener. |
| Import authorization regressions | **Added, execution blocked locally.** PostgreSQL tests cover shared-plan pricing isolation and reviewer source-write denial. |
| Desktop and narrow hosted screenshots | **Pending** until providers are configured and a hosted end-to-end run passes. |
| Live external AI provider | **Optional**; the deterministic investigator remains the acceptance path. |

This readiness note predates the requested verification-branch push. No cloud resources have been created and no hosting deployment has been made. The `.diff` review artifacts remain local and are excluded from the branch.

### Local verification results

- **Pass:** `node --check` for `prototype/app.js`, `prototype/auth.js`, and `auth0/billing-claims-action.js`.
- **Pass:** `node --test tests/test_browser_auth.mjs` passed. The mocked OIDC provider verified the PKCE request, signed ID token, callback state/nonce, code exchange, and cleanup of temporary session state.
- **Pass:** Node harness confirmed the Auth0 Action writes the two requested claims for an allowed assignment and emits no claims for an invalid role.
- **Pass:** `git diff --check`.
- **Blocked:** `py -3.12 -m pytest -q` could not start because no Python runtime is installed (`py -0p` reports none).
- **Blocked:** PostgreSQL-backed tests could not start; Docker cannot reach its Linux engine and TCP `127.0.0.1:55432` is not listening.
