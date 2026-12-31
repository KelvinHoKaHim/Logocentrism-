# TTS Worker

## Live image (`Dockerfile`) — GPT-SoVITS v2Pro

`.github/workflows/tts-worker-ghcr.yml` builds `services/tts-worker/Dockerfile` and pushes `ghcr.io/kelvinhokahim/logocentrism-tts-worker:latest`. That image's entrypoint is the GPT-SoVITS `handler.py` (plus `train_gptsovits.py`). It does **not** copy `voxcpm/`.

## Unpublished VoxCPM image (`Dockerfile.voxcpm`)

VoxCPM sources live under `voxcpm/` (`handler.py`, `train_voxcpm_lora.py`). Build with `Dockerfile.voxcpm` only after Nano-vLLM-VoxCPM and base weights are pinned. Do not point the live `TTS_PROVIDER=runpod` endpoint at that image; use `TTS_PROVIDER=runpod_voxcpm` and a new endpoint (T6.4).
