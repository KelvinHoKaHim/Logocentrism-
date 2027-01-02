"""Stage 1 parsing publishes real page and chapter progress."""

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
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings, get_settings
from app.db import Base, create_db_engine, seed_starter_voices
from app.db.session import get_db_session
from app.main import create_app
from app.services.parsers import pdf_parser
from app.services.storage import LocalDiskStorageBackend
from app.tasks import pipeline
from app.tasks.pipeline import get_storage_dep


def _build_multipage_pdf(page_count: int = 4) -> bytes:
    doc = pymupdf.open()
    doc.set_metadata({"title": "Parse Progress Notes", "author": "Progress Author"})
    for index in range(page_count):
        page = doc.new_page()
        page.insert_text((72, 72), f"Chapter {index + 1}", fontsize=18)
        page.insert_text(
            (72, 120),
            f"Sentence {index + 1} keeps the parse progress probe moving forward.",
            fontsize=12,
        )
    payload = doc.tobytes()
    doc.close()
    return payload


@pytest.mark.asyncio
async def test_pdf_parse_progress_reports_completed_pages(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "parse-progress.db"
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
    engine = create_db_engine(f"sqlite+aiosqlite:///{db_path}")
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with factory() as session:
        async with session.begin():
            await seed_starter_voices(session)

    original_markdown = pdf_parser._markdown_for_page

    def _slow_page(doc: object, page_index: int) -> str:
        time.sleep(0.25)
        return original_markdown(doc, page_index)  # type: ignore[arg-type]

    monkeypatch.setattr(pdf_parser, "_markdown_for_page", _slow_page)
    original_split = pipeline.split_chapter_into_lines

    def _slow_split(*args: object, **kwargs: object):
        time.sleep(0.2)
        return original_split(*args, **kwargs)

    monkeypatch.setattr(pipeline, "split_chapter_into_lines", _slow_split)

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
                json={"source_format": "pdf"},
                headers=headers,
            )
            assert presign.status_code == 200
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
                    "title": "Parse Progress Notes",
                    "source_r2_key": presign.json()["r2_key"],
                    "source_format": "pdf",
                    "mode": "nonfiction",
                    "primary_lang": "en",
                },
                headers=headers,
            )
            assert created.status_code == 201, created.text
            book_id = created.json()["id"]

            seen_pages = False
            seen_sentences = False
            observed: dict[str, object] | None = None
            for _ in range(80):
                poll = await client.get(f"/v1/books/{book_id}", headers=headers)
                assert poll.status_code == 200
                payload = poll.json()
                progress = payload["progress_json"]
                if (
                    payload["status"] == "parsing"
                    and int(progress.get("pages_total") or 0) >= 4
                    and int(progress.get("pages_done") or 0) >= 1
                ):
                    seen_pages = True
                    observed = progress
                if (
                    payload["status"] == "parsing"
                    and progress.get("phase") == "splitting_sentences"
                    and int(progress.get("chapters_total") or 0) >= 1
                ):
                    seen_sentences = True
                if payload["status"] == "failed":
                    raise AssertionError(payload)
                if seen_pages and seen_sentences:
                    break
                if payload["status"] in {"awaiting_cast_review", "ready"} and seen_pages:
                    break
                await asyncio.sleep(0.05)

            assert seen_pages, "Polling never saw completed PDF pages during parsing."
            assert observed is not None
            assert int(observed["pages_done"]) <= int(observed["pages_total"])
            assert seen_sentences, "Polling never saw sentence-splitting progress."
    finally:
        await engine.dispose()
