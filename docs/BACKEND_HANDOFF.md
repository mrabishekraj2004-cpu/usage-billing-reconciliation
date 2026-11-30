# Backend handoff — first implementation slice

Read [architecture](ARCHITECTURE.md) for the authoritative model, exact fixture, API shapes, and state rules; use [Step 1 verification](STEP1_VERIFICATION.md) as the acceptance matrix. This handoff is for Step 2 backend work, not an implementation in Step 1.

## Slice 1: deterministic import, rate resolution, and reconciliation

Build the FastAPI/PostgreSQL backend through the first four contracts: `POST /v1/imports`, `POST /v1/reconciliations`, `GET /v1/findings/{id}`, and `GET /v1/findings/{id}/evidence`. Add migrations for accounts, immutable events/rates/issued lines, import receipts, reconciliation results, findings, and audit entries. Implement canonical payload digests, database uniqueness and rate interval exclusion, per-record import dispositions, occurrence-time interval resolution, `Decimal` line rounding, blocked statuses, stable finding identity, and deterministic totals. Ship a repeatable synthetic seed containing the exact wrong and control lines plus a no-provenance variant. No approval endpoint or UI is required for this first slice; reserve the proposal and approval contracts as specified for the next backend slice.

### Required fixture and API outputs

`acct_demo` uses plan `standard` and `USD`; `rate_old` is USD 0.020000 until `2026-07-01T00:00:00Z`; `rate_new` is USD 0.015000 from that instant. `evt_late` occurs `2026-07-01T00:05:00Z`, arrives `2026-07-03T12:00:00Z`, quantity 1250, linked to `line_wrong` billed 2500 cents. `evt_control` occurs `2026-07-01T01:00:00Z`, arrives at `01:05:00Z`, quantity 1000, linked to `line_correct` billed 1500 cents. Both lines belong to `demo_issuer/inv_jul_001`, issued `2026-07-02T09:00:00Z`.

Reconciliation returns `line_wrong: wrong_rate, rate_new, expected_minor=1875, difference_minor=-625, finding_id=f_wrong`; `line_correct: matched, rate_new, expected_minor=1500, difference_minor=0`. Aggregate `issued_minor=4000`, `expected_minor=3375`, `difference_minor=-625`. Evidence must identify the source rows and hashes, rate interval, occurrence/arrival distinction, and arithmetic. With `export_rate_id=rate_old`, it may say the retired version is confirmed by export provenance; without it, use inferred wording.

### Done when

- Fresh-database migrations enforce source-key uniqueness, immutable-source policy, valid intervals, and nonoverlap; the seed loads with no manual edits.
- The four API contracts return the exact fixture values above and documented error codes. The correct-rate control has no finding. No blocked input creates a price finding.
- Automated tests execute the incorrect/correct/boundary, exact and conflicting duplicate, overlapping rate, missing/ambiguous rate, mismatch, late arrival, out-of-order, and equivalent replay rows in the verification record. A real PostgreSQL integration test confirms the exclusion constraint.
- Repeated imports and reconciliation preserve source rows and economic outputs. Evidence distinguishes confirmed provenance from inference. Issued line bytes/digests and billed cents never change.
- The next slice can add proposal/decision/adjustment tables and endpoints from the architecture without changing the import identities, finding scope, sign convention, or money representation.

Before starting, settle only operational choices that do not alter the economic contract: pinned dependency versions, migration runner, test runner, and authentication adapter for the subsequent approval slice. Synthetic IDs are fixture labels; production IDs can be generated opaque strings while the source uniqueness keys remain stable.


## Phase 11 delivery update

Container, local Compose, request-boundary limits, database migration workflow, backup/restore scripts, SBOM generation, and security-scan workflow are described in [Phase 11 production delivery](PHASE11_PRODUCTION_DELIVERY.md). Neon schemas are prepared on separate staging and default production branches; the current Neon plan prevents production-branch protection. Vercel remains SSO protected; hosted Auth0 and database credentials are not connected yet.
