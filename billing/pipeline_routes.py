"""Tenant-scoped asynchronous ingestion and reconciliation job API."""
import base64
import binascii
import json
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, Query, Request, status

from .contracts import ImportBatchRequest, ReconciliationRequest
from .database import acquire_connection
from .domain import TABLE
from .errors import error
from .pipeline import enqueue_job, job_view
from .security import actor, enforce_import_scope, importer


router = APIRouter()
MAX_IMPORT_JOB_RECORDS = 100


@router.post("/v1/jobs/imports", status_code=status.HTTP_202_ACCEPTED)
async def create_import_job(
    request: Request,
    body: ImportBatchRequest,
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
    user=Depends(importer),
):
    if body.kind not in TABLE or not body.records:
        error(422, "invalid_import", "kind and non-empty records array required")
    if len(body.records) > MAX_IMPORT_JOB_RECORDS:
        error(422, "job_too_large", "An import job may contain at most 100 records")
    for item in body.records:
        if not isinstance(item, dict):
            error(422, "invalid_import", "Each source record must be a JSON object")
        enforce_import_scope(body.kind, item, user)
    payload = body.model_dump(mode="json")
    conn = await acquire_connection(request.app)
    try:
        job = await enqueue_job(
            conn, user=user, job_type="import_batch",
            idempotency_key=idempotency_key, payload=payload,
        )
        return {"job": job}
    finally:
        await conn.close()


@router.post("/v1/jobs/reconciliations", status_code=status.HTTP_202_ACCEPTED)
async def create_reconciliation_job(
    request: Request,
    body: ReconciliationRequest,
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
    user=Depends(actor),
):
    if body.as_known_at is not None and body.as_known_at > datetime.now(timezone.utc):
        error(422, "future_history_cutoff", "as_known_at cannot be in the future")
    payload = body.model_dump(mode="json")
    conn = await acquire_connection(request.app)
    try:
        job = await enqueue_job(
            conn, user=user, job_type="reconcile_invoice",
            idempotency_key=idempotency_key, payload=payload,
        )
        return {"job": job}
    finally:
        await conn.close()


def encode_job_cursor(created_at, job_id):
    raw=json.dumps({"created_at":created_at.isoformat(),"job_id":job_id},sort_keys=True,separators=(",",":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_job_cursor(value):
    if not value or len(value)>512:
        error(422,"invalid_cursor","The job cursor is invalid")
    try:
        raw=base64.b64decode(value+"="*((-len(value))%4),altchars=b"-_",validate=True)
        payload=json.loads(raw)
        created_at=datetime.fromisoformat(payload["created_at"].replace("Z","+00:00"))
        job_id=payload["job_id"]
        if created_at.tzinfo is None or created_at.utcoffset() is None or not isinstance(job_id,str) or not job_id or len(job_id)>200:
            raise ValueError("cursor shape")
        return created_at.astimezone(timezone.utc),job_id
    except (ValueError,KeyError,TypeError,json.JSONDecodeError,binascii.Error):
        error(422,"invalid_cursor","The job cursor is invalid")


@router.get("/v1/jobs")
async def list_pipeline_jobs(
    request: Request,
    limit: int = Query(50,ge=1,le=100),
    cursor: str | None = None,
    user=Depends(actor),
):
    conn=await acquire_connection(request.app)
    try:
        if cursor:
            created_at,job_id=decode_job_cursor(cursor)
            rows=await conn.fetch(
                """SELECT * FROM pipeline_jobs
                   WHERE account_id=$1 AND (created_at,job_id)<($2,$3)
                   ORDER BY created_at DESC,job_id DESC LIMIT $4""",
                user["account"],created_at,job_id,limit+1,
            )
        else:
            rows=await conn.fetch(
                """SELECT * FROM pipeline_jobs WHERE account_id=$1
                   ORDER BY created_at DESC,job_id DESC LIMIT $2""",
                user["account"],limit+1,
            )
        has_more=len(rows)>limit
        page_rows=rows[:limit]
        next_cursor=encode_job_cursor(page_rows[-1]["created_at"],page_rows[-1]["job_id"]) if has_more and page_rows else None
        return {"jobs":[job_view(row) for row in page_rows],"next_cursor":next_cursor}
    finally:
        await conn.close()


@router.get("/v1/jobs/{job_id}")
async def get_pipeline_job(request: Request, job_id: str, user=Depends(actor)):
    conn = await acquire_connection(request.app)
    try:
        row = await conn.fetchrow(
            "SELECT * FROM pipeline_jobs WHERE job_id=$1 AND account_id=$2",
            job_id, user["account"],
        )
        if not row:
            error(404, "job_not_found", "Pipeline job not found")
        return {"job": job_view(row)}
    finally:
        await conn.close()
