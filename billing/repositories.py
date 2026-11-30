"""Tenant-aware PostgreSQL query helpers and audit persistence."""
import json
import uuid
from datetime import datetime
from decimal import Decimal

from .pricing import calculate_rate_minor, currency_minor_unit
from .errors import error
from .security import enforce_account_scope


async def add_audit(conn, user, action, subject, payload, correlation):
    await conn.execute("INSERT INTO audit_entries(audit_id,actor,action,subject,payload_digest,correlation_id) VALUES($1,$2,$3,$4,$5,$6)",
                       str(uuid.uuid4()), user, action, subject, payload, correlation)


async def get_finding(conn, fid, account_id):
    f = await conn.fetchrow(
        "SELECT * FROM findings WHERE finding_id=$1 AND account_id=$2",fid,account_id
    )
    if not f:
        error(404, "finding_not_found", "Finding not found")
    return f


async def get_scoped_finding(conn, fid, user):
    f = await get_finding(conn,fid,user["account"])
    line = await conn.fetchrow(
        "SELECT * FROM issued_invoice_lines WHERE line_pk=$1 AND account_id=$2",
        f["line_pk"],user["account"],
    )
    if not line:
        error(404, "finding_not_found", "Finding not found")
    return f,line


async def evidence_bundle(conn, fid, account_id):
    f = await get_finding(conn,fid,account_id)
    line = await conn.fetchrow(
        "SELECT * FROM issued_invoice_lines WHERE line_pk=$1 AND account_id=$2",
        f["line_pk"],account_id,
    )
    event = await conn.fetchrow(
        "SELECT * FROM usage_events WHERE event_pk=$1 AND account_id=$2",
        f["event_pk"],account_id,
    )
    account = await conn.fetchrow("SELECT * FROM accounts WHERE account_id=$1",account_id)
    rates = await conn.fetch(
        "SELECT * FROM pricing_versions WHERE account_id=$1 AND meter=$2 AND currency=$3 ORDER BY effective_from",
        account_id,event["meter"],line["currency"],
    )
    old = next((r for r in rates if r["rate_id"] == line["export_rate_id"]), None)
    confirmed = bool(old and old["rate_id"] != f["rate_id"] and calculate_rate_minor(event["quantity"], old) == line["billed_minor"])
    source = lambda row, id_field, fields: {"evidence_id": row[id_field], "payload_digest": row["payload_digest"], **{k: row[k].isoformat().replace("+00:00", "Z") if isinstance(row[k], datetime) else str(row[k]) if isinstance(row[k], Decimal) else row[k] for k in fields}}
    items = [
        source(account, "account_id", ["plan_id", "currency"]),
        source(line, "line_pk", ["issuer", "invoice_id", "external_line_id", "billed_minor", "quantity", "currency", "issued_at", "export_rate_id"]),
        source(event, "event_pk", ["source", "external_event_id", "occurred_at", "arrived_at", "quantity", "meter"]),
    ] + [source(r, "rate_id", ["account_id", "meter", "currency", "effective_from", "effective_to", "unit_rate", "pricing_model", "model_version", "pricing_terms"]) for r in rates]
    selected = next(r for r in rates if r["rate_id"] == f["rate_id"])
    terms = selected["pricing_terms"]
    if isinstance(terms, str):
        terms = json.loads(terms)
    return {"finding_id": fid, "evidence_digest": f["evidence_digest"], "items": items, "selected_rate_id": f["rate_id"], "provenance_label": "confirmed" if confirmed else "inferred", "cause_statement": "export identifies retired rate" if confirmed else "consistent with retired rate; pricing provenance unavailable", "calculation": {"quantity": str(event["quantity"]), "pricing_model": selected["pricing_model"], "model_version": selected["model_version"], "pricing_terms": terms, "currency": line["currency"], "minor_unit_exponent": currency_minor_unit(line["currency"]), "rounding": "ROUND_HALF_UP once per line to currency minor units", "billed_minor": f["billed_minor"], "expected_minor": f["expected_minor"], "difference_minor": f["difference_minor"]}}
