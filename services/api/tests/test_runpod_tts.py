"""Integration tests for RunPodVoxCPMProvider, retries, LoRA training pod, and webhook (T6.2)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings, get_settings
from app.db import Base, Book, Chapter, ScriptLine, Voice, VoiceEmotionClip, create_db_engine
from app.db.session import get_db_session
from app.main import create_app
from app.schemas.api import PreviewVoiceRequest
from app.services.storage import LocalDiskStorageBackend
from app.services.tts import (
    DoubaoTTSProvider,
    EmotionClipConfig,
    LanguageRoutedTTSProvider,
    MockTTSProvider,
    RunPodGPTSoVITSProvider,
    RunPodVoxCPMProvider,
    VoiceConfig,
)
from app.services.tts.runpod_gptsovits import _emotion_from_style, resolve_emotion_clip
from app.services.tts.runpod_gptsovits import format_line_payload as format_gptsovits_line_payload
from app.services.tts.runpod_voxcpm import (
    build_training_pod_command,
    format_line_payload,
    launch_ondemand_training_pod,
)
from app.tasks.pipeline import get_storage_dep, get_tts_provider_dep, resolve_tts_provider


async def test_runpod_provider_retries_503_and_formats_single_line_payload(tmp_path: Path) -> None:
    storage = LocalDiskStorageBackend(tmp_path / "r2")
    voice = VoiceConfig(
        voice_id=uuid.uuid4(),
        name="HK Lead",
        model_type="lora_voxcpm2",
        lora_r2_key="voices/v/lora/v1/adapter.safetensors",
        lora_version=1,
        ref_wav_r2_key="voices/v/ref.wav",
    )
    style = "(tense, restrained, slightly faster)"

    single_payload = format_line_payload(
        line_id="l-0",
        text="你唔使再講。",
        lang="yue",
        voice_config=voice,
        style_prompt=style,
    )
    assert single_payload["lora_r2_key"] == "voices/v/lora/v1/adapter.safetensors"
    assert single_payload["style_prompt"] == style
    assert single_payload["mode"] == "lora"

    attempts = 0
    captured_requests: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        captured_requests.append(json.loads(request.content.decode("utf-8")))
        if attempts == 1:
            return httpx.Response(503, text="worker cold booting")
        clip_key = "clips/mock-hash.wav"
        storage.put_bytes(clip_key, b"RIFF-RUNPOD-WAV", content_type="audio/wav")
        return httpx.Response(
            200,
            json={"output": {"results": [{"clip_hash": "mock-hash", "clip_r2_key": clip_key}]}},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        provider = RunPodVoxCPMProvider(
            api_key="rp-key",
            endpoint_id="ep-123",
            storage=storage,
            webhook_base_url="https://api.example.com",
            http_client=http_client,
            retry_backoff_seconds=0.001,
        )
        wav = await provider.synthesize_line("你唔使再講。", "yue", voice, style)

    assert attempts == 2
    assert wav == b"RIFF-RUNPOD-WAV"
    assert len(captured_requests[0]["input"]["lines"]) == 1
    assert captured_requests[0]["input"]["lines"][0]["style_prompt"] == style


async def test_ondemand_training_pod_command_auto_terminates() -> None:
    vid = uuid.uuid4()
    jid = uuid.uuid4()
    cmd = build_training_pod_command(
        voice_id=vid,
        job_id=jid,
        webhook_url="https://api.example.com/v1/webhooks/runpod",
    )
    assert "runpodctl remove pod" in cmd
    assert "EXIT" in cmd
    assert f"voices/{vid}/lora/v1/adapter.safetensors" in cmd
    assert "train_voxcpm_lora.py" in cmd

    captured: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        assert "api_key" not in request.url.params
        assert request.headers.get("Authorization") == "Bearer rp-key"
        assert request.headers.get("User-Agent") == "runpod-python/2.5.0"
        assert request.method == "POST"
        assert request.url.path == "/v2/pods"
        captured.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            201,
            json={"id": "pod-abc", "desiredStatus": "RUNNING"},
        )

    cfg = Settings(
        runpod_api_key="rp-key",
        runpod_training_gpu_type="NVIDIA L4",
        runpod_training_image="ghcr.io/kelvinhokahim/logocentrism-tts-worker:latest",
        public_webhook_base_url="https://api.example.com",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        res = await launch_ondemand_training_pod(
            voice_id=vid,
            job_id=jid,
            settings=cfg,
            http_client=http_client,
        )

    assert res["id"] == "pod-abc"
    assert captured[0]["gpu"] == {"id": "NVIDIA L4", "count": 1, "minCudaVersion": "12.4"}
    assert captured[0]["cloud"] == "SECURE"
    assert "runpodctl remove pod" in captured[0]["args"]
    assert captured[0]["image"] == "ghcr.io/kelvinhokahim/logocentrism-tts-worker:voxcpm"
    assert not captured[0]["image"].endswith(":latest")


def test_tts_provider_matrix_keeps_live_gptsovits_and_opt_in_voxcpm() -> None:
    mock_cfg = Settings(tts_provider="mock")
    assert isinstance(get_tts_provider_dep(mock_cfg), MockTTSProvider)
    assert isinstance(
        resolve_tts_provider(mock_cfg, tts_engine="doubao_pro"),
        MockTTSProvider,
    )

    live_cfg = Settings(
        tts_provider="runpod",
        runpod_api_key="k",
        runpod_tts_endpoint_id="ep",
    )
    assert isinstance(get_tts_provider_dep(live_cfg), RunPodGPTSoVITSProvider)
    legacy_cfg = Settings(
        tts_provider="runpod_gptsovits",
        runpod_api_key="k",
        runpod_tts_endpoint_id="ep",
    )
    assert isinstance(get_tts_provider_dep(legacy_cfg), RunPodGPTSoVITSProvider)

    vox_cfg = Settings(
        tts_provider="runpod_voxcpm",
        runpod_api_key="k",
        runpod_tts_endpoint_id="gptsovits-ep",
        runpod_voxcpm_endpoint_id="voxcpm-ep",
    )
    vox_provider = get_tts_provider_dep(vox_cfg)
    assert isinstance(vox_provider, LanguageRoutedTTSProvider)
    assert isinstance(vox_provider.provider_for_lang("en"), RunPodVoxCPMProvider)
    assert isinstance(vox_provider.provider_for_lang("zh"), RunPodVoxCPMProvider)
    assert vox_provider.provider_for_lang("en").endpoint_id == "voxcpm-ep"
    yue_provider = vox_provider.provider_for_lang("yue")
    assert isinstance(yue_provider, RunPodGPTSoVITSProvider)
    assert yue_provider.endpoint_id == "gptsovits-ep"
    assert get_tts_provider_dep(live_cfg).endpoint_id == "ep"
    doubao_book = resolve_tts_provider(vox_cfg, tts_engine="doubao_pro")
    assert isinstance(doubao_book, DoubaoTTSProvider)


def test_runpod_voxcpm_refuses_live_gptsovits_endpoint_id() -> None:
    with pytest.raises(RuntimeError, match="RUNPOD_VOXCPM_ENDPOINT_ID"):
        get_tts_provider_dep(
            Settings(
                tts_provider="runpod_voxcpm",
                runpod_api_key="k",
                runpod_tts_endpoint_id="gptsovits-ep",
            )
        )


def test_gptsovits_uses_stored_emotion_clip_ref_text_not_empty_prompt() -> None:
    vid = uuid.uuid4()
    voice = VoiceConfig(
        voice_id=vid,
        name="Arthur Pendelton",
        model_type="finetuned_v2pro",
        ref_wav_r2_key=f"voices/{vid}/emotions/neutral.wav",
        emotion_clips=[
            EmotionClipConfig(
                slot="neutral",
                r2_wav_key=f"voices/{vid}/emotions/neutral.wav",
                ref_text="SEED NEUTRAL",
                ref_lang="en",
            ),
            EmotionClipConfig(
                slot="tense",
                r2_wav_key=f"voices/{vid}/emotions/tense.wav",
                ref_text="HUMAN TENSE TRANSCRIPT",
                ref_lang="yue",
            ),
        ],
    )
    clip = _emotion_from_style("(tense, restrained, slightly faster)", voice, "en")
    assert clip.ref_text == "HUMAN TENSE TRANSCRIPT"
    assert clip.ref_lang == "yue"
    assert clip.r2_wav_key.endswith("/emotions/tense.wav")
    payload = format_gptsovits_line_payload(
        line_id="l-0",
        text="Keep going.",
        lang="yue",
        voice_config=voice,
        emotion_clip=clip,
        speed_factor=1.0,
    )
    assert payload["ref_text"] == "HUMAN TENSE TRANSCRIPT"
    assert payload["ref_lang"] == "yue"
    assert payload["emotion_r2_wav_key"].endswith("/emotions/tense.wav")
    assert payload["emotion_r2_wav_key"] != voice.ref_wav_r2_key


def test_gptsovits_new_voice_without_emotion_clips_uses_ref_wav_and_transcript() -> None:
    vid = uuid.uuid4()
    ref_key = f"voices/{vid}/ref.wav"
    voice = VoiceConfig(
        voice_id=vid,
        name="Newly tagged",
        model_type="zero_shot",
        ref_wav_r2_key=ref_key,
        ref_text="STORED REFERENCE TRANSCRIPT",
        ref_lang="yue",
        emotion_clips=[],
    )
    clip = resolve_emotion_clip(
        voice,
        "(tense, restrained, slightly faster)",
        "en",
        emotion_slot="tense",
    )
    assert clip.r2_wav_key == ref_key
    assert clip.ref_text == "STORED REFERENCE TRANSCRIPT"
    assert clip.ref_lang == "yue"
    assert "/emotions/" not in clip.r2_wav_key
    payload = format_gptsovits_line_payload(
        line_id="l-0",
        text="Keep going.",
        lang="en",
        voice_config=voice,
        emotion_clip=clip,
        speed_factor=0.95,
    )
    assert payload["emotion_r2_wav_key"] == ref_key
    assert payload["ref_text"] == "STORED REFERENCE TRANSCRIPT"
    assert payload["emotion_slot"] == "tense"
    assert payload["speed_factor"] == 0.95


def test_preview_body_without_emotion_slot_selects_style_prompt_clip() -> None:
    body = PreviewVoiceRequest.model_validate(
        {
            "text": "Hello from the sandbox.",
            "lang": "en",
            "style_prompt": "(warm, intimate, gentle)",
        }
    )
    assert "emotion_slot" not in body.model_dump(exclude_unset=True)
    assert body.emotion_slot is None
    vid = uuid.uuid4()
    voice = VoiceConfig(
        voice_id=vid,
        name="Preview",
        model_type="finetuned_v2pro",
        ref_wav_r2_key=f"voices/{vid}/ref.wav",
        emotion_clips=[
            EmotionClipConfig(
                slot="neutral",
                r2_wav_key=f"voices/{vid}/emotions/neutral.wav",
                ref_text="NEUTRAL CLIP",
                ref_lang="en",
            ),
            EmotionClipConfig(
                slot="warm",
                r2_wav_key=f"voices/{vid}/emotions/warm.wav",
                ref_text="WARM CLIP",
                ref_lang="en",
            ),
        ],
    )
    clip = resolve_emotion_clip(
        voice,
        body.style_prompt,
        body.lang,
        emotion_slot=body.emotion_slot,
    )
    assert clip.slot == "warm"
    assert clip.ref_text == "WARM CLIP"
    assert clip.r2_wav_key.endswith("/emotions/warm.wav")


def test_preview_body_explicit_emotion_slot_wins_over_style_prompt() -> None:
    body = PreviewVoiceRequest.model_validate(
        {
            "text": "Hello from the sandbox.",
            "lang": "en",
            "style_prompt": "(tense, restrained, slightly faster)",
            "emotion_slot": "sad",
        }
    )
    assert body.emotion_slot == "sad"
    vid = uuid.uuid4()
    voice = VoiceConfig(
        voice_id=vid,
        name="Preview",
        model_type="finetuned_v2pro",
        ref_wav_r2_key=f"voices/{vid}/ref.wav",
        emotion_clips=[
            EmotionClipConfig(
                slot="tense",
                r2_wav_key=f"voices/{vid}/emotions/tense.wav",
                ref_text="TENSE CLIP",
                ref_lang="en",
            ),
            EmotionClipConfig(
                slot="sad",
                r2_wav_key=f"voices/{vid}/emotions/sad.wav",
                ref_text="SAD CLIP",
                ref_lang="en",
            ),
        ],
    )
    clip = resolve_emotion_clip(
        voice,
        body.style_prompt,
        body.lang,
        emotion_slot=body.emotion_slot,
    )
    assert clip.slot == "sad"
    assert clip.ref_text == "SAD CLIP"
    assert clip.r2_wav_key.endswith("/emotions/sad.wav")


class _ClipCaptureTTS(MockTTSProvider):
    def __init__(self) -> None:
        super().__init__()
        self.clips: list[EmotionClipConfig] = []

    async def synthesize_line(
        self,
        text: str,
        lang: str,
        voice_config: VoiceConfig,
        style_prompt: str,
        emotion_slot: str | None = None,
        speed_factor: float = 1.0,
    ) -> bytes:
        self.clips.append(
            resolve_emotion_clip(
                voice_config,
                style_prompt,
                lang,
                emotion_slot=emotion_slot,
            )
        )
        return await super().synthesize_line(
            text,
            lang,
            voice_config,
            style_prompt,
            emotion_slot=emotion_slot,
            speed_factor=speed_factor,
        )


def _preview_client_with_emotion_clips(
    tmp_path: Path, provider: _ClipCaptureTTS
) -> tuple[TestClient, uuid.UUID]:
    vid = uuid.uuid4()
    storage = LocalDiskStorageBackend(tmp_path / "r2", public_base_url="http://testserver")
    engine = create_db_engine(f"sqlite+aiosqlite:///{tmp_path / 'preview.db'}")
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def _seed() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with factory() as session:
            session.add(
                Voice(
                    id=vid,
                    name="Preview Bank",
                    is_starter=True,
                    model_type="finetuned_v2pro",
                    training_status="ready",
                    ref_wav_r2_key=f"voices/{vid}/ref.wav",
                    profile_json={"gender": "male", "languages_detected": ["en"]},
                )
            )
            await session.flush()
            for slot, transcript in (
                ("neutral", "NEUTRAL CLIP"),
                ("warm", "WARM CLIP"),
                ("tense", "TENSE CLIP"),
                ("sad", "SAD CLIP"),
            ):
                session.add(
                    VoiceEmotionClip(
                        voice_id=vid,
                        slot=slot,
                        r2_wav_key=f"voices/{vid}/emotions/{slot}.wav",
                        ref_text=transcript,
                        ref_lang="en",
                        duration_ms=6000,
                    )
                )
            await session.commit()

    asyncio.run(_seed())
    app = create_app()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_storage_dep] = lambda: storage
    app.dependency_overrides[get_tts_provider_dep] = lambda: provider
    app.dependency_overrides[get_settings] = lambda: Settings(
        app_env="test",
        storage_mode="local",
        local_storage_path=str(tmp_path / "r2"),
        auto_seed_demo=False,
        tts_provider="mock",
    )
    return TestClient(app), vid


def test_preview_endpoint_omitted_emotion_slot_selects_style_clip(tmp_path: Path) -> None:
    provider = _ClipCaptureTTS()
    client, vid = _preview_client_with_emotion_clips(tmp_path, provider)
    with client:
        resp = client.post(
            f"/v1/voices/{vid}/preview",
            json={
                "text": "Hello from the sandbox.",
                "lang": "en",
                "style_prompt": "(warm, intimate, gentle)",
            },
        )
    assert resp.status_code == 200, resp.text
    assert provider.clips[0].slot == "warm"
    assert provider.clips[0].r2_wav_key.endswith("/emotions/warm.wav")
    assert provider.clips[0].ref_text == "WARM CLIP"


def test_preview_endpoint_explicit_emotion_slot_wins_over_style(tmp_path: Path) -> None:
    provider = _ClipCaptureTTS()
    client, vid = _preview_client_with_emotion_clips(tmp_path, provider)
    with client:
        resp = client.post(
            f"/v1/voices/{vid}/preview",
            json={
                "text": "Hello from the sandbox.",
                "lang": "en",
                "style_prompt": "(tense, restrained, slightly faster)",
                "emotion_slot": "sad",
            },
        )
    assert resp.status_code == 200, resp.text
    assert provider.clips[0].slot == "sad"
    assert provider.clips[0].r2_wav_key.endswith("/emotions/sad.wav")
    assert provider.clips[0].ref_text == "SAD CLIP"


def test_gptsovits_explicit_emotion_slot_beats_style_prompt_words() -> None:
    vid = uuid.uuid4()
    voice = VoiceConfig(
        voice_id=vid,
        name="Arthur",
        model_type="finetuned_v2pro",
        ref_wav_r2_key=f"voices/{vid}/ref.wav",
        emotion_clips=[
            EmotionClipConfig(
                slot="neutral",
                r2_wav_key=f"voices/{vid}/emotions/neutral.wav",
                ref_text="NEUTRAL",
                ref_lang="en",
            ),
            EmotionClipConfig(
                slot="sad",
                r2_wav_key=f"voices/{vid}/emotions/sad.wav",
                ref_text="SAD CLIP",
                ref_lang="en",
            ),
        ],
    )
    clip = _emotion_from_style(
        "(tense, restrained, slightly faster)",
        voice,
        "en",
        emotion_slot="sad",
    )
    assert clip.slot == "sad"
    assert clip.ref_text == "SAD CLIP"
    assert clip.r2_wav_key.endswith("/emotions/sad.wav")


async def test_gptsovits_synthesize_line_sends_caller_speed_factor() -> None:
    captured: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={"output": {"results": [{"audio_b64": "UklGRgAAAABB"}]}},
        )

    vid = uuid.uuid4()
    voice = VoiceConfig(
        voice_id=vid,
        name="Paced",
        model_type="zero_shot",
        ref_wav_r2_key=f"voices/{vid}/ref.wav",
        ref_text="hello",
        ref_lang="en",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        provider = RunPodGPTSoVITSProvider(
            api_key="rp-key",
            endpoint_id="ep-live",
            http_client=http_client,
        )
        await provider.synthesize_line(
            "The door slammed.",
            "en",
            voice,
            "(tense, restrained, slightly faster)",
            emotion_slot="tense",
            speed_factor=0.95,
        )

    line = captured[0]["input"]["lines"][0]
    assert line["speed_factor"] == 0.95
    assert line["emotion_slot"] == "tense"
    assert line["emotion_r2_wav_key"] == f"voices/{vid}/ref.wav"
    assert line["ref_text"] == "hello"


def test_format_line_payload_clones_when_lora_key_is_unset() -> None:
    voice = VoiceConfig(
        voice_id=uuid.uuid4(),
        name="Starter",
        model_type="zero_shot",
        ref_wav_r2_key="voices/v/emotions/neutral.wav",
        lora_r2_key=None,
        lora_version=0,
        ref_text=(
            "The ledger rested undisturbed beside the brass reading lamp "
            "as dusk settled over the library."
        ),
    )
    payload = format_line_payload(
        line_id="l-0",
        text="Hello.",
        lang="en",
        voice_config=voice,
        style_prompt="(calm, measured, natural)",
    )
    assert payload["mode"] == "clone"
    assert payload["lora_r2_key"] is None
    assert payload["ref_wav_r2_key"].endswith("emotions/neutral.wav")
    assert payload["prompt_text"] == ""
    assert payload["ref_text"] == ""
    assert payload["style_prompt"] == "(calm, measured, natural)"


def test_format_line_payload_voice_design_omits_reference_clone() -> None:
    voice = VoiceConfig(
        voice_id=uuid.uuid4(),
        name="蒋丞",
        model_type="voice_design",
        ref_wav_r2_key=None,
        voice_design_prompt="(广东话, young male voice, natural dramatic cadence)",
    )
    payload = format_line_payload(
        line_id="l-yue",
        text="怎么怎么怎么为什么为什么为什么blablablabla……",
        lang="yue",
        voice_config=voice,
        style_prompt="(广东话，书面语朗读, tense)",
    )
    assert payload["mode"] == "voice_design"
    assert payload["ref_wav_r2_key"] is None
    assert payload["lang"] == "yue"
    assert "广东话" in str(payload["voice_design_prompt"])


def test_format_line_payload_omits_hifi_transcript_when_style_present() -> None:
    voice = VoiceConfig(
        voice_id=uuid.uuid4(),
        name="Arthur",
        model_type="zero_shot",
        ref_wav_r2_key="voices/v/emotions/neutral.wav",
        ref_text="The ledger rested undisturbed beside the brass reading lamp.",
    )
    styled = format_line_payload(
        line_id="l-en",
        text="Hello from Audiobook Studio. This is a live VoxCPM preview.",
        lang="en",
        voice_config=voice,
        style_prompt="(calm, clear, natural)",
    )
    assert styled["text"] == "Hello from Audiobook Studio. This is a live VoxCPM preview."
    assert styled["style_prompt"] == "(calm, clear, natural)"
    assert styled["prompt_text"] == ""
    assert styled["ref_text"] == ""

    unstyled = format_line_payload(
        line_id="l-plain",
        text="The quick brown fox jumps over the lazy dog near the riverbank.",
        lang="en",
        voice_config=voice,
        style_prompt="",
    )
    assert unstyled["prompt_text"].startswith("The ledger rested undisturbed")
    assert unstyled["ref_text"] == unstyled["prompt_text"]


def test_tts_provider_fallback_to_mock_and_chapter_webhook_restitch(tmp_path: Path) -> None:
    mock_cfg = Settings(tts_provider="mock")
    assert isinstance(get_tts_provider_dep(mock_cfg), MockTTSProvider)

    rp_cfg = Settings(
        tts_provider="runpod_voxcpm",
        runpod_api_key="k",
        runpod_tts_endpoint_id="gptsovits-ep",
        runpod_voxcpm_endpoint_id="voxcpm-ep",
    )
    routed = get_tts_provider_dep(rp_cfg)
    assert isinstance(routed, LanguageRoutedTTSProvider)
    assert routed.provider_for_lang("en").endpoint_id == "voxcpm-ep"
    assert routed.provider_for_lang("yue").endpoint_id == "gptsovits-ep"

    db_path = tmp_path / "wh.db"
    storage = LocalDiskStorageBackend(tmp_path / "r2")
    secret = "wh-secret"
    engine = create_db_engine(f"sqlite+aiosqlite:///{db_path}")
    factory = async_sessionmaker(engine, expire_on_commit=False)

    mock_tts = MockTTSProvider()
    wav_bytes = asyncio.run(
        mock_tts.synthesize_line(
            "Hello from RunPod worker.",
            "en",
            VoiceConfig(voice_id=uuid.uuid4(), name="Tester"),
            "(calm, measured, natural)",
        )
    )
    clip_key = "clips/rp-ch-line0.wav"
    storage.put_bytes(clip_key, wav_bytes, content_type="audio/wav")

    chapter_id = uuid.uuid4()
    line_id = uuid.uuid4()

    async def _seed() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with factory() as session:
            book = Book(
                user_id=uuid.uuid4(),
                title="Webhook Book",
                source_r2_key="uploads/u/b/source.epub",
                source_format="epub",
                mode="nonfiction",
                primary_lang="en",
            )
            session.add(book)
            await session.flush()
            session.add(
                Chapter(id=chapter_id, book_id=book.id, chapter_index=0, title="Ch 1")
            )
            await session.flush()
            session.add(
                ScriptLine(
                    id=line_id,
                    chapter_id=chapter_id,
                    line_index=0,
                    display_text="Hello from RunPod worker.",
                    spoken_text="Hello from RunPod worker.",
                )
            )
            await session.commit()

    asyncio.run(_seed())

    app = create_app()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_storage_dep] = lambda: storage
    app.dependency_overrides[get_settings] = lambda: Settings(
        app_env="test",
        storage_mode="local",
        local_storage_path=str(tmp_path / "r2"),
        runpod_webhook_secret=secret,
    )

    try:
        with TestClient(app) as client:
            body = json.dumps(
                {
                    "status": "succeeded",
                    "chapter_id": str(chapter_id),
                    "results": [
                        {
                            "line_id": str(line_id),
                            "clip_hash": "rp-ch-line0",
                            "clip_r2_key": clip_key,
                        }
                    ],
                }
            ).encode("utf-8")
            sig = "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
            resp = client.post(
                "/v1/webhooks/runpod",
                content=body,
                headers={"X-RunPod-Signature": sig},
            )
            assert resp.status_code == 200
            assert resp.json()["accepted"] is True
    finally:
        asyncio.run(engine.dispose())
