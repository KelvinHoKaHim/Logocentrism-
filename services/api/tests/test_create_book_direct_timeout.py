"""Regression: long directing must not abort upload or roll back the book."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from urllib.parse import urlparse

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings, get_settings
from app.db import Base, create_db_engine, seed_starter_voices
from app.db.session import get_db_session
from app.main import create_app
from app.services.storage import LocalDiskStorageBackend
from app.tasks import inline_jobs
from app.tasks.pipeline import get_storage_dep
from tests.test_api_e2e import _build_fiction_epub


@pytest.mark.asyncio
async def test_create_book_survives_directing_longer_than_client_timeout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "direct-timeout.db"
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

    app = create_app()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_storage_dep] = lambda: storage
    app.dependency_overrides[get_settings] = lambda: settings

    original_direct = inline_jobs.run_book_direct_job
    directing_started = asyncio.Event()

    async def _slow_direct(*args: object, **kwargs: object):
        directing_started.set()
        await asyncio.sleep(1.5)
        return await original_direct(*args, **kwargs)

    monkeypatch.setattr(inline_jobs, "run_book_direct_job", _slow_direct)

    user_id = str(uuid.uuid4())
    headers = {"X-User-Id": user_id}
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            presign = await client.post(
                "/v1/books/presign-upload",
                json={"source_format": "epub"},
                headers=headers,
            )
            assert presign.status_code == 200
            source_key = presign.json()["r2_key"]
            put_resp = await client.put(
                urlparse(presign.json()["upload_url"]).path,
                content=_build_fiction_epub(),
                headers={"Content-Type": "application/epub+zip"},
            )
            assert put_resp.status_code == 200
            assert storage.object_exists(source_key)

            started = time.monotonic()
            created = await client.post(
                "/v1/books",
                json={
                    "id": presign.json()["resource_id"],
                    "title": "Long Directing Upload",
                    "source_r2_key": source_key,
                    "source_format": "epub",
                    "mode": "fiction",
                    "primary_lang": "yue",
                },
                headers=headers,
                timeout=0.5,
            )
            elapsed = time.monotonic() - started
            assert created.status_code == 201, created.text
            assert elapsed < 0.5
            book_id = created.json()["id"]
            assert created.json()["status"] == "uploaded"
            assert storage.object_exists(source_key)

            listed = await client.get("/v1/books", headers=headers)
            assert listed.status_code == 200
            assert book_id in {book["id"] for book in listed.json()}

            await asyncio.wait_for(directing_started.wait(), timeout=2.0)
            deadline = time.monotonic() + 10.0
            directed = None
            while time.monotonic() < deadline:
                fetched = await client.get(f"/v1/books/{book_id}", headers=headers)
                assert fetched.status_code == 200
                directed = fetched.json()
                if directed["status"] in {"awaiting_cast_review", "failed"}:
                    break
                await asyncio.sleep(0.05)
            assert directed is not None
            assert directed["status"] == "awaiting_cast_review"
            assert directed["source_r2_key"] == source_key
            assert storage.object_exists(source_key)
    finally:
        await engine.dispose()
