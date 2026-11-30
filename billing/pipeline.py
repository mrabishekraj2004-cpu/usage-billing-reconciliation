"""Transactional PostgreSQL outbox and idempotent job creation."""
import json
import uuid

from .domain import digest
from .errors import error


def decode_json(value):
    if value is None:
        return None
    return json.loads(value) if isinstance(value, str) else value


def job_view(row, *, created=False):
    return {
        "job_id": row["job_id"],
        "type": row["job_type"],
        "status": row["status"],
        "attempt_count": row["attempt_count"],
        "checkpoint_index": row["checkpoint_index"],
        "result": decode_json(row["result"]),
        "error_code": row["last_error_code"],
        "created_at": row["created_at"].isoformat().replace("+00:00", "Z"),
        "updated_at": row["updated_at"].isoformat().replace("+00:00", "Z"),
        "created": created,
    }


async def enqueue_job(conn, *, user, job_type, idempotency_key, payload):
    if not isinstance(idempotency_key, str) or not idempotency_key.strip() or idempotency_key != idempotency_key.strip() or len(idempotency_key) > 200:
        error(422, "invalid_idempotency_key", "A trimmed Idempotency-Key of 1 to 200 characters is required")
    if not isinstance(payload, dict):
        error(422, "invalid_job", "A JSON object payload is required")
    payload_digest = digest({"job_type": job_type, "payload": payload})
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    job_id = str(uuid.uuid4())
    async with conn.transaction():
        await conn.execute(
            """INSERT INTO pipeline_jobs
               (job_id,account_id,requested_by,job_type,idempotency_key,payload_digest,payload)
               VALUES($1,$2,$3,$4,$5,$6,$7::jsonb)
               ON CONFLICT(account_id,idempotency_key) DO NOTHING""",
            job_id, user["account"], user["id"], job_type, idempotency_key, payload_digest, serialized,
        )
        row = await conn.fetchrow(
            """SELECT * FROM pipeline_jobs WHERE account_id=$1 AND idempotency_key=$2 FOR UPDATE""",
            user["account"], idempotency_key,
        )
        if row["payload_digest"] != payload_digest:
            error(409, "idempotency_conflict", "Idempotency-Key was already used for a different job payload")
        created = row["job_id"] == job_id
        if created:
            event_id = job_id + ":1"
            event_payload = {"job_id": job_id}
            await conn.execute(
                """INSERT INTO pipeline_outbox
                   (event_id,account_id,job_id,event_type,payload_digest,payload)
                   VALUES($1,$2,$3,'billing.job.ready',$4,$5::jsonb)""",
                event_id, user["account"], job_id, digest(event_payload),
                json.dumps(event_payload, sort_keys=True, separators=(",", ":")),
            )
    return job_view(row, created=created)
