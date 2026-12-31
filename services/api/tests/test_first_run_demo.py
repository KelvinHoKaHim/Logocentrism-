"""First-run demo chapter and starter voice pack integration tests (T7.1)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from urllib.parse import urlparse

from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings, get_settings
from app.db import DEMO_BOOK_ID, DEMO_CHAPTER_ID, Base, create_db_engine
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

            # 2. Fresh user Tab 3: playable ~60s bilingual demo chapter
            books_resp = client.get("/v1/books", headers={"X-User-Id": user_1})
            assert books_resp.status_code == 200
            books = books_resp.json()
            assert len(books) == 1
            demo = books[0]
            assert demo["id"] == str(DEMO_BOOK_ID)
            assert demo["title"] == "Harbor Lights / 維港燈影"
            assert demo["status"] == "ready"
            assert len(demo["chapters"]) == 1
            assert demo["chapters"][0]["id"] == str(DEMO_CHAPTER_ID)

            # Cast & Script read access
            cast_resp = client.get(
                f"/v1/books/{DEMO_BOOK_ID}/cast",
                headers={"X-User-Id": user_1},
            )
            assert cast_resp.status_code == 200
            assert cast_resp.json()["narrator"] is not None
            assert len(cast_resp.json()["characters"]) == 2

            script_resp = client.get(
                f"/v1/books/{DEMO_BOOK_ID}/chapters/{DEMO_CHAPTER_ID}/script",
                headers={"X-User-Id": user_1},
            )
            assert script_resp.status_code == 200
            assert len(script_resp.json()["lines"]) == 10
            assert script_resp.json()["lines"][0]["sfx_cue"] is not None
            assert storage.object_exists("sound_vault/bgm/noir_tension.wav")
            assert storage.object_exists("sound_vault/ambience/rain_on_window.wav")
            assert storage.object_exists("sound_vault/bgm/childhood.wav")

            # Playback endpoint returns real mastered .m4a and 10-line sync manifest (~60s)
            pb_resp = client.get(
                f"/v1/books/{DEMO_BOOK_ID}/chapters/{DEMO_CHAPTER_ID}/playback",
                headers={"X-User-Id": user_1},
            )
            assert pb_resp.status_code == 200
            pb = pb_resp.json()
            assert 55_000 <= pb["duration_ms"] <= 65_000
            manifest = pb["sync_manifest"]
            assert len(manifest["lines"]) == 10
            assert manifest["lines"][0]["start_ms"] == 0
            for i in range(1, len(manifest["lines"])):
                assert manifest["lines"][i]["start_ms"] >= manifest["lines"][i - 1]["end_ms"]

            m4a_resp = client.get(urlparse(pb["audio_url"]).path)
            assert m4a_resp.status_code == 200
            assert len(m4a_resp.content) > 10_000

            # 3. Second fresh user also sees & plays the shared demo book
            books_u2 = client.get("/v1/books", headers={"X-User-Id": user_2})
            assert books_u2.status_code == 200
            assert any(b["id"] == str(DEMO_BOOK_ID) for b in books_u2.json())
            pb_u2 = client.get(
                f"/v1/books/{DEMO_BOOK_ID}/chapters/{DEMO_CHAPTER_ID}/playback",
                headers={"X-User-Id": user_2},
            )
            assert pb_u2.status_code == 200

            # 4. Private book created by user_1 remains forbidden (403) to user_2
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
            assert (
                client.patch(
                    f"/v1/books/{DEMO_BOOK_ID}/characters/{cast_resp.json()['narrator']['id']}",
                    json={"assigned_voice_id": voices[0]["id"]},
                    headers={"X-User-Id": user_2},
                ).status_code
                == 403
            )
    finally:
        asyncio.run(engine.dispose())
