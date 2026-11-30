# Step 6 Security and Verification

**Review date:** 2026-11-23  
**Application source:** `step5-verification` at [`611245d2`](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/commit/611245d2d112065164d2886a5e72891dadbf0732)  
**Parent:** [`57e2ca14`](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/commit/57e2ca14ca5ab0cdf48deca9a084ff8bb0c786aa)

## CI evidence

| Revision | Check | Result |
|---|---|---|
| `57e2ca14` | [Strict PostgreSQL run 45070292817](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/45070292817) | **12 passed, 0 failed, 0 skipped**, one warning. Parent baseline only. |
| `57e2ca14` | [Browser run 45070650709](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/45070650709) | Importer approval 403 with no decision or adjustment; stale proposal 409; explicit second click with refreshed hash created exactly one `adj_wrong` adjustment for −625 cents. Parent baseline only. |
| `611245d2` | [Strict PostgreSQL run 45140860374](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/45140860374) | **34 passed, 0 failed, 0 skipped**, one warning. The job also passed isolated migrations, persisted API demo assertions, and browser OIDC client checks. |
| `611245d2` | Live browser workflow | Pending; use the [workflow page](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/workflows/step4-browser-verification.yml) and select branch `step5-verification`. |

## Source security review

- API defaults to OIDC; it requires RS256 signature, key ID, HTTPS issuer/JWKS, audience, `exp`/`iss`/`aud`/`sub`, an allowed billing role, and a nonempty account claim.
- `billing_importer` is required for source imports, and imported records must match the signed account. Proposal decisions require `billing_reviewer`; cross-account paths enforce account scope.
- OIDC browser sign-in uses Authorization Code with PKCE, state, nonce, and ID-token verification. The API independently verifies access tokens.
- Synthetic tokens are accepted only in explicit local/test mode. No production Auth0, Neon, or database secrets are configured in this deployment.
- Source review found no confirmed defect in the reviewed authorization paths. Hosted authentication, cross-account behavior, and billing writes remain unverified.

## Vercel deployment

- **Project:** `usage-billing-reconciliation-demo` (`prj_b1Vy2cRQsdDxrcm2FCB20a37VMr8`).
- **Deployment:** production target `dpl_56KKLAwkJTZW4HhMzN1MHKmKwS7R`, status **READY**, source metadata points to `step5-verification` at `611245d2`.
- **URL:** [https://usage-billing-reconciliation-demo.vercel.app/prototype/](https://usage-billing-reconciliation-demo.vercel.app/prototype/).
- Vercel team SSO remains enabled. Disabling it was rejected by automatic review as a persistent access-control weakening, so this link requires team access.
- The live page loads and reports `503 identity_provider_not_configured` because Auth0 issuer, audience, client ID, and public origin are absent. The sample-workspace entry is visible; no API sign-in or billing walkthrough was verified. Neon is also not configured.

## Remaining

1. Run the manual browser workflow on `step5-verification` and retain its run URL and results.
2. Configure Auth0 and an isolated Neon database before claiming hosted sign-in, importer/reviewer enforcement, cross-account denial, or a live billing walkthrough.
3. Capture real desktop and 390px-wide dashboard screenshots at `docs/images/dashboard-desktop.png` and `docs/images/dashboard-narrow.png`.
4. If the demo must be open to visitors without a Vercel team account, approve a deliberate change to the project’s SSO protection. It remains enabled for now.

## Current hosted status checked 2026-11-29

The Vercel production project remains SSO protected. BILLING_AUTH_MODE and PUBLIC_ORIGIN are configured. Auth0 issuer, audience, SPA client ID, and DATABASE_URL are not configured in Vercel, so hosted sign-in and database-backed operations are still unavailable. The separate Neon project's staging and default production branches have migrations 001–008 applied; the Neon plan currently prevents branch protection; this does not change the historical CI evidence above. The production deployment was not changed by the Phase 11 work.
