"""Versioned HTTP routes for billing operations."""
import asyncpg
import json
import html
import uuid
from datetime import datetime, timezone
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response

from .config import get_settings
from .contracts import (
    DecisionRequest,
    ImportBatchRequest,
    InvestigationRequest,
    LedgerReversalRequest,
    PeriodCloseRequest,
    ProposalPreviewRequest,
    ReconciliationRequest,
    contract_payload,
)
from .database import acquire_connection
from .domain import (
    TABLE,
    adjustment_id,
    digest,
    investigator_provider,
    proposal_id,
)
from .errors import error
from .ledger import ensure_open_period, post_adjustment, post_reversal
from .erp import csv_journal_export
from .repositories import add_audit, evidence_bundle, get_scoped_finding
from .workflow import approval_counts, ensure_approval_task
from .webhooks import enqueue_webhook_event
from .security import (
    actor,
    enforce_import_scope,
    importer,
    reject_synthetic_auth_when_hosted,
    reviewer,
)
from .services import import_one, reconcile_line


router = APIRouter()


def connection_factory(request: Request):
    async def open_connection():
        return await acquire_connection(request.app)

    return open_connection


@router.get("/v1/config")
async def public_config():
    settings = get_settings()
    mode = settings.billing_auth_mode
    if mode not in {"oidc", "local", "test"}:
        error(503, "auth_configuration_error", "BILLING_AUTH_MODE must be oidc, local, or test")
    reject_synthetic_auth_when_hosted(mode)
    if mode in {"local", "test"}:
        return {
            "auth_mode": mode,
            "api_base_url": settings.api_base_url.rstrip("/"),
        }
    issuer = settings.auth0_issuer
    audience = settings.auth0_audience
    client_id = settings.auth0_client_id
    origin = settings.public_origin
    parts = urlsplit(origin)
    if not issuer or not audience or not client_id or not parts.scheme or not parts.netloc:
        error(503, "identity_provider_not_configured", "Auth0 issuer, audience, client ID, and exact public origin must be configured")
    if parts.scheme != "https" or parts.path or parts.query or parts.fragment:
        error(503, "identity_provider_not_configured", "PUBLIC_ORIGIN must be an HTTPS origin without a path")
    return {
        "auth_mode": "oidc",
        "api_base_url": origin,
        "public_origin": origin,
        "issuer": issuer,
        "audience": audience,
        "client_id": client_id,
        "redirect_uri": origin + "/prototype/",
    }


@router.get("/v1/session")
async def session(user=Depends(actor)):
    """Return server-verified authorization context for dashboard affordances."""
    return {"role": user["role"], "account_id": user["account"]}


@router.post("/v1/imports")
async def imports(request: Request, body: ImportBatchRequest, user=Depends(importer)):
    body = contract_payload(body)
    if body.get("kind") not in TABLE or not isinstance(body.get("records"), list):
        error(422, "invalid_import", "kind and records array required")
    for item in body["records"]:
        enforce_import_scope(body["kind"], item, user)
    open_connection = connection_factory(request)
    return {"results": [await import_one(body["kind"], item, user, open_db=open_connection, add_audit=add_audit) for item in body["records"]]}


@router.post("/v1/reconciliations")
async def reconciliations(request: Request, body: ReconciliationRequest, user=Depends(actor)):
    body = contract_payload(body)
    if not body.get("issuer") or not body.get("invoice_id"):
        error(422, "invalid_invoice", "issuer and invoice_id required")
    conn = await acquire_connection(request.app)
    try:
        async with conn.transaction():
            cutoff = body.get("as_known_at")
            if cutoff is not None:
                if cutoff > datetime.now(timezone.utc):
                    error(422, "future_history_cutoff", "as_known_at cannot be in the future")
                lines = await conn.fetch(
                    """SELECT * FROM issued_invoice_lines
                       WHERE issuer=$1 AND invoice_id=$2 AND account_id=$3
                         AND recorded_at <= $4 AND issued_at <= $4
                       ORDER BY line_pk""",
                    body["issuer"], body["invoice_id"], user["account"], cutoff,
                )
                if not lines:
                    error(404, "invoice_not_found", "No issued lines were known for this account at as_known_at")
                internal = [await reconcile_line(conn, line, as_known_at=cutoff, persist=False) for line in lines]
                line_digests = [result.pop("_input_digest") for result in internal]
                issued = sum(result["billed_minor"] for result in internal)
                blocked = sum(result["expected_minor"] is None for result in internal)
                expected = None if blocked else sum(result["expected_minor"] for result in internal)
                totals = {"issued_minor": issued, "expected_minor": expected, "difference_minor": None if blocked else expected - issued, "blocked_count": blocked}
                cutoff_text = cutoff.isoformat().replace("+00:00", "Z")
                input_digest = digest({
                    "as_known_at": cutoff_text,
                    "lines": [{"line_pk": row["line_pk"], "input_digest": source_digest} for row, source_digest in zip(internal, line_digests)],
                })
                candidate_id = str(uuid.uuid4())
                await conn.execute(
                    """INSERT INTO reconciliation_runs(run_id,account_id,issuer,invoice_id,as_known_at,input_digest,totals)
                       VALUES($1,$2,$3,$4,$5,$6,$7)
                       ON CONFLICT(account_id,issuer,invoice_id,as_known_at,input_digest) DO NOTHING""",
                    candidate_id, user["account"], body["issuer"], body["invoice_id"], cutoff,
                    input_digest, json.dumps(totals, sort_keys=True, separators=(",", ":")),
                )
                run = await conn.fetchrow(
                    """SELECT run_id FROM reconciliation_runs
                       WHERE account_id=$1 AND issuer=$2 AND invoice_id=$3 AND as_known_at=$4 AND input_digest=$5""",
                    user["account"], body["issuer"], body["invoice_id"], cutoff, input_digest,
                )
                run_id = run["run_id"]
                for row, source_digest in zip(internal, line_digests):
                    await conn.execute(
                        """INSERT INTO reconciliation_run_lines
                           (run_id,account_id,line_pk,status,selected_rate_id,billed_minor,expected_minor,difference_minor,input_digest)
                           VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9) ON CONFLICT(run_id,line_pk) DO NOTHING""",
                        run_id, user["account"], row["line_pk"], row["status"], row["selected_rate_id"],
                        row["billed_minor"], row["expected_minor"], row["difference_minor"], source_digest,
                    )
                await add_audit(conn, user["id"], "reconciliation_as_known", run_id, input_digest, run_id)
                for result in internal:
                    result.pop("_input_digest", None)
                return {"run_id": run_id, "as_known_at": cutoff_text, "results": internal, "totals": totals}

            lines = await conn.fetch(
                "SELECT * FROM issued_invoice_lines WHERE issuer=$1 AND invoice_id=$2 AND account_id=$3 ORDER BY line_pk",
                body["issuer"], body["invoice_id"], user["account"],
            )
            if not lines:
                error(404, "invoice_not_found", "No issued lines for this account on the invoice")
            results = [await reconcile_line(conn, line) for line in lines]
            for result in results:
                result.pop("_input_digest", None)
            issued = sum(r["billed_minor"] for r in results)
            blocked = sum(r["expected_minor"] is None for r in results)
            expected = None if blocked else sum(r["expected_minor"] for r in results)
            output = {"results": results, "totals": {"issued_minor": issued, "expected_minor": expected, "difference_minor": None if blocked else expected - issued, "blocked_count": blocked}}
            await add_audit(conn, user["id"], "reconciliation", body["invoice_id"], digest(output), str(uuid.uuid4()))
            return output
    finally:
        await conn.close()


@router.get("/v1/invoices/{issuer}/{invoice_id}")
async def invoice_snapshot(request: Request, issuer: str, invoice_id: str, user=Depends(actor)):
    """Read issued lines, current reconciliation, proposal state, and separate adjustments."""
    conn = await acquire_connection(request.app)
    try:
        rows = await conn.fetch("""
            SELECT l.line_pk, l.account_id, l.currency, l.billed_minor,
                   r.status, r.selected_rate_id, r.expected_minor, r.difference_minor,
                   f.finding_id,
                   p.proposal_id, p.proposal_hash, p.status AS proposal_status,
                   p.amount_minor AS proposal_amount_minor,
                   p.currency AS proposal_currency,
                   d.decision_id, d.decision,
                   a.adjustment_id, a.amount_minor AS adjustment_amount_minor,
                   a.currency AS adjustment_currency
            FROM issued_invoice_lines AS l
            LEFT JOIN reconciliation_results AS r ON r.line_pk=l.line_pk
            LEFT JOIN findings AS f
              ON f.line_pk=l.line_pk AND f.account_id=l.account_id AND f.rule_code='WRONG_RATE'
            LEFT JOIN adjustment_proposals AS p
              ON p.finding_id=f.finding_id AND p.account_id=l.account_id
            LEFT JOIN LATERAL (
                SELECT ar.decision_id,ar.decision
                FROM approval_records ar
                WHERE ar.proposal_id=p.proposal_id AND ar.account_id=l.account_id
                ORDER BY ar.approval_sequence DESC LIMIT 1
            ) AS d ON true
            LEFT JOIN approved_adjustments AS a
              ON a.proposal_id=p.proposal_id AND a.account_id=l.account_id
            WHERE l.issuer=$1 AND l.invoice_id=$2 AND l.account_id=$3
            ORDER BY l.line_pk
        """, issuer, invoice_id, user["account"])
        if not rows:
            error(404, "invoice_not_found", "No issued lines for this account on the invoice")

        issued = sum(row["billed_minor"] for row in rows)
        reconciled = all(row["status"] is not None for row in rows)
        blocked = sum(row["status"] is not None and row["expected_minor"] is None for row in rows)
        expected = sum(row["expected_minor"] for row in rows) if reconciled and not blocked else None
        difference = expected - issued if expected is not None else None

        lines = []
        proposals = {}
        adjustments = {}
        for row in rows:
            lines.append({
                "line_pk": row["line_pk"],
                "billed_minor": row["billed_minor"],
                "status": row["status"],
                "selected_rate_id": row["selected_rate_id"],
                "expected_minor": row["expected_minor"],
                "difference_minor": row["difference_minor"],
                "finding_id": row["finding_id"],
                "proposal_id": row["proposal_id"],
            })
            if row["proposal_id"]:
                proposals[row["proposal_id"]] = {
                    "proposal_id": row["proposal_id"],
                    "finding_id": row["finding_id"],
                    "proposal_hash": row["proposal_hash"],
                    "status": row["proposal_status"],
                    "amount_minor": row["proposal_amount_minor"],
                    "currency": row["proposal_currency"],
                    "issued_minor": issued,
                    "net_after_adjustment_minor": issued + row["proposal_amount_minor"],
                    "decision_id": row["decision_id"],
                    "decision": row["decision"],
                }
            if row["adjustment_id"]:
                adjustments[row["adjustment_id"]] = {
                    "adjustment_id": row["adjustment_id"],
                    "proposal_id": row["proposal_id"],
                    "decision_id": row["decision_id"],
                    "amount_minor": row["adjustment_amount_minor"],
                    "currency": row["adjustment_currency"],
                }
        adjustment_total = sum(item["amount_minor"] for item in adjustments.values())
        return {
            "issuer": issuer,
            "invoice_id": invoice_id,
            "currency": rows[0]["currency"],
            "reconciled": reconciled,
            "lines": lines,
            "proposals": list(proposals.values()),
            "adjustments": list(adjustments.values()),
            "totals": {
                "issued_minor": issued,
                "expected_minor": expected,
                "difference_minor": difference,
                "blocked_count": blocked,
                "adjustment_minor": adjustment_total,
                "approved_adjustment_count": len(adjustments),
                "net_minor": issued + adjustment_total,
            },
        }
    finally:
        await conn.close()


@router.get("/v1/findings/{finding_id}")
async def finding(request: Request, finding_id: str, user=Depends(actor)):
    conn = await acquire_connection(request.app)
    try:
        f, line = await get_scoped_finding(conn, finding_id, user)
        bundle = await evidence_bundle(conn, finding_id, user["account"])
        return {"finding_id": f["finding_id"], "line_pk": f["line_pk"], "event_pk": f["event_pk"], "selected_rate_id": f["rate_id"], "rule_code": f["rule_code"], "billed_minor": f["billed_minor"], "expected_minor": f["expected_minor"], "difference_minor": f["difference_minor"], "currency": line["currency"], "evidence_digest": f["evidence_digest"], "provenance_label": bundle["provenance_label"]}
    finally:
        await conn.close()


@router.get("/v1/findings/{finding_id}/evidence")
async def evidence(request: Request, finding_id: str, user=Depends(actor)):
    conn = await acquire_connection(request.app)
    try:
        await get_scoped_finding(conn, finding_id, user)
        return await evidence_bundle(conn, finding_id, user["account"])
    finally:
        await conn.close()


@router.post("/v1/findings/{finding_id}/proposals")
async def proposals(request: Request, finding_id: str, body: ProposalPreviewRequest, user=Depends(actor)):
    body = contract_payload(body)
    conn = await acquire_connection(request.app)
    try:
        async with conn.transaction():
            f, line = await get_scoped_finding(conn, finding_id, user)
            if body.get("expected_evidence_digest") != f["evidence_digest"]:
                error(409, "stale_evidence", "Evidence digest changed")
            if not f["difference_minor"]:
                error(422, "zero_difference", "No economic correction")
            scope = f"{f['line_pk']}:WRONG_RATE"
            key = digest([scope, line["currency"], f["billed_minor"], f["expected_minor"]])
            phash = digest([key, f["difference_minor"], f["rule_version"], f["rule_digest"]])
            pid = proposal_id(finding_id)
            inserted = await conn.execute(
                """INSERT INTO adjustment_proposals
                   (proposal_id,finding_id,account_id,created_by,rule_version,rule_digest,
                    correction_key,correction_scope,amount_minor,currency,billed_minor,
                    expected_minor,proposal_hash,status)
                   VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,'proposed')
                   ON CONFLICT(correction_key) DO NOTHING""",
                pid,finding_id,user["account"],user["id"],f["rule_version"],f["rule_digest"],
                key,scope,f["difference_minor"],line["currency"],f["billed_minor"],f["expected_minor"],phash,
            )
            if inserted == "INSERT 0 1":
                await add_audit(conn,user["id"],"proposal_created",pid,phash,str(uuid.uuid4()))
            proposal = await conn.fetchrow(
                "SELECT * FROM adjustment_proposals WHERE correction_key=$1 AND account_id=$2",
                key,user["account"],
            )
            task = await ensure_approval_task(conn,proposal)
            received,_ = await approval_counts(conn,proposal["proposal_id"],user["account"])
            issued = await conn.fetchval(
                """SELECT sum(billed_minor) FROM issued_invoice_lines
                   WHERE issuer=$1 AND invoice_id=$2 AND account_id=$3""",
                line["issuer"],line["invoice_id"],user["account"],
            )
            return {
                "proposal_id":proposal["proposal_id"],"correction_key":key,
                "proposal_hash":proposal["proposal_hash"],"status":proposal["status"],
                "amount_minor":proposal["amount_minor"],"currency":proposal["currency"],
                "issued_minor":issued,"net_after_adjustment_minor":issued+proposal["amount_minor"],
                "rule_version":proposal["rule_version"],"approval_policy_version":task["policy_version"],
                "approvals_required":task["required_approvals"],"approvals_received":received,
            }
    finally:
        await conn.close()


@router.post("/v1/proposals/{proposal_id}/decisions")
async def decisions(request: Request, proposal_id: str, body: DecisionRequest, user=Depends(reviewer)):
    body = contract_payload(body)
    desired = {"approve":"approved","reject":"rejected"}.get(body.get("decision"))
    if not desired or not isinstance(body.get("request_key"),str) or not body["request_key"] or not body.get("expected_proposal_hash"):
        error(422,"invalid_decision","decision, request_key and expected_proposal_hash required")
    conn=await acquire_connection(request.app)
    try:
        async with conn.transaction():
            p=await conn.fetchrow(
                "SELECT * FROM adjustment_proposals WHERE proposal_id=$1 AND account_id=$2 FOR UPDATE",
                proposal_id,user["account"],
            )
            if not p:
                error(404,"proposal_not_found","Proposal not found")
            if p["proposal_hash"]!=body["expected_proposal_hash"]:
                error(409,"stale_proposal","Proposal hash changed")
            if p["created_by"]==user["id"]:
                error(403,"maker_cannot_review","The proposal author cannot decide their own proposal")
            used=await conn.fetchrow(
                "SELECT proposal_id FROM approval_records WHERE request_key=$1 AND account_id=$2",
                body["request_key"],user["account"],
            )
            if used and used["proposal_id"]!=proposal_id:
                error(409,"request_key_conflict","Request key belongs to another proposal")
            task=await conn.fetchrow(
                "SELECT * FROM approval_tasks WHERE proposal_id=$1 AND account_id=$2 FOR UPDATE",
                proposal_id,user["account"],
            )
            if task is None:
                error(409,"approval_task_missing","Approval workflow is not initialized for this proposal")
            approvals_received,rejections_received=await approval_counts(conn,proposal_id,user["account"])
            if used:
                prior=await conn.fetchrow(
                    "SELECT decision_id,decision FROM approval_records WHERE request_key=$1 AND account_id=$2",
                    body["request_key"],user["account"],
                )
                if prior["decision"]==desired:
                    status_value=p["status"] if p["status"] in {"approved","rejected"} else "pending_approval"
                    return {
                        "status":status_value,"decision_id":prior["decision_id"],
                        "adjustment_id":adjustment_id(proposal_id) if status_value=="approved" else None,
                        "amount_minor":p["amount_minor"] if status_value=="approved" else None,
                        "approvals_received":approvals_received,
                        "approvals_required":task["required_approvals"],
                    }
                error(409,"request_key_conflict","Request key was already used for a different decision")
            if p["status"] in {"approved","rejected"}:
                if p["status"]!=desired:
                    error(409,"terminal_conflict","Proposal has an opposite terminal decision")
                prior=await conn.fetchrow(
                    """SELECT decision_id FROM approval_records
                       WHERE proposal_id=$1 AND account_id=$2 ORDER BY approval_sequence DESC LIMIT 1""",
                    proposal_id,user["account"],
                )
                return {
                    "status":p["status"],"decision_id":prior["decision_id"],
                    "adjustment_id":adjustment_id(proposal_id) if p["status"]=="approved" else None,
                    "amount_minor":p["amount_minor"] if p["status"]=="approved" else None,
                    "approvals_received":approvals_received,
                    "approvals_required":task["required_approvals"],
                }
            prior_vote=await conn.fetchrow(
                "SELECT decision_id FROM approval_records WHERE proposal_id=$1 AND reviewer=$2",
                proposal_id,user["id"],
            )
            if prior_vote:
                error(409,"reviewer_already_voted","A reviewer may record only one vote per proposal")
            line=await conn.fetchrow(
                "SELECT issued_at FROM issued_invoice_lines WHERE line_pk=$1 AND account_id=$2",
                p["correction_scope"].split(":")[0],user["account"],
            )
            if not line:
                error(404,"proposal_not_found","Proposal not found")
            period=None
            if desired=="approved":
                prior=await conn.fetchrow(
                    """SELECT proposal_id FROM approved_adjustments
                       WHERE correction_scope=$1 AND account_id=$2""",
                    p["correction_scope"],user["account"],
                )
                if prior and prior["proposal_id"]!=proposal_id:
                    error(409,"scope_already_approved","A different correction is already approved")
                if p["amount_minor"]==0:
                    error(422,"zero_adjustment","A zero-value proposal cannot create a journal")
                period=await ensure_open_period(conn,user["account"],line["issued_at"],user["id"])
                if period["status"]!="open":
                    error(409,"accounting_period_closed","The invoice's accounting period is closed")
            decision_id=str(uuid.uuid4())
            sequence=approvals_received+rejections_received+1
            await conn.execute(
                """INSERT INTO approval_records
                   (decision_id,proposal_id,account_id,approval_sequence,policy_version,
                    decision,reviewer,request_key,proposal_hash)
                   VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9)""",
                decision_id,proposal_id,user["account"],sequence,task["policy_version"],
                desired,user["id"],body["request_key"],p["proposal_hash"],
            )
            if desired=="rejected":
                await conn.execute(
                    "UPDATE adjustment_proposals SET status='rejected' WHERE proposal_id=$1 AND account_id=$2",
                    proposal_id,user["account"],
                )
                await conn.execute(
                    """UPDATE approval_tasks SET status='rejected',closed_at=now()
                       WHERE proposal_id=$1 AND account_id=$2""",proposal_id,user["account"],
                )
                await add_audit(conn,user["id"],"decision_rejected",proposal_id,
                    digest({"proposal_hash":p["proposal_hash"],"decision_id":decision_id}),body["request_key"])
                await enqueue_webhook_event(
                    conn,account_id=user["account"],event_type="billing.adjustment.rejected.v1",
                    event_id=decision_id,payload={
                        "event_id":decision_id,"type":"billing.adjustment.rejected.v1",
                        "account_id":user["account"],"proposal_id":proposal_id,
                        "decision_id":decision_id,"amount_minor":p["amount_minor"],
                        "currency":p["currency"],
                    },
                )
                return {"status":"rejected","decision_id":decision_id,"adjustment_id":None,
                        "amount_minor":None,"approvals_received":approvals_received,
                        "approvals_required":task["required_approvals"]}
            approvals_received+=1
            if approvals_received<task["required_approvals"]:
                await add_audit(conn,user["id"],"approval_vote_recorded",proposal_id,
                    digest({"proposal_hash":p["proposal_hash"],"sequence":sequence}),body["request_key"])
                return {"status":"pending_approval","decision_id":decision_id,"adjustment_id":None,
                        "amount_minor":None,"approvals_received":approvals_received,
                        "approvals_required":task["required_approvals"]}
            adjustment_key=adjustment_id(proposal_id)
            await conn.execute(
                """INSERT INTO approved_adjustments
                   (adjustment_id,proposal_id,decision_id,correction_scope,amount_minor,currency,account_id)
                   VALUES($1,$2,$3,$4,$5,$6,$7)""",
                adjustment_key,proposal_id,decision_id,p["correction_scope"],
                p["amount_minor"],p["currency"],user["account"],
            )
            journal_id=await post_adjustment(
                conn,account_id=user["account"],period_id=period["period_id"],
                adjustment_id=adjustment_key,amount_minor=p["amount_minor"],
                currency=p["currency"],decision_id=decision_id,
            )
            await conn.execute(
                "UPDATE adjustment_proposals SET status='approved' WHERE proposal_id=$1 AND account_id=$2",
                proposal_id,user["account"],
            )
            await conn.execute(
                """UPDATE approval_tasks SET status='approved',closed_at=now()
                   WHERE proposal_id=$1 AND account_id=$2""",proposal_id,user["account"],
            )
            await add_audit(conn,user["id"],"decision_approved",proposal_id,
                digest({"proposal_hash":p["proposal_hash"],"journal_id":journal_id,"decision_id":decision_id}),
                body["request_key"])
            await enqueue_webhook_event(
                conn,account_id=user["account"],event_type="billing.adjustment.approved.v1",
                event_id=decision_id,payload={
                    "event_id":decision_id,"type":"billing.adjustment.approved.v1",
                    "account_id":user["account"],"proposal_id":proposal_id,
                    "decision_id":decision_id,"adjustment_id":adjustment_key,
                    "journal_id":journal_id,"amount_minor":p["amount_minor"],
                    "currency":p["currency"],
                },
            )
            return {"status":"approved","decision_id":decision_id,"adjustment_id":adjustment_key,
                    "amount_minor":p["amount_minor"],"approvals_received":approvals_received,
                    "approvals_required":task["required_approvals"]}
    except asyncpg.UniqueViolationError:
        winner=await conn.fetchrow(
            """SELECT p.status,p.proposal_hash,p.amount_minor,a.decision_id
               FROM adjustment_proposals p
               JOIN approval_records a ON a.proposal_id=p.proposal_id AND a.account_id=p.account_id
               WHERE p.proposal_id=$1 AND p.account_id=$2
               ORDER BY a.approval_sequence DESC LIMIT 1""",
            proposal_id,user["account"],
        )
        if winner and winner["proposal_hash"]==body["expected_proposal_hash"] and winner["status"]==desired:
            count=await conn.fetchval(
                "SELECT count(*) FROM approval_records WHERE proposal_id=$1 AND account_id=$2 AND decision='approved'",
                proposal_id,user["account"],
            )
            task=await conn.fetchrow(
                "SELECT required_approvals FROM approval_tasks WHERE proposal_id=$1 AND account_id=$2",
                proposal_id,user["account"],
            )
            return {"status":winner["status"],"decision_id":winner["decision_id"],
                    "adjustment_id":adjustment_id(proposal_id) if desired=="approved" else None,
                    "amount_minor":winner["amount_minor"] if desired=="approved" else None,
                    "approvals_received":count,"approvals_required":task["required_approvals"]}
        error(409,"decision_conflict","A correction or request key was already committed")
    finally:
        await conn.close()


@router.post("/v1/ledger/periods/{period_id}/close")
async def close_ledger_period(request: Request, period_id: str, body: PeriodCloseRequest, user=Depends(reviewer)):
    body = contract_payload(body)
    conn = await acquire_connection(request.app)
    try:
        async with conn.transaction():
            used = await conn.fetchrow(
                "SELECT period_id,account_id FROM ledger_period_events WHERE request_key=$1",
                body["request_key"],
            )
            if used:
                if used["account_id"] == user["account"] and used["period_id"] == period_id:
                    return {"period_id": period_id, "status": "closed"}
                error(409, "request_key_conflict", "Request key belongs to another period action")
            period = await conn.fetchrow(
                "SELECT * FROM ledger_periods WHERE period_id=$1 AND account_id=$2 FOR UPDATE",
                period_id, user["account"],
            )
            if not period:
                error(404, "period_not_found", "Accounting period not found")
            if period["status"] != "open":
                error(409, "accounting_period_closed", "Accounting period is already closed")
            await conn.execute(
                "UPDATE ledger_periods SET status='closed',closed_at=now() WHERE period_id=$1 AND account_id=$2",
                period_id, user["account"],
            )
            await conn.execute(
                """INSERT INTO ledger_period_events
                   (event_id,period_id,account_id,action,actor,request_key)
                   VALUES($1,$2,$3,'closed',$4,$5)""",
                str(uuid.uuid4()), period_id, user["account"], user["id"], body["request_key"],
            )
            await add_audit(conn, user["id"], "ledger_period_closed", period_id, digest([period_id,body["request_key"]]), body["request_key"])
            return {"period_id": period_id, "status": "closed"}
    finally:
        await conn.close()


@router.post("/v1/ledger/transactions/{transaction_id}/reversals")
async def reverse_ledger_transaction(request: Request, transaction_id: str, body: LedgerReversalRequest, user=Depends(reviewer)):
    body = contract_payload(body)
    conn = await acquire_connection(request.app)
    try:
        async with conn.transaction():
            used = await conn.fetchrow(
                "SELECT transaction_id,account_id,reversal_of FROM ledger_transactions WHERE request_key=$1",
                body["request_key"],
            )
            if used:
                if used["account_id"] == user["account"] and used["reversal_of"] == transaction_id:
                    return {"status": "reversed", "transaction_id": used["transaction_id"], "reversal_of": transaction_id}
                error(409, "request_key_conflict", "Request key belongs to another ledger action")
            original = await conn.fetchrow(
                """SELECT transaction_id,account_id,period_id,currency,reversal_of
                   FROM ledger_transactions
                   WHERE transaction_id=$1 AND account_id=$2 FOR UPDATE""",
                transaction_id, user["account"],
            )
            if not original:
                error(404, "ledger_transaction_not_found", "Ledger transaction not found")
            if original["reversal_of"] is not None:
                error(409, "invalid_reversal", "A reversal transaction cannot be reversed")
            existing = await conn.fetchrow(
                "SELECT transaction_id FROM ledger_transactions WHERE reversal_of=$1 AND account_id=$2",
                transaction_id, user["account"],
            )
            if existing:
                error(409, "already_reversed", "This journal already has a full reversal")
            period = await ensure_open_period(conn, user["account"], datetime.now(timezone.utc), user["id"])
            if period["status"] != "open":
                error(409, "accounting_period_closed", "The current reversal period is closed")
            reversal_id = await post_reversal(
                conn, account_id=user["account"], period_id=period["period_id"],
                original=original, request_key=body["request_key"],
            )
            await add_audit(
                conn, user["id"], "ledger_transaction_reversed", transaction_id,
                digest([transaction_id,reversal_id,body["request_key"]]), body["request_key"],
            )
            return {"status": "reversed", "transaction_id": reversal_id, "reversal_of": transaction_id}
    finally:
        await conn.close()


@router.get("/v1/ledger/adjustments/{adjustment_id}")
async def ledger_adjustment(request: Request, adjustment_id: str, user=Depends(actor)):
    conn = await acquire_connection(request.app)
    try:
        header = await conn.fetchrow(
            """SELECT transaction_id,account_id,period_id,currency,economic_effect_key,
                      adjustment_id,reversal_of,posted_at
               FROM ledger_transactions
               WHERE adjustment_id=$1 AND account_id=$2""",
            adjustment_id, user["account"],
        )
        if not header:
            error(404, "ledger_adjustment_not_found", "Ledger journal for this adjustment not found")
        postings = await conn.fetch(
            """SELECT line_no,account_code,debit_minor,credit_minor
               FROM ledger_postings WHERE transaction_id=$1 AND account_id=$2 ORDER BY line_no""",
            header["transaction_id"], user["account"],
        )
        return {"transaction": dict(header), "postings": [dict(row) for row in postings]}
    finally:
        await conn.close()


@router.get("/v1/ledger/transactions/{transaction_id}/exports/erp")
async def export_erp_journal(request: Request,transaction_id: str,user=Depends(actor)):
    conn=await acquire_connection(request.app)
    try:
        transaction=await conn.fetchrow(
            "SELECT * FROM ledger_transactions WHERE transaction_id=$1 AND account_id=$2",
            transaction_id,user["account"],
        )
        if not transaction:
            error(404,"ledger_transaction_not_found","Ledger transaction not found")
        postings=await conn.fetch(
            """SELECT line_no,account_code,debit_minor,credit_minor
               FROM ledger_postings WHERE transaction_id=$1 AND account_id=$2 ORDER BY line_no""",
            transaction_id,user["account"],
        )
        try:
            content=csv_journal_export(transaction,postings)
        except ValueError:
            error(409,"journal_export_unbalanced","Only balanced posted journals can be exported")
        return Response(content=content,media_type="text/csv",
                        headers={"Content-Disposition":'attachment; filename="ledger-journal.csv"'})
    finally:
        await conn.close()


@router.get("/v1/ledger/transactions/{transaction_id}")
async def ledger_transaction(request: Request, transaction_id: str, user=Depends(actor)):
    conn = await acquire_connection(request.app)
    try:
        header = await conn.fetchrow(
            """SELECT transaction_id,account_id,period_id,currency,economic_effect_key,
                      adjustment_id,reversal_of,posted_at
               FROM ledger_transactions
               WHERE transaction_id=$1 AND account_id=$2""",
            transaction_id, user["account"],
        )
        if not header:
            error(404, "ledger_transaction_not_found", "Ledger transaction not found")
        postings = await conn.fetch(
            """SELECT line_no,account_code,debit_minor,credit_minor
               FROM ledger_postings WHERE transaction_id=$1 AND account_id=$2 ORDER BY line_no""",
            transaction_id, user["account"],
        )
        return {"transaction": dict(header), "postings": [dict(row) for row in postings]}
    finally:
        await conn.close()


@router.post("/v1/findings/{finding_id}/investigations")
async def investigations(request: Request, finding_id: str, body: InvestigationRequest, user=Depends(actor)):
    body = contract_payload(body)
    conn = await acquire_connection(request.app)
    try:
        await get_scoped_finding(conn, finding_id, user)
        bundle = await evidence_bundle(conn, finding_id, user["account"])
        if body.get("evidence_digest") != bundle["evidence_digest"]:
            error(409, "stale_evidence", "Evidence digest changed")
        try:
            draft = investigator_provider(bundle)
        except Exception:
            error(503, "investigator_unavailable", "Investigator unavailable")
        allowed = {item["evidence_id"] for item in bundle["items"]}
        for hypothesis in draft:
            cited = hypothesis["supporting_evidence_ids"] + hypothesis["counterevidence_ids"]
            if not cited or not set(cited) <= allowed:
                error(422, "invalid_citation", "Investigator cited absent evidence")
            if bundle["provenance_label"] == "inferred":
                hypothesis["provenance_label"] = "inferred"
            hypothesis["explanation"] = html.escape(str(hypothesis["explanation"]))
        return {"finding_id": finding_id, "evidence_digest": bundle["evidence_digest"], "hypotheses": draft, "provider": "deterministic-substitute"}
    finally:
        await conn.close()
