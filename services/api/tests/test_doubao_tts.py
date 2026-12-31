"""Unit tests for optional Doubao Seed-TTS 3.0 plug-in (T6.3)."""

from __future__ import annotations

import uuid
from pathlib import Path

import httpx

from app.config import Settings
from app.services.storage import LocalDiskStorageBackend
from app.services.tts import DoubaoDisabledError, DoubaoTTSProvider, MockTTSProvider, VoiceConfig
from app.tasks.pipeline import resolve_tts_provider


async def test_doubao_maps_request_and_uses_clip_cache(tmp_path: Path) -> None:
    storage = LocalDiskStorageBackend(tmp_path / "r2")
    voice = VoiceConfig(voice_id=uuid.uuid4(), name="Doubao Voice")
    captured: list[dict[str, object]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        captured.append({"url": str(request.url), "json": httpx.Response(200).json})
        captured[-1]["body"] = request.content
        return httpx.Response(200, content=b"RIFF-DOUBAO")

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
        provider = DoubaoTTSProvider(api_key="sk-test", http_client=client)
        first = await provider.synthesize_cached(
            "Hello from Doubao.",
            "zh",
            voice,
            "(calm, measured, natural)",
            storage,
        )
        second = await provider.synthesize_cached(
            "Hello from Doubao.",
            "zh",
            voice,
            "(calm, measured, natural)",
            storage,
        )

    assert first.cache_hit is False
    assert second.cache_hit is True
    assert first.wav_bytes == b"RIFF-DOUBAO"
    assert len(captured) == 1
    assert b"style_prompt" in captured[0]["body"]


def test_book_tts_engine_doubao_pro_selects_doubao_provider() -> None:
    cfg = Settings(tts_provider="runpod_voxcpm", doubao_api_key="sk-test")
    provider = resolve_tts_provider(cfg, tts_engine="doubao_pro")
    assert isinstance(provider, DoubaoTTSProvider)
    mock_cfg = Settings(tts_provider="mock", doubao_api_key="sk-test")
    assert isinstance(resolve_tts_provider(mock_cfg, tts_engine="doubao_pro"), MockTTSProvider)


async def test_doubao_disabled_without_api_key() -> None:
    provider = DoubaoTTSProvider(api_key="")
    try:
        await provider.synthesize_line(
            "hi",
            "en",
            VoiceConfig(voice_id=uuid.uuid4(), name="x"),
            "(calm, measured, natural)",
        )
        raise AssertionError("expected DoubaoDisabledError")
    except DoubaoDisabledError:
        pass
