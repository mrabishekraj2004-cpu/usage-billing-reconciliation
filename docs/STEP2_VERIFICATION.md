# Step 2 verification record

Status: **incomplete** on 2026-11-22. No authorized runner with PostgreSQL connectivity is available to this workspace, so the PostgreSQL-backed API suite and end-to-end demo did not run.

## Runner and connection investigation

- The working directory is not a Git repository and has no configured remote. The same-named public repository found earlier belongs to a different account and was read-only; it is not this checkout and was not used. A local workflow has now been added at .github/workflows/backend-verification.yml, but there is no authorized remote to trigger it from.
- Codex project and cloud-runner discovery both returned a Codex app tool request failure. The connected GitHub account exposes only two unrelated owned repositories; no eligible CI run was available.
- The project run command reads TEST_DATABASE_URL; the integration fixture skips when that variable is absent (pytest.skip with message "TEST_DATABASE_URL absent; PostgreSQL integration not executed"). It copies the value to DATABASE_URL for API database calls. asyncpg is configured with an explicit 127.0.0.1 host in the attempted local DSN, so this is PostgreSQL TCP, not a Unix socket. On Windows, hostless asyncpg/PostgreSQL URLs also select TCP localhost; PostgreSQL named pipes are not used by this app.
- NO_LOOPBACK=1 separately skips the in-process API auth test. Without that switch, the Windows asyncio Proactor loop blocks while creating its internal self-pipe (socket.accept in socket.py via _make_self_pipe); this is a Windows socket-pair problem, not a Unix socket failure.
- At the initial check, attempting Docker returned a failure to connect to dockerDesktopLinuxEngine because the named pipe was absent. pg_isready to localhost:5432 returned no response. PostgreSQL 18 binaries were available and a local cluster was initialized; a server started in that sandbox, but psql to 127.0.0.1:55432 and :55433 failed with Permission denied (0x0000271D/10013). Thus the earlier blocking database error was TCP access denied; no Unix-domain socket attempt occurred.
- Recovery attempts: started Docker (daemon unavailable); initialized and ran the installed PostgreSQL server; tried loopback ports 55432/55433; checked default port 5432; tried FastAPI TestClient and a minimal TestClient; used PostgreSQL standalone mode to validate migration and rate exclusion. The required API/database path remains unavailable.
- Smallest environment change: run this checkout on a runner that permits local socket pairs and loopback TCP to a disposable PostgreSQL 16+ service, supplies TEST_DATABASE_URL, and has the pinned dependencies installed. A Linux CI runner with a PostgreSQL service is suitable. This checkout has no configured CI to dispatch.

The test suite now supports REQUIRE_POSTGRES_TESTS=1: session startup fails if TEST_DATABASE_URL is absent or the PostgreSQL TCP preflight fails, with DSN and driver details redacted. The README uses this strict mode for the required verification command.

## Executed checks

Commands run in this workspace:

- .\.venv\Scripts\python.exe -m compileall -q billing scripts tests — exit 0.
- Set NO_LOOPBACK=1 and run .\.venv\Scripts\python.exe -m pytest -q -rs — 1 passed, 10 skipped, 0 failed.
- Set REQUIRE_POSTGRES_TESTS=1, unset TEST_DATABASE_URL, then run .\.venv\Scripts\python.exe -m pytest -q — exit 4 with the missing database prerequisite error before test collection.
- docker info — failed because Docker Desktop's Linux engine named pipe was absent.
- pg_isready -h localhost -p 5432 — no response. A locally initialized PostgreSQL 18 cluster was started and psql connections to 127.0.0.1 ports 55432 and 55433 were denied with Windows error 10013.
- Fed migrations/001_initial.sql and an adjacent/overlapping rate probe to PostgreSQL 18 standalone mode. Schema creation succeeded; the overlapping interval was rejected.

The README's migration runner, seed command, scripts.demo, and strict full pytest command were not run: there is no permitted PostgreSQL TCP connection, and the API test harness's local event loop cannot start in this sandbox.

| Command/check | Result |
| --- | --- |
| Python compileall for billing, scripts, tests | Pass; no syntax errors. |
| Set NO_LOOPBACK=1, then python -m pytest -q | 1 passed, 10 skipped. The passing test covers Decimal cents, old/new rate boundary, missing/ambiguous resolver branches, canonical event digest with changed arrival metadata, and PostgreSQL value conversion. Nine database tests skipped because TEST_DATABASE_URL was absent; the auth route test skipped because NO_LOOPBACK=1. |
| Set REQUIRE_POSTGRES_TESTS=1 with TEST_DATABASE_URL absent, then run pytest | Observed prerequisite failure: “REQUIRE_POSTGRES_TESTS=1 but TEST_DATABASE_URL is missing”; exit code 4 before collection. No required database test can be silently skipped. |
| PostgreSQL 18 initdb, then standalone backend fed migrations/001_initial.sql | Pass against fresh cluster: 12 public tables, 8 immutable-row triggers, one pricing exclusion constraint. This does not execute scripts/migrate.py. |
| PostgreSQL standalone adjacent and overlapping rate probe | Adjacent intervals accepted; overlap rejected by the pricing_versions exclusion constraint. |
| Docker info | Daemon unavailable. |
| Pinned dependency install | Package index DNS unavailable. Local cached packages were used for compile/unit checks; clean install unverified. |
| pg_isready/psql to local server | No response on default port 5432; TCP to ports 55432 and 55433 denied with Windows socket error 10013. A minimal FastAPI TestClient blocks while asyncio creates its internal socket pair. |

The permissive local pytest summary was **1 passed, 10 skipped, 0 failed** (one Starlette/httpx deprecation warning). The separate strict missing-database prerequisite check returned exit code 4 as intended. This is not an API verification pass.

Acceptance values are **not observed through the API**: wrong line 2500 billed/1875 expected/-625 difference and rate_new, control 1500/1500/0, invoice 4000/3375/-625, proposal p_wrong, adjustment adj_wrong, count one after replay. Integration tests assert these values but did not execute.

## Step 1 matrix mapping

| Outcome | Automated check | Executed here |
| --- | --- | --- |
| Wrong/current rate and boundary | test_decimal_rate_boundary_and_canonical_digest; test_canonical_replay_evidence_and_preservation | Unit pass; API skipped |
| Retired rate evidence and missing provenance | test_canonical_replay_evidence_and_preservation; test_mismatch_missing_rate_and_unprovenanced | Skipped |
| Correct-rate control, preview and exact totals | test_canonical_replay_evidence_and_preservation | Skipped |
| Exact/conflicting duplicates; arrival metadata | Unit digest assertion; test_duplicate_conflict_and_rate_overlap | Unit pass; integration skipped |
| Invoice/rate conflict and interval overlap | PostgreSQL standalone exclusion probe; test_duplicate_conflict_and_rate_overlap | Constraint pass; API skipped |
| Out-of-order and blocked missing event/rate | test_out_of_order_and_blocked | Skipped |
| Ambiguous resolver | test_decimal_rate_boundary_and_canonical_digest | Unit pass |
| Line/event mismatch | test_mismatch_blocks_finding | Skipped |
| Equivalent replay and invoice preservation | test_canonical_replay_evidence_and_preservation | Skipped |
| Repeated approval, terminal and scope/key conflicts | test_canonical_replay_evidence_and_preservation; test_review_auth_terminal_conflicts_and_request_keys; test_different_proposal_cannot_approve_same_scope | Skipped |
| Concurrent approval with separate sessions and one ledger/audit record | test_concurrent_approval_independent_sessions | Skipped |
| Reviewer authorization | test_api_auth_and_validation_without_database; test_review_auth_terminal_conflicts_and_request_keys | Skipped because in-process API event loop blocks |
| AI stale digest, citations and economic isolation | test_investigator_guardrails | Skipped; investigator endpoint's deterministic substitute test did not run. No live provider credentials/configuration were present; live provider verification was not run. |

## Remaining gate

## Required observations not yet available

The canonical API response, invoice snapshot before/after approval, replay count, and concurrent approval results are all unobserved. The specific integration test test_concurrent_approval_independent_sessions must run with two overlapping HTTP requests, separate TestClient/API loops and PostgreSQL sessions, and distinct request keys. The deterministic investigator API test must also run on that runner. Live-provider verification is separate and is not a Step 2 gate because only the deterministic substitute is configured; report it as unrun.

On an authorized runner, follow README.md using a fresh billing_test database and set REQUIRE_POSTGRES_TESTS=1 without NO_LOOPBACK. Run migrations, canonical seed, API demo, and the entire test suite. Inspect response values and database counts. Step 2 remains incomplete until the API demo and every required integration check pass.

## Exact local pytest commands

```powershell
$env:NO_LOOPBACK='1'
.\.venv\Scripts\python.exe -m pytest -q -rs

$env:REQUIRE_POSTGRES_TESTS='1'
Remove-Item Env:TEST_DATABASE_URL -ErrorAction SilentlyContinue
.\.venv\Scripts\python.exe -m pytest -q
$LASTEXITCODE  # observed: 4
```

## Original checkout follow-up

On reopening the original Windows checkout, the backend was present: README.md, requirements.txt, billing/app.py, migrations/001_initial.sql, fixtures/canonical.json, scripts/migrate.py, scripts/seed.py, scripts/demo.py, tests/conftest.py, and tests/test_backend.py. The workflow was missing and has now been created in this checkout. The .git directory is not a usable Git repository; git rev-parse reports “not a git repository,” and there is no remote or push authorization.

Contract comparison: README requires Python 3.12 and PostgreSQL 16+, and its local Docker command uses postgres:18. requirements.txt contains pinned FastAPI, Uvicorn, asyncpg, pytest, and httpx versions. The workflow uses Python 3.12/PostgreSQL 18 and installs requirements.txt. It applies migrations by invoking scripts.migrate against both billing_demo and billing_test, seeds billing_demo through scripts.seed, starts billing.app with Uvicorn, calls scripts.demo, and runs pytest with REQUIRE_POSTGRES_TESTS=1 and NO_LOOPBACK unset. The workflow's extra pytest -rs displays skip reasons; its shell gate fails if a skip appears.

Current local runner check: pg_isready reports that TCP localhost:5432 accepts connections, but strict preflight to billing_test fails with InvalidPasswordError (DSN and credentials redacted). This confirms a listener, not access to an authorized disposable database. Docker still cannot connect to its Linux engine named pipe. The selected Linux execution environment is unavailable. No migration, seed, API demo, or PostgreSQL test was run in this follow-up.

Local workflow validation and CI status: the workflow was created in the original checkout, but this Windows shell has no bash/actionlint validation and no authorized Git remote. There is no Linux CI URL. The previously recorded 1 passed, 10 skipped, 0 failed remains the latest test-suite result; fixture amounts and concurrent approval remain unobserved through the API against PostgreSQL.

Exact commands in this follow-up and outcomes:

- `pg_isready.exe -h localhost -p 5432` — accepting connections over TCP.
- Set `TEST_DATABASE_URL` to localhost:5432/billing_test with the demo role and `REQUIRE_POSTGRES_TESTS=1`, then run `.\.venv\Scripts\python.exe -m pytest tests\test_backend.py::test_api_auth_and_validation_without_database -q` — pytest stopped before collection with `InvalidPasswordError`; credentials and DSN were not printed.
- `docker info` — failed because the Docker Desktop Linux engine named pipe was missing.
- `git rev-parse --show-toplevel` and `git remote -v` — failed because this checkout has no usable Git repository, so no remote or push authorization can be verified.

Current check counts: 0 collected tests in the strict preflight attempt; no pass/fail/skip summary was produced. The prior full local suite remains 1 passed, 10 skipped, 0 failed. No Linux job result exists.

## Local authentication resolution attempt

The effective backend setting is DATABASE_URL, read by billing/app.py; when unset, its fallback targets TCP 127.0.0.1:55432, database postgres, role demo, with no password. scripts.migrate reads DATABASE_URL. The test fixture requires TEST_DATABASE_URL and copies it to DATABASE_URL for integration calls. README's intended Docker setup maps host port 55432 to container port 5432, uses role demo/database billing for the API, and creates a separate billing_test database. Thus the listener on host port 5432 is not the README-configured container endpoint.

No DATABASE_URL, TEST_DATABASE_URL, PGHOST, PGPORT, PGUSER, PGPASSWORD, PGPASSFILE, PGSERVICE, or PGSERVICEFILE was set. The workspace has no .env; the standard Windows PostgreSQL pgpass.conf and pg_service.conf files are absent. The README's documented synthetic demo credential was tested against the port-5432 listener using separate asyncpg host/user/password/database arguments rather than a URL; authentication still returned InvalidPasswordError. This rules out stale environment values and URI percent-encoding as explanations for that attempt. The direct test-DB preflight also returned InvalidPasswordError. pg_isready succeeds because it checks that the server accepts connections; it does not authenticate.

Read-only port probes returned ConnectionRefusedError on 55432 and 55433. Windows service enumeration failed because this sandbox cannot open the Service Control Manager, so no administrative service credential or role provisioning access is available. No role/database changes were attempted. NO_LOOPBACK remained unset. The separate strict preflight failed before pytest collection; no migrations, seed, API demo, deterministic investigator endpoint test, or concurrency test ran. Live AI provider verification is not configured and remains separate.

Specific access needed to continue: configure a locally authorized TEST_DATABASE_URL that authenticates to a dedicated disposable PostgreSQL test database and DATABASE_URL that authenticates to a separate disposable demo database, with PostgreSQL 16+ reachable over TCP. Alternatively, provide an authorized local PostgreSQL administrative session so the disposable role and databases can be provisioned. Set REQUIRE_POSTGRES_TESTS=1 and leave NO_LOOPBACK unset. Do not send passwords or full connection URLs in chat. The prepared GitHub Actions workflow remains an alternate route once this checkout is in a repository the user controls.

## Latest strict verification attempt

The current shell had neither DATABASE_URL nor TEST_DATABASE_URL set at process, user, or machine scope. The workspace has no .env, .env.local, or .env.development.local. I set REQUIRE_POSTGRES_TESTS=1 and removed NO_LOOPBACK from the process environment, then ran `.venv\Scripts\python.exe -m pytest -q`. It stopped before test collection with `REQUIRE_POSTGRES_TESTS=1 but TEST_DATABASE_URL is missing` and pytest exit code 4. No credentials or connection URLs were emitted. Per the strict-run instruction, no migration, seed, API demo, or further database attempt was made after this blocker.

This attempt collected zero tests; pass/fail/skip counts were not produced. The prior full-suite result remains 1 passed, 10 skipped, 0 failed. Step 2 is incomplete; API amounts, replay, approval concurrency, and deterministic investigator endpoint results remain unobserved against PostgreSQL. Live provider verification remains separate and unrun.
