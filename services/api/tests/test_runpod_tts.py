"""Integration tests for RunPodGPTSoVITSProvider, retries, training pod, and webhook (T6.2)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings, get_settings
from app.db import Base, Book, Chapter, ScriptLine, create_db_engine
from app.db.session import get_db_session
from app.main import create_app
from app.services.storage import LocalDiskStorageBackend
from app.services.tts import (
    EmotionClipConfig,
    MockTTSProvider,
    RunPodGPTSoVITSProvider,
    VoiceConfig,
)
from app.services.tts.runpod_gptsovits import (
    build_training_pod_command,
    format_line_payload,
    launch_ondemand_training_pod,
)
from app.tasks.pipeline import get_storage_dep, get_tts_provider_dep


async def test_runpod_provider_retries_503_and_formats_single_line_payload(tmp_path: Path) -> None:
    storage = LocalDiskStorageBackend(tmp_path / "r2")
    voice = VoiceConfig(
        voice_id=uuid.uuid4(),
        name="HK Lead",
        model_type="finetuned_v2pro",
        gpt_ckpt_r2_key="voices/v/weights/gpt.ckpt",
        sovits_pth_r2_key="voices/v/weights/sovits.pth",
    )
    emo = EmotionClipConfig(
        slot="tense",
        r2_wav_key=f"voices/{voice.voice_id}/emotions/tense.wav",
        ref_text="緊張對白",
        ref_lang="yue",
    )

    # Confirm single-line payload helper carries explicit (voice_id, emotion_r2_wav_key)
    single_payload = format_line_payload(
        line_id="l-0",
        text="你唔使再講。",
        lang="yue",
        voice_config=voice,
        emotion_clip=emo,
        speed_factor=0.95,
    )
    assert single_payload["emotion_r2_wav_key"] == emo.r2_wav_key
    assert single_payload["gpt_ckpt_r2_key"] == "voices/v/weights/gpt.ckpt"

    attempts = 0
    captured_requests: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        captured_requests.append(json.loads(request.content.decode("utf-8")))
        if attempts == 1:
            return httpx.Response(503, text="worker cold booting")
        clip_key = "clips/mock-hash.wav"
        storage.put_bytes(clip_key, b"RIFF-RUNPOD-WAV", content_type="audio/wav")
        return httpx.Response(
            200,
            json={"output": {"results": [{"clip_hash": "mock-hash", "clip_r2_key": clip_key}]}},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        provider = RunPodGPTSoVITSProvider(
            api_key="rp-key",
            endpoint_id="ep-123",
            storage=storage,
            webhook_base_url="https://api.example.com",
            http_client=http_client,
            retry_backoff_seconds=0.001,
        )
        wav = await provider.synthesize_line("你唔使再講。", "yue", voice, emo, 0.95)

    assert attempts == 2
    assert wav == b"RIFF-RUNPOD-WAV"
    assert len(captured_requests[0]["input"]["lines"]) == 1
    assert captured_requests[0]["input"]["lines"][0]["emotion_r2_wav_key"] == emo.r2_wav_key


async def test_ondemand_training_pod_command_auto_terminates() -> None:
    vid = uuid.uuid4()
    jid = uuid.uuid4()
    cmd = build_training_pod_command(
        voice_id=vid,
        job_id=jid,
        webhook_url="https://api.example.com/v1/webhooks/runpod",
    )
    assert "runpodctl remove pod" in cmd
    assert "EXIT" in cmd
    assert f"voices/{vid}/weights/gpt.ckpt" in cmd

    captured: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        assert "api_key" not in request.url.params
        assert request.headers.get("Authorization") == "Bearer rp-key"
        assert request.headers.get("User-Agent") == "runpod-python/2.5.0"
        assert request.method == "POST"
        assert request.url.path == "/v2/pods"
        captured.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            201,
            json={"id": "pod-abc", "desiredStatus": "RUNNING"},
        )

    cfg = Settings(
        runpod_api_key="rp-key",
        runpod_training_gpu_type="NVIDIA L4",
        public_webhook_base_url="https://api.example.com",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        res = await launch_ondemand_training_pod(
            voice_id=vid,
            job_id=jid,
            settings=cfg,
            http_client=http_client,
        )

    assert res["id"] == "pod-abc"
    assert captured[0]["gpu"] == {"id": "NVIDIA L4", "count": 1, "minCudaVersion": "12.4"}
    assert captured[0]["cloud"] == "SECURE"
    assert "runpodctl remove pod" in captured[0]["args"]


def test_tts_provider_fallback_to_mock_and_chapter_webhook_restitch(tmp_path: Path) -> None:
    mock_cfg = Settings(tts_provider="mock")
    assert isinstance(get_tts_provider_dep(mock_cfg), MockTTSProvider)

    rp_cfg = Settings(
        tts_provider="runpod_gptsovits",
        runpod_api_key="k",
        runpod_tts_endpoint_id="ep",
    )
    assert isinstance(get_tts_provider_dep(rp_cfg), RunPodGPTSoVITSProvider)

    # Verify HMAC-signed chapter_render webhook triggers re_stitch_chapter
    db_path = tmp_path / "wh.db"
    storage = LocalDiskStorageBackend(tmp_path / "r2")
    secret = "wh-secret"
    engine = create_db_engine(f"sqlite+aiosqlite:///{db_path}")
    factory = async_sessionmaker(engine, expire_on_commit=False)

    mock_tts = MockTTSProvider()
    wav_bytes = asyncio.run(
        mock_tts.synthesize_line(
            "Hello from RunPod worker.",
            "en",
            VoiceConfig(voice_id=uuid.uuid4(), name="Tester"),
            None,
            1.0,
        )
    )
    clip_key = "clips/rp-ch-line0.wav"
    storage.put_bytes(clip_key, wav_bytes, content_type="audio/wav")

    chapter_id = uuid.uuid4()
    line_id = uuid.uuid4()

    async def _seed() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with factory() as session:
            book = Book(
                user_id=uuid.uuid4(),
                title="Webhook Book",
                source_r2_key="uploads/u/b/source.epub",
                source_format="epub",
                mode="nonfiction",
                primary_lang="en",
            )
            session.add(book)
            await session.flush()
            session.add(
                Chapter(id=chapter_id, book_id=book.id, chapter_index=0, title="Ch 1")
            )
            await session.flush()
            session.add(
                ScriptLine(
                    id=line_id,
                    chapter_id=chapter_id,
                    line_index=0,
                    display_text="Hello from RunPod worker.",
                    spoken_text="Hello from RunPod worker.",
                )
            )
            await session.commit()

    asyncio.run(_seed())

    app = create_app()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_storage_dep] = lambda: storage
    app.dependency_overrides[get_settings] = lambda: Settings(
        app_env="test",
        storage_mode="local",
        local_storage_path=str(tmp_path / "r2"),
        runpod_webhook_secret=secret,
    )

    try:
        with TestClient(app) as client:
            body = json.dumps(
                {
                    "status": "succeeded",
                    "chapter_id": str(chapter_id),
                    "results": [
                        {
                            "line_id": str(line_id),
                            "clip_hash": "rp-ch-line0",
                            "clip_r2_key": clip_key,
                        }
                    ],
                }
            ).encode("utf-8")
            sig = "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
            resp = client.post(
                "/v1/webhooks/runpod",
                content=body,
                headers={"X-RunPod-Signature": sig},
            )
            assert resp.status_code == 200
            assert resp.json()["accepted"] is True
    finally:
        asyncio.run(engine.dispose())
