"""Database connection management with psycopg3."""

from functools import lru_cache

from psycopg_pool import AsyncConnectionPool

from ai_webgis_agent.core.config import get_settings

_pool: AsyncConnectionPool | None = None


async def get_db_pool() -> AsyncConnectionPool:
    """Get or create the database connection pool.

    Uses psycopg3 AsyncConnectionPool for async database operations.
    Pool is lazily initialized on first call.
    """
    global _pool
    if _pool is None:
        settings = get_settings()
        conninfo = (
            f"host={settings.postgres_host} "
            f"port={settings.postgres_port} "
            f"user={settings.postgres_user} "
            f"password={settings.postgres_password} "
            f"dbname={settings.postgres_database}"
        )
        _pool = AsyncConnectionPool(
            conninfo=conninfo,
            min_size=2,
            max_size=10,
            open=True,
        )
    return _pool


async def close_db_pool() -> None:
    """Close the database connection pool.

    Should be called during application shutdown.
    """
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None