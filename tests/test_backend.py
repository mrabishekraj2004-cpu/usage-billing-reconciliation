"""Contract tests. Integration cases require a disposable PostgreSQL TEST_DATABASE_URL."""
import asyncio
import copy
import csv
import json
import os
import uuid
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import asyncpg
import pytest
from fastapi.testclient import TestClient
import billing.app as billing_app
from billing.app import actor, app, charge_minor, db_value, digest, normalize, resolve_rate

from scripts.worker import run_once
from billing.workflow import record_due_escalations
from billing.config import Settings
from billing.webhooks import dispatch_next_webhook, verify_webhook_signature

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = json.loads((ROOT / "fixtures/canonical.json").read_text())
IMPORTER = {"Authorization": "Bearer synthetic-importer-token"}
REVIEWER = {"Authorization": "Bearer synthetic-reviewer-token"}
INVOICE = {"issuer": "demo_issuer", "invoice_id": "inv_jul_001"}


def test_decimal_rate_boundary_and_canonical_digest():
    assert (charge_minor("1250", "0.020000"), charge_minor("1250", "0.015000"), charge_minor("1000", "0.015000")) == (2500, 1875, 1500)
    start = datetime(2026, 7, 1, tzinfo=timezone.utc)
    rates = [{"rate_id": "rate_old", "effective_from": datetime(2026, 1, 1, tzinfo=timezone.utc), "effective_to": start},
             {"rate_id": "rate_new", "effective_from": start, "effective_to": None}]
    assert resolve_rate(rates, start)[1]["rate_id"] == "rate_new"
    assert resolve_rate(rates, start.replace(second=0))[1]["rate_id"] == "rate_new"
    assert resolve_rate(rates, datetime(2026, 6, 30, 23, 59, 59, tzinfo=timezone.utc))[1]["rate_id"] == "rate_old"
    assert resolve_rate(rates + [rates[1]], start)[0] == "blocked_ambiguous_rate"
    assert resolve_rate([], start)[0] == "blocked_missing_rate"
    event = FIXTURE[2]["records"][0]
    replay = {**event, "arrived_at": "2026-07-04T12:00:00Z"}
    assert digest({k: v for k, v in normalize("event", event).items() if k != "arrived_at"}) == digest({k: v for k, v in normalize("event", replay).items() if k != "arrived_at"})
    assert db_value("occurred_at", normalize("event", event)["occurred_at"]).tzinfo is not None
    assert str(db_value("quantity", normalize("event", event)["quantity"])) == "1250.000000"


@pytest.mark.skipif(os.getenv("NO_LOOPBACK") == "1", reason="sandbox denies asyncio socketpair and loopback")
def test_api_auth_and_validation_without_database():
    with TestClient(app) as client:
        cors = client.options("/v1/reconciliations", headers={
            "Origin": "http://127.0.0.1:4173",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        })
        assert cors.status_code == 200
        assert cors.headers["access-control-allow-origin"] == "http://127.0.0.1:4173"
        assert client.post("/v1/imports", json=FIXTURE[0]).status_code == 401
        assert client.post("/v1/imports", json={"kind": "unsupported", "records": []}, headers=IMPORTER).status_code == 422
        assert client.post("/v1/proposals/p_wrong/decisions", json={}, headers=IMPORTER).status_code == 403
        assert client.post("/v1/proposals/p_wrong/decisions", json={}, headers=REVIEWER).status_code == 422
        assert client.get("/v1/session", headers=IMPORTER).json() == {"role": "billing_importer", "account_id": "acct_demo"}
        assert client.get("/v1/session", headers=REVIEWER).json() == {"role": "billing_reviewer", "account_id": "acct_demo"}


def test_finding_evidence_invoice_and_reconciliation_are_account_scoped(client):
    seed(client)
    run(client)
    assert client.get("/v1/findings/f_wrong").status_code == 401
    assert client.get("/v1/findings/f_wrong/evidence").status_code == 401
    assert client.get("/v1/findings/f_wrong", headers=IMPORTER).status_code == 200
    assert client.get("/v1/findings/f_wrong/evidence", headers=IMPORTER).status_code == 200

    app.dependency_overrides[actor] = lambda: {
        "id": "auth0|other-account-user",
        "role": "billing_importer",
        "account": "acct_other",
    }
    try:
        finding_denied=client.get("/v1/findings/f_wrong")
        evidence_denied=client.get("/v1/findings/f_wrong/evidence")
        assert finding_denied.status_code == 404
        assert evidence_denied.status_code == 404
        assert finding_denied.json()["code"] == "finding_not_found"
        assert evidence_denied.json()["code"] == "finding_not_found"
        assert client.get("/v1/invoices/demo_issuer/inv_jul_001").status_code == 404
        assert client.post("/v1/reconciliations", json=INVOICE).status_code == 404
        assert call(client, "/v1/imports", FIXTURE[2]).status_code == 403
        assert call(client, "/v1/imports", FIXTURE[1]).status_code == 403
    finally:
        app.dependency_overrides.pop(actor, None)


def test_reviewer_cannot_import_source_records(client):
    seed(client)
    counts = """
        SELECT (SELECT count(*) FROM accounts) AS accounts,
               (SELECT count(*) FROM usage_events) AS events,
               (SELECT count(*) FROM pricing_versions) AS rates,
               (SELECT count(*) FROM issued_invoice_lines) AS invoice_lines,
               (SELECT count(*) FROM import_receipts) AS receipts,
               (SELECT count(*) FROM audit_entries) AS audit_entries,
               (SELECT count(*) FROM ledger_transactions) AS ledger_transactions,
               (SELECT count(*) FROM ledger_postings) AS ledger_postings
    """
    before = dict(asyncio.run(rows(os.environ["TEST_DATABASE_URL"], counts))[0])
    for group in FIXTURE:
        denied = call(client, "/v1/imports", group, headers=REVIEWER)
        assert denied.status_code == 403
        assert denied.json()["code"] == "forbidden"
        assert "billing_importer" in denied.json()["message"]
    after = dict(asyncio.run(rows(os.environ["TEST_DATABASE_URL"], counts))[0])
    assert after == before


def test_pricing_isolated_between_accounts_on_the_same_plan(client):
    seed(client)
    other_fixture = [
        {"kind": "account", "records": [{"account_id": "acct_other", "plan_id": "standard", "currency": "USD"}]},
        {"kind": "rate", "records": [{"rate_id": "rate_other", "account_id": "acct_other", "meter": "api_call", "currency": "USD", "effective_from": "2026-01-01T00:00:00Z", "effective_to": None, "unit_rate": "0.030000"}]},
        {"kind": "event", "records": [{"event_pk": "evt_other", "account_id": "acct_other", "source": "demo", "external_event_id": "evt_other", "meter": "api_call", "occurred_at": "2026-07-02T00:00:00Z", "arrived_at": "2026-07-02T00:01:00Z", "quantity": "1000.000000"}]},
        {"kind": "invoice_line", "records": [{"line_pk": "line_other", "issuer": "demo_issuer", "invoice_id": "inv_other", "external_line_id": "line_other", "account_id": "acct_other", "event_source": "demo", "external_event_id": "evt_other", "meter": "api_call", "quantity": "1000.000000", "currency": "USD", "billed_minor": 3000, "issued_at": "2026-07-03T00:00:00Z", "export_rate_id": "rate_other"}]},
    ]
    app.dependency_overrides[actor] = lambda: {
        "id": "auth0|other-account-importer",
        "role": "billing_importer",
        "account": "acct_other",
    }
    try:
        for group in other_fixture:
            imported = call(client, "/v1/imports", group)
            assert imported.status_code == 200, imported.text
            assert imported.json()["results"][0]["disposition"] == "accepted"
        other = client.post("/v1/reconciliations", json={"issuer": "demo_issuer", "invoice_id": "inv_other"})
        assert other.status_code == 200, other.text
        assert other.json()["results"][0]["selected_rate_id"] == "rate_other"
        assert other.json()["results"][0]["expected_minor"] == 3000
    finally:
        app.dependency_overrides.pop(actor, None)

    same_plan_accounts = asyncio.run(rows(
        os.environ["TEST_DATABASE_URL"],
        "SELECT account_id FROM accounts WHERE plan_id=$1 ORDER BY account_id",
        "standard",
    ))
    assert [row["account_id"] for row in same_plan_accounts] == ["acct_demo", "acct_other"]
    demo = run(client)
    wrong = next(item for item in demo["results"] if item["line_pk"] == "line_wrong")
    assert (wrong["selected_rate_id"], wrong["expected_minor"]) == ("rate_new", 1875)
    evidence = client.get("/v1/findings/f_wrong/evidence", headers=IMPORTER).json()
    rate_ids = {item["evidence_id"] for item in evidence["items"] if str(item["evidence_id"]).startswith("rate_")}
    assert rate_ids == {"rate_old", "rate_new"}


def test_mixed_account_invoice_is_scoped_to_each_account(client):
    seed(client)
    wrong_line = next(record for group in FIXTURE if group["kind"] == "invoice_line" for record in group["records"] if record["line_pk"] == "line_wrong")
    other_fixture = [
        {"kind": "account", "records": [{"account_id": "acct_other", "plan_id": "standard", "currency": "USD"}]},
        {"kind": "rate", "records": [{"rate_id": "rate_other", "account_id": "acct_other", "meter": "api_call", "currency": "USD", "effective_from": "2026-01-01T00:00:00Z", "effective_to": None, "unit_rate": "0.030000"}]},
        {"kind": "event", "records": [{"event_pk": "evt_other", "account_id": "acct_other", "source": "demo", "external_event_id": "evt_other", "meter": "api_call", "occurred_at": "2026-07-02T00:00:00Z", "arrived_at": "2026-07-02T00:01:00Z", "quantity": "1000.000000"}]},
        {"kind": "invoice_line", "records": [{"line_pk": "line_other", "issuer": "demo_issuer", "invoice_id": "inv_jul_001", "external_line_id": wrong_line["external_line_id"], "account_id": "acct_other", "event_source": "demo", "external_event_id": "evt_other", "meter": "api_call", "quantity": "1000.000000", "currency": "USD", "billed_minor": 3100, "issued_at": "2026-07-02T09:00:00Z", "export_rate_id": "rate_other"}]},
    ]
    app.dependency_overrides[actor] = lambda: {
        "id": "auth0|other-account-importer",
        "role": "billing_importer",
        "account": "acct_other",
    }
    try:
        for group in other_fixture:
            imported = call(client, "/v1/imports", group)
            assert imported.status_code == 200, imported.text
            assert imported.json()["results"][0]["disposition"] == "accepted"

        reconciliation = client.post("/v1/reconciliations", json=INVOICE)
        assert reconciliation.status_code == 200, reconciliation.text
        assert len(reconciliation.json()["results"]) == 1
        assert reconciliation.json()["totals"]["issued_minor"] == 3100
        assert reconciliation.json()["results"][0]["expected_minor"] == 3000

        snapshot = client.get("/v1/invoices/demo_issuer/inv_jul_001")
        assert snapshot.status_code == 200, snapshot.text
        assert [line["line_pk"] for line in snapshot.json()["lines"]] == ["line_other"]
        assert snapshot.json()["totals"]["issued_minor"] == 3100
        finding_id = snapshot.json()["lines"][0]["finding_id"]
        finding = client.get(f"/v1/findings/{finding_id}")
        proposal = client.post(
            f"/v1/findings/{finding_id}/proposals",
            json={"expected_evidence_digest": finding.json()["evidence_digest"]},
        )
        assert proposal.status_code == 200, proposal.text
        assert proposal.json()["issued_minor"] == 3100
    finally:
        app.dependency_overrides.pop(actor, None)

    demo = run(client)
    assert demo["totals"]["issued_minor"] == 4000
    demo_snapshot = client.get("/v1/invoices/demo_issuer/inv_jul_001", headers=IMPORTER)
    assert [line["line_pk"] for line in demo_snapshot.json()["lines"]] == ["line_correct", "line_wrong"]
    assert demo_snapshot.json()["totals"]["issued_minor"] == 4000


def _create_legacy_pricing_schema(url, accounts, rates, *, include_committed_approval=False):
    schema = "migration_" + uuid.uuid4().hex

    async def create():
        admin = await asyncpg.connect(url)
        try:
            await admin.execute(f'CREATE SCHEMA "{schema}"')
        finally:
            await admin.close()
        conn = await asyncpg.connect(url, server_settings={"search_path": f"{schema},public"})
        try:
            await conn.execute((ROOT / "migrations/001_initial.sql").read_text(encoding="utf-8"))
            for account_id, plan_id in accounts:
                await conn.execute(
                    "INSERT INTO accounts(account_id,plan_id,currency,payload_digest) VALUES($1,$2,'USD',$3)",
                    account_id, plan_id, digest([account_id, plan_id]),
                )
            for rate in rates:
                await conn.execute(
                    """INSERT INTO pricing_versions(rate_id,plan_id,meter,currency,effective_from,effective_to,unit_rate,payload_digest)
                       VALUES($1,$2,$3,$4,$5,$6,$7,$8)""",
                    rate["rate_id"], rate["plan_id"], rate["meter"], rate["currency"],
                    db_value("effective_from", rate["effective_from"]),
                    db_value("effective_to", rate["effective_to"]),
                    Decimal(rate["unit_rate"]), digest(rate),
                )
            if include_committed_approval:
                tables = {"event": "usage_events", "invoice_line": "issued_invoice_lines"}
                for kind in ("event", "invoice_line"):
                    group = next(group for group in FIXTURE if group["kind"] == kind)
                    for record in group["records"]:
                        data = normalize(kind, record)
                        economic = {key: value for key, value in data.items() if key != "arrived_at"}
                        columns = list(data) + ["payload_digest"]
                        placeholders = ",".join(f"${index}" for index in range(1, len(columns) + 1))
                        await conn.execute(
                            f"INSERT INTO {tables[kind]}({','.join(columns)}) VALUES({placeholders})",
                            *(db_value(field, value) for field, value in data.items()), digest(economic),
                        )

                wrong_line = next(record for group in FIXTURE if group["kind"] == "invoice_line" for record in group["records"] if record["line_pk"] == "line_wrong")
                late_event = next(record for group in FIXTURE if group["kind"] == "event" for record in group["records"] if record["event_pk"] == "evt_late")
                new_rate = next(rate for rate in rates if rate["rate_id"] == "rate_new")
                line_data = normalize("invoice_line", wrong_line)
                event_data = normalize("event", late_event)
                line_digest = digest(line_data)
                event_digest = digest({key: value for key, value in event_data.items() if key != "arrived_at"})
                expected_minor = charge_minor(line_data["quantity"], new_rate["unit_rate"])
                difference_minor = expected_minor - line_data["billed_minor"]
                evidence_digest = digest([line_digest, event_digest, digest(new_rate), line_data["billed_minor"], expected_minor])
                correction_scope = "line_wrong:WRONG_RATE"
                correction_key = digest([correction_scope, line_data["currency"], line_data["billed_minor"], expected_minor])
                proposal_hash = digest([correction_key, difference_minor])
                await conn.execute(
                    """INSERT INTO reconciliation_results(line_pk,status,selected_rate_id,expected_minor,billed_minor,difference_minor,input_digest)
                       VALUES('line_wrong','wrong_rate','rate_new',$1,2500,$2,$3),
                             ('line_correct','matched','rate_new',1500,1500,0,$4)""",
                    expected_minor, difference_minor, digest("legacy reconciliation"), digest("legacy control"),
                )
                await conn.execute(
                    """INSERT INTO findings(finding_id,line_pk,rule_code,event_pk,rate_id,billed_minor,expected_minor,difference_minor,evidence_digest)
                       VALUES('f_wrong','line_wrong','WRONG_RATE','evt_late','rate_new',2500,$1,$2,$3)""",
                    expected_minor, difference_minor, evidence_digest,
                )
                await conn.execute(
                    """INSERT INTO adjustment_proposals(proposal_id,finding_id,correction_key,correction_scope,amount_minor,currency,billed_minor,expected_minor,proposal_hash,status)
                       VALUES('p_wrong','f_wrong',$1,$2,$3,'USD',2500,$4,$5,'approved')""",
                    correction_key, correction_scope, difference_minor, expected_minor, proposal_hash,
                )
                await conn.execute(
                    """INSERT INTO approval_records(decision_id,proposal_id,decision,reviewer,request_key,proposal_hash)
                       VALUES('decision_legacy','p_wrong','approved','auth0|legacy-reviewer','legacy-migration-approval',$1)""",
                    proposal_hash,
                )
                await conn.execute(
                    """INSERT INTO approved_adjustments(adjustment_id,proposal_id,decision_id,correction_scope,amount_minor,currency)
                       VALUES('adj_wrong','p_wrong','decision_legacy',$1,$2,'USD')""",
                    correction_scope, difference_minor,
                )
                await conn.execute(
                    """INSERT INTO audit_entries(audit_id,actor,action,subject,payload_digest,correlation_id)
                       VALUES('audit_legacy','auth0|legacy-reviewer','decision_approved','p_wrong',$1,'legacy-migration-approval')""",
                    proposal_hash,
                )
        finally:
            await conn.close()

    asyncio.run(create())
    return schema


def _drop_test_schema(url, schema):
    async def drop():
        conn = await asyncpg.connect(url)
        try:
            await conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        finally:
            await conn.close()

    asyncio.run(drop())


def _migration_test_url():
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL absent; PostgreSQL migration regression not executed")
    if "test" not in url.rsplit("/", 1)[-1].split("?", 1)[0]:
        pytest.fail("TEST_DATABASE_URL must name a disposable database containing 'test'")
    return url


def test_rate_reimport_after_001_to_002_migration_preserves_review_ledger(client, monkeypatch):
    url = _migration_test_url()
    legacy_rates = [
        {"rate_id": "rate_old", "plan_id": "standard", "meter": "api_call", "currency": "USD", "effective_from": "2026-01-01T00:00:00Z", "effective_to": "2026-07-01T00:00:00Z", "unit_rate": "0.020000"},
        {"rate_id": "rate_new", "plan_id": "standard", "meter": "api_call", "currency": "USD", "effective_from": "2026-07-01T00:00:00Z", "effective_to": None, "unit_rate": "0.015000"},
    ]
    assert [digest(rate) for rate in legacy_rates] != [
        digest(normalize("rate", rate)) for rate in FIXTURE[1]["records"]
    ]
    schema = _create_legacy_pricing_schema(
        url,
        [("acct_demo", "standard")],
        legacy_rates,
        include_committed_approval=True,
    )

    async def read_review_state():
        conn = await asyncpg.connect(url, server_settings={"search_path": f"{schema},public"})
        try:
            finding = await conn.fetchrow("SELECT evidence_digest FROM findings WHERE finding_id='f_wrong'")
            proposal = await conn.fetchrow("SELECT proposal_hash,status FROM adjustment_proposals WHERE proposal_id='p_wrong'")
            approval = await conn.fetchrow("SELECT decision_id,proposal_id,decision,request_key,proposal_hash FROM approval_records WHERE proposal_id='p_wrong'")
            adjustment = await conn.fetchrow("SELECT adjustment_id,proposal_id,decision_id,correction_scope,amount_minor,currency FROM approved_adjustments WHERE proposal_id='p_wrong'")
            approved_audits = await conn.fetchval("SELECT count(*) FROM audit_entries WHERE action='decision_approved' AND subject='p_wrong'")
            return {
                "evidence_digest": finding["evidence_digest"],
                "proposal": dict(proposal),
                "approval": dict(approval),
                "adjustment": dict(adjustment),
                "approved_audits": approved_audits,
            }
        finally:
            await conn.close()

    before_migration = asyncio.run(read_review_state())

    async def upgrade():
        conn = await asyncpg.connect(url, server_settings={"search_path": f"{schema},public"})
        try:
            async with conn.transaction():
                await conn.execute((ROOT / "migrations/002_account_owned_pricing.sql").read_text(encoding="utf-8"))
                await conn.execute((ROOT / "migrations/003_versioned_pricing.sql").read_text(encoding="utf-8"))
                # Exercise the current API against the complete schema under test.
                await conn.execute((ROOT / "migrations/004_bitemporal_reconciliation.sql").read_text(encoding="utf-8"))
                await conn.execute((ROOT / "migrations/005_double_entry_journal.sql").read_text(encoding="utf-8"))
                await conn.execute((ROOT / "migrations/006_async_pipeline.sql").read_text(encoding="utf-8"))
                await conn.execute((ROOT / "migrations/007_versioned_rules_approvals.sql").read_text(encoding="utf-8"))
                await conn.execute((ROOT / "migrations/008_signed_webhooks.sql").read_text(encoding="utf-8"))
        finally:
            await conn.close()

    async def open_migrated_schema():
        return await asyncpg.connect(url, server_settings={"search_path": f"{schema},public"})

    try:
        asyncio.run(upgrade())
        assert asyncio.run(read_review_state()) == before_migration
        monkeypatch.setattr("billing.routes.acquire_connection", lambda _: open_migrated_schema())
        imported = call(client, "/v1/imports", FIXTURE[1])
        assert imported.status_code == 200, imported.text
        assert [result["disposition"] for result in imported.json()["results"]] == ["duplicate", "duplicate"]
        changed = copy.deepcopy(FIXTURE[1])
        changed["records"][0]["unit_rate"] = "0.021000"
        conflict = call(client, "/v1/imports", changed)
        assert conflict.status_code == 200, conflict.text
        assert [result["disposition"] for result in conflict.json()["results"]] == ["conflict", "duplicate"]

        reconciliation = client.post("/v1/reconciliations", json=INVOICE, headers=IMPORTER)
        assert reconciliation.status_code == 200, reconciliation.text
        assert reconciliation.json()["totals"]["difference_minor"] == -625
        finding = client.get("/v1/findings/f_wrong", headers=IMPORTER)
        evidence = client.get("/v1/findings/f_wrong/evidence", headers=IMPORTER)
        assert finding.status_code == 200 and evidence.status_code == 200
        assert finding.json()["evidence_digest"] == before_migration["evidence_digest"]
        assert evidence.json()["evidence_digest"] == before_migration["evidence_digest"]

        snapshot = client.get("/v1/invoices/demo_issuer/inv_jul_001", headers=IMPORTER)
        assert snapshot.status_code == 200, snapshot.text
        assert snapshot.json()["proposals"][0]["status"] == "approved"
        assert snapshot.json()["proposals"][0]["decision_id"] == "decision_legacy"
        assert [item["adjustment_id"] for item in snapshot.json()["adjustments"]] == ["adj_wrong"]
        assert snapshot.json()["totals"]["approved_adjustment_count"] == 1

        retried = client.post(
            "/v1/proposals/p_wrong/decisions",
            json={"decision": "approve", "request_key": "post-migration-replay", "expected_proposal_hash": before_migration["proposal"]["proposal_hash"]},
            headers=REVIEWER,
        )
        assert retried.status_code == 200, retried.text
        assert (retried.json()["decision_id"], retried.json()["adjustment_id"]) == ("decision_legacy", "adj_wrong")
        assert asyncio.run(read_review_state()) == before_migration
    finally:
        _drop_test_schema(url, schema)


def test_ambiguous_legacy_pricing_migration_rolls_back(client):
    url = _migration_test_url()
    legacy_rate = {"rate_id": "rate_shared", "plan_id": "standard", "meter": "api_call", "currency": "USD", "effective_from": "2026-01-01T00:00:00Z", "effective_to": None, "unit_rate": "0.020000"}
    schema = _create_legacy_pricing_schema(
        url,
        [("acct_demo", "standard"), ("acct_other", "standard")],
        [legacy_rate],
    )

    async def verify_rollback():
        conn = await asyncpg.connect(url, server_settings={"search_path": f"{schema},public"})
        try:
            with pytest.raises(asyncpg.PostgresError, match="Cannot assign legacy shared pricing safely"):
                async with conn.transaction():
                    await conn.execute((ROOT / "migrations/002_account_owned_pricing.sql").read_text(encoding="utf-8"))
            has_account_id = await conn.fetchval(
                "SELECT EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema=$1 AND table_name='pricing_versions' AND column_name='account_id')",
                schema,
            )
            has_plan_id = await conn.fetchval(
                "SELECT EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema=$1 AND table_name='pricing_versions' AND column_name='plan_id')",
                schema,
            )
            migration_applied = await conn.fetchval("SELECT EXISTS(SELECT 1 FROM schema_migrations WHERE version='002_account_owned_pricing')")
            trigger_restored = await conn.fetchval(
                "SELECT EXISTS(SELECT 1 FROM pg_trigger WHERE tgrelid='pricing_versions'::regclass AND tgname='pricing_versions_immutable' AND NOT tgisinternal)"
            )
            rate = await conn.fetchrow("SELECT rate_id,plan_id FROM pricing_versions")
            assert not has_account_id and has_plan_id and not migration_applied and trigger_restored
            assert dict(rate) == {"rate_id": "rate_shared", "plan_id": "standard"}
        finally:
            await conn.close()

    try:
        asyncio.run(verify_rollback())
    finally:
        _drop_test_schema(url, schema)


@pytest.fixture
def client(monkeypatch):
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL absent; PostgreSQL integration not executed")
    if "test" not in url.rsplit("/", 1)[-1].split("?", 1)[0]:
        pytest.fail("TEST_DATABASE_URL must name a disposable database containing 'test'")
    monkeypatch.setenv("DATABASE_URL", url)

    async def reset():
        conn = await asyncpg.connect(url)
        try:
            for path in sorted((Path(__file__).resolve().parents[1] / "migrations").glob("*.sql")):
                exists = await conn.fetchval("SELECT to_regclass('public.schema_migrations')")
                if exists and await conn.fetchval("SELECT 1 FROM schema_migrations WHERE version=$1", path.stem):
                    continue
                async with conn.transaction():
                    await conn.execute(path.read_text(encoding="utf-8"))
            await conn.execute("TRUNCATE webhook_delivery_jobs, webhook_subscriptions, pipeline_dead_letters, pipeline_inbox, pipeline_outbox, pipeline_jobs, approval_tasks, approved_adjustments, approval_records, adjustment_proposals, findings, reconciliation_results, import_receipts, audit_entries, issued_invoice_lines, usage_events, pricing_versions, accounts CASCADE")
        finally:
            await conn.close()
    asyncio.run(reset())
    with TestClient(app) as c:
        yield c


def call(client, path, data, headers=IMPORTER):
    return client.post(path, json=data, headers=headers)


def seed(client, fixture=FIXTURE):
    for group in fixture:
        r = call(client, "/v1/imports", group)
        assert r.status_code == 200, r.text
        assert all(x["disposition"] == "accepted" for x in r.json()["results"]), r.json()


async def rows(url, query, *args):
    conn = await asyncpg.connect(url)
    try:
        return await conn.fetch(query, *args)
    finally:
        await conn.close()


def run(client):
    r = call(client, "/v1/reconciliations", INVOICE)
    assert r.status_code == 200, r.text
    return r.json()


def preview(client):
    finding = client.get("/v1/findings/f_wrong", headers=IMPORTER).json()
    r = call(client, "/v1/findings/f_wrong/proposals", {"expected_evidence_digest": finding["evidence_digest"]})
    assert r.status_code == 200, r.text
    return r.json()


def decision(client, proposal_hash, key="one", choice="approve", headers=REVIEWER):
    return call(client, "/v1/proposals/p_wrong/decisions", {"decision": choice, "request_key": key, "expected_proposal_hash": proposal_hash}, headers)


def test_canonical_replay_evidence_and_preservation(client):
    seed(client)
    before = asyncio.run(rows(os.environ["TEST_DATABASE_URL"], "SELECT line_pk,billed_minor,payload_digest FROM issued_invoice_lines ORDER BY line_pk"))
    result = run(client)
    assert result["totals"] == {"issued_minor": 4000, "expected_minor": 3375, "difference_minor": -625, "blocked_count": 0}
    wrong, control = (next(x for x in result["results"] if x["line_pk"] == k) for k in ("line_wrong", "line_correct"))
    assert (wrong["status"], wrong["selected_rate_id"], wrong["finding_id"], wrong["billed_minor"], wrong["expected_minor"], wrong["difference_minor"]) == ("wrong_rate", "rate_new", "f_wrong", 2500, 1875, -625)
    assert (control["status"], control["selected_rate_id"], control["finding_id"], control["expected_minor"], control["difference_minor"]) == ("matched", "rate_new", None, 1500, 0)
    evidence = client.get("/v1/findings/f_wrong/evidence", headers=IMPORTER).json()
    assert evidence["provenance_label"] == "confirmed"
    assert {x["evidence_id"] for x in evidence["items"]} >= {"line_wrong", "evt_late", "rate_old", "rate_new"}
    assert next(x for x in evidence["items"] if x["evidence_id"] == "evt_late")["arrived_at"] == "2026-07-03T12:00:00Z"
    p = preview(client)
    assert (p["proposal_id"], p["amount_minor"], p["issued_minor"], p["net_after_adjustment_minor"]) == ("p_wrong", -625, 4000, 3375)
    assert preview(client)["correction_key"] == p["correction_key"]
    first = decision(client, p["proposal_hash"]).json()
    assert first["adjustment_id"] == "adj_wrong"
    assert decision(client, p["proposal_hash"]).json() == first
    assert decision(client, p["proposal_hash"], "second").json() == first
    for group in reversed(FIXTURE):
        replay = call(client, "/v1/imports", group).json()
        assert all(x["disposition"] == "duplicate" for x in replay["results"])
    assert run(client) == result
    after = asyncio.run(rows(os.environ["TEST_DATABASE_URL"], "SELECT line_pk,billed_minor,payload_digest FROM issued_invoice_lines ORDER BY line_pk"))
    assert before == after
    assert len(asyncio.run(rows(os.environ["TEST_DATABASE_URL"], "SELECT * FROM approved_adjustments"))) == 1
    assert len(asyncio.run(rows(os.environ["TEST_DATABASE_URL"], "SELECT * FROM approval_records"))) == 1
    assert len(asyncio.run(rows(os.environ["TEST_DATABASE_URL"], "SELECT * FROM audit_entries WHERE action='decision_approved'"))) == 1


def test_invoice_snapshot_supports_reload_and_replay(client):
    seed(client)
    path = "/v1/invoices/demo_issuer/inv_jul_001"
    assert client.get(path).status_code == 401

    before_reconcile = client.get(path, headers=IMPORTER)
    assert before_reconcile.status_code == 200
    assert before_reconcile.json()["reconciled"] is False
    assert before_reconcile.json()["totals"]["issued_minor"] == 4000
    assert before_reconcile.json()["totals"]["expected_minor"] is None

    result = run(client)
    snapshot = client.get(path, headers=IMPORTER).json()
    assert snapshot["totals"] == {
        "issued_minor": 4000,
        "expected_minor": 3375,
        "difference_minor": -625,
        "blocked_count": 0,
        "adjustment_minor": 0,
        "approved_adjustment_count": 0,
        "net_minor": 4000,
    }
    assert {x["line_pk"]: x["finding_id"] for x in snapshot["lines"]} == {
        "line_correct": None,
        "line_wrong": "f_wrong",
    }

    p = preview(client)
    proposed = client.get(path, headers=IMPORTER).json()
    assert proposed["proposals"] == [{
        "proposal_id": p["proposal_id"],
        "finding_id": "f_wrong",
        "proposal_hash": p["proposal_hash"],
        "status": "proposed",
        "amount_minor": -625,
        "currency": "USD",
        "issued_minor": 4000,
        "net_after_adjustment_minor": 3375,
        "decision_id": None,
        "decision": None,
    }]
    approved = decision(client, p["proposal_hash"], "snapshot-approve").json()
    after = client.get(path, headers=IMPORTER).json()
    assert after["proposals"][0]["decision_id"] == approved["decision_id"]
    assert after["adjustments"] == [{
        "adjustment_id": "adj_wrong",
        "proposal_id": "p_wrong",
        "decision_id": approved["decision_id"],
        "amount_minor": -625,
        "currency": "USD",
    }]
    assert after["totals"]["issued_minor"] == 4000
    assert after["totals"]["net_minor"] == 3375
    assert after["totals"]["approved_adjustment_count"] == 1

    for group in FIXTURE:
        replay = call(client, "/v1/imports", group).json()
        assert all(item["disposition"] == "duplicate" for item in replay["results"])
    assert run(client) == result
    repeated = decision(client, p["proposal_hash"], "snapshot-retry").json()
    assert repeated == approved
    replayed = client.get(path, headers=IMPORTER).json()
    assert replayed["totals"]["approved_adjustment_count"] == 1
    assert replayed["adjustments"][0]["adjustment_id"] == "adj_wrong"


def test_duplicate_conflict_and_rate_overlap(client):
    seed(client)
    event = copy.deepcopy(FIXTURE[2]["records"][0])
    event["arrived_at"] = "2026-07-04T12:00:00Z"
    assert call(client, "/v1/imports", {"kind": "event", "records": [event]}).json()["results"][0]["disposition"] == "duplicate"
    event["quantity"] = "1251.000000"
    assert call(client, "/v1/imports", {"kind": "event", "records": [event]}).json()["results"][0]["item_status"] == 409
    line = {**FIXTURE[3]["records"][0], "billed_minor": 2600}
    assert call(client, "/v1/imports", {"kind": "invoice_line", "records": [line]}).json()["results"][0]["disposition"] == "conflict"
    rate = {**FIXTURE[1]["records"][1], "unit_rate": "0.016000"}
    assert call(client, "/v1/imports", {"kind": "rate", "records": [rate]}).json()["results"][0]["disposition"] == "conflict"
    overlap = {**FIXTURE[1]["records"][1], "rate_id": "rate_overlap", "effective_from": "2026-07-01T00:01:00Z"}
    assert call(client, "/v1/imports", {"kind": "rate", "records": [overlap]}).json()["results"][0]["disposition"] == "conflict"
    assert run(client)["totals"]["difference_minor"] == -625
    assert len(asyncio.run(rows(os.environ["TEST_DATABASE_URL"], "SELECT * FROM import_receipts WHERE disposition='conflict'"))) == 4


def test_out_of_order_and_blocked(client):
    assert call(client, "/v1/imports", FIXTURE[0]).status_code == 200
    assert call(client, "/v1/imports", FIXTURE[3]).status_code == 200
    first = run(client)
    assert first["totals"]["expected_minor"] is None
    assert {x["status"] for x in first["results"]} == {"blocked_missing_event"}
    assert call(client, "/v1/imports", FIXTURE[2]).status_code == 200
    assert {x["status"] for x in run(client)["results"]} == {"blocked_missing_rate"}
    assert call(client, "/v1/imports", FIXTURE[1]).status_code == 200
    assert run(client)["totals"]["difference_minor"] == -625


def test_mismatch_missing_rate_and_unprovenanced(client):
    fixture = copy.deepcopy(FIXTURE)
    fixture[3]["records"][0]["export_rate_id"] = None
    seed(client, fixture)
    assert run(client)["totals"]["difference_minor"] == -625
    evidence = client.get("/v1/findings/f_wrong/evidence", headers=IMPORTER).json()
    assert evidence["provenance_label"] == "inferred" and "consistent with retired rate" in evidence["cause_statement"]


def test_mismatch_blocks_finding(client):
    fixture = copy.deepcopy(FIXTURE)
    fixture[3]["records"][0]["quantity"] = "1251.000000"
    seed(client, fixture)
    result = run(client)
    assert next(x for x in result["results"] if x["line_pk"] == "line_wrong")["status"] == "blocked_mismatch"
    assert result["totals"]["expected_minor"] is None
    assert client.get("/v1/findings/f_wrong", headers=IMPORTER).status_code == 404


def test_review_auth_terminal_conflicts_and_request_keys(client):
    seed(client); run(client)
    p = preview(client)
    assert decision(client, p["proposal_hash"], headers=IMPORTER).status_code == 403
    assert call(client, "/v1/findings/f_wrong/proposals", {"expected_evidence_digest": "stale"}).status_code == 409
    rejected = decision(client, p["proposal_hash"], choice="reject").json()
    assert rejected["status"] == "rejected" and rejected["adjustment_id"] is None
    assert decision(client, p["proposal_hash"], "second", "approve").status_code == 409


def test_different_proposal_cannot_approve_same_scope(client):
    seed(client); run(client)
    p = preview(client)
    assert decision(client, p["proposal_hash"]).status_code == 200
    async def add_competing():
        conn = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        try:
            finding=await conn.fetchrow(
                "SELECT account_id,rule_version,rule_digest FROM findings WHERE finding_id='f_wrong'"
            )
            await conn.execute("""INSERT INTO adjustment_proposals
                (proposal_id,finding_id,account_id,created_by,rule_version,rule_digest,
                 correction_key,correction_scope,amount_minor,currency,billed_minor,expected_minor,proposal_hash,status)
                VALUES('p_competing','f_wrong',$1,'other-maker',$2,$3,'different-key',
                       'line_wrong:WRONG_RATE',-625,'USD',2500,1875,'different-hash','proposed')""",
                finding["account_id"],finding["rule_version"],finding["rule_digest"])
            await conn.execute("""INSERT INTO approval_tasks
                (proposal_id,account_id,currency,policy_version,required_approvals,maker_id,status,escalation_deadline)
                VALUES('p_competing',$1,'USD',1,1,'other-maker','pending',now()+interval '1 hour')""",
                finding["account_id"])
        finally:
            await conn.close()
    asyncio.run(add_competing())
    reused = call(client, "/v1/proposals/p_competing/decisions",
                  {"decision": "approve", "request_key": "one", "expected_proposal_hash": "different-hash"}, REVIEWER)
    assert reused.status_code == 409 and reused.json()["code"] == "request_key_conflict"
    response = call(client, "/v1/proposals/p_competing/decisions",
                    {"decision": "approve", "request_key": "competing", "expected_proposal_hash": "different-hash"}, REVIEWER)
    assert response.status_code == 409 and response.json()["code"] == "scope_already_approved"
    assert len(asyncio.run(rows(os.environ["TEST_DATABASE_URL"], "SELECT * FROM approved_adjustments"))) == 1


def test_concurrent_approval_independent_sessions(client):
    seed(client); run(client)
    p = preview(client)
    def approve(i):
        with TestClient(app) as separate:
            response = decision(separate, p["proposal_hash"], f"parallel-{i}")
            return response.status_code, response.json()
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(approve, range(2)))
    assert all(code == 200 for code, _ in outcomes), outcomes
    assert outcomes[0][1] == outcomes[1][1]
    url = os.environ["TEST_DATABASE_URL"]
    assert len(asyncio.run(rows(url, "SELECT * FROM approval_records"))) == 1
    assert len(asyncio.run(rows(url, "SELECT * FROM approved_adjustments"))) == 1
    assert len(asyncio.run(rows(url, "SELECT * FROM audit_entries WHERE action='decision_approved'"))) == 1


def test_investigator_guardrails(client, monkeypatch):
    seed(client); run(client)
    finding = client.get("/v1/findings/f_wrong", headers=IMPORTER).json()
    path = "/v1/findings/f_wrong/investigations"
    assert call(client, path, {"evidence_digest": "stale"}).status_code == 409
    good = call(client, path, {"evidence_digest": finding["evidence_digest"]})
    assert good.status_code == 200 and good.json()["hypotheses"][0]["provenance_label"] == "confirmed"
    monkeypatch.setattr("billing.routes.investigator_provider", lambda _: [{"cause": "X", "confidence": "high", "supporting_evidence_ids": ["invented"], "counterevidence_ids": [], "explanation": "bad", "provenance_label": "confirmed"}])
    assert call(client, path, {"evidence_digest": finding["evidence_digest"]}).status_code == 422
    assert len(asyncio.run(rows(os.environ["TEST_DATABASE_URL"], "SELECT * FROM approved_adjustments"))) == 0


def test_versioned_tiered_pricing_and_zero_decimal_currency_api(client):
    account_id = "acct_jpy"
    fixture = [
        {"kind": "account", "records": [{"account_id": account_id, "plan_id": "standard", "currency": "JPY"}]},
        {"kind": "rate", "records": [{
            "rate_id": "rate_jpy_tiered",
            "account_id": account_id,
            "meter": "api_call",
            "currency": "JPY",
            "effective_from": "2026-01-01T00:00:00Z",
            "effective_to": None,
            "pricing_model": "tiered",
            "model_version": 1,
            "pricing_terms": {
                "tiers": [
                    {"up_to_quantity": "100", "unit_rate": "10"},
                    {"up_to_quantity": None, "unit_rate": "5"},
                ],
                "period_fee_minor": 3100,
                "billing_period_start": "2026-07-01T00:00:00Z",
                "billing_period_end": "2026-08-01T00:00:00Z",
                "active_from": "2026-07-16T00:00:00Z",
                "active_to": "2026-08-01T00:00:00Z",
            },
        }]},
        {"kind": "event", "records": [{
            "event_pk": "evt_jpy",
            "account_id": account_id,
            "source": "demo",
            "external_event_id": "evt_jpy",
            "meter": "api_call",
            "occurred_at": "2026-07-20T00:00:00Z",
            "arrived_at": "2026-07-20T00:01:00Z",
            "quantity": "150",
        }]},
        {"kind": "invoice_line", "records": [{
            "line_pk": "line_jpy",
            "issuer": "demo_issuer",
            "invoice_id": "inv_jpy",
            "external_line_id": "line_jpy",
            "account_id": account_id,
            "event_source": "demo",
            "external_event_id": "evt_jpy",
            "meter": "api_call",
            "quantity": "150",
            "currency": "JPY",
            "billed_minor": 2850,
            "issued_at": "2026-07-03T00:00:00Z",
            "export_rate_id": "rate_jpy_tiered",
        }]},
    ]
    app.dependency_overrides[actor] = lambda: {
        "id": "auth0|jpy-importer",
        "role": "billing_importer",
        "account": account_id,
    }
    try:
        for group in fixture:
            imported = call(client, "/v1/imports", group)
            assert imported.status_code == 200, imported.text
            assert imported.json()["results"][0]["disposition"] == "accepted"
        result = call(client, "/v1/reconciliations", {"issuer": "demo_issuer", "invoice_id": "inv_jpy"})
        assert result.status_code == 200, result.text
        assert result.json()["results"][0]["expected_minor"] == 2850
        assert result.json()["results"][0]["difference_minor"] == 0
    finally:
        app.dependency_overrides.pop(actor, None)


def test_as_known_reconciliation_is_reproducible_and_does_not_replace_current_view(client):
    account_id = "acct_demo"
    source = [
        {"kind": "account", "records": [{"account_id": account_id, "plan_id": "standard", "currency": "USD"}]},
        {"kind": "rate", "records": [{
            "rate_id": "rate_asof",
            "account_id": account_id,
            "meter": "api_call",
            "currency": "USD",
            "effective_from": "2026-01-01T00:00:00Z",
            "effective_to": None,
            "unit_rate": "0.020000",
        }]},
        {"kind": "invoice_line", "records": [{
            "line_pk": "line_asof",
            "issuer": "demo_issuer",
            "invoice_id": "inv_asof",
            "external_line_id": "line_asof",
            "account_id": account_id,
            "event_source": "demo",
            "external_event_id": "evt_asof",
            "meter": "api_call",
            "quantity": "1000",
            "currency": "USD",
            "billed_minor": 2000,
            "issued_at": "2026-07-02T00:00:00Z",
            "export_rate_id": "rate_asof",
        }]},
    ]
    for group in source:
        imported = call(client, "/v1/imports", group)
        assert imported.status_code == 200, imported.text
        assert imported.json()["results"][0]["disposition"] == "accepted"

    recorded = asyncio.run(rows(
        os.environ["TEST_DATABASE_URL"],
        "SELECT recorded_at FROM issued_invoice_lines WHERE line_pk=$1",
        "line_asof",
    ))[0]["recorded_at"]
    cutoff = recorded.isoformat()
    time.sleep(0.02)
    event = {"kind": "event", "records": [{
        "event_pk": "evt_asof",
        "account_id": account_id,
        "source": "demo",
        "external_event_id": "evt_asof",
        "meter": "api_call",
        "occurred_at": "2026-07-01T00:00:00Z",
        "arrived_at": "2026-07-05T00:00:00Z",
        "quantity": "1000",
    }]}
    imported_event = call(client, "/v1/imports", event)
    assert imported_event.status_code == 200, imported_event.text

    request = {"issuer": "demo_issuer", "invoice_id": "inv_asof", "as_known_at": cutoff}
    historic = call(client, "/v1/reconciliations", request)
    assert historic.status_code == 200, historic.text
    historic_payload = historic.json()
    assert historic_payload["results"][0]["status"] == "blocked_missing_event"
    assert historic_payload["totals"]["expected_minor"] is None
    assert historic_payload["run_id"]
    assert asyncio.run(rows(
        os.environ["TEST_DATABASE_URL"],
        "SELECT count(*) AS count FROM reconciliation_results WHERE line_pk=$1",
        "line_asof",
    ))[0]["count"] == 0
    assert asyncio.run(rows(
        os.environ["TEST_DATABASE_URL"],
        "SELECT count(*) AS count FROM reconciliation_runs WHERE account_id=$1",
        account_id,
    ))[0]["count"] == 1

    current = call(client, "/v1/reconciliations", {"issuer": "demo_issuer", "invoice_id": "inv_asof"})
    assert current.status_code == 200, current.text
    assert current.json()["results"][0]["status"] == "matched"
    assert current.json()["results"][0]["expected_minor"] == 2000

    replay = call(client, "/v1/reconciliations", request)
    assert replay.status_code == 200, replay.text
    assert replay.json()["run_id"] == historic_payload["run_id"]
    assert replay.json()["results"] == historic_payload["results"]
    current_row = asyncio.run(rows(
        os.environ["TEST_DATABASE_URL"],
        "SELECT status,expected_minor FROM reconciliation_results WHERE line_pk=$1",
        "line_asof",
    ))[0]
    assert dict(current_row) == {"status": "matched", "expected_minor": 2000}


def test_bitemporal_price_correction_replays_old_rate_without_changing_current_view(client):
    account = "acct_demo"
    groups = [
        {"kind": "account", "records": [{
            "account_id": account, "plan_id": "standard", "currency": "USD",
        }]},
        {"kind": "rate", "records": [{
            "rate_id": "rate_temporal_old", "account_id": account, "meter": "api_call",
            "currency": "USD", "effective_from": "2026-01-01T00:00:00Z",
            "effective_to": None, "unit_rate": "0.010000",
        }]},
        {"kind": "event", "records": [{
            "event_pk": "evt_temporal_price", "account_id": account,
            "source": "demo", "external_event_id": "evt_temporal_price",
            "meter": "api_call", "occurred_at": "2026-07-02T00:00:00Z",
            "arrived_at": "2026-07-02T00:01:00Z", "quantity": "1000.000000",
        }]},
        {"kind": "invoice_line", "records": [{
            "line_pk": "line_temporal_price", "issuer": "demo_issuer",
            "invoice_id": "inv_temporal_price", "external_line_id": "line_temporal_price",
            "account_id": account, "event_source": "demo",
            "external_event_id": "evt_temporal_price", "meter": "api_call",
            "quantity": "1000.000000", "currency": "USD", "billed_minor": 1000,
            "issued_at": "2026-07-03T00:00:00Z", "export_rate_id": "rate_temporal_old",
        }]},
    ]
    for group in groups:
        imported = call(client, "/v1/imports", group)
        assert imported.status_code == 200, imported.text
        assert imported.json()["results"][0]["disposition"] == "accepted"

    cutoff = asyncio.run(rows(
        os.environ["TEST_DATABASE_URL"],
        "SELECT recorded_at FROM issued_invoice_lines WHERE line_pk=$1",
        "line_temporal_price",
    ))[0]["recorded_at"].isoformat()
    time.sleep(0.02)
    correction = call(client, "/v1/imports", {"kind": "rate", "records": [{
        "rate_id": "rate_temporal_new", "account_id": account, "meter": "api_call",
        "currency": "USD", "effective_from": "2026-01-01T00:00:00Z",
        "effective_to": None, "unit_rate": "0.020000",
        "supersedes_rate_id": "rate_temporal_old",
    }]})
    assert correction.status_code == 200, correction.text
    assert correction.json()["results"][0]["disposition"] == "accepted"

    current = call(client, "/v1/reconciliations", {
        "issuer": "demo_issuer", "invoice_id": "inv_temporal_price",
    })
    assert current.status_code == 200, current.text
    assert current.json()["results"][0]["selected_rate_id"] == "rate_temporal_new"
    assert current.json()["results"][0]["expected_minor"] == 2000
    assert current.json()["results"][0]["difference_minor"] == 1000

    historic = call(client, "/v1/reconciliations", {
        "issuer": "demo_issuer", "invoice_id": "inv_temporal_price",
        "as_known_at": cutoff,
    })
    assert historic.status_code == 200, historic.text
    assert historic.json()["results"][0]["selected_rate_id"] == "rate_temporal_old"
    assert historic.json()["results"][0]["expected_minor"] == 1000
    live = asyncio.run(rows(
        os.environ["TEST_DATABASE_URL"],
        "SELECT status,selected_rate_id,expected_minor,difference_minor FROM reconciliation_results WHERE line_pk=$1",
        "line_temporal_price",
    ))[0]
    assert tuple(live.values()) == ("wrong_rate", "rate_temporal_new", 2000, 1000)


def test_approved_adjustment_posts_balanced_journal_and_closed_period_blocks_new_approval(client):
    seed(client)
    run(client)
    proposal = preview(client)
    approved = decision(client, proposal["proposal_hash"], key="journal-approval")
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"

    original = asyncio.run(rows(
        os.environ["TEST_DATABASE_URL"],
        "SELECT transaction_id,account_id,period_id,currency FROM ledger_transactions WHERE adjustment_id=$1",
        "adj_wrong",
    ))
    assert len(original) == 1
    journal_id = original[0]["transaction_id"]
    postings = asyncio.run(rows(
        os.environ["TEST_DATABASE_URL"],
        """SELECT line_no,account_code,debit_minor,credit_minor
           FROM ledger_postings WHERE transaction_id=$1 ORDER BY line_no""",
        journal_id,
    ))
    assert len(postings) == 2
    assert sum(row["debit_minor"] for row in postings) == 625
    assert sum(row["credit_minor"] for row in postings) == 625
    assert [(row["account_code"], row["debit_minor"], row["credit_minor"]) for row in postings] == [
        ("revenue_adjustments", 625, 0),
        ("accounts_receivable", 0, 625),
    ]

    period_id = original[0]["period_id"]
    closed = call(client, f"/v1/ledger/periods/{period_id}/close", {"request_key": "close-july"}, headers=REVIEWER)
    assert closed.status_code == 200, closed.text
    assert closed.json() == {"period_id": period_id, "status": "closed"}
    assert call(client, f"/v1/ledger/periods/{period_id}/close", {"request_key": "close-july"}, headers=REVIEWER).status_code == 200

    extra = [
        {"kind": "event", "records": [{
            "event_pk": "evt_closed_period", "account_id": "acct_demo",
            "source": "demo", "external_event_id": "evt_closed_period",
            "meter": "api_call", "occurred_at": "2026-07-04T00:00:00Z",
            "arrived_at": "2026-07-04T00:01:00Z", "quantity": "1000.000000",
        }]},
        {"kind": "invoice_line", "records": [{
            "line_pk": "line_closed_period", "issuer": "demo_issuer",
            "invoice_id": "inv_closed_period", "external_line_id": "line_closed_period",
            "account_id": "acct_demo", "event_source": "demo",
            "external_event_id": "evt_closed_period", "meter": "api_call",
            "quantity": "1000.000000", "currency": "USD", "billed_minor": 1000,
            "issued_at": "2026-07-04T02:00:00Z", "export_rate_id": "rate_new",
        }]},
    ]
    for group in extra:
        imported = call(client, "/v1/imports", group)
        assert imported.status_code == 200, imported.text
        assert imported.json()["results"][0]["disposition"] == "accepted"
    reconciled = call(client, "/v1/reconciliations", {
        "issuer": "demo_issuer", "invoice_id": "inv_closed_period",
    })
    assert reconciled.status_code == 200, reconciled.text
    finding_id = asyncio.run(rows(
        os.environ["TEST_DATABASE_URL"],
        "SELECT finding_id FROM findings WHERE line_pk=$1",
        "line_closed_period",
    ))[0]["finding_id"]
    finding = client.get(f"/v1/findings/{finding_id}", headers=IMPORTER)
    assert finding.status_code == 200, finding.text
    proposed = call(client, f"/v1/findings/{finding_id}/proposals", {
        "expected_evidence_digest": finding.json()["evidence_digest"],
    })
    assert proposed.status_code == 200, proposed.text
    blocked = call(
        client,
        f"/v1/proposals/{proposed.json()['proposal_id']}/decisions",
        {
            "decision": "approve",
            "request_key": "closed-period-approval",
            "expected_proposal_hash": proposed.json()["proposal_hash"],
        },
        headers=REVIEWER,
    )
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "accounting_period_closed"
    assert asyncio.run(rows(
        os.environ["TEST_DATABASE_URL"],
        "SELECT proposal_id FROM approval_records WHERE request_key=$1",
        "closed-period-approval",
    )) == []
    assert asyncio.run(rows(
        os.environ["TEST_DATABASE_URL"],
        "SELECT count(*) AS count FROM approved_adjustments",
    ))[0]["count"] == 1
    assert asyncio.run(rows(
        os.environ["TEST_DATABASE_URL"],
        "SELECT count(*) AS count FROM ledger_transactions",
    ))[0]["count"] == 1


def test_ledger_reversal_is_full_immutable_and_idempotent(client):
    seed(client)
    run(client)
    proposal = preview(client)
    approved = decision(client, proposal["proposal_hash"], key="reversal-approval")
    assert approved.status_code == 200, approved.text
    original = asyncio.run(rows(
        os.environ["TEST_DATABASE_URL"],
        "SELECT transaction_id,account_id,period_id,currency FROM ledger_transactions WHERE adjustment_id=$1",
        "adj_wrong",
    ))[0]

    async def insert_unbalanced_header():
        conn = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        try:
            async with conn.transaction():
                await conn.execute(
                    """INSERT INTO ledger_transactions
                       (transaction_id,account_id,period_id,currency,economic_effect_key,adjustment_id,reversal_of,request_key)
                       VALUES('txn_unbalanced_test',$1,$2,$3,'unbalanced-test',NULL,$4,'unbalanced-test')""",
                    "acct_demo", original["period_id"], original["currency"], original["transaction_id"],
                )
        finally:
            await conn.close()

    with pytest.raises(asyncpg.RaiseError, match="not a balanced double-entry"):
        asyncio.run(insert_unbalanced_header())

    original_lines = asyncio.run(rows(
        os.environ["TEST_DATABASE_URL"],
        """SELECT line_no,account_code,debit_minor,credit_minor
           FROM ledger_postings WHERE transaction_id=$1 ORDER BY line_no""",
        original["transaction_id"],
    ))
    reverse_path = f"/v1/ledger/transactions/{original['transaction_id']}/reversals"
    first = call(client, reverse_path, {"request_key": "reverse-once"}, headers=REVIEWER)
    assert first.status_code == 200, first.text
    second = call(client, reverse_path, {"request_key": "reverse-once"}, headers=REVIEWER)
    assert second.status_code == 200, second.text
    assert second.json()["transaction_id"] == first.json()["transaction_id"]
    reversal_id = first.json()["transaction_id"]

    reversal_lines = asyncio.run(rows(
        os.environ["TEST_DATABASE_URL"],
        """SELECT line_no,account_code,debit_minor,credit_minor
           FROM ledger_postings WHERE transaction_id=$1 ORDER BY line_no""",
        reversal_id,
    ))
    assert len(reversal_lines) == len(original_lines) == 2
    assert [
        (row["line_no"], row["account_code"], row["debit_minor"], row["credit_minor"])
        for row in reversal_lines
    ] == [
        (row["line_no"], row["account_code"], row["credit_minor"], row["debit_minor"])
        for row in original_lines
    ]
    assert asyncio.run(rows(
        os.environ["TEST_DATABASE_URL"],
        "SELECT reversal_of FROM ledger_transactions WHERE transaction_id=$1",
        reversal_id,
    ))[0]["reversal_of"] == original["transaction_id"]
    assert asyncio.run(rows(
        os.environ["TEST_DATABASE_URL"],
        "SELECT count(*) AS count FROM ledger_transactions",
    ))[0]["count"] == 2

    detail = client.get(f"/v1/ledger/transactions/{reversal_id}", headers=IMPORTER)
    assert detail.status_code == 200, detail.text
    assert len(detail.json()["postings"]) == 2
    app.dependency_overrides[actor] = lambda: {
        "id": "auth0|other-account-user",
        "role": "billing_importer",
        "account": "acct_other",
    }
    try:
        assert client.get(f"/v1/ledger/transactions/{reversal_id}").status_code == 404
    finally:
        app.dependency_overrides.pop(actor, None)

    async def mutate_posting():
        conn = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        try:
            await conn.execute(
                "UPDATE ledger_postings SET debit_minor=0 WHERE transaction_id=$1 AND line_no=1",
                original["transaction_id"],
            )
        finally:
            await conn.close()

    with pytest.raises(asyncpg.RaiseError, match="immutable ledger row"):
        asyncio.run(mutate_posting())


def test_async_import_job_is_idempotent_checkpoints_and_tenant_scoped(client):
    seed(client)
    event=copy.deepcopy(FIXTURE[2]["records"][0])
    event["event_pk"]="evt_async_pipeline"
    event["source"]="async_pipeline"
    event["external_event_id"]="async-event-1"
    headers={**IMPORTER,"Idempotency-Key":"async-import-001"}
    body={"kind":"event","records":[event]}
    created=client.post("/v1/jobs/imports",json=body,headers=headers)
    assert created.status_code==202,created.text
    job_id=created.json()["job"]["job_id"]
    duplicate=client.post("/v1/jobs/imports",json=body,headers=headers)
    assert duplicate.status_code==202
    assert duplicate.json()["job"]["job_id"]==job_id
    changed=copy.deepcopy(body)
    changed["records"][0]["quantity"]="1251"
    conflict=client.post("/v1/jobs/imports",json=changed,headers=headers)
    assert conflict.status_code==409
    assert conflict.json()["code"]=="idempotency_conflict"

    assert asyncio.run(run_once()) is True
    completed=client.get("/v1/jobs/"+job_id,headers=IMPORTER)
    assert completed.status_code==200,completed.text
    job=completed.json()["job"]
    assert job["status"]=="succeeded"
    assert job["checkpoint_index"]==1
    assert job["result"]["results"][0]["disposition"]=="accepted"
    event_count=asyncio.run(rows(os.environ["TEST_DATABASE_URL"],
        "SELECT count(*) AS count FROM usage_events WHERE event_pk=$1","evt_async_pipeline"))[0]["count"]
    assert event_count==1
    assert asyncio.run(run_once()) is False

    app.dependency_overrides[actor]=lambda:{"id":"other","role":"billing_importer","account":"acct_other"}
    try:
        assert client.get("/v1/jobs/"+job_id).status_code==404
    finally:
        app.dependency_overrides.pop(actor,None)


def test_concurrent_workers_claim_an_import_job_once(client):
    seed(client)
    event = copy.deepcopy(FIXTURE[2]["records"][0])
    event["event_pk"] = "evt_concurrent_workers"
    event["source"] = "async_pipeline"
    event["external_event_id"] = "async-event-workers"
    created = client.post(
        "/v1/jobs/imports",
        json={"kind": "event", "records": [event]},
        headers={**IMPORTER, "Idempotency-Key": "async-workers-001"},
    )
    assert created.status_code == 202, created.text
    job_id = created.json()["job"]["job_id"]

    def poll_once(_):
        return asyncio.run(run_once())

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(poll_once, range(2)))

    assert sum(outcomes) == 1, outcomes
    counts = asyncio.run(rows(os.environ["TEST_DATABASE_URL"],
        """SELECT
             (SELECT count(*) FROM usage_events WHERE event_pk=$2) AS events,
             (SELECT attempt_count FROM pipeline_jobs WHERE job_id=$1) AS attempts,
             (SELECT count(*) FROM pipeline_inbox
                WHERE job_id=$1 AND status='completed') AS completed_inbox""",
        job_id, "evt_concurrent_workers"))[0]
    assert (counts["events"], counts["attempts"], counts["completed_inbox"]) == (1, 1, 1)
    assert client.get("/v1/jobs/" + job_id, headers=IMPORTER).json()["job"]["status"] == "succeeded"



def test_async_reconciliation_job_persists_results_and_is_replay_safe(client):
    seed(client)
    queued=client.post("/v1/jobs/reconciliations",json=INVOICE,
        headers={**IMPORTER,"Idempotency-Key":"async-reconcile-001"})
    assert queued.status_code==202,queued.text
    job_id=queued.json()["job"]["job_id"]
    assert asyncio.run(run_once()) is True
    job=client.get("/v1/jobs/"+job_id,headers=IMPORTER).json()["job"]
    assert job["status"]=="succeeded"
    assert job["result"]["totals"]["issued_minor"]==4000
    assert job["result"]["totals"]["difference_minor"]==-625
    counts=asyncio.run(rows(os.environ["TEST_DATABASE_URL"],
        """SELECT (SELECT count(*) FROM findings) AS findings,
                  (SELECT count(*) FROM approved_adjustments) AS adjustments,
                  (SELECT count(*) FROM pipeline_inbox WHERE job_id=$1 AND status='completed') AS inbox_completed""",
        job_id))[0]
    assert (counts["findings"],counts["adjustments"],counts["inbox_completed"])==(1,0,1)
    assert asyncio.run(run_once()) is False


def test_async_pipeline_retries_then_dead_letters_without_exposing_error_text(client,monkeypatch):
    seed(client)
    event=copy.deepcopy(FIXTURE[2]["records"][0])
    event["event_pk"]="evt_dead_letter"
    event["source"]="async_pipeline"
    event["external_event_id"]="async-event-dead"
    created=client.post("/v1/jobs/imports",json={"kind":"event","records":[event]},
        headers={**IMPORTER,"Idempotency-Key":"async-import-dead"})
    assert created.status_code==202,created.text
    job_id=created.json()["job"]["job_id"]

    async def fail_import(*args,**kwargs):
        raise RuntimeError("sensitive connection string must not be persisted")

    monkeypatch.setattr("scripts.worker.import_one",fail_import)
    for attempt in range(1,6):
        assert asyncio.run(run_once()) is True
        if attempt<5:
            async def expedite():
                conn=await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
                try:
                    await conn.execute("UPDATE pipeline_outbox SET available_at=now(),lease_expires_at=NULL WHERE job_id=$1 AND published_at IS NULL",job_id)
                finally:
                    await conn.close()
            asyncio.run(expedite())
    row=asyncio.run(rows(os.environ["TEST_DATABASE_URL"],
        "SELECT status,attempt_count,last_error_code FROM pipeline_jobs WHERE job_id=$1",job_id))[0]
    letter=asyncio.run(rows(os.environ["TEST_DATABASE_URL"],
        "SELECT error_code,attempt_count FROM pipeline_dead_letters WHERE job_id=$1",job_id))[0]
    assert (row["status"],row["attempt_count"],row["last_error_code"])==("dead_letter",5,"worker_error")
    assert (letter["error_code"],letter["attempt_count"])==("worker_error",5)
    assert "sensitive" not in str(dict(letter))


def test_versioned_rule_threshold_is_tenant_admin_controlled(client):
    seed(client)
    headers={"Authorization":"Bearer synthetic-admin-token"}
    version=client.post("/v1/admin/rules",headers=headers,json={
        "rule_code":"WRONG_RATE","supersedes_version":1,
        "effective_from":"2026-01-01T00:00:00Z","minimum_difference_minor":1000,
    })
    assert version.status_code==200,version.text
    assert version.json()["rule_version"]==2
    result=run(client)
    wrong=next(item for item in result["results"] if item["line_pk"]=="line_wrong")
    assert wrong["status"]=="within_tolerance"
    assert wrong["finding_id"] is None
    versions=client.get("/v1/admin/rules",headers=headers).json()["versions"]
    assert [row["rule_version"] for row in versions if row["rule_code"]=="WRONG_RATE"]==[1,2]
    assert client.post("/v1/admin/rules",headers=REVIEWER,json={
        "rule_code":"WRONG_RATE","supersedes_version":1,
        "effective_from":"2026-01-01T00:00:00Z","minimum_difference_minor":2,
    }).status_code==403


def test_high_value_correction_requires_two_distinct_reviewers(client):
    high_fixture=copy.deepcopy(FIXTURE)
    wrong_line=next(record for group in high_fixture if group["kind"]=="invoice_line" for record in group["records"] if record["line_pk"]=="line_wrong")
    wrong_line["billed_minor"]=200000
    seed(client,high_fixture)
    run(client)
    proposal=preview(client)
    assert proposal["amount_minor"] < -100000
    assert proposal["approvals_required"]==2
    first=decision(client,proposal["proposal_hash"],"high-value-first").json()
    assert first["status"]=="pending_approval"
    assert (first["approvals_received"],first["approvals_required"])==(1,2)
    counts=asyncio.run(rows(os.environ["TEST_DATABASE_URL"],
        "SELECT (SELECT count(*) FROM approved_adjustments) AS adjustments,(SELECT count(*) FROM ledger_transactions) AS journals"))[0]
    assert (counts["adjustments"],counts["journals"])==(0,0)

    app.dependency_overrides[actor]=lambda:{"id":"demo_reviewer_two","role":"billing_reviewer","account":"acct_demo"}
    try:
        second=decision(client,proposal["proposal_hash"],"high-value-second").json()
    finally:
        app.dependency_overrides.pop(actor,None)
    assert second["status"]=="approved"
    assert (second["approvals_received"],second["approvals_required"])==(2,2)
    approvals=asyncio.run(rows(os.environ["TEST_DATABASE_URL"],
        "SELECT reviewer FROM approval_records WHERE proposal_id='p_wrong' ORDER BY approval_sequence"))
    assert [row["reviewer"] for row in approvals]==["demo_reviewer","demo_reviewer_two"]
    snapshot=client.get("/v1/invoices/demo_issuer/inv_jul_001",headers=IMPORTER).json()
    assert snapshot["totals"]["approved_adjustment_count"]==1


def test_proposal_maker_cannot_self_approve(client):
    seed(client)
    run(client)
    finding=client.get("/v1/findings/f_wrong",headers=IMPORTER).json()
    app.dependency_overrides[actor]=lambda:{"id":"maker-reviewer","role":"billing_reviewer","account":"acct_demo"}
    try:
        proposal=client.post("/v1/findings/f_wrong/proposals",
            json={"expected_evidence_digest":finding["evidence_digest"]})
        assert proposal.status_code==200,proposal.text
        result=client.post("/v1/proposals/p_wrong/decisions",json={
            "decision":"approve","request_key":"maker-self-review",
            "expected_proposal_hash":proposal.json()["proposal_hash"],
        })
        assert result.status_code==403
        assert result.json()["code"]=="maker_cannot_review"
    finally:
        app.dependency_overrides.pop(actor,None)


def test_due_approval_tasks_are_escalated_once_and_audited(client):
    high_fixture=copy.deepcopy(FIXTURE)
    wrong_line=next(record for group in high_fixture if group["kind"]=="invoice_line" for record in group["records"] if record["line_pk"]=="line_wrong")
    wrong_line["billed_minor"]=200000
    seed(client,high_fixture)
    run(client)
    proposal=preview(client)
    due=client.post("/v1/admin/approval-policies",headers={"Authorization":"Bearer synthetic-admin-token"},json={
        "currency":"USD","supersedes_version":1,"effective_from":"2026-01-01T00:00:00Z",
        "single_approval_limit_minor":100000,"high_value_required_approvals":2,
        "escalation_after_seconds":60,
    })
    assert due.status_code==200,due.text
    # Use a future cutoff as a test clock; task identity remains immutable.
    async def escalate(cutoff):
        conn=await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        try:
            return await record_due_escalations(conn,now_override=cutoff)
        finally:
            await conn.close()
    cutoff=datetime.now(timezone.utc)+timedelta(days=1)
    assert asyncio.run(escalate(cutoff))==1
    asyncio.run(run_once())
    inbox=client.get("/v1/approvals/inbox",headers=REVIEWER)
    assert inbox.status_code==200
    assert inbox.json()["approvals"][0]["status"]=="escalated"
    audit=asyncio.run(rows(os.environ["TEST_DATABASE_URL"],
        "SELECT count(*) AS count FROM audit_entries WHERE action='approval_escalated' AND subject='p_wrong'"))[0]["count"]
    assert audit==1
    assert asyncio.run(escalate(cutoff))==0
    audit_after=asyncio.run(rows(os.environ["TEST_DATABASE_URL"],
        "SELECT count(*) AS count FROM audit_entries WHERE action='approval_escalated' AND subject='p_wrong'"))[0]["count"]
    assert audit_after==1


def test_job_cursor_pagination_is_stable_and_tenant_scoped(client):
    seed(client)
    event=copy.deepcopy(FIXTURE[2]["records"][0])
    created_ids=[]
    for index in range(3):
        row=copy.deepcopy(event)
        row["event_pk"]=f"evt_page_{index}"
        row["source"]="pagination"
        row["external_event_id"]=f"page-{index}"
        response=client.post("/v1/jobs/imports",
            json={"kind":"event","records":[row]},
            headers={**IMPORTER,"Idempotency-Key":f"page-job-{index}"})
        assert response.status_code==202,response.text
        created_ids.append(response.json()["job"]["job_id"])
    pages=[]
    cursor=None
    while True:
        params={"limit":1}
        if cursor:
            params["cursor"]=cursor
        response=client.get("/v1/jobs",params=params,headers=IMPORTER)
        assert response.status_code==200,response.text
        payload=response.json()
        pages.extend(job["job_id"] for job in payload["jobs"])
        cursor=payload["next_cursor"]
        if not cursor:
            break
    assert len(pages)==3 and len(set(pages))==3
    assert set(pages)==set(created_ids)
    assert client.get("/v1/jobs",params={"cursor":"!"},headers=IMPORTER).status_code==422
    app.dependency_overrides[actor]=lambda:{"id":"other","role":"billing_importer","account":"acct_other"}
    try:
        assert client.get("/v1/jobs",headers=IMPORTER).json()["jobs"]==[]
    finally:
        app.dependency_overrides.pop(actor,None)


def test_erp_csv_export_is_balanced_and_tenant_scoped(client):
    seed(client)
    run(client)
    proposal=preview(client)
    decision_response=decision(client,proposal["proposal_hash"])
    assert decision_response.status_code==200,decision_response.text
    transaction=asyncio.run(rows(os.environ["TEST_DATABASE_URL"],
        "SELECT transaction_id FROM ledger_transactions WHERE adjustment_id='adj_wrong'"))[0]
    transaction_id=transaction["transaction_id"]
    exported=client.get(f"/v1/ledger/transactions/{transaction_id}/exports/erp",headers=REVIEWER)
    assert exported.status_code==200,exported.text
    assert exported.headers["content-type"].startswith("text/csv")
    assert "accounts_receivable" in exported.text
    assert "revenue_adjustments" in exported.text
    exported_rows = list(csv.DictReader(exported.text.splitlines()))
    assert {
        (row["account_code"], row["debit_minor"], row["credit_minor"])
        for row in exported_rows
    } == {
        ("revenue_adjustments", "625", "0"),
        ("accounts_receivable", "0", "625"),
    }
    assert sum(int(row["debit_minor"]) for row in exported_rows) == 625
    assert sum(int(row["credit_minor"]) for row in exported_rows) == 625
    app.dependency_overrides[actor]=lambda:{"id":"other","role":"billing_reviewer","account":"acct_other"}
    try:
        denied=client.get(f"/v1/ledger/transactions/{transaction_id}/exports/erp")
        assert denied.status_code==404
    finally:
        app.dependency_overrides.pop(actor,None)



def test_signed_webhook_delivery_is_tenant_scoped_and_deduplicated(client,monkeypatch):
    seed(client)
    run(client)
    test_secret="test-only-"+("x"*40)
    settings=Settings(webhook_signing_secret=test_secret,
                      webhook_signing_key_id="ci-test-key",
                      webhook_allowed_hosts=("hooks.example.test",))
    monkeypatch.setattr("billing.workflow_routes.get_settings",lambda:settings)
    created=client.post("/v1/admin/webhooks",headers={"Authorization":"Bearer synthetic-admin-token"},json={
        "endpoint_url":"https://hooks.example.test/billing",
        "event_types":["billing.adjustment.approved.v1"],
    })
    assert created.status_code==201,created.text
    subscription=created.json()["subscription"]
    proposal=preview(client)
    approved=decision(client,proposal["proposal_hash"])
    assert approved.status_code==200,approved.text
    delivery=asyncio.run(rows(os.environ["TEST_DATABASE_URL"],
        "SELECT delivery_id,account_id,event_id,event_type,payload,payload_digest,status FROM webhook_delivery_jobs"))
    assert len(delivery)==1
    queued=delivery[0]
    assert queued["account_id"]=="acct_demo"
    assert queued["event_id"]==approved.json()["decision_id"]
    assert queued["event_type"]=="billing.adjustment.approved.v1"
    assert queued["status"]=="queued"
    payload=queued["payload"] if isinstance(queued["payload"],dict) else json.loads(queued["payload"])
    assert payload["adjustment_id"]=="adj_wrong" and payload["amount_minor"]==-625
    assert test_secret not in json.dumps(payload)
    calls=[]
    def fake_sender(url,body,headers,*,timeout):
        calls.append((url,body,headers,timeout))
        return 202
    async def deliver():
        conn=await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        try:
            return await dispatch_next_webhook(
                conn,settings=settings,worker_id="webhook-ci",sender=fake_sender,
            )
        finally:
            await conn.close()
    assert asyncio.run(deliver()) is True
    assert len(calls)==1
    url,body,headers,timeout=calls[0]
    assert url==subscription["endpoint_url"] and timeout==5
    signature=headers["X-Billing-Signature"].split("v1=",1)[1]
    timestamp=headers["X-Billing-Signature"].split(",",1)[0].removeprefix("t=")
    assert verify_webhook_signature(
        master_secret=test_secret,account_id="acct_demo",event_id=queued["event_id"],
        timestamp=timestamp,body=body,signature=signature,
    )
    assert not verify_webhook_signature(
        master_secret=test_secret,account_id="acct_other",event_id=queued["event_id"],
        timestamp=timestamp,body=body,signature=signature,
    )
    status=asyncio.run(rows(os.environ["TEST_DATABASE_URL"],
        "SELECT status,attempt_count,response_status FROM webhook_delivery_jobs WHERE delivery_id=$1",
        queued["delivery_id"]))[0]
    assert (status["status"],status["attempt_count"],status["response_status"])==("succeeded",1,202)
    # Replaying the already completed decision does not enqueue a second delivery.
    replay=decision(client,proposal["proposal_hash"],key="webhook-replay")
    assert replay.status_code==200
    assert len(asyncio.run(rows(os.environ["TEST_DATABASE_URL"],
        "SELECT delivery_id FROM webhook_delivery_jobs")))==1


def test_webhook_subscription_reads_are_tenant_scoped(client,monkeypatch):
    seed(client)
    settings=Settings(webhook_signing_secret="test-only-"+("x"*40),
                      webhook_allowed_hosts=("hooks.example.test",))
    monkeypatch.setattr("billing.workflow_routes.get_settings",lambda:settings)
    created=client.post("/v1/admin/webhooks",headers={"Authorization":"Bearer synthetic-admin-token"},json={
        "endpoint_url":"https://hooks.example.test/events",
        "event_types":["billing.adjustment.rejected.v1"],
    })
    assert created.status_code==201,created.text
    app.dependency_overrides[actor]=lambda:{"id":"other-admin","role":"billing_admin","account":"acct_other"}
    try:
        assert client.get("/v1/admin/webhooks").json()["subscriptions"]==[]
        denied=client.post("/v1/admin/webhooks/"+created.json()["subscription"]["subscription_id"]+"/disable")
        assert denied.status_code==404
    finally:
        app.dependency_overrides.pop(actor,None)

