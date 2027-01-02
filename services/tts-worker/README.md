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

## Dedicated LoRA training Serverless endpoint

Keep synthesis and training on separate Serverless endpoints that share the `:voxcpm` image:

1. Synthesis endpoint: default image CMD (`python3 -u /app/handler.py`), `VOXCPM_WORKER_ROLE=infer` or unset. This worker only synthesizes lines.
2. Training endpoint: same image, set `VOXCPM_WORKER_ROLE=train`, `MAX_JOBS=1`, and an execution timeout of at least 1800 seconds. Copy the same R2 and `RUNPOD_WEBHOOK_SECRET` env vars used by synthesis. This worker only runs `train_lora` jobs, uploads `adapter.safetensors` to R2, and posts `/v1/webhooks/runpod`.
3. API: set `RUNPOD_VOXCPM_TRAINING_ENDPOINT_ID` to the training endpoint id. Leave `RUNPOD_LORA_TRAINING_BACKEND=serverless`. Retrain then queues `POST https://api.runpod.ai/v2/<training-endpoint>/run` with `task=train_lora`. The job stays `training` until the webhook marks the voice `ready` or `failed`.

If `RUNPOD_VOXCPM_TRAINING_ENDPOINT_ID` is empty, retrain fails with HTTP 503. Set `RUNPOD_LORA_TRAINING_BACKEND=ondemand` only when you intentionally want the older GPU-pod launcher. Do not point training at `RUNPOD_VOXCPM_ENDPOINT_ID` or the GPT-SoVITS endpoint `3fd26rycjix397`.
