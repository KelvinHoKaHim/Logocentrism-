"""Dedicated RunPod Serverless LoRA training dispatch and retrain completion."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings, get_settings
from app.db import Base, Job, create_db_engine
from app.db.session import get_db_session
from app.main import create_app
from app.services.storage import LocalDiskStorageBackend
from app.services.tts.runpod_voxcpm import (
    LoraTrainingDispatchError,
    dispatch_lora_training_job,
    format_training_job_payload,
    next_lora_version,
    submit_serverless_training_job,
)
from app.tasks.pipeline import get_storage_dep
from tests.test_api_e2e import _build_wav_bytes


def test_next_lora_version_starts_at_one_and_increments() -> None:
    assert next_lora_version(0) == 1
    assert next_lora_version(1) == 2


def test_format_training_job_payload_is_index_only() -> None:
    voice_id = uuid.uuid4()
    job_id = uuid.uuid4()
    payload = format_training_job_payload(
        voice_id=voice_id,
        job_id=job_id,
        webhook_url="https://api.example.com/v1/webhooks/runpod",
        lora_version=2,
    )
    body = payload["input"]
    assert body["task"] == "train_lora"
    assert body["voice_id"] == str(voice_id)
    assert body["job_id"] == str(job_id)
    assert body["dataset_prefix"] == f"voices/{voice_id}/dataset/"
    assert body["out_lora"] == f"voices/{voice_id}/lora/v2/adapter.safetensors"
    assert body["lora_rank"] == 32
    assert body["lora_version"] == 2
    assert "lines" not in body
    assert "text" not in body


async def test_submit_serverless_training_job_posts_run_not_pods() -> None:
    voice_id = uuid.uuid4()
    job_id = uuid.uuid4()
    captured: list[httpx.Request] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        assert request.method == "POST"
        assert request.url.path == "/v2/train-ep/run"
        assert request.headers.get("Authorization") == "Bearer rp-key"
        body = json.loads(request.content.decode("utf-8"))
        assert body["input"]["task"] == "train_lora"
        assert body["input"]["voice_id"] == str(voice_id)
        return httpx.Response(200, json={"id": "job-queued", "status": "IN_QUEUE"})

    cfg = Settings(
        runpod_api_key="rp-key",
        runpod_voxcpm_endpoint_id="synth-ep",
        runpod_tts_endpoint_id="gptsovits-ep",
        runpod_voxcpm_training_endpoint_id="train-ep",
        public_webhook_base_url="https://api.example.com",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        result = await submit_serverless_training_job(
            voice_id=voice_id,
            job_id=job_id,
            settings=cfg,
            http_client=http_client,
            lora_version=1,
        )

    assert result["id"] == "job-queued"
    assert len(captured) == 1
    assert captured[0].url.path != "/v2/pods"


async def test_missing_training_endpoint_fails_without_launching_pod() -> None:
    launched_pods = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal launched_pods
        if request.url.path.endswith("/pods"):
            launched_pods += 1
        return httpx.Response(500, text="should not be called")

    cfg = Settings(
        runpod_api_key="rp-key",
        runpod_voxcpm_endpoint_id="synth-ep",
        runpod_voxcpm_training_endpoint_id="",
        runpod_lora_training_backend="serverless",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        with pytest.raises(LoraTrainingDispatchError, match="RUNPOD_VOXCPM_TRAINING_ENDPOINT_ID"):
            await dispatch_lora_training_job(
                voice_id=uuid.uuid4(),
                job_id=uuid.uuid4(),
                settings=cfg,
                http_client=http_client,
            )
    assert launched_pods == 0


async def test_training_endpoint_cannot_reuse_synthesis_ids() -> None:
    cfg = Settings(
        runpod_api_key="rp-key",
        runpod_voxcpm_endpoint_id="synth-ep",
        runpod_tts_endpoint_id="3fd26rycjix397",
        runpod_voxcpm_training_endpoint_id="synth-ep",
    )
    with pytest.raises(LoraTrainingDispatchError, match="dedicated training"):
        await dispatch_lora_training_job(
            voice_id=uuid.uuid4(),
            job_id=uuid.uuid4(),
            settings=cfg,
        )


async def test_explicit_ondemand_backend_still_launches_pod() -> None:
    captured: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v2/pods"
        captured.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(201, json={"id": "pod-fallback", "desiredStatus": "RUNNING"})

    cfg = Settings(
        runpod_api_key="rp-key",
        runpod_lora_training_backend="ondemand",
        runpod_voxcpm_training_endpoint_id="",
        public_webhook_base_url="https://api.example.com",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        result = await dispatch_lora_training_job(
            voice_id=uuid.uuid4(),
            job_id=uuid.uuid4(),
            settings=cfg,
            http_client=http_client,
            lora_version=3,
        )
    assert result["id"] == "pod-fallback"
    assert "train_voxcpm_lora.py" in captured[0]["args"]
    assert "lora/v3/adapter.safetensors" in captured[0]["args"]


def _live_train_client(
    tmp_path: Path,
    settings: Settings,
) -> tuple[TestClient, LocalDiskStorageBackend, Any]:
    storage = LocalDiskStorageBackend(tmp_path / "store", public_base_url="http://testserver")
    engine = create_db_engine(f"sqlite+aiosqlite:///{tmp_path / 'train.db'}")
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
    return TestClient(app), storage, engine


def _create_trainable_voice(client: TestClient, headers: dict[str, str]) -> str:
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
            "name": "Serverless Trainee",
            "raw_r2_key": presign.json()["r2_key"],
            "lang_hint": "en",
            "model_type": "zero_shot",
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    voice_id = created.json()["id"]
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
    return voice_id


def test_retrain_without_training_endpoint_returns_503(tmp_path: Path) -> None:
    settings = Settings(
        app_env="test",
        storage_mode="local",
        local_storage_path=str(tmp_path / "store"),
        llm_mode="mock",
        tts_provider="runpod_voxcpm",
        auto_seed_demo=False,
        runpod_api_key="rp-key",
        runpod_voxcpm_endpoint_id="synth-ep",
        runpod_tts_endpoint_id="gptsovits-ep",
        runpod_voxcpm_training_endpoint_id="",
        runpod_lora_training_backend="serverless",
    )
    client, _storage, engine = _live_train_client(tmp_path, settings)
    headers = {"X-User-Id": str(uuid.uuid4())}
    try:
        with client:
            voice_id = _create_trainable_voice(client, headers)
            trained = client.post(f"/v1/voices/{voice_id}/train-lora", headers=headers)
            assert trained.status_code == 503, trained.text
            assert "RUNPOD_VOXCPM_TRAINING_ENDPOINT_ID" in trained.json()["detail"]
            listed = client.get("/v1/voices", headers=headers)
            assert listed.status_code == 200
            voice = next(item for item in listed.json() if item["id"] == voice_id)
            assert voice["training_status"] == "failed"
    finally:
        asyncio.run(engine.dispose())


def test_retrain_submits_serverless_job_and_webhook_marks_ready(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[dict[str, Any]] = []

    async def _fake_dispatch(**kwargs: Any) -> dict[str, Any]:
        captured.append(kwargs)
        return {"id": "rp-train-1", "status": "IN_QUEUE"}

    monkeypatch.setattr(
        "app.services.tts.runpod_voxcpm.dispatch_lora_training_job",
        _fake_dispatch,
    )
    secret = "train-webhook-secret"
    settings = Settings(
        app_env="test",
        storage_mode="local",
        local_storage_path=str(tmp_path / "store"),
        llm_mode="mock",
        tts_provider="runpod_voxcpm",
        auto_seed_demo=False,
        runpod_api_key="rp-key",
        runpod_voxcpm_endpoint_id="synth-ep",
        runpod_tts_endpoint_id="gptsovits-ep",
        runpod_voxcpm_training_endpoint_id="train-ep",
        runpod_webhook_secret=secret,
        public_webhook_base_url="https://api.example.com",
    )
    client, _storage, engine = _live_train_client(tmp_path, settings)
    headers = {"X-User-Id": str(uuid.uuid4())}
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        with client:
            voice_id = _create_trainable_voice(client, headers)
            trained = client.post(f"/v1/voices/{voice_id}/train-lora", headers=headers)
            assert trained.status_code == 200, trained.text
            body = trained.json()
            assert body["training_status"] == "training"
            assert body["model_type"] == "zero_shot"
            assert captured, "expected serverless training dispatch"
            assert str(captured[0]["voice_id"]) == voice_id
            assert captured[0]["lora_version"] == 1

            async def _job_id() -> str:
                async with factory() as session:
                    from sqlalchemy import select

                    job = (
                        await session.execute(
                            select(Job).where(
                                Job.target_id == uuid.UUID(voice_id),
                                Job.job_type == "voice_lora_train",
                            )
                        )
                    ).scalar_one()
                    return str(job.id)

            job_id = asyncio.run(_job_id())
            webhook = {
                "job_id": job_id,
                "voice_id": voice_id,
                "status": "succeeded",
                "lora_r2_key": f"voices/{voice_id}/lora/v1/adapter.safetensors",
                "lora_version": 1,
            }
            raw = json.dumps(webhook, separators=(",", ":")).encode("utf-8")
            signature = hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
            done = client.post(
                "/v1/webhooks/runpod",
                content=raw,
                headers={"X-RunPod-Signature": signature, "Content-Type": "application/json"},
            )
            assert done.status_code == 200, done.text
            listed = client.get("/v1/voices", headers=headers)
            assert listed.status_code == 200
            ready = next(item for item in listed.json() if item["id"] == voice_id)
            assert ready["training_status"] == "ready"
            assert ready["model_type"] == "lora_voxcpm2"
            assert ready["lora_version"] == 1
            assert ready["lora_r2_key"].endswith("/lora/v1/adapter.safetensors")
    finally:
        asyncio.run(engine.dispose())


def test_mock_retrain_still_completes_without_runpod(tmp_path: Path) -> None:
    settings = Settings(
        app_env="test",
        storage_mode="local",
        local_storage_path=str(tmp_path / "store"),
        llm_mode="mock",
        tts_provider="mock",
        auto_seed_demo=False,
    )
    client, storage, engine = _live_train_client(tmp_path, settings)
    headers = {"X-User-Id": str(uuid.uuid4())}
    try:
        with client:
            voice_id = _create_trainable_voice(client, headers)
            trained = client.post(f"/v1/voices/{voice_id}/train-lora", headers=headers)
            assert trained.status_code == 200, trained.text
            assert trained.json()["training_status"] == "ready"
            assert trained.json()["model_type"] == "lora_voxcpm2"
            assert storage.object_exists(f"voices/{voice_id}/dataset/000.txt")
    finally:
        asyncio.run(engine.dispose())
