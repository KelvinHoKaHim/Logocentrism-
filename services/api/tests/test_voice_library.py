"""Owner edit/delete for custom voices, including sample add/remove and retrain."""

from __future__ import annotations

import asyncio
import io
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from urllib.parse import urlparse

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings, get_settings
from app.db import Base, create_db_engine, seed_starter_voices
from app.db.models import Book
from app.db.session import get_db_session
from app.main import create_app
from app.services.storage import LocalDiskStorageBackend
from app.tasks.pipeline import get_storage_dep
from tests.test_api_e2e import _build_wav_bytes


def _synth_wav_bytes(duration_s: float, freq_hz: float = 180.0, amp: float = 0.28) -> bytes:
    sr = 24_000
    t = np.linspace(0.0, duration_s, int(sr * duration_s), endpoint=False)
    wave = (amp * np.sin(2.0 * np.pi * freq_hz * t)).astype(np.float32)
    buf = io.BytesIO()
    sf.write(buf, wave, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def _make_app(tmp_path: Path, *, seed_starters: bool = False):
    db_path = tmp_path / "voices.db"
    storage = LocalDiskStorageBackend(tmp_path / "store", public_base_url="http://testserver")
    settings = Settings(
        app_env="test",
        storage_mode="local",
        local_storage_path=str(tmp_path / "store"),
        llm_mode="mock",
        tts_provider="mock",
        auto_seed_demo=False,
    )
    engine = create_db_engine(f"sqlite+aiosqlite:///{db_path}")
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def _init() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        if seed_starters:
            async with factory() as session:
                await seed_starter_voices(session)
                await session.commit()

    asyncio.run(_init())
    app = create_app()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_storage_dep] = lambda: storage
    app.dependency_overrides[get_settings] = lambda: settings
    return app, engine, storage, factory


def _create_voice(client: TestClient, headers: dict[str, str], wav: bytes, name: str) -> dict:
    presign = client.post(
        "/v1/voices/presign-upload",
        json={"filename": "clip.wav", "content_type": "audio/wav"},
        headers=headers,
    )
    assert presign.status_code == 200, presign.text
    client.put(
        urlparse(presign.json()["upload_url"]).path,
        content=wav,
        headers={"Content-Type": "audio/wav"},
    )
    created = client.post(
        "/v1/voices",
        json={
            "id": presign.json()["resource_id"],
            "name": name,
            "raw_r2_key": presign.json()["r2_key"],
            "lang_hint": "en",
            "model_type": "zero_shot",
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    return created.json()


def test_owner_can_edit_add_remove_samples_and_retrain(tmp_path: Path) -> None:
    app, engine, storage, _factory = _make_app(tmp_path)
    owner = str(uuid.uuid4())
    headers = {"X-User-Id": owner}
    try:
        with TestClient(app) as client:
            created = _create_voice(client, headers, _build_wav_bytes(3.0), "Owner Voice")
            voice_id = created["id"]
            assert created["dataset_clip_count"] == 1

            renamed = client.patch(
                f"/v1/voices/{voice_id}",
                json={"name": "Renamed Voice"},
                headers=headers,
            )
            assert renamed.status_code == 200, renamed.text
            assert renamed.json()["name"] == "Renamed Voice"

            listed = client.get(f"/v1/voices/{voice_id}/samples", headers=headers)
            assert listed.status_code == 200, listed.text
            listed_samples = listed.json()["samples"]
            assert len(listed_samples) == 1
            assert listed_samples[0]["audio_url"]

            presign = client.post(
                "/v1/voices/presign-upload",
                json={
                    "voice_id": voice_id,
                    "filename": "long.wav",
                    "content_type": "audio/wav",
                },
                headers=headers,
            )
            assert presign.status_code == 200, presign.text
            client.put(
                urlparse(presign.json()["upload_url"]).path,
                content=_synth_wav_bytes(30.0),
                headers={"Content-Type": "audio/wav"},
            )
            added = client.post(
                f"/v1/voices/{voice_id}/samples",
                json={"raw_r2_key": presign.json()["r2_key"]},
                headers=headers,
            )
            assert added.status_code == 200, added.text
            added_body = added.json()
            assert added_body["voice"]["dataset_clip_count"] == 6
            assert len(added_body["samples"]) == 6
            for sample in added_body["samples"]:
                assert sample["ref_text"].strip()
                wav_key = f"voices/{voice_id}/dataset/{sample['clip_idx']:03d}.wav"
                assert storage.object_exists(wav_key)

            removed = client.delete(f"/v1/voices/{voice_id}/samples/1", headers=headers)
            assert removed.status_code == 200, removed.text
            assert removed.json()["voice"]["dataset_clip_count"] == 5
            assert [item["clip_idx"] for item in removed.json()["samples"]] == [0, 1, 2, 3, 4]

            trained = client.post(f"/v1/voices/{voice_id}/train-lora", headers=headers)
            assert trained.status_code == 200, trained.text
            assert trained.json()["model_type"] == "lora_voxcpm2"
            assert trained.json()["lora_version"] >= 1
    finally:
        asyncio.run(engine.dispose())


def test_delete_custom_voice_leaves_books_starters_and_other_users(tmp_path: Path) -> None:
    app, engine, storage, factory = _make_app(tmp_path, seed_starters=True)
    owner = uuid.uuid4()
    other = uuid.uuid4()
    owner_headers = {"X-User-Id": str(owner)}
    other_headers = {"X-User-Id": str(other)}
    try:
        with TestClient(app) as client:
            starters = client.get("/v1/voices", headers=owner_headers).json()
            starter = next(item for item in starters if item["is_starter"])
            starter_name = starter["name"]

            owned = _create_voice(client, owner_headers, _build_wav_bytes(3.0), "Mine")
            other_voice = _create_voice(client, other_headers, _build_wav_bytes(3.0), "Theirs")

            book_id = uuid.uuid4()

            async def _insert_book() -> None:
                async with factory() as session:
                    session.add(
                        Book(
                            id=book_id,
                            user_id=owner,
                            title="Keep This Book",
                            source_r2_key=f"uploads/{owner}/{book_id}/source.epub",
                            source_format="epub",
                            mode="fiction",
                            primary_lang="en",
                            status="ready",
                        )
                    )
                    await session.commit()

            asyncio.run(_insert_book())

            blocked_starter = client.delete(f"/v1/voices/{starter['id']}", headers=owner_headers)
            assert blocked_starter.status_code == 403
            blocked_edit = client.patch(
                f"/v1/voices/{starter['id']}",
                json={"name": "Hacked Starter"},
                headers=owner_headers,
            )
            assert blocked_edit.status_code == 403
            blocked_sample = client.post(
                f"/v1/voices/{starter['id']}/samples",
                json={"raw_r2_key": "voices/missing.wav"},
                headers=owner_headers,
            )
            assert blocked_sample.status_code == 403

            forbidden = client.delete(f"/v1/voices/{owned['id']}", headers=other_headers)
            assert forbidden.status_code == 403

            deleted = client.delete(f"/v1/voices/{owned['id']}", headers=owner_headers)
            assert deleted.status_code == 200, deleted.text
            assert deleted.json()["deleted"] is True

            remaining = client.get("/v1/voices", headers=owner_headers).json()
            remaining_ids = {item["id"] for item in remaining}
            assert owned["id"] not in remaining_ids
            assert starter["id"] in remaining_ids
            unchanged = next(item for item in remaining if item["id"] == starter["id"])
            assert unchanged["name"] == starter_name
            assert storage.list_keys_with_prefix(f"voices/{owned['id']}/") == []

            other_list = client.get("/v1/voices", headers=other_headers).json()
            assert any(item["id"] == other_voice["id"] for item in other_list)

            async def _book_still_there() -> str | None:
                async with factory() as session:
                    book = await session.get(Book, book_id)
                    return None if book is None else book.title

            assert asyncio.run(_book_still_there()) == "Keep This Book"
    finally:
        asyncio.run(engine.dispose())
