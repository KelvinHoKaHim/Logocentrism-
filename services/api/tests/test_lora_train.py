"""LoRA dataset clip counting and train-lora gate (T5.2 / T6.2)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from urllib.parse import urlparse

from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings, get_settings
from app.db import Base, create_db_engine
from app.db.session import get_db_session
from app.main import create_app
from app.services.storage import LocalDiskStorageBackend
from app.tasks.pipeline import get_storage_dep
from tests.test_api_e2e import _build_wav_bytes


def test_train_lora_requires_five_dataset_clips(tmp_path: Path) -> None:
    db_path = tmp_path / "lora.db"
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

    asyncio.run(_init())
    app = create_app()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_storage_dep] = lambda: storage
    app.dependency_overrides[get_settings] = lambda: settings

    user_id = str(uuid.uuid4())
    headers = {"X-User-Id": user_id}
    try:
        with TestClient(app) as client:
            presign = client.post(
                "/v1/voices/presign-upload",
                json={"filename": "clip.wav", "content_type": "audio/wav"},
                headers=headers,
            )
            client.put(
                urlparse(presign.json()["upload_url"]).path,
                content=_build_wav_bytes(),
                headers={"Content-Type": "audio/wav"},
            )
            created = client.post(
                "/v1/voices",
                json={
                    "id": presign.json()["resource_id"],
                    "name": "LoRA Candidate",
                    "raw_r2_key": presign.json()["r2_key"],
                    "lang_hint": "en",
                    "model_type": "zero_shot",
                },
                headers=headers,
            )
            assert created.status_code == 201
            voice_id = created.json()["id"]
            assert created.json()["dataset_clip_count"] == 1

            too_few = client.post(f"/v1/voices/{voice_id}/train-lora", headers=headers)
            assert too_few.status_code == 400

            for clip_idx in range(1, 5):
                extra = client.post(
                    "/v1/voices/presign-upload",
                    json={"voice_id": voice_id, "clip_idx": clip_idx},
                    headers=headers,
                )
                client.put(
                    urlparse(extra.json()["upload_url"]).path,
                    content=_build_wav_bytes(),
                    headers={"Content-Type": "audio/wav"},
                )

            trained = client.post(f"/v1/voices/{voice_id}/train-lora", headers=headers)
            assert trained.status_code == 200, trained.text
            body = trained.json()
            assert body["model_type"] == "lora_voxcpm2"
            assert body["dataset_clip_count"] == 5
            assert body["lora_version"] >= 1
            for clip_idx in range(5):
                txt_key = f"voices/{voice_id}/dataset/{clip_idx:03d}.txt"
                assert storage.object_exists(txt_key), txt_key
                assert storage.get_bytes(txt_key).decode("utf-8").strip()
            assert storage.object_exists(f"voices/{voice_id}/dataset/transcripts.json")
    finally:
        asyncio.run(engine.dispose())
