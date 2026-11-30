# Step 4 Verification

**Status: incomplete.** The canonical browser flow passed against the local FastAPI/PostgreSQL service, including reload and replay. The strict backend suite did not produce a final result: an automatic execution review blocked continued access after it detected an unexpected outbound HTTPS telemetry request with an unknown host payload. Do not count Step 4 as complete until the required PostgreSQL checks, including concurrent approval, have a successful zero-skip run.

## Environment and commands

- Runner: local Windows PowerShell workspace; Chrome desktop browser.
- Database: a fresh local PostgreSQL 18.4 cluster listening on TCP `127.0.0.1:55432`, with separate disposable databases `billing_step4_demo` and `billing_step4_test`.
- The ignored local `work/step4-postgres/db-env.ps1` supplies the two connection settings. Credentials and full connection URLs are intentionally omitted from this record and command output.
- Preflight confirmed TCP reachability, distinct database names, `REQUIRE_POSTGRES_TESTS=1`, and `NO_LOOPBACK` unset.
- The canonical seed had already been loaded into the demo database; the browser read the resulting records through the normal API. The strict run invoked the migration runner against the test database before starting pytest.

Commands used for strict verification:

```powershell
. .\work\step4-postgres\db-env.ps1
$env:REQUIRE_POSTGRES_TESTS = '1'
Remove-Item Env:NO_LOOPBACK -ErrorAction SilentlyContinue
$env:DATABASE_URL = $env:TEST_DATABASE_URL
.\.venv\Scripts\python.exe -m scripts.migrate
.\.venv\Scripts\python.exe -m pytest -q
```

The demo and static server were launched using the project README commands with the disposable demo database selected:

```powershell
. .\work\step4-postgres\db-env.ps1
.\.venv\Scripts\python.exe -m scripts.migrate
.\.venv\Scripts\python.exe -m scripts.seed
.\.venv\Scripts\python.exe -m uvicorn billing.app:app --host 127.0.0.1 --port 8000
py -3.12 -m http.server 4173 --bind 127.0.0.1
```

The browser was opened at `http://127.0.0.1:4173/prototype/` and connected to `http://127.0.0.1:8000` with the local synthetic reviewer adapter. The token was entered in the connection dialog, held in page memory, and re-entered after full reload; it was not stored by the app.

## Observed browser results

| Check | Result |
| --- | --- |
| `line_wrong` reconciliation | **Pass.** `rate_new` selected; billed `2500` cents; expected `1875`; expected minus billed `-625`; finding `f_wrong`. |
| `line_correct` control | **Pass.** `matched`, no finding; billed and expected `1500` cents; difference `0`. |
| Pricing evidence | **Pass.** Occurred at `2026-07-01T00:05:00Z`, arrived at `2026-07-03T12:00:00Z`; `occurred_at` selected `rate_new`. Export provenance was labeled confirmed. The deterministic investigator response cited existing evidence. |
| Proposal preview | **Pass.** Proposal `p_wrong` showed `-625` cents; issued total `4000`; net after adjustment `3375`. |
| Approval | **Pass.** Decision `7d6d8ee0-6032-4cda-84cc-2df2429d30a8` committed adjustment `adj_wrong` for `-625` cents. |
| Reload | **Pass.** A full browser reload cleared the in-memory token. After reconnecting, the dashboard recovered the persisted approval and adjustment from the invoice read API. |
| Input replay and approval retry | **Pass.** All seven source records returned `duplicate`; reconciliation totals stayed unchanged; retry with a fresh request key returned `adj_wrong`; API snapshot reported one approved adjustment. |
| Issued versus net amount | **Pass.** The issued invoice stayed at `4000` cents; net after the separate adjustment was `3375` cents. |

The actual browser path was viewed at desktop Chrome window size `1054 × 809` and at a narrow responsive width using Chrome 200% zoom (approximately `527` CSS pixels; the prototype's `max-width:700px` layout applied). Narrow line items rendered as labeled cards. Keyboard `Tab` navigation displayed the blue visible-focus outline on the refresh control. The evidence digest wrapped within its card after a CSS fix. There was no physical mobile device check.

## Automated checks and blockers

| Check | Result |
| --- | --- |
| JavaScript syntax | **Pass.** `node --check prototype/app.js` after the final scenario-label edit. |
| PostgreSQL strict preflight | **Pass.** TCP connectivity and isolated demo/test database names were confirmed; strict flag was set and `NO_LOOPBACK` unset. |
| Test database migration | **Pass.** The migration command returned control to the chained pytest command, so its exit status was zero. |
| Pytest suite | **Blocked / incomplete.** Pytest began and printed `..`, but the execution review then blocked continued test-process access because it detected an unexpected HTTPS telemetry request to an unapproved external host. The host and request payload were not surfaced. No final pytest summary is available; pass, fail, and skip totals cannot be reported, and zero required skips is not verified. |
| Reviewer 403 and stale-conflict recovery | **Unverified in this run.** Existing tests cover importer denial (`403`) and stale evidence (`409`); the strict test process did not reach a final summary. |
| Independent-session concurrent approvals | **Unverified in this run.** The existing PostgreSQL test uses two overlapping requests with distinct keys and separate `TestClient` sessions, then asserts one decision, adjustment, and approval audit entry. No completed result is available. |
| Live external AI provider | **Not run.** The browser used the deterministic substitute. Live provider verification requires configured provider credentials and remains separate from the deterministic endpoint test. |

The execution review explicitly rejected a further read of the running test process and instructed not to bypass the rejection with another command or indirect execution. The user has instructed that the unexpected outbound HTTPS request remain unapproved. No approval request is pending and no retry was attempted. Backend authorization, stale conflict, concurrent approval, and overall zero-skip acceptance remain open.

## Follow-up browser checks requested 2026-11-22

The user supplied an existing Linux backend suite result of **12 passed, 0 failed, 0 skipped**. This is recorded as a previously reported result; it was not rerun during this follow-up.

The fresh local demo database `billing_step4_demo` was recreated on the disposable PostgreSQL cluster at `127.0.0.1:55432`, and `python -m scripts.migrate` applied `001_initial.sql`. The canonical seed did not complete: its first `/v1/imports` request received HTTP 500 because the FastAPI process could not connect to PostgreSQL (`ConnectionRefusedError`).

An automatic execution review then blocked access to the running PostgreSQL process after detecting an unexpected HTTPS telemetry request to an unapproved external host. The host and payload were not disclosed. The user explicitly instructed that this request remain unapproved; no retry, alternate transport, or indirect execution was attempted.

Because the canonical seed was not loaded, the importer 403 check, stale-proposal 409 browser interception, reviewer reconnection, refreshed proposal confirmation, and final single-adjustment check were **not run** in this follow-up. The earlier browser observations above cover the happy-path approve/reload/replay flow, not these two requested authorization and stale-conflict checks.

## Mocked browser response attempt (no PostgreSQL) — 2026-11-22

The prototype was opened in the local in-app browser with synthetic invoice and proposal responses from a local mock server. The mock supplied the canonical line amounts and a proposed `p_wrong`; this setup did not start FastAPI, connect to PostgreSQL, or use a real reviewer credential. The dashboard rendered the invoice (`line_wrong`: 2500 billed, 1875 expected, -625 difference; `line_correct`: matched) and the adjustment review (`p_wrong`, -625).

| Browser check with mocked response | Observed result |
| --- | --- |
| Approval receives mocked `403 forbidden` | **Blocked / not passed.** After clicking Approve, the dashboard displayed `Network error · network_error` rather than the reviewer-required `403` message. The browser did not confirm receipt of the mocked 403, so this does not verify the UI behavior. |
| Approval receives `409 stale_proposal`, refreshes the current proposal, and waits for a second click | **Not run.** The unexpected HTTPS request and automatic review block recurred while attempting to inspect the mock-server session. Following the instruction to stop, no further browser or server inspection was attempted. The UI's refresh, explicit reconfirmation, and refreshed-hash submission remain unverified. |

No database or API demo command was run during this mocked-response attempt. The separate live browser checks remain pending under the Step 4 completion gate. The user's previously reported Linux result of 12 passed, 0 failed, and 0 skipped remains an earlier result and was not rerun here.

## Step 4 gate

**Not cleared.** The earlier browser happy path and responsive checks passed. The reported Linux result of 12 passed, 0 failed, and 0 skipped is not accompanied by a run log or URL in this workspace. The live browser checks were blocked before seeding by the database connection failure. The mocked browser attempt loaded the synthetic invoice, but did not verify the mocked 403 response; the stale-proposal UI check was stopped after the automatic review block recurred.

## Close-gate evidence audit — 2026-11-22

No database, API, browser, or test run was started for this audit. The blocked sessions were not inspected or retried, and the unexpected outbound HTTPS request remains unapproved.

| Gate | Evidence reviewed | Status and first missing observation |
| --- | --- | --- |
| Reviewer-only approval UI | `prototype/app.js` maps HTTP 403 `forbidden` responses to the reviewer-required alert. The previous mocked attempt rendered the invoice and pending proposal, but approval displayed `Network error · network_error`. | **Open.** No HTTP response status/body reached the browser UI in the mocked attempt. A live browser capture of HTTP 403 plus the reviewer-required alert and a before/after decision and adjustment count is still needed. The network error means the fetch rejection path ran; its cause is not established. |
| Stale-proposal recovery UI | Source inspection shows that HTTP 409 `stale_proposal` calls `loadInvoice`, returns to review, renders a reconfirmation notice, and builds the next decision body from the selected proposal hash. | **Open.** No browser observation exists for the 409 response, refreshed proposal details/hash, absence of an automatic second decision request, or the hash sent after the reviewer clicks again. A live run must also show one resulting adjustment. |
| Strict PostgreSQL suite and concurrency | `tests/conftest.py` requires `TEST_DATABASE_URL` and rejects `NO_LOOPBACK=1` when `REQUIRE_POSTGRES_TESTS=1`. The workflow sets strict mode, leaves `NO_LOOPBACK` unset, and fails the job if pytest reports skips. `test_concurrent_approval_independent_sessions` uses overlapping requests through separate `TestClient` instances with distinct request keys and asserts one approval record, adjustment, and approval audit row. | **Open.** These files prove configuration and assertions, not execution. No Linux log, JUnit result, CI run URL, or commit identifier for the reported 12-test run is available locally. The workspace has no usable `.git` repository or remote, so that result cannot be tied to the current source snapshot. Needed: an authorized clean Linux run of the current revision with its revision ID, strict command/environment, zero-skip summary, and passing concurrency test output. |

The only available mention of the Linux **12 passed, 0 failed, 0 skipped** result is the earlier user-reported summary recorded above; it does not show whether `REQUIRE_POSTGRES_TESTS=1` was active, which revision ran, or whether `test_concurrent_approval_independent_sessions` was among the passing tests. `docs/STEP2_VERIFICATION.md` instead records the latest local suite as 1 passed, 10 skipped, 0 failed and a later strict preflight that collected zero tests because `TEST_DATABASE_URL` was missing. The workflow file is prepared configuration, not a CI result.

No confirmed code defect was found by source inspection, so no application code was changed. The first unresolved dependency for the live UI checks is an authorized seeded API/database run whose browser network response and persisted ledger state can be observed. The first unresolved dependency for strict verification is an authorized Linux run tied to an identifiable revision with complete CI output. Until those observations exist, Step 4 remains open.

## Final evidence collection precondition check - 2026-11-22

No live browser or PostgreSQL execution was attempted. The billing files and prepared workflow are present in this workspace, but the checkout has no `.git` metadata, commit identifier, or configured remote. The permitted `C:\workspace` location does not contain a second checkout. The earlier Linux `12 passed, 0 failed, 0 skipped` result has no accessible run URL or raw log here, and therefore cannot establish the revision, strict environment, or concurrency-test result. Previously blocked sessions were left untouched; the unexpected HTTPS request remains unapproved.

| Requested check | Result for this attempt | Exact missing dependency |
| --- | --- | --- |
| Strict PostgreSQL suite | **Not run.** The workflow and named concurrency test were inspected, but there is no execution evidence for the current source snapshot. | An identifiable Git revision and an authorized Linux runner/repository that can run the workflow with a disposable PostgreSQL service and retain the final job log. The run must show `REQUIRE_POSTGRES_TESTS=1`, `NO_LOOPBACK` unset, zero skips/failures, and `test_concurrent_approval_independent_sessions` passing its ledger assertions. |
| Reviewer-only approval in the live dashboard | **Not run.** The earlier mock browser attempt showed a generic network error; the earlier live seed attempt could not connect to PostgreSQL. | An authorized live API/browser environment with a seeded pending proposal, synthetic importer credential, and observable pre/post decision and adjustment counts. The missing first observation is an HTTP `403 forbidden` response received by the browser. |
| Stale-proposal recovery in the live dashboard | **Not run.** No live `409 stale_proposal` response or refreshed proposal was captured. | The same authorized seeded API/browser environment plus a supported way to make the loaded proposal stale. Evidence must include the 409 response, refreshed hash/details, no second request before confirmation, the refreshed hash on the second click, and exactly one persisted adjustment. |

Step 4 remains **open**. No database, API, browser, or test process was started for this precondition check, and no application code was changed.

## CI run discovery and final check status - 2026-11-22

I searched the local verification records and outputs first. They contain no Linux job log, JUnit report, run URL, or commit ID for the reported 12-test result. The recorded summary remains user-reported only; `docs/STEP2_VERIFICATION.md` records the last available local full-suite result as 1 passed, 10 skipped, 0 failed, followed by a strict preflight failure before collection.

The connected GitHub account exposes `mrabishekraj2004-cpu/aegis-ai-gateway` and `mrabishekraj2004-cpu/abishek-ai-portfolio`; neither is the billing repository. Searching those repositories for `test_concurrent_approval_independent_sessions` and `backend-verification.yml` returned no matches, and the installed-repository search for “Usage Billing Reconciliation” returned no repository. I did not dispatch a workflow on either unrelated repository. Codex managed-project discovery failed with a tool request error; I did not retry that blocked path.

The available source workspace contains `billing/app.py` and `.github/workflows/backend-verification.yml` but no `.git` metadata, commit ID, or remote. No actual billing Git repository is open in Codex, and no authorized Linux runner for it is available. Therefore there is no CI result URL or log to attach, and no run evidence can be attributed to the current source revision.

| Final check | Result | First unresolved dependency |
| --- | --- | --- |
| Strict PostgreSQL suite | **Not run.** No identifiable billing repository/revision or authorized Linux runner was available. | Open the actual billing Git repository in Codex or connect its user-controlled GitHub repository, with Actions access and a disposable PostgreSQL service. The run must expose its commit, strict flags, zero-failure/zero-skip summary, and passing `test_concurrent_approval_independent_sessions` ledger assertions. |
| Importer approval in live dashboard | **Not run.** No live seeded database or browser API was started. | The same authorized live environment with a seeded pending proposal and synthetic importer credential; then capture browser HTTP `403 forbidden`, the alert, and unchanged decision/adjustment counts. |
| Stale proposal in live dashboard | **Not run.** No live `409` flow was started. | The same authorized live environment with a reviewer credential and supported stale-proposal setup; then capture the refreshed proposal, explicit second click, refreshed hash request, and one persisted adjustment. |

Previously blocked processes and sessions remain untouched. The unexpected outbound HTTPS request remains unapproved. Step 4 remains **open**; no database, API, browser, or test execution was performed during this search, and the earlier browser happy-path results remain preserved above.
