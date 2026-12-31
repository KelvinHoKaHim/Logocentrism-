# TTS Worker

## Live image (`Dockerfile`) — GPT-SoVITS v2Pro

`.github/workflows/tts-worker-ghcr.yml` builds `services/tts-worker/Dockerfile` and pushes `ghcr.io/kelvinhokahim/logocentrism-tts-worker:latest`. That image's entrypoint is the GPT-SoVITS `handler.py` (plus `train_gptsovits.py`). It does **not** copy `voxcpm/`.

## Unpublished VoxCPM image (`Dockerfile.voxcpm`)

VoxCPM sources live under `voxcpm/` (`handler.py`, `engine.py`, `train_voxcpm_lora.py`). The image installs **Nano-vLLM-VoxCPM** (`nano-vllm-voxcpm`) and clones **OpenBMB/VoxCPM** for LoRA training.

Weight bake stays **off** unless you pass both:

```bash
DOWNLOAD_VOXCPM_WEIGHTS=true \
VOXCPM_WEIGHTS_URL=https://example.com/voxcpm2-safetensors.tgz \
IMAGE_TAG=ghcr.io/kelvinhokahim/logocentrism-tts-worker:voxcpm \
PUSH_IMAGE=false \
  ./services/tts-worker/build_and_push_voxcpm.sh
```

The tarball must expand into `config.json` + `*.safetensors` + `audiovae.pth` under `/opt/voxcpm2/weights`. HuggingFace `openbmb/VoxCPM2` is also accepted at runtime via `VOXCPM_HF_MODEL` (not FlashBoot-friendly).

Do **not** point the live `TTS_PROVIDER=runpod` / `runpod_gptsovits` endpoint at this image. Use `TTS_PROVIDER=runpod_voxcpm`, `RUNPOD_VOXCPM_TRAINING_IMAGE=...:voxcpm`, and a new Serverless endpoint (T6.4). The build script refuses to tag `:latest`.
