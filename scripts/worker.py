"""Polling worker for tenant-scoped outbox jobs.

Run once with: python -m scripts.worker --once
Run continuously with: python -m scripts.worker
"""
import argparse
import asyncio
import hashlib
import json
import logging
import os
import socket
import uuid
from types import SimpleNamespace

import asyncpg
from fastapi import HTTPException

from billing.config import get_settings
from billing.database import acquire_connection, close_pool, initialize_pool
from billing.repositories import add_audit
from billing.routes import reconciliations
from billing.services import import_one
from billing.contracts import ReconciliationRequest
from billing.workflow import record_due_escalations
from billing.webhooks import dispatch_next_webhook


logger = logging.getLogger("billing.pipeline_worker")
CONSUMER_NAME = "billing-pipeline-v1"
LEASE_SECONDS = 300


def _json(value):
    return json.loads(value) if isinstance(value, str) else value


def _error_code(exc):
    if isinstance(exc, HTTPException):
        detail = exc.detail
        if isinstance(detail, dict) and isinstance(detail.get("code"), str):
            return detail["code"][:100]
        return "http_" + str(exc.status_code)
    if isinstance(exc, asyncpg.PostgresError):
        return "postgres_" + type(exc).__name__.lower()[:80]
    return "worker_error"


def _retryable(exc):
    if isinstance(exc, HTTPException):
        return exc.status_code >= 500 or exc.status_code == 429
    return True


async def _claim(worker_id):
    conn = await acquire_connection(None)
    try:
        async with conn.transaction():
            row = await conn.fetchrow(
                """SELECT o.event_id,o.account_id,o.job_id,j.job_type,j.requested_by,
                          j.payload,j.payload_digest,j.attempt_count,j.max_attempts,
                          j.checkpoint_index,j.checkpoint,j.result,j.status
                   FROM pipeline_outbox AS o
                   JOIN pipeline_jobs AS j ON j.job_id=o.job_id AND j.account_id=o.account_id
                   WHERE o.published_at IS NULL AND o.available_at <= now()
                     AND (o.lease_expires_at IS NULL OR o.lease_expires_at <= now())
                     AND j.status IN ('queued','retry_wait','processing')
                     AND (j.lease_expires_at IS NULL OR j.lease_expires_at <= now())
                   ORDER BY o.available_at,o.created_at
                   FOR UPDATE OF o,j SKIP LOCKED LIMIT 1"""
            )
            if row is None:
                return None
            attempt=row["attempt_count"]+1
            if attempt>row["max_attempts"]:
                code="lease_attempts_exhausted"
                await conn.execute(
                    """UPDATE pipeline_jobs SET status='dead_letter',last_error_code=$3,
                              lease_owner=NULL,lease_expires_at=NULL,completed_at=now(),updated_at=now()
                       WHERE job_id=$1 AND account_id=$2""",
                    row["job_id"],row["account_id"],code,
                )
                await conn.execute(
                    """INSERT INTO pipeline_dead_letters
                       (job_id,account_id,event_id,error_code,attempt_count,payload_digest)
                       VALUES($1,$2,$3,$4,$5,$6) ON CONFLICT(job_id,account_id) DO NOTHING""",
                    row["job_id"],row["account_id"],row["event_id"],code,row["attempt_count"],row["payload_digest"],
                )
                await conn.execute(
                    """UPDATE pipeline_outbox SET published_at=now(),lease_owner=NULL,lease_expires_at=NULL
                       WHERE event_id=$1 AND account_id=$2""",
                    row["event_id"],row["account_id"],
                )
                return {"terminal":True}
            await conn.execute(
                """INSERT INTO pipeline_inbox(consumer_name,event_id,account_id,job_id,status)
                   VALUES($1,$2,$3,$4,'received') ON CONFLICT(consumer_name,event_id) DO NOTHING""",
                CONSUMER_NAME,row["event_id"],row["account_id"],row["job_id"],
            )
            inbox=await conn.fetchrow(
                "SELECT status FROM pipeline_inbox WHERE consumer_name=$1 AND event_id=$2",
                CONSUMER_NAME,row["event_id"],
            )
            if inbox and inbox["status"]=="completed":
                await conn.execute(
                    """UPDATE pipeline_outbox SET published_at=now(),lease_owner=NULL,lease_expires_at=NULL
                       WHERE event_id=$1 AND account_id=$2""",
                    row["event_id"],row["account_id"],
                )
                return None
            await conn.execute(
                """UPDATE pipeline_inbox SET status='processing',completed_at=NULL
                   WHERE consumer_name=$1 AND event_id=$2""",
                CONSUMER_NAME,row["event_id"],
            )
            await conn.execute(
                """UPDATE pipeline_jobs SET status='processing',attempt_count=$3,lease_owner=$4,
                          lease_expires_at=now()+($5 * interval '1 second'),
                          started_at=COALESCE(started_at,now()),updated_at=now()
                   WHERE job_id=$1 AND account_id=$2""",
                row["job_id"],row["account_id"],attempt,worker_id,LEASE_SECONDS,
            )
            await conn.execute(
                """UPDATE pipeline_outbox SET attempt_count=attempt_count+1,lease_owner=$3,
                          lease_expires_at=now()+($4 * interval '1 second')
                   WHERE event_id=$1 AND account_id=$2""",
                row["event_id"],row["account_id"],worker_id,LEASE_SECONDS,
            )
            value=dict(row)
            value["attempt_count"]=attempt
            return value
    finally:
        await conn.close()


async def _checkpoint(job,worker_id,next_index,result):
    conn=await acquire_connection(None)
    try:
        result_json=json.dumps(result,sort_keys=True,separators=(",",":"))
        checkpoint_json=json.dumps({"next_index":next_index},sort_keys=True,separators=(",",":"))
        updated=await conn.execute(
            """UPDATE pipeline_jobs SET checkpoint_index=$4,checkpoint=$5::jsonb,result=$6::jsonb,
                      lease_expires_at=now()+($7 * interval '1 second'),updated_at=now()
               WHERE job_id=$1 AND account_id=$2 AND lease_owner=$3 AND status='processing'""",
            job["job_id"],job["account_id"],worker_id,next_index,checkpoint_json,result_json,LEASE_SECONDS,
        )
        if updated!="UPDATE 1":
            raise RuntimeError("worker lease was lost")
    finally:
        await conn.close()


async def _process(job,worker_id):
    user={"id":job["requested_by"],"account":job["account_id"],
          "role":"billing_importer" if job["job_type"]=="import_batch" else "billing_reviewer"}
    payload=_json(job["payload"])
    if job["job_type"]=="import_batch":
        results=list((_json(job["result"]) or {}).get("results",[]))
        records=payload["records"]
        start=job["checkpoint_index"]
        if start>len(records) or len(results)<start:
            raise RuntimeError("pipeline checkpoint is inconsistent")
        async def open_db():
            return await acquire_connection(None)
        for index in range(start,len(records)):
            result=await import_one(payload["kind"],records[index],user,open_db=open_db,add_audit=add_audit)
            results.append(result)
            await _checkpoint(job,worker_id,index+1,{"results":results})
        return {"results":results}
    if job["job_type"]=="reconcile_invoice":
        request=SimpleNamespace(app=None)
        return await reconciliations(request,ReconciliationRequest.model_validate(payload),user)
    raise RuntimeError("unsupported pipeline job type")


async def _complete(job,event_id,worker_id,result):
    conn=await acquire_connection(None)
    try:
        result_json=json.dumps(result,sort_keys=True,separators=(",",":"))
        async with conn.transaction():
            current=await conn.fetchrow(
                "SELECT lease_owner FROM pipeline_jobs WHERE job_id=$1 AND account_id=$2 FOR UPDATE",
                job["job_id"],job["account_id"],
            )
            if current is None or current["lease_owner"]!=worker_id:
                return False
            await conn.execute(
                """UPDATE pipeline_jobs SET status='succeeded',result=$3::jsonb,lease_owner=NULL,
                          lease_expires_at=NULL,completed_at=now(),updated_at=now()
                   WHERE job_id=$1 AND account_id=$2""",
                job["job_id"],job["account_id"],result_json,
            )
            await conn.execute(
                """UPDATE pipeline_inbox SET status='completed',completed_at=now(),result_digest=$3
                   WHERE consumer_name=$1 AND event_id=$2""",
                CONSUMER_NAME,event_id,hashlib.sha256(result_json.encode()).hexdigest(),
            )
            await conn.execute(
                """UPDATE pipeline_outbox SET published_at=now(),lease_owner=NULL,lease_expires_at=NULL
                   WHERE event_id=$1 AND account_id=$2""",
                event_id,job["account_id"],
            )
        return True
    finally:
        await conn.close()


async def _fail(job,event_id,worker_id,exc):
    conn=await acquire_connection(None)
    try:
        code=_error_code(exc)
        retry=_retryable(exc) and job["attempt_count"]<job["max_attempts"]
        delay=min(2**min(job["attempt_count"],6),60)
        async with conn.transaction():
            current=await conn.fetchrow(
                "SELECT lease_owner FROM pipeline_jobs WHERE job_id=$1 AND account_id=$2 FOR UPDATE",
                job["job_id"],job["account_id"],
            )
            if current is None or current["lease_owner"]!=worker_id:
                return False
            if retry:
                await conn.execute(
                    """UPDATE pipeline_jobs SET status='retry_wait',last_error_code=$3,
                              lease_owner=NULL,lease_expires_at=NULL,updated_at=now()
                       WHERE job_id=$1 AND account_id=$2""",
                    job["job_id"],job["account_id"],code,
                )
                next_event=f"{job['job_id']}:{job['attempt_count']+1}"
                event_payload={"job_id":job["job_id"]}
                event_json=json.dumps(event_payload,sort_keys=True,separators=(",",":"))
                await conn.execute(
                    """INSERT INTO pipeline_outbox
                       (event_id,account_id,job_id,event_type,payload_digest,payload,available_at)
                       VALUES($1,$2,$3,'billing.job.ready',$4,$5::jsonb,now()+($6 * interval '1 second'))
                       ON CONFLICT(event_id) DO NOTHING""",
                    next_event,job["account_id"],job["job_id"],
                    hashlib.sha256(event_json.encode()).hexdigest(),event_json,delay,
                )
            else:
                await conn.execute(
                    """UPDATE pipeline_jobs SET status='dead_letter',last_error_code=$3,
                              lease_owner=NULL,lease_expires_at=NULL,completed_at=now(),updated_at=now()
                       WHERE job_id=$1 AND account_id=$2""",
                    job["job_id"],job["account_id"],code,
                )
                await conn.execute(
                    """INSERT INTO pipeline_dead_letters
                       (job_id,account_id,event_id,error_code,attempt_count,payload_digest)
                       VALUES($1,$2,$3,$4,$5,$6) ON CONFLICT(job_id,account_id) DO NOTHING""",
                    job["job_id"],job["account_id"],event_id,code,
                    job["attempt_count"],job["payload_digest"],
                )
            await conn.execute(
                """UPDATE pipeline_inbox SET status='failed',completed_at=now()
                   WHERE consumer_name=$1 AND event_id=$2""",
                CONSUMER_NAME,event_id,
            )
            await conn.execute(
                """UPDATE pipeline_outbox SET published_at=now(),lease_owner=NULL,lease_expires_at=NULL
                   WHERE event_id=$1 AND account_id=$2""",
                event_id,job["account_id"],
            )
        return True
    finally:
        await conn.close()


async def _run_due_escalations():
    conn=await acquire_connection(None)
    try:
        return await record_due_escalations(conn)
    finally:
        await conn.close()


async def process_next_job(worker_id=None):
    await _run_due_escalations()
    worker_id=worker_id or socket.gethostname()+":"+str(os.getpid())+":"+uuid.uuid4().hex
    job=await _claim(worker_id)
    if not job:
        conn=await acquire_connection(None)
        try:
            return await dispatch_next_webhook(conn,settings=get_settings(),worker_id=worker_id)
        finally:
            await conn.close()
    if job.get("terminal"):
        return True
    try:
        result=await _process(job,worker_id)
    except Exception as exc:
        await _fail(job,job["event_id"],worker_id,exc)
        logger.warning("pipeline job deferred or dead-lettered",extra={
            "job_id":job["job_id"],"account_id":job["account_id"],"error_code":_error_code(exc),
        })
        return True
    await _complete(job,job["event_id"],worker_id,result)
    return True


async def run_once():
    await initialize_pool(None,get_settings())
    try:
        return await process_next_job()
    finally:
        await close_pool(None)


async def run_worker(poll_seconds=1.0):
    await initialize_pool(None,get_settings())
    try:
        while True:
            try:
                worked=await process_next_job()
            except Exception:
                logger.error("pipeline worker poll failed")
                worked=False
            if not worked:
                await asyncio.sleep(poll_seconds)
    finally:
        await close_pool(None)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--once",action="store_true",help="claim at most one ready outbox job and exit")
    parser.add_argument("--poll-seconds",type=float,default=1.0)
    args=parser.parse_args()
    logging.basicConfig(level=logging.INFO,format="%(message)s")
    if args.poll_seconds<=0:
        parser.error("--poll-seconds must be positive")
    if args.once:
        asyncio.run(run_once())
    else:
        asyncio.run(run_worker(args.poll_seconds))


if __name__=="__main__":
    main()
