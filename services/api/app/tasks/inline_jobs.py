"""In-process background jobs used when JOB_EXECUTION_MODE=inline."""

from __future__ import annotations

import asyncio
import logging
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.config import Settings
from app.db.models import Book, Job
from app.services.book_processing import (
    BookProcessingStopped,
    book_has_running_task,
    clear_book_cancelled,
    is_book_cancelled,
    register_book_task,
)
from app.services.storage import StorageBackend
from app.services.tts import TTSProvider
from app.tasks.pipeline import (
    get_qwen_client_dep,
    get_tts_provider_dep,
    run_book_direct_job,
    run_book_render_job,
)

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


def schedule_inline_book_render(
    *,
    engine: AsyncEngine,
    book_id: uuid.UUID,
    job_id: uuid.UUID,
    storage: StorageBackend,
    settings: Settings,
    tts_provider: TTSProvider | None = None,
) -> asyncio.Task[None]:
    """Run rendering on the event loop after the render request returns."""
    task = asyncio.create_task(
        run_inline_book_render(
            engine=engine,
            book_id=book_id,
            job_id=job_id,
            storage=storage,
            settings=settings,
            tts_provider=tts_provider,
        ),
        name=f"inline-book-render-{book_id}",
    )
    _INLINE_TASKS.add(task)
    task.add_done_callback(_INLINE_TASKS.discard)
    register_book_task(book_id, task)
    return task


async def run_inline_book_render(
    *,
    engine: AsyncEngine,
    book_id: uuid.UUID,
    job_id: uuid.UUID,
    storage: StorageBackend,
    settings: Settings,
    tts_provider: TTSProvider | None = None,
) -> None:
    """Render a committed book in its own session so request abort cannot roll it back."""
    factory = async_sessionmaker(engine, expire_on_commit=False)
    provider = tts_provider or get_tts_provider_dep(settings)
    async with factory() as session:
        try:
            await run_book_render_job(
                session,
                book_id=book_id,
                storage=storage,
                tts_provider=provider,
                settings=settings,
                job_id=job_id,
            )
            await session.commit()
        except (BookProcessingStopped, asyncio.CancelledError):
            logger.info("Inline book rendering stopped for book %s", book_id)
            await session.rollback()
        except Exception:
            logger.exception("Inline book rendering failed for %s", book_id)
            try:
                await session.commit()
            except Exception:
                await session.rollback()
                await _mark_render_failed(factory, book_id, job_id)
        finally:
            if is_book_cancelled(book_id):
                clear_book_cancelled(book_id)


async def _mark_render_failed(
    factory: async_sessionmaker[AsyncSession],
    book_id: uuid.UUID,
    job_id: uuid.UUID,
) -> None:
    async with factory() as session:
        book = await session.get(Book, book_id)
        job = await session.get(Job, job_id)
        if book is not None and book.status not in {"ready"}:
            book.status = "failed"
            book.progress_json = {"stage": "failed", "error": "Rendering failed."}
        if job is not None and job.status != "succeeded":
            job.status = "failed"
            job.error_message = job.error_message or "Rendering failed."
        await session.commit()


async def resume_interrupted_inline_renders(
    *,
    engine: AsyncEngine,
    storage: StorageBackend,
    settings: Settings,
    tts_provider: TTSProvider | None = None,
) -> int:
    """Resume books left rendering after a process stop or cancelled request."""
    factory = async_sessionmaker(engine, expire_on_commit=False)
    resumed = 0
    async with factory() as session:
        books = list(
            (await session.execute(select(Book).where(Book.status == "rendering"))).scalars()
        )
        pending: list[tuple[uuid.UUID, uuid.UUID]] = []
        for book in books:
            if book_has_running_task(book.id):
                continue
            job = (
                await session.execute(
                    select(Job)
                    .where(
                        Job.target_id == book.id,
                        Job.job_type == "chapter_render",
                        Job.status.in_(("queued", "running")),
                    )
                    .order_by(Job.created_at.desc())
                )
            ).scalars().first()
            if job is None:
                job = Job(
                    user_id=book.user_id,
                    job_type="chapter_render",
                    target_id=book.id,
                    status="queued",
                )
                session.add(job)
                await session.flush()
            pending.append((book.id, job.id))
        await session.commit()
    for book_id, job_id in pending:
        schedule_inline_book_render(
            engine=engine,
            book_id=book_id,
            job_id=job_id,
            storage=storage,
            settings=settings,
            tts_provider=tts_provider,
        )
        resumed += 1
    return resumed
