"""Async PostgreSQL pools and safe per-request connection leases."""
import asyncio
import threading
import weakref
from typing import Any

import asyncpg


_POOLS_BY_LOOP: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()
_POOLS_LOCK = threading.RLock()


class PooledConnection:
    """Expose connection methods while returning the lease to the pool on close."""

    def __init__(self, pool: asyncpg.Pool, connection: asyncpg.Connection) -> None:
        self._pool = pool
        self._connection: asyncpg.Connection | None = connection

    def __getattr__(self, name: str) -> Any:
        connection = self._connection
        if connection is None:
            raise RuntimeError("Database connection lease is already released")
        return getattr(connection, name)

    async def close(self) -> None:
        connection, self._connection = self._connection, None
        if connection is not None:
            await self._pool.release(connection)


async def initialize_pool(application: Any, settings: Any) -> None:
    """Create one pool for the current ASGI event loop."""
    loop = asyncio.get_running_loop()
    pool = await asyncpg.create_pool(
        dsn=settings.database_url,
        min_size=settings.db_pool_min_size,
        max_size=settings.db_pool_max_size,
        command_timeout=settings.db_command_timeout_seconds,
    )
    with _POOLS_LOCK:
        _POOLS_BY_LOOP[loop] = pool


async def close_pool(application: Any) -> None:
    """Close only the pool owned by the current lifespan event loop."""
    loop = asyncio.get_running_loop()
    with _POOLS_LOCK:
        pool = _POOLS_BY_LOOP.pop(loop, None)
    if pool is not None:
        await pool.close()


async def acquire_connection(application: Any) -> PooledConnection:
    loop = asyncio.get_running_loop()
    with _POOLS_LOCK:
        pool = _POOLS_BY_LOOP.get(loop)
    if pool is None:
        raise RuntimeError("PostgreSQL pool is not initialized for this event loop")
    return PooledConnection(pool, await pool.acquire())
