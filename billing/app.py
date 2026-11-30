"""FastAPI application entrypoint and dashboard hosting."""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from .config import get_settings
from .database import close_pool, initialize_pool
from .domain import charge_minor, db_value, digest, normalize, resolve_rate
from .errors import register_exception_handlers
from .routes import public_config, router
from .pipeline_routes import router as pipeline_router
from .workflow_routes import router as workflow_router
from .security import actor
from .health import router as health_router
from .observability import ObservabilityMiddleware, configure_tracing, shutdown_tracing
from .request_limits import RequestBodyLimitMiddleware


def configured_origins():
    settings = get_settings()
    if settings.billing_auth_mode == "oidc":
        return [settings.public_origin] if settings.public_origin else []
    configured = settings.frontend_origins
    if configured is None:
        configured = settings.public_origin or "http://127.0.0.1:4173,http://localhost:4173"
    return [origin.strip().rstrip("/") for origin in configured.split(",") if origin.strip()]


@asynccontextmanager
async def lifespan(application):
    settings = get_settings()
    provider = configure_tracing(settings)
    try:
        await initialize_pool(application, settings)
        yield
    finally:
        await close_pool(application)
        shutdown_tracing(provider)


app = FastAPI(title="Usage Billing Reconciliation", version="1.0.0", lifespan=lifespan)
register_exception_handlers(app)
app.include_router(router)
app.include_router(pipeline_router)
app.include_router(workflow_router)
app.include_router(health_router)

# FastAPI wraps middleware in reverse registration order. Keep request-size
# rejection inside observability and CORS so those layers can process 413s.
app.add_middleware(RequestBodyLimitMiddleware, max_body_bytes=get_settings().max_request_body_bytes)
app.add_middleware(ObservabilityMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=configured_origins(),
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
    allow_credentials=False,
)


@app.get("/", include_in_schema=False)
async def dashboard_root():
    return RedirectResponse("/prototype/", status_code=307)


PROJECT_ROOT = Path(__file__).resolve().parent.parent
app.mount("/prototype", StaticFiles(directory=PROJECT_ROOT / "prototype", html=True), name="dashboard")
app.mount("/fixtures", StaticFiles(directory=PROJECT_ROOT / "fixtures"), name="fixtures")
