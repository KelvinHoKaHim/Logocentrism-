"""Long voice uploads keep a short zero-shot clip and split leftover speech."""

from __future__ import annotations

import asyncio
import io
import json
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from urllib.parse import urlparse

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings, get_settings
from app.db import Base, create_db_engine
from app.db.session import get_db_session
from app.main import create_app
from app.services.lora_dataset import expand_long_dataset_clips
from app.services.storage import LocalDiskStorageBackend, voice_dataset_clip_key
from app.services.voice_tagger import build_voice_dataset_clips, extract_clean_reference_clip
from app.tasks.pipeline import get_storage_dep


def _synth_wav_bytes(duration_s: float, freq_hz: float = 180.0, amp: float = 0.28) -> bytes:
    sr = 24_000
    t = np.linspace(0.0, duration_s, int(sr * duration_s), endpoint=False)
    wave = (amp * np.sin(2.0 * np.pi * freq_hz * t)).astype(np.float32)
    buf = io.BytesIO()
    sf.write(buf, wave, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def _wav_seconds(wav_bytes: bytes) -> float:
    data, sr = sf.read(io.BytesIO(wav_bytes))
    return float(len(data)) / float(sr)


def test_thirty_second_upload_keeps_short_reference_and_splits_remainder() -> None:
    raw = _synth_wav_bytes(30.0)
    ref_wav, ref_ms = extract_clean_reference_clip(raw)
    built_ref, built_ms, clips = build_voice_dataset_clips(raw)

    assert 5500 <= ref_ms <= 6500
    assert 5.5 <= _wav_seconds(ref_wav) <= 6.5
    assert built_ms == ref_ms
    assert built_ref == ref_wav
    assert len(clips) == 5
    assert clips[0][0] == ref_wav
    total_s = 0.0
    for wav_bytes, duration_ms in clips:
        seconds = _wav_seconds(wav_bytes)
        assert 1.0 <= seconds <= 8.5
        assert abs(seconds * 1000.0 - duration_ms) < 50
        total_s += seconds
    assert 28.5 <= total_s <= 31.5


def test_short_upload_stays_one_dataset_clip() -> None:
    raw = _synth_wav_bytes(5.0)
    ref_wav, ref_ms, clips = build_voice_dataset_clips(raw)
    assert len(clips) == 1
    assert clips[0][0] == ref_wav
    assert clips[0][1] == ref_ms
    assert 4.5 <= _wav_seconds(ref_wav) <= 5.5


def test_split_skips_silent_remainder() -> None:
    sr = 24_000
    t = np.linspace(0.0, 6.0, sr * 6, endpoint=False)
    speech = (0.3 * np.sin(2.0 * np.pi * 170.0 * t)).astype(np.float32)
    silence = np.zeros(sr * 12, dtype=np.float32)
    full = np.concatenate([speech, silence, speech, silence])
    buf = io.BytesIO()
    sf.write(buf, full, sr, format="WAV", subtype="PCM_16")

    _ref, _ms, clips = build_voice_dataset_clips(buf.getvalue())
    assert len(clips) >= 2
    for wav_bytes, _duration_ms in clips:
        data, out_sr = sf.read(io.BytesIO(wav_bytes))
        rms = float(np.sqrt(np.mean(np.square(data, dtype=np.float64))))
        assert rms > 0.01
        assert len(data) / out_sr <= 8.5


def test_create_voice_from_thirty_seconds_writes_five_transcribed_clips(tmp_path: Path) -> None:
    db_path = tmp_path / "split.db"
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
                json={"filename": "memo30.wav", "content_type": "audio/wav"},
                headers=headers,
            )
            client.put(
                urlparse(presign.json()["upload_url"]).path,
                content=_synth_wav_bytes(30.0),
                headers={"Content-Type": "audio/wav"},
            )
            created = client.post(
                "/v1/voices",
                json={
                    "id": presign.json()["resource_id"],
                    "name": "Thirty Second Voice",
                    "raw_r2_key": presign.json()["r2_key"],
                    "lang_hint": "en",
                    "model_type": "zero_shot",
                },
                headers=headers,
            )
            assert created.status_code == 201, created.text
            body = created.json()
            voice_id = body["id"]
            assert body["dataset_clip_count"] == 5
            ref_wav = storage.get_bytes(f"voices/{voice_id}/ref.wav")
            assert 5.5 <= _wav_seconds(ref_wav) <= 6.5
            total_s = 0.0
            for clip_idx in range(5):
                wav_key = f"voices/{voice_id}/dataset/{clip_idx:03d}.wav"
                txt_key = f"voices/{voice_id}/dataset/{clip_idx:03d}.txt"
                assert storage.object_exists(wav_key), wav_key
                assert storage.object_exists(txt_key), txt_key
                assert storage.get_bytes(txt_key).decode("utf-8").strip()
                seconds = _wav_seconds(storage.get_bytes(wav_key))
                assert 1.0 <= seconds <= 8.5
                total_s += seconds
            assert 28.5 <= total_s <= 31.5
            assert storage.get_bytes(f"voices/{voice_id}/dataset/000.wav") == ref_wav

            listed = client.get(f"/v1/voices/{voice_id}/samples", headers=headers)
            assert listed.status_code == 200, listed.text
            samples = listed.json()["samples"]
            assert len(samples) == 5
            for sample in samples:
                assert sample["audio_url"], sample
                audio = client.get(urlparse(sample["audio_url"]).path)
                assert audio.status_code == 200, audio.text
                assert audio.content[:4] == b"RIFF"
                assert 1.0 <= _wav_seconds(audio.content) <= 8.5

            trained = client.post(f"/v1/voices/{voice_id}/train-lora", headers=headers)
            assert trained.status_code == 200, trained.text
            assert trained.json()["dataset_clip_count"] == 5
            assert trained.json()["model_type"] == "lora_voxcpm2"
            transcripts = storage.get_bytes(f"voices/{voice_id}/dataset/transcripts.json")
            mapping = json.loads(transcripts.decode("utf-8"))
            assert sorted(mapping) == [f"{idx:03d}.wav" for idx in range(5)]
    finally:
        asyncio.run(engine.dispose())


def test_expand_long_dataset_clip_splits_legacy_thirty_second_wav(tmp_path: Path) -> None:
    storage = LocalDiskStorageBackend(tmp_path / "store", public_base_url="http://testserver")
    voice_id = uuid.uuid4()
    storage.put_bytes(
        voice_dataset_clip_key(voice_id, 0),
        _synth_wav_bytes(30.0),
        content_type="audio/wav",
    )
    count = expand_long_dataset_clips(storage, voice_id)
    assert count == 5
    total_s = 0.0
    for clip_idx in range(5):
        wav = storage.get_bytes(voice_dataset_clip_key(voice_id, clip_idx))
        seconds = _wav_seconds(wav)
        assert 1.0 <= seconds <= 8.5
        total_s += seconds
    assert 28.5 <= total_s <= 31.5
