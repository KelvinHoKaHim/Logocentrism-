"""Unit tests for the unpublished VoxCPM handler (not the live GHCR image)."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
from typing import Any, Self

from app.routers.webhooks import verify_runpod_hmac
from botocore.exceptions import ClientError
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
