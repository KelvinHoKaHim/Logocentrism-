"""Regression: book parse/directing must not freeze /health or other requests."""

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
from app.services.parsers.pdf_parser import parse_pdf
from app.services.storage import LocalDiskStorageBackend
from app.tasks.pipeline import get_storage_dep


def _build_pdf_bytes() -> bytes:
    doc = pymupdf.open()
    doc.set_metadata({"title": "Health Freeze Probe", "author": "Probe Author"})
    page = doc.new_page()
    page.insert_text((72, 72), "A short probe page for upload health checks.", fontsize=12)
    payload = doc.tobytes()
    doc.close()
    return payload


@pytest.mark.asyncio
async def test_health_responds_while_uploaded_book_is_parsed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "upload-health.db"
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

    parse_started = asyncio.Event()
    original_parse = parse_pdf
    loop = asyncio.get_running_loop()

    def _slow_parse(source: object, **kwargs: object):
        loop.call_soon_threadsafe(parse_started.set)
        time.sleep(1.5)
        return original_parse(source, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr("app.tasks.pipeline.parse_pdf", _slow_parse)
    monkeypatch.setattr("app.services.book_metadata.parse_pdf", _slow_parse)

    app = create_app()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_storage_dep] = lambda: storage
    app.dependency_overrides[get_settings] = lambda: settings

    user_id = str(uuid.uuid4())
    headers = {"X-User-Id": user_id}
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            presign = await client.post(
                "/v1/books/presign-upload",
                json={"source_format": "pdf"},
                headers=headers,
            )
            assert presign.status_code == 200
            source_key = presign.json()["r2_key"]
            put_resp = await client.put(
                urlparse(presign.json()["upload_url"]).path,
                content=_build_pdf_bytes(),
                headers={"Content-Type": "application/pdf"},
            )
            assert put_resp.status_code == 200

            created = await client.post(
                "/v1/books",
                json={
                    "id": presign.json()["resource_id"],
                    "title": "Health Freeze Probe",
                    "source_r2_key": source_key,
                    "source_format": "pdf",
                    "mode": "nonfiction",
                    "primary_lang": "en",
                },
                headers=headers,
            )
            assert created.status_code == 201, created.text
            book_id = created.json()["id"]

            await asyncio.wait_for(parse_started.wait(), timeout=2.0)

            health_started = time.monotonic()
            health = await asyncio.wait_for(client.get("/health"), timeout=0.5)
            health_elapsed = time.monotonic() - health_started
            assert health.status_code == 200
            assert health.json()["status"] == "ok"
            assert health_elapsed < 0.5

            list_started = time.monotonic()
            listed = await asyncio.wait_for(client.get("/v1/books", headers=headers), timeout=0.5)
            assert listed.status_code == 200
            assert time.monotonic() - list_started < 0.5
            assert book_id in {book["id"] for book in listed.json()}

            detail_started = time.monotonic()
            detail = await asyncio.wait_for(
                client.get(f"/v1/books/{book_id}", headers=headers),
                timeout=0.5,
            )
            assert detail.status_code == 200
            assert time.monotonic() - detail_started < 0.5
            assert detail.json()["status"] in {"uploaded", "parsing", "directing"}
    finally:
        await engine.dispose()
