"""Unit tests for the unpublished VoxCPM handler (not the live GHCR image)."""

from __future__ import annotations

import asyncio
import io
import json
import os
import sys
import types
from pathlib import Path
from typing import Any, Self

import numpy as np
from app.routers.webhooks import verify_runpod_hmac
from botocore.exceptions import ClientError
from voxcpm import engine as engine_mod
from voxcpm import handler as worker_handler


class _FakeR2S3:
    def __init__(self, seed_objects: dict[str, bytes]) -> None:
        self.objects = dict(seed_objects)

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        del Bucket
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey", "Message": "Missing"}}, "GetObject")
        return {"Body": io.BytesIO(self.objects[Key])}

    def head_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        del Bucket
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "404", "Message": "Missing"}}, "HeadObject")
        return {"ContentLength": len(self.objects[Key])}

    def put_object(self, *, Bucket: str, Key: str, Body: bytes, ContentType: str) -> None:
        del Bucket, ContentType
        self.objects[Key] = Body


def test_handler_caches_lora_and_ref_synthesizes_batch_and_signs_webhook(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    lora_key = "voices/v1/lora/v1/adapter.safetensors"
    ref_key = "voices/v1/ref.wav"
    s3 = _FakeR2S3({lora_key: b"lora-bytes", ref_key: b"RIFF-REF"})
    monkeypatch.setenv("R2_BUCKET_NAME", "audiobook-studio")
    monkeypatch.setenv("RUNPOD_WEBHOOK_SECRET", "runpod-hmac-test-secret")
    monkeypatch.setattr(worker_handler, "DEFAULT_CACHE_DIR", tmp_path / "r2_cache")

    engine = worker_handler.MockNanoVllmEngine()
    worker_handler.set_engine(engine)

    webhook_posts: list[dict[str, Any]] = []

    class _FakeClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            del args, kwargs

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def post(self, url: str, *, content: bytes, headers: dict[str, str]) -> None:
            webhook_posts.append({"url": url, "content": content, "headers": headers})

    monkeypatch.setattr(worker_handler.httpx, "Client", _FakeClient)

    job = {
        "job_id": "job-123",
        "chapter_id": "ch-1",
        "webhook_url": "https://api.example.com/v1/webhooks/runpod",
        "model_version": "voxcpm2-1.0",
        "lines": [
            {
                "line_id": "l0",
                "text": "Line zero.",
                "lang": "yue",
                "voice_id": "v1",
                "style_prompt": "(tense, restrained, slightly faster)",
                "mode": "lora",
                "lora_r2_key": lora_key,
                "lora_version": 1,
                "ref_wav_r2_key": ref_key,
            },
            {
                "line_id": "l1",
                "text": "Line one.",
                "lang": "yue",
                "voice_id": "v1",
                "style_prompt": "(calm, atmospheric, measured pace)",
                "mode": "lora",
                "lora_r2_key": lora_key,
                "lora_version": 1,
            },
        ],
    }

    result = worker_handler.process_lines(job, s3_client=s3)
    assert engine.base_loads == 1
    assert result["status"] == "succeeded"
    assert len(result["results"]) == 2
    for item in result["results"]:
        assert item["clip_r2_key"] == f"clips/{item['clip_hash']}.wav"
        assert item["clip_r2_key"] in s3.objects

    assert len(webhook_posts) == 1
    post = webhook_posts[0]
    secret = os.environ["RUNPOD_WEBHOOK_SECRET"]
    assert verify_runpod_hmac(post["content"], post["headers"]["X-RunPod-Signature"], secret)
    assert json.loads(post["content"].decode("utf-8"))["job_id"] == "job-123"


def test_missing_lora_adapter_falls_back_to_ref_wav(tmp_path: Path, monkeypatch: Any) -> None:
    ref_key = "voices/v1/emotions/neutral.wav"
    s3 = _FakeR2S3({ref_key: b"RIFF-REF"})
    monkeypatch.setattr(worker_handler, "DEFAULT_CACHE_DIR", tmp_path / "r2_cache")
    engine = worker_handler.MockNanoVllmEngine()
    worker_handler.set_engine(engine)
    job = {
        "job_id": "job-starter",
        "lines": [
            {
                "line_id": "l0",
                "text": "Starter clone line.",
                "lang": "en",
                "voice_id": "v1",
                "style_prompt": "(calm, measured, natural)",
                "mode": "lora",
                "lora_r2_key": "voices/v1/lora/v1/adapter.safetensors",
                "lora_version": 1,
                "ref_wav_r2_key": ref_key,
            }
        ],
    }
    result = worker_handler.process_lines(job, s3_client=s3)
    assert result["status"] == "succeeded"
    assert engine.lora_loads == []
    assert (tmp_path / "r2_cache" / ref_key).is_file()


def test_compose_target_text_wraps_style_and_voice_design() -> None:
    clone = worker_handler.compose_target_text(
        "Hello.",
        style_prompt="(calm, measured, natural)",
        mode="clone",
    )
    assert clone == "(calm, measured, natural)Hello."
    design = worker_handler.compose_target_text(
        "Welcome.",
        style_prompt="(ignored)",
        voice_design_prompt="an elderly raspy tavern keeper",
        mode="voice_design",
    )
    assert design.startswith("(an elderly raspy tavern keeper)")
    en = worker_handler.compose_target_text(
        "Hello from Audiobook Studio. This is a live VoxCPM preview.",
        style_prompt="(calm, clear, natural)",
        mode="clone",
    )
    assert en.startswith("(calm, clear, natural)")
    assert "Hello from Audiobook Studio" in en
    zh = worker_handler.compose_target_text(
        "今天天气很好，我们一起去公园散步吧。",
        style_prompt="(calm, measured, natural)",
        mode="clone",
    )
    assert zh.startswith("(calm, measured, natural)")
    assert "今天天气很好" in zh
    zh_locked = worker_handler.compose_target_text(
        "夜班電車",
        style_prompt="(read the title clearly, measured pace)",
        mode="clone",
        lang="zh",
    )
    assert zh_locked == "(普通话，read the title clearly, measured pace)夜班電車"
    assert zh_locked.endswith("夜班電車")
    already_locked = worker_handler.compose_target_text(
        "夜班電車 · 普通話",
        style_prompt="(普通话，calm, measured, natural)",
        mode="clone",
        lang="zh",
    )
    assert already_locked.startswith("(普通话，calm, measured, natural)")
    assert already_locked.endswith("夜班電車 · 普通話")
    yue = worker_handler.compose_target_text(
        "你好，呢個係有聲書工作室嘅現場語音測試。",
        style_prompt="(平穩、清晰、自然)",
        mode="clone",
        lang="yue",
    )
    assert yue.startswith("(广东话，平穩、清晰、自然)")
    assert yue.endswith("你好，呢個係有聲書工作室嘅現場語音測試。")
    literary = worker_handler.compose_target_text(
        "怎么怎么怎么为什么为什么为什么",
        style_prompt="(广东话，书面语朗读, calm)",
        mode="clone",
        lang="yue",
    )
    assert literary.startswith("(广东话，书面语朗读, calm)")
    assert "怎么怎么怎么为什么为什么为什么" in literary
    unstyled = worker_handler.compose_target_text(
        "The quick brown fox jumps over the lazy dog near the riverbank.",
        style_prompt="",
        mode="clone",
    )
    assert unstyled == "The quick brown fox jumps over the lazy dog near the riverbank."


def test_prepare_lora_dir_renames_adapter_safetensors(tmp_path: Path) -> None:
    adapter = tmp_path / "adapter.safetensors"
    adapter.write_bytes(b"lora-bytes")
    (tmp_path / "lora_config.json").write_text("{}", encoding="utf-8")
    lora_dir = worker_handler.prepare_lora_checkpoint_dir(adapter)
    assert (lora_dir / "lora_weights.safetensors").read_bytes() == b"lora-bytes"
    assert (lora_dir / "lora_config.json").is_file()


def test_get_engine_without_mock_uses_real_engine_class(monkeypatch: Any) -> None:
    worker_handler.set_engine(None)
    monkeypatch.delenv("VOXCPM_FORCE_MOCK", raising=False)
    monkeypatch.setattr(worker_handler, "_BASE_STATE", worker_handler.BaseWeightState(base_dir=Path("/tmp")))

    class _Boom(worker_handler.NanoVllmVoxCPMEngine):
        def load_base_weights(self, base_dir: Path) -> None:
            raise RuntimeError(f"missing runtime at {base_dir}")

    monkeypatch.setattr(worker_handler, "NanoVllmVoxCPMEngine", _Boom)
    try:
        worker_handler.get_engine()
    except RuntimeError as exc:
        assert "missing runtime" in str(exc)
    else:
        raise AssertionError("production path must not fall back to MockNanoVllmEngine")
    finally:
        worker_handler.set_engine(None)


def test_process_lines_forwards_stored_prompt_text(tmp_path: Path, monkeypatch: Any) -> None:
    class _CaptureEngine(worker_handler.MockNanoVllmEngine):
        def __init__(self) -> None:
            super().__init__()
            self.prompt_texts: list[str] = []

        def synthesize_single_line(self, **kwargs: Any) -> bytes:  # type: ignore[no-untyped-def]
            self.prompt_texts.append(str(kwargs.get("prompt_text") or ""))
            return super().synthesize_single_line(**kwargs)

    engine = _CaptureEngine()
    worker_handler.set_engine(engine)
    monkeypatch.setattr(worker_handler, "DEFAULT_CACHE_DIR", tmp_path / "r2_cache")
    ref_key = "voices/v1/emotions/neutral.wav"
    s3 = _FakeR2S3({ref_key: b"RIFF-REF"})
    worker_handler.process_lines(
        {
            "lines": [
                {
                    "line_id": "l0",
                    "text": "Line.",
                    "voice_id": "v1",
                    "style_prompt": "(calm, measured, natural)",
                    "mode": "clone",
                    "ref_wav_r2_key": ref_key,
                    "prompt_text": (
                        "The ledger rested undisturbed beside the brass reading lamp "
                        "as dusk settled over the library."
                    ),
                }
            ]
        },
        s3_client=s3,
    )
    assert engine.prompt_texts[0].startswith("The ledger rested undisturbed")


class _ContractNanoServer:
    """Stands in for SyncVoxCPM2ServerPool without importing nano-vLLM."""

    def __init__(self) -> None:
        self.generate_calls: list[dict[str, Any]] = []

    def encode_latents(self, wav: bytes, wav_format: str) -> bytes:
        del wav, wav_format
        return np.ones(8, dtype=np.float32).tobytes()

    def generate(self, **kwargs: Any) -> Any:
        prompt_latents = kwargs.get("prompt_latents")
        prompt_text = kwargs.get("prompt_text") or ""
        if prompt_latents is None and len(prompt_text) > 0:
            raise ValueError("Prompt text is not allowed when prompt latents are not provided")
        if prompt_latents is not None and len(prompt_text) == 0:
            raise ValueError("Prompt text is required when prompt latents are provided")
        self.generate_calls.append(kwargs)
        yield np.zeros(4800, dtype=np.float32)


def test_nanovllm_engine_omits_prompt_text_without_latents(tmp_path: Path) -> None:
    server = _ContractNanoServer()
    engine = worker_handler.NanoVllmVoxCPMEngine(server=server)
    engine.load_base_weights(tmp_path)
    wav = engine.synthesize_single_line(
        text="Welcome.",
        lang="en",
        style_prompt="(calm, measured, natural)",
        ref_wav_path=None,
        voice_design_prompt="an elderly raspy tavern keeper",
        mode="voice_design",
        prompt_text="The ledger rested undisturbed.",
    )
    assert wav[:4] == b"RIFF"
    call = server.generate_calls[0]
    assert call["prompt_latents"] is None
    assert call["prompt_text"] == ""


def test_nanovllm_engine_styled_clone_skips_hifi_prompt_transcript(tmp_path: Path) -> None:
    server = _ContractNanoServer()
    engine = worker_handler.NanoVllmVoxCPMEngine(server=server)
    engine.load_base_weights(tmp_path)
    ref = tmp_path / "ref.wav"
    ref.write_bytes(b"RIFF-REF")
    engine.synthesize_single_line(
        text="Hello from Audiobook Studio. This is a live VoxCPM preview.",
        lang="en",
        style_prompt="(calm, clear, natural)",
        ref_wav_path=ref,
        voice_design_prompt=None,
        mode="clone",
        prompt_text="The ledger rested undisturbed.",
    )
    call = server.generate_calls[0]
    assert call["prompt_latents"] is None
    assert call["prompt_text"] == ""
    assert call["ref_audio_latents"]
    assert call["target_text"] == (
        "(calm, clear, natural)Hello from Audiobook Studio. This is a live VoxCPM preview."
    )
    assert call["lora_name"] is None  # load_lora not called


def test_nanovllm_engine_hifi_prompt_only_without_style_prefix(tmp_path: Path) -> None:
    server = _ContractNanoServer()
    engine = worker_handler.NanoVllmVoxCPMEngine(server=server)
    engine.load_base_weights(tmp_path)
    ref = tmp_path / "ref.wav"
    ref.write_bytes(b"RIFF-REF")
    engine.synthesize_single_line(
        text="The quick brown fox jumps over the lazy dog near the riverbank.",
        lang="en",
        style_prompt="",
        ref_wav_path=ref,
        voice_design_prompt=None,
        mode="clone",
        prompt_text="The ledger rested undisturbed.",
    )
    call = server.generate_calls[0]
    assert call["prompt_latents"]
    assert call["prompt_text"] == "The ledger rested undisturbed."
    assert call["target_text"] == (
        "The quick brown fox jumps over the lazy dog near the riverbank."
    )


def test_nanovllm_engine_default_style_is_control_prefix_not_hifi(tmp_path: Path) -> None:
    """API-omitted style still defaults on the worker; must not enter Hi-Fi."""
    server = _ContractNanoServer()
    engine = worker_handler.NanoVllmVoxCPMEngine(server=server)
    engine.load_base_weights(tmp_path)
    ref = tmp_path / "ref.wav"
    ref.write_bytes(b"RIFF-REF")
    for text, lang, style in (
        (
            "The quick brown fox jumps over the lazy dog near the riverbank.",
            "en",
            "(calm, measured, natural)",
        ),
        ("今天天气很好，我们一起去公园散步吧。", "zh", "(calm, measured, natural)"),
        ("夜班電車", "zh", "(read the title clearly, measured pace)"),
        ("你好，呢個係有聲書工作室嘅現場語音測試。", "yue", "(平穩、清晰、自然)"),
    ):
        server.generate_calls.clear()
        engine.synthesize_single_line(
            text=text,
            lang=lang,
            style_prompt=style,
            ref_wav_path=ref,
            voice_design_prompt=None,
            mode="clone",
            prompt_text="stored starter ref_text must not enable Hi-Fi",
        )
        call = server.generate_calls[0]
        inner = style[1:-1]
        if lang == "yue":
            assert call["target_text"] == f"(广东话，{inner}){text}"
        elif lang == "zh":
            assert call["target_text"] == f"(普通话，{inner}){text}"
        else:
            assert call["target_text"] == f"({inner}){text}"
        assert call["prompt_latents"] is None
        assert call["prompt_text"] == ""
        assert call["ref_audio_latents"]


def test_build_generate_kwargs_matches_nanovllm_contract() -> None:
    empty = worker_handler.build_generate_kwargs(
        target_text="Hi",
        prompt_latents=None,
        prompt_text="should be dropped",
        ref_audio_latents=None,
        lora_name=None,
    )
    assert empty["prompt_text"] == ""
    assert empty["prompt_latents"] is None
    paired = worker_handler.build_generate_kwargs(
        target_text="Hi",
        prompt_latents=b"lat",
        prompt_text=" transcript ",
        ref_audio_latents=None,
        lora_name="voice_a",
    )
    assert paired["prompt_text"] == "transcript"
    try:
        worker_handler.build_generate_kwargs(
            target_text="Hi",
            prompt_latents=b"lat",
            prompt_text="  ",
            ref_audio_latents=None,
            lora_name=None,
        )
    except ValueError as exc:
        assert "required" in str(exc).lower()
    else:
        raise AssertionError("latents without transcript must fail")


def test_start_serverless_registers_handler_and_serves_real_engine(tmp_path: Path) -> None:
    server = _ContractNanoServer()
    engine = worker_handler.NanoVllmVoxCPMEngine(server=server)
    worker_handler.set_engine(engine)
    started: list[dict[str, Any]] = []
    fake_runpod = types.SimpleNamespace(
        serverless=types.SimpleNamespace(start=lambda cfg: started.append(cfg))
    )
    worker_handler.start_serverless(fake_runpod)
    assert started[0]["handler"] is worker_handler.handler

    s3 = _FakeR2S3({})
    worker_handler.DEFAULT_CACHE_DIR = tmp_path / "r2_cache"
    result = worker_handler.process_lines(
        {
            "lines": [
                {
                    "line_id": "l0",
                    "text": "Designed line.",
                    "voice_id": "v1",
                    "style_prompt": "(calm, measured, natural)",
                    "mode": "voice_design",
                    "voice_design_prompt": "young narrator",
                    "prompt_text": "stored transcript must not be sent without latents",
                }
            ]
        },
        s3_client=s3,
    )
    assert result["status"] == "succeeded"
    assert server.generate_calls[0]["prompt_text"] == ""
    assert server.generate_calls[0]["prompt_latents"] is None
    worker_handler.set_engine(None)


class _AsyncContractNanoServer:
    """Stands in for AsyncVoxCPM2ServerPool (coroutines + async generator)."""

    def __init__(self) -> None:
        self.generate_calls: list[dict[str, Any]] = []
        self.encode_calls = 0
        self.ready = 0

    async def wait_for_ready(self) -> None:
        self.ready += 1

    async def get_model_info(self) -> Any:
        return types.SimpleNamespace(output_sample_rate=16000, sample_rate=16000)

    async def encode_latents(self, wav: bytes, wav_format: str) -> bytes:
        del wav_format
        self.encode_calls += 1
        return np.ones(8, dtype=np.float32).tobytes() if wav else b""

    async def generate(self, **kwargs: Any) -> Any:
        self.generate_calls.append(kwargs)
        yield np.zeros(1600, dtype=np.float32)


def test_async_pool_on_running_loop_materializes_via_isolated_thread(tmp_path: Path) -> None:
    server = _AsyncContractNanoServer()
    engine = worker_handler.NanoVllmVoxCPMEngine(server=server, isolate_inference=True)

    async def _runpod_sync_handler_thread() -> bytes:
        assert engine_mod.has_running_event_loop()
        engine.load_base_weights(tmp_path)
        assert engine.sample_rate == 16000
        assert server.ready == 1
        return engine.synthesize_single_line(
            text="Hello.",
            lang="en",
            style_prompt="(calm, measured, natural)",
            ref_wav_path=None,
            voice_design_prompt=None,
            mode="voice_design",
            prompt_text="",
        )

    wav = asyncio.run(_runpod_sync_handler_thread())
    assert wav[:4] == b"RIFF"
    assert server.generate_calls[0]["prompt_latents"] is None


def test_from_pretrained_does_not_see_runpod_event_loop(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    seen: dict[str, bool] = {}

    class _FakeLoRAConfig:
        def __init__(self, **kwargs: Any) -> None:
            del kwargs

    config_mod = types.ModuleType("nanovllm_voxcpm.models.voxcpm2.config")
    config_mod.LoRAConfig = _FakeLoRAConfig  # type: ignore[attr-defined]
    sys.modules["nanovllm_voxcpm"] = types.ModuleType("nanovllm_voxcpm")
    sys.modules["nanovllm_voxcpm.models"] = types.ModuleType("nanovllm_voxcpm.models")
    sys.modules["nanovllm_voxcpm.models.voxcpm2"] = types.ModuleType(
        "nanovllm_voxcpm.models.voxcpm2"
    )
    sys.modules["nanovllm_voxcpm.models.voxcpm2.config"] = config_mod

    def _create_pretrained_server(**kwargs: Any) -> _ContractNanoServer:
        del kwargs
        seen["loop"] = engine_mod.has_running_event_loop()
        return _ContractNanoServer()

    monkeypatch.setattr(engine_mod, "create_pretrained_server", _create_pretrained_server)

    async def _first_job() -> None:
        assert engine_mod.has_running_event_loop()
        engine = engine_mod.NanoVllmVoxCPMEngine()
        engine.load_base_weights(tmp_path)
        engine.synthesize_single_line(
            text="Designed.",
            lang="en",
            style_prompt="(calm, measured, natural)",
            ref_wav_path=None,
            voice_design_prompt="young narrator",
            mode="voice_design",
        )

    asyncio.run(_first_job())
    assert seen["loop"] is False


def test_create_pretrained_server_rejects_running_loop() -> None:
    async def _bad() -> None:
        engine_mod.create_pretrained_server(
            model_source="openbmb/VoxCPM2",
            lora_config=None,
            devices=[0],
        )

    try:
        asyncio.run(_bad())
    except RuntimeError as exc:
        assert "AsyncVoxCPM2ServerPool" in str(exc)
    else:
        raise AssertionError("from_pretrained must refuse a running asyncio loop")


def test_resolve_enforce_eager_defaults_true(monkeypatch: Any) -> None:
    monkeypatch.delenv("VOXCPM_ENFORCE_EAGER", raising=False)
    assert engine_mod.resolve_enforce_eager() is True
    monkeypatch.setenv("VOXCPM_ENFORCE_EAGER", "")
    assert engine_mod.resolve_enforce_eager() is True
    monkeypatch.setenv("VOXCPM_ENFORCE_EAGER", "0")
    assert engine_mod.resolve_enforce_eager() is False
    monkeypatch.setenv("VOXCPM_ENFORCE_EAGER", "false")
    assert engine_mod.resolve_enforce_eager() is False
    monkeypatch.setenv("VOXCPM_ENFORCE_EAGER", "1")
    assert engine_mod.resolve_enforce_eager() is True


def _install_fake_nanovllm(monkeypatch: Any, captured: dict[str, Any]) -> None:
    class _FakeLoRAConfig:
        def __init__(self, **kwargs: Any) -> None:
            self.kwargs = kwargs

    class _FakeVoxCPM:
        @staticmethod
        def from_pretrained(**kwargs: Any) -> _ContractNanoServer:
            captured.clear()
            captured.update(kwargs)
            return _ContractNanoServer()

    pkg = types.ModuleType("nanovllm_voxcpm")
    pkg.VoxCPM = _FakeVoxCPM  # type: ignore[attr-defined]
    models = types.ModuleType("nanovllm_voxcpm.models")
    voxcpm2 = types.ModuleType("nanovllm_voxcpm.models.voxcpm2")
    config_mod = types.ModuleType("nanovllm_voxcpm.models.voxcpm2.config")
    config_mod.LoRAConfig = _FakeLoRAConfig  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "nanovllm_voxcpm", pkg)
    monkeypatch.setitem(sys.modules, "nanovllm_voxcpm.models", models)
    monkeypatch.setitem(sys.modules, "nanovllm_voxcpm.models.voxcpm2", voxcpm2)
    monkeypatch.setitem(sys.modules, "nanovllm_voxcpm.models.voxcpm2.config", config_mod)


def test_create_pretrained_server_passes_enforce_eager_by_default(
    monkeypatch: Any,
) -> None:
    captured: dict[str, Any] = {}
    _install_fake_nanovllm(monkeypatch, captured)
    monkeypatch.delenv("VOXCPM_ENFORCE_EAGER", raising=False)
    server = engine_mod.create_pretrained_server(
        model_source="openbmb/VoxCPM2",
        lora_config="keep-lora",
        devices=[0],
    )
    assert isinstance(server, _ContractNanoServer)
    assert captured["enforce_eager"] is True
    assert captured["lora_config"] == "keep-lora"
    monkeypatch.setenv("VOXCPM_ENFORCE_EAGER", "0")
    engine_mod.create_pretrained_server(
        model_source="openbmb/VoxCPM2",
        lora_config="keep-lora",
        devices=[0],
    )
    assert captured["enforce_eager"] is False
    engine_mod.create_pretrained_server(
        model_source="openbmb/VoxCPM2",
        lora_config="keep-lora",
        devices=[0],
        enforce_eager=True,
    )
    assert captured["enforce_eager"] is True


def test_load_base_weights_keeps_lora_config_with_eager(tmp_path: Path, monkeypatch: Any) -> None:
    captured: dict[str, Any] = {}
    lora_seen: list[Any] = []

    class _FakeLoRAConfig:
        def __init__(self, **kwargs: Any) -> None:
            self.kwargs = kwargs
            lora_seen.append(kwargs)

    config_mod = types.ModuleType("nanovllm_voxcpm.models.voxcpm2.config")
    config_mod.LoRAConfig = _FakeLoRAConfig  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "nanovllm_voxcpm", types.ModuleType("nanovllm_voxcpm"))
    monkeypatch.setitem(sys.modules, "nanovllm_voxcpm.models", types.ModuleType("nanovllm_voxcpm.models"))
    monkeypatch.setitem(
        sys.modules,
        "nanovllm_voxcpm.models.voxcpm2",
        types.ModuleType("nanovllm_voxcpm.models.voxcpm2"),
    )
    monkeypatch.setitem(sys.modules, "nanovllm_voxcpm.models.voxcpm2.config", config_mod)

    def _create_pretrained_server(**kwargs: Any) -> _ContractNanoServer:
        captured.update(kwargs)
        return _ContractNanoServer()

    monkeypatch.setattr(engine_mod, "create_pretrained_server", _create_pretrained_server)
    monkeypatch.delenv("VOXCPM_ENFORCE_EAGER", raising=False)
    (tmp_path / "config.json").write_text("{}", encoding="utf-8")
    engine = engine_mod.NanoVllmVoxCPMEngine()
    engine.load_base_weights(tmp_path)
    assert captured["lora_config"].kwargs["enable_lm"] is True
    assert captured["lora_config"].kwargs["enable_dit"] is True
    assert lora_seen[0]["max_lora_rank"] == 32
