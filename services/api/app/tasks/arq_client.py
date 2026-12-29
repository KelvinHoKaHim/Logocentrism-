"""Shared ARQ Redis client helper for non-blocking production job dispatch."""

from __future__ import annotations

from typing import Any

from arq.connections import ArqRedis, RedisSettings, create_pool

from app.config import Settings

_POOLS: dict[str, ArqRedis] = {}


async def enqueue_arq_job(settings: Settings, task_name: str, *args: Any) -> str | None:
    """Enqueue an ARQ background job against settings.redis_url."""
    dsn = settings.redis_url
    pool = _POOLS.get(dsn)
    if pool is None:
        pool = await create_pool(RedisSettings.from_dsn(dsn))
        _POOLS[dsn] = pool
    job = await pool.enqueue_job(task_name, *args)
    return str(job.job_id) if job is not None else None


async def close_arq_pools() -> None:
    """Close cached ARQ Redis pools cleanly during shutdown/tests."""
    for dsn, pool in list(_POOLS.items()):
        await pool.close()
        _POOLS.pop(dsn, None)
