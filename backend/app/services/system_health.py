"""Bounded, sanitized liveness and dependency-readiness checks."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from sqlalchemy import text

from app.config import settings
from app.database import engine

HealthCheck = Callable[[], Awaitable[None]]


async def _check_postgresql() -> None:
    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))


async def _check_redis() -> None:
    from redis.asyncio import Redis

    client = Redis.from_url(settings.REDIS_URL, socket_connect_timeout=1, socket_timeout=1)
    try:
        if not await client.ping():
            raise RuntimeError("redis ping failed")
    finally:
        await client.aclose()


async def _check_qdrant() -> None:
    from qdrant_client import AsyncQdrantClient

    client = AsyncQdrantClient(
        url=settings.QDRANT_URL,
        timeout=1,
        check_compatibility=settings.QDRANT_CHECK_COMPATIBILITY,
    )
    try:
        await client.get_collections()
    finally:
        await client.close()


def default_checks() -> dict[str, HealthCheck]:
    return {
        "postgresql": _check_postgresql,
        "redis": _check_redis,
        "qdrant": _check_qdrant,
    }


async def _bounded_check(check: HealthCheck, timeout_seconds: float) -> dict[str, str]:
    try:
        await asyncio.wait_for(check(), timeout=timeout_seconds)
    except TimeoutError:
        return {"status": "timeout"}
    except asyncio.CancelledError:
        raise
    except Exception:
        # Dependency exception messages can contain credentials, paths, query
        # strings, database names, or payload fragments. Never return them.
        return {"status": "unavailable"}
    return {"status": "ready"}


async def readiness_report(
    *,
    checks: Mapping[str, HealthCheck] | None = None,
    timeout_seconds: float = 1.5,
) -> dict[str, Any]:
    if timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be positive")
    selected = dict(checks or default_checks())
    names = tuple(sorted(selected))
    results = await asyncio.gather(
        *(_bounded_check(selected[name], timeout_seconds) for name in names)
    )
    dependencies = dict(zip(names, results, strict=True))
    ready = all(result["status"] == "ready" for result in dependencies.values())
    return {
        "status": "ready" if ready else "not_ready",
        "dependencies": dependencies,
    }
