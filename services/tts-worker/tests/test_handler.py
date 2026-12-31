"""Unit tests for RunPod Serverless VoxCPM handler R2 caching, batch handling, HMAC (T6.1)."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
from typing import Any, Self

import handler as worker_handler
from app.routers.webhooks import verify_runpod_hmac
from botocore.exceptions import ClientError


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


def test_missing_lora_falls_back_to_voice_design(tmp_path: Path, monkeypatch: Any) -> None:
    s3 = _FakeR2S3({})
    monkeypatch.setattr(worker_handler, "DEFAULT_CACHE_DIR", tmp_path / "r2_cache")
    engine = worker_handler.MockNanoVllmEngine()
    worker_handler.set_engine(engine)
    job = {
        "job_id": "job-design",
        "lines": [
            {
                "line_id": "l0",
                "text": "A raspy tavern keeper spoke.",
                "lang": "en",
                "voice_id": "design-1",
                "style_prompt": "(elderly, raspy, slow cadence)",
                "mode": "voice_design",
                "voice_design_prompt": "(an elderly, raspy tavern keeper, slow cadence)",
            }
        ],
    }
    result = worker_handler.process_lines(job, s3_client=s3)
    assert result["status"] == "succeeded"
    assert len(result["results"]) == 1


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
