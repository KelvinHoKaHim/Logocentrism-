"""Deleting a processing book stops parse/direct/render work and leftover writes."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from urllib.parse import urlparse

import pymupdf
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings, get_settings
from app.db import Base, create_db_engine, seed_starter_voices
from app.db.models import Book, Chapter, Job
from app.db.session import get_db_session
from app.main import create_app
from app.services.parsers import pdf_parser
from app.services.storage import LocalDiskStorageBackend
from app.services.tts.mock_provider import MockTTSProvider
from app.tasks.pipeline import get_storage_dep, get_tts_provider_dep
from tests.test_api_e2e import _build_fiction_epub


def _build_multipage_pdf(page_count: int = 6) -> bytes:
    doc = pymupdf.open()
    doc.set_metadata({"title": "Delete During Parse", "author": "Owner"})
    for index in range(page_count):
        page = doc.new_page()
        page.insert_text((72, 72), f"Page {index + 1} still has readable body text.", fontsize=12)
    payload = doc.tobytes()
    doc.close()
    return payload


async def _make_client(tmp_path: Path, settings: Settings, storage: LocalDiskStorageBackend):
    db_path = tmp_path / "delete-stop.db"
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

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_storage_dep] = lambda: storage
    app.dependency_overrides[get_settings] = lambda: settings
    return app, engine, factory


@pytest.mark.asyncio
async def test_delete_during_parsing_stops_work_and_does_not_recreate_book(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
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
        catalog_lookup_enabled=False,
    )
    app, engine, factory = await _make_client(tmp_path, settings, storage)

    pages_started = 0
    original_markdown = pdf_parser._markdown_for_page

    def _slow_page(doc: object, page_index: int) -> str:
        nonlocal pages_started
        pages_started += 1
        time.sleep(0.3)
        return original_markdown(doc, page_index)  # type: ignore[arg-type]

    monkeypatch.setattr(pdf_parser, "_markdown_for_page", _slow_page)

    headers = {"X-User-Id": str(uuid.uuid4())}
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            presign = await client.post(
                "/v1/books/presign-upload",
                json={"source_format": "pdf"},
                headers=headers,
            )
            source_key = presign.json()["r2_key"]
            put_resp = await client.put(
                urlparse(presign.json()["upload_url"]).path,
                content=_build_multipage_pdf(),
                headers={"Content-Type": "application/pdf"},
            )
            assert put_resp.status_code == 200
            created = await client.post(
                "/v1/books",
                json={
                    "id": presign.json()["resource_id"],
                    "title": "Delete During Parse",
                    "source_r2_key": source_key,
                    "source_format": "pdf",
                    "mode": "nonfiction",
                    "primary_lang": "en",
                },
                headers=headers,
            )
            assert created.status_code == 201, created.text
            book_id = uuid.UUID(created.json()["id"])

            deadline = time.monotonic() + 3.0
            while pages_started < 1 and time.monotonic() < deadline:
                await asyncio.sleep(0.05)
            assert pages_started >= 1

            deleted = await client.delete(f"/v1/books/{book_id}", headers=headers)
            assert deleted.status_code == 200, deleted.text
            pages_at_delete = pages_started

            await asyncio.sleep(1.2)
            assert pages_started <= pages_at_delete + 1

            missing = await client.get(f"/v1/books/{book_id}", headers=headers)
            assert missing.status_code == 404
            assert storage.object_exists(source_key) is False
            leftover = storage.list_keys_with_prefix(f"books/{book_id}")
            assert leftover == []
            leftover_uploads = storage.list_keys_with_prefix(
                f"uploads/{headers['X-User-Id']}/{book_id}"
            )
            assert leftover_uploads == []

        async with factory() as session:
            book = await session.get(Book, book_id)
            chapters = (
                (await session.execute(select(Chapter).where(Chapter.book_id == book_id)))
                .scalars()
                .all()
            )
            jobs = (
                (await session.execute(select(Job).where(Job.target_id == book_id))).scalars().all()
            )
            assert book is None
            assert chapters == []
            assert jobs == []
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_delete_during_rendering_stops_work_and_does_not_restore_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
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
        catalog_lookup_enabled=False,
    )
    app, engine, factory = await _make_client(tmp_path, settings, storage)

    slow_provider = MockTTSProvider()
    original_synthesize = slow_provider.synthesize_cached
    synth_calls = 0

    async def _slow_synthesize(*args: object, **kwargs: object):
        nonlocal synth_calls
        synth_calls += 1
        await asyncio.sleep(0.35)
        return await original_synthesize(*args, **kwargs)

    monkeypatch.setattr(slow_provider, "synthesize_cached", _slow_synthesize)
    app.dependency_overrides[get_tts_provider_dep] = lambda: slow_provider

    headers = {"X-User-Id": str(uuid.uuid4())}
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            presign = await client.post(
                "/v1/books/presign-upload",
                json={"source_format": "epub"},
                headers=headers,
            )
            put_resp = await client.put(
                urlparse(presign.json()["upload_url"]).path,
                content=_build_fiction_epub(),
                headers={**headers, "Content-Type": "application/epub+zip"},
            )
            assert put_resp.status_code == 200
            created = await client.post(
                "/v1/books",
                json={
                    "id": presign.json()["resource_id"],
                    "title": "Night Ferry",
                    "source_r2_key": presign.json()["r2_key"],
                    "source_format": "epub",
                    "mode": "fiction",
                    "primary_lang": "yue",
                },
                headers=headers,
            )
            assert created.status_code == 201
            book_id = created.json()["id"]

            directed = None
            for _ in range(80):
                poll = await client.get(f"/v1/books/{book_id}", headers=headers)
                directed = poll.json()
                if directed["status"] in {"awaiting_cast_review", "failed"}:
                    break
                await asyncio.sleep(0.05)
            assert directed is not None
            assert directed["status"] == "awaiting_cast_review"

            render_task = asyncio.create_task(
                client.post(f"/v1/books/{book_id}/render", headers=headers)
            )
            deadline = time.monotonic() + 4.0
            while synth_calls < 1 and time.monotonic() < deadline:
                await asyncio.sleep(0.05)
            assert synth_calls >= 1

            deleted = await client.delete(f"/v1/books/{book_id}", headers=headers)
            assert deleted.status_code == 200, deleted.text
            calls_at_delete = synth_calls

            render_resp = await render_task
            assert render_resp.status_code in {200, 404}
            await asyncio.sleep(0.8)
            assert synth_calls <= calls_at_delete + 3

            missing = await client.get(f"/v1/books/{book_id}", headers=headers)
            assert missing.status_code == 404
            leftover = storage.list_keys_with_prefix(f"books/{book_id}")
            assert leftover == []

        async with factory() as session:
            book = await session.get(Book, uuid.UUID(book_id))
            chapters = (
                (
                    await session.execute(
                        select(Chapter).where(Chapter.book_id == uuid.UUID(book_id))
                    )
                )
                .scalars()
                .all()
            )
            assert book is None
            assert chapters == []
    finally:
        await engine.dispose()
