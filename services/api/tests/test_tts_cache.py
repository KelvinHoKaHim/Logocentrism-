"""Tests for deterministic SHA-256 clip caching and MockTTSProvider (T3.1)."""

from __future__ import annotations

import io
import uuid
from pathlib import Path

import soundfile as sf

from app.services.storage import LocalDiskStorageBackend
from app.services.tts import (
    EmotionClipConfig,
    MockTTSProvider,
    VoiceConfig,
    compute_clip_hash,
)


async def test_tts_cache_hits_on_identical_inputs_and_invalidates_on_change(
    tmp_path: Path,
) -> None:
    storage = LocalDiskStorageBackend(tmp_path / "r2")
    provider = MockTTSProvider()
    voice = VoiceConfig(
        voice_id=uuid.UUID("00000000-0000-4000-8000-000000000103"),
        name="Chi-Yuen Chan",
        model_version="gptsovits-v2pro-1.0",
    )
    emotion = EmotionClipConfig(
        slot="tense",
        r2_wav_key=f"voices/{voice.voice_id}/emotions/tense.wav",
        ref_text="Ref text",
        ref_lang="yue",
    )

    first = await provider.synthesize_cached(
        text="你唔使再講，我自己處理。",
        lang="yue",
        voice_config=voice,
        emotion_clip=emotion,
        speed_factor=0.95,
        storage=storage,
    )
    second = await provider.synthesize_cached(
        text="你唔使再講，我自己處理。",
        lang="yue",
        voice_config=voice,
        emotion_clip=emotion,
        speed_factor=0.95,
        storage=storage,
    )

    assert first.cache_hit is False
    assert second.cache_hit is True
    assert first.clip_hash == second.clip_hash
    assert first.wav_bytes == second.wav_bytes
    assert provider.call_count == 1
    assert first.r2_key == f"clips/{first.clip_hash}.wav"
    assert storage.object_exists(first.r2_key) is True

    # Duration is valid 32 kHz mono PCM WAV
    samples, sr = sf.read(io.BytesIO(first.wav_bytes))
    assert sr == 32_000
    assert len(samples) / sr >= 0.65

    # Changing speed_factor, emotion, or model_version invalidates the cache key
    assert compute_clip_hash("hi", voice.voice_id, "tense", 0.95, "v1") != compute_clip_hash(
        "hi", voice.voice_id, "tense", 1.05, "v1"
    )
    assert compute_clip_hash("hi", voice.voice_id, "tense", 0.95, "v1") != compute_clip_hash(
        "hi", voice.voice_id, "warm", 0.95, "v1"
    )
    assert compute_clip_hash("hi", voice.voice_id, "tense", 0.95, "v1") != compute_clip_hash(
        "hi", voice.voice_id, "tense", 0.95, "v2"
    )

    third = await provider.synthesize_cached(
        text="你唔使再講，我自己處理。",
        lang="yue",
        voice_config=voice,
        emotion_clip=emotion,
        speed_factor=1.05,
        storage=storage,
    )
    assert third.cache_hit is False
    assert third.clip_hash != first.clip_hash
    assert provider.call_count == 2
