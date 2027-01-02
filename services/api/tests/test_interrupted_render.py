"""Interrupted renders must reuse stored clips and never stay rendering forever."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.config import Settings, get_settings
from app.db import Base, Book, Chapter, Character, Job, ScriptLine, Voice, create_db_engine
from app.db.seed import seed_starter_voices
from app.db.session import get_db_session
from app.main import create_app
from app.services.storage import LocalDiskStorageBackend, clip_cache_key
from app.services.tts.base import VoiceConfig
from app.services.tts.mock_provider import MockTTSProvider
from app.tasks.inline_jobs import resume_interrupted_inline_renders
from app.tasks.pipeline import (
    _prepare_line_synth,
    get_storage_dep,
    get_tts_provider_dep,
    run_chapter_render_job,
)
from tests.test_render_progress import _prepare_directed_book


class _FailOnTextTTS(MockTTSProvider):
    def __init__(self, fail_text: str) -> None:
        super().__init__()
        self.fail_text = fail_text.lower()

    async def synthesize_line(
        self,
        text: str,
        lang: str,
        voice_config: VoiceConfig,
        style_prompt: str,
        emotion_slot: str | None = None,
        speed_factor: float = 1.0,
    ) -> bytes:
        if self.fail_text in text.lower():
            raise RuntimeError(f"forced synthesis failure for {text!r}")
        return await super().synthesize_line(
            text,
            lang,
            voice_config,
            style_prompt,
            emotion_slot=emotion_slot,
            speed_factor=speed_factor,
        )


async def _wait_for_status(
    client: AsyncClient,
    book_id: str,
    headers: dict[str, str],
    wanted: set[str],
    timeout_s: float = 8.0,
) -> dict[str, object]:
    deadline = asyncio.get_event_loop().time() + timeout_s
    last: dict[str, object] | None = None
    while asyncio.get_event_loop().time() < deadline:
        response = await client.get(f"/v1/books/{book_id}", headers=headers)
        assert response.status_code == 200
        last = response.json()
        if last.get("status") in wanted:
            return last
        await asyncio.sleep(0.05)
    raise AssertionError(f"Book {book_id} did not reach {sorted(wanted)}; last={last}")


async def _seed_directed_book(
    factory: async_sessionmaker[AsyncSession],
    lines: list[str],
    *,
    status: str = "awaiting_cast_review",
) -> tuple[uuid.UUID, uuid.UUID]:
    async with factory() as session:
        await seed_starter_voices(session)
        book = Book(
            user_id=uuid.UUID("00000000-0000-0000-0000-000000000001"),
            title="Interrupted Render",
            source_r2_key="uploads/u/b/source.epub",
            source_format="epub",
            mode="fiction",
            soundscape_mode="clean",
            primary_lang="en",
            status=status,
        )
        session.add(book)
        await session.flush()
        narrator = Character(
            book_id=book.id,
            canonical_name="Narrator",
            is_narrator=True,
            line_count=len(lines),
        )
        chapter = Chapter(
            book_id=book.id,
            chapter_index=0,
            title="Chapter 1",
            status="directed",
        )
        session.add_all([narrator, chapter])
        await session.flush()
        for idx, text in enumerate(lines):
            session.add(
                ScriptLine(
                    chapter_id=chapter.id,
                    line_index=idx,
                    display_text=text,
                    spoken_text=text,
                    lang_hint="en",
                    character_id=narrator.id,
                    style_prompt="(calm, measured, natural)",
                    pause_after_ms=120,
                )
            )
        await session.commit()
        return book.id, chapter.id


def _make_app(
    factory: async_sessionmaker[AsyncSession],
    storage: LocalDiskStorageBackend,
    settings: Settings,
    tts: MockTTSProvider,
):
    app = create_app()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_storage_dep] = lambda: storage
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_tts_provider_dep] = lambda: tts
    return app


@pytest.mark.asyncio
async def test_http_render_failure_marks_book_and_job_failed(tmp_path: Path) -> None:
    db_path = tmp_path / "fail.db"
    storage = LocalDiskStorageBackend(tmp_path / "storage", public_base_url="http://testserver")
    settings = Settings(
        app_env="test",
        storage_mode="local",
        local_storage_path=str(tmp_path / "storage"),
        llm_mode="mock",
        tts_provider="mock",
        auto_seed_demo=False,
        job_execution_mode="inline",
    )
    engine = create_db_engine(f"sqlite+aiosqlite:///{db_path}")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    book_id, _chapter_id = await _seed_directed_book(
        factory,
        ["Keep this opening line.", "failme during synthesis", "Keep this closing line."],
    )
    app = _make_app(factory, storage, settings, _FailOnTextTTS("failme during synthesis"))
    headers = {"X-User-Id": "00000000-0000-0000-0000-000000000001"}
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            render = await client.post(f"/v1/books/{book_id}/render", headers=headers)
            assert render.status_code == 200
            finished = await _wait_for_status(client, str(book_id), headers, {"ready", "failed"})
        assert finished["status"] == "failed"
        async with factory() as session:
            book = await session.get(Book, book_id)
            job = (
                await session.execute(select(Job).where(Job.target_id == book_id))
            ).scalar_one()
        assert book is not None
        assert book.status == "failed"
        assert job.status == "failed"
        assert job.error_message
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_unlinked_storage_clips_are_reused_without_resynthesis(tmp_path: Path) -> None:
    db_path = tmp_path / "reuse.db"
    storage = LocalDiskStorageBackend(tmp_path / "storage")
    settings = Settings(
        tts_provider="mock",
        storage_mode="local",
        llm_mode="mock",
        render_line_concurrency=3,
    )
    engine = create_db_engine(f"sqlite+aiosqlite:///{db_path}")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    lines = [
        "Stored clip one stays reusable.",
        "Stored clip two stays reusable.",
        "Stored clip three stays reusable.",
    ]
    _book_id, chapter_id = await _seed_directed_book(factory, lines)
    first = MockTTSProvider()
    async with factory() as session:
        await run_chapter_render_job(
            session,
            chapter_id=chapter_id,
            storage=storage,
            tts_provider=first,
            settings=settings,
        )
        await session.commit()
    assert first.call_count == 3

    async with factory() as session:
        rows = list(
            (
                await session.execute(
                    select(ScriptLine)
                    .where(ScriptLine.chapter_id == chapter_id)
                    .order_by(ScriptLine.line_index.asc())
                )
            ).scalars()
        )
        for row in rows:
            assert row.clip_r2_key
            assert storage.object_exists(row.clip_r2_key)
            row.clip_hash = None
            row.clip_r2_key = None
        chapter = await session.get(Chapter, chapter_id)
        assert chapter is not None
        chapter.status = "rendering"
        chapter.audio_r2_key = None
        await session.commit()

    second = MockTTSProvider()
    async with factory() as session:
        await run_chapter_render_job(
            session,
            chapter_id=chapter_id,
            storage=storage,
            tts_provider=second,
            settings=settings,
        )
        await session.commit()
    assert second.call_count == 0
    async with factory() as session:
        rows = list(
            (
                await session.execute(
                    select(ScriptLine)
                    .where(ScriptLine.chapter_id == chapter_id)
                    .order_by(ScriptLine.line_index.asc())
                )
            ).scalars()
        )
        chapter = await session.get(Chapter, chapter_id)
    assert all(row.clip_r2_key for row in rows)
    assert chapter is not None
    assert chapter.status == "ready"
    await engine.dispose()


@pytest.mark.asyncio
async def test_startup_resume_finishes_interrupted_render_from_cached_clips(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "resume.db"
    storage = LocalDiskStorageBackend(tmp_path / "storage")
    settings = Settings(
        app_env="test",
        tts_provider="mock",
        storage_mode="local",
        llm_mode="mock",
        render_line_concurrency=3,
        job_execution_mode="inline",
    )
    engine = create_db_engine(f"sqlite+aiosqlite:///{db_path}")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    lines = [
        "Resume line one from cache.",
        "Resume line two from cache.",
        "Resume line three still needs a clip.",
    ]
    book_id, chapter_id = await _seed_directed_book(factory, lines, status="rendering")
    tts = MockTTSProvider()
    async with factory() as session:
        book = await session.get(Book, book_id)
        chapter = await session.get(Chapter, chapter_id)
        rows = list(
            (
                await session.execute(
                    select(ScriptLine)
                    .where(ScriptLine.chapter_id == chapter_id)
                    .options(selectinload(ScriptLine.character).selectinload(Character.assigned_voice))
                    .order_by(ScriptLine.line_index.asc())
                )
            ).scalars()
        )
        fallback = (
            await session.execute(select(Character).where(Character.book_id == book_id))
        ).scalar_one()
        del fallback
        voice = (
            await session.execute(
                select(Voice)
                .where(Voice.training_status == "ready")
                .options(selectinload(Voice.emotion_clips))
                .limit(1)
            )
        ).scalar_one()
        assert book is not None and chapter is not None
        chapter.status = "rendering"
        job = Job(
            user_id=book.user_id,
            job_type="chapter_render",
            target_id=book.id,
            status="running",
        )
        session.add(job)
        for row in rows[:2]:
            prepared = _prepare_line_synth(
                row,
                book=book,
                fallback_voice=voice,
                settings=settings,
            )
            wav = await tts.synthesize_line(
                prepared.text_to_speak,
                prepared.lang_for_tts,
                prepared.voice_cfg,
                prepared.style_for_tts,
            )
            key = clip_cache_key(prepared.expected_hash)
            storage.put_bytes(key, wav, content_type="audio/wav")
        await session.commit()
        job_id = job.id

    resumed = await resume_interrupted_inline_renders(
        engine=engine,
        storage=storage,
        settings=settings,
        tts_provider=tts,
    )
    assert resumed == 1
    deadline = asyncio.get_event_loop().time() + 8.0
    book = None
    while asyncio.get_event_loop().time() < deadline:
        async with factory() as session:
            book = await session.get(Book, book_id)
            job = await session.get(Job, job_id)
            chapter = await session.get(Chapter, chapter_id)
            rows = list(
                (
                    await session.execute(
                        select(ScriptLine)
                        .where(ScriptLine.chapter_id == chapter_id)
                        .order_by(ScriptLine.line_index.asc())
                    )
                ).scalars()
            )
        if book is not None and book.status in {"ready", "failed"}:
            break
        await asyncio.sleep(0.05)
    assert book is not None
    assert book.status == "ready"
    assert job is not None and job.status == "succeeded"
    assert chapter is not None and chapter.status == "ready"
    assert all(row.clip_r2_key for row in rows)
    assert tts.call_count == 3
    await engine.dispose()


@pytest.mark.asyncio
async def test_render_request_returns_before_synthesis_finishes(tmp_path: Path) -> None:
    db_path = tmp_path / "nonblock.db"
    storage_dir = tmp_path / "storage"
    storage = LocalDiskStorageBackend(storage_dir, public_base_url="http://testserver")
    settings = Settings(
        app_env="test",
        storage_mode="local",
        local_storage_path=str(storage_dir),
        llm_mode="mock",
        tts_provider="mock",
        auto_seed_demo=False,
        job_execution_mode="inline",
    )
    engine = create_db_engine(f"sqlite+aiosqlite:///{db_path}")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with factory() as session:
        async with session.begin():
            await seed_starter_voices(session)

    class _SlowTTS(MockTTSProvider):
        async def synthesize_line(self, *args: object, **kwargs: object) -> bytes:
            await asyncio.sleep(0.25)
            return await super().synthesize_line(*args, **kwargs)  # type: ignore[arg-type]

    app = _make_app(factory, storage, settings, _SlowTTS())
    headers = {"X-User-Id": str(uuid.uuid4())}
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            book_id, _chapter_id = await _prepare_directed_book(client, headers)
            started = asyncio.get_event_loop().time()
            render = await client.post(f"/v1/books/{book_id}/render", headers=headers)
            elapsed = asyncio.get_event_loop().time() - started
            assert render.status_code == 200
            assert render.json()["status"] == "rendering"
            assert elapsed < 0.5
            finished = await _wait_for_status(client, book_id, headers, {"ready", "failed"})
            assert finished["status"] == "ready"
    finally:
        await engine.dispose()
