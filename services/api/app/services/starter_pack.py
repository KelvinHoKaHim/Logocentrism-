"""Starter voice reference pack export, human WAV import, and neural speech bootstrapper."""

from __future__ import annotations

import io
import json
import subprocess
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import Settings
from app.db.demo_seed import DEMO_BOOK_ID, DEMO_CHAPTER_ID, DEMO_OWNER_USER_ID, seed_demo_book
from app.db.models import Character, ScriptLine, Voice
from app.db.seed import STARTER_VOICES, seed_starter_voices
from app.services.audio_master import (
    CEILING_DBTP,
    MASTER_SAMPLE_RATE,
    TARGET_LUFS,
    normalize_wav_ebu_r128,
    re_stitch_chapter,
)
from app.services.storage import StorageBackend, clip_cache_key
from app.services.tts import EmotionClipConfig, MockTTSProvider, TTSProvider, VoiceConfig
from app.services.tts.base import compute_clip_hash

SynthesizerFn = Callable[[str, str, float], Awaitable[bytes]]

# Distinct neural voices matching each starter voice's gender, age, and dialect profile.
STARTER_EDGE_VOICE_MAP: dict[str, str] = {
    "00000000-0000-4000-8000-000000000101": "en-GB-RyanNeural",      # Arthur Pendelton (British RP)
    "00000000-0000-4000-8000-000000000102": "en-US-AriaNeural",      # Clara Vance (US English)
    "00000000-0000-4000-8000-000000000103": "zh-HK-WanLungNeural",   # Chi-Yuen Chan (HK Cantonese)
    "00000000-0000-4000-8000-000000000104": "zh-HK-HiuGaaiNeural",   # Hiu-Tung Lam (HK Cantonese)
    "00000000-0000-4000-8000-000000000105": "zh-CN-YunjianNeural",   # Mingxuan Zhou (Mandarin)
    "00000000-0000-4000-8000-000000000106": "zh-CN-XiaoxiaoNeural",  # Wanqing Su (Mandarin)
}

EDGE_VOICE_FALLBACKS: dict[str, tuple[str, str, float]] = {
    # Fallback when upstream zh-HK-WanLungNeural closes WebSocket: native HK Cantonese
    # with deeper baritone pitch (-24Hz) and slightly measured pace (0.96x).
    "zh-HK-WanLungNeural": ("zh-HK-HiuGaaiNeural", "-24Hz", 0.96),
}


def decode_audio_to_wav_bytes(
    raw_audio_bytes: bytes,
    *,
    sample_rate: int = MASTER_SAMPLE_RATE,
) -> bytes:
    """Decode MP3/WAV/M4A bytes to mono PCM16 WAV at `sample_rate`."""
    try:
        samples, src_sr = sf.read(io.BytesIO(raw_audio_bytes), dtype="float32", always_2d=True)
        mono = samples.mean(axis=1).astype(np.float32)
        if src_sr != sample_rate and mono.size > 0:
            new_len = max(1, round(mono.size * sample_rate / src_sr))
            x_old = np.linspace(0.0, 1.0, num=mono.size, endpoint=False)
            x_new = np.linspace(0.0, 1.0, num=new_len, endpoint=False)
            mono = np.interp(x_new, x_old, mono).astype(np.float32)
        buf = io.BytesIO()
        sf.write(buf, mono, sample_rate, format="WAV", subtype="PCM_16")
        return buf.getvalue()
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
            str(sample_rate),
            "-f",
            "f32le",
            "pipe:1",
        ],
        input=raw_audio_bytes,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout:
        stderr = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg failed to decode audio bytes: {stderr}")
    mono = np.frombuffer(proc.stdout, dtype=np.float32).copy()

    buf = io.BytesIO()
    sf.write(buf, mono, sample_rate, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def master_reference_wav(raw_audio_bytes: bytes) -> tuple[bytes, int]:
    """Decode, normalize to -19.0 LUFS / -1.5 dBTP, and return (pcm16_wav_bytes, duration_ms)."""
    wav_bytes = decode_audio_to_wav_bytes(raw_audio_bytes, sample_rate=MASTER_SAMPLE_RATE)
    mastered = normalize_wav_ebu_r128(
        wav_bytes,
        target_lufs=TARGET_LUFS,
        ceiling_dbtp=CEILING_DBTP,
        sample_rate=MASTER_SAMPLE_RATE,
    )
    buf = io.BytesIO()
    sf.write(buf, mastered, MASTER_SAMPLE_RATE, format="WAV", subtype="PCM_16")
    duration_ms = max(1, round(mastered.size * 1000.0 / MASTER_SAMPLE_RATE))
    return buf.getvalue(), duration_ms


def _speed_factor_to_edge_rate(speed_factor: float) -> str:
    pct = round((speed_factor - 1.0) * 100)
    pct = max(-35, min(50, pct))
    return f"{pct:+d}%"


async def _default_edge_tts_synthesize(text: str, voice_name: str, speed_factor: float) -> bytes:
    """Lazy wrapper around optional `edge-tts` dependency with retry and fallback support."""
    import asyncio

    import edge_tts

    candidates: list[tuple[str, str, float, int]] = []
    fallback = EDGE_VOICE_FALLBACKS.get(voice_name)
    if fallback is not None:
        fb_voice, fb_pitch, fb_speed_mult = fallback
        candidates.append((voice_name, "+0Hz", speed_factor, 1))
        candidates.append((fb_voice, fb_pitch, speed_factor * fb_speed_mult, 3))
    else:
        candidates.append((voice_name, "+0Hz", speed_factor, 4))

    last_exc: Exception | None = None
    for target_voice, target_pitch, target_speed, max_attempts in candidates:
        for attempt in range(1, max_attempts + 1):
            try:
                communicate = edge_tts.Communicate(
                    text=text,
                    voice=target_voice,
                    rate=_speed_factor_to_edge_rate(target_speed),
                    pitch=target_pitch,
                )
                chunks: list[bytes] = []
                async for chunk in communicate.stream():
                    if chunk.get("type") == "audio" and chunk.get("data"):
                        chunks.append(bytes(chunk["data"]))
                if not chunks:
                    raise RuntimeError(f"edge-tts returned empty audio for voice={target_voice!r}.")
                return b"".join(chunks)
            except Exception as exc:
                last_exc = exc
                if attempt < max_attempts:
                    await asyncio.sleep(0.8 * attempt)
                    continue
    raise RuntimeError(
        f"edge-tts failed for voice={voice_name!r} and fallbacks: {last_exc}"
    ) from last_exc


class _EdgeTTSProvider(TTSProvider):
    """Thin TTSProvider adapter used solely to bootstrap spoken demo chapter audio."""

    def __init__(self, synth_fn: SynthesizerFn) -> None:
        self._synth_fn = synth_fn

    async def synthesize_line(
        self,
        text: str,
        lang: str,
        voice_config: VoiceConfig,
        emotion_clip: EmotionClipConfig | None,
        speed_factor: float,
    ) -> bytes:
        del emotion_clip
        edge_voice = STARTER_EDGE_VOICE_MAP.get(str(voice_config.voice_id))
        lang_fallback = {
            "en": "en-GB-RyanNeural",
            "zh": "zh-CN-YunjianNeural",
            "yue": "zh-HK-WanLungNeural",
        }.get(lang, "zh-HK-WanLungNeural")
        if not edge_voice:
            edge_voice = lang_fallback
        elif lang in {"zh", "yue"} and edge_voice.startswith("en-"):
            edge_voice = lang_fallback
        elif lang == "en" and edge_voice.startswith("zh-"):
            edge_voice = lang_fallback
        raw_audio = await self._synth_fn(text, edge_voice, speed_factor)
        wav_bytes, _ = master_reference_wav(raw_audio)
        return wav_bytes


def export_starter_recording_script(output_path: Path) -> dict[str, Any]:
    """Write Markdown prompt sheet (and sibling JSON) for all 6 starter voices & 23 clips."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    clips_payload: list[dict[str, Any]] = []
    lines = [
        "# Audiobook Studio — Starter Voice Recording Script",
        "",
        "Record each line in a quiet room (48 kHz or 24 kHz mono WAV, 4–8 seconds per clip).",
        "Place recordings under `<source_dir>/<voice_id>/<slot>.wav` and run:",
        "",
        "```bash",
        "python -m scripts.prepare_starter_voices --from-dir <source_dir>",
        "```",
        "",
    ]
    for entry in STARTER_VOICES:
        vid = str(entry["id"])
        profile = entry["profile_json"]
        lines.append(f"## {entry['name']} (`{vid}`)")
        lines.append(
            f"- Dialect: {profile['accent_dialect']} | "
            f"Gender: {profile['gender']} | Model: `{entry['model_type']}`"
        )
        lines.append("")
        for clip in entry["emotion_clips"]:
            lines.append(
                f"- **`{clip['slot']}.wav`** (`{clip['ref_lang']}`, "
                f"~{clip['duration_ms'] / 1000:.1f}s): {clip['ref_text']}"
            )
            clips_payload.append(
                {
                    "voice_id": vid,
                    "voice_name": entry["name"],
                    "slot": clip["slot"],
                    "ref_lang": clip["ref_lang"],
                    "ref_text": clip["ref_text"],
                    "target_duration_ms": clip["duration_ms"],
                    "edge_bootstrap_voice": STARTER_EDGE_VOICE_MAP.get(vid),
                }
            )
        lines.append("")

    output_path.write_text("\n".join(lines), encoding="utf-8")
    json_path = output_path.with_suffix(".json")
    manifest = {
        "voice_count": len(STARTER_VOICES),
        "clip_count": len(clips_payload),
        "clips": clips_payload,
    }
    json_path.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return {
        "markdown_path": str(output_path),
        "json_path": str(json_path),
        "voice_count": len(STARTER_VOICES),
        "clip_count": len(clips_payload),
    }


async def import_starter_voices_from_dir(
    session: AsyncSession,
    *,
    source_dir: Path,
    storage: StorageBackend,
) -> dict[str, Any]:
    """Import human-recorded starter WAVs (and optional weights) into storage and Postgres."""
    if not source_dir.is_dir():
        raise FileNotFoundError(f"Starter voice directory not found: {source_dir}")

    await seed_starter_voices(session)
    stmt = (
        select(Voice)
        .where(Voice.is_starter.is_(True))
        .options(selectinload(Voice.emotion_clips))
        .order_by(Voice.id.asc())
    )
    voices = list((await session.execute(stmt)).scalars())

    imported_clips = 0
    imported_weights = 0
    for voice in voices:
        voice_dir = source_dir / str(voice.id)
        if not voice_dir.is_dir():
            continue
        for clip in voice.emotion_clips:
            wav_path = voice_dir / f"{clip.slot}.wav"
            if not wav_path.is_file():
                continue
            mastered_wav, duration_ms = master_reference_wav(wav_path.read_bytes())
            storage.put_bytes(clip.r2_wav_key, mastered_wav, content_type="audio/wav")
            clip.duration_ms = duration_ms
            txt_path = voice_dir / f"{clip.slot}.txt"
            if txt_path.is_file():
                override_text = txt_path.read_text(encoding="utf-8").strip()
                if override_text:
                    clip.ref_text = override_text
            imported_clips += 1

        gpt_file = voice_dir / "weights" / "gpt.ckpt"
        sovits_file = voice_dir / "weights" / "sovits.pth"
        if gpt_file.is_file() and voice.gpt_ckpt_r2_key:
            storage.put_bytes(
                voice.gpt_ckpt_r2_key,
                gpt_file.read_bytes(),
                content_type="application/octet-stream",
            )
            imported_weights += 1
        if sovits_file.is_file() and voice.sovits_pth_r2_key:
            storage.put_bytes(
                voice.sovits_pth_r2_key,
                sovits_file.read_bytes(),
                content_type="application/octet-stream",
            )
            imported_weights += 1

    await session.flush()
    return {
        "source_dir": str(source_dir),
        "imported_clips": imported_clips,
        "imported_weights": imported_weights,
    }


async def bootstrap_neural_starter_voices_and_demo(
    session: AsyncSession,
    *,
    storage: StorageBackend,
    settings: Settings,
    rerender_demo: bool = True,
    synthesizer: SynthesizerFn | None = None,
    owner_user_id: uuid.UUID = DEMO_OWNER_USER_ID,
) -> dict[str, Any]:
    """Synthesize spoken EN/ZH/YUE starter reference WAVs and optionally re-render demo chapter."""
    synth_fn = synthesizer or _default_edge_tts_synthesize
    await seed_starter_voices(session)
    stmt = (
        select(Voice)
        .where(Voice.is_starter.is_(True))
        .options(selectinload(Voice.emotion_clips))
        .order_by(Voice.id.asc())
    )
    voices = list((await session.execute(stmt)).scalars())

    clips_synthesized = 0
    for voice in voices:
        edge_voice = STARTER_EDGE_VOICE_MAP.get(str(voice.id))
        if not edge_voice:
            continue
        for clip in voice.emotion_clips:
            raw_audio = await synth_fn(clip.ref_text, edge_voice, 1.0)
            mastered_wav, duration_ms = master_reference_wav(raw_audio)
            storage.put_bytes(clip.r2_wav_key, mastered_wav, content_type="audio/wav")
            clip.duration_ms = duration_ms
            clips_synthesized += 1

    await session.flush()

    demo_duration_ms: int | None = None
    demo_lines_rendered = 0
    if rerender_demo:
        # Ensure demo rows exist without overwriting newly mastered starter emotion clips.
        await seed_demo_book(
            session,
            storage=storage,
            tts_provider=MockTTSProvider(),
            settings=settings,
            owner_user_id=owner_user_id,
        )
        provider = _EdgeTTSProvider(synth_fn)
        line_stmt = (
            select(ScriptLine)
            .where(ScriptLine.chapter_id == DEMO_CHAPTER_ID)
            .options(
                selectinload(ScriptLine.character)
                .selectinload(Character.assigned_voice)
                .selectinload(Voice.emotion_clips)
            )
            .order_by(ScriptLine.line_index.asc())
        )
        script_lines = list((await session.execute(line_stmt)).scalars())
        for sl in script_lines:
            voice_obj = sl.character.assigned_voice if sl.character is not None else None
            if voice_obj is None:
                continue
            voice_cfg = VoiceConfig(
                voice_id=voice_obj.id,
                name=voice_obj.name,
                model_type=voice_obj.model_type,
                gpt_ckpt_r2_key=voice_obj.gpt_ckpt_r2_key,
                sovits_pth_r2_key=voice_obj.sovits_pth_r2_key,
                model_version=settings.tts_model_version,
            )
            by_slot = {clip.slot: clip for clip in voice_obj.emotion_clips}
            chosen_clip = (
                by_slot.get(sl.emotion_slot)
                or by_slot.get("neutral")
                or (voice_obj.emotion_clips[0] if voice_obj.emotion_clips else None)
            )
            emotion_cfg = (
                EmotionClipConfig(
                    slot=chosen_clip.slot,
                    r2_wav_key=chosen_clip.r2_wav_key,
                    ref_text=chosen_clip.ref_text,
                    ref_lang=chosen_clip.ref_lang,
                )
                if chosen_clip is not None
                else None
            )
            emotion_slot = emotion_cfg.slot if emotion_cfg is not None else "neutral"
            lang_for_tts = sl.lang_hint if sl.lang_hint in {"en", "zh", "yue"} else "yue"
            text_to_speak = (sl.pronunciation_override or sl.spoken_text).strip()
            clip_hash = compute_clip_hash(
                normalized_text=text_to_speak,
                voice_id=voice_cfg.voice_id,
                emotion_slot=emotion_slot,
                speed_factor=sl.speed_factor,
                model_version=voice_cfg.model_version,
            )
            r2_key = clip_cache_key(clip_hash)
            fresh_wav = await provider.synthesize_line(
                text=text_to_speak,
                lang=lang_for_tts,
                voice_config=voice_cfg,
                emotion_clip=emotion_cfg,
                speed_factor=sl.speed_factor,
            )
            storage.put_bytes(r2_key, fresh_wav, content_type="audio/wav")
            sl.clip_hash = clip_hash
            sl.clip_r2_key = r2_key
            demo_lines_rendered += 1

        await session.flush()
        manifest = await re_stitch_chapter(session, DEMO_CHAPTER_ID, storage)
        demo_duration_ms = manifest.duration_ms

    return {
        "voice_count": len(voices),
        "clips_synthesized": clips_synthesized,
        "demo_book_id": str(DEMO_BOOK_ID),
        "demo_lines_rendered": demo_lines_rendered,
        "demo_duration_ms": demo_duration_ms,
    }
