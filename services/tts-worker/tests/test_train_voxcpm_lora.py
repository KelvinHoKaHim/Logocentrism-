"""Unit tests for VoxCPM LoRA training script command wiring and real trainer job."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import httpx
from app.services.tts.runpod_voxcpm import build_training_pod_command
from voxcpm.train_voxcpm_lora import (
    FasterWhisperTranscriber,
    VoxCPMLoRATrainer,
    build_train_manifest,
    fill_missing_transcripts,
    run_training_job,
    write_lora_train_yaml,
)


class _FakeS3:
    def __init__(self, initial_objects: dict[str, bytes]) -> None:
        self.objects = dict(initial_objects)
        self.uploaded_keys: list[str] = []

    def list_objects_v2(self, Bucket: str, Prefix: str) -> dict[str, Any]:
        del Bucket
        return {
            "Contents": [{"Key": key} for key in self.objects if key.startswith(Prefix)]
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
        self.lora_rank: int | None = None

    def train(
        self,
        voice_id: str,
        wav_paths: list[Path],
        work_dir: Path,
        *,
        lora_rank: int,
        transcripts: dict[str, str],
    ) -> Path:
        del transcripts
        self.received_wavs = [p.name for p in wav_paths]
        self.lora_rank = lora_rank
        if self.should_fail:
            raise RuntimeError("CUDA OOM simulated")
        adapter = work_dir / "adapter.safetensors"
        adapter.write_bytes(b"real-lora-weights-" + voice_id.encode() + b"-" * 64)
        (work_dir / "lora_config.json").write_text(
            json.dumps({"r": lora_rank, "base_model": "openbmb/VoxCPM2"}),
            encoding="utf-8",
        )
        return adapter


def test_training_command_uploads_adapter_and_terminates_pod() -> None:
    cmd = build_training_pod_command(
        voice_id="00000000-0000-4000-8000-000000000199",
        job_id="job-1",
        webhook_url="https://api.example.com/v1/webhooks/runpod",
        lora_version=1,
    )
    assert "train_voxcpm_lora.py" in cmd
    assert "adapter.safetensors" in cmd
    assert "--lora-rank 32" in cmd
    assert "--lora-version 1" in cmd
    assert "runpodctl remove pod" in cmd
    assert ":latest" not in cmd


def test_run_training_job_uploads_adapter_and_signs_webhook() -> None:
    voice_id = "00000000-0000-4000-8000-000000000901"
    job_id = "00000000-0000-4000-8000-000000000902"
    secret = "train-hmac-secret"
    prefix = f"voices/{voice_id}/dataset/"
    out_key = f"voices/{voice_id}/lora/v1/adapter.safetensors"
    s3 = _FakeS3(
        {
            f"{prefix}000.wav": b"RIFFfake0",
            f"{prefix}001.wav": b"RIFFfake1",
            f"{prefix}002.wav": b"RIFFfake2",
            f"{prefix}003.wav": b"RIFFfake3",
            f"{prefix}004.wav": b"RIFFfake4",
            f"{prefix}000.txt": b"First clip transcript.",
            f"{prefix}001.txt": b"Second clip transcript.",
            f"{prefix}002.txt": b"Third clip transcript.",
            f"{prefix}003.txt": b"Fourth clip transcript.",
            f"{prefix}004.txt": b"Fifth clip transcript.",
        }
    )
    trainer = _MockTrainer()
    posts: list[httpx.Request] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        posts.append(request)
        return httpx.Response(200, json={"ok": True})

    with httpx.Client(transport=httpx.MockTransport(_handler)) as client:
        result = run_training_job(
            voice_id=voice_id,
            dataset_prefix=prefix,
            out_lora_key=out_key,
            job_id=job_id,
            webhook_url="https://api.example.com/v1/webhooks/runpod",
            lora_rank=32,
            lora_version=1,
            bucket_name="audiobook-studio",
            s3_client=s3,
            trainer=trainer,
            webhook_secret=secret,
            http_client=client,
        )

    assert result["status"] == "succeeded"
    assert result["lora_r2_key"] == out_key
    assert trainer.lora_rank == 32
    assert len(trainer.received_wavs) == 5
    assert out_key in s3.uploaded_keys
    adapter = s3.objects[out_key]
    assert adapter.startswith(b"real-lora-weights-")
    assert b"voxcpm2-lora r=" not in adapter
    assert f"voices/{voice_id}/lora/v1/lora_config.json" in s3.uploaded_keys
    assert posts, "expected signed webhook"


def test_run_training_job_does_not_upload_placeholder_on_failure() -> None:
    voice_id = "00000000-0000-4000-8000-000000000903"
    prefix = f"voices/{voice_id}/dataset/"
    out_key = f"voices/{voice_id}/lora/v1/adapter.safetensors"
    s3 = _FakeS3({f"{prefix}000.wav": b"RIFF", f"{prefix}000.txt": b"hello"})
    result = run_training_job(
        voice_id=voice_id,
        dataset_prefix=prefix,
        out_lora_key=out_key,
        job_id="job-fail",
        webhook_url="",
        lora_rank=32,
        lora_version=1,
        bucket_name="audiobook-studio",
        s3_client=s3,
        trainer=_MockTrainer(should_fail=True),
    )
    assert result["status"] == "failed"
    assert out_key not in s3.uploaded_keys


class _AsrTranscriber:
    def transcribe(self, wav_path: Path) -> str:
        return f"asr-{wav_path.stem}"


def test_run_training_job_transcribes_wav_only_dataset() -> None:
    voice_id = "00000000-0000-4000-8000-000000000904"
    prefix = f"voices/{voice_id}/dataset/"
    out_key = f"voices/{voice_id}/lora/v1/adapter.safetensors"
    s3 = _FakeS3({f"{prefix}{idx:03d}.wav": b"RIFF" for idx in range(5)})
    trainer = _MockTrainer()
    result = run_training_job(
        voice_id=voice_id,
        dataset_prefix=prefix,
        out_lora_key=out_key,
        job_id="job-asr",
        webhook_url="",
        lora_rank=32,
        lora_version=1,
        bucket_name="audiobook-studio",
        s3_client=s3,
        trainer=trainer,
        transcriber=_AsrTranscriber(),
    )
    assert result["status"] == "succeeded"
    assert out_key in s3.uploaded_keys
    assert len(trainer.received_wavs) == 5


def test_fill_missing_transcripts_writes_sidecars(tmp_path: Path) -> None:
    wavs = []
    for idx in range(2):
        path = tmp_path / f"{idx:03d}.wav"
        path.write_bytes(b"RIFF")
        wavs.append(path)
    filled = fill_missing_transcripts(wavs, {}, _AsrTranscriber())
    assert filled["000.wav"] == "asr-000"
    assert (tmp_path / "000.txt").read_text(encoding="utf-8") == "asr-000"


def test_faster_whisper_transcriber_errors_without_runtime(tmp_path: Path, monkeypatch: Any) -> None:
    import builtins

    wav = tmp_path / "000.wav"
    wav.write_bytes(b"RIFF")
    real_import = builtins.__import__

    def _blocked(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "faster_whisper":
            raise ImportError("blocked")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _blocked)
    try:
        FasterWhisperTranscriber().transcribe(wav)
    except RuntimeError as exc:
        assert "faster-whisper" in str(exc)
    else:
        raise AssertionError("expected missing faster-whisper error")


def test_build_train_manifest_requires_transcripts(tmp_path: Path) -> None:
    wav = tmp_path / "000.wav"
    wav.write_bytes(b"RIFF")
    try:
        build_train_manifest([wav], {}, tmp_path / "train.jsonl")
    except RuntimeError as exc:
        assert "transcript" in str(exc).lower()
    else:
        raise AssertionError("expected missing-transcript error")


def test_voxcpm_trainer_requires_openbmb_script(tmp_path: Path) -> None:
    trainer = VoxCPMLoRATrainer(repo_dir=tmp_path / "missing-repo")
    wav = tmp_path / "000.wav"
    wav.write_bytes(b"RIFF")
    try:
        trainer.train(
            "voice",
            [wav] * 5,
            tmp_path,
            lora_rank=32,
            transcripts={wav.name: "hello"},
        )
    except RuntimeError as exc:
        assert "train_voxcpm_finetune.py" in str(exc)
    else:
        raise AssertionError("expected missing trainer script error")


def test_write_lora_train_yaml_uses_rank_32(tmp_path: Path) -> None:
    dest = tmp_path / "cfg.yaml"
    write_lora_train_yaml(
        dest=dest,
        pretrained_path="/opt/voxcpm2/weights",
        train_manifest=tmp_path / "train.jsonl",
        save_path=tmp_path / "ckpt",
        lora_rank=32,
        max_steps=1000,
    )
    text = dest.read_text(encoding="utf-8")
    assert "r: 32" in text
    assert "openbmb/VoxCPM2" in text
