"""Pluggable TTSProvider abstraction and deterministic SHA-256 clip caching (T3.1)."""

from __future__ import annotations

import hashlib
import uuid
from abc import ABC, abstractmethod

from pydantic import BaseModel

from app.services.storage import StorageBackend, clip_cache_key


class VoiceConfig(BaseModel):
    """Voice metadata passed to TTS synthesis providers."""

    voice_id: uuid.UUID
    name: str
    model_type: str = "zero_shot"
    gpt_ckpt_r2_key: str | None = None
    sovits_pth_r2_key: str | None = None
    model_version: str = "gptsovits-v2pro-1.0"
    gender: str | None = None
    primary_lang: str | None = None


class EmotionClipConfig(BaseModel):
    """Explicit emotion reference WAV descriptor paired with a single line."""

    slot: str = "neutral"
    r2_wav_key: str
    ref_text: str
    ref_lang: str = "en"


class CachedClipResult(BaseModel):
    """Result returned by TTSProvider.synthesize_cached."""

    clip_hash: str
    r2_key: str
    wav_bytes: bytes
    cache_hit: bool


def compute_clip_hash(
    normalized_text: str,
    voice_id: uuid.UUID | str,
    emotion_slot: str,
    speed_factor: float,
    model_version: str,
) -> str:
    """Compute exact deterministic cache key from AGENTS.md Rule #6."""
    payload = (
        f"{normalized_text.strip()}|{voice_id}|{emotion_slot}|"
        f"{speed_factor:.2f}|{model_version}"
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
        emotion_clip: EmotionClipConfig | None,
        speed_factor: float,
    ) -> bytes:
        """Synthesize a single pre-chunked line into WAV bytes."""

    async def synthesize_cached(
        self,
        text: str,
        lang: str,
        voice_config: VoiceConfig,
        emotion_clip: EmotionClipConfig | None,
        speed_factor: float,
        storage: StorageBackend,
    ) -> CachedClipResult:
        """Check deterministic R2/local cache before calling synthesize_line."""
        slot = emotion_clip.slot if emotion_clip is not None else "neutral"
        clip_hash = compute_clip_hash(
            normalized_text=text,
            voice_id=voice_config.voice_id,
            emotion_slot=slot,
            speed_factor=speed_factor,
            model_version=voice_config.model_version,
        )
        key = clip_cache_key(clip_hash)
        if storage.object_exists(key):
            return CachedClipResult(
                clip_hash=clip_hash,
                r2_key=key,
                wav_bytes=storage.get_bytes(key),
                cache_hit=True,
            )

        wav_bytes = await self.synthesize_line(
            text=text,
            lang=lang,
            voice_config=voice_config,
            emotion_clip=emotion_clip,
            speed_factor=speed_factor,
        )
        storage.put_bytes(key, wav_bytes, content_type="audio/wav")
        return CachedClipResult(
            clip_hash=clip_hash,
            r2_key=key,
            wav_bytes=wav_bytes,
            cache_hit=False,
        )
