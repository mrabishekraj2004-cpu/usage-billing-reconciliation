# Extension guide

## Add a contract and endpoint

1. Add a strict Pydantic request and response model in billing/contracts.py. For list inputs, set explicit bounds and reject unknown fields.
2. Add the route in the matching route module. Authenticate through the existing dependency, enforce the account claim before any repository operation, and use an idempotency key for retryable writes.
3. Put domain decisions in billing/services.py or a domain module. Keep authoritative money calculations in Decimal/integer minor units and preserve the pricing effective-time rules.
4. Add repository queries with parameters rather than interpolated SQL. Every tenant-owned read and write must include the account identifier.
5. Add a versioned migration for persistent changes. Keep migrations ordered and reversible only through a forward correction or an isolated recovery branch; do not rewrite posted invoices or journals.
6. Document the API and update the operational runbook when a new worker, queue, external provider, or recovery dependency is introduced.

## Add a pricing model

Implement a versioned rule in billing/pricing.py and record the model version in the calculation evidence. Use Decimal rates and quantities, integer minor units for money, and one documented rounding boundary. Add property and boundary coverage to the existing financial checks before release.

## Add a webhook event

Use an explicit versioned event name, tenant-scoped subscription, HTTPS destination, signing key identifier, deterministic canonical payload, and durable delivery/idempotency state. Never log the signing key or complete bearer token. Provide a replay runbook and a rotation procedure for any new signing secret.

## Release checklist

- Review tenant scope and immutable-ledger behavior.
- Add or extend verification at the API, PostgreSQL, and browser layers.
- Update the threat model, ADRs, capacity assumptions, and recovery procedures.
- Generate a fresh SBOM and pass dependency, source, and image scans.
- Test migration and recovery on an isolated staging branch.
