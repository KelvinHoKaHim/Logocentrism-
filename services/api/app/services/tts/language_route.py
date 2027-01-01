"""Route Cantonese synthesis to GPT-SoVITS while other languages stay on the default provider."""

from __future__ import annotations

from app.services.storage import StorageBackend
from app.services.tts.base import CachedClipResult, TTSProvider, VoiceConfig

_CANTONESE_LANGS = frozenset({"yue", "mixed"})


def is_cantonese_synthesis_lang(lang: str | None) -> bool:
    """Return True when this synthesis language should use GPT-SoVITS."""
    return (lang or "").strip().lower() in _CANTONESE_LANGS


class LanguageRoutedTTSProvider(TTSProvider):
    """Per-call TTS router used when process-wide TTS_PROVIDER is runpod_voxcpm."""

    def __init__(self, *, default: TTSProvider, cantonese: TTSProvider) -> None:
        self.default_provider = default
        self.cantonese_provider = cantonese

    def provider_for_lang(self, lang: str | None) -> TTSProvider:
        """Pick GPT-SoVITS for Cantonese and the default provider otherwise."""
        if is_cantonese_synthesis_lang(lang):
            return self.cantonese_provider
        return self.default_provider

    async def synthesize_line(
        self,
        text: str,
        lang: str,
        voice_config: VoiceConfig,
        style_prompt: str,
        emotion_slot: str | None = None,
        speed_factor: float = 1.0,
    ) -> bytes:
        provider = self.provider_for_lang(lang)
        return await provider.synthesize_line(
            text=text,
            lang=lang,
            voice_config=voice_config,
            style_prompt=style_prompt,
            emotion_slot=emotion_slot,
            speed_factor=speed_factor,
        )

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
        provider = self.provider_for_lang(lang)
        return await provider.synthesize_cached(
            text=text,
            lang=lang,
            voice_config=voice_config,
            style_prompt=style_prompt,
            storage=storage,
            emotion_slot=emotion_slot,
            speed_factor=speed_factor,
        )
