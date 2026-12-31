# TTS Worker

## Live image (`Dockerfile`) — GPT-SoVITS v2Pro

`.github/workflows/tts-worker-ghcr.yml` builds `services/tts-worker/Dockerfile` and pushes `ghcr.io/kelvinhokahim/logocentrism-tts-worker:latest`. That image's entrypoint is the GPT-SoVITS `handler.py` (plus `train_gptsovits.py`). It does **not** copy `voxcpm/`.

## Unpublished VoxCPM image (`Dockerfile.voxcpm`)

VoxCPM sources live under `voxcpm/` (`handler.py`, `engine.py`, `train_voxcpm_lora.py`). The image installs **Nano-vLLM-VoxCPM** (`nano-vllm-voxcpm`) and clones **OpenBMB/VoxCPM** for LoRA training.

Weight bake stays **off** unless `DOWNLOAD_VOXCPM_WEIGHTS=true`. That flag downloads the public, ungated Hugging Face repo `openbmb/VoxCPM2` (includes `config.json`, `model.safetensors`, `audiovae.pth`, and tokenizer files). No private URL or secret is required. Optional `VOXCPM_WEIGHTS_URL` still accepts a tarball override.

```bash
DOWNLOAD_VOXCPM_WEIGHTS=true \
IMAGE_TAG=ghcr.io/kelvinhokahim/logocentrism-tts-worker:voxcpm \
PUSH_IMAGE=false \
  ./services/tts-worker/build_and_push_voxcpm.sh
```

`.github/workflows/tts-worker-voxcpm-ghcr.yml` builds `Dockerfile.voxcpm` and pushes **only** `:voxcpm` and `:voxcpm-sha-<short>`. It does not touch `:latest`. `flash-attn` compiles with `nvcc` inside the CUDA devel image (a GPU is not required to *compile*; a GPU is required to *run* the worker). If a GitHub-hosted runner cannot finish that compile, use a CUDA 12.4 host and the script above.

The VoxCPM worker defaults `VOXCPM_ENFORCE_EAGER=1` so `VoxCPM.from_pretrained` skips LoRA CUDA-graph capture (Triton `lora_shrink` cannot compile 1×K dots during capture; see a710128/nanovllm-voxcpm#63). LoRA adapters still register and generate in eager mode. Set `VOXCPM_ENFORCE_EAGER=0` only after an upstream graph/Triton fix.

Do **not** point the live `TTS_PROVIDER=runpod` / `runpod_gptsovits` endpoint at this image. Use `TTS_PROVIDER=runpod_voxcpm`, `RUNPOD_VOXCPM_ENDPOINT_ID=<new endpoint>`, `RUNPOD_VOXCPM_TRAINING_IMAGE=...:voxcpm`. `RUNPOD_TTS_ENDPOINT_ID` stays on GPT-SoVITS. The build script refuses to tag `:latest`.
