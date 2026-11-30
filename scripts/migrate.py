"""Apply ordered SQL migrations under one PostgreSQL advisory lock."""
import asyncio
import os
from pathlib import Path

import asyncpg


# Stable per-database lock key for this project's migration runner.
MIGRATION_LOCK_KEY = 0x5552424D494752


async def apply_migrations(conn, migration_paths):
    """Serialize migration checks and DDL across app instances and deploy jobs."""
    locked = False
    try:
        await conn.fetchval("SELECT pg_advisory_lock($1)", MIGRATION_LOCK_KEY)
        locked = True
        for path in sorted(migration_paths):
            exists = await conn.fetchval("SELECT to_regclass('public.schema_migrations')")
            if exists and await conn.fetchval(
                "SELECT 1 FROM schema_migrations WHERE version=$1", path.stem
            ):
                continue
            async with conn.transaction():
                await conn.execute(path.read_text(encoding="utf-8"))
            print(f"Applied {path.name}")
    finally:
        if locked:
            await conn.fetchval("SELECT pg_advisory_unlock($1)", MIGRATION_LOCK_KEY)


async def main():
    conn = await asyncpg.connect(os.environ["DATABASE_URL"])
    try:
        migration_paths = (Path(__file__).resolve().parents[1] / "migrations").glob("*.sql")
        await apply_migrations(conn, migration_paths)
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
