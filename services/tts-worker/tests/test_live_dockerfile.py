"""Guard the published GPT-SoVITS image entrypoint (GHCR :latest)."""

from __future__ import annotations

from pathlib import Path

WORKER_DIR = Path(__file__).resolve().parents[1]


def test_live_dockerfile_starts_gptsovits_handler_not_voxcpm() -> None:
    dockerfile = (WORKER_DIR / "Dockerfile").read_text(encoding="utf-8")
    handler = (WORKER_DIR / "handler.py").read_text(encoding="utf-8")
    workflow = (
        WORKER_DIR.parents[1] / ".github" / "workflows" / "tts-worker-ghcr.yml"
    ).read_text(encoding="utf-8")

    assert 'CMD ["python3", "-u", "/app/handler.py"]' in dockerfile
    assert "COPY download_weights.py entrypoint.sh handler.py train_gptsovits.py /app/" in dockerfile
    assert "train_voxcpm_lora.py" not in dockerfile
    assert "voxcpm/handler.py" not in dockerfile
    assert "Dockerfile.voxcpm" not in workflow
    assert "file: services/tts-worker/Dockerfile" in workflow

    assert "GPT-SoVITS" in handler
    assert "cut_method" in handler or "gptsovits" in handler.lower()
    assert "MockNanoVllmEngine" not in handler
    assert "Nano-vLLM-VoxCPM" not in handler


def test_voxcpm_handler_lives_outside_live_image_copy() -> None:
    voxcpm_handler = (WORKER_DIR / "voxcpm" / "handler.py").read_text(encoding="utf-8")
    dockerfile_voxcpm = (WORKER_DIR / "Dockerfile.voxcpm").read_text(encoding="utf-8")
    assert "MockNanoVllmEngine" in voxcpm_handler
    assert "COPY voxcpm/handler.py /app/handler.py" in dockerfile_voxcpm
