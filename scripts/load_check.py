"""Bounded, read-only HTTP load smoke for a local or CI API."""
import asyncio
import json
import math
import os
import time
from urllib.parse import urlsplit

import httpx


def local_api_base(value: str) -> str:
    parts = urlsplit(value)
    if (
        parts.scheme != "http"
        or parts.hostname not in {"localhost", "127.0.0.1", "::1"}
        or parts.username
        or parts.password
        or parts.query
        or parts.fragment
        or parts.path not in {"", "/"}
    ):
        raise ValueError("load smoke is restricted to local loopback HTTP")
    return f"http://{parts.netloc}"


async def main():
    try:
        base = local_api_base(os.environ.get("API_BASE_URL", "http://127.0.0.1:8000"))
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    token = os.environ.get("LOAD_TEST_TOKEN", "synthetic-importer-token")
    requests = int(os.environ.get("LOAD_TEST_REQUESTS", "40"))
    concurrency = int(os.environ.get("LOAD_TEST_CONCURRENCY", "8"))
    if not 1 <= requests <= 500 or not 1 <= concurrency <= 50:
        raise SystemExit("load smoke bounds exceeded")
    semaphore = asyncio.Semaphore(concurrency)
    durations = []
    status_counts = {}

    async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
        async def one():
            async with semaphore:
                started = time.perf_counter()
                response = await client.get(
                    base + "/v1/jobs?limit=20",
                    headers={"Authorization": "Bearer " + token},
                )
                durations.append((time.perf_counter() - started) * 1000)
                status_counts[str(response.status_code)] = status_counts.get(str(response.status_code), 0) + 1
                if response.status_code != 200:
                    raise RuntimeError("load smoke received HTTP " + str(response.status_code))
                payload = response.json()
                if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
                    raise RuntimeError("load smoke received an invalid jobs response")

        await asyncio.gather(*(one() for _ in range(requests)))

    ordered = sorted(durations)
    p95 = ordered[max(0, math.ceil(len(ordered) * 0.95) - 1)]
    if p95 > 5000:
        raise SystemExit("read-only API load smoke exceeded the 5000 ms p95 guard")
    print(json.dumps({
        "result": "passed",
        "requests": requests,
        "concurrency": concurrency,
        "status_counts": status_counts,
        "p50_ms": round(ordered[(len(ordered) - 1) // 2], 2),
        "p95_ms": round(p95, 2),
        "max_ms": round(ordered[-1], 2),
        "p95_guard_ms": 5000,
    }, sort_keys=True))


if __name__ == "__main__":
    asyncio.run(main())
