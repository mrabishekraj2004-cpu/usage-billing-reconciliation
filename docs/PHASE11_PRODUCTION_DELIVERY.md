# Phase 11 production delivery

## Implemented delivery artifacts

- Python 3.12 non-root container, local-only Docker Compose stack, and runtime-only dependency set.
- Request-size cap and import-batch cap at the API boundary.
- Manual GitHub migration workflow using environment-scoped secrets; required reviewers and environment restrictions still need configuration.
- PostgreSQL custom-format backup and checksum validation scripts with isolated restore behavior.
- CI dependency audit, CycloneDX SBOM generation, source vulnerability/secret scans, container vulnerability scans, and pinned GitHub actions.
- Dependency update automation for pinned runtime packages, Docker images, and GitHub actions.
- Deployment, migration, backup, rollback, and recovery runbooks.

## Source and CI evidence

The latest completed CI run covered PR head [2d450253](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/commit/2d450253fcd04e7f0a40fbeec99fa97c02517aee), in [PR #2](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/pull/2).

- [Backend PostgreSQL verification](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46354817742): 99 passed, 0 failed, 0 skipped; the 40-request smoke returned 40/40 HTTP 200 at concurrency 8, p95 26.26 ms and max 33.5 ms.
- [Supply-chain workflow](https://github.com/mrabishekraj2004-cpu/usage-billing-reconciliation/actions/runs/46354817732): dependency audit, SBOM generation, source scan, container build, and container scan passed. The CycloneDX artifact is attached to that run.

These are CI results on the tested source, not hosted production verification.

## Provider state observed on 2026-11-29

- Vercel project: usage-billing-reconciliation-demo. Its SSO protection remains enabled for all deployment types except custom domains.
- Production deployment remains on the previously approved commit. No new production deployment was started for this work.
- Production Vercel configuration has BILLING_AUTH_MODE=oidc and the canonical PUBLIC_ORIGIN. Auth0 issuer, audience, and SPA client ID are not configured.
- A dedicated Neon Free-plan project was provisioned in AWS US East 2, PostgreSQL 17. The production branch is the default branch and the staging branch is separate. Neon rejected branch protection because the account has reached its maximum protected-branch count.
- Migrations 001 through 008 were applied independently to both branches. The schema_migrations ledger shows all eight versions on each branch.
- A billing_runtime read/write role is scoped to the application database on each branch. Its password and connection URL are not stored in this repository.
- Both migrated branch endpoints were idle after the schema work. Their 0-second suspend timeout uses the plan default; Neon documents the Free-plan default as five minutes idle ([scale-to-zero settings](https://neon.com/docs/guides/scale-to-zero-guide)). Account policy rejects custom 60- or 300-second intervals.
- No Neon snapshots or schedules exist. The Free plan does not support automated snapshot schedules. A manual snapshot attempt against production was rejected because it is a non-root branch. Select approved encrypted external backup storage or a paid plan before accepting customer data ([plan details](https://neon.com/docs/introduction/plans#snapshots)).

Cloud-provider Terraform/IaC is not committed: the Vercel project predates this phase and the available Neon Terraform provider is still a preview release. The existing provider resources are documented explicitly rather than represented by an unsafe second set of resources. The local Compose definition is the current repeatable infrastructure artifact.

## Remaining production gates

- The owner approved storing the Neon runtime connection credential in Vercel Production, but automatic review still blocked the transfer to a third-party production environment. DATABASE_URL remains absent; no alternate credential-transfer path was used.
- Configure the Auth0 issuer, audience, and SPA client ID. Keep the value in provider secret/configuration storage and never commit it.
- Resolve Neon production-branch protection. The Free-plan five-minute scale-to-zero default is verified. Configure GitHub staging and production environments, required reviewers, branch restrictions, and each environment's DATABASE_URL secret. The manual migration workflow runs only from step5-verification.
- Select an encrypted backup destination and retention schedule, or approve a plan that supports scheduled snapshots; name a restore owner and perform a staging restore drill.
- Run representative load and recovery checks before accepting customer data.

Do not mark Phase 11 complete until hosted identity and database connections, configured migration approvals, backup destination, and restore drill are verified.
