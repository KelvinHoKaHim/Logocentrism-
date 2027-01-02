"""ARQ background worker registering all Audiobook Studio pipeline jobs (T3.3)."""

from __future__ import annotations

import uuid
from typing import Any

from arq.connections import RedisSettings

from app.config import get_settings
from app.db.session import get_session_factory
from app.services.book_processing import BookProcessingStopped
from app.services.storage import get_storage_backend
from app.tasks.pipeline import (
    get_qwen_client_dep,
    get_tts_provider_dep,
    run_book_direct_job,
    run_book_render_job,
    run_chapter_render_job,
    run_line_regen_job,
    run_m4b_export_job,
    run_voice_tag_job,
    run_voice_train_job,
)


async def startup(ctx: dict[str, Any]) -> None:
    """Initialize shared worker resources."""
    settings = get_settings()
    ctx["settings"] = settings
    ctx["storage"] = get_storage_backend(settings)
    ctx["session_factory"] = get_session_factory()


async def shutdown(ctx: dict[str, Any]) -> None:
    """Clean up shared worker resources."""
    ctx.clear()


async def ping_job(ctx: dict[str, Any]) -> str:
    """Health check job confirming ARQ worker wiring."""
    del ctx
    return "pong"


async def voice_tag_task(
    ctx: dict[str, Any],
    voice_id: str,
    raw_r2_key: str,
    lang_hint: str = "yue",
    ref_text: str = "",
    job_id: str | None = None,
) -> str:
    settings = ctx["settings"]
    async with ctx["session_factory"]() as session:
        await run_voice_tag_job(
            session,
            voice_id=uuid.UUID(voice_id),
            raw_r2_key=raw_r2_key,
            lang_hint=lang_hint,  # type: ignore[arg-type]
            ref_text=ref_text,
            storage=ctx["storage"],
            qwen_client=get_qwen_client_dep(settings),
            settings=settings,
            job_id=uuid.UUID(job_id) if job_id else None,
        )
        await session.commit()
    return voice_id


async def voice_lora_train_task(
    ctx: dict[str, Any],
    voice_id: str,
    job_id: str | None = None,
) -> str:
    return await voice_train_task(ctx, voice_id, job_id)


async def voice_train_task(
    ctx: dict[str, Any],
    voice_id: str,
    job_id: str | None = None,
) -> str:
    from app.services.tts.runpod_voxcpm import LoraTrainingDispatchError

    async with ctx["session_factory"]() as session:
        try:
            await run_voice_train_job(
                session,
                voice_id=uuid.UUID(voice_id),
                settings=ctx["settings"],
                job_id=uuid.UUID(job_id) if job_id else None,
                storage=ctx.get("storage"),
            )
        except LoraTrainingDispatchError:
            await session.commit()
            raise
        await session.commit()
    return voice_id


async def book_direct_task(
    ctx: dict[str, Any],
    book_id: str,
    job_id: str | None = None,
) -> str:
    settings = ctx["settings"]
    async with ctx["session_factory"]() as session:
        try:
            await run_book_direct_job(
                session,
                book_id=uuid.UUID(book_id),
                storage=ctx["storage"],
                qwen_client=get_qwen_client_dep(settings),
                settings=settings,
                job_id=uuid.UUID(job_id) if job_id else None,
            )
            await session.commit()
        except BookProcessingStopped:
            await session.rollback()
    return book_id


async def chapter_render_task(
    ctx: dict[str, Any],
    chapter_id: str,
) -> str:
    settings = ctx["settings"]
    async with ctx["session_factory"]() as session:
        await run_chapter_render_job(
            session,
            chapter_id=uuid.UUID(chapter_id),
            storage=ctx["storage"],
            tts_provider=get_tts_provider_dep(settings),
            settings=settings,
        )
        await session.commit()
    return chapter_id


async def book_render_task(
    ctx: dict[str, Any],
    book_id: str,
    job_id: str | None = None,
) -> str:
    settings = ctx["settings"]
    async with ctx["session_factory"]() as session:
        try:
            await run_book_render_job(
                session,
                book_id=uuid.UUID(book_id),
                storage=ctx["storage"],
                tts_provider=get_tts_provider_dep(settings),
                settings=settings,
                job_id=uuid.UUID(job_id) if job_id else None,
            )
            await session.commit()
        except BookProcessingStopped:
            await session.rollback()
        except Exception:
            await session.commit()
            raise
    return book_id


async def line_regen_task(ctx: dict[str, Any], line_id: str) -> str:
    settings = ctx["settings"]
    async with ctx["session_factory"]() as session:
        await run_line_regen_job(
            session,
            line_id=uuid.UUID(line_id),
            storage=ctx["storage"],
            tts_provider=get_tts_provider_dep(settings),
            settings=settings,
        )
        await session.commit()
    return line_id


async def m4b_export_task(
    ctx: dict[str, Any],
    book_id: str,
    job_id: str | None = None,
) -> str:
    async with ctx["session_factory"]() as session:
        key = await run_m4b_export_job(
            session,
            book_id=uuid.UUID(book_id),
            storage=ctx["storage"],
            job_id=uuid.UUID(job_id) if job_id else None,
        )
        await session.commit()
    return key


class WorkerSettings:
    """ARQ worker settings loaded from environment variables."""

    functions = [
        ping_job,
        voice_tag_task,
        voice_train_task,
        voice_lora_train_task,
        book_direct_task,
        chapter_render_task,
        book_render_task,
        line_regen_task,
        m4b_export_task,
    ]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
