"""Migration runner serialization tests without a PostgreSQL dependency."""
import asyncio
from contextlib import asynccontextmanager

import pytest

from scripts.migrate import MIGRATION_LOCK_KEY, apply_migrations


class FakeConnection:
    def __init__(self, *, fail_execute=False):
        self.events = []
        self.fail_execute = fail_execute

    async def fetchval(self, query, *args):
        if "pg_advisory_lock" in query:
            self.events.append(("lock", args[0]))
            return None
        if "pg_advisory_unlock" in query:
            self.events.append(("unlock", args[0]))
            return True
        if "to_regclass" in query:
            self.events.append(("check_ledger",))
            return "public.schema_migrations"
        if "FROM schema_migrations" in query:
            self.events.append(("check_version", args[0]))
            return None
        raise AssertionError(f"Unexpected query: {query}")

    @asynccontextmanager
    async def transaction(self):
        self.events.append(("begin",))
        try:
            yield
        except Exception:
            self.events.append(("rollback",))
            raise
        else:
            self.events.append(("commit",))

    async def execute(self, sql):
        self.events.append(("execute", sql))
        if self.fail_execute:
            raise RuntimeError("migration failed")


def test_migrations_are_checked_and_applied_while_advisory_lock_is_held(tmp_path):
    first = tmp_path / "001_first.sql"
    second = tmp_path / "002_second.sql"
    first.write_text("SELECT 1;", encoding="utf-8")
    second.write_text("SELECT 2;", encoding="utf-8")
    conn = FakeConnection()

    asyncio.run(apply_migrations(conn, [second, first]))

    assert conn.events[0] == ("lock", MIGRATION_LOCK_KEY)
    assert [event[1] for event in conn.events if event[0] == "execute"] == [
        "SELECT 1;",
        "SELECT 2;",
    ]
    assert conn.events[-1] == ("unlock", MIGRATION_LOCK_KEY)


def test_migration_lock_is_released_when_a_migration_fails(tmp_path):
    migration = tmp_path / "001_failure.sql"
    migration.write_text("SELECT fail;", encoding="utf-8")
    conn = FakeConnection(fail_execute=True)

    with pytest.raises(RuntimeError, match="migration failed"):
        asyncio.run(apply_migrations(conn, [migration]))

    assert conn.events[0] == ("lock", MIGRATION_LOCK_KEY)
    assert conn.events[-1] == ("unlock", MIGRATION_LOCK_KEY)
    assert ("rollback",) in conn.events
