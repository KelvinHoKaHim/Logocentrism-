"""Unit tests for RunPod Serverless handler R2 caching, batch handling, and HMAC webhook (T6.1)."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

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


class _MockEngine:
    def __init__(self) -> None:
        self.base_loads = 0
        self.weight_switches: list[tuple[str | None, str | None]] = []
        self.calls: list[dict[str, Any]] = []

    def load_base_weights(self, base_dir: Path) -> None:
        del base_dir
        self.base_loads += 1

    def set_voice_weights(self, gpt_ckpt_path: Path | None, sovits_pth_path: Path | None) -> None:
        self.weight_switches.append(
            (
                gpt_ckpt_path.name if gpt_ckpt_path else None,
                sovits_pth_path.name if sovits_pth_path else None,
            )
        )

    def synthesize_single_line(
        self,
        *,
        text: str,
        lang: str,
        ref_wav_path: Path,
        ref_text: str,
        ref_lang: str,
        speed_factor: float,
        cut_method: str = "cut0",
    ) -> bytes:
        assert cut_method == "cut0"
        assert ref_wav_path.is_file()
        self.calls.append(
            {
                "text": text,
                "lang": lang,
                "ref_text": ref_text,
                "ref_lang": ref_lang,
                "speed_factor": speed_factor,
            }
        )
        return f"WAV:{text}".encode()


def test_handler_caches_r2_weights_synthesizes_batch_and_signs_webhook(tmp_path: Path) -> None:
    gpt_key = "voices/v1/weights/gpt.ckpt"
    sovits_key = "voices/v1/weights/sovits.pth"
    emo_key = "voices/v1/emotions/tense.wav"
    s3 = _FakeR2S3(
        {
            gpt_key: b"ckpt-bytes",
            sovits_key: b"pth-bytes",
            emo_key: b"RIFF-EMO-WAV",
        }
    )
    cache = worker_handler.R2AssetCache(
        bucket_name="audiobook-studio",
        cache_dir=tmp_path / "r2_cache",
        s3_client=s3,
    )
    state = worker_handler.BaseWeightState(base_dir=tmp_path / "base")
    engine = _MockEngine()
    webhook_posts: list[dict[str, Any]] = []

    def _fake_post(url: str, *, content: bytes, headers: dict[str, str], timeout: float) -> None:
        del timeout
        webhook_posts.append({"url": url, "content": content, "headers": headers})

    secret = "runpod-hmac-test-secret"
    event = {
        "input": {
            "job_id": "job-123",
            "chapter_id": "ch-1",
            "webhook_url": "https://api.example.com/v1/webhooks/runpod",
            "lines": [
                {
                    "line_id": "l0",
                    "text": "Line zero.",
                    "lang": "yue",
                    "voice_id": "v1",
                    "emotion_slot": "tense",
                    "speed_factor": 0.95,
                    "emotion_r2_wav_key": emo_key,
                    "ref_text": "Ref",
                    "ref_lang": "yue",
                    "gpt_ckpt_r2_key": gpt_key,
                    "sovits_pth_r2_key": sovits_key,
                },
                {
                    "line_id": "l1",
                    "text": "Line one.",
                    "lang": "yue",
                    "voice_id": "v1",
                    "emotion_slot": "tense",
                    "speed_factor": 1.0,
                    "emotion_r2_wav_key": emo_key,
                    "ref_text": "Ref",
                    "ref_lang": "yue",
                    "gpt_ckpt_r2_key": gpt_key,
                    "sovits_pth_r2_key": sovits_key,
                },
            ],
        }
    }

    result = worker_handler.process_batch_request(
        event,
        state=state,
        engine=engine,
        r2_cache=cache,
        webhook_secret=secret,
        http_post=_fake_post,
    )

    # FlashBoot base weights loaded exactly once; re-running stays at 1
    assert engine.base_loads == 1
    # Weights and emotion clip downloaded only once across 2 lines
    assert cache.downloads == [gpt_key, sovits_key, emo_key]
    assert len(engine.weight_switches) == 1
    assert len(engine.calls) == 2
    assert result["status"] == "succeeded"
    assert len(result["results"]) == 2
    for item in result["results"]:
        assert item["cache_hit"] is False
        assert item["clip_r2_key"] == f"clips/{item['clip_hash']}.wav"
        assert item["clip_r2_key"] in s3.objects

    # Verify HMAC-signed webhook payload is accepted by FastAPI verifier
    assert len(webhook_posts) == 1
    post = webhook_posts[0]
    assert post["url"] == "https://api.example.com/v1/webhooks/runpod"
    assert verify_runpod_hmac(post["content"], post["headers"]["X-RunPod-Signature"], secret)
    assert json.loads(post["content"].decode("utf-8"))["job_id"] == "job-123"

    # Re-running the same batch hits R2 clip cache with zero additional synthesis
    second = worker_handler.process_batch_request(
        event,
        state=state,
        engine=engine,
        r2_cache=cache,
        webhook_secret=secret,
        http_post=_fake_post,
    )
    assert engine.base_loads == 1
    assert len(engine.calls) == 2
    assert all(item["cache_hit"] is True for item in second["results"])
