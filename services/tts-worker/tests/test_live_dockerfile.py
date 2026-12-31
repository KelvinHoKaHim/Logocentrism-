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
    assert ":voxcpm" not in workflow
    voxcpm_workflow = (
        WORKER_DIR.parents[1] / ".github" / "workflows" / "tts-worker-voxcpm-ghcr.yml"
    ).read_text(encoding="utf-8")
    assert "file: services/tts-worker/Dockerfile.voxcpm" in voxcpm_workflow
    assert "IMAGE_NAME}:voxcpm" in voxcpm_workflow or ":voxcpm" in voxcpm_workflow
    assert "latest_tag" not in voxcpm_workflow
    assert "${IMAGE_NAME}:latest" not in voxcpm_workflow

    assert "GPT-SoVITS" in handler
    assert "cut_method" in handler or "gptsovits" in handler.lower()
    assert "MockNanoVllmEngine" not in handler
    assert "Nano-vLLM-VoxCPM" not in handler


def test_voxcpm_handler_lives_outside_live_image_copy() -> None:
    voxcpm_handler = (WORKER_DIR / "voxcpm" / "handler.py").read_text(encoding="utf-8")
    dockerfile_voxcpm = (WORKER_DIR / "Dockerfile.voxcpm").read_text(encoding="utf-8")
    script = (WORKER_DIR / "build_and_push_voxcpm.sh").read_text(encoding="utf-8")
    assert "MockNanoVllmEngine" in voxcpm_handler
    assert "VOXCPM_FORCE_MOCK" in voxcpm_handler
    assert "NanoVllmVoxCPMEngine" in voxcpm_handler
    assert "runpod.serverless.start" in voxcpm_handler
    assert "start_serverless" in voxcpm_handler
    assert "COPY voxcpm/handler.py /app/handler.py" in dockerfile_voxcpm
    assert "COPY voxcpm/train_voxcpm_lora.py /app/train_voxcpm_lora.py" in dockerfile_voxcpm
    assert "requirements-voxcpm.txt" in dockerfile_voxcpm
    assert "nano-vllm-voxcpm" in dockerfile_voxcpm or "nano-vllm-voxcpm" in (
        WORKER_DIR / "requirements-voxcpm.txt"
    ).read_text(encoding="utf-8")
    assert 'DOWNLOAD_VOXCPM_WEIGHTS="false"' in dockerfile_voxcpm
    assert "download_voxcpm_weights.py" in dockerfile_voxcpm
    assert "openbmb/VoxCPM2" in dockerfile_voxcpm
    assert "OpenBMB/VoxCPM" in dockerfile_voxcpm
    assert "VOXCPM_ENFORCE_EAGER=1" in dockerfile_voxcpm
    voxcpm_reqs = (WORKER_DIR / "requirements-voxcpm.txt").read_text(encoding="utf-8")
    assert "nano-vllm-voxcpm>=2.0.3" in voxcpm_reqs
    default_tag = script.split('IMAGE_TAG="${IMAGE_TAG:-')[1].split('}"')[0]
    assert default_tag.endswith(":voxcpm")
    assert not default_tag.endswith(":latest")
    assert "Dockerfile.voxcpm" in script
    assert "PUSH_IMAGE:-false" in script
