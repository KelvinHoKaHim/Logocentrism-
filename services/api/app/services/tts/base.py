"""Pluggable TTSProvider abstraction and deterministic SHA-256 clip caching (T3.1)."""

from __future__ import annotations

import hashlib
import uuid
from abc import ABC, abstractmethod

from pydantic import BaseModel, Field

from app.services.offload import run_blocking
from app.services.storage import StorageBackend, clip_cache_key


class EmotionClipConfig(BaseModel):
    """GPT-SoVITS emotion-reference clip (live RunPod worker still uses this)."""

    slot: str = "neutral"
    r2_wav_key: str
    ref_text: str = ""
    ref_lang: str = "en"


class VoiceConfig(BaseModel):
    """Voice metadata passed to TTS synthesis providers."""

    voice_id: uuid.UUID
    name: str
    model_type: str = "zero_shot"
    ref_wav_r2_key: str | None = None
    lora_r2_key: str | None = None
    lora_version: int = 0
    voice_design_prompt: str | None = None
    gpt_ckpt_r2_key: str | None = None
    sovits_pth_r2_key: str | None = None
    emotion_clips: list[EmotionClipConfig] = Field(default_factory=list)
    ref_text: str = ""
    ref_lang: str | None = None
    model_version: str = "voxcpm2-1.0"
    gender: str | None = None
    primary_lang: str | None = None


class CachedClipResult(BaseModel):
    """Result returned by TTSProvider.synthesize_cached."""

    clip_hash: str
    r2_key: str
    wav_bytes: bytes
    cache_hit: bool


def compute_clip_hash(
    spoken_text: str,
    voice_id: uuid.UUID | str,
    lora_version: int,
    style_prompt: str,
    model_version: str,
) -> str:
    """Compute exact deterministic cache key from AGENTS.md Rule #6."""
    payload = (
        f"{spoken_text.strip()}|{voice_id}|{lora_version}|"
        f"{style_prompt.strip()}|{model_version}"
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class TTSProvider(ABC):
    """Abstract single-line TTS provider (never pass multi-sentence raw paragraphs)."""

    @abstractmethod
    async def synthesize_line(
        self,
        text: str,
        lang: str,
        voice_config: VoiceConfig,
        style_prompt: str,
        emotion_slot: str | None = None,
        speed_factor: float = 1.0,
    ) -> bytes:
        """Synthesize a single pre-chunked line into WAV bytes."""

    async def synthesize_cached(
        self,
        text: str,
        lang: str,
        voice_config: VoiceConfig,
        style_prompt: str,
        storage: StorageBackend,
        emotion_slot: str | None = None,
        speed_factor: float = 1.0,
    ) -> CachedClipResult:
        """Check deterministic R2/local cache before calling synthesize_line."""
        clip_hash = compute_clip_hash(
            spoken_text=text,
            voice_id=voice_config.voice_id,
            lora_version=voice_config.lora_version,
            style_prompt=style_prompt,
            model_version=voice_config.model_version,
        )
        key = clip_cache_key(clip_hash)
        if await run_blocking(storage.object_exists, key):
            return CachedClipResult(
                clip_hash=clip_hash,
                r2_key=key,
                wav_bytes=await run_blocking(storage.get_bytes, key),
                cache_hit=True,
            )

        wav_bytes = await self.synthesize_line(
            text=text,
            lang=lang,
            voice_config=voice_config,
            style_prompt=style_prompt,
            emotion_slot=emotion_slot,
            speed_factor=speed_factor,
        )
        await run_blocking(storage.put_bytes, key, wav_bytes, content_type="audio/wav")
        return CachedClipResult(
            clip_hash=clip_hash,
            r2_key=key,
            wav_bytes=wav_bytes,
            cache_hit=False,
        )
