"""Dedicated serverless LoRA training handler tests."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

from voxcpm import handler as worker_handler


class _FakeS3:
    def __init__(self, initial_objects: dict[str, bytes]) -> None:
        self.objects = dict(initial_objects)
        self.uploaded_keys: list[str] = []

    def list_objects_v2(self, Bucket: str, Prefix: str) -> dict[str, Any]:
        del Bucket
        return {"Contents": [{"Key": key} for key in self.objects if key.startswith(Prefix)]}

    def get_object(self, Bucket: str, Key: str) -> dict[str, Any]:
        del Bucket
        return {"Body": io.BytesIO(self.objects[Key])}

    def put_object(self, Bucket: str, Key: str, Body: bytes, ContentType: str) -> None:
        del Bucket, ContentType
        self.objects[Key] = Body
        self.uploaded_keys.append(Key)


class _MockTrainer:
    def train(
        self,
        voice_id: str,
        wav_paths: list[Path],
        work_dir: Path,
        *,
        lora_rank: int,
        transcripts: dict[str, str],
    ) -> Path:
        del wav_paths, transcripts
        adapter = work_dir / "adapter.safetensors"
        adapter.write_bytes(b"real-lora-weights-" + voice_id.encode() + b"-" * 64)
        (work_dir / "lora_config.json").write_text(
            json.dumps({"r": lora_rank, "base_model": "openbmb/VoxCPM2"}),
            encoding="utf-8",
        )
        return adapter


def _dataset(voice_id: str) -> dict[str, bytes]:
    prefix = f"voices/{voice_id}/dataset/"
    objects: dict[str, bytes] = {}
    for idx in range(5):
        objects[f"{prefix}{idx:03d}.wav"] = b"RIFF"
        objects[f"{prefix}{idx:03d}.txt"] = f"Clip {idx} transcript.".encode()
    return objects


def test_training_role_runs_lora_job_without_loading_inference_engine(
    monkeypatch: Any,
) -> None:
    voice_id = "00000000-0000-4000-8000-000000000911"
    job_id = "00000000-0000-4000-8000-000000000912"
    monkeypatch.setenv("VOXCPM_WORKER_ROLE", "train")
    engine = worker_handler.MockNanoVllmEngine()
    worker_handler.set_engine(engine)
    s3 = _FakeS3(_dataset(voice_id))
    original = worker_handler.process_training_job

    def _process(job: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        del kwargs
        return original(
            job,
            s3_client=s3,
            trainer=_MockTrainer(),
        )

    monkeypatch.setattr(worker_handler, "process_training_job", _process)
    result = worker_handler.handler(
        {
            "input": {
                "task": "train_lora",
                "job_id": job_id,
                "voice_id": voice_id,
                "dataset_prefix": f"voices/{voice_id}/dataset/",
                "out_lora": f"voices/{voice_id}/lora/v1/adapter.safetensors",
                "lora_rank": 32,
                "lora_version": 1,
            }
        }
    )
    assert result["status"] == "succeeded"
    assert result["lora_r2_key"] == f"voices/{voice_id}/lora/v1/adapter.safetensors"
    assert f"voices/{voice_id}/lora/v1/adapter.safetensors" in s3.uploaded_keys
    assert engine.base_loads == 0
    assert worker_handler._BASE_STATE.loaded is False


def test_process_training_job_uploads_adapter() -> None:
    voice_id = "00000000-0000-4000-8000-000000000913"
    job_id = "00000000-0000-4000-8000-000000000914"
    s3 = _FakeS3(_dataset(voice_id))
    result = worker_handler.process_training_job(
        {
            "task": "train_lora",
            "job_id": job_id,
            "voice_id": voice_id,
            "dataset_prefix": f"voices/{voice_id}/dataset/",
            "out_lora": f"voices/{voice_id}/lora/v2/adapter.safetensors",
            "lora_rank": 32,
            "lora_version": 2,
        },
        s3_client=s3,
        trainer=_MockTrainer(),
    )
    assert result["status"] == "succeeded"
    assert result["lora_version"] == 2
    assert s3.objects[result["lora_r2_key"]].startswith(b"real-lora-weights-")


def test_infer_role_rejects_training_jobs(monkeypatch: Any) -> None:
    monkeypatch.delenv("VOXCPM_WORKER_ROLE", raising=False)
    engine = worker_handler.MockNanoVllmEngine()
    worker_handler.set_engine(engine)
    result = worker_handler.handler(
        {
            "input": {
                "task": "train_lora",
                "job_id": "job-1",
                "voice_id": "voice-1",
            }
        }
    )
    assert result["status"] == "failed"
    assert "RUNPOD_VOXCPM_TRAINING_ENDPOINT_ID" in result["error"]
    assert engine.base_loads == 0


def test_train_role_rejects_synthesis_jobs(monkeypatch: Any) -> None:
    monkeypatch.setenv("VOXCPM_WORKER_ROLE", "train")
    engine = worker_handler.MockNanoVllmEngine()
    worker_handler.set_engine(engine)
    result = worker_handler.handler(
        {
            "input": {
                "job_id": "job-synth",
                "lines": [{"line_id": "l0", "text": "Hello.", "voice_id": "v1"}],
            }
        }
    )
    assert result["status"] == "failed"
    assert "LoRA training" in result["error"]
    assert engine.base_loads == 0
