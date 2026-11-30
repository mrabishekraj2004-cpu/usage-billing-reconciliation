# Technical walkthrough

This walkthrough follows the code at Step 5 commit [`611245d2`](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/commit/611245d2d112065164d2886a5e72891dadbf0732).

## Why the invoice stays at $40.00

The fixture includes a late-arriving event for 1,250 units. It occurred at 00:05 UTC on July 1, after the $0.015 rate became effective at 00:00, but arrived on July 3 after the invoice was issued. Pricing uses event occurrence time and half-open effective windows, so the expected line amount is 1,250 × $0.015 = **$18.75**. The issued invoice captured the previous $0.020 rate and recorded **$25.00** for that line. A correctly priced control line is **$15.00**.

The issued invoice is immutable: $25.00 + $15.00 = **$40.00** remains on the invoice. Reconciliation computes expected minus billed, $18.75 − $25.00 = **−$6.25**. Reviewer approval records that amount as a separate adjustment and audit event. The net is $40.00 − $6.25 = **$33.75**.

## Architecture

```mermaid
flowchart LR
  User["Importer or reviewer"] --> UI["Browser dashboard"]
  UI -->|"Bearer token and API requests"| API["FastAPI"]
  API -->|"Account-scoped reads and writes"| DB[("PostgreSQL")]
  Auth0["Auth0 OIDC"] -->|"PKCE sign-in and tokens"| UI
  API -.->|"HTTPS issuer and JWKS validation"| Auth0
```

In hosted OIDC mode, Auth0 signs the user in with Authorization Code and PKCE. FastAPI validates RS256 access-token signatures, HTTPS issuer, audience, expiry, subject, billing role, and account claim before protected requests. PostgreSQL queries are scoped to that account. Synthetic bearer tokens are limited to explicit `local` or `test` mode; the API defaults to `oidc`.

## Stale proposal approval

The reviewer submits the proposal hash they saw. If the proposal changed, the API returns 409 before writing. The dashboard reloads evidence and waits for another click; it does not retry approval in the background.

```mermaid
sequenceDiagram
  actor Reviewer
  participant UI as Dashboard
  participant API as FastAPI
  participant DB as PostgreSQL
  Reviewer->>UI: Approve using hash H1
  UI->>API: Submit decision with H1
  API->>DB: Lock proposal and compare hash
  DB-->>API: Current hash is H2
  API-->>UI: 409 Conflict; no decision or adjustment
  UI->>API: Reload invoice and proposal
  API-->>UI: Refreshed evidence with H2
  UI-->>Reviewer: Show change and require another click
  Reviewer->>UI: Confirm again with H2
  UI->>API: Submit a new decision with H2
  API->>DB: Record decision, one adjustment, and audit event
  DB-->>API: Approved adjustment committed
  API-->>UI: 200 Approved
```

## Security boundaries

- Import requests require the `billing_importer` role and every record must match the actor’s account.
- Proposal decisions require `billing_reviewer`; account mismatch is denied.
- Auth0 role and account claims are administrator-controlled `app_metadata`, not browser-supplied profile values.
- The browser keeps API tokens in memory; the OIDC PKCE transaction is temporary session storage.
- Local synthetic tokens are disabled in hosted/default OIDC mode. Database connection strings belong in provider environment settings.

## Local walkthrough

Use the PowerShell setup in the [README](../README.md) to start PostgreSQL, apply migrations, launch FastAPI, seed the canonical synthetic fixture, and serve `/prototype/`.

1. Select **Explore the sample workspace** to see the browser-only preview.
2. For a local API walkthrough, connect using the local reviewer token, open the July invoice, inspect the late event and effective-rate evidence, then review the proposed credit.
3. Confirm the proposal. If the server reports a stale hash with 409, inspect the refreshed evidence and click again to confirm the new proposal.
4. Replay refreshes reconciliation; it does not re-import source records for a reviewer.

## CI evidence

| Check | Result | Revision |
|---|---|---|
| Strict PostgreSQL suite | 34 passed, 0 failed, 0 skipped; one warning | `611245d2`; [run](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/45140860374) |
| Browser workflow | Importer approval 403 with no ledger changes; stale approval 409; explicit second click with refreshed hash created one `adj_wrong` adjustment for −625 cents | `57e2ca14` baseline; [run](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/45070650709) |
| Browser workflow on Step 5 | Pending; select `step5-verification` on the [manual workflow page](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/workflows/step4-browser-verification.yml) | `611245d2` |

## Hosted preview

[Open the deployed preview](https://usage-billing-reconciliation-demo.vercel.app/prototype/). It runs the app source from `step5-verification` at `611245d2` with `BILLING_AUTH_MODE=oidc`. Team SSO is enabled. No Auth0 or Neon settings are present, so the live API sign-in is not configured; use the synthetic browser preview. No live billing walkthrough was performed.

Desktop and narrow screenshots remain pending at `docs/images/dashboard-desktop.png` and `docs/images/dashboard-narrow.png`.