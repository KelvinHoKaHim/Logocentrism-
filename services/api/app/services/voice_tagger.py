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
    """Decode WAV/M4A/MP3/AAC to mono 16 kHz float32 with anti-aliased ffmpeg resampling."""
    if audio_bytes[:4] == b"RIFF":
        try:
            samples, sample_rate = sf.read(io.BytesIO(audio_bytes), dtype="float32", always_2d=True)
            if sample_rate == TARGET_SAMPLE_RATE:
                return samples.mean(axis=1)
        except Exception:
            pass

    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".audio") as tmp_in:
        tmp_in.write(audio_bytes)
        tmp_in.flush()
        proc = subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                tmp_in.name,
                "-af",
                "aresample=resampler=swr",
                "-ac",
                "1",
                "-ar",
                str(TARGET_SAMPLE_RATE),
                "-f",
                "f32le",
                "pipe:1",
            ],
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


class ClipTranscription(BaseModel):
    """Verbatim transcript and primary language returned by Qwen3.8-Omni-Flash."""

    transcript: str = ""
    lang: Literal["en", "zh", "yue"] = "yue"


_TRANSCRIBE_SYSTEM_PROMPT = (
    "Transcribe the spoken audio verbatim in its original script "
    "(Traditional Chinese for Cantonese preserving any code-switched English words, "
    "English for English, Simplified or Traditional Chinese for Mandarin) "
    "and identify the primary language code ('en', 'zh', or 'yue'). "
    "Return strictly the ClipTranscription JSON object."
)


def extract_clean_reference_clip(
    audio_bytes: bytes,
    *,
    trim_start_ms: int | None = None,
    trim_end_ms: int | None = None,
    target_seconds: float = 6.0,
    max_seconds: float = 8.0,
) -> tuple[bytes, int]:
    """Decode any audio format, trim or auto-pick the cleanest 4-8s speech window, and master."""
    from app.services.audio_master import (
        CEILING_DBTP,
        MASTER_SAMPLE_RATE,
        TARGET_LUFS,
        normalize_wav_ebu_r128,
    )
    from app.services.starter_pack import decode_audio_to_wav_bytes

    decoded_wav = decode_audio_to_wav_bytes(audio_bytes, sample_rate=MASTER_SAMPLE_RATE)
    mono, sr = sf.read(io.BytesIO(decoded_wav), dtype="float32", always_2d=False)
    if mono.ndim > 1:
        mono = mono.mean(axis=1)
    total_samples = int(mono.size)
    if total_samples == 0:
        raise ValueError("Audio clip contains zero samples.")

    if trim_start_ms is not None or trim_end_ms is not None:
        start_sample = max(0, min(total_samples - 1, round((trim_start_ms or 0) * sr / 1000.0)))
        if trim_end_ms is not None:
            end_sample = max(start_sample + 1, min(total_samples, round(trim_end_ms * sr / 1000.0)))
        else:
            end_sample = min(total_samples, start_sample + round(12.0 * sr))
        max_win_samples = round(12.0 * sr)
        if end_sample - start_sample > max_win_samples:
            end_sample = start_sample + max_win_samples
        min_win_samples = min(total_samples, round(0.5 * sr))
        if end_sample - start_sample < min_win_samples:
            if start_sample + min_win_samples <= total_samples:
                end_sample = start_sample + min_win_samples
            else:
                start_sample = max(0, total_samples - min_win_samples)
                end_sample = total_samples
        sliced = mono[start_sample:end_sample]
    elif total_samples > round(max_seconds * sr):
        window_size = min(total_samples, round(target_seconds * sr))
        step = max(1, sr // 2)
        best_clean_start: int | None = None
        best_clean_energy = -1.0
        best_any_start = 0
        best_any_energy = -1.0
        for start in range(0, total_samples - window_size + 1, step):
            seg = mono[start : start + window_size]
            energy = float(np.mean(np.square(seg, dtype=np.float64)))
            if energy > best_any_energy:
                best_any_energy = energy
                best_any_start = start
            peak = float(np.max(np.abs(seg))) if seg.size > 0 else 0.0
            if peak < 0.995 and energy > best_clean_energy:
                best_clean_energy = energy
                best_clean_start = start
        chosen_start = best_clean_start if best_clean_start is not None else best_any_start
        sliced = mono[chosen_start : chosen_start + window_size]
    else:
        sliced = mono

    raw_buf = io.BytesIO()
    sf.write(raw_buf, sliced, sr, format="WAV", subtype="PCM_16")
    mastered = normalize_wav_ebu_r128(
        raw_buf.getvalue(),
        target_lufs=TARGET_LUFS,
        ceiling_dbtp=CEILING_DBTP,
        sample_rate=MASTER_SAMPLE_RATE,
    )
    out_buf = io.BytesIO()
    sf.write(out_buf, mastered, MASTER_SAMPLE_RATE, format="WAV", subtype="PCM_16")
    duration_ms = max(1, round(mastered.size * 1000.0 / MASTER_SAMPLE_RATE))
    return out_buf.getvalue(), duration_ms


async def transcribe_reference_clip(
    wav_bytes: bytes,
    *,
    lang_hint: Literal["en", "zh", "yue"] = "yue",
    qwen_client: QwenClient | None = None,
    llm_mode: Literal["mock", "qwen", "openrouter"] = "mock",
) -> tuple[str, Literal["en", "zh", "yue"]]:
    """Transcribe a short reference clip verbatim via Qwen3.8-Omni-Flash."""
    if llm_mode == "mock" or qwen_client is None:
        return "Reference voice sample.", lang_hint

    try:
        audio_b64 = base64.b64encode(wav_bytes).decode("ascii")
        result = await qwen_client.complete_audio_json(
            ClipTranscription,
            system_prompt=_TRANSCRIBE_SYSTEM_PROMPT,
            user_prompt=(
                f"Transcribe this audio clip verbatim (optional language hint: {lang_hint})."
            ),
            audio_b64=audio_b64,
            audio_format="wav",
        )
        return result.transcript.strip(), result.lang
    except Exception:
        return "", lang_hint
