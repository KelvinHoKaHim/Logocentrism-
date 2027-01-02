"""Run blocking CPU or storage work without stalling the API event loop."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import TypeVar

T = TypeVar("T")


async def run_blocking(func: Callable[..., T], /, *args: object, **kwargs: object) -> T:
    """Execute a synchronous function in a worker thread."""

    def _call() -> T:
        return func(*args, **kwargs)

    return await asyncio.to_thread(_call)
