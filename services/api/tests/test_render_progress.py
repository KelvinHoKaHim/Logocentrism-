"""Live render progress fields and polling visibility during chapter synthesis."""

from __future__ import annotations

import asyncio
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
from app.services.tts.mock_provider import MockTTSProvider
from app.tasks.pipeline import get_storage_dep, get_tts_provider_dep
from tests.test_api_e2e import _build_fiction_epub


async def _prepare_directed_book(
    client: AsyncClient,
    headers: dict[str, str],
) -> tuple[str, str]:
    presign = await client.post(
        "/v1/books/presign-upload",
        json={"source_format": "epub"},
        headers=headers,
    )
    assert presign.status_code == 200
    upload_path = urlparse(presign.json()["upload_url"]).path
    put_resp = await client.put(
        upload_path,
        content=_build_fiction_epub(),
        headers={**headers, "Content-Type": "application/epub+zip"},
    )
    assert put_resp.status_code == 200
    create = await client.post(
        "/v1/books",
        json={
            "id": presign.json()["resource_id"],
            "title": "Night Ferry",
            "source_r2_key": presign.json()["r2_key"],
            "source_format": "epub",
            "mode": "fiction",
            "primary_lang": "yue",
            "cantonese_register": "adapted_yue",
            "soundscape_mode": "audio_drama",
        },
        headers=headers,
    )
    assert create.status_code == 201
    book_id = create.json()["id"]

    for _ in range(80):
        current = await client.get(f"/v1/books/{book_id}", headers=headers)
        assert current.status_code == 200
        payload = current.json()
        if payload["status"] == "awaiting_cast_review":
            return book_id, payload["chapters"][0]["id"]
        if payload["status"] == "failed":
            raise AssertionError(payload)
        await asyncio.sleep(0.1)
    raise AssertionError("Book did not reach awaiting_cast_review.")


@pytest.mark.asyncio
async def test_render_progress_fields_are_visible_while_chapter_is_rendering(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "render-progress.db"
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

    slow_provider = MockTTSProvider()
    original_synthesize = slow_provider.synthesize_cached

    async def _slow_synthesize(*args: object, **kwargs: object):
        await asyncio.sleep(0.35)
        return await original_synthesize(*args, **kwargs)

    monkeypatch.setattr(slow_provider, "synthesize_cached", _slow_synthesize)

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

            seen_live_position = False
            observed: dict[str, object] | None = None
            finished: dict[str, object] | None = None
            for _ in range(80):
                poll = await client.get(f"/v1/books/{book_id}", headers=headers)
                assert poll.status_code == 200
                payload = poll.json()
                progress = payload["progress_json"]
                if (
                    payload["status"] == "rendering"
                    and progress.get("stage") == "rendering"
                    and progress.get("current_chapter_title")
                    and progress.get("lines_total", 0) >= 1
                    and "current_line_index" in progress
                    and progress.get("chapters_done", 1) == 0
                ):
                    seen_live_position = True
                    observed = progress
                if payload["status"] in {"ready", "failed"}:
                    finished = payload
                    break
                await asyncio.sleep(0.05)

            assert finished is not None
            assert finished["status"] == "ready"
            assert finished["progress_json"]["stage"] == "ready"
            assert (
                finished["progress_json"]["chapters_done"]
                == finished["progress_json"]["chapters_total"]
            )
            assert seen_live_position, (
                "Polling clients never saw chapter/line progress while rendering was still running."
            )
            assert observed is not None
            assert observed["current_chapter_index"] == 0
            assert isinstance(observed["current_chapter_title"], str)
            assert observed["current_chapter_title"]
            assert int(observed["lines_total"]) >= 1
            assert int(observed["current_line_index"]) >= 0
            assert "lines_done" in observed
    finally:
        await engine.dispose()
