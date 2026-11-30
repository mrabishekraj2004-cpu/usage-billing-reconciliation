# Production deployment runbook

## Preconditions

- Merge only after backend and supply-chain checks pass.
- Keep Vercel SSO protection enabled.
- Configure Auth0 issuer, API audience, and SPA client ID in Vercel; verify allowed callback, logout, and web-origin URLs.
- The owner approved storing the least-privilege Neon URL in Vercel, but automated review blocked that transfer; the credential remains absent and needs an approved owner-controlled secret path.
- Resolve Neon production-branch protection. Neon Free uses a five-minute scale-to-zero default ([provider documentation](https://neon.com/docs/guides/scale-to-zero-guide)).
- Configure GitHub environments named staging and production, required reviewers, restrict deployment branches to step5-verification, and add environment-specific DATABASE_URL secrets.
- Confirm a current backup exists in the approved encrypted destination before a schema change.

## Release sequence

1. Review the migration diff and run the backend PostgreSQL workflow on the exact source revision.
2. Run the manual database migration workflow from step5-verification with target staging. Confirm the workflow is waiting on the staging environment gate when approvals are configured.
3. Check the staging schema_migrations rows and readiness endpoint. Run the API and browser smoke checks with synthetic tenant data.
4. Back up production, run the manual migration workflow from step5-verification with target production, and capture the run URL and applied migration versions.
5. Deploy the reviewed commit to Vercel. Preserve the current deployment as the rollback target.
6. Check /health/live and /health/ready, verify OIDC login, run a tenant-scoped read and an approved synthetic adjustment, then verify request logs contain no token, account ID, request body, or database URL.
7. Record revision, deployment, migration run, smoke results, and open risks in the release record.

## Rollback

- If the application release fails, use Vercel's rollback to the previous known-good deployment.
- Do not roll back by deleting or editing posted financial records. Use a new corrective migration or the append-only reversal workflow.
- If database recovery is required, restore the verified archive into a new Neon recovery branch and validate it before any controlled cutover.
- Retain failed deployment and migration evidence; do not retry a non-idempotent operation without checking its idempotency key and prior result.

This procedure is not yet a record of a completed hosted release. The provider secrets, GitHub environment reviewers, backup target, and Auth0 configuration remain unconfigured.
