"""Deterministic MockTTSProvider generating speech-proportional 32 kHz mono WAVs (T3.1)."""

from __future__ import annotations

import hashlib
import io
import re

import numpy as np
import soundfile as sf

from app.services.tts.base import EmotionClipConfig, TTSProvider, VoiceConfig

MOCK_SAMPLE_RATE = 32_000
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_LATIN_WORD_RE = re.compile(r"[A-Za-z0-9']+")
_MIN_DURATION_SECONDS = 0.65


def estimate_mock_duration_seconds(text: str, speed_factor: float) -> float:
    """Estimate deterministic spoken duration proportional to CJK chars / Latin words."""
    cjk_chars = len(_CJK_RE.findall(text))
    latin_words = len(_LATIN_WORD_RE.findall(_CJK_RE.sub(" ", text)))
    base_seconds = cjk_chars * 0.24 + latin_words * 0.34
    safe_speed = max(0.5, min(2.0, speed_factor))
    return max(_MIN_DURATION_SECONDS, round(base_seconds / safe_speed, 3))


class MockTTSProvider(TTSProvider):
    """GPU-free deterministic WAV synthesizer preserving exact cache semantics."""

    def __init__(self, sample_rate: int = MOCK_SAMPLE_RATE) -> None:
        self.sample_rate = sample_rate
        self.call_count = 0

    async def synthesize_line(
        self,
        text: str,
        lang: str,
        voice_config: VoiceConfig,
        emotion_clip: EmotionClipConfig | None,
        speed_factor: float,
    ) -> bytes:
        del lang
        self.call_count += 1
        duration_s = estimate_mock_duration_seconds(text, speed_factor)
        num_samples = max(1, round(duration_s * self.sample_rate))

        # Derive stable per-voice fundamental frequency so speakers sound distinguishable
        digest = hashlib.sha256(str(voice_config.voice_id).encode("utf-8")).digest()
        base_freq = 125.0 + (digest[0] % 120)
        slot = emotion_clip.slot if emotion_clip is not None else "neutral"
        slot_pitch_mult = {
            "neutral": 1.0,
            "warm": 0.96,
            "tense": 1.08,
            "sad": 0.90,
            "excited": 1.15,
        }.get(slot, 1.0)
        freq = base_freq * slot_pitch_mult

        t = np.linspace(0.0, duration_s, num_samples, endpoint=False, dtype=np.float64)
        # Gentle syllable-like amplitude envelope with smooth fade-in / fade-out
        syllable_env = 0.55 + 0.45 * np.sin(2.0 * np.pi * 3.8 * t)
        fade_len = min(num_samples // 6, round(0.025 * self.sample_rate))
        window = np.ones(num_samples, dtype=np.float64)
        if fade_len > 0:
            window[:fade_len] = np.linspace(0.0, 1.0, fade_len)
            window[-fade_len:] = np.linspace(1.0, 0.0, fade_len)

        signal = (
            0.18 * np.sin(2.0 * np.pi * freq * t)
            + 0.06 * np.sin(2.0 * np.pi * (freq * 2.0) * t)
        ) * syllable_env * window
        pcm = signal.astype(np.float32)

        buf = io.BytesIO()
        sf.write(buf, pcm, self.sample_rate, format="WAV", subtype="PCM_16")
        return buf.getvalue()
