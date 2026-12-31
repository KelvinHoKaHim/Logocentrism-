"""Neural Edge-TTS provider for real spoken EN/ZH/YUE previews and sample audiobooks."""

from __future__ import annotations

import asyncio
import re

from app.services.tts.base import TTSProvider, VoiceConfig

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_CANTONESE_MARKER_RE = re.compile(r"[喺嘅唔佢咗咩嚟哋咁冇係畀諗睇聽講]")

_FEMALE_STARTER_IDS = {
    "00000000-0000-4000-8000-000000000102",
    "00000000-0000-4000-8000-000000000104",
    "00000000-0000-4000-8000-000000000106",
}

_EMOTION_PROSODY: dict[str, tuple[int, float]] = {
    "neutral": (0, 1.00),
    "warm": (0, 0.96),
    "tense": (0, 1.03),
    "sad": (0, 0.92),
    "excited": (0, 1.05),
    "happy": (0, 1.04),
    "angry": (0, 1.06),
    "whisper": (0, 0.91),
    "tension": (0, 1.03),
}


def _format_rate(speed_factor: float) -> str:
    pct = round((speed_factor - 1.0) * 100)
    pct = max(-35, min(50, pct))
    return f"{pct:+d}%"


def _format_pitch(hz: int) -> str:
    clamped = max(-50, min(50, round(hz)))
    return f"{clamped:+d}Hz"


def detect_effective_lang(text: str, lang_hint: str) -> str:
    """Detect effective script/dialect so CJK text never routes to an English-only voice."""
    if _CANTONESE_MARKER_RE.search(text):
        return "yue"
    if _CJK_RE.search(text):
        return "yue" if lang_hint == "yue" else "zh"
    return lang_hint if lang_hint in {"en", "zh", "yue"} else "en"


def select_edge_voice(
    text: str,
    lang: str,
    voice_config: VoiceConfig,
) -> str:
    """Select a gender- and script-matched neural voice preserving character identity."""
    from app.services.starter_pack import STARTER_EDGE_VOICE_MAP

    vid = str(voice_config.voice_id)
    is_female = vid in _FEMALE_STARTER_IDS or (voice_config.gender or "").lower() == "female"
    has_cjk = bool(_CJK_RE.search(text))
    effective_lang = detect_effective_lang(text, lang)

    starter_voice = STARTER_EDGE_VOICE_MAP.get(vid)
    if starter_voice:
        if starter_voice.startswith("en-") and has_cjk:
            if effective_lang == "yue":
                return "zh-HK-HiuGaaiNeural" if is_female else "zh-HK-WanLungNeural"
            return "zh-CN-XiaoxiaoNeural" if is_female else "zh-CN-YunyangNeural"
        # Keep zh-HK-* and zh-CN-* voices for code-switched / English text to preserve character.
        return starter_voice

    if effective_lang == "yue":
        return "zh-HK-HiuGaaiNeural" if is_female else "zh-HK-WanLungNeural"
    if effective_lang == "zh":
        return "zh-CN-XiaoxiaoNeural" if is_female else "zh-CN-YunyangNeural"
    return "en-US-AvaMultilingualNeural" if is_female else "en-GB-RyanNeural"


def compute_prosody(
    emotion_slot: str,
    speed_factor: float,
    *,
    base_pitch_hz: int = 0,
    base_speed_mult: float = 1.0,
) -> tuple[str, str]:
    """Combine emotion prosody rate delta, optional base offsets, and requested speed factor."""
    pitch_delta, speed_mult = _EMOTION_PROSODY.get(emotion_slot, (0, 1.00))
    return (
        _format_pitch(base_pitch_hz + pitch_delta),
        _format_rate(speed_factor * base_speed_mult * speed_mult),
    )


async def _synthesize_edge_audio(
    text: str,
    voice_name: str,
    rate: str,
    pitch: str,
    *,
    emotion_slot: str,
    speed_factor: float,
) -> bytes:
    import edge_tts

    del emotion_slot, speed_factor

    async def _collect_stream() -> bytes:
        communicate = edge_tts.Communicate(
            text=text,
            voice=voice_name,
            rate=rate,
            pitch=pitch,
        )
        chunks: list[bytes] = []
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio" and chunk.get("data"):
                chunks.append(bytes(chunk["data"]))
        if not chunks:
            raise RuntimeError(f"edge-tts returned empty audio for voice={voice_name!r}.")
        return b"".join(chunks)

    last_exc: Exception | None = None
    max_attempts = 6
    for attempt in range(1, max_attempts + 1):
        try:
            return await asyncio.wait_for(_collect_stream(), timeout=25.0)
        except Exception as exc:
            last_exc = exc
            if attempt < max_attempts:
                await asyncio.sleep(0.5 * attempt)
                continue
    raise RuntimeError(
        f"edge-tts failed for voice={voice_name!r} after {max_attempts} attempts: {last_exc}"
    ) from last_exc


class EdgeTTSProvider(TTSProvider):
    """Real spoken EN/ZH/YUE neural TTSProvider mastered to -19 LUFS / -1.5 dBTP WAV."""

    def __init__(self, synth_fn=None) -> None:
        self._synth_fn = synth_fn

    async def synthesize_line(
        self,
        text: str,
        lang: str,
        voice_config: VoiceConfig,
        style_prompt: str,
        emotion_slot: str | None = None,
        speed_factor: float = 1.0,
    ) -> bytes:
        from app.services.starter_pack import master_reference_wav

        voice_name = select_edge_voice(text, lang, voice_config)
        lowered = style_prompt.lower()
        if emotion_slot not in {"neutral", "warm", "tense", "sad", "excited"}:
            emotion_slot = "neutral"
            if "tense" in lowered:
                emotion_slot = "tense"
            elif "warm" in lowered:
                emotion_slot = "warm"
            elif "sad" in lowered:
                emotion_slot = "sad"
            elif "excited" in lowered or "quick" in lowered:
                emotion_slot = "excited"
        if speed_factor == 1.0:
            if "faster" in lowered or "quick" in lowered:
                speed_factor = 1.08
            elif "slow" in lowered or "measured" in lowered:
                speed_factor = 0.94
        pitch, rate = compute_prosody(emotion_slot, speed_factor)
        if self._synth_fn is not None:
            raw_audio = await self._synth_fn(text, voice_name, rate, pitch)
        else:
            raw_audio = await _synthesize_edge_audio(
                text,
                voice_name,
                rate,
                pitch,
                emotion_slot=emotion_slot,
                speed_factor=speed_factor,
            )
        wav_bytes, _ = master_reference_wav(raw_audio)
        return wav_bytes
