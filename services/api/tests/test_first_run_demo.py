"""First-run starter voices remain available without recreating Harbor Lights."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from urllib.parse import urlparse

from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings, get_settings
from app.db import DEMO_BOOK_ID, Base, create_db_engine
from app.db.session import get_db_session
from app.main import create_app
from app.services.storage import LocalDiskStorageBackend
from app.tasks.pipeline import get_storage_dep


def test_fresh_account_receives_starter_voices_and_playable_demo_chapter(tmp_path: Path) -> None:
    db_path = tmp_path / "demo.db"
    db_url = f"sqlite+aiosqlite:///{db_path}"
    storage_dir = tmp_path / "storage"
    storage = LocalDiskStorageBackend(storage_dir, public_base_url="http://testserver")
    test_settings = Settings(
        app_env="test",
        storage_mode="local",
        local_storage_path=str(storage_dir),
        llm_mode="mock",
        tts_provider="mock",
        auto_seed_demo=True,
    )

    engine = create_db_engine(db_url)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async def _init_db() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(_init_db())

    app = create_app()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_storage_dep] = lambda: storage
    app.dependency_overrides[get_settings] = lambda: test_settings

    user_1 = str(uuid.uuid4())
    user_2 = str(uuid.uuid4())

    try:
        with TestClient(app) as client:
            # 1. Fresh user Tab 1: 6 starter voices with playable WAV sample_urls
            voices_resp = client.get("/v1/voices", headers={"X-User-Id": user_1})
            assert voices_resp.status_code == 200
            voices = voices_resp.json()
            assert len(voices) == 6
            langs: set[str] = set()
            for v in voices:
                langs.update(v["profile_json"]["languages_detected"])
                assert v["sample_url"] is not None
                wav_path = urlparse(v["sample_url"]).path
                wav_resp = client.get(wav_path)
                assert wav_resp.status_code == 200
                assert wav_resp.content[:4] == b"RIFF"
            assert {"en", "zh", "yue"}.issubset(langs)
            starter = voices[0]
            starter_ref = starter.get("ref_text") or ""
            blocked = client.patch(
                f"/v1/voices/{starter['id']}",
                json={"ref_text": "must not overwrite starter transcript"},
                headers={"X-User-Id": user_1},
            )
            assert blocked.status_code == 403
            relisted = client.get("/v1/voices", headers={"X-User-Id": user_1}).json()
            unchanged = next(item for item in relisted if item["id"] == starter["id"])
            assert (unchanged.get("ref_text") or "") == starter_ref
            starter_ref_key = starter["ref_wav_r2_key"]
            starter_sample_path = urlparse(starter["sample_url"]).path
            starter_sample = client.get(starter_sample_path).content
            preview_resp = client.post(
                f"/v1/voices/{starter['id']}/preview",
                json={
                    "text": "Rain drummed against the ferry terminal glass.",
                    "lang": "en",
                    "style_prompt": "(calm, measured, natural)",
                },
            )
            assert preview_resp.status_code == 200
            preview_body = preview_resp.json()
            assert preview_body["audio_url"]
            after_preview = client.get("/v1/voices", headers={"X-User-Id": user_1}).json()
            previewed = next(item for item in after_preview if item["id"] == starter["id"])
            assert previewed["ref_wav_r2_key"] == starter_ref_key
            assert previewed["is_starter"] is True
            assert client.get(urlparse(previewed["sample_url"]).path).content == starter_sample

            # 2. Listing books seeds starter assets and does not recreate Harbor Lights
            books_resp = client.get("/v1/books", headers={"X-User-Id": user_1})
            assert books_resp.status_code == 200
            books = books_resp.json()
            assert all(book["id"] != str(DEMO_BOOK_ID) for book in books)
            assert all(book["title"] != "Harbor Lights / 維港燈影" for book in books)
            assert (
                client.get(
                    f"/v1/books/{DEMO_BOOK_ID}",
                    headers={"X-User-Id": user_1},
                ).status_code
                == 404
            )

            # 3. Private book created by user_1 remains forbidden (403) to user_2
            presign_resp = client.post(
                "/v1/books/presign-upload",
                json={"source_format": "epub"},
                headers={"X-User-Id": user_1},
            )
            assert presign_resp.status_code == 200
            from tests.test_api_e2e import _build_fiction_epub

            put_resp = client.put(
                urlparse(presign_resp.json()["upload_url"]).path,
                content=_build_fiction_epub(),
                headers={"Content-Type": "application/epub+zip"},
            )
            assert put_resp.status_code == 200
            create_resp = client.post(
                "/v1/books",
                json={
                    "id": presign_resp.json()["resource_id"],
                    "title": "Private Book",
                    "source_r2_key": presign_resp.json()["r2_key"],
                    "source_format": "epub",
                    "mode": "fiction",
                    "primary_lang": "yue",
                },
                headers={"X-User-Id": user_1},
            )
            assert create_resp.status_code == 201
            private_id = create_resp.json()["id"]
            assert (
                client.get(f"/v1/books/{private_id}", headers={"X-User-Id": user_2}).status_code
                == 403
            )
            listed_u2 = client.get("/v1/books", headers={"X-User-Id": user_2})
            assert listed_u2.status_code == 200
            assert private_id not in {book["id"] for book in listed_u2.json()}
    finally:
        asyncio.run(engine.dispose())
