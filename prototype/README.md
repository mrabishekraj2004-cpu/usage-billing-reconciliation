# Reviewer prototype

This is a dependency-free dashboard for the synthetic FastAPI/PostgreSQL demo. It reads the canonical fixture from the project root and calls the local backend. It does not store the bearer token in browser storage; a browser reload requires reconnecting.

## Run locally

Start PostgreSQL, apply the migration, start FastAPI, and load the canonical seed using the project-root commands in `../README.md`. Set `$env:BILLING_AUTH_MODE='local'` in the terminal before starting FastAPI and before running the seed command; synthetic bearer tokens are disabled in the default `oidc` mode. Then, from the project root in a second PowerShell terminal, run:

```powershell
py -3.12 -m http.server 4173 --bind 127.0.0.1
```

Open <http://127.0.0.1:4173/prototype/>. Stop the server with `Ctrl+C`. Use the default API URL `http://127.0.0.1:8000` and enter the local reviewer bearer token in the connection dialog. It remains in page memory only. Serving `.` as the static root is required so the canonical fixture at `/fixtures/canonical.json` can be replayed. Opening the HTML file directly shows the disconnected shell but cannot access the fixture/API due browser origin restrictions.

For a hosted deployment, the same FastAPI app serves the dashboard and API on one Vercel origin and uses Auth0 Authorization Code with PKCE. See [the provider setup](../docs/STEP5_PROVIDER_SETUP.md); do not set `BILLING_AUTH_MODE=local` on a hosted deployment.

## Walkthrough

1. Connect to the API. On **Invoice**, locate `line_wrong`: $25.00 billed, $18.75 expected, and -$6.25 difference. The matched `line_correct` control remains visible.
2. Select **View evidence**. Compare `rate_old` and `rate_new`; occurrence time `2026-07-01T00:05:00Z` selects `rate_new`. Arrival at `2026-07-03T12:00:00Z` explains the late event but does not select the rate.
3. Inspect the provenance label and the deterministic investigator's cited records, then preview the adjustment.
4. Approve the -$6.25 proposal. The decision screen keeps the issued total at $40.00 and shows $33.75 net after the separate adjustment `adj_wrong`.
5. Select **Replay inputs + reconciliation**. The UI reimports the canonical groups, then uses reconciliation, invoice snapshot, and approval retry responses to show duplicate dispositions, unchanged findings/totals, the same adjustment ID, and the server-reported adjustment count.

On a browser reload, connect again to recover persisted proposal and decision state. An importer token can inspect/reconcile and preview, but the API will reject approval with 403. Stale digests/hashes are refreshed and require a new reviewer confirmation; network errors leave the committed server state unchanged.
