"""Unauthenticated liveness/readiness probes with sanitized dependency status."""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
import hmac

from .config import get_settings

from .database import acquire_connection
from .observability import METRICS

router = APIRouter()


@router.get("/health/live", include_in_schema=False)
async def liveness():
    return {"status": "ok"}


@router.get("/health/ready", include_in_schema=False)
async def readiness(request: Request):
    connection = None
    try:
        connection = await acquire_connection(request.app)
        if await connection.fetchval("SELECT 1") != 1:
            raise RuntimeError("database readiness check returned an unexpected result")
        return {"status": "ok"}
    except Exception:
        return JSONResponse(
            status_code=503,
            content={"status": "not_ready", "dependency": "postgresql"},
        )
    finally:
        if connection is not None:
            await connection.close()


@router.get("/metrics", include_in_schema=False)
async def metrics(request: Request):
    settings = get_settings()
    hosted = settings.vercel == "1" and settings.vercel_env != "development"
    secret = settings.observability_metrics_token
    if hosted and not secret:
        return Response(status_code=404)
    if secret:
        scheme, separator, candidate = request.headers.get("authorization", "").partition(" ")
        if (
            not separator
            or scheme.lower() != "bearer"
            or not hmac.compare_digest(candidate, secret)
        ):
            return Response(status_code=404)
    return Response(
        content=METRICS.render(),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )
