from functools import lru_cache
import os
from pathlib import Path
import sqlite3

from fastapi import Depends

from .core import RuntimeSettings, get_settings, get_db_pool
from .implementations import (
    InMemoryRunRepository,
    InMemoryUploadRepository,
    JsonUploadRepository,
    InMemorySessionRepository,
    PostGISUploadRepository,
    PostGISDatasetRepository,
    StaticDatasetRepository,
    JsonDatasetInventoryRepository,
)
from .repositories import RunRepository, UploadRepository, DatasetRepository, SessionRepository
from .lib.paths import backend_root


@lru_cache
def get_checkpointer():
    """Get AsyncSqliteSaver checkpointer singleton for LangGraph persistence.

    Async checkpointer so the graph can be driven with `astream` (required because
    AmapAgent/CoderAgent/Executor are async nodes; sync `graph.stream()` cannot
    drive them, and sync SqliteSaver cannot back async execution).
    Call `await ensure_checkpointer_ready()` once before first use to create tables.
    """
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
    import aiosqlite

    # checkpoints.db lives in the backend root (agents/ai-webgis-agent/)
    if os.environ.get("PYTHONUNBUFFERED") == "1" and Path("/app/ai_webgis_agent").exists():
        db_path = Path("/app/checkpoints.db")
    else:
        db_path = Path(__file__).resolve().parents[1] / "checkpoints.db"

    conn = aiosqlite.connect(str(db_path), check_same_thread=False)
    return AsyncSqliteSaver(conn)


async def ensure_checkpointer_ready():
    """Ensure the async checkpointer's tables exist (idempotent via is_setup)."""
    checkpointer = get_checkpointer()
    await checkpointer.setup()
    return checkpointer


@lru_cache
def get_llm():
    """Get LLM factory function."""
    from .model.llm import create_llm

    return create_llm


@lru_cache
def get_run_repository() -> RunRepository:
    """Get the run repository singleton."""
    return InMemoryRunRepository()


@lru_cache
def get_upload_repository() -> UploadRepository:
    """Get the upload repository singleton (JSON manifest-based)."""
    # Determine repo root (same logic as datasets.py)
    repo_root = backend_root()
    return JsonUploadRepository(repo_root)


@lru_cache
def get_dataset_repository() -> DatasetRepository:
    """Get the dataset repository singleton (static, for backward compatibility)."""
    return StaticDatasetRepository()


@lru_cache
def get_dataset_inventory_repository() -> JsonDatasetInventoryRepository:
    """Get the public-safe dataset inventory repository."""
    repo_root = backend_root()
    return JsonDatasetInventoryRepository(repo_root)


@lru_cache
def get_session_repository() -> SessionRepository:
    """Get the session repository singleton."""
    return InMemorySessionRepository()


# Async versions for PostGIS
_upload_repo_async: PostGISUploadRepository | None = None
_dataset_repo_async: PostGISDatasetRepository | None = None


async def get_upload_repository_async() -> UploadRepository:
    """Get async upload repository with PostGIS backend."""
    global _upload_repo_async
    if _upload_repo_async is None:
        pool = await get_db_pool()
        if os.environ.get("PYTHONUNBUFFERED") == "1" and Path("/app/ai_webgis_agent").exists():
            repo_root = Path("/app")
        else:
            repo_root = Path(__file__).resolve().parents[3]
        _upload_repo_async = PostGISUploadRepository(pool, repo_root)
    return _upload_repo_async


async def get_dataset_repository_async() -> DatasetRepository:
    """Get async dataset repository with PostGIS backend."""
    global _dataset_repo_async
    if _dataset_repo_async is None:
        pool = await get_db_pool()
        _dataset_repo_async = PostGISDatasetRepository(pool)
    return _dataset_repo_async


# FastAPI dependency wrappers
def inject_settings() -> RuntimeSettings:
    return get_settings()


def inject_run_repo() -> RunRepository:
    return get_run_repository()


def inject_upload_repo() -> UploadRepository:
    return get_upload_repository()


def inject_dataset_repo() -> DatasetRepository:
    return get_dataset_repository()


def inject_dataset_inventory_repo() -> JsonDatasetInventoryRepository:
    return get_dataset_inventory_repository()


def inject_session_repo() -> SessionRepository:
    return get_session_repository()


# Async dependency wrappers
async def inject_upload_repo_async() -> UploadRepository:
    return await get_upload_repository_async()


async def inject_dataset_repo_async() -> DatasetRepository:
    return await get_dataset_repository_async()


# Type aliases for Depends usage
SettingsDep = Depends(inject_settings)
RunRepoDep = Depends(inject_run_repo)
UploadRepoDep = Depends(inject_upload_repo)
DatasetRepoDep = Depends(inject_dataset_repo)
DatasetInventoryRepoDep = Depends(inject_dataset_inventory_repo)
SessionRepoDep = Depends(inject_session_repo)
CheckpointerDep = Depends(get_checkpointer)
LLMDep = Depends(get_llm)

# Async version deps
UploadRepoAsyncDep = Depends(inject_upload_repo_async)
DatasetRepoAsyncDep = Depends(inject_dataset_repo_async)
