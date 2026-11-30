"""Application services for imports and invoice reconciliation."""
import json
import uuid

import asyncpg

from .pricing import calculate_rate_minor
from .workflow import current_rule

from .domain import (
    KEY,
    NATURAL,
    TABLE,
    db_value,
    digest,
    finding_id,
    import_matches_existing,
    normalize,
    resolve_rate,
)


async def import_one(kind, raw, user, *, open_db, add_audit):
    try:
        d = normalize(kind, raw)
    except (KeyError, ValueError, TypeError, ArithmeticError) as ex:
        return {"id": raw.get(KEY.get(kind, "id")) if isinstance(raw, dict) else None, "disposition": "invalid", "item_status": 422, "reason": str(ex)}
    key, table = KEY[kind], TABLE[kind]
    rid = d[key]
    economic = {k: v for k, v in d.items() if k != "arrived_at"}
    payload = digest(economic)
    receipt = str(uuid.uuid4())
    conn = await open_db()
    try:
        async with conn.transaction():
            where = " AND ".join(f"{name}=${i+1}" for i, name in enumerate(NATURAL[kind]))
            values = [db_value(n, d[n]) for n in NATURAL[kind]]
            existing = await conn.fetchrow(f"SELECT * FROM {table} WHERE {where}", *values)
            if not existing:
                existing = await conn.fetchrow(f"SELECT * FROM {table} WHERE {key}=$1", rid)
            if existing:
                disposition = "duplicate" if import_matches_existing(kind, existing, key, rid, d, payload) else "conflict"
                reason = None if disposition == "duplicate" else "source key or ID has conflicting billing content"
            else:
                overlap = None
                if kind == "rate":
                    lock_scope = json.dumps([d["account_id"], d["meter"], d["currency"]], separators=(",", ":"))
                    await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", lock_scope)
                    overlap = await conn.fetchrow(
                        """
                        SELECT p.rate_id FROM pricing_versions AS p
                        WHERE p.account_id=$1 AND p.meter=$2 AND p.currency=$3
                          AND (p.effective_to IS NULL OR $4::timestamptz < p.effective_to)
                          AND ($5::timestamptz IS NULL OR p.effective_from < $5::timestamptz)
                          AND p.rate_id IS DISTINCT FROM $6
                          AND NOT EXISTS (
                              SELECT 1 FROM pricing_versions AS child
                              WHERE child.account_id=p.account_id AND child.supersedes_rate_id=p.rate_id
                          )
                        LIMIT 1
                        """,
                        d["account_id"], d["meter"], d["currency"],
                        db_value("effective_from", d["effective_from"]),
                        db_value("effective_to", d["effective_to"]),
                        d["supersedes_rate_id"],
                    )
                if overlap:
                    disposition, reason = "conflict", "effective interval overlaps an active pricing version"
                else:
                    try:
                        async with conn.transaction():
                            columns = list(d) + ["payload_digest"]
                            placeholders = ",".join(f"${i+1}" for i in range(len(columns)))
                            await conn.execute(f"INSERT INTO {table}({','.join(columns)}) VALUES({placeholders})", *(db_value(n, d[n]) for n in d), payload)
                        disposition, reason = "accepted", None
                    except (asyncpg.UniqueViolationError, asyncpg.ExclusionViolationError, asyncpg.ForeignKeyViolationError) as ex:
                        disposition, reason = "conflict", f"persistence constraint: {ex.constraint_name or type(ex).__name__}"
            source_key = json.dumps([d[n] for n in NATURAL[kind]], default=str)
            await conn.execute("INSERT INTO import_receipts(receipt_id,kind,source_key,payload_digest,disposition,reason) VALUES($1,$2,$3,$4,$5,$6)", receipt, kind, source_key, payload, disposition, reason)
            await add_audit(conn, user["id"], "import_" + disposition, rid, payload, receipt)
            return {"id": rid, "disposition": disposition, "receipt_id": receipt, **({"item_status": 409, "reason": reason} if reason else {})}
    finally:
        await conn.close()


async def reconcile_line(conn, line, *, as_known_at=None, persist=True):
    billed = line["billed_minor"]
    result = {"line_pk": line["line_pk"], "billed_minor": billed, "selected_rate_id": None, "expected_minor": None, "difference_minor": None, "finding_id": None, "rule_version": None}
    event_sql = "SELECT * FROM usage_events WHERE account_id=$1 AND source=$2 AND external_event_id=$3"
    event_args = [line["account_id"], line["event_source"], line["external_event_id"]]
    if as_known_at is not None:
        event_sql += " AND recorded_at <= $4 AND occurred_at <= $4"
        event_args.append(as_known_at)
    event = await conn.fetchrow(event_sql, *event_args)
    status, rate = "blocked_missing_event", None
    account_digest = None
    if event:
        if as_known_at is None:
            account = await conn.fetchrow("SELECT * FROM accounts WHERE account_id=$1", line["account_id"])
        else:
            account = await conn.fetchrow("SELECT * FROM accounts WHERE account_id=$1 AND recorded_at <= $2", line["account_id"], as_known_at)
        if account is None:
            status = "blocked_missing_account"
        else:
            account_digest = account["payload_digest"]
            if line["meter"] != event["meter"] or line["quantity"] != event["quantity"] or line["currency"] != account["currency"]:
                status = "blocked_mismatch"
            else:
                rates_sql = """SELECT p.* FROM pricing_versions AS p
                    WHERE p.account_id=$1 AND p.meter=$2 AND p.currency=$3"""
                rates_args = [line["account_id"], event["meter"], line["currency"]]
                if as_known_at is not None:
                    rates_sql += " AND p.recorded_at <= $4"
                    rates_args.append(as_known_at)
                rates_sql += """ AND NOT EXISTS (
                    SELECT 1 FROM pricing_versions AS newer
                    WHERE newer.supersedes_rate_id=p.rate_id AND newer.account_id=p.account_id"""
                if as_known_at is not None:
                    rates_sql += " AND newer.recorded_at <= $5"
                    rates_args.append(as_known_at)
                rates_sql += ")"
                rates = await conn.fetch(rates_sql, *rates_args)
                status, rate = resolve_rate(rates, event["occurred_at"])
    if rate:
        expected = calculate_rate_minor(event["quantity"], rate)
        difference = expected - billed
        result.update(selected_rate_id=rate["rate_id"], expected_minor=expected, difference_minor=difference)
        rule = await current_rule(
            conn,account_id=line["account_id"],rule_code="WRONG_RATE",
            occurred_at=event["occurred_at"],as_known_at=as_known_at,
        )
        if difference == 0:
            status = "matched"
        elif rule is None:
            status = "blocked_missing_rule"
        else:
            config = rule["config"]
            if isinstance(config,str):
                config = json.loads(config)
            minimum_difference = config.get("minimum_difference_minor",1)
            result["rule_version"] = rule["rule_version"]
            status = "within_tolerance" if abs(difference) < minimum_difference else "wrong_rate"
            if status == "wrong_rate" and persist:
                fid = finding_id(line["line_pk"])
                evidence_hash = digest([line["payload_digest"],event["payload_digest"],rate["payload_digest"],billed,expected])
                await conn.execute(
                    """INSERT INTO findings
                       (finding_id,line_pk,account_id,rule_code,rule_version,rule_digest,event_pk,
                        rate_id,billed_minor,expected_minor,difference_minor,evidence_digest)
                       VALUES($1,$2,$3,'WRONG_RATE',$4,$5,$6,$7,$8,$9,$10,$11)
                       ON CONFLICT(line_pk,rule_code) DO UPDATE SET
                         account_id=EXCLUDED.account_id,rule_version=EXCLUDED.rule_version,
                         rule_digest=EXCLUDED.rule_digest,event_pk=EXCLUDED.event_pk,rate_id=EXCLUDED.rate_id,
                         billed_minor=EXCLUDED.billed_minor,expected_minor=EXCLUDED.expected_minor,
                         difference_minor=EXCLUDED.difference_minor,evidence_digest=EXCLUDED.evidence_digest""",
                    fid,line["line_pk"],line["account_id"],rule["rule_version"],rule["rule_digest"],
                    event["event_pk"],rate["rate_id"],billed,expected,difference,evidence_hash,
                )
                result["finding_id"] = fid
    result["status"] = status
    input_hash = digest([line["payload_digest"], event["payload_digest"] if event else None, account_digest, rate["payload_digest"] if rate else None, result.get("rule_version"), result["status"]])
    if persist:
        await conn.execute("""INSERT INTO reconciliation_results(line_pk,status,selected_rate_id,expected_minor,billed_minor,difference_minor,input_digest)
            VALUES($1,$2,$3,$4,$5,$6,$7) ON CONFLICT(line_pk) DO UPDATE SET status=EXCLUDED.status,selected_rate_id=EXCLUDED.selected_rate_id,expected_minor=EXCLUDED.expected_minor,billed_minor=EXCLUDED.billed_minor,difference_minor=EXCLUDED.difference_minor,input_digest=EXCLUDED.input_digest""",
            line["line_pk"], status, result["selected_rate_id"], result["expected_minor"], billed, result["difference_minor"], input_hash)
    result["_input_digest"] = input_hash
    return result
