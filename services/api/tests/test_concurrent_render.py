"""Concurrent chapter line synthesis: order, cache, cap, failure, and health."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings, get_settings
from app.db import Base, Book, Chapter, Character, ScriptLine, create_db_engine
from app.db.seed import seed_starter_voices
from app.db.session import get_db_session
from app.main import create_app
from app.services.storage import LocalDiskStorageBackend
from app.services.tts.base import VoiceConfig
from app.services.tts.mock_provider import MockTTSProvider
from app.tasks import pipeline
from app.tasks.pipeline import (
    get_storage_dep,
    get_tts_provider_dep,
    render_line_concurrency_limit,
    run_book_render_job,
    run_chapter_render_job,
)
from tests.test_render_progress import _prepare_directed_book


class _ProbeTTSProvider(MockTTSProvider):
    """Mock TTS that records overlap, call inputs, and optional failures."""

    def __init__(
        self,
        *,
        delay_s: float = 0.12,
        fail_text: str | None = None,
        reverse_delay: bool = False,
    ) -> None:
        super().__init__()
        self.delay_s = delay_s
        self.fail_text = fail_text
        self.reverse_delay = reverse_delay
        self.in_flight = 0
        self.max_in_flight = 0
        self.started_texts: list[str] = []
        self.finished_texts: list[str] = []
        self.calls: list[tuple[str, str, str, str | None, float]] = []
        self._lock = asyncio.Lock()

    async def synthesize_line(
        self,
        text: str,
        lang: str,
        voice_config: VoiceConfig,
        style_prompt: str,
        emotion_slot: str | None = None,
        speed_factor: float = 1.0,
    ) -> bytes:
        async with self._lock:
            self.in_flight += 1
            self.max_in_flight = max(self.max_in_flight, self.in_flight)
            self.started_texts.append(text)
            self.calls.append((text, lang, style_prompt, emotion_slot, float(speed_factor)))
        try:
            delay = self.delay_s
            if self.reverse_delay:
                delay = self.delay_s + (0.04 * max(0, 8 - len(text)))
            await asyncio.sleep(delay)
            if self.fail_text is not None and text == self.fail_text:
                raise RuntimeError(f"forced synthesis failure for {text!r}")
            return await super().synthesize_line(
                text,
                lang,
                voice_config,
                style_prompt,
                emotion_slot=emotion_slot,
                speed_factor=speed_factor,
            )
        finally:
            async with self._lock:
                self.in_flight -= 1
                self.finished_texts.append(text)


async def _seed_chapter(
    session_factory: async_sessionmaker[AsyncSession],
    lines: list[str],
) -> tuple[uuid.UUID, uuid.UUID]:
    async with session_factory() as session:
        await seed_starter_voices(session)
        book = Book(
            user_id=uuid.uuid4(),
            title="Concurrent Render",
            source_r2_key="uploads/u/b/source.epub",
            source_format="epub",
            mode="fiction",
            soundscape_mode="clean",
            primary_lang="en",
        )
        session.add(book)
        await session.flush()
        narrator = Character(
            book_id=book.id,
            canonical_name="Narrator",
            is_narrator=True,
            line_count=len(lines),
        )
        chapter = Chapter(book_id=book.id, chapter_index=0, title="Chapter 1")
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
                    pause_after_ms=180,
                )
            )
        await session.commit()
        return book.id, chapter.id


async def _chapter_rows(
    session_factory: async_sessionmaker[AsyncSession],
    chapter_id: uuid.UUID,
) -> list[ScriptLine]:
    async with session_factory() as session:
        return list(
            (
                await session.execute(
                    select(ScriptLine)
                    .where(ScriptLine.chapter_id == chapter_id)
                    .order_by(ScriptLine.line_index.asc())
                )
            ).scalars()
        )


def test_render_line_concurrency_limit_defaults_and_clamps() -> None:
    assert render_line_concurrency_limit(Settings()) == 3
    assert render_line_concurrency_limit(Settings(render_line_concurrency=1)) == 1
    assert render_line_concurrency_limit(Settings(render_line_concurrency=0)) == 1
    assert render_line_concurrency_limit(Settings(render_line_concurrency=99)) == 8


@pytest.mark.asyncio
async def test_concurrent_synthesis_matches_sequential_order_and_inputs(tmp_path: Path) -> None:
    lines = [
        "Alpha waits by the pier.",
        "Bravo checks the harbor clock.",
        "Charlie keeps the lantern lit.",
        "Delta answers from the gate.",
        "Echo follows the last ferry.",
        "Foxtrot closes the rain hatch.",
    ]
    db_path = tmp_path / "order.db"
    engine = create_db_engine(f"sqlite+aiosqlite:///{db_path}")
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    storage = LocalDiskStorageBackend(tmp_path / "r2")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        _book_id, sequential_chapter_id = await _seed_chapter(session_factory, lines)
        sequential_tts = _ProbeTTSProvider(delay_s=0.01)
        sequential_settings = Settings(
            tts_provider="mock",
            storage_mode="local",
            llm_mode="mock",
            render_line_concurrency=1,
        )
        async with session_factory() as session:
            sequential_manifest = await run_chapter_render_job(
                session,
                chapter_id=sequential_chapter_id,
                storage=storage,
                tts_provider=sequential_tts,
                settings=sequential_settings,
            )
            await session.commit()
        sequential_rows = await _chapter_rows(session_factory, sequential_chapter_id)

        concurrent_storage = LocalDiskStorageBackend(tmp_path / "r2-concurrent")
        _book_id_b, concurrent_chapter_id = await _seed_chapter(session_factory, lines)
        concurrent_tts = _ProbeTTSProvider(delay_s=0.08, reverse_delay=True)
        concurrent_settings = Settings(
            tts_provider="mock",
            storage_mode="local",
            llm_mode="mock",
            render_line_concurrency=3,
        )
        async with session_factory() as session:
            concurrent_manifest = await run_chapter_render_job(
                session,
                chapter_id=concurrent_chapter_id,
                storage=concurrent_storage,
                tts_provider=concurrent_tts,
                settings=concurrent_settings,
            )
            await session.commit()
        concurrent_rows = await _chapter_rows(session_factory, concurrent_chapter_id)

        assert concurrent_tts.max_in_flight >= 2
        assert concurrent_tts.max_in_flight <= 3
        assert [row.line_index for row in concurrent_rows] == list(range(len(lines)))
        assert [row.spoken_text for row in concurrent_rows] == lines
        assert [item.line_index for item in concurrent_manifest.lines] == list(range(len(lines)))
        assert [item.display_text for item in concurrent_manifest.lines] == lines
        assert [item.line_index for item in sequential_manifest.lines] == list(range(len(lines)))
        assert [row.clip_hash for row in concurrent_rows] == [
            row.clip_hash for row in sequential_rows
        ]
        sequential_calls = sorted(sequential_tts.calls)
        concurrent_calls = sorted(concurrent_tts.calls)
        assert concurrent_calls == sequential_calls
        for left, right in zip(sequential_manifest.lines, concurrent_manifest.lines, strict=True):
            assert left.display_text == right.display_text
            assert left.start_ms == right.start_ms
            assert left.end_ms == right.end_ms
        chapter = None
        async with session_factory() as session:
            chapter = await session.get(Chapter, concurrent_chapter_id)
        assert chapter is not None
        assert chapter.status == "ready"
        assert concurrent_storage.object_exists(chapter.audio_r2_key or "")
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_cached_clips_skip_synthesis_on_rerender(tmp_path: Path) -> None:
    lines = [
        "Cache line one stays put.",
        "Cache line two stays put.",
        "Cache line three stays put.",
        "Cache line four stays put.",
    ]
    db_path = tmp_path / "cache.db"
    engine = create_db_engine(f"sqlite+aiosqlite:///{db_path}")
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    storage = LocalDiskStorageBackend(tmp_path / "r2")
    settings = Settings(
        tts_provider="mock",
        storage_mode="local",
        llm_mode="mock",
        render_line_concurrency=3,
    )
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        _book_id, chapter_id = await _seed_chapter(session_factory, lines)
        first = _ProbeTTSProvider(delay_s=0.01)
        async with session_factory() as session:
            await run_chapter_render_job(
                session,
                chapter_id=chapter_id,
                storage=storage,
                tts_provider=first,
                settings=settings,
            )
            await session.commit()
        assert first.call_count == 4
        first_rows = await _chapter_rows(session_factory, chapter_id)
        first_hashes = [row.clip_hash for row in first_rows]

        second = _ProbeTTSProvider(delay_s=0.01)
        async with session_factory() as session:
            await run_chapter_render_job(
                session,
                chapter_id=chapter_id,
                storage=storage,
                tts_provider=second,
                settings=settings,
            )
            await session.commit()
        assert second.call_count == 0
        assert second.max_in_flight == 0
        second_rows = await _chapter_rows(session_factory, chapter_id)
        assert [row.clip_hash for row in second_rows] == first_hashes
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_concurrency_limit_is_capped(tmp_path: Path) -> None:
    lines = [f"Cap line {idx} holds the queue." for idx in range(7)]
    db_path = tmp_path / "cap.db"
    engine = create_db_engine(f"sqlite+aiosqlite:///{db_path}")
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    storage = LocalDiskStorageBackend(tmp_path / "r2")
    settings = Settings(
        tts_provider="mock",
        storage_mode="local",
        llm_mode="mock",
        render_line_concurrency=2,
    )
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        _book_id, chapter_id = await _seed_chapter(session_factory, lines)
        probe = _ProbeTTSProvider(delay_s=0.1)
        async with session_factory() as session:
            await run_chapter_render_job(
                session,
                chapter_id=chapter_id,
                storage=storage,
                tts_provider=probe,
                settings=settings,
            )
            await session.commit()
        assert probe.max_in_flight == 2
        rows = await _chapter_rows(session_factory, chapter_id)
        assert all(row.clip_r2_key for row in rows)
    finally:
        await engine.dispose()


class _LaterLinesFinishFirstTTS(_ProbeTTSProvider):
    """Make later chapter lines finish first so progress cannot follow completion order."""

    def __init__(self) -> None:
        super().__init__(delay_s=0.05)
        self._started = 0

    async def synthesize_line(
        self,
        text: str,
        lang: str,
        voice_config: VoiceConfig,
        style_prompt: str,
        emotion_slot: str | None = None,
        speed_factor: float = 1.0,
    ) -> bytes:
        async with self._lock:
            order = self._started
            self._started += 1
            self.in_flight += 1
            self.max_in_flight = max(self.max_in_flight, self.in_flight)
            self.started_texts.append(text)
            self.calls.append((text, lang, style_prompt, emotion_slot, float(speed_factor)))
        try:
            await asyncio.sleep(0.18 - (0.03 * order))
            return await MockTTSProvider.synthesize_line(
                self,
                text,
                lang,
                voice_config,
                style_prompt,
                emotion_slot=emotion_slot,
                speed_factor=speed_factor,
            )
        finally:
            async with self._lock:
                self.in_flight -= 1
                self.finished_texts.append(text)


@pytest.mark.asyncio
async def test_render_progress_line_does_not_jump_ahead_or_backward(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lines = [
        "First line stays in front of the concurrent queue.",
        "Second line can finish after later work starts.",
        "Third line is still early in the chapter.",
        "Fourth line should not become the displayed position yet.",
        "Fifth line should not become the displayed position yet.",
        "Last line must not appear before earlier lines finish.",
    ]
    db_path = tmp_path / "progress-order.db"
    engine = create_db_engine(f"sqlite+aiosqlite:///{db_path}")
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    storage = LocalDiskStorageBackend(tmp_path / "r2")
    settings = Settings(
        tts_provider="mock",
        storage_mode="local",
        llm_mode="mock",
        render_line_concurrency=3,
    )
    snapshots: list[dict[str, object]] = []
    original_publish = pipeline.publish_book_render_progress

    async def _capture_progress(*args: object, **kwargs: object) -> dict[str, object]:
        payload = await original_publish(*args, **kwargs)
        snapshots.append(dict(payload))
        return payload

    monkeypatch.setattr(pipeline, "publish_book_render_progress", _capture_progress)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        _book_id, chapter_id = await _seed_chapter(session_factory, lines)
        probe = _LaterLinesFinishFirstTTS()
        async with session_factory() as session:
            await run_chapter_render_job(
                session,
                chapter_id=chapter_id,
                storage=storage,
                tts_provider=probe,
                settings=settings,
            )
            await session.commit()

        synthesizing = [
            snap
            for snap in snapshots
            if snap.get("phase") == "synthesizing" and "current_line_index" in snap
        ]
        assert synthesizing, "Render never published synthesizing progress."
        indexes = [int(snap["current_line_index"]) for snap in synthesizing]
        last_index = len(lines) - 1
        assert indexes[0] == 0
        assert all(later >= earlier for earlier, later in zip(indexes, indexes[1:], strict=False))
        for snap in synthesizing:
            current = int(snap["current_line_index"])
            done = int(snap.get("lines_done") or 0)
            if done == 0:
                assert current == 0, (
                    "Displayed current line jumped ahead before any clip finished: "
                    f"{current} with lines_done={done}."
                )
            if current == last_index:
                assert done >= last_index, (
                    "Displayed current line reached the last line before earlier work finished: "
                    f"lines_done={done}."
                )
        assert probe.max_in_flight >= 2
        assert probe.finished_texts[0] != lines[0]
        rows = await _chapter_rows(session_factory, chapter_id)
        assert [row.line_index for row in rows] == list(range(len(lines)))
        assert all(row.clip_r2_key for row in rows)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_failed_line_does_not_mark_chapter_ready(tmp_path: Path) -> None:
    lines = [
        "Keep this first line.",
        "Fail this middle line.",
        "Keep this last line.",
        "Keep this extra line.",
    ]
    db_path = tmp_path / "fail.db"
    engine = create_db_engine(f"sqlite+aiosqlite:///{db_path}")
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    storage = LocalDiskStorageBackend(tmp_path / "r2")
    settings = Settings(
        tts_provider="mock",
        storage_mode="local",
        llm_mode="mock",
        render_line_concurrency=3,
    )
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        book_id, chapter_id = await _seed_chapter(session_factory, lines)
        probe = _ProbeTTSProvider(delay_s=0.05, fail_text="Fail this middle line.")
        async with session_factory() as session:
            with pytest.raises(RuntimeError, match="forced synthesis failure"):
                await run_book_render_job(
                    session,
                    book_id=book_id,
                    storage=storage,
                    tts_provider=probe,
                    settings=settings,
                )
            await session.commit()

        async with session_factory() as session:
            book = await session.get(Book, book_id)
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
        assert book is not None
        assert chapter is not None
        assert book.status == "failed"
        assert chapter.status != "ready"
        assert chapter.audio_r2_key is None
        failed_row = next(row for row in rows if row.spoken_text == "Fail this middle line.")
        assert failed_row.clip_r2_key is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_health_responds_during_concurrent_render(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "render-health.db"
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
        render_line_concurrency=3,
    )
    engine = create_db_engine(f"sqlite+aiosqlite:///{db_path}")
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with factory() as session:
        async with session.begin():
            await seed_starter_voices(session)

    app = create_app()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    slow_provider = _ProbeTTSProvider(delay_s=0.4)
    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_storage_dep] = lambda: storage
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_tts_provider_dep] = lambda: slow_provider

    user_id = str(uuid.uuid4())
    headers = {"X-User-Id": user_id}
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            book_id, _chapter_id = await _prepare_directed_book(client, headers)
            render_resp = await client.post(f"/v1/books/{book_id}/render", headers=headers)
            assert render_resp.status_code == 200
            assert render_resp.json()["status"] == "rendering"
            saw_overlap = False
            for _ in range(80):
                if slow_provider.max_in_flight >= 2:
                    saw_overlap = True
                    break
                poll = await client.get(f"/v1/books/{book_id}", headers=headers)
                if poll.json()["status"] in {"ready", "failed"}:
                    break
                await asyncio.sleep(0.05)
            assert saw_overlap, "Render never synthesized overlapping lines."

            health_started = time.monotonic()
            health = await asyncio.wait_for(client.get("/health"), timeout=0.5)
            health_elapsed = time.monotonic() - health_started
            assert health.status_code == 200
            assert health.json()["status"] == "ok"
            assert health_elapsed < 0.5

            finished = None
            for _ in range(80):
                poll = await client.get(f"/v1/books/{book_id}", headers=headers)
                finished = poll.json()
                if finished["status"] in {"ready", "failed"}:
                    break
                await asyncio.sleep(0.05)
            assert finished is not None
            assert finished["status"] == "ready"
            assert slow_provider.max_in_flight <= 3
    finally:
        await engine.dispose()
