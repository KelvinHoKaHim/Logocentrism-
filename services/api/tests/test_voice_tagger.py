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
