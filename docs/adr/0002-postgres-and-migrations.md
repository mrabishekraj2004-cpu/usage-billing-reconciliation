# ADR 0002: Use PostgreSQL as the append-only billing system of record

- Status: Accepted
- Date: 2026-11-29

## Context

Usage, pricing, invoices, approvals, journals, and recovery records need transaction boundaries, constraints, history, and repeatable migrations. A managed PostgreSQL service also supports branch-based staging.

## Decision

Use Neon PostgreSQL with ordered SQL migrations guarded by a database advisory lock. Application roles receive read/write access to the application schema without schema ownership. Financial corrections append ledger transactions; issued invoices and posted journals are not rewritten. Migrations run through a manual GitHub Actions workflow associated with protected environments.

## Consequences

Staging and production schemas can be validated independently. Database credentials are environment-specific and stay outside source control. The production connection is not configured in Vercel yet; migration approvals and environment secrets still require operator setup. Recovery restores into a separate branch or database rather than overwriting the live branch.
