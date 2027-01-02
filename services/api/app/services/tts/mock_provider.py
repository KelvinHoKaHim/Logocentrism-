"""Deterministic MockTTSProvider generating speech-proportional 32 kHz mono WAVs (T3.1)."""

from __future__ import annotations

import hashlib
import io
import re

import numpy as np
import soundfile as sf

from app.services.offload import run_blocking
from app.services.tts.base import TTSProvider, VoiceConfig

MOCK_SAMPLE_RATE = 32_000
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_LATIN_WORD_RE = re.compile(r"[A-Za-z0-9']+")
_MIN_DURATION_SECONDS = 0.65


def estimate_mock_duration_seconds(text: str, style_prompt: str = "") -> float:
    """Estimate deterministic spoken duration proportional to CJK chars / Latin words."""
    cjk_chars = len(_CJK_RE.findall(text))
    latin_words = len(_LATIN_WORD_RE.findall(_CJK_RE.sub(" ", text)))
    base_seconds = cjk_chars * 0.24 + latin_words * 0.34
    lowered = style_prompt.lower()
    speed_mult = 1.0
    if "faster" in lowered or "quick" in lowered or "excited" in lowered:
        speed_mult = 1.12
    elif "slow" in lowered or "measured" in lowered or "sad" in lowered:
        speed_mult = 0.92
    return max(_MIN_DURATION_SECONDS, round(base_seconds / speed_mult, 3))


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
        style_prompt: str,
        emotion_slot: str | None = None,
        speed_factor: float = 1.0,
    ) -> bytes:
        del lang, emotion_slot, speed_factor
        self.call_count += 1
        return await run_blocking(
            self._synthesize_line_sync,
            text,
            voice_config,
            style_prompt,
        )

    def _synthesize_line_sync(
        self,
        text: str,
        voice_config: VoiceConfig,
        style_prompt: str,
    ) -> bytes:
        duration_s = estimate_mock_duration_seconds(text, style_prompt)
        num_samples = max(1, round(duration_s * self.sample_rate))

        digest = hashlib.sha256(str(voice_config.voice_id).encode("utf-8")).digest()
        base_freq = 125.0 + (digest[0] % 120)
        lowered = style_prompt.lower()
        if "whisper" in lowered or "sad" in lowered:
            freq = base_freq * 0.90
        elif "tense" in lowered or "excited" in lowered:
            freq = base_freq * 1.12
        elif "warm" in lowered:
            freq = base_freq * 0.96
        else:
            freq = base_freq

        t = np.linspace(0.0, duration_s, num_samples, endpoint=False, dtype=np.float64)
        syllable_env = 0.55 + 0.45 * np.sin(2.0 * np.pi * 3.8 * t)
        fade_len = min(num_samples // 6, round(0.025 * self.sample_rate))
        window = np.ones(num_samples, dtype=np.float64)
        if fade_len > 0:
            window[:fade_len] = np.linspace(0.0, 1.0, fade_len)
            window[-fade_len:] = np.linspace(1.0, 0.0, fade_len)

        signal = (
            0.42 * np.sin(2.0 * np.pi * freq * t)
            + 0.14 * np.sin(2.0 * np.pi * (freq * 2.0) * t)
        ) * syllable_env * window
        pcm = signal.astype(np.float32)

        buf = io.BytesIO()
        sf.write(buf, pcm, self.sample_rate, format="WAV", subtype="PCM_16")
        return buf.getvalue()
