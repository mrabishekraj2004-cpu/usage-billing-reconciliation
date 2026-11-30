"""Account-scoped administrative workflow version endpoints and reviewer inbox."""
import json
import uuid

from fastapi import APIRouter, Depends, Request

from .contracts import ApprovalPolicyVersionRequest, RuleVersionRequest, WebhookSubscriptionRequest, contract_payload
from .database import acquire_connection
from .domain import digest
from .errors import error
from .repositories import add_audit
from .security import admin, reviewer
from .config import get_settings
from .webhooks import WebhookTargetError, normalize_webhook_target, validate_webhook_target


router=APIRouter()


@router.get("/v1/admin/rules")
async def list_rule_versions(request: Request,user=Depends(admin)):
    conn=await acquire_connection(request.app)
    try:
        rows=await conn.fetch(
            """SELECT rule_code,rule_version,config,rule_digest,effective_from,effective_to,recorded_at,
                      supersedes_version
               FROM reconciliation_rule_versions WHERE account_id=$1
               ORDER BY rule_code,rule_version""",user["account"],
        )
        return {"versions":[{**dict(row),"config":json.loads(row["config"]) if isinstance(row["config"],str) else row["config"]} for row in rows]}
    finally:
        await conn.close()


@router.post("/v1/admin/rules")
async def create_rule_version(request: Request,body: RuleVersionRequest,user=Depends(admin)):
    body=contract_payload(body)
    conn=await acquire_connection(request.app)
    try:
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1,0))",user["account"]+":rule:"+body["rule_code"])
            latest=await conn.fetchrow(
                """SELECT rule_version FROM reconciliation_rule_versions
                   WHERE account_id=$1 AND rule_code=$2 ORDER BY rule_version DESC LIMIT 1 FOR UPDATE""",
                user["account"],body["rule_code"],
            )
            if not latest or latest["rule_version"]!=body["supersedes_version"]:
                error(409,"rule_version_conflict","supersedes_version must name the current account rule version")
            version=latest["rule_version"]+1
            config={"minimum_difference_minor":body["minimum_difference_minor"]}
            rule_digest=digest([user["account"],body["rule_code"],version,config,body["effective_from"].isoformat()])
            await conn.execute(
                """INSERT INTO reconciliation_rule_versions
                   (account_id,rule_code,rule_version,config,rule_digest,effective_from,supersedes_version)
                   VALUES($1,$2,$3,$4::jsonb,$5,$6,$7)""",
                user["account"],body["rule_code"],version,json.dumps(config,sort_keys=True),rule_digest,
                body["effective_from"],body["supersedes_version"],
            )
            await add_audit(conn,user["id"],"rule_version_created",body["rule_code"],
                            rule_digest,"rule:"+user["account"]+":"+str(version))
            return {"rule_code":body["rule_code"],"rule_version":version,"rule_digest":rule_digest}
    finally:
        await conn.close()


@router.get("/v1/admin/approval-policies")
async def list_approval_policy_versions(request: Request,user=Depends(admin)):
    conn=await acquire_connection(request.app)
    try:
        rows=await conn.fetch(
            """SELECT currency,policy_version,single_approval_limit_minor,
                      high_value_required_approvals,escalation_after_seconds,
                      effective_from,effective_to,recorded_at,supersedes_version
               FROM approval_policy_versions WHERE account_id=$1
               ORDER BY currency,policy_version""",user["account"],
        )
        return {"versions":[dict(row) for row in rows]}
    finally:
        await conn.close()


@router.post("/v1/admin/approval-policies")
async def create_approval_policy_version(request: Request,body: ApprovalPolicyVersionRequest,user=Depends(admin)):
    body=contract_payload(body)
    conn=await acquire_connection(request.app)
    try:
        account=await conn.fetchrow("SELECT currency FROM accounts WHERE account_id=$1",user["account"])
        if account is None or account["currency"]!=body["currency"]:
            error(422,"unsupported_policy_currency","Approval policy currency must match the account currency")
        async with conn.transaction():
            lock=user["account"]+":policy:"+body["currency"]
            await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1,0))",lock)
            latest=await conn.fetchrow(
                """SELECT policy_version FROM approval_policy_versions
                   WHERE account_id=$1 AND currency=$2 ORDER BY policy_version DESC LIMIT 1 FOR UPDATE""",
                user["account"],body["currency"],
            )
            if not latest or latest["policy_version"]!=body["supersedes_version"]:
                error(409,"policy_version_conflict","supersedes_version must name the current account policy version")
            version=latest["policy_version"]+1
            policy_digest=digest([user["account"],body["currency"],version,body["single_approval_limit_minor"],body["high_value_required_approvals"],body["escalation_after_seconds"],body["effective_from"].isoformat()])
            await conn.execute(
                """INSERT INTO approval_policy_versions
                   (account_id,currency,policy_version,single_approval_limit_minor,
                    high_value_required_approvals,escalation_after_seconds,effective_from,supersedes_version)
                   VALUES($1,$2,$3,$4,$5,$6,$7,$8)""",
                user["account"],body["currency"],version,body["single_approval_limit_minor"],
                body["high_value_required_approvals"],body["escalation_after_seconds"],
                body["effective_from"],body["supersedes_version"],
            )
            await add_audit(conn,user["id"],"approval_policy_version_created",
                            body["currency"],policy_digest,"policy:"+user["account"]+":"+str(version))
            return {"currency":body["currency"],"policy_version":version,"policy_digest":policy_digest}
    finally:
        await conn.close()


@router.get("/v1/admin/webhooks")
async def list_webhook_subscriptions(request: Request,user=Depends(admin)):
    conn=await acquire_connection(request.app)
    try:
        rows=await conn.fetch(
            """SELECT subscription_id,endpoint_url,event_types,enabled,created_by,created_at
               FROM webhook_subscriptions WHERE account_id=$1
               ORDER BY created_at DESC,subscription_id DESC""",user["account"],
        )
        return {"subscriptions":[dict(row) for row in rows]}
    finally:
        await conn.close()


@router.post("/v1/admin/webhooks",status_code=201)
async def create_webhook_subscription(request: Request,body: WebhookSubscriptionRequest,user=Depends(admin)):
    body=contract_payload(body)
    settings=get_settings()
    if not settings.webhook_signing_secret:
        error(503,"webhook_signing_not_configured","Webhook signing is not configured")
    if not settings.webhook_allowed_hosts:
        error(503,"webhook_allowlist_not_configured","Webhook destination allowlist is not configured")
    try:
        endpoint_url=normalize_webhook_target(body["endpoint_url"],settings.webhook_allowed_hosts)
    except WebhookTargetError as exc:
        error(422,"invalid_webhook_target",str(exc))
    conn=await acquire_connection(request.app)
    try:
        async with conn.transaction():
            subscription_id="wh_"+uuid.uuid4().hex
            row=await conn.fetchrow(
                """INSERT INTO webhook_subscriptions
                   (subscription_id,account_id,endpoint_url,event_types,created_by)
                   VALUES($1,$2,$3,$4,$5)
                   ON CONFLICT(account_id,endpoint_url) DO NOTHING
                   RETURNING subscription_id,endpoint_url,event_types,enabled,created_by,created_at""",
                subscription_id,user["account"],endpoint_url,
                sorted(body["event_types"]),user["id"],
            )
            if row is None:
                error(409,"webhook_target_exists","A subscription already exists for this endpoint")
            await add_audit(conn,user["id"],"webhook_subscription_created",
                            row["subscription_id"],digest([user["account"],row["endpoint_url"],row["event_types"]]),
                            "webhook-subscription:"+row["subscription_id"])
            return {"subscription":dict(row)}
    finally:
        await conn.close()


@router.post("/v1/admin/webhooks/{subscription_id}/disable")
async def disable_webhook_subscription(request: Request,subscription_id: str,user=Depends(admin)):
    conn=await acquire_connection(request.app)
    try:
        async with conn.transaction():
            row=await conn.fetchrow(
                """UPDATE webhook_subscriptions SET enabled=false
                   WHERE subscription_id=$1 AND account_id=$2 AND enabled
                   RETURNING subscription_id""",
                subscription_id,user["account"],
            )
            if row is None:
                exists=await conn.fetchval(
                    "SELECT 1 FROM webhook_subscriptions WHERE subscription_id=$1 AND account_id=$2",
                    subscription_id,user["account"],
                )
                if not exists:
                    error(404,"webhook_subscription_not_found","Webhook subscription not found")
                return {"subscription_id":subscription_id,"enabled":False}
            await add_audit(conn,user["id"],"webhook_subscription_disabled",
                            subscription_id,digest([user["account"],subscription_id]),"webhook-disable:"+subscription_id)
            return {"subscription_id":subscription_id,"enabled":False}
    finally:
        await conn.close()


@router.get("/v1/approvals/inbox")
async def approval_inbox(request: Request,user=Depends(reviewer)):
    conn=await acquire_connection(request.app)
    try:
        rows=await conn.fetch(
            """SELECT t.proposal_id,t.account_id,t.currency,t.policy_version,t.required_approvals,
                      t.maker_id,t.status,t.created_at,t.escalation_deadline,t.escalated_at,
                      p.amount_minor,p.proposal_hash,
                      count(a.decision_id) FILTER(WHERE a.decision='approved')::integer AS approvals_received
               FROM approval_tasks t
               JOIN adjustment_proposals p ON p.proposal_id=t.proposal_id AND p.account_id=t.account_id
               LEFT JOIN approval_records a ON a.proposal_id=t.proposal_id AND a.account_id=t.account_id
               WHERE t.account_id=$1 AND t.status IN ('pending','escalated')
               GROUP BY t.proposal_id,t.account_id,t.currency,t.policy_version,t.required_approvals,
                        t.maker_id,t.status,t.created_at,t.escalation_deadline,t.escalated_at,
                        p.amount_minor,p.proposal_hash
               ORDER BY t.escalation_deadline,t.proposal_id""",user["account"],
        )
        return {"approvals":[dict(row) for row in rows]}
    finally:
        await conn.close()
