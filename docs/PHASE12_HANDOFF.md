# Phase 12 adoption and handoff

## Handoff package

- Architecture decisions: identity boundary, database/migration model, and hosting/recovery model in docs/adr.
- Security boundaries and residual risks in THREAT_MODEL.md.
- Capacity evidence, initial limits, and cost drivers in CAPACITY_COST_MODEL.md.
- Extension steps for contracts, pricing models, and signed events in EXTENDING.md.
- Operator procedures in docs/runbooks and the Phase 11 production delivery record.

## Current operating state

The current demo uses synthetic fixtures only. The Vercel production project remains protected by SSO. Its API uses OIDC mode and a canonical public origin, but Auth0 values and the Neon runtime credential are not connected. The Neon production and staging schemas are migrated and their compute endpoints are suspended. The production branch is the default but remains unprotected because the Free plan's protected-branch limit has been reached. The Free-plan five-minute scale-to-zero default is verified; explicit custom compute suspend-time changes are blocked by account policy. The deployable application is not yet ready for external customer data or user-facing billing actions.

## Owner decisions and tasks

1. Provide the Auth0 issuer URL, API audience, and SPA client ID; configure allowed callback/logout/web-origin entries for the canonical deployment.
2. The owner approved storing the least-privilege Neon production credential in Vercel, but automatic review still blocked the transfer. Enter it through an approved owner-controlled secret path before enabling hosted database actions.
3. Configure GitHub environment protection and store staging/production migration credentials in the appropriate environment secret store.
4. Select a software license for the public repository.
5. Decide whether to adopt Terraform/IaC for the existing Vercel and Neon resources after selecting supported provider versions.
6. Choose encrypted backup storage and retention, or approve a Neon plan with scheduled snapshots; name the restore owner and approve RPO/RTO targets.
7. Run the staging restore drill and representative load/capacity check after provider configuration.
8. Review the final production smoke results and accept the operational handoff.

## Phase 12 status

Documentation and decision records are prepared. Phase 12 remains open until owner decisions, hosted end-to-end verification, backup recovery, and load evidence are complete.
