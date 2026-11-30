# Threat model

## Scope and assets

This model covers the FastAPI billing API, the browser dashboard, Auth0 token validation, PostgreSQL, signed webhook delivery, and GitHub/Vercel release paths.

High-value assets are issued invoice evidence, immutable journal entries, imported usage and rates, tenant/account boundaries, reviewer decisions, signing keys, identity tokens, database credentials, and recovery archives. Financial records must not be edited in place to resolve a dispute; corrections are represented as separate, auditable entries.

## Trust boundaries

| Boundary | Data crossing it | Controls |
| --- | --- | --- |
| Browser to API | OIDC access token and bounded JSON requests | Authorization Code with PKCE; server-side RS256 verification; issuer, audience, expiry, role, and account claims; request-body and record-count caps |
| API to Auth0 | Signing-key lookup | HTTPS JWKS URL, fixed issuer and audience, explicit RS256 allowlist, fail-closed errors |
| API to PostgreSQL | Tenant-scoped commands and financial records | Parameterized SQL, application account-scope checks, least-privilege runtime role, connection pooling, ordered migration ledger |
| API to webhook receiver | Signed event payload | HTTPS-only destinations, allowed-host checks, HMAC signature, event idempotency and retry records |
| GitHub to deployment | Source, dependencies, and build artifacts | Draft PR review, pinned CI actions, dependency audit, source/image scans, generated SBOM, SSO-protected Vercel project; repository rules still need to require checks |

## Threats and mitigations

- Cross-tenant data access: actor account claims are validated before reads and writes; routes scope repository operations to that account; the application role is read/write only and does not own the schema.
- Forged or replayed identity token: the API requires signed RS256 tokens with a key ID, issuer, audience, expiry, and required actor claims. Synthetic tokens are rejected in hosted mode.
- Excessive import payloads: import batches are capped at 100 records and the ASGI boundary limits request bodies to 1 MiB by default.
- Duplicate economic effects: idempotency keys, immutable transaction records, balanced journals, and append-only reversals are part of the existing application design.
- Malicious webhook target: subscription validation rejects unapproved hosts and non-HTTPS endpoints; delivery signatures and durable retry state support verification.
- Credential leakage: access logs omit bodies, bearer tokens, account IDs, database URLs, and exception messages. Secrets are held in provider secret stores, not source files or CI artifacts.
- Supply-chain compromise: runtime dependency audit, source and image scans, action pinning, and CycloneDX SBOM generation run in the delivery workflow; repository rules still need to require these checks.
- Database loss or operator error: ordered migrations, custom-format backups, checksums, and isolated restore targets provide a documented recovery path.

## Residual risks

Production authentication and database connection are not yet wired to Vercel. The Neon production branch is not protected because the Free plan's protected-branch limit is reached, and the account rejects explicit compute suspend-time changes. GitHub staging/production environment approvals, secrets, and required-check branch rules are not configured. Backups have no approved encrypted destination or retention schedule, and no restore drill has been performed. The application has no production traffic history, security monitoring destination, or measured recovery objectives. The project currently uses synthetic data and must not be populated with customer financial data until those gates are closed.

## Review cadence

Review this model before adding a new provider, data category, public endpoint, role, or webhook workflow, and after any security incident.
