"""Optional Doubao Seed-TTS 3.0 TTSProvider plug-in (T6.3)."""

from __future__ import annotations

from typing import Any

import httpx

from app.services.tts.base import TTSProvider, VoiceConfig


class DoubaoDisabledError(RuntimeError):
    """Raised when Doubao is selected but DOUBAO_API_KEY is absent."""


class DoubaoTTSProvider(TTSProvider):
    """Volcengine / OpenRouter Seed-TTS 3.0 mapping that still uses clip-hash caching."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = "",
        model: str = "seed-tts-3.0",
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.api_key = api_key
        self.base_url = (base_url or "https://openrouter.ai/api/v1").rstrip("/")
        self.model = model
        self._http_client = http_client

    async def synthesize_line(
        self,
        text: str,
        lang: str,
        voice_config: VoiceConfig,
        style_prompt: str,
        emotion_slot: str | None = None,
        speed_factor: float = 1.0,
    ) -> bytes:
        del emotion_slot, speed_factor
        if not self.api_key:
            raise DoubaoDisabledError(
                "Doubao Seed-TTS is disabled because DOUBAO_API_KEY is absent."
            )

        payload: dict[str, Any] = {
            "model": self.model,
            "input": text,
            "voice": str(voice_config.voice_id),
            "language": lang,
            "style_prompt": style_prompt,
            "format": "wav",
        }
        owns_client = self._http_client is None
        client = self._http_client or httpx.AsyncClient(timeout=60.0)
        try:
            resp = await client.post(
                f"{self.base_url}/audio/speech",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json=payload,
            )
            resp.raise_for_status()
            return bytes(resp.content)
        finally:
            if owns_client:
                await client.aclose()
