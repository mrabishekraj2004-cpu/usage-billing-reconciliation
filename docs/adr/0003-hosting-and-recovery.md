# ADR 0003: Keep hosting and recovery controls separate

- Status: Accepted
- Date: 2026-11-29

## Context

The API and dashboard share one origin, while serverless execution, PostgreSQL, identity, and backup storage have distinct operational controls. A production release must not depend on local credentials or unreviewed schema changes.

## Decision

Keep the FastAPI app and dashboard on Vercel, protect deployments with team SSO, and use Neon PostgreSQL for persistent state. Require a manual, environment-gated migration step. Generate a runtime SBOM and scan the source tree and container image in CI. Create database archives with pg_dump custom format and verify checksums before restoring into an isolated target.

## Consequences

A deployment can be rolled back independently from database history. Schema changes are forward-only for ledger data. Production remains unavailable for authenticated database actions until Auth0 and the runtime connection are configured. Backup storage, retention, and GitHub environment reviewers remain operator tasks.
