# TTS Worker (RunPod Serverless)

This directory holds **two** image definitions. Do not publish or deploy from this PR.

## Live image (`Dockerfile`) — GPT-SoVITS v2Pro

The currently published image (`ghcr.io/kelvinhokahim/logocentrism-tts-worker:latest`) is GPT-SoVITS v2Pro. `Dockerfile` still clones GPT-SoVITS, bakes v2Pro weights, and starts `api_v2.py` via `entrypoint.sh`.

`train_voxcpm_lora.py` is copied into that image so the v2 training launcher command exists on disk, but **there is no VoxCPM runtime in the live image**. Running LoRA training against `:latest` still needs a human-built VoxCPM image.

## VoxCPM image (`Dockerfile.voxcpm`) — not published

`Dockerfile.voxcpm` is the v2 worker definition: `handler.py` + `train_voxcpm_lora.py`, no GPT-SoVITS clone. `handler.py` tries to import Nano-vLLM-VoxCPM and falls back to `MockNanoVllmEngine` (returns `b"WAV:{text}"`) when the runtime is missing.

Still required outside this repo:

1. Pin and install the real **Nano-vLLM-VoxCPM** Python package.
2. Bake VoxCPM 2 base weights (`DOWNLOAD_VOXCPM_WEIGHTS=true` + `VOXCPM_WEIGHTS_URL`).
3. Human deploy (T6.4): build/push the VoxCPM image, create a new RunPod Serverless endpoint, set `TTS_PROVIDER=runpod_voxcpm`. Do **not** point the existing `TTS_PROVIDER=runpod` endpoint at VoxCPM.

## Inference fallback

If a LoRA adapter key is missing in R2, the handler clones from the reference WAV (`voices/{id}/emotions/*.wav` for starters) instead of failing.
