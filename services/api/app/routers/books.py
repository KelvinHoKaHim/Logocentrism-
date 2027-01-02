"""Books, Studio directing, Cast & Script review, and Pronunciation Rules router (Section 8)."""

from __future__ import annotations

import asyncio
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth import get_current_user_id, get_optional_user_id
from app.config import Settings, get_settings
from app.db.demo_seed import (
    DEMO_OWNER_USER_ID,
    ensure_demo_catalog_seeded,
    is_retired_harbor_lights_book,
    is_shared_demo_book,
)
from app.db.models import Book, Chapter, Character, Job, PronunciationRule, ScriptLine, Voice
from app.db.session import ensure_book_metadata_columns, get_db_session
from app.schemas.api import (
    BookCastResponse,
    BookCostEstimateRequest,
    BookCostEstimateResponse,
    BookPresignRequest,
    BookResponse,
    ChapterScriptResponse,
    ChapterSummaryResponse,
    CharacterCastItemResponse,
    CreateBookRequest,
    DailyUsageResponse,
    DeleteBookResponse,
    PresignUploadResponse,
    PronunciationRuleRequest,
    PronunciationRuleResponse,
    ScriptLineResponse,
    UpdateCharacterVoiceRequest,
)
from app.services.book_delete import can_delete_book, delete_owned_book, is_protected_sample_book
from app.services.book_metadata import enrich_book_metadata
from app.services.book_processing import BookProcessingStopped, book_has_running_task
from app.services.guardrails import (
    enforce_daily_gpu_limit,
    enforce_daily_token_limit,
    estimate_book_cost,
    get_daily_user_usage,
    record_user_usage,
)
from app.services.offload import run_blocking
from app.services.storage import StorageBackend, upload_source_key
from app.services.tts import TTSProvider
from app.tasks.arq_client import enqueue_arq_job
from app.tasks.inline_jobs import schedule_inline_book_direct, schedule_inline_book_render
from app.tasks.pipeline import (
    character_has_rendered_audio,
    get_storage_dep,
    get_tts_provider_dep,
    run_character_recast_job,
)

router = APIRouter(prefix="/v1/books", tags=["books"])


async def _serialize_book(
    book: Book,
    storage: StorageBackend,
    viewer_user_id: uuid.UUID | None = None,
) -> BookResponse:
    chapters = [
        ChapterSummaryResponse(
            id=ch.id,
            book_id=ch.book_id,
            chapter_index=ch.chapter_index,
            title=ch.title,
            heading_path=ch.heading_path,
            rolling_summary=ch.rolling_summary,
            status=ch.status,  # type: ignore[arg-type]
            audio_r2_key=ch.audio_r2_key,
            bgm_stem_r2_key=ch.bgm_stem_r2_key,
            sync_json_r2_key=ch.sync_json_r2_key,
            duration_ms=ch.duration_ms,
        )
        for ch in sorted(book.chapters, key=lambda c: c.chapter_index)
    ]
    return BookResponse(
        id=book.id,
        user_id=book.user_id,
        title=book.title,
        author=book.author,
        description=book.description,
        description_source=(
            book.description_source
            if book.description_source in {"embedded", "catalog"}
            else None
        ),
        cover_r2_key=book.cover_r2_key,
        cover_url=(
            storage.generate_presigned_get_url(book.cover_r2_key)
            if book.cover_r2_key and await run_blocking(storage.object_exists, book.cover_r2_key)
            else None
        ),
        source_r2_key=book.source_r2_key,
        source_format=book.source_format,  # type: ignore[arg-type]
        mode=book.mode,  # type: ignore[arg-type]
        soundscape_mode=book.soundscape_mode,  # type: ignore[arg-type]
        tts_engine=book.tts_engine,  # type: ignore[arg-type]
        primary_lang=book.primary_lang,  # type: ignore[arg-type]
        cantonese_register=book.cantonese_register,  # type: ignore[arg-type]
        settings_json=book.settings_json,
        status=book.status,  # type: ignore[arg-type]
        progress_json=book.progress_json,
        m4b_r2_key=book.m4b_r2_key,
        m4b_url=(
            storage.generate_presigned_get_url(book.m4b_r2_key)
            if book.m4b_r2_key and await run_blocking(storage.object_exists, book.m4b_r2_key)
            else None
        ),
        chapters=chapters,
        can_delete=can_delete_book(book, viewer_user_id),
        created_at=book.created_at,
    )


@router.post("/presign-upload", response_model=PresignUploadResponse)
async def presign_book_upload(
    body: BookPresignRequest,
    user_id: uuid.UUID = Depends(get_current_user_id),  # noqa: B008
    storage: StorageBackend = Depends(get_storage_dep),  # noqa: B008
) -> PresignUploadResponse:
    book_id = body.book_id or uuid.uuid4()
    key = upload_source_key(user_id, book_id, body.source_format)
    content_type = body.content_type or (
        "application/epub+zip" if body.source_format == "epub" else "application/pdf"
    )
    upload_url = storage.generate_presigned_put_url(key, content_type=content_type, expires_in=900)
    return PresignUploadResponse(
        upload_url=upload_url,
        r2_key=key,
        expires_in=900,
        resource_id=book_id,
    )


@router.post("", response_model=BookResponse, status_code=status.HTTP_201_CREATED)
async def create_book(
    body: CreateBookRequest,
    user_id: uuid.UUID = Depends(get_current_user_id),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    storage: StorageBackend = Depends(get_storage_dep),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> BookResponse:
    if not await run_blocking(storage.object_exists, body.source_r2_key):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Source document not found at key: {body.source_r2_key}",
        )

    source_size = await run_blocking(storage.get_object_size, body.source_r2_key)
    approx_tokens = max(200, source_size // 4)
    await enforce_daily_token_limit(
        session,
        user_id,
        settings,
        requested_tokens=approx_tokens,
    )

    book_id = body.id or uuid.uuid4()
    book = Book(
        id=book_id,
        user_id=user_id,
        title=body.title,
        author=body.author,
        source_r2_key=body.source_r2_key,
        source_format=body.source_format,
        mode=body.mode,
        soundscape_mode=body.soundscape_mode,
        tts_engine=body.tts_engine,
        primary_lang=body.primary_lang,
        cantonese_register=body.cantonese_register,
        settings_json=body.settings_json,
        status="uploaded",
        progress_json={"stage": "uploaded"},
    )
    job = Job(user_id=user_id, job_type="book_direct", target_id=book_id, status="queued")
    session.add_all([book, job])
    await session.flush()

    # Commit before directing so a client timeout cannot roll back the uploaded book.
    engine = session.bind
    await session.commit()
    if settings.job_execution_mode == "arq":
        await enqueue_arq_job(settings, "book_direct_task", str(book_id), str(job.id))
    else:
        if engine is None:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Database engine unavailable.",
            )
        schedule_inline_book_direct(
            engine=engine,
            book_id=book_id,
            job_id=job.id,
            storage=storage,
            settings=settings,
        )

    refreshed = (
        await session.execute(
            select(Book).where(Book.id == book_id).options(selectinload(Book.chapters))
        )
    ).scalar_one()
    return await _serialize_book(refreshed, storage, viewer_user_id=user_id)


@router.get("", response_model=list[BookResponse])
async def list_books(
    user_id: uuid.UUID | None = Depends(get_optional_user_id),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    storage: StorageBackend = Depends(get_storage_dep),  # noqa: B008
    tts_provider: TTSProvider = Depends(get_tts_provider_dep),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> list[BookResponse]:
    await ensure_book_metadata_columns(session)
    await session.commit()
    if settings.auto_seed_demo:
        await ensure_demo_catalog_seeded(
            session,
            storage=storage,
            tts_provider=tts_provider,
            settings=settings,
        )
        await session.commit()

    if user_id is not None:
        owner_filter = or_(
            Book.user_id == user_id,
            Book.user_id == DEMO_OWNER_USER_ID,
        )
    else:
        owner_filter = Book.user_id == DEMO_OWNER_USER_ID

    stmt = (
        select(Book)
        .where(owner_filter)
        .options(selectinload(Book.chapters))
        .order_by(Book.created_at.desc())
    )
    candidates = list((await session.execute(stmt)).scalars())
    books = [
        book
        for book in candidates
        if not is_retired_harbor_lights_book(book)
        and ((user_id is not None and book.user_id == user_id) or is_shared_demo_book(book))
    ]
    await session.commit()
    return list(
        await asyncio.gather(
            *[_serialize_book(book, storage, viewer_user_id=user_id) for book in books]
        )
    )


@router.post("/estimate", response_model=BookCostEstimateResponse)
async def estimate_book_processing_cost(
    body: BookCostEstimateRequest,
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> BookCostEstimateResponse:
    estimate = estimate_book_cost(
        char_count=body.char_count,
        line_count=body.line_count,
        chapter_count=body.chapter_count,
        mode=body.mode,
        tts_engine=body.tts_engine,
        max_cost_usd=settings.max_book_estimated_cost_usd,
    )
    return BookCostEstimateResponse(**estimate.model_dump())


@router.get("/usage/daily", response_model=DailyUsageResponse)
async def get_my_daily_usage(
    user_id: uuid.UUID = Depends(get_current_user_id),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> DailyUsageResponse:
    usage = await get_daily_user_usage(session, user_id, settings)
    return DailyUsageResponse(**usage.model_dump())


@router.get("/{book_id}", response_model=BookResponse)
async def get_book(
    book_id: uuid.UUID,
    user_id: uuid.UUID | None = Depends(get_optional_user_id),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    storage: StorageBackend = Depends(get_storage_dep),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> BookResponse:
    await ensure_book_metadata_columns(session)
    await session.commit()
    book = (
        await session.execute(
            select(Book).where(Book.id == book_id).options(selectinload(Book.chapters))
        )
    ).scalar_one_or_none()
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
    settings_json = book.settings_json or {}
    lookup_done = bool(settings_json.get("catalog_lookup_done"))
    embedded_checked = bool(settings_json.get("embedded_metadata_checked"))
    directing_in_flight = book.status in {"uploaded", "parsing", "directing"}
    needs_metadata = (not book.description) or not (
        book.cover_r2_key and await run_blocking(storage.object_exists, book.cover_r2_key)
    )
    catalog_pending = settings.catalog_lookup_enabled and not lookup_done
    # Directing already extracts metadata; polling GET must not re-parse the source.
    if (
        needs_metadata
        and not directing_in_flight
        and (not embedded_checked or catalog_pending)
    ):
        await enrich_book_metadata(book, storage=storage, settings=settings)
        await session.commit()
        await session.refresh(book)
        book = (
            await session.execute(
                select(Book).where(Book.id == book_id).options(selectinload(Book.chapters))
            )
        ).scalar_one()
    await session.commit()
    return await _serialize_book(book, storage, viewer_user_id=user_id)


@router.delete("/{book_id}", response_model=DeleteBookResponse)
async def delete_book(
    book_id: uuid.UUID,
    user_id: uuid.UUID = Depends(get_current_user_id),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    storage: StorageBackend = Depends(get_storage_dep),  # noqa: B008
) -> DeleteBookResponse:
    try:
        deleted = await delete_owned_book(
            session,
            book_id=book_id,
            user_id=user_id,
            storage=storage,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    if deleted is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Book not found.")
    await session.commit()
    return DeleteBookResponse(id=book_id, deleted=True)


@router.get("/{book_id}/cast", response_model=BookCastResponse)
async def get_book_cast(
    book_id: uuid.UUID,
    user_id: uuid.UUID | None = Depends(get_optional_user_id),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> BookCastResponse:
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

    chars = list(
        (
            await session.execute(
                select(Character)
                .where(Character.book_id == book_id)
                .options(selectinload(Character.assigned_voice))
                .order_by(Character.is_narrator.desc(), Character.line_count.desc())
            )
        ).scalars()
    )

    narrator_item: CharacterCastItemResponse | None = None
    cast_items: list[CharacterCastItemResponse] = []
    next_accent = 1
    for ch in chars:
        color_idx = 0 if ch.is_narrator else ((next_accent - 1) % 5) + 1
        if not ch.is_narrator:
            next_accent += 1
        item = CharacterCastItemResponse(
            id=ch.id,
            book_id=ch.book_id,
            canonical_name=ch.canonical_name,
            aliases=ch.aliases,
            line_count=ch.line_count,
            is_narrator=ch.is_narrator,
            bio_text=ch.bio_text,
            voice_design_prompt=ch.voice_design_prompt,
            vocal_traits_json=ch.vocal_traits_json,
            assigned_voice_id=ch.assigned_voice_id,
            assigned_voice_name=ch.assigned_voice.name if ch.assigned_voice else None,
            match_reason=ch.match_reason,
            accent_color_idx=color_idx,
        )
        if ch.is_narrator:
            narrator_item = item
        else:
            cast_items.append(item)

    return BookCastResponse(
        book_id=book.id,
        status=book.status,  # type: ignore[arg-type]
        narrator=narrator_item,
        characters=cast_items,
    )


@router.patch("/{book_id}/characters/{char_id}", response_model=CharacterCastItemResponse)
async def update_character_voice(
    book_id: uuid.UUID,
    char_id: uuid.UUID,
    body: UpdateCharacterVoiceRequest,
    user_id: uuid.UUID = Depends(get_current_user_id),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    storage: StorageBackend = Depends(get_storage_dep),  # noqa: B008
    tts_provider: TTSProvider = Depends(get_tts_provider_dep),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> CharacterCastItemResponse:
    book = await session.get(Book, book_id)
    if book is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Book not found.")
    if book.user_id != user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden.")
    if is_protected_sample_book(book):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Shared sample books cannot be recast.",
        )

    char = await session.get(Character, char_id)
    if char is None or char.book_id != book_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Character not found.")

    previous_voice_id = char.assigned_voice_id
    previous_design = char.voice_design_prompt
    voice_name = None
    if body.assigned_voice_id is not None:
        voice = await session.get(Voice, body.assigned_voice_id)
        if voice is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Voice not found.")
        char.assigned_voice_id = voice.id
        voice_name = voice.name
        char.match_reason = body.match_reason or f"Manually assigned to {voice.name}."
    if body.voice_design_prompt is not None:
        char.voice_design_prompt = body.voice_design_prompt
        if body.assigned_voice_id is None:
            char.assigned_voice_id = None
            char.match_reason = body.match_reason or "Auto Voice Design."

    assignment_changed = (
        char.assigned_voice_id != previous_voice_id
        or char.voice_design_prompt != previous_design
    )
    await session.flush()
    if assignment_changed and await character_has_rendered_audio(session, character_id=char.id):
        line_count = int(char.line_count or 0)
        est_gpu_s = max(1.0, line_count * 3.5 / 15.0)
        await enforce_daily_gpu_limit(session, user_id, settings, requested_gpu_seconds=est_gpu_s)
        try:
            await run_character_recast_job(
                session,
                character_id=char.id,
                storage=storage,
                tts_provider=tts_provider,
                settings=settings,
            )
        except BookProcessingStopped:
            await session.rollback()
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Book not found.",
            ) from None
        record_user_usage(user_id, gpu_seconds=est_gpu_s)

    await session.commit()
    await session.refresh(char)
    if voice_name is None and char.assigned_voice_id is not None:
        assigned = await session.get(Voice, char.assigned_voice_id)
        voice_name = assigned.name if assigned is not None else None

    return CharacterCastItemResponse(
        id=char.id,
        book_id=char.book_id,
        canonical_name=char.canonical_name,
        aliases=char.aliases,
        line_count=char.line_count,
        is_narrator=char.is_narrator,
        bio_text=char.bio_text,
        voice_design_prompt=char.voice_design_prompt,
        vocal_traits_json=char.vocal_traits_json,
        assigned_voice_id=char.assigned_voice_id,
        assigned_voice_name=voice_name,
        match_reason=char.match_reason,
        accent_color_idx=0 if char.is_narrator else 1,
    )


@router.get("/{book_id}/chapters/{chapter_id}/script", response_model=ChapterScriptResponse)
async def get_chapter_script(
    book_id: uuid.UUID,
    chapter_id: uuid.UUID,
    user_id: uuid.UUID | None = Depends(get_optional_user_id),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> ChapterScriptResponse:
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

    lines = list(
        (
            await session.execute(
                select(ScriptLine)
                .where(ScriptLine.chapter_id == chapter_id)
                .options(selectinload(ScriptLine.character))
                .order_by(ScriptLine.line_index.asc())
            )
        ).scalars()
    )
    return ChapterScriptResponse(
        book_id=book_id,
        chapter_id=chapter_id,
        chapter_index=chapter.chapter_index,
        title=chapter.title,
        lines=[
            ScriptLineResponse(
                id=sl.id,
                chapter_id=sl.chapter_id,
                line_index=sl.line_index,
                display_text=sl.display_text,
                spoken_text=sl.spoken_text,
                lang_hint=sl.lang_hint,  # type: ignore[arg-type]
                character_id=sl.character_id,
                speaker_name=sl.character.canonical_name if sl.character else "Narrator",
                is_narrator=sl.character.is_narrator if sl.character else True,
                style_prompt=sl.style_prompt,
                pause_after_ms=sl.pause_after_ms,
                scene_bgm_mood=sl.scene_bgm_mood,
                scene_ambience=sl.scene_ambience,
                sfx_cue=sl.sfx_cue_json,
                pronunciation_override=sl.pronunciation_override,
                clip_hash=sl.clip_hash,
                start_ms=sl.start_ms,
                end_ms=sl.end_ms,
            )
            for sl in lines
        ],
    )


@router.post("/{book_id}/render", response_model=BookResponse)
async def render_book(
    book_id: uuid.UUID,
    user_id: uuid.UUID = Depends(get_current_user_id),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    storage: StorageBackend = Depends(get_storage_dep),  # noqa: B008
    tts_provider: TTSProvider = Depends(get_tts_provider_dep),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> BookResponse:
    book = await session.get(Book, book_id)
    if book is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Book not found.")
    if book.user_id != user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden.")

    if book.status == "rendering" and book_has_running_task(book_id):
        refreshed_running = (
            await session.execute(
                select(Book).where(Book.id == book_id).options(selectinload(Book.chapters))
            )
        ).scalar_one()
        return await _serialize_book(refreshed_running, storage, viewer_user_id=user_id)

    line_count = int(
        (
            await session.execute(
                select(func.count(ScriptLine.id))
                .join(Chapter, ScriptLine.chapter_id == Chapter.id)
                .where(Chapter.book_id == book_id)
            )
        ).scalar_one()
        or 0
    )
    est_gpu_s = max(1.0, line_count * 3.5 / 15.0)
    if book.status != "rendering":
        await enforce_daily_gpu_limit(session, user_id, settings, requested_gpu_seconds=est_gpu_s)

    job = (
        await session.execute(
            select(Job)
            .where(
                Job.target_id == book_id,
                Job.job_type == "chapter_render",
                Job.status.in_(("queued", "running")),
            )
            .order_by(Job.created_at.desc())
        )
    ).scalars().first()
    if job is None:
        job = Job(user_id=user_id, job_type="chapter_render", target_id=book_id, status="queued")
        session.add(job)
        await session.flush()

    # Commit before rendering so a client timeout cannot roll back the job or book.
    engine = session.bind
    book.status = "rendering"
    await session.commit()
    if settings.job_execution_mode == "arq":
        await enqueue_arq_job(settings, "book_render_task", str(book_id), str(job.id))
    else:
        if engine is None:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Database engine unavailable.",
            )
        schedule_inline_book_render(
            engine=engine,
            book_id=book_id,
            job_id=job.id,
            storage=storage,
            settings=settings,
            tts_provider=tts_provider,
        )

    refreshed = (
        await session.execute(
            select(Book).where(Book.id == book_id).options(selectinload(Book.chapters))
        )
    ).scalar_one_or_none()
    if refreshed is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Book not found.")
    return await _serialize_book(refreshed, storage, viewer_user_id=user_id)


@router.get("/{book_id}/pronunciation-rules", response_model=list[PronunciationRuleResponse])
async def list_pronunciation_rules(
    book_id: uuid.UUID,
    user_id: uuid.UUID = Depends(get_current_user_id),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> list[PronunciationRuleResponse]:
    book = await session.get(Book, book_id)
    if book is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Book not found.")
    if book.user_id != user_id and not is_shared_demo_book(book):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden.")

    rules = list(
        (
            await session.execute(
                select(PronunciationRule).where(PronunciationRule.book_id == book_id)
            )
        ).scalars()
    )
    return [
        PronunciationRuleResponse(
            id=r.id,
            book_id=r.book_id,
            source_term=r.source_term,
            replacement_text=r.replacement_text,
            lang=r.lang,  # type: ignore[arg-type]
        )
        for r in rules
    ]


@router.post(
    "/{book_id}/pronunciation-rules",
    response_model=PronunciationRuleResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upsert_pronunciation_rule(
    book_id: uuid.UUID,
    body: PronunciationRuleRequest,
    user_id: uuid.UUID = Depends(get_current_user_id),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> PronunciationRuleResponse:
    book = await session.get(Book, book_id)
    if book is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Book not found.")
    if book.user_id != user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden.")

    existing = (
        await session.execute(
            select(PronunciationRule).where(
                PronunciationRule.book_id == book_id,
                PronunciationRule.source_term == body.source_term,
                PronunciationRule.lang == body.lang,
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        rule = PronunciationRule(
            book_id=book_id,
            source_term=body.source_term,
            replacement_text=body.replacement_text,
            lang=body.lang,
        )
        session.add(rule)
    else:
        rule = existing
        rule.replacement_text = body.replacement_text
    await session.commit()
    await session.refresh(rule)
    return PronunciationRuleResponse(
        id=rule.id,
        book_id=rule.book_id,
        source_term=rule.source_term,
        replacement_text=rule.replacement_text,
        lang=rule.lang,  # type: ignore[arg-type]
    )
