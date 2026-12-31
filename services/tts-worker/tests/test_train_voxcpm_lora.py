"""Unit tests for VoxCPM LoRA training script command wiring."""

from __future__ import annotations

from app.services.tts.runpod_voxcpm import build_training_pod_command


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
    assert "runpodctl remove pod" in cmd
