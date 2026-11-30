# Provider configuration and setup

## Current deployment state

The Vercel project usage-billing-reconciliation-demo has a production deployment protected by team SSO. The canonical public origin is configured as https://usage-billing-reconciliation-demo.vercel.app. Hosted requests still require Auth0 and a database runtime URL; the current deployed revision remains the previously approved commit.

A dedicated Neon project named usage-billing-reconciliation was created in AWS US East 2 with PostgreSQL 17. Its default production branch and separate staging branch both have migrations 001 through 008 applied. A least-privilege billing_runtime role exists on each branch. Both branch endpoints are currently suspended. Neon rejected branch protection because the Free plan has reached its maximum protected-branch count. Attempts to set an explicit 60- or 300-second compute suspend timeout were rejected by account policy. The current 0-second value uses the Neon Free-plan default of five minutes idle ([provider documentation](https://neon.com/docs/guides/scale-to-zero-guide)). The production DATABASE_URL has not been placed in Vercel. There are no Neon snapshots or scheduled backups; the Free plan does not support automated snapshot schedules. Choose approved encrypted external storage or a paid plan before customer data is accepted ([Neon plan details](https://neon.com/docs/introduction/plans#snapshots)).

## Vercel variables

| Variable | Status | Required value |
| --- | --- | --- |
| BILLING_AUTH_MODE | Configured for Production | oidc |
| PUBLIC_ORIGIN | Configured for Production | https://usage-billing-reconciliation-demo.vercel.app |
| AUTH0_ISSUER | Missing | Exact Auth0 tenant issuer URL, including trailing slash |
| AUTH0_AUDIENCE | Missing | Auth0 API Identifier |
| AUTH0_CLIENT_ID | Missing | Auth0 Single Page Application client ID |
| DATABASE_URL | Missing; owner approved transfer but automatic review blocked it | Pooled Neon URL for the least-privilege billing_runtime role |

The owner approved storing the production database URL in Vercel, but automatic review still blocked the transfer because it sends a live database credential to a third-party production environment. The credential remains unset; the project owner must enter it through an approved secret path before database-backed hosted actions can be enabled. No workaround was used.

## Auth0 setup

1. Create an API and configure RS256 signing.
2. Create a Single Page Application using Authorization Code with PKCE.
3. Add the canonical origin plus /prototype/ to allowed callback and logout URLs; add the origin to Allowed Web Origins.
4. Add auth0/billing-claims-action.js to the Post Login flow.
5. Manage billing_role and billing_account_id in administrator-controlled app_metadata only.
6. Set the issuer, audience, and SPA client ID in the Vercel Production environment. Never configure an Auth0 client secret in the browser.

## GitHub migration environments

Create staging and production environments in repository settings. Require an independent reviewer for production, restrict deployment branches to step5-verification, and add the environment-specific DATABASE_URL secret. The manual migration workflow in .github/workflows/database-migrate.yml only runs from step5-verification and uses the environment selected at dispatch.

## Local container

Copy .env.example to .env for local-only use, then run docker compose up --build. The app and database ports bind to loopback. Never reuse the local password or synthetic bearer tokens in hosted environments.
