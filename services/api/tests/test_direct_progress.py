"""Live directing progress is committed per fiction chunk so polling can see it."""

from __future__ import annotations

import asyncio
import os
import tempfile
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from urllib.parse import urlparse

import pytest
from ebooklib import epub
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings, get_settings
from app.db import Base, create_db_engine, seed_starter_voices
from app.db.session import get_db_session
from app.main import create_app
from app.services.director.fiction import direct_fiction_book
from app.services.splitter import PreSplitLine
from app.services.storage import LocalDiskStorageBackend
from app.tasks.pipeline import get_storage_dep


def _build_long_fiction_epub(sentence_count: int = 30) -> bytes:
    book = epub.EpubBook()
    book.set_identifier("urn:uuid:direct-progress-test")
    book.set_title("Long Night Ferry")
    book.set_language("en")
    book.add_author("Progress Tester")
    chapter = epub.EpubHtml(title="Chapter 1: Harbor", file_name="ch1.xhtml", lang="en")
    paragraphs = "".join(
        f"<p>Harbor sentence {idx} keeps the night ferry moving.</p>"
        for idx in range(sentence_count)
    )
    chapter.content = f"<html><body><h1>Chapter 1: Harbor</h1>{paragraphs}</body></html>"
    book.add_item(chapter)
    book.toc = (chapter,)
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", chapter]

    fd, path = tempfile.mkstemp(suffix=".epub")
    os.close(fd)
    try:
        epub.write_epub(path, book)
        return Path(path).read_bytes()
    finally:
        if os.path.exists(path):
            os.unlink(path)


@pytest.mark.asyncio
async def test_fiction_director_reports_chunk_progress() -> None:
    lines = [
        PreSplitLine(
            line_index=i,
            display_text=f"Harbor sentence {i} keeps moving.",
            spoken_text=f"Harbor sentence {i} keeps moving.",
            lang_hint="en",
        )
        for i in range(30)
    ]
    seen: list[dict[str, object]] = []

    async def _on_progress(update: dict[str, object]) -> None:
        seen.append(update)

    await direct_fiction_book(
        [(0, "Chapter 1: Harbor", lines)],
        llm_mode="mock",
        chunk_size=25,
        on_progress=_on_progress,
    )
    line_counts = [int(item["book_lines_done"]) for item in seen if "book_lines_done" in item]
    assert 25 in line_counts
    assert 30 in line_counts
    assert any(item.get("phase") == "reconciling" for item in seen)
    assert any(item.get("current_chapter_title") == "Chapter 1: Harbor" for item in seen)


@pytest.mark.asyncio
async def test_directing_progress_is_visible_while_fiction_directing_runs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "direct-progress.db"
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

    async def _slow_direct(*args: object, **kwargs: object):
        on_progress = kwargs.get("on_progress")

        async def _delayed_progress(update: dict[str, object]) -> None:
            if on_progress is not None:
                await on_progress(update)
            if int(update.get("book_lines_done") or 0) > 0:
                await asyncio.sleep(0.45)

        kwargs["on_progress"] = _delayed_progress
        return await direct_fiction_book(*args, **kwargs)

    monkeypatch.setattr("app.tasks.pipeline.direct_fiction_book", _slow_direct)

    app = create_app()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_storage_dep] = lambda: storage
    app.dependency_overrides[get_settings] = lambda: settings

    headers = {"X-User-Id": str(uuid.uuid4())}
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            presign = await client.post(
                "/v1/books/presign-upload",
                json={"source_format": "epub"},
                headers=headers,
            )
            assert presign.status_code == 200
            put_resp = await client.put(
                urlparse(presign.json()["upload_url"]).path,
                content=_build_long_fiction_epub(),
                headers={**headers, "Content-Type": "application/epub+zip"},
            )
            assert put_resp.status_code == 200
            created = await client.post(
                "/v1/books",
                json={
                    "id": presign.json()["resource_id"],
                    "title": "Long Night Ferry",
                    "source_r2_key": presign.json()["r2_key"],
                    "source_format": "epub",
                    "mode": "fiction",
                    "primary_lang": "en",
                },
                headers=headers,
            )
            assert created.status_code == 201
            book_id = created.json()["id"]

            seen_live = False
            observed: dict[str, object] | None = None
            for _ in range(80):
                poll = await client.get(f"/v1/books/{book_id}", headers=headers)
                assert poll.status_code == 200
                payload = poll.json()
                progress = payload["progress_json"]
                if (
                    payload["status"] == "directing"
                    and int(progress.get("book_lines_done") or 0) > 0
                    and int(progress.get("book_lines_total") or 0) >= 25
                    and progress.get("current_chapter_title")
                ):
                    seen_live = True
                    observed = progress
                    break
                if payload["status"] in {"awaiting_cast_review", "failed"}:
                    break
                await asyncio.sleep(0.05)

            assert seen_live, (
                "Polling never saw fiction directing progress before the book finished."
            )
            assert observed is not None
            assert int(observed["chapters_total"]) >= 1
            assert observed["stage"] == "directing"
    finally:
        await engine.dispose()
