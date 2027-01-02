"""Playback, single-line regeneration, and M4B export endpoints (docs/APP_SPEC.md Section 8)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth import get_current_user_id, get_optional_user_id
from app.config import Settings, get_settings
from app.db.demo_seed import is_retired_harbor_lights_book, is_shared_demo_book
from app.db.models import Book, Chapter, Character, Job, ScriptLine
from app.db.session import get_db_session
from app.schemas.api import (
    ExportM4bResponse,
    PlaybackResponse,
    RegenerateLineRequest,
    RegenerateLineResponse,
    ScriptLineResponse,
)
from app.services.audio_master import parse_chapter_sync_manifest
from app.services.guardrails import enforce_daily_gpu_limit, record_user_usage
from app.services.offload import run_blocking
from app.services.storage import StorageBackend, book_m4b_key
from app.services.tts import TTSProvider
from app.tasks.arq_client import enqueue_arq_job
from app.tasks.pipeline import (
    get_storage_dep,
    get_tts_provider_dep,
    run_line_regen_job,
    run_m4b_export_job,
)

router = APIRouter(prefix="/v1", tags=["playback"])


@router.get(
    "/books/{book_id}/chapters/{chapter_id}/playback",
    response_model=PlaybackResponse,
)
async def get_chapter_playback(
    book_id: uuid.UUID,
    chapter_id: uuid.UUID,
    user_id: uuid.UUID | None = Depends(get_optional_user_id),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    storage: StorageBackend = Depends(get_storage_dep),  # noqa: B008
) -> PlaybackResponse:
    book = await session.get(Book, book_id)
    if book is None or is_retired_harbor_lights_book(book):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Book not found.")
    if not is_shared_demo_book(book):
        if user_id is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required.",
            )
        if book.user_id != user_id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden.")

    chapter = await session.get(Chapter, chapter_id)
    if chapter is None or chapter.book_id != book_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chapter not found.")
    if not chapter.audio_r2_key or not chapter.sync_json_r2_key:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Chapter audio is not rendered yet.",
        )

    audio_r2_key = chapter.audio_r2_key
    sync_json_r2_key = chapter.sync_json_r2_key
    bgm_stem_r2_key = chapter.bgm_stem_r2_key
    chapter_index = chapter.chapter_index
    duration_ms = chapter.duration_ms
    await session.commit()

    sync_bytes = await run_blocking(storage.get_bytes, sync_json_r2_key)
    manifest = parse_chapter_sync_manifest(sync_bytes)
    bgm_url = None
    if bgm_stem_r2_key and await run_blocking(storage.object_exists, bgm_stem_r2_key):
        bgm_url = storage.generate_presigned_get_url(bgm_stem_r2_key)
    return PlaybackResponse(
        book_id=book_id,
        chapter_id=chapter_id,
        chapter_index=chapter_index,
        audio_url=storage.generate_presigned_get_url(audio_r2_key),
        bgm_audio_url=bgm_url,
        sync_json_url=storage.generate_presigned_get_url(sync_json_r2_key),
        duration_ms=duration_ms or manifest.duration_ms,
        sync_manifest=manifest,
    )


@router.patch("/lines/{line_id}/regenerate", response_model=RegenerateLineResponse)
async def regenerate_line(
    line_id: uuid.UUID,
    body: RegenerateLineRequest,
    user_id: uuid.UUID = Depends(get_current_user_id),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    storage: StorageBackend = Depends(get_storage_dep),  # noqa: B008
    tts_provider: TTSProvider = Depends(get_tts_provider_dep),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> RegenerateLineResponse:
    sl = (
        await session.execute(
            select(ScriptLine)
            .where(ScriptLine.id == line_id)
            .options(selectinload(ScriptLine.chapter).selectinload(Chapter.book))
        )
    ).scalar_one_or_none()
    if sl is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Script line not found.")
    if sl.chapter.book.user_id != user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden.")

    if body.character_id is not None:
        char = await session.get(Character, body.character_id)
        if char is None or char.book_id != sl.chapter.book_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Character does not belong to this book.",
            )
        sl.character_id = char.id
    if body.style_prompt is not None:
        sl.style_prompt = body.style_prompt
    if body.emotion_slot is not None:
        sl.emotion_slot = body.emotion_slot
    if body.speed_factor is not None:
        sl.speed_factor = body.speed_factor
    if body.clear_sfx:
        sl.sfx_cue_json = None
    elif body.sfx_cue is not None:
        sl.sfx_cue_json = (
            body.sfx_cue.model_dump() if hasattr(body.sfx_cue, "model_dump") else body.sfx_cue
        )
    if body.pause_after_ms is not None:
        sl.pause_after_ms = body.pause_after_ms
    if body.pronunciation_override is not None:
        sl.pronunciation_override = body.pronunciation_override or None

    await enforce_daily_gpu_limit(session, user_id, settings, requested_gpu_seconds=1.0)
    await session.flush()
    updated_line, manifest = await run_line_regen_job(
        session,
        line_id=line_id,
        storage=storage,
        tts_provider=tts_provider,
        settings=settings,
    )
    record_user_usage(user_id, gpu_seconds=1.0)
    await session.commit()

    chapter = await session.get(Chapter, updated_line.chapter_id)
    assert chapter is not None and chapter.audio_r2_key and chapter.sync_json_r2_key
    char_obj = (
        await session.get(Character, updated_line.character_id)
        if updated_line.character_id
        else None
    )

    return RegenerateLineResponse(
        line=ScriptLineResponse(
            id=updated_line.id,
            chapter_id=updated_line.chapter_id,
            line_index=updated_line.line_index,
            display_text=updated_line.display_text,
            spoken_text=updated_line.spoken_text,
            lang_hint=updated_line.lang_hint,  # type: ignore[arg-type]
            character_id=updated_line.character_id,
            speaker_name=char_obj.canonical_name if char_obj else "Narrator",
            is_narrator=char_obj.is_narrator if char_obj else True,
            style_prompt=updated_line.style_prompt,
            pause_after_ms=updated_line.pause_after_ms,
            scene_bgm_mood=updated_line.scene_bgm_mood,
            scene_ambience=updated_line.scene_ambience,
            sfx_cue=updated_line.sfx_cue_json,
            pronunciation_override=updated_line.pronunciation_override,
            clip_hash=updated_line.clip_hash,
            start_ms=updated_line.start_ms,
            end_ms=updated_line.end_ms,
        ),
        chapter_id=chapter.id,
        audio_url=storage.generate_presigned_get_url(chapter.audio_r2_key),
        sync_json_url=storage.generate_presigned_get_url(chapter.sync_json_r2_key),
        duration_ms=manifest.duration_ms,
        sync_manifest=manifest,
    )


@router.post("/books/{book_id}/export-m4b", response_model=ExportM4bResponse)
async def export_book_m4b(
    book_id: uuid.UUID,
    user_id: uuid.UUID = Depends(get_current_user_id),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    storage: StorageBackend = Depends(get_storage_dep),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> ExportM4bResponse:
    book = await session.get(Book, book_id)
    if book is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Book not found.")
    if book.user_id != user_id and not is_shared_demo_book(book):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden.")

    job = Job(user_id=user_id, job_type="m4b_export", target_id=book_id, status="queued")
    session.add(job)
    await session.flush()

    if settings.job_execution_mode == "arq":
        await session.commit()
        await enqueue_arq_job(settings, "m4b_export_task", str(book_id), str(job.id))
        return ExportM4bResponse(
            book_id=book_id,
            m4b_r2_key=book_m4b_key(book_id),
            m4b_url="",
            status="queued",
        )

    m4b_key = await run_m4b_export_job(session, book_id=book_id, storage=storage, job_id=job.id)
    await session.commit()

    return ExportM4bResponse(
        book_id=book_id,
        m4b_r2_key=m4b_key,
        m4b_url=storage.generate_presigned_get_url(m4b_key),
        status="ready",
    )
