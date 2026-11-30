# Step 4 API and frontend contract

The live dashboard is a dependency-free HTML/CSS/JavaScript app in `prototype/`. It sends requests to FastAPI and renders amounts and decisions from server responses. The API access token remains in JavaScript memory only and is not embedded in source or browser storage. During Auth0 sign-in, the PKCE verifier, state, and nonce are kept briefly in tab-scoped session storage until the callback completes. A full page reload clears the access token, after which the reviewer signs in again and the dashboard reads persisted state from PostgreSQL.

## Route map

JSON errors use `{code, message, details}`. Money is integer minor units; imported quantities and rates are decimal strings; timestamps are UTC ISO 8601.

| Screen/action | Route and request | Response used by the dashboard | Permission and errors |
| --- | --- | --- | --- |
| Connect and reconcile | `POST /v1/reconciliations` with `{issuer:"demo_issuer", invoice_id:"inv_jul_001"}` | `results[]` line status/rate/finding and `totals` issued/expected/difference/blocked count for the authenticated account's lines | Actor token (importer or reviewer); returns only the actor's account projection even when an issuer invoice contains several accounts; 401/403/404/422/network error. |
| Recover invoice after reload | `GET /v1/invoices/demo_issuer/inv_jul_001` (new read contract) | `lines[]`, `proposals[]`, `adjustments[]`, `reconciled`, and account-scoped totals including `approved_adjustment_count` and `net_minor` | Actor token; returns only rows for the actor's account; 401/404. This read returns durable decisions and the separate adjustment ledger. |
| Finding and evidence | `GET /v1/findings/{finding_id}` and `GET /v1/findings/{finding_id}/evidence` | Finding money/selected rate/digest; evidence items, event times, rate intervals, provenance label, and calculation trace | Requires a valid importer or reviewer access token and checks the finding's invoice account. Handle 401/403/404. |
| Draft investigator explanation | `POST /v1/findings/{finding_id}/investigations` with `{evidence_digest}` | `hypotheses[]` and evidence citations; provider label | Scoped importer or reviewer token; 401/403/409 stale evidence/422 invalid citation/503 unavailable. |
| Preview proposal | `POST /v1/findings/{finding_id}/proposals` with `{expected_evidence_digest}` | `proposal_id`, `proposal_hash`, status, amount, issued total, and net-after-proposal | Scoped importer or reviewer token; idempotent create-or-return also supports proposal recovery. Handle 401/403/409 stale evidence and 422 zero difference. |
| Approve or reject | `POST /v1/proposals/{proposal_id}/decisions` with `{decision, request_key, expected_proposal_hash}` | Status, decision ID, adjustment ID (null on rejection), amount | Reviewer token only; importer gets 403. Handle 409 stale proposal, request-key conflict, opposite terminal decision, or correction-scope conflict. Duplicate clicks are disabled while the request is pending. |
| Session role | `GET /v1/session` | Server-verified role and account used for dashboard actions | Any valid actor token; role is read from the API, never inferred from browser-supplied claims. |
| Replay | Importer: `POST /v1/imports` for each canonical group, then reconciliation. Reviewer: skip source writes, refresh reconciliation, and retry an approved decision with a new request key. | Importer sees duplicate import dispositions; reviewer gets stable findings/totals and the same committed adjustment. | Source writes require the scoped importer role. Decision retry requires the scoped reviewer role. Pricing rows are account-owned. No browser-side totals or pricing. |

## Reload and read-model decision

The existing proposal and decision mutation responses support idempotent recovery, but using them as reads can create a proposal or requires guessing its hash. The new `GET /v1/invoices/{issuer}/{invoice_id}` response supplies a single persisted read model with the source line results, proposal state/hash, decision IDs, approved adjustment IDs, count, and net total. The dashboard calls reconciliation first on a refresh, then this read model. This also resolves the missing invoice-detail route. No separate proposal GET route is needed for this one-invoice review flow.

The invoice, finding, and evidence reads require an actor and are limited to that actor's account. In hosted OIDC mode the API verifies the Auth0 access token and administrator-managed billing claims. Review decisions remain restricted to reviewers and the assigned account.

## Local launch

From the repository root, set `DATABASE_URL` to the disposable demo database, apply migrations, start FastAPI, and load the fixture:

```powershell
$env:BILLING_AUTH_MODE = 'local'
\.venv\Scripts\python.exe -m scripts.migrate
\.venv\Scripts\python.exe -m uvicorn billing.app:app --host 127.0.0.1 --port 8000
# In another terminal, with the same DATABASE_URL:
\.venv\Scripts\python.exe -m scripts.seed
```

Then run the static server from the root and open `/prototype/`:

```powershell
py -3.12 -m http.server 4173 --bind 127.0.0.1
```

FastAPI allows only `http://127.0.0.1:4173` and `http://localhost:4173` by default. Set `FRONTEND_ORIGINS` to a comma-separated allowlist for another origin. Enter the local reviewer token in the UI connection dialog; it is never saved to local or session storage. Use the local importer token to seed or replay source records; reviewer dashboard replay only refreshes reconciliation and retries an existing approval.

## Step 5 handoff

- Deploy the static app and FastAPI behind the chosen authenticated host and configure `FRONTEND_ORIGINS` for that site.
- Replace the synthetic bearer adapter with the deployment identity provider and account-scoped read policy.
- Use the invoice read response for the durable adjustment ledger count and the preserved issued total; do not infer either in the browser.
- Capture browser screenshots for desktop and narrow layouts after an authorized PostgreSQL-backed end-to-end run.
