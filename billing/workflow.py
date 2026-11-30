"""Account-scoped rule and approval workflow helpers."""
import json
from datetime import datetime, timezone

from .domain import digest
from .errors import error
from .repositories import add_audit


async def current_rule(conn, *, account_id, rule_code, occurred_at, as_known_at=None):
    knowledge_time = as_known_at or datetime.now(timezone.utc)
    return await conn.fetchrow(
        """SELECT r.* FROM reconciliation_rule_versions r
           WHERE r.account_id=$1 AND r.rule_code=$2
             AND r.effective_from <= $3
             AND (r.effective_to IS NULL OR $3 < r.effective_to)
             AND r.recorded_at <= $4
             AND NOT EXISTS (
                 SELECT 1 FROM reconciliation_rule_versions n
                 WHERE n.account_id=r.account_id AND n.rule_code=r.rule_code
                   AND n.supersedes_version=r.rule_version
                   AND n.recorded_at <= $4 AND n.effective_from <= $3
             )
           ORDER BY r.rule_version DESC LIMIT 1""",
        account_id,rule_code,occurred_at,knowledge_time,
    )


async def current_policy(conn, *, account_id, currency, effective_at=None):
    at=effective_at or datetime.now(timezone.utc)
    return await conn.fetchrow(
        """SELECT p.* FROM approval_policy_versions p
           WHERE p.account_id=$1 AND p.currency=$2
             AND p.effective_from <= $3
             AND (p.effective_to IS NULL OR $3 < p.effective_to)
             AND p.recorded_at <= $3
             AND NOT EXISTS (
                 SELECT 1 FROM approval_policy_versions n
                 WHERE n.account_id=p.account_id AND n.currency=p.currency
                   AND n.supersedes_version=p.policy_version
                   AND n.recorded_at <= $3 AND n.effective_from <= $3
             )
           ORDER BY p.policy_version DESC LIMIT 1""",
        account_id,currency,at,
    )


async def ensure_approval_task(conn, proposal):
    existing=await conn.fetchrow(
        "SELECT * FROM approval_tasks WHERE proposal_id=$1 AND account_id=$2 FOR UPDATE",
        proposal["proposal_id"],proposal["account_id"],
    )
    if existing:
        return existing
    policy=await current_policy(conn,account_id=proposal["account_id"],currency=proposal["currency"])
    if policy is None:
        error(409,"approval_policy_missing","No active approval policy is configured for this account and currency")
    needed=policy["high_value_required_approvals"] if abs(proposal["amount_minor"]) > policy["single_approval_limit_minor"] else 1
    return await conn.fetchrow(
        """INSERT INTO approval_tasks
           (proposal_id,account_id,currency,policy_version,required_approvals,maker_id,status,escalation_deadline)
           VALUES($1,$2,$3,$4,$5,$6,'pending',now()+($7*interval '1 second'))
           ON CONFLICT(proposal_id) DO UPDATE SET proposal_id=EXCLUDED.proposal_id
           RETURNING *""",
        proposal["proposal_id"],proposal["account_id"],proposal["currency"],
        policy["policy_version"],needed,proposal["created_by"],policy["escalation_after_seconds"],
    )


async def approval_counts(conn, proposal_id, account_id):
    row=await conn.fetchrow(
        """SELECT count(*) FILTER(WHERE decision='approved')::integer AS approved,
                  count(*) FILTER(WHERE decision='rejected')::integer AS rejected
           FROM approval_records WHERE proposal_id=$1 AND account_id=$2""",
        proposal_id,account_id,
    )
    return row["approved"],row["rejected"]


async def record_due_escalations(conn, *, now_override=None):
    cutoff=now_override or datetime.now(timezone.utc)
    deltas=0
    async with conn.transaction():
        accounts=await conn.fetch(
            """SELECT DISTINCT account_id FROM approval_tasks
               WHERE status='pending' AND escalation_deadline<=$1 ORDER BY account_id""",
            cutoff,
        )
        for account in accounts:
            account_id=account["account_id"]
            rows=await conn.fetch(
                """UPDATE approval_tasks SET status='escalated',escalated_at=$2
                   WHERE account_id=$1 AND status='pending' AND escalation_deadline<=$2
                   RETURNING proposal_id,account_id,policy_version""",
                account_id,cutoff,
            )
            for row in rows:
                await add_audit(
                    conn,"system:approval-escalator","approval_escalated",row["proposal_id"],
                    digest([row["proposal_id"],row["account_id"],row["policy_version"]]),
                    "approval-escalation:"+row["proposal_id"],
                )
            deltas+=len(rows)
    return deltas
