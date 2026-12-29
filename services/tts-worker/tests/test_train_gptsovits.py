"""Unit tests for stateless RunPod fine-tuning script train_gptsovits.py."""

from __future__ import annotations

import hashlib
import hmac
import io
import json
from pathlib import Path
from typing import Any

import httpx
from train_gptsovits import run_training_job


class _FakeS3:
    def __init__(self, initial_objects: dict[str, bytes]) -> None:
        self.objects = dict(initial_objects)
        self.uploaded_keys: list[str] = []

    def list_objects_v2(self, Bucket: str, Prefix: str) -> dict[str, Any]:
        del Bucket
        return {
            "Contents": [
                {"Key": key}
                for key in self.objects
                if key.startswith(Prefix)
            ]
        }

    def get_object(self, Bucket: str, Key: str) -> dict[str, Any]:
        del Bucket
        return {"Body": io.BytesIO(self.objects[Key])}

    def put_object(self, Bucket: str, Key: str, Body: bytes, ContentType: str) -> None:
        del Bucket, ContentType
        self.objects[Key] = Body
        self.uploaded_keys.append(Key)


class _MockTrainer:
    def __init__(self, *, should_fail: bool = False) -> None:
        self.should_fail = should_fail
        self.received_wavs: list[str] = []

    def train(
        self,
        voice_id: str,
        raw_wav_paths: list[Path],
        work_dir: Path,
    ) -> tuple[Path, Path]:
        self.received_wavs = [p.name for p in raw_wav_paths]
        if self.should_fail:
            raise RuntimeError("CUDA OOM simulated")
        out_dir = work_dir / "out"
        out_dir.mkdir(parents=True, exist_ok=True)
        gpt = out_dir / f"{voice_id}.ckpt"
        sovits = out_dir / f"{voice_id}.pth"
        gpt.write_bytes(b"fake-gpt-weights")
        sovits.write_bytes(b"fake-sovits-weights")
        return gpt, sovits


def test_run_training_job_uploads_weights_and_signs_webhook() -> None:
    voice_id = "00000000-0000-4000-8000-000000000901"
    job_id = "00000000-0000-4000-8000-000000000902"
    secret = "train-hmac-secret"
    raw_prefix = f"voices/{voice_id}/raw/"
    out_gpt = f"voices/{voice_id}/weights/gpt.ckpt"
    out_sovits = f"voices/{voice_id}/weights/sovits.pth"

    s3 = _FakeS3(
        {
            f"{raw_prefix}clip1.wav": b"RIFFfake1",
            f"{raw_prefix}clip2.wav": b"RIFFfake2",
            f"{raw_prefix}notes.txt": b"ignore-me",
        }
    )
    trainer = _MockTrainer()
    captured: list[tuple[bytes, str]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        captured.append((request.content, request.headers.get("X-RunPod-Signature", "")))
        return httpx.Response(200, json={"accepted": True})

    with httpx.Client(transport=httpx.MockTransport(_handler)) as client:
        result = run_training_job(
            voice_id=voice_id,
            raw_prefix=raw_prefix,
            out_gpt_key=out_gpt,
            out_sovits_key=out_sovits,
            job_id=job_id,
            webhook_url="https://api.example.com/v1/webhooks/runpod",
            bucket_name="audiobook-studio",
            s3_client=s3,
            trainer=trainer,
            webhook_secret=secret,
            http_client=client,
        )

    assert result["status"] == "succeeded"
    assert len(trainer.received_wavs) == 2
    assert set(s3.uploaded_keys) == {out_gpt, out_sovits}
    assert s3.objects[out_gpt] == b"fake-gpt-weights"
    assert s3.objects[out_sovits] == b"fake-sovits-weights"

    assert len(captured) == 1
    body, sig = captured[0]
    expected_sig = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    assert sig == expected_sig
    decoded = json.loads(body.decode("utf-8"))
    assert decoded["job_id"] == job_id
    assert decoded["gpt_ckpt_r2_key"] == out_gpt
    assert decoded["sovits_pth_r2_key"] == out_sovits


def test_run_training_job_posts_signed_failure_webhook() -> None:
    voice_id = "00000000-0000-4000-8000-000000000903"
    job_id = "00000000-0000-4000-8000-000000000904"
    secret = "train-hmac-secret"
    s3 = _FakeS3({f"voices/{voice_id}/raw/clip1.wav": b"RIFFfake"})
    trainer = _MockTrainer(should_fail=True)
    captured: list[tuple[bytes, str]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        captured.append((request.content, request.headers.get("X-RunPod-Signature", "")))
        return httpx.Response(200, json={"accepted": True})

    with httpx.Client(transport=httpx.MockTransport(_handler)) as client:
        result = run_training_job(
            voice_id=voice_id,
            raw_prefix=f"voices/{voice_id}/raw/",
            out_gpt_key=f"voices/{voice_id}/weights/gpt.ckpt",
            out_sovits_key=f"voices/{voice_id}/weights/sovits.pth",
            job_id=job_id,
            webhook_url="https://api.example.com/v1/webhooks/runpod",
            bucket_name="audiobook-studio",
            s3_client=s3,
            trainer=trainer,
            webhook_secret=secret,
            http_client=client,
        )

    assert result["status"] == "failed"
    assert "CUDA OOM simulated" in result["error"]
    assert s3.uploaded_keys == []
    assert len(captured) == 1
    body, sig = captured[0]
    expected_sig = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    assert sig == expected_sig
    assert json.loads(body.decode("utf-8"))["status"] == "failed"
