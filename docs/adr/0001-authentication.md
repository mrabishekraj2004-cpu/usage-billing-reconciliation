# ADR 0001: Keep hosted identity in Auth0

- Status: Accepted
- Date: 2026-11-29

## Context

The API needs verified actor identity and billing role/account claims, while the browser dashboard needs a standards-based sign-in flow. Local synthetic tokens are useful for demonstrations and CI but must never be accepted by the hosted runtime.

## Decision

Use Auth0 as the OIDC identity provider. The browser uses Authorization Code with PKCE. The API independently validates access tokens with RS256, fixed issuer and audience, expiry, subject, role, and account claims. Role and account claims come from administrator-controlled app metadata. The hosted runtime fails closed when required provider settings are missing.

## Consequences

Identity configuration is explicit and auditable. No client secret is needed in the browser. Hosting remains blocked from user sign-in until the owner provides the issuer, audience, and SPA client ID and configures callback URLs. Local and test credentials remain synthetic.
