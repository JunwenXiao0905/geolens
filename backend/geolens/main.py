from pathlib import Path

from dotenv import load_dotenv

# Load repo-root .env (shared/compose vars, e.g. LANGFUSE_*) then backend/.env
# (app-local vars). override=False → the first-loaded value per key wins.
_repo_root = Path(__file__).resolve().parents[2]
load_dotenv(_repo_root / ".env")
load_dotenv(_repo_root / "backend" / ".env")

import logging
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .core import get_settings, close_db_pool, setup_logging, set_correlation_ids
from .modules import upload_router, dataset_router, system_router, langgraph_router
from .dependencies import get_upload_repository

# Configure logging as early as possible (before app/handlers run).
setup_logging()
logger = logging.getLogger("geolens.http")

settings = get_settings()

if settings.langfuse_enabled:
    try:
        from langfuse import get_client

        get_client()  # reads LANGFUSE_HOST / PUBLIC_KEY / SECRET_KEY from env
        logger.info("Langfuse observability enabled → %s", settings.langfuse_host)
    except Exception as exc:  # observability must never break the app
        logger.warning("Langfuse init failed (observability disabled): %s", exc)

# Backward compatibility: expose uploads for tests
uploads = get_upload_repository()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage application lifecycle - startup and shutdown."""
    # Re-assert our logging config so it wins even if uvicorn re-initialised
    # logging after importing this module.
    setup_logging()
    logger.info("AI WebGIS Agent runtime starting (model_configured=%s, amap_configured=%s)",
                settings.model_configured, settings.amap_configured)
    yield
    # Shutdown: close database connection pool
    await close_db_pool()


app = FastAPI(title="AI WebGIS Agent Runtime", version="0.1.0", lifespan=lifespan)


@app.middleware("http")
async def request_logging_middleware(request: Request, call_next):
    """Log every request with a trace id, duration, and thread_id (if in path).

    Binds thread_id into the logging ContextVar so route/handler logs on the
    async side carry it. (Graph nodes run in a worker thread and bind it
    separately — see langgraph_api/router.py.)
    """
    trace_id = uuid.uuid4().hex[:8]
    # Extract /threads/{thread_id}/... for correlation
    parts = request.url.path.strip("/").split("/")
    if len(parts) >= 2 and parts[0] == "threads":
        set_correlation_ids(thread_id=parts[1])
    else:
        set_correlation_ids(thread_id=trace_id)

    start = time.perf_counter()
    logger.info("--> %s %s", request.method, request.url.path)
    try:
        response = await call_next(request)
    except Exception:
        elapsed = (time.perf_counter() - start) * 1000
        logger.exception("xxx %s %s failed after %.0fms", request.method, request.url.path, elapsed)
        raise
    elapsed = (time.perf_counter() - start) * 1000
    logger.info("<-- %s %s %s (%.0fms)", request.method, request.url.path, response.status_code, elapsed)
    return response

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)

# Single source of truth for all map data served to the browser: static demo
# GeoJSON + generated analysis outputs + uploads, all under one root. nginx/vite
# reverse-proxy the whole /data/ai-webgis-agent/* prefix here (see web/nginx.conf,
# web/vite.config.ts), so web/public no longer holds a duplicate copy.
from .lib import paths

app.mount(
    "/data/ai-webgis-agent",
    StaticFiles(directory=str(paths.data_root()), check_dir=False),
    name="map-data",
)


# Include all business module routers
app.include_router(system_router)
app.include_router(upload_router)
app.include_router(dataset_router)
app.include_router(langgraph_router)
