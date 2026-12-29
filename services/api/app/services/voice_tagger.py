"""Voice auto-categorizer using Qwen3.8-Omni-Flash native audio input (T2.2)."""

from __future__ import annotations

import base64
import io
import math
import subprocess
from typing import Literal

import numpy as np
import soundfile as sf
from pydantic import BaseModel, Field

from app.services.qwen_client import QwenClient

TARGET_SAMPLE_RATE = 16_000
_SILENCE_RMS_DBFS = -52.0
_MIN_VALID_SECONDS = 1.0

_SYSTEM_PROMPT = """You are an audio casting engineer analyzing a voice recording sample.
Classify the speaker accurately from the audio alone for audiobook voice casting.
Supported language codes: "en", "zh", "yue".
Return strictly the VoiceProfile JSON object with concise, accurate descriptors."""


class VoiceProfile(BaseModel):
    """Voice profile matching docs/APP_SPEC.md Section 7.1."""

    gender: Literal["male", "female", "neutral"] = "neutral"
    age_group: Literal["young", "middle_aged", "mature"] = "middle_aged"
    languages_detected: list[Literal["en", "zh", "yue"]] = Field(default_factory=lambda: ["en"])
    accent_dialect: str = "Unknown"
    timbre_tags: list[str] = Field(default_factory=list)
    delivery_style: str = "natural"
    summary: str = ""


def _decode_to_mono_16k(audio_bytes: bytes) -> np.ndarray:
    """Decode WAV via soundfile, falling back to ffmpeg for M4A/MP3/AAC uploads."""
    try:
        samples, sample_rate = sf.read(io.BytesIO(audio_bytes), dtype="float32", always_2d=True)
        mono = samples.mean(axis=1)
        if sample_rate != TARGET_SAMPLE_RATE and len(mono) > 0:
            new_len = max(1, round(len(mono) * TARGET_SAMPLE_RATE / sample_rate))
            x_old = np.linspace(0.0, 1.0, num=len(mono), endpoint=False)
            x_new = np.linspace(0.0, 1.0, num=new_len, endpoint=False)
            mono = np.interp(x_new, x_old, mono).astype(np.float32)
        return mono
    except Exception:
        pass

    proc = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            "pipe:0",
            "-ac",
            "1",
            "-ar",
            str(TARGET_SAMPLE_RATE),
            "-f",
            "f32le",
            "pipe:1",
        ],
        input=audio_bytes,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout:
        raise ValueError("Unable to decode audio sample.")
    return np.frombuffer(proc.stdout, dtype=np.float32).copy()


def _compute_rms_dbfs(mono: np.ndarray) -> float:
    if mono.size == 0:
        return -120.0
    rms = float(np.sqrt(np.mean(np.square(mono, dtype=np.float64))))
    if rms <= 1e-9:
        return -120.0
    return 20.0 * math.log10(rms)


def slice_reference_window(
    audio_bytes: bytes,
    min_seconds: float = 10.0,
    max_seconds: float = 15.0,
) -> tuple[bytes, float, float]:
    """Slice highest-energy 10–15s window as mono 16 kHz PCM WAV.

    Returns (wav_bytes, duration_seconds, rms_dbfs).
    """
    mono = _decode_to_mono_16k(audio_bytes)
    total_duration = mono.size / TARGET_SAMPLE_RATE
    max_samples = round(max_seconds * TARGET_SAMPLE_RATE)
    min_samples = round(min_seconds * TARGET_SAMPLE_RATE)

    if mono.size > max_samples:
        window_size = min(max_samples, max(min_samples, round(12.0 * TARGET_SAMPLE_RATE)))
        step = max(1, TARGET_SAMPLE_RATE // 2)
        best_start = 0
        best_energy = -1.0
        for start in range(0, mono.size - window_size + 1, step):
            segment = mono[start : start + window_size]
            energy = float(np.mean(np.square(segment, dtype=np.float64)))
            if energy > best_energy:
                best_energy = energy
                best_start = start
        mono = mono[best_start : best_start + window_size]

    rms_dbfs = _compute_rms_dbfs(mono)
    buf = io.BytesIO()
    sf.write(buf, mono, TARGET_SAMPLE_RATE, format="WAV", subtype="PCM_16")
    duration_seconds = min(total_duration, mono.size / TARGET_SAMPLE_RATE)
    return buf.getvalue(), duration_seconds, rms_dbfs


def _fallback_profile(lang_hint: Literal["en", "zh", "yue"], reason: str) -> VoiceProfile:
    accent_map = {
        "en": "English (Unclassified)",
        "zh": "Mandarin (Unclassified)",
        "yue": "Hong Kong Cantonese (Unclassified)",
    }
    return VoiceProfile(
        gender="neutral",
        age_group="middle_aged",
        languages_detected=[lang_hint],
        accent_dialect=accent_map[lang_hint],
        timbre_tags=["needs_review"],
        delivery_style="natural",
        summary=f"Auto-tagging fallback ({reason}); please review tags manually.",
    )


def _mock_profile_from_audio(
    wav_bytes: bytes,
    lang_hint: Literal["en", "zh", "yue"],
) -> VoiceProfile:
    mono, sample_rate = sf.read(io.BytesIO(wav_bytes), dtype="float32", always_2d=False)
    # Estimate rough pitch proxy via zero-crossing rate for deterministic mock classification
    crossings = int(np.sum(np.abs(np.diff(np.signbit(mono))))) if mono.size > 1 else 0
    zcr_hz = (crossings / max(1e-6, mono.size / sample_rate)) / 2.0
    is_higher = zcr_hz >= 175.0
    gender: Literal["male", "female"] = "female" if is_higher else "male"
    age_group: Literal["young", "middle_aged"] = "young" if is_higher else "middle_aged"
    accent_map = {
        "en": "General American",
        "zh": "Standard Mandarin",
        "yue": "Hong Kong Cantonese",
    }
    langs: list[Literal["en", "zh", "yue"]] = ["yue", "en"] if lang_hint == "yue" else [lang_hint]
    return VoiceProfile(
        gender=gender,
        age_group=age_group,
        languages_detected=langs,
        accent_dialect=accent_map[lang_hint],
        timbre_tags=["clear", "warm"] if is_higher else ["deep", "steady"],
        delivery_style="conversational_narrator",
        summary=f"Deterministic mock voice profile ({accent_map[lang_hint]}, {gender}).",
    )


async def categorize_voice_sample(
    audio_bytes: bytes,
    *,
    lang_hint: Literal["en", "zh", "yue"] = "en",
    qwen_client: QwenClient | None = None,
    llm_mode: Literal["mock", "qwen", "openrouter"] = "mock",
) -> VoiceProfile:
    """Slice 10–15s of audio and classify voice traits with safe short/noisy fallback."""
    try:
        sliced_wav, duration_s, rms_dbfs = slice_reference_window(audio_bytes)
    except Exception:
        return _fallback_profile(lang_hint, "corrupt_or_unreadable_audio")

    if duration_s < _MIN_VALID_SECONDS:
        return _fallback_profile(lang_hint, "clip_too_short")
    if rms_dbfs < _SILENCE_RMS_DBFS:
        return _fallback_profile(lang_hint, "clip_too_quiet_or_noisy")

    if llm_mode == "mock" or qwen_client is None:
        return _mock_profile_from_audio(sliced_wav, lang_hint)

    audio_b64 = base64.b64encode(sliced_wav).decode("ascii")
    try:
        return await qwen_client.complete_audio_json(
            VoiceProfile,
            system_prompt=_SYSTEM_PROMPT,
            user_prompt=(
                f"Analyze this {duration_s:.1f}s voice sample "
                f"(user language hint: {lang_hint})."
            ),
            audio_b64=audio_b64,
            audio_format="wav",
        )
    except Exception:
        return _fallback_profile(lang_hint, "omni_classification_failed")
