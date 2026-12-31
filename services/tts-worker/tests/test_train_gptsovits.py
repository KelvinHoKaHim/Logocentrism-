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


def test_gptsovits_trainer_runs_all_six_stages(tmp_path: Path) -> None:
    import numpy as np
    import soundfile as sf

    from train_gptsovits import GPTSoVITSTrainer

    repo_dir = tmp_path / "gptsovits"
    configs_dir = repo_dir / "GPT_SoVITS" / "configs"
    configs_dir.mkdir(parents=True, exist_ok=True)
    (configs_dir / "s2v2Pro.json").write_text(
        json.dumps({"train": {}, "model": {}, "data": {}}),
        encoding="utf-8",
    )
    (configs_dir / "s1longer-v2.yaml").write_text(
        "train:\n  batch_size: 4\n  epochs: 5\n",
        encoding="utf-8",
    )

    work_dir = tmp_path / "work"
    raw_dir = work_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    wav_path = raw_dir / "0000_sample.wav"
    sr = 24000
    sf.write(str(wav_path), np.zeros(sr * 2, dtype=np.float32), sr, format="WAV", subtype="PCM_16")
    (raw_dir / "0000_sample.txt").write_text("測試粵語錄音。", encoding="utf-8")

    invoked: list[tuple[list[str], dict[str, str]]] = []

    def _fake_runner(cmd: list[str], *, cwd: str, env: dict[str, str], check: bool) -> None:
        assert cwd == str(repo_dir)
        assert check is True
        invoked.append((cmd, dict(env)))
        script = " ".join(cmd)
        if "1-get-text.py" in script:
            part = Path(env["opt_dir"]) / "2-name2text-0.txt"
            part.write_text("sample_000.wav\tp\tw\tref\n", encoding="utf-8")
        elif "3-get-semantic.py" in script:
            part = Path(env["opt_dir"]) / "6-name2semantic-0.tsv"
            part.write_text("sample_000.wav\t1 2 3\n", encoding="utf-8")
        elif "s2_train.py" in script:
            cfg_path = Path(cmd[cmd.index("--config") + 1])
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            assert cfg["model"]["version"] == "v2Pro"
            out_dir = Path(cfg["save_weight_dir"])
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "voice_e8.pth").write_bytes(b"sovits-bin")
        elif "s1_train.py" in script:
            import yaml

            cfg_path = Path(cmd[cmd.index("--config_file") + 1])
            cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
            assert env["hz"] == "25hz"
            sem_text = Path(cfg["train_semantic_path"]).read_text(encoding="utf-8")
            assert sem_text.startswith("item_name\tsemantic_audio\n")
            out_dir = Path(cfg["train"]["half_weights_save_dir"])
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "voice_e15.ckpt").write_bytes(b"gpt-bin")

    trainer = GPTSoVITSTrainer(repo_dir=repo_dir, lang="yue", runner=_fake_runner)
    gpt_ckpt, sovits_pth = trainer.train("00000000-0000-4000-8000-000000000909", [wav_path], work_dir)
    assert gpt_ckpt.read_bytes() == b"gpt-bin"
    assert sovits_pth.read_bytes() == b"sovits-bin"

    cmd_strings = [" ".join(cmd) for cmd, _ in invoked]
    assert len(cmd_strings) == 6
    assert "1-get-text.py" in cmd_strings[0]
    assert "2-get-hubert-wav32k.py" in cmd_strings[1]
    assert "2-get-sv.py" in cmd_strings[2]
    assert "3-get-semantic.py" in cmd_strings[3]
    assert "s2_train.py --config" in cmd_strings[4]
    assert "s1_train.py --config_file" in cmd_strings[5]


def test_download_weights_generates_config_and_verifies(tmp_path: Path) -> None:
    import zipfile

    import download_weights

    repo_dir = tmp_path / "repo"
    fetched_urls: list[str] = []

    def _fake_downloader(url: str, dest: Path) -> Path:
        fetched_urls.append(url)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if url.endswith("G2PWModel.zip"):
            with zipfile.ZipFile(dest, "w") as zf:
                zf.writestr("G2PWModel/model.onnx", b"onnx-bytes")
        else:
            dest.write_bytes(b"weights-bytes")
        return dest

    summary = download_weights.download_weights(
        repo_dir,
        skip_nltk_openjtalk=True,
        downloader=_fake_downloader,
    )
    # lj1995 files + G2PW zip + fast-langdetect lid.176.bin
    assert len(fetched_urls) == len(download_weights.LJ1995_REQUIRED_FILES) + 2
    assert any(url.endswith("lid.176.bin") for url in fetched_urls)
    cfg_path = Path(summary["config_path"])
    cfg_text = cfg_path.read_text(encoding="utf-8")
    assert "version: v2Pro" in cfg_text
    assert "device: cuda" in cfg_text
    assert "is_half: true" in cfg_text
    langdetect_model = (
        repo_dir / "GPT_SoVITS" / "pretrained_models" / "fast_langdetect" / "lid.176.bin"
    )
    assert langdetect_model.is_file() and langdetect_model.stat().st_size > 0

    verified = download_weights.verify_weights(repo_dir)
    assert len(verified) == len(download_weights.LJ1995_REQUIRED_FILES) + 2

    # Deleting a required file causes verify_weights to fail explicitly.
    (repo_dir / "GPT_SoVITS" / "pretrained_models" / "s1v3.ckpt").unlink()
    try:
        download_weights.verify_weights(repo_dir)
        raise AssertionError("Expected FileNotFoundError when s1v3.ckpt is missing")
    except FileNotFoundError as exc:
        assert "s1v3.ckpt" in str(exc)

    langdetect_model.unlink()
    try:
        download_weights.verify_weights(repo_dir)
        raise AssertionError("Expected FileNotFoundError when lid.176.bin is missing")
    except FileNotFoundError as exc:
        assert "lid.176.bin" in str(exc)


def test_worker_requirements_include_resampy() -> None:
    requirements = Path(__file__).resolve().parents[1] / "requirements.txt"
    text = requirements.read_text(encoding="utf-8")
    assert "resampy" in text
