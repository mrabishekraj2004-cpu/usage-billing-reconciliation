"""Fail early on the required integration run instead of silently skipping it."""
import asyncio
import os

import asyncpg
import pytest

# Pytest is an explicit test-only context for the synthetic token adapter.
os.environ.setdefault("BILLING_AUTH_MODE", "test")


def pytest_sessionstart(session):
    if os.getenv("REQUIRE_POSTGRES_TESTS") != "1":
        return
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        raise pytest.UsageError("REQUIRE_POSTGRES_TESTS=1 but TEST_DATABASE_URL is missing")
    if os.getenv("NO_LOOPBACK") == "1":
        raise pytest.UsageError("REQUIRE_POSTGRES_TESTS=1 but NO_LOOPBACK=1 disables the API test runner")
    try:
        async def check():
            conn = await asyncpg.connect(url, timeout=5)
            await conn.close()
        asyncio.run(check())
    except Exception as exc:
        # Never echo the DSN or driver message: either may contain credentials.
        raise pytest.UsageError(
            f"REQUIRE_POSTGRES_TESTS=1 but PostgreSQL TCP preflight failed "
            f"({type(exc).__name__}; connection details redacted)"
        ) from None
