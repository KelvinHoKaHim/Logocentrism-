"""Async pipeline jobs shared by FastAPI eager execution and ARQ Redis workers (T3.3)."""

from __future__ import annotations

import asyncio
import threading
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import Depends
from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.config import Settings, get_settings
from app.db.models import (
    Book,
    Chapter,
    Character,
    Job,
    PronunciationRule,
    ScriptLine,
    Voice,
    VoiceEmotionClip,
)
from app.services.audio_master import ChapterSyncManifest, export_m4b, re_stitch_chapter
from app.services.book_delete import delete_book_storage
from app.services.book_metadata import enrich_book_metadata
from app.services.book_processing import (
    BookProcessingStopped,
    book_still_exists,
    ensure_book_active,
    is_book_cancelled,
    mark_book_cancelled,
    register_cancel_event,
)
from app.services.director.casting import auto_cast_book, extract_co_occurring_pairs
from app.services.director.fiction import direct_fiction_book
from app.services.director.nonfiction import direct_nonfiction_chapter
from app.services.director.soundscape import (
    available_ambience_tags,
    persisted_audio_drama_scene_tags,
)
from app.services.guardrails import estimate_book_cost
from app.services.offload import run_blocking
from app.services.parsers.control import ParseCancelled
from app.services.parsers.epub_parser import parse_epub
from app.services.parsers.pdf_parser import parse_pdf
from app.services.qwen_client import QwenClient
from app.services.splitter import PreSplitLine, PronunciationRuleItem, split_chapter_into_lines
from app.services.storage import (
    StorageBackend,
    clip_cache_key,
    get_storage_backend,
    voice_dataset_clip_key,
    voice_dataset_transcript_key,
    voice_emotion_key,
    voice_lora_key,
    voice_ref_wav_key,
)
from app.services.tts import (
    CachedClipResult,
    DoubaoTTSProvider,
    EdgeTTSProvider,
    EmotionClipConfig,
    LanguageRoutedTTSProvider,
    MockTTSProvider,
    RunPodGPTSoVITSProvider,
    RunPodVoxCPMProvider,
    TTSProvider,
    VoiceConfig,
    compute_clip_hash,
)
from app.services.tts.runpod_gptsovits import resolve_slot_and_speed
from app.services.tts.speech_prep import (
    cantonese_voice_design_prompt,
    delivery_for_book_mode,
    prepare_line_for_tts,
    speak_latin_runs_as_words,
    voice_supports_yue,
)
from app.services.voice_tagger import categorize_voice_sample


def get_storage_dep() -> StorageBackend:
    """Dependency returning configured StorageBackend."""
    return get_storage_backend()


DEFAULT_RENDER_LINE_CONCURRENCY = 3
MAX_RENDER_LINE_CONCURRENCY = 8


def render_line_concurrency_limit(settings: Settings) -> int:
    """Return a small bounded in-flight synthesis limit for chapter rendering."""
    try:
        value = int(settings.render_line_concurrency)
    except (TypeError, ValueError):
        value = DEFAULT_RENDER_LINE_CONCURRENCY
    if value < 1:
        return 1
    return min(value, MAX_RENDER_LINE_CONCURRENCY)


@dataclass(frozen=True)
class _PreparedLineSynth:
    """Immutable TTS inputs for one script line, captured before concurrent synthesis."""

    line_id: uuid.UUID
    line_index: int
    text_to_speak: str
    lang_for_tts: str
    voice_cfg: VoiceConfig
    style_for_tts: str
    emotion_slot: str | None
    speed_factor: float
    skip_hashes: frozenset[str]
    existing_clip_hash: str | None
    existing_clip_r2_key: str | None
    expected_hash: str


_PROGRESS_META_KEYS = (
    "tokens_used",
    "estimated_cost_usd",
    "estimated_gpu_seconds",
    "estimated_audio_seconds",
    "estimated_render_seconds",
    "cost_alert",
    "cost_alert_message",
    "stage_started_at",
)


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


async def _persist_progress(session: AsyncSession) -> None:
    """Flush render progress and commit it when the caller is not in session.begin()."""
    await session.flush()
    # session.begin() owns the transaction; committing here would close that block.
    if session.sync_session._trans_context_manager is None:
        await session.commit()


def _progress_meta(book: Book) -> dict[str, Any]:
    progress = book.progress_json or {}
    return {k: progress[k] for k in _PROGRESS_META_KEYS if k in progress}


async def _chapter_ready_counts(session: AsyncSession, book_id: uuid.UUID) -> tuple[int, int]:
    chapters = list(
        (await session.execute(select(Chapter).where(Chapter.book_id == book_id))).scalars()
    )
    total = len(chapters)
    done = sum(1 for chapter in chapters if chapter.status == "ready")
    return done, total


async def publish_book_render_progress(
    session: AsyncSession,
    book: Book,
    *,
    chapter: Chapter | None = None,
    current_line_index: int | None = None,
    lines_done: int | None = None,
    lines_total: int | None = None,
    phase: str = "synthesizing",
    chapters_done: int | None = None,
    chapters_total: int | None = None,
) -> dict[str, Any]:
    """Write live chapter/line render position and commit it for polling clients."""
    if chapters_done is None or chapters_total is None:
        counted_done, counted_total = await _chapter_ready_counts(session, book.id)
        if chapters_done is None:
            chapters_done = counted_done
        if chapters_total is None:
            chapters_total = counted_total
    payload: dict[str, Any] = {
        **_progress_meta(book),
        "stage": "rendering",
        "chapters_done": chapters_done,
        "chapters_total": chapters_total,
        "phase": phase,
    }
    if chapter is not None:
        payload["current_chapter_index"] = int(chapter.chapter_index)
        payload["current_chapter_title"] = chapter.title or ""
        payload["current_chapter_id"] = str(chapter.id)
    if current_line_index is not None:
        payload["current_line_index"] = int(current_line_index)
    if lines_done is not None:
        payload["lines_done"] = int(lines_done)
    if lines_total is not None:
        payload["lines_total"] = int(lines_total)
    book_lines_done, book_lines_total = await _book_clip_counts(session, book.id)
    payload["book_lines_done"] = book_lines_done
    payload["book_lines_total"] = book_lines_total
    book.progress_json = payload
    await _persist_progress(session)
    return payload


async def _book_clip_counts(session: AsyncSession, book_id: uuid.UUID) -> tuple[int, int]:
    total = int(
        (
            await session.execute(
                select(func.count(ScriptLine.id))
                .join(Chapter, ScriptLine.chapter_id == Chapter.id)
                .where(Chapter.book_id == book_id)
            )
        ).scalar_one()
        or 0
    )
    done = int(
        (
            await session.execute(
                select(func.count(ScriptLine.id))
                .join(Chapter, ScriptLine.chapter_id == Chapter.id)
                .where(
                    Chapter.book_id == book_id,
                    ScriptLine.clip_r2_key.is_not(None),
                )
            )
        ).scalar_one()
        or 0
    )
    return done, total


async def publish_book_direct_progress(
    session: AsyncSession,
    book: Book,
    update: dict[str, Any],
) -> dict[str, Any]:
    """Commit live directing position so polling clients can see chunk/line progress."""
    payload: dict[str, Any] = {
        **_progress_meta(book),
        "stage": "directing",
        "chapters_done": int(update.get("chapters_done") or 0),
        "chapters_total": int(update.get("chapters_total") or 0),
        "phase": str(update.get("phase") or "directing"),
    }
    for key in (
        "current_chapter_index",
        "current_chapter_title",
        "current_line_index",
        "lines_done",
        "lines_total",
        "book_lines_done",
        "book_lines_total",
        "characters_done",
        "characters_total",
        "cast_done",
        "cast_total",
    ):
        if key in update and update[key] is not None:
            payload[key] = update[key]
    book.progress_json = payload
    await _persist_progress(session)
    return payload


async def publish_book_parse_progress(
    session: AsyncSession,
    book: Book,
    update: dict[str, Any],
) -> dict[str, Any]:
    """Commit live parsing position so polling clients can see page/chapter work."""
    payload: dict[str, Any] = {
        **_progress_meta(book),
        "stage": "parsing",
        "phase": str(update.get("phase") or "reading_source"),
        "chapters_done": int(update.get("chapters_done") or 0),
        "chapters_total": int(update.get("chapters_total") or 0),
    }
    for key in (
        "pages_done",
        "pages_total",
        "items_done",
        "items_total",
        "current_chapter_index",
        "current_chapter_title",
    ):
        if key in update and update[key] is not None:
            payload[key] = update[key]
    if "stage_started_at" not in payload:
        payload["stage_started_at"] = _utc_now_iso()
    book.progress_json = payload
    await _persist_progress(session)
    return payload


async def _stop_if_book_deleted(
    session: AsyncSession,
    book: Book,
    storage: StorageBackend,
) -> Book:
    """Reload the book or clean leftover files after a mid-job delete."""
    try:
        return await ensure_book_active(session, book.id)
    except BookProcessingStopped:
        delete_book_storage(book, storage)
        raise


async def _run_parser_with_live_progress(
    session: AsyncSession,
    *,
    book: Book,
    storage: StorageBackend,
    parse_fn: Any,
    source_bytes: bytes,
    footnote_mode: Literal["skip", "inline"],
) -> Any:
    """Parse off the event loop while publishing real page/item progress."""
    loop = asyncio.get_running_loop()
    cancel_event = threading.Event()
    bind = session.bind
    if bind is None:
        raise RuntimeError("Database engine unavailable.")
    factory = async_sessionmaker(bind, expire_on_commit=False)
    book_id = book.id
    register_cancel_event(book_id, cancel_event)

    async def _publish_from_parser(update: dict[str, Any]) -> None:
        async with factory() as progress_session:
            if is_book_cancelled(book_id):
                cancel_event.set()
                return
            live_book = await progress_session.get(Book, book_id)
            if live_book is None:
                mark_book_cancelled(book_id)
                cancel_event.set()
                return
            await publish_book_parse_progress(progress_session, live_book, update)

    def _on_progress(update: dict[str, Any]) -> None:
        if cancel_event.is_set() or is_book_cancelled(book_id):
            cancel_event.set()
            raise ParseCancelled("Book parsing was cancelled.")
        future = asyncio.run_coroutine_threadsafe(_publish_from_parser(update), loop)
        future.result(timeout=15)
        if cancel_event.is_set() or is_book_cancelled(book_id):
            raise ParseCancelled("Book parsing was cancelled.")

    try:
        return await run_blocking(
            parse_fn,
            source_bytes,
            footnote_mode=footnote_mode,
            on_progress=_on_progress,
            cancel_event=cancel_event,
        )
    except ParseCancelled as exc:
        raise BookProcessingStopped(str(exc)) from exc
    finally:
        cancel_event.set()


async def _run_remote_pdf_parse_with_live_progress(
    session: AsyncSession,
    *,
    book: Book,
    storage: StorageBackend,
    settings: Settings,
    footnote_mode: Literal["skip", "inline"],
) -> Any:
    """Offload PDF parsing to Runpod while publishing page progress and honoring delete."""
    if not settings.runpod_pdf_parser_endpoint_id.strip():
        raise RuntimeError("PDF_PARSER_MODE=runpod requires RUNPOD_PDF_PARSER_ENDPOINT_ID.")
    from app.services.parsers.runpod_pdf_client import RunPodPDFParserClient

    cancel_event = threading.Event()
    bind = session.bind
    if bind is None:
        raise RuntimeError("Database engine unavailable.")
    factory = async_sessionmaker(bind, expire_on_commit=False)
    book_id = book.id
    register_cancel_event(book_id, cancel_event)

    async def _book_gone() -> bool:
        if cancel_event.is_set() or is_book_cancelled(book_id):
            cancel_event.set()
            return True
        async with factory() as progress_session:
            live_book = await progress_session.get(Book, book_id)
            if live_book is None:
                mark_book_cancelled(book_id)
                cancel_event.set()
                return True
        return False

    async def _on_parse_progress(pages_done: int, pages_total: int) -> None:
        if await _book_gone():
            raise ParseCancelled("Book parsing was cancelled.")
        phase = (
            "splitting_chapters"
            if pages_total > 0 and pages_done >= pages_total
            else "reading_source"
        )
        async with factory() as progress_session:
            if is_book_cancelled(book_id):
                cancel_event.set()
                raise ParseCancelled("Book parsing was cancelled.")
            live_book = await progress_session.get(Book, book_id)
            if live_book is None:
                mark_book_cancelled(book_id)
                cancel_event.set()
                raise ParseCancelled("Book parsing was cancelled.")
            await publish_book_parse_progress(
                progress_session,
                live_book,
                {
                    "phase": phase,
                    "pages_done": pages_done,
                    "pages_total": pages_total,
                    "chapters_done": 0,
                    "chapters_total": 0,
                },
            )

    pdf_client = RunPodPDFParserClient(
        api_key=settings.runpod_api_key,
        endpoint_id=settings.runpod_pdf_parser_endpoint_id,
        storage=storage,
        timeout_seconds=settings.runpod_pdf_parser_timeout_seconds,
    )
    try:
        if await _book_gone():
            raise ParseCancelled("Book parsing was cancelled.")
        return await pdf_client.parse_pdf_from_storage(
            book_id=book.id,
            source_r2_key=book.source_r2_key,
            footnote_mode=footnote_mode,
            on_progress=_on_parse_progress,
            should_stop=_book_gone,
        )
    except ParseCancelled as exc:
        raise BookProcessingStopped(str(exc)) from exc
    finally:
        cancel_event.set()


def _doubao_provider(settings: Settings) -> DoubaoTTSProvider:
    return DoubaoTTSProvider(
        api_key=settings.doubao_api_key,
        base_url=settings.doubao_base_url,
        model=settings.doubao_model,
    )


def _gptsovits_provider(
    settings: Settings,
    *,
    require_endpoint: bool = False,
) -> RunPodGPTSoVITSProvider:
    endpoint_id = (settings.runpod_tts_endpoint_id or "").strip()
    if require_endpoint and not endpoint_id:
        raise RuntimeError(
            "Cantonese synthesis requires RUNPOD_TTS_ENDPOINT_ID pointing at the "
            "live GPT-SoVITS Serverless endpoint."
        )
    return RunPodGPTSoVITSProvider(
        api_key=settings.runpod_api_key,
        endpoint_id=endpoint_id,
        storage=get_storage_backend(settings),
        model_version=settings.tts_model_version,
        webhook_base_url=settings.public_webhook_base_url,
    )


def _voxcpm_provider(settings: Settings) -> RunPodVoxCPMProvider:
    endpoint_id = (settings.runpod_voxcpm_endpoint_id or "").strip()
    if not endpoint_id:
        raise RuntimeError(
            "TTS_PROVIDER=runpod_voxcpm requires RUNPOD_VOXCPM_ENDPOINT_ID pointing at a "
            "new VoxCPM Serverless endpoint. Refusing to reuse RUNPOD_TTS_ENDPOINT_ID "
            "(live GPT-SoVITS)."
        )
    return RunPodVoxCPMProvider(
        api_key=settings.runpod_api_key,
        endpoint_id=endpoint_id,
        storage=get_storage_backend(settings),
        model_version=settings.tts_model_version,
        webhook_base_url=settings.public_webhook_base_url,
    )


def resolve_tts_provider(
    settings: Settings,
    *,
    tts_engine: str | None = None,
) -> TTSProvider:
    """Select a TTS provider without silently switching the live GPT-SoVITS worker.

    Process-wide TTS_PROVIDER=mock always wins (local vertical slice).
    TTS_PROVIDER=runpod and runpod_gptsovits keep the live GPT-SoVITS RunPod worker.
    TTS_PROVIDER=runpod_voxcpm keeps English and Mandarin on VoxCPM and sends
    Cantonese lines to GPT-SoVITS.
    book.tts_engine=doubao_pro selects Doubao when not in mock mode.
    """
    if settings.tts_provider == "mock":
        return MockTTSProvider()
    if settings.tts_provider == "edge":
        return EdgeTTSProvider()
    if tts_engine == "doubao_pro" or settings.tts_provider == "doubao":
        return _doubao_provider(settings)
    if settings.tts_provider in {"runpod", "runpod_gptsovits"}:
        return _gptsovits_provider(settings)
    if settings.tts_provider == "runpod_voxcpm":
        return LanguageRoutedTTSProvider(
            default=_voxcpm_provider(settings),
            cantonese=_gptsovits_provider(settings, require_endpoint=True),
        )
    return MockTTSProvider()


def get_tts_provider_dep(
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> TTSProvider:
    """Dependency returning configured TTSProvider (mock by default)."""
    return resolve_tts_provider(settings)


def _prepare_line_synth(
    sl: ScriptLine,
    *,
    book: Book | None,
    fallback_voice: Voice,
    settings: Settings,
) -> _PreparedLineSynth:
    """Resolve spoken text, voice, style, language, emotion, and speed for one line."""
    voice = (
        sl.character.assigned_voice
        if sl.character is not None and sl.character.assigned_voice is not None
        else fallback_voice
    )
    voice_cfg = build_voice_config(voice, settings)
    raw_spoken = (sl.pronunciation_override or sl.spoken_text).strip()
    primary_lang = book.primary_lang if book is not None else "en"
    cantonese_register = book.cantonese_register if book is not None else None
    book_mode = book.mode if book is not None else None
    directed_style, emotion_slot, speed_factor = delivery_for_book_mode(
        book_mode=book_mode,
        style_prompt=sl.style_prompt,
        emotion_slot=sl.emotion_slot,
        speed_factor=sl.speed_factor,
        source_text=raw_spoken,
    )
    text_to_speak, lang_for_tts, style_for_tts = prepare_line_for_tts(
        spoken_text=raw_spoken,
        style_prompt=directed_style,
        lang_hint=sl.lang_hint,
        primary_lang=primary_lang,
        cantonese_register=cantonese_register,
        book_mode=book_mode,
    )
    assigned = sl.character.assigned_voice if sl.character is not None else None
    needs_yue_design = (
        primary_lang == "yue"
        and lang_for_tts == "yue"
        and (
            sl.character is not None
            and (
                sl.character.assigned_voice_id is None
                or (assigned is not None and not voice_supports_yue(assigned.profile_json))
            )
        )
    )
    if sl.character is not None and (sl.character.assigned_voice_id is None or needs_yue_design):
        traits = sl.character.vocal_traits_json or {}
        design = sl.character.voice_design_prompt
        if primary_lang == "yue":
            design = cantonese_voice_design_prompt(
                existing=design,
                gender=str(traits.get("gender") or "") or None,
                age_group=str(traits.get("age_group") or "") or None,
            )
        voice_cfg = voice_cfg.model_copy(
            update={
                "model_type": "voice_design",
                "voice_design_prompt": design,
                "ref_wav_r2_key": None,
                "lora_r2_key": None,
                "lora_version": 0,
            }
        )
    expected_hash = compute_clip_hash(
        spoken_text=text_to_speak,
        voice_id=voice_cfg.voice_id,
        lora_version=voice_cfg.lora_version,
        style_prompt=style_for_tts,
        model_version=voice_cfg.model_version,
    )
    skip_hashes = {expected_hash}
    if lang_for_tts == "yue":
        # Keep already-rendered clips whose hash was computed before
        # Cantonese synthesis text was converted to traditional characters.
        legacy_text = speak_latin_runs_as_words(raw_spoken.strip())
        skip_hashes.add(
            compute_clip_hash(
                spoken_text=legacy_text,
                voice_id=voice_cfg.voice_id,
                lora_version=voice_cfg.lora_version,
                style_prompt=style_for_tts,
                model_version=voice_cfg.model_version,
            )
        )
    return _PreparedLineSynth(
        line_id=sl.id,
        line_index=sl.line_index,
        text_to_speak=text_to_speak,
        lang_for_tts=lang_for_tts,
        voice_cfg=voice_cfg,
        style_for_tts=style_for_tts,
        emotion_slot=emotion_slot,
        speed_factor=speed_factor,
        skip_hashes=frozenset(skip_hashes),
        existing_clip_hash=sl.clip_hash,
        existing_clip_r2_key=sl.clip_r2_key,
        expected_hash=expected_hash,
    )


async def _existing_line_clip_reusable(
    prepared: _PreparedLineSynth,
    storage: StorageBackend,
) -> tuple[str, str] | None:
    """Return a reusable clip hash/key from the line record or deterministic storage cache."""
    candidates: list[tuple[str, str]] = []
    if (
        prepared.existing_clip_r2_key
        and prepared.existing_clip_hash
        and prepared.existing_clip_hash in prepared.skip_hashes
    ):
        candidates.append((prepared.existing_clip_hash, prepared.existing_clip_r2_key))
    for clip_hash in prepared.skip_hashes:
        candidates.append((clip_hash, clip_cache_key(clip_hash)))
    seen: set[str] = set()
    for clip_hash, clip_r2_key in candidates:
        if clip_r2_key in seen:
            continue
        seen.add(clip_r2_key)
        if await run_blocking(storage.object_exists, clip_r2_key):
            return clip_hash, clip_r2_key
    return None


def _clip_result_without_wav(result: CachedClipResult) -> CachedClipResult:
    """Keep clip identity for DB writes and drop WAV bytes before mixing reloads them."""
    return CachedClipResult(
        clip_hash=result.clip_hash,
        r2_key=result.r2_key,
        wav_bytes=b"",
        cache_hit=result.cache_hit,
    )


async def _synthesize_prepared_lines(
    *,
    prepared_lines: list[_PreparedLineSynth],
    tts_provider: TTSProvider,
    storage: StorageBackend,
    concurrency: int,
) -> AsyncIterator[tuple[list[_PreparedLineSynth], CachedClipResult]]:
    """Yield finished line groups as bounded concurrent synthesis completes.

    Identical clip hashes share one in-flight synthesis so cache semantics stay
    the same as the sequential path. Mixing later still walks original line_index
    order. The caller writes clip records on the request session; synthesis tasks
    never touch that session.
    """
    if not prepared_lines:
        return

    semaphore = asyncio.Semaphore(concurrency)
    lines_by_hash: dict[str, list[_PreparedLineSynth]] = {}
    for prepared in prepared_lines:
        lines_by_hash.setdefault(prepared.expected_hash, []).append(prepared)

    async def _synthesize_one(prepared: _PreparedLineSynth) -> CachedClipResult:
        async with semaphore:
            return await tts_provider.synthesize_cached(
                text=prepared.text_to_speak,
                lang=prepared.lang_for_tts,
                voice_config=prepared.voice_cfg,
                style_prompt=prepared.style_for_tts,
                storage=storage,
                emotion_slot=prepared.emotion_slot,
                speed_factor=prepared.speed_factor,
            )

    hash_tasks: dict[str, asyncio.Task[CachedClipResult]] = {
        clip_hash: asyncio.create_task(
            _synthesize_one(group[0]),
            name=f"synth-line-{group[0].line_index}",
        )
        for clip_hash, group in lines_by_hash.items()
    }
    pending = set(hash_tasks.values())
    task_hash = {task: clip_hash for clip_hash, task in hash_tasks.items()}
    try:
        while pending:
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            failure: BaseException | None = None
            finished_ok: list[asyncio.Task[CachedClipResult]] = []
            for task in done:
                if task.cancelled():
                    failure = failure or RuntimeError("Line synthesis was cancelled.")
                    continue
                exc = task.exception()
                if exc is not None:
                    failure = failure or exc
                    continue
                finished_ok.append(task)
            for task in finished_ok:
                clip_hash = task_hash[task]
                yield lines_by_hash[clip_hash], _clip_result_without_wav(task.result())
            if failure is not None:
                for task in pending:
                    task.cancel()
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)
                    for task in pending:
                        if task.cancelled() or task.exception() is not None:
                            continue
                        clip_hash = task_hash[task]
                        yield lines_by_hash[clip_hash], _clip_result_without_wav(task.result())
                raise failure
    finally:
        leftover = [task for task in hash_tasks.values() if not task.done()]
        for task in leftover:
            task.cancel()
        if leftover:
            await asyncio.gather(*leftover, return_exceptions=True)


def provider_for_book(
    settings: Settings,
    tts_engine: str | None,
    fallback: TTSProvider,
) -> TTSProvider:
    """Honor book.tts_engine=doubao_pro without overriding mock or language routing."""
    if settings.tts_provider == "mock":
        return fallback
    if tts_engine == "doubao_pro":
        return _doubao_provider(settings)
    return fallback


def get_qwen_client_dep(settings: Settings | None = None) -> QwenClient | None:
    """Return QwenClient when LLM_MODE is qwen or openrouter, else None for local mock mode."""
    cfg = settings or get_settings()
    if cfg.llm_mode in {"qwen", "openrouter"}:
        return QwenClient(settings=cfg)
    return None


def build_voice_config(voice: Voice, settings: Settings) -> VoiceConfig:
    profile = voice.profile_json or {}
    langs = profile.get("languages_detected") or []
    clips = [
        EmotionClipConfig(
            slot=clip.slot,
            r2_wav_key=clip.r2_wav_key,
            ref_text=clip.ref_text,
            ref_lang=clip.ref_lang,
        )
        for clip in getattr(voice, "emotion_clips", []) or []
    ]
    return VoiceConfig(
        voice_id=voice.id,
        name=voice.name,
        model_type=voice.model_type,
        ref_wav_r2_key=voice.ref_wav_r2_key,
        lora_r2_key=voice.lora_r2_key,
        lora_version=voice.lora_version,
        voice_design_prompt=voice.voice_design_prompt,
        gpt_ckpt_r2_key=voice.gpt_ckpt_r2_key,
        sovits_pth_r2_key=voice.sovits_pth_r2_key,
        emotion_clips=clips,
        ref_text=next((c.ref_text for c in clips if c.slot == "neutral"), "")
        or (clips[0].ref_text if clips else ""),
        ref_lang=next((c.ref_lang for c in clips if c.slot == "neutral"), None)
        or (clips[0].ref_lang if clips else None),
        model_version=settings.tts_model_version,
        gender=str(profile.get("gender") or "") or None,
        primary_lang=str(langs[0]) if langs else None,
    )


async def run_voice_tag_job(
    session: AsyncSession,
    *,
    voice_id: uuid.UUID,
    raw_r2_key: str,
    lang_hint: Literal["en", "zh", "yue"],
    ref_text: str,
    storage: StorageBackend,
    qwen_client: QwenClient | None,
    settings: Settings,
    job_id: uuid.UUID | None = None,
) -> Voice:
    voice = await session.get(Voice, voice_id)
    if voice is None:
        raise ValueError(f"Voice not found: {voice_id}")
    job = await session.get(Job, job_id) if job_id else None
    if job is not None:
        job.status = "running"

    try:
        audio_bytes = storage.get_bytes(raw_r2_key)
        profile = await categorize_voice_sample(
            audio_bytes,
            lang_hint=lang_hint,
            qwen_client=qwen_client,
            llm_mode=settings.llm_mode,
        )
        voice.profile_json = profile.model_dump()

        from app.services.lora_dataset import replace_voice_dataset_clips
        from app.services.voice_tagger import (
            build_voice_dataset_clips,
            extract_clean_reference_clip,
            transcribe_reference_clip,
        )

        detected_lang: Literal["en", "zh", "yue"] = (
            profile.languages_detected[0] if profile.languages_detected else lang_hint
        )
        duration_ms = 5000
        extracted_wav: bytes | None = None
        dataset_clips: list[tuple[bytes, int]] = []
        ref_key = voice_ref_wav_key(voice.id)
        clip_key = raw_r2_key
        try:
            extracted_wav, duration_ms, dataset_clips = build_voice_dataset_clips(audio_bytes)
            storage.put_bytes(ref_key, extracted_wav, content_type="audio/wav")
            voice.ref_wav_r2_key = ref_key
            clip_key = ref_key
            emotion_key = voice_emotion_key(voice.id, "neutral")
            storage.put_bytes(emotion_key, extracted_wav, content_type="audio/wav")
            clip_key = emotion_key
        except Exception:
            try:
                extracted_wav, duration_ms = extract_clean_reference_clip(audio_bytes)
                dataset_clips = [(extracted_wav, duration_ms)]
                storage.put_bytes(ref_key, extracted_wav, content_type="audio/wav")
                voice.ref_wav_r2_key = ref_key
                clip_key = ref_key
                emotion_key = voice_emotion_key(voice.id, "neutral")
                storage.put_bytes(emotion_key, extracted_wav, content_type="audio/wav")
                clip_key = emotion_key
            except Exception:
                voice.ref_wav_r2_key = voice.ref_wav_r2_key or raw_r2_key
                clip_key = voice.ref_wav_r2_key or raw_r2_key

        if ref_text.strip():
            final_text = ref_text.strip()
            final_lang: Literal["en", "zh", "yue"] = lang_hint
        elif extracted_wav is not None:
            tx, tx_lang = await transcribe_reference_clip(
                extracted_wav,
                lang_hint=detected_lang,
                qwen_client=qwen_client,
                llm_mode=settings.llm_mode,
            )
            final_text = tx.strip() or "Auto-extracted reference clip."
            final_lang = tx_lang
        else:
            final_text = "Auto-extracted reference clip."
            final_lang = detected_lang

        existing_clip = (
            await session.execute(
                select(VoiceEmotionClip).where(
                    VoiceEmotionClip.voice_id == voice.id,
                    VoiceEmotionClip.slot == "neutral",
                )
            )
        ).scalar_one_or_none()
        if existing_clip is None:
            session.add(
                VoiceEmotionClip(
                    voice_id=voice.id,
                    slot="neutral",
                    r2_wav_key=clip_key,
                    ref_text=final_text,
                    ref_lang=final_lang,
                    duration_ms=duration_ms,
                )
            )
        else:
            existing_clip.r2_wav_key = clip_key
            existing_clip.ref_text = final_text
            existing_clip.ref_lang = final_lang
            existing_clip.duration_ms = duration_ms

        if dataset_clips:
            transcripts = [final_text.strip()]
            for sample_wav, _sample_ms in dataset_clips[1:]:
                tx, _tx_lang = await transcribe_reference_clip(
                    sample_wav,
                    lang_hint=final_lang,
                    qwen_client=qwen_client,
                    llm_mode=settings.llm_mode,
                )
                transcripts.append(tx.strip() or "Training voice sample.")
            replace_voice_dataset_clips(
                storage,
                voice.id,
                [wav for wav, _ms in dataset_clips],
                transcripts,
            )
        else:
            clip0 = voice_dataset_clip_key(voice.id, 0)
            if storage.object_exists(clip0) and final_text.strip():
                storage.put_bytes(
                    voice_dataset_transcript_key(voice.id, 0),
                    final_text.strip().encode("utf-8"),
                    content_type="text/plain",
                )

        if job is not None:
            job.status = "succeeded"
        await session.flush()
        return voice
    except Exception as exc:
        if job is not None:
            job.status = "failed"
            job.error_message = str(exc)
            await session.flush()
        raise


async def run_voice_train_job(
    session: AsyncSession,
    *,
    voice_id: uuid.UUID,
    settings: Settings,
    job_id: uuid.UUID | None = None,
    storage: StorageBackend | None = None,
) -> Voice:
    voice = await session.get(Voice, voice_id)
    if voice is None:
        raise ValueError(f"Voice not found: {voice_id}")
    job = await session.get(Job, job_id) if job_id else None
    backend = storage or get_storage_backend(settings)
    from app.services.lora_dataset import (
        ensure_dataset_clip_transcripts,
        expand_long_dataset_clips,
    )
    from app.services.voice_tagger import transcribe_reference_clip

    lang_hint: Literal["en", "zh", "yue"] = "en"
    profile = voice.profile_json or {}
    langs = profile.get("languages_detected") or []
    if langs and langs[0] in {"en", "zh", "yue"}:
        lang_hint = langs[0]
    qwen_client = get_qwen_client_dep(settings)

    async def _transcribe(wav_bytes: bytes) -> tuple[str, Literal["en", "zh", "yue"]]:
        return await transcribe_reference_clip(
            wav_bytes,
            lang_hint=lang_hint,
            qwen_client=qwen_client,
            llm_mode=settings.llm_mode,
        )

    if not voice.is_starter:
        expand_long_dataset_clips(backend, voice.id)

    await ensure_dataset_clip_transcripts(
        backend,
        voice.id,
        transcribe=_transcribe,
        lang_hint=lang_hint,
    )

    if settings.tts_provider == "mock":
        voice.model_type = "lora_voxcpm2"
        voice.training_status = "ready"
        voice.lora_version = max(1, voice.lora_version + 1)
        voice.lora_r2_key = voice_lora_key(voice.id, voice.lora_version)
        if job is not None:
            job.status = "succeeded"
    else:
        voice.training_status = "queued"
        if job is not None:
            job.status = "queued"
        if job_id is None:
            raise ValueError("LoRA training requires a job id.")
        from app.services.tts.runpod_voxcpm import (
            LoraTrainingDispatchError,
            dispatch_lora_training_job,
            next_lora_version,
        )

        try:
            await dispatch_lora_training_job(
                voice_id=voice.id,
                job_id=job_id,
                settings=settings,
                lora_version=next_lora_version(voice.lora_version),
            )
        except LoraTrainingDispatchError as exc:
            voice.training_status = "failed"
            if job is not None:
                job.status = "failed"
                job.error_message = str(exc)
            await session.flush()
            raise
        voice.training_status = "training"
        if job is not None:
            job.status = "running"

    await session.flush()
    return voice


async def run_book_direct_job(
    session: AsyncSession,
    *,
    book_id: uuid.UUID,
    storage: StorageBackend,
    qwen_client: QwenClient | None,
    settings: Settings,
    job_id: uuid.UUID | None = None,
) -> Book:
    book = await session.get(Book, book_id)
    if book is None:
        raise BookProcessingStopped(f"Book {book_id} was deleted.")
    job = await session.get(Job, job_id) if job_id else None
    if job is not None:
        job.status = "running"

    try:
        book = await _stop_if_book_deleted(session, book, storage)
        book.status = "parsing"
        book.progress_json = {
            "stage": "parsing",
            "phase": "reading_source",
            "chapters_done": 0,
            "chapters_total": 0,
            "stage_started_at": _utc_now_iso(),
        }
        await _persist_progress(session)

        footnote_mode: Literal["skip", "inline"] = (
            "inline" if book.settings_json.get("footnote_mode") == "inline" else "skip"
        )
        if book.source_format == "pdf" and settings.pdf_parser_mode == "runpod":
            parsed = await _run_remote_pdf_parse_with_live_progress(
                session,
                book=book,
                storage=storage,
                settings=settings,
                footnote_mode=footnote_mode,
            )
        else:
            source_bytes = await run_blocking(storage.get_bytes, book.source_r2_key)
            parse_fn = parse_epub if book.source_format == "epub" else parse_pdf
            parsed = await _run_parser_with_live_progress(
                session,
                book=book,
                storage=storage,
                parse_fn=parse_fn,
                source_bytes=source_bytes,
                footnote_mode=footnote_mode,
            )
        book = await _stop_if_book_deleted(session, book, storage)

        await publish_book_parse_progress(
            session,
            book,
            {
                "phase": "metadata",
                "chapters_done": len(parsed.chapters),
                "chapters_total": len(parsed.chapters),
                **(
                    {
                        "pages_done": book.progress_json.get("pages_done"),
                        "pages_total": book.progress_json.get("pages_total"),
                    }
                    if book.progress_json.get("pages_total")
                    else {}
                ),
                **(
                    {
                        "items_done": book.progress_json.get("items_done"),
                        "items_total": book.progress_json.get("items_total"),
                    }
                    if book.progress_json.get("items_total")
                    else {}
                ),
            },
        )
        await enrich_book_metadata(
            book,
            storage=storage,
            settings=settings,
            parsed=parsed,
        )
        book = await _stop_if_book_deleted(session, book, storage)

        # Clear any prior directing output cleanly if re-run
        await session.execute(delete(Chapter).where(Chapter.book_id == book.id))
        await session.execute(delete(Character).where(Character.book_id == book.id))
        await session.flush()

        db_rules = list(
            (
                await session.execute(
                    select(PronunciationRule).where(PronunciationRule.book_id == book.id)
                )
            ).scalars()
        )
        rule_items = [
            PronunciationRuleItem(
                source_term=r.source_term,
                replacement_text=r.replacement_text,
                lang=r.lang,  # type: ignore[arg-type]
            )
            for r in db_rules
        ]

        primary_lang: Literal["en", "zh", "yue"] = book.primary_lang  # type: ignore[assignment]
        cantonese_reg: Literal["literary_yue", "adapted_yue"] = (
            "adapted_yue" if book.cantonese_register == "adapted_yue" else "literary_yue"
        )

        chapters_by_idx: dict[int, Chapter] = {}
        presplit_by_idx: dict[int, list[PreSplitLine]] = {}
        parse_chapters_total = len(parsed.chapters)
        for parsed_ch in parsed.chapters:
            book = await _stop_if_book_deleted(session, book, storage)
            await publish_book_parse_progress(
                session,
                book,
                {
                    "phase": "splitting_sentences",
                    "chapters_done": parsed_ch.chapter_index,
                    "chapters_total": parse_chapters_total,
                    "current_chapter_index": parsed_ch.chapter_index,
                    "current_chapter_title": parsed_ch.title,
                    **(
                        {
                            "pages_done": (book.progress_json or {}).get("pages_done"),
                            "pages_total": (book.progress_json or {}).get("pages_total"),
                        }
                        if (book.progress_json or {}).get("pages_total")
                        else {}
                    ),
                    **(
                        {
                            "items_done": (book.progress_json or {}).get("items_done"),
                            "items_total": (book.progress_json or {}).get("items_total"),
                        }
                        if (book.progress_json or {}).get("items_total")
                        else {}
                    ),
                },
            )
            ch = Chapter(
                book_id=book.id,
                chapter_index=parsed_ch.chapter_index,
                title=parsed_ch.title,
                heading_path=parsed_ch.heading_path,
                status="pending",
            )
            session.add(ch)
            await session.flush()
            chapters_by_idx[parsed_ch.chapter_index] = ch
            presplit_by_idx[parsed_ch.chapter_index] = await run_blocking(
                split_chapter_into_lines,
                parsed_ch.paragraphs or parsed_ch.text,
                primary_lang=primary_lang,
                pronunciation_rules=rule_items,
            )
            book = await _stop_if_book_deleted(session, book, storage)
            await publish_book_parse_progress(
                session,
                book,
                {
                    "phase": "splitting_sentences",
                    "chapters_done": parsed_ch.chapter_index + 1,
                    "chapters_total": parse_chapters_total,
                    "current_chapter_index": parsed_ch.chapter_index,
                    "current_chapter_title": parsed_ch.title,
                    **(
                        {
                            "pages_done": (book.progress_json or {}).get("pages_done"),
                            "pages_total": (book.progress_json or {}).get("pages_total"),
                        }
                        if (book.progress_json or {}).get("pages_total")
                        else {}
                    ),
                    **(
                        {
                            "items_done": (book.progress_json or {}).get("items_done"),
                            "items_total": (book.progress_json or {}).get("items_total"),
                        }
                        if (book.progress_json or {}).get("items_total")
                        else {}
                    ),
                },
            )

        total_chapters = len(chapters_by_idx)
        total_direct_lines = sum(len(lines) for lines in presplit_by_idx.values())
        book.status = "directing"
        book.progress_json = {
            "stage": "directing",
            "chapters_done": 0,
            "chapters_total": total_chapters,
            "book_lines_done": 0,
            "book_lines_total": total_direct_lines,
            "phase": "directing",
            "stage_started_at": _utc_now_iso(),
        }
        await _persist_progress(session)

        char_rows_by_name: dict[str, Character] = {}
        co_seq_list: list[list[uuid.UUID]] = []

        if book.mode == "nonfiction":
            narrator = Character(
                book_id=book.id,
                canonical_name="Narrator",
                aliases=[],
                line_count=0,
                is_narrator=True,
                bio_text="Primary non-fiction narrator.",
                vocal_traits_json={"delivery_style": "editorial_narrator"},
            )
            session.add(narrator)
            await session.flush()
            char_rows_by_name["Narrator"] = narrator
            await publish_book_direct_progress(
                session,
                book,
                {
                    "chapters_done": 0,
                    "chapters_total": total_chapters,
                    "book_lines_done": 0,
                    "book_lines_total": total_direct_lines,
                    "phase": "directing",
                    "characters_done": 1,
                    "characters_total": 1,
                },
            )

            total_lines = 0
            directed_lines_done = 0
            for idx, ch in sorted(chapters_by_idx.items()):
                book = await _stop_if_book_deleted(session, book, storage)
                lines = presplit_by_idx[idx]
                await publish_book_direct_progress(
                    session,
                    book,
                    {
                        "chapters_done": idx,
                        "chapters_total": total_chapters,
                        "current_chapter_index": idx,
                        "current_chapter_title": ch.title,
                        "lines_done": 0,
                        "lines_total": len(lines),
                        "book_lines_done": directed_lines_done,
                        "book_lines_total": total_direct_lines,
                        "phase": "directing",
                    },
                )

                async def _on_nonfiction_progress(
                    update: dict[str, Any],
                    *,
                    chapter_index: int = idx,
                    chapter_title: str = ch.title,
                    chapter_line_count: int = len(lines),
                    lines_already_done: int = directed_lines_done,
                    live_book: Book = book,
                ) -> None:
                    live_book = await _stop_if_book_deleted(session, live_book, storage)
                    await publish_book_direct_progress(
                        session,
                        live_book,
                        {
                            "chapters_done": chapter_index,
                            "chapters_total": total_chapters,
                            "current_chapter_index": chapter_index,
                            "current_chapter_title": chapter_title,
                            "lines_done": int(update.get("lines_done") or 0),
                            "lines_total": chapter_line_count,
                            "current_line_index": update.get("current_line_index"),
                            "book_lines_done": lines_already_done
                            + int(update.get("lines_done") or 0),
                            "book_lines_total": total_direct_lines,
                            "phase": "directing",
                        },
                    )

                directed = await direct_nonfiction_chapter(
                    lines,
                    heading_breadcrumb=ch.heading_path or ch.title,
                    footnote_mode=footnote_mode,
                    qwen_client=qwen_client,
                    llm_mode=settings.llm_mode,
                    on_progress=_on_nonfiction_progress,
                )
                book = await _stop_if_book_deleted(session, book, storage)
                line_by_idx = {ln.line_index: ln for ln in lines}
                kept_index = 0
                for d in directed:
                    if footnote_mode == "skip" and d.skip_footnote:
                        continue
                    src = line_by_idx[d.line_index]
                    nf_style, nf_slot, nf_speed = delivery_for_book_mode(
                        book_mode="nonfiction",
                        style_prompt=d.style_prompt,
                        source_text=src.display_text,
                    )
                    session.add(
                        ScriptLine(
                            chapter_id=ch.id,
                            line_index=kept_index,
                            display_text=src.display_text,
                            spoken_text=src.spoken_text,
                            lang_hint=src.lang_hint,
                            character_id=narrator.id,
                            style_prompt=nf_style,
                            emotion_slot=nf_slot or "neutral",
                            speed_factor=nf_speed,
                            pause_after_ms=d.pause_after_ms,
                        )
                    )
                    kept_index += 1
                    total_lines += 1
                    if kept_index % 100 == 0:
                        await session.flush()
                        await _persist_progress(session)
                ch.status = "directed"
                directed_lines_done += len(lines)
                await publish_book_direct_progress(
                    session,
                    book,
                    {
                        "chapters_done": idx + 1,
                        "chapters_total": total_chapters,
                        "current_chapter_index": idx,
                        "current_chapter_title": ch.title,
                        "lines_done": len(lines),
                        "lines_total": len(lines),
                        "book_lines_done": directed_lines_done,
                        "book_lines_total": total_direct_lines,
                        "phase": "directing",
                    },
                )
            narrator.line_count = total_lines
            await publish_book_direct_progress(
                session,
                book,
                {
                    "chapters_done": total_chapters,
                    "chapters_total": total_chapters,
                    "book_lines_done": total_direct_lines,
                    "book_lines_total": total_direct_lines,
                    "phase": "bios",
                    "characters_done": 1,
                    "characters_total": 1,
                },
            )
        else:
            chapter_inputs = [
                (idx, chapters_by_idx[idx].title, presplit_by_idx[idx])
                for idx in sorted(chapters_by_idx)
            ]
            live_ambience = await run_blocking(available_ambience_tags, storage)

            async def _on_fiction_progress(update: dict[str, Any]) -> None:
                await _stop_if_book_deleted(session, book, storage)
                await publish_book_direct_progress(session, book, update)

            fic_result = await direct_fiction_book(
                chapter_inputs,
                primary_lang=primary_lang,
                cantonese_register=cantonese_reg,
                qwen_client=qwen_client,
                llm_mode=settings.llm_mode,
                available_ambience=live_ambience,
                on_progress=_on_fiction_progress,
            )

            bios_total = len(fic_result.characters)
            for bio_index, spec in enumerate(fic_result.characters):
                book = await _stop_if_book_deleted(session, book, storage)
                char_row = Character(
                    book_id=book.id,
                    canonical_name=spec.canonical_name,
                    aliases=spec.aliases,
                    line_count=spec.line_count,
                    is_narrator=spec.is_narrator,
                    bio_text=spec.bio_text,
                    voice_design_prompt=spec.voice_design_prompt,
                    vocal_traits_json=spec.vocal_traits_json,
                )
                session.add(char_row)
                await session.flush()
                char_rows_by_name[spec.canonical_name] = char_row
                await publish_book_direct_progress(
                    session,
                    book,
                    {
                        "chapters_done": total_chapters,
                        "chapters_total": total_chapters,
                        "book_lines_done": total_direct_lines,
                        "book_lines_total": total_direct_lines,
                        "phase": "bios",
                        "characters_done": bio_index + 1,
                        "characters_total": bios_total,
                    },
                )

            for idx, ch in sorted(chapters_by_idx.items()):
                ch.rolling_summary = fic_result.chapter_summaries.get(idx)
                line_by_idx = {ln.line_index: ln for ln in presplit_by_idx[idx]}
                ch_char_seq: list[uuid.UUID] = []
                for d in fic_result.chapter_lines.get(idx, []):
                    src = line_by_idx[d.line_index]
                    char_row = char_rows_by_name.get(d.speaker) or char_rows_by_name["Narrator"]
                    ch_char_seq.append(char_row.id)
                    fic_slot, fic_speed = resolve_slot_and_speed(d.style_prompt)
                    scene_bgm_mood, scene_ambience = persisted_audio_drama_scene_tags(
                        soundscape_mode=book.soundscape_mode,
                        scene_bgm_mood=d.scene_bgm_mood,
                        scene_ambience=d.scene_ambience,
                        available_ambience=live_ambience,
                    )
                    session.add(
                        ScriptLine(
                            chapter_id=ch.id,
                            line_index=d.line_index,
                            display_text=src.display_text,
                            spoken_text=d.spoken_text_override or src.spoken_text,
                            lang_hint=src.lang_hint,
                            character_id=char_row.id,
                            style_prompt=d.style_prompt,
                            emotion_slot=fic_slot,
                            speed_factor=fic_speed,
                            pause_after_ms=d.pause_after_ms,
                            scene_bgm_mood=scene_bgm_mood,
                            scene_ambience=scene_ambience,
                            sfx_cue_json=(
                                d.sfx_cue.model_dump() if d.sfx_cue is not None else None
                            ),
                        )
                    )
                    if d.line_index > 0 and d.line_index % 100 == 0:
                        await session.flush()
                        await _persist_progress(session)
                co_seq_list.append(ch_char_seq)
                ch.status = "directed"

        await session.flush()

        # Auto-cast against ready starter + user voices
        voice_stmt = select(Voice).where(
            Voice.training_status == "ready",
            or_(Voice.is_starter.is_(True), Voice.user_id == book.user_id),
        )
        available_voices = list((await session.execute(voice_stmt)).scalars())
        cast_total = len(char_rows_by_name)
        if available_voices and char_rows_by_name:
            pairs = extract_co_occurring_pairs(co_seq_list) if co_seq_list else set()
            assignments = auto_cast_book(
                list(char_rows_by_name.values()),
                available_voices,
                primary_lang=primary_lang,
                co_occurring_pairs=pairs,
            )
            char_by_id = {c.id: c for c in char_rows_by_name.values()}
            await publish_book_direct_progress(
                session,
                book,
                {
                    "chapters_done": total_chapters,
                    "chapters_total": total_chapters,
                    "book_lines_done": total_direct_lines,
                    "book_lines_total": total_direct_lines,
                    "phase": "casting",
                    "characters_done": cast_total,
                    "characters_total": cast_total,
                    "cast_done": 0,
                    "cast_total": cast_total,
                },
            )
            for cast_index, assignment in enumerate(assignments):
                book = await _stop_if_book_deleted(session, book, storage)
                char_obj = char_by_id[assignment.character_id]
                char_obj.assigned_voice_id = assignment.assigned_voice_id
                char_obj.match_reason = assignment.match_reason
                if assignment.voice_design_prompt:
                    char_obj.voice_design_prompt = assignment.voice_design_prompt
                await publish_book_direct_progress(
                    session,
                    book,
                    {
                        "chapters_done": total_chapters,
                        "chapters_total": total_chapters,
                        "book_lines_done": total_direct_lines,
                        "book_lines_total": total_direct_lines,
                        "phase": "casting",
                        "characters_done": cast_total,
                        "characters_total": cast_total,
                        "cast_done": cast_index + 1,
                        "cast_total": max(cast_total, len(assignments)),
                    },
                )

        total_chars = sum(
            len(ln.display_text) for lines in presplit_by_idx.values() for ln in lines
        )
        total_split_lines = sum(len(lines) for lines in presplit_by_idx.values())
        estimate = estimate_book_cost(
            char_count=total_chars,
            line_count=total_split_lines,
            chapter_count=max(1, total_chapters),
            mode="nonfiction" if book.mode == "nonfiction" else "fiction",
            tts_engine=book.tts_engine,
            max_cost_usd=settings.max_book_estimated_cost_usd,
        )

        book.status = "awaiting_cast_review"
        book.progress_json = {
            "stage": "awaiting_cast_review",
            "chapters_done": total_chapters,
            "chapters_total": total_chapters,
            "tokens_used": estimate.estimated_tokens,
            "estimated_cost_usd": estimate.estimated_total_cost_usd,
            "estimated_gpu_seconds": estimate.estimated_gpu_seconds,
            "estimated_audio_seconds": estimate.estimated_audio_seconds,
            "estimated_render_seconds": estimate.estimated_gpu_seconds,
            "cost_alert": estimate.cost_alert,
            "cost_alert_message": estimate.alert_message,
        }
        if job is not None:
            job.status = "succeeded"
        await session.flush()
        return book
    except BookProcessingStopped:
        await session.rollback()
        raise
    except ParseCancelled:
        await session.rollback()
        raise BookProcessingStopped(f"Book {book_id} was deleted.") from None
    except Exception as exc:
        still_there = False
        try:
            still_there = await book_still_exists(session, book_id)
        except Exception:
            still_there = False
        if is_book_cancelled(book_id) or not still_there:
            await session.rollback()
            raise BookProcessingStopped(f"Book {book_id} was deleted.") from exc
        book.status = "failed"
        book.progress_json = {"stage": "failed", "error": str(exc)}
        if job is not None:
            job.status = "failed"
            job.error_message = str(exc)
        await session.flush()
        raise


async def run_chapter_render_job(
    session: AsyncSession,
    *,
    chapter_id: uuid.UUID,
    storage: StorageBackend,
    tts_provider: TTSProvider,
    settings: Settings,
) -> ChapterSyncManifest:
    chapter = await session.get(Chapter, chapter_id)
    if chapter is None:
        raise BookProcessingStopped(f"Chapter {chapter_id} is no longer available.")
    chapter.status = "rendering"
    await _persist_progress(session)
    book = await session.get(Book, chapter.book_id)
    if book is None:
        raise BookProcessingStopped(f"Book for chapter {chapter_id} was deleted.")
    tts_provider = provider_for_book(
        settings,
        book.tts_engine if book is not None else None,
        tts_provider,
    )

    stmt = (
        select(ScriptLine)
        .where(ScriptLine.chapter_id == chapter_id)
        .options(
            selectinload(ScriptLine.character)
            .selectinload(Character.assigned_voice)
            .selectinload(Voice.emotion_clips)
        )
        .order_by(ScriptLine.line_index.asc())
    )
    script_lines = list((await session.execute(stmt)).scalars())

    fallback_voice = (
        await session.execute(
            select(Voice)
            .where(Voice.training_status == "ready")
            .options(selectinload(Voice.emotion_clips))
            .limit(1)
        )
    ).scalar_one_or_none()
    if fallback_voice is None:
        raise ValueError("No ready voices available to synthesize audio.")

    lines_total = len(script_lines)
    lines_done = 0

    def _display_line_index() -> int | None:
        """Show the earliest unfinished line so concurrent progress never jumps backward."""
        for sl in script_lines:
            if not sl.clip_r2_key:
                return int(sl.line_index)
        if script_lines:
            return int(script_lines[-1].line_index)
        return None

    if book is not None:
        book.status = "rendering"
        await publish_book_render_progress(
            session,
            book,
            chapter=chapter,
            current_line_index=_display_line_index(),
            lines_done=0,
            lines_total=lines_total,
            phase="synthesizing",
        )

    prepared_lines = [
        _prepare_line_synth(
            sl,
            book=book,
            fallback_voice=fallback_voice,
            settings=settings,
        )
        for sl in script_lines
    ]
    lines_by_id = {sl.id: sl for sl in script_lines}
    pending_synth: list[_PreparedLineSynth] = []

    async def _record_finished_clip(
        prepared: _PreparedLineSynth,
        *,
        clip_hash: str | None = None,
        clip_r2_key: str | None = None,
    ) -> None:
        nonlocal lines_done
        if book is not None:
            await _stop_if_book_deleted(session, book, storage)
        sl = lines_by_id[prepared.line_id]
        if clip_hash is not None:
            sl.clip_hash = clip_hash
        if clip_r2_key is not None:
            sl.clip_r2_key = clip_r2_key
        lines_done += 1
        # Persist each finished clip so an OOM kill during later mixing does not
        # roll back every synthesized line. Also publish line position so Studio
        # and Library can show where rendering is while the chapter is still open.
        if book is not None:
            await publish_book_render_progress(
                session,
                book,
                chapter=chapter,
                current_line_index=_display_line_index(),
                lines_done=lines_done,
                lines_total=lines_total,
                phase="synthesizing",
            )
        else:
            await _persist_progress(session)

    for prepared in prepared_lines:
        recovered = await _existing_line_clip_reusable(prepared, storage)
        if recovered is not None:
            clip_hash, clip_r2_key = recovered
            await _record_finished_clip(
                prepared,
                clip_hash=clip_hash,
                clip_r2_key=clip_r2_key,
            )
            continue
        pending_synth.append(prepared)

    if pending_synth:
        async for group, result in _synthesize_prepared_lines(
            prepared_lines=pending_synth,
            tts_provider=tts_provider,
            storage=storage,
            concurrency=render_line_concurrency_limit(settings),
        ):
            for prepared in group:
                await _record_finished_clip(
                    prepared,
                    clip_hash=result.clip_hash,
                    clip_r2_key=result.r2_key,
                )

    missing_indexes = [sl.line_index for sl in script_lines if not sl.clip_r2_key]
    if missing_indexes:
        raise RuntimeError(
            f"Chapter {chapter_id} is missing synthesized clips for lines {missing_indexes}."
        )

    if book is not None:
        last_line_index = script_lines[-1].line_index if script_lines else None
        await publish_book_render_progress(
            session,
            book,
            chapter=chapter,
            current_line_index=last_line_index,
            lines_done=lines_total,
            lines_total=lines_total,
            phase="mixing",
        )

    if book is not None:
        await _stop_if_book_deleted(session, book, storage)
    manifest = await re_stitch_chapter(session, chapter_id, storage)
    if book is not None:
        await publish_book_render_progress(
            session,
            book,
            chapter=chapter,
            current_line_index=script_lines[-1].line_index if script_lines else None,
            lines_done=lines_total,
            lines_total=lines_total,
            phase="mixing",
        )
    return manifest


async def run_book_render_job(
    session: AsyncSession,
    *,
    book_id: uuid.UUID,
    storage: StorageBackend,
    tts_provider: TTSProvider,
    settings: Settings,
    job_id: uuid.UUID | None = None,
) -> Book:
    book = await session.get(Book, book_id)
    if book is None:
        raise BookProcessingStopped(f"Book {book_id} was deleted.")
    job = await session.get(Job, job_id) if job_id else None
    if job is not None:
        job.status = "running"

    prior_meta = _progress_meta(book)

    try:
        book = await _stop_if_book_deleted(session, book, storage)
        tts_provider = provider_for_book(settings, book.tts_engine, tts_provider)
        book.status = "rendering"
        chapters = list(
            (
                await session.execute(
                    select(Chapter)
                    .where(Chapter.book_id == book_id)
                    .order_by(Chapter.chapter_index.asc())  # Chapter 1 priority
                )
            ).scalars()
        )
        total = len(chapters)
        first_chapter = chapters[0] if chapters else None
        render_meta = _progress_meta(book)
        if "estimated_gpu_seconds" in render_meta and "estimated_render_seconds" not in render_meta:
            render_meta["estimated_render_seconds"] = render_meta["estimated_gpu_seconds"]
        render_meta["stage_started_at"] = _utc_now_iso()
        book.progress_json = {**(book.progress_json or {}), **render_meta}
        await publish_book_render_progress(
            session,
            book,
            chapter=first_chapter,
            chapters_done=0,
            chapters_total=total,
            lines_done=0,
            phase="synthesizing",
        )

        total_duration_ms = 0
        for idx, ch in enumerate(chapters):
            book = await _stop_if_book_deleted(session, book, storage)
            manifest = await run_chapter_render_job(
                session,
                chapter_id=ch.id,
                storage=storage,
                tts_provider=tts_provider,
                settings=settings,
            )
            total_duration_ms += manifest.duration_ms
            next_chapter = chapters[idx + 1] if idx + 1 < total else ch
            await publish_book_render_progress(
                session,
                book,
                chapter=next_chapter,
                chapters_done=idx + 1,
                chapters_total=total,
                phase="synthesizing" if idx + 1 < total else "mixing",
            )

        gpu_seconds_used = round(max(0.5, total_duration_ms / 1000.0 / 15.0), 3)
        book.status = "ready"
        book.progress_json = {
            **prior_meta,
            "stage": "ready",
            "chapters_done": total,
            "chapters_total": total,
            "gpu_seconds_used": gpu_seconds_used,
        }
        if job is not None:
            job.status = "succeeded"
        await session.flush()
        return book
    except BookProcessingStopped:
        await session.rollback()
        raise
    except asyncio.CancelledError:
        # Leave the book rendering so startup or a later retry can resume from cached clips.
        await session.rollback()
        raise
    except Exception as exc:
        still_there = False
        try:
            still_there = await book_still_exists(session, book_id)
        except Exception:
            still_there = False
        if is_book_cancelled(book_id) or not still_there:
            await session.rollback()
            raise BookProcessingStopped(f"Book {book_id} was deleted.") from exc
        await session.rollback()
        book = await session.get(Book, book_id)
        job = await session.get(Job, job_id) if job_id else None
        if book is not None:
            book.status = "failed"
            book.progress_json = {"stage": "failed", "error": str(exc)}
        if job is not None:
            job.status = "failed"
            job.error_message = str(exc)
        # Commit the failure now. Request-session teardown would otherwise roll the
        # flush back and leave the book rendering with the job still marked running.
        await session.commit()
        raise


async def run_line_regen_job(
    session: AsyncSession,
    *,
    line_id: uuid.UUID,
    storage: StorageBackend,
    tts_provider: TTSProvider,
    settings: Settings,
) -> tuple[ScriptLine, ChapterSyncManifest]:
    sl = (
        await session.execute(
            select(ScriptLine)
            .where(ScriptLine.id == line_id)
            .options(
                selectinload(ScriptLine.character)
                .selectinload(Character.assigned_voice)
                .selectinload(Voice.emotion_clips)
            )
        )
    ).scalar_one_or_none()
    if sl is None:
        raise ValueError(f"ScriptLine not found: {line_id}")

    voice = (
        sl.character.assigned_voice
        if sl.character is not None and sl.character.assigned_voice is not None
        else None
    )
    if voice is None:
        voice = (
            await session.execute(
                select(Voice)
                .where(Voice.training_status == "ready")
                .options(selectinload(Voice.emotion_clips))
                .limit(1)
            )
        ).scalar_one()

    voice_cfg = build_voice_config(voice, settings)
    chapter = await session.get(Chapter, sl.chapter_id)
    book = await session.get(Book, chapter.book_id) if chapter is not None else None
    if chapter is not None:
        tts_provider = provider_for_book(
            settings,
            book.tts_engine if book is not None else None,
            tts_provider,
        )
    raw_spoken = (sl.pronunciation_override or sl.spoken_text).strip()
    book_mode = book.mode if book is not None else None
    directed_style, emotion_slot, speed_factor = delivery_for_book_mode(
        book_mode=book_mode,
        style_prompt=sl.style_prompt,
        emotion_slot=sl.emotion_slot,
        speed_factor=sl.speed_factor,
        source_text=raw_spoken,
    )
    text_to_speak, lang_for_tts, style_for_tts = prepare_line_for_tts(
        spoken_text=raw_spoken,
        style_prompt=directed_style,
        lang_hint=sl.lang_hint,
        primary_lang=book.primary_lang if book is not None else "en",
        cantonese_register=book.cantonese_register if book is not None else None,
        book_mode=book_mode,
    )
    assigned = sl.character.assigned_voice if sl.character is not None else None
    if (
        book is not None
        and book.primary_lang == "yue"
        and lang_for_tts == "yue"
        and sl.character is not None
        and (
            sl.character.assigned_voice_id is None
            or (assigned is not None and not voice_supports_yue(assigned.profile_json))
        )
    ):
        traits = sl.character.vocal_traits_json or {}
        voice_cfg = voice_cfg.model_copy(
            update={
                "model_type": "voice_design",
                "voice_design_prompt": cantonese_voice_design_prompt(
                    existing=sl.character.voice_design_prompt,
                    gender=str(traits.get("gender") or "") or None,
                    age_group=str(traits.get("age_group") or "") or None,
                ),
                "ref_wav_r2_key": None,
                "lora_r2_key": None,
                "lora_version": 0,
            }
        )

    result = await tts_provider.synthesize_cached(
        text=text_to_speak,
        lang=lang_for_tts,
        voice_config=voice_cfg,
        style_prompt=style_for_tts,
        storage=storage,
        emotion_slot=emotion_slot,
        speed_factor=speed_factor,
    )
    sl.clip_hash = result.clip_hash
    sl.clip_r2_key = result.r2_key
    await session.flush()

    manifest = await re_stitch_chapter(session, sl.chapter_id, storage)
    await session.refresh(sl)
    return sl, manifest


async def character_has_rendered_audio(
    session: AsyncSession,
    *,
    character_id: uuid.UUID,
) -> bool:
    """Return True when any of this character's lines already have a stored clip."""
    clip_count = (
        await session.execute(
            select(func.count(ScriptLine.id)).where(
                ScriptLine.character_id == character_id,
                ScriptLine.clip_r2_key.is_not(None),
            )
        )
    ).scalar_one()
    return int(clip_count or 0) > 0


async def run_character_recast_job(
    session: AsyncSession,
    *,
    character_id: uuid.UUID,
    storage: StorageBackend,
    tts_provider: TTSProvider,
    settings: Settings,
) -> list[uuid.UUID]:
    """Re-synthesize one character's rendered lines and re-stitch only those chapters.

    Other characters keep their existing clips. Chapters without audio are left alone
    so a later full render still uses the updated assignment.
    """
    character = (
        await session.execute(
            select(Character)
            .where(Character.id == character_id)
            .options(
                selectinload(Character.assigned_voice).selectinload(Voice.emotion_clips)
            )
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if character is None:
        raise ValueError(f"Character not found: {character_id}")

    book = await session.get(Book, character.book_id)
    if book is None:
        raise BookProcessingStopped(f"Book for character {character_id} was deleted.")

    tts_provider = provider_for_book(
        settings,
        book.tts_engine,
        tts_provider,
    )

    stmt = (
        select(ScriptLine)
        .where(ScriptLine.character_id == character_id)
        .options(
            selectinload(ScriptLine.character)
            .selectinload(Character.assigned_voice)
            .selectinload(Voice.emotion_clips)
        )
        .order_by(ScriptLine.chapter_id.asc(), ScriptLine.line_index.asc())
        .execution_options(populate_existing=True)
    )
    character_lines = list((await session.execute(stmt)).scalars())
    rendered_lines = [sl for sl in character_lines if sl.clip_r2_key]
    if not rendered_lines:
        return []

    fallback_voice = (
        await session.execute(
            select(Voice)
            .where(Voice.training_status == "ready")
            .options(selectinload(Voice.emotion_clips))
            .limit(1)
        )
    ).scalar_one_or_none()
    if fallback_voice is None:
        raise ValueError("No ready voices available to synthesize audio.")

    lines_by_chapter: dict[uuid.UUID, list[ScriptLine]] = {}
    for sl in rendered_lines:
        lines_by_chapter.setdefault(sl.chapter_id, []).append(sl)

    restitched: list[uuid.UUID] = []
    for chapter_id, chapter_lines in lines_by_chapter.items():
        chapter = await session.get(Chapter, chapter_id)
        if chapter is None or not chapter.audio_r2_key:
            continue
        await _stop_if_book_deleted(session, book, storage)
        prepared_lines = [
            _prepare_line_synth(
                sl,
                book=book,
                fallback_voice=fallback_voice,
                settings=settings,
            )
            for sl in chapter_lines
        ]
        lines_by_id = {sl.id: sl for sl in chapter_lines}
        pending_synth: list[_PreparedLineSynth] = []
        for prepared in prepared_lines:
            if await _existing_line_clip_reusable(prepared, storage):
                continue
            pending_synth.append(prepared)

        if pending_synth:
            async for group, result in _synthesize_prepared_lines(
                prepared_lines=pending_synth,
                tts_provider=tts_provider,
                storage=storage,
                concurrency=render_line_concurrency_limit(settings),
            ):
                for prepared in group:
                    sl = lines_by_id[prepared.line_id]
                    sl.clip_hash = result.clip_hash
                    sl.clip_r2_key = result.r2_key
            await session.flush()

        missing_indexes = [sl.line_index for sl in chapter_lines if not sl.clip_r2_key]
        if missing_indexes:
            raise RuntimeError(
                f"Character {character_id} is missing recast clips for lines {missing_indexes}."
            )
        await re_stitch_chapter(session, chapter_id, storage)
        restitched.append(chapter_id)

    return restitched


async def run_m4b_export_job(
    session: AsyncSession,
    *,
    book_id: uuid.UUID,
    storage: StorageBackend,
    job_id: uuid.UUID | None = None,
) -> str:
    job = await session.get(Job, job_id) if job_id else None
    if job is not None:
        job.status = "running"
    try:
        key = await export_m4b(session, book_id, storage)
        if job is not None:
            job.status = "succeeded"
        await session.flush()
        return key
    except Exception as exc:
        if job is not None:
            job.status = "failed"
            job.error_message = str(exc)
            await session.flush()
        raise


def _stub_ctx(ctx: dict[str, Any]) -> Settings:
    return ctx.get("settings") or get_settings()
