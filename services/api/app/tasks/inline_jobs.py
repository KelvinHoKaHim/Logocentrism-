"""In-process background jobs used when JOB_EXECUTION_MODE=inline."""

from __future__ import annotations

import asyncio
import logging
import uuid

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.config import Settings
from app.db.models import Book, Job
from app.services.book_processing import (
    BookProcessingStopped,
    clear_book_cancelled,
    is_book_cancelled,
    register_book_task,
)
from app.services.storage import StorageBackend
from app.tasks.pipeline import get_qwen_client_dep, run_book_direct_job

logger = logging.getLogger(__name__)

_INLINE_TASKS: set[asyncio.Task[None]] = set()


def schedule_inline_book_direct(
    *,
    engine: AsyncEngine,
    book_id: uuid.UUID,
    job_id: uuid.UUID,
    storage: StorageBackend,
    settings: Settings,
) -> asyncio.Task[None]:
    """Run directing on the event loop after the create-book request returns."""
    task = asyncio.create_task(
        run_inline_book_direct(
            engine=engine,
            book_id=book_id,
            job_id=job_id,
            storage=storage,
            settings=settings,
        ),
        name=f"inline-book-direct-{book_id}",
    )
    _INLINE_TASKS.add(task)
    task.add_done_callback(_INLINE_TASKS.discard)
    register_book_task(book_id, task)
    return task


async def run_inline_book_direct(
    *,
    engine: AsyncEngine,
    book_id: uuid.UUID,
    job_id: uuid.UUID,
    storage: StorageBackend,
    settings: Settings,
) -> None:
    """Direct a committed book in its own session so request abort cannot roll it back."""
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        try:
            await run_book_direct_job(
                session,
                book_id=book_id,
                storage=storage,
                qwen_client=get_qwen_client_dep(settings),
                settings=settings,
                job_id=job_id,
            )
            await session.commit()
        except (BookProcessingStopped, asyncio.CancelledError):
            logger.info("Inline book directing stopped for deleted book %s", book_id)
            await session.rollback()
        except Exception:
            logger.exception("Inline book directing failed for %s", book_id)
            try:
                await session.commit()
            except Exception:
                await session.rollback()
                await _mark_direct_failed(factory, book_id, job_id)
        finally:
            if is_book_cancelled(book_id):
                clear_book_cancelled(book_id)


async def _mark_direct_failed(
    factory: async_sessionmaker[AsyncSession],
    book_id: uuid.UUID,
    job_id: uuid.UUID,
) -> None:
    async with factory() as session:
        book = await session.get(Book, book_id)
        job = await session.get(Job, job_id)
        if book is not None and book.status not in {"awaiting_cast_review", "ready"}:
            book.status = "failed"
            book.progress_json = {"stage": "failed", "error": "Directing failed."}
        if job is not None and job.status != "succeeded":
            job.status = "failed"
            job.error_message = job.error_message or "Directing failed."
        await session.commit()
