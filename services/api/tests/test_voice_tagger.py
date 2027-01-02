"""Tests for Qwen3.8-Omni-Flash voice auto-categorizer and audio slicer (T2.2)."""

from __future__ import annotations

import io
import json

import httpx
import numpy as np
import soundfile as sf

from app.services.qwen_client import QwenClient
from app.services.voice_tagger import (
    VoiceProfile,
    categorize_voice_sample,
    slice_reference_window,
)


def _synth_wav_bytes(duration_s: float, freq_hz: float = 140.0, amp: float = 0.25) -> bytes:
    sr = 24_000
    t = np.linspace(0.0, duration_s, int(sr * duration_s), endpoint=False)
    wave = (amp * np.sin(2.0 * np.pi * freq_hz * t)).astype(np.float32)
    buf = io.BytesIO()
    sf.write(buf, wave, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def test_slice_reference_window_trims_long_audio_to_10_to_15_seconds() -> None:
    # 24s total: quiet first 6s, loud speech 12s, quiet tail 6s
    sr = 24_000
    quiet = np.zeros(sr * 6, dtype=np.float32)
    t = np.linspace(0.0, 12.0, sr * 12, endpoint=False)
    loud = (0.35 * np.sin(2.0 * np.pi * 150.0 * t)).astype(np.float32)
    full = np.concatenate([quiet, loud, quiet])
    buf = io.BytesIO()
    sf.write(buf, full, sr, format="WAV", subtype="PCM_16")

    sliced_wav, duration_s, rms_dbfs = slice_reference_window(buf.getvalue())
    assert 10.0 <= duration_s <= 15.0
    assert rms_dbfs > -20.0
    data, out_sr = sf.read(io.BytesIO(sliced_wav))
    assert out_sr == 16_000
    assert 10.0 <= len(data) / out_sr <= 15.0


async def test_categorize_voice_sample_mock_and_qwen_schema() -> None:
    wav_bytes = _synth_wav_bytes(duration_s=5.0, freq_hz=130.0)
    mock_profile = await categorize_voice_sample(wav_bytes, lang_hint="yue", llm_mode="mock")
    assert isinstance(mock_profile, VoiceProfile)
    assert "yue" in mock_profile.languages_detected
    assert mock_profile.gender == "male"

    expected_json = {
        "gender": "male",
        "age_group": "middle_aged",
        "languages_detected": ["yue", "en"],
        "accent_dialect": "Hong Kong Cantonese",
        "timbre_tags": ["deep", "warm", "slightly_raspy"],
        "delivery_style": "restrained_authoritative",
        "summary": "Mid-40s calm Hong Kong male voice.",
    }

    def _handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "id": "omni-1",
                "object": "chat.completion",
                "created": 1735000000,
                "model": "qwen3.8-omni-flash",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": json.dumps(expected_json)},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        client = QwenClient(api_key="k", http_client=http_client)
        profile = await categorize_voice_sample(
            wav_bytes,
            lang_hint="yue",
            qwen_client=client,
            llm_mode="qwen",
        )

    assert profile == VoiceProfile.model_validate(expected_json)


async def test_categorize_voice_sample_fallbacks_on_short_silent_and_corrupt() -> None:
    short_wav = _synth_wav_bytes(duration_s=0.4)
    silent_wav = _synth_wav_bytes(duration_s=4.0, amp=0.0)

    short_profile = await categorize_voice_sample(short_wav, lang_hint="en", llm_mode="mock")
    silent_profile = await categorize_voice_sample(silent_wav, lang_hint="zh", llm_mode="mock")
    corrupt_profile = await categorize_voice_sample(b"not-audio", lang_hint="yue", llm_mode="mock")

    assert "needs_review" in short_profile.timbre_tags
    assert "clip_too_short" in short_profile.summary
    assert "needs_review" in silent_profile.timbre_tags
    assert "clip_too_quiet_or_noisy" in silent_profile.summary
    assert "needs_review" in corrupt_profile.timbre_tags
    assert "corrupt_or_unreadable_audio" in corrupt_profile.summary


def test_extract_clean_reference_clip_auto_and_explicit_trim() -> None:
    from app.services.voice_tagger import extract_clean_reference_clip

    # Build 25s clip: 10s quiet, 6s clean loud speech proxy, 9s quiet
    sr = 24_000
    quiet_a = np.zeros(sr * 10, dtype=np.float32)
    t = np.linspace(0.0, 6.0, sr * 6, endpoint=False)
    loud = (0.28 * np.sin(2.0 * np.pi * 190.0 * t)).astype(np.float32)
    quiet_b = np.zeros(sr * 9, dtype=np.float32)
    full = np.concatenate([quiet_a, loud, quiet_b])
    buf = io.BytesIO()
    sf.write(buf, full, sr, format="WAV", subtype="PCM_16")
    raw_bytes = buf.getvalue()

    auto_wav, auto_ms = extract_clean_reference_clip(raw_bytes)
    assert 5500 <= auto_ms <= 6500
    out_data, out_sr = sf.read(io.BytesIO(auto_wav))
    assert out_sr == 32_000
    assert 5.5 <= len(out_data) / out_sr <= 6.5

    trim_wav, trim_ms = extract_clean_reference_clip(
        raw_bytes,
        trim_start_ms=10_000,
        trim_end_ms=14_500,
    )
    assert 4400 <= trim_ms <= 4600
    t_data, t_sr = sf.read(io.BytesIO(trim_wav))
    assert t_sr == 32_000
    assert abs((len(t_data) / t_sr) - 4.5) < 0.1


def test_create_voice_empty_ref_text_auto_slices_and_transcribes(
    tmp_path,
    monkeypatch,
) -> None:
    import asyncio
    import uuid
    from collections.abc import AsyncIterator
    from urllib.parse import urlparse

    from fastapi.testclient import TestClient
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from app.config import Settings, get_settings
    from app.db import Base, VoiceEmotionClip, create_db_engine
    from app.db.session import get_db_session
    from app.main import create_app
    from app.services.storage import LocalDiskStorageBackend
    from app.tasks.pipeline import get_storage_dep

    db_path = tmp_path / "voice_lib.db"
    storage_dir = tmp_path / "storage"
    storage = LocalDiskStorageBackend(storage_dir, public_base_url="http://testserver")
    settings = Settings(
        app_env="test",
        storage_mode="local",
        local_storage_path=str(storage_dir),
        llm_mode="openrouter",
        tts_provider="mock",
        auto_seed_demo=False,
    )
    engine = create_db_engine(f"sqlite+aiosqlite:///{db_path}")
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def _init() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(_init())

    # Mock OpenRouter Qwen3.8-Omni-Flash calls for profile tagging and verbatim transcription
    def _mock_handler(_request: httpx.Request) -> httpx.Response:
        body = json.loads(_request.content.decode("utf-8"))
        text_prompt = json.dumps(body)
        if "Transcribe" in text_prompt:
            content = json.dumps(
                {
                    "transcript": "今日維港天氣幾好，let us record a quick memo.",
                    "lang": "yue",
                }
            )
        else:
            content = json.dumps(
                {
                    "gender": "female",
                    "age_group": "young",
                    "languages_detected": ["yue", "en"],
                    "accent_dialect": "Hong Kong Cantonese",
                    "timbre_tags": ["clear", "warm"],
                    "delivery_style": "natural",
                    "summary": "Clear HK Cantonese female speaker.",
                }
            )
        return httpx.Response(
            200,
            json={
                "id": "omni-mock",
                "object": "chat.completion",
                "created": 1735000000,
                "model": "qwen/qwen3.8-omni-flash",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": content},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    fake_http = httpx.AsyncClient(transport=httpx.MockTransport(_mock_handler))
    fake_qwen = QwenClient(api_key="test-key", http_client=fake_http)
    monkeypatch.setattr("app.routers.voices.get_qwen_client_dep", lambda _s=None: fake_qwen)

    app = create_app()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_storage_dep] = lambda: storage
    app.dependency_overrides[get_settings] = lambda: settings

    user_id = str(uuid.uuid4())
    try:
        with TestClient(app) as client:
            presign = client.post(
                "/v1/voices/presign-upload",
                json={"filename": "memo.wav", "content_type": "audio/wav"},
                headers={"X-User-Id": user_id},
            )
            assert presign.status_code == 200
            pdata = presign.json()
            put_resp = client.put(
                urlparse(pdata["upload_url"]).path,
                content=_synth_wav_bytes(duration_s=14.0, freq_hz=210.0),
                headers={"Content-Type": "audio/wav"},
            )
            assert put_resp.status_code == 200

            create_resp = client.post(
                "/v1/voices",
                json={
                    "id": pdata["resource_id"],
                    "name": "Library Memo Voice",
                    "raw_r2_key": pdata["r2_key"],
                    "lang_hint": "yue",
                    "ref_text": "",
                    "model_type": "zero_shot",
                },
                headers={"X-User-Id": user_id},
            )
            assert create_resp.status_code == 201, create_resp.text
            created = create_resp.json()
            assert created["ref_wav_r2_key"] == f"voices/{pdata['resource_id']}/ref.wav"
            assert created["model_type"] == "zero_shot"
            expected_transcript = "今日維港天氣幾好，let us record a quick memo."
            assert created["ref_text"] == expected_transcript
            vid = pdata["resource_id"]
            assert storage.object_exists(f"voices/{vid}/emotions/neutral.wav")

            listed = client.get("/v1/voices", headers={"X-User-Id": user_id})
            assert listed.status_code == 200
            listed_voice = next(item for item in listed.json() if item["id"] == vid)
            assert listed_voice["ref_text"] == expected_transcript

            edited = "Edited verbatim transcript for the extracted clip."
            patch_resp = client.patch(
                f"/v1/voices/{vid}",
                json={"ref_text": edited},
                headers={"X-User-Id": user_id},
            )
            assert patch_resp.status_code == 200, patch_resp.text
            assert patch_resp.json()["ref_text"] == edited
            transcript_key = f"voices/{vid}/dataset/000.txt"
            assert storage.object_exists(transcript_key)
            assert storage.get_bytes(transcript_key).decode("utf-8") == edited

            async def _clip_row() -> str | None:
                async with factory() as session:
                    clip = (
                        await session.execute(
                            select(VoiceEmotionClip).where(
                                VoiceEmotionClip.voice_id == uuid.UUID(vid)
                            )
                        )
                    ).scalar_one_or_none()
                    return None if clip is None else clip.ref_text

            clip_text = asyncio.run(_clip_row())
            assert clip_text == edited
    finally:
        asyncio.run(fake_http.aclose())
        asyncio.run(engine.dispose())


def test_extract_clean_reference_clip_decodes_large_m4a(tmp_path) -> None:
    import subprocess

    from app.services.voice_tagger import extract_clean_reference_clip, slice_reference_window

    m4a_path = tmp_path / "memo22.m4a"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=220:duration=22",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            str(m4a_path),
        ],
        check=True,
    )
    m4a_bytes = m4a_path.read_bytes()
    assert len(m4a_bytes) > 100_000

    _swav, dur_s, _rms = slice_reference_window(m4a_bytes)
    assert 10.0 <= dur_s <= 15.0

    ref_wav, ref_ms = extract_clean_reference_clip(m4a_bytes)
    assert 5500 <= ref_ms <= 6500
    data, sr = sf.read(io.BytesIO(ref_wav))
    assert sr == 32_000
    assert 5.5 <= len(data) / sr <= 6.5
