"""Tenant-scoped signed webhook events and safe HTTPS delivery."""
import asyncio
import hashlib
import hmac
import http.client
import ipaddress
import json
import re
import socket
import time
import uuid
from urllib.parse import urlsplit

from .domain import digest

SUPPORTED_WEBHOOK_EVENTS={
    "billing.adjustment.approved.v1",
    "billing.adjustment.rejected.v1",
}
DELIVERY_LEASE_SECONDS=30
DELIVERY_MAX_ATTEMPTS=5
DELIVERY_TIMEOUT_SECONDS=5


class WebhookTargetError(ValueError):
    pass


def canonical_body(payload):
    return json.dumps(payload,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode("utf-8")


def validate_webhook_target(endpoint_url,allowed_hosts):
    if not isinstance(endpoint_url,str) or any(ord(ch)<33 or ord(ch)>126 or ch=="\\" for ch in endpoint_url):
        raise WebhookTargetError("webhook endpoint must be a visible ASCII HTTPS URL")
    try:
        parsed=urlsplit(endpoint_url)
        host=(parsed.hostname or "").lower().rstrip(".")
        port=parsed.port
    except ValueError:
        raise WebhookTargetError("webhook endpoint URL is malformed") from None
    if parsed.scheme!="https" or not host or parsed.username or parsed.password:
        raise WebhookTargetError("webhook endpoint must be an HTTPS URL without user information")
    if parsed.query or parsed.fragment or port not in (None,443):
        raise WebhookTargetError("webhook endpoint must not contain a query, fragment, or nonstandard port")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise WebhookTargetError("webhook endpoint must use an allowlisted DNS hostname")
    if host in {"localhost","localhost.localdomain"} or host.endswith(".localhost") or host.endswith(".local"):
        raise WebhookTargetError("webhook endpoint hostname is not public")
    allowed={item.lower().rstrip(".") for item in allowed_hosts}
    if host not in allowed:
        raise WebhookTargetError("webhook endpoint hostname is not allowlisted")
    return parsed


def normalize_webhook_target(endpoint_url,allowed_hosts):
    parsed=validate_webhook_target(endpoint_url,allowed_hosts)
    host=(parsed.hostname or "").lower().rstrip(".")
    path=parsed.path or "/"
    return "https://"+host+path


def _tenant_signing_key(master_secret,account_id):
    if not isinstance(master_secret,str) or len(master_secret.encode("utf-8"))<32:
        raise ValueError("webhook signing secret must contain at least 32 bytes")
    return hmac.new(master_secret.encode("utf-8"),
                    b"usage-billing-webhook-v1:"+account_id.encode("utf-8"),
                    hashlib.sha256).digest()


def signature_for(master_secret,account_id,event_id,timestamp,body):
    signed=timestamp.encode("ascii")+b"."+event_id.encode("utf-8")+b"."+body
    return hmac.new(_tenant_signing_key(master_secret,account_id),signed,hashlib.sha256).hexdigest()


def webhook_headers(*,master_secret,key_id,account_id,event_id,timestamp,body):
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}",key_id):
        raise ValueError("webhook key ID has an invalid format")
    signature=signature_for(master_secret,account_id,event_id,timestamp,body)
    return {
        "Content-Type":"application/json",
        "User-Agent":"usage-billing-reconciliation-webhooks/1",
        "X-Billing-Event-Id":event_id,
        "X-Billing-Key-Id":key_id,
        "X-Billing-Signature":f"t={timestamp},v1={signature}",
        "Idempotency-Key":event_id,
    }


def verify_webhook_signature(*,master_secret,account_id,event_id,timestamp,body,signature):
    expected=signature_for(master_secret,account_id,event_id,timestamp,body)
    return hmac.compare_digest(expected,signature)


async def enqueue_webhook_event(conn,*,account_id,event_type,event_id,payload):
    if event_type not in SUPPORTED_WEBHOOK_EVENTS:
        raise ValueError("unsupported webhook event type")
    subscriptions=await conn.fetch(
        """SELECT subscription_id FROM webhook_subscriptions
           WHERE account_id=$1 AND enabled AND $2=ANY(event_types)
           ORDER BY subscription_id""",
        account_id,event_type,
    )
    body_digest=digest(payload)
    for sub in subscriptions:
        subscription_id=sub["subscription_id"]
        delivery_id=digest([account_id,subscription_id,event_id])[:40]
        await conn.execute(
            """INSERT INTO webhook_delivery_jobs
               (delivery_id,account_id,subscription_id,event_id,event_type,payload,payload_digest)
               VALUES($1,$2,$3,$4,$5,$6::jsonb,$7)
               ON CONFLICT(account_id,subscription_id,event_id) DO NOTHING""",
            delivery_id,account_id,subscription_id,event_id,event_type,
            json.dumps(payload,sort_keys=True,separators=(",",":")),body_digest,
        )


def _resolve_public_host(host,port):
    results=socket.getaddrinfo(host,port,type=socket.SOCK_STREAM)
    addresses=sorted({row[4][0] for row in results})
    if not addresses:
        raise WebhookTargetError("webhook hostname did not resolve")
    parsed=[ipaddress.ip_address(address) for address in addresses]
    if any(not address.is_global for address in parsed):
        raise WebhookTargetError("webhook hostname resolves to a non-public address")
    return addresses


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self,host,port,ip_address,timeout):
        super().__init__(host,port=port,timeout=timeout)
        self.ip_address=ip_address

    def connect(self):
        raw=socket.create_connection((self.ip_address,self.port),self.timeout)
        self.sock=self._context.wrap_socket(raw,server_hostname=self.host)


def send_signed_https(endpoint_url,body,headers,*,timeout=DELIVERY_TIMEOUT_SECONDS):
    parsed=urlsplit(endpoint_url)
    validate_webhook_target(endpoint_url,{parsed.hostname or ""})
    host=parsed.hostname.lower()
    port=parsed.port or 443
    addresses=_resolve_public_host(host,port)
    path=parsed.path or "/"
    connection=_PinnedHTTPSConnection(host,port,addresses[0],timeout)
    try:
        connection.request("POST",path,body=body,headers=headers)
        response=connection.getresponse()
        response.read(2048)
        return response.status
    finally:
        connection.close()


async def dispatch_next_webhook(conn,*,settings,worker_id=None,sender=send_signed_https):
    if not settings.webhook_signing_secret or len(settings.webhook_signing_secret.encode("utf-8"))<32:
        return False
    if not settings.webhook_allowed_hosts:
        return False
    worker_id=worker_id or "webhook:"+uuid.uuid4().hex
    async with conn.transaction():
        row=await conn.fetchrow(
            """SELECT d.*,s.endpoint_url
               FROM webhook_delivery_jobs d
               JOIN webhook_subscriptions s
                 ON s.subscription_id=d.subscription_id AND s.account_id=d.account_id
               WHERE s.enabled AND d.status IN ('queued','retry_wait','processing')
                 AND d.available_at<=now()
                 AND (d.lease_expires_at IS NULL OR d.lease_expires_at<=now())
               ORDER BY d.available_at,d.created_at,d.delivery_id
               FOR UPDATE OF d SKIP LOCKED LIMIT 1"""
        )
        if row is None:
            return False
        if row["attempt_count"]>=row["max_attempts"]:
            await conn.execute(
                """UPDATE webhook_delivery_jobs SET status='dead_letter',completed_at=now(),
                          lease_owner=NULL,lease_expires_at=NULL,last_error_code='attempts_exhausted',
                          updated_at=now()
                   WHERE delivery_id=$1 AND account_id=$2""",
                row["delivery_id"],row["account_id"],
            )
            return True
        try:
            validate_webhook_target(row["endpoint_url"],settings.webhook_allowed_hosts)
        except WebhookTargetError:
            await conn.execute(
                """UPDATE webhook_delivery_jobs SET status='dead_letter',completed_at=now(),
                          lease_owner=NULL,lease_expires_at=NULL,last_error_code='destination_not_allowed',
                          updated_at=now()
                   WHERE delivery_id=$1 AND account_id=$2""",
                row["delivery_id"],row["account_id"],
            )
            return True
        attempt=row["attempt_count"]+1
        await conn.execute(
            """UPDATE webhook_delivery_jobs SET status='processing',attempt_count=$3,
                      lease_owner=$4,lease_expires_at=now()+($5*interval '1 second'),updated_at=now()
               WHERE delivery_id=$1 AND account_id=$2""",
            row["delivery_id"],row["account_id"],attempt,worker_id,DELIVERY_LEASE_SECONDS,
        )
    body=canonical_body(row["payload"] if isinstance(row["payload"],dict) else json.loads(row["payload"]))
    event_id=row["event_id"]
    timestamp=str(int(time.time()))
    headers=webhook_headers(
        master_secret=settings.webhook_signing_secret,key_id=settings.webhook_signing_key_id,
        account_id=row["account_id"],event_id=event_id,timestamp=timestamp,body=body,
    )
    try:
        status=await asyncio.to_thread(sender,row["endpoint_url"],body,headers,timeout=DELIVERY_TIMEOUT_SECONDS)
        retryable=status==408 or status==429 or status>=500
        success=200<=status<300
        error_code=None if success else "receiver_http_error"
        response_status=status
    except Exception:
        success=False
        retryable=True
        error_code="transport_error"
        response_status=None
    if success:
        new_status="succeeded"
        completed="now()"
        retry_delay=0
    elif retryable and attempt<row["max_attempts"]:
        new_status="retry_wait"
        completed="NULL"
        retry_delay=min(2**(attempt-1),60)
    else:
        new_status="dead_letter"
        completed="now()"
        retry_delay=0
    await conn.execute(
        f"""UPDATE webhook_delivery_jobs SET status=$4,response_status=$5,last_error_code=$6,
                   available_at=now()+($7*interval '1 second'),lease_owner=NULL,lease_expires_at=NULL,
                   completed_at={completed},updated_at=now()
            WHERE delivery_id=$1 AND account_id=$2 AND lease_owner=$3 AND status='processing'""",
        row["delivery_id"],row["account_id"],worker_id,new_status,response_status,error_code,retry_delay,
    )
    return True
