#!/usr/bin/env bash
set -euo pipefail

# Build and push the stateless GPT-SoVITS v2Pro RunPod Serverless CUDA image (T6.3).
# Prerequisites:
#   - Logged in to GHCR/DockerHub via `docker login ghcr.io` (or DockerHub)
#   - Optional: GPTSOVITS_PRETRAINED_URL pointing to a mirrored tar.gz of v2Pro base weights
#   - Optional: DOWNLOAD_PRETRAINED_WEIGHTS=false to skip baking HuggingFace weights

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IMAGE_TAG="${IMAGE_TAG:-ghcr.io/kelvinhokahim/logocentrism-tts-worker:latest}"
PRETRAINED_URL="${GPTSOVITS_PRETRAINED_URL:-}"
DOWNLOAD_WEIGHTS="${DOWNLOAD_PRETRAINED_WEIGHTS:-true}"
PUSH_IMAGE="${PUSH_IMAGE:-true}"

echo "Building ${IMAGE_TAG} (linux/amd64) from ${SCRIPT_DIR}/Dockerfile..."
docker build \
  --platform linux/amd64 \
  --build-arg "DOWNLOAD_PRETRAINED_WEIGHTS=${DOWNLOAD_WEIGHTS}" \
  --build-arg "GPTSOVITS_PRETRAINED_URL=${PRETRAINED_URL}" \
  -t "${IMAGE_TAG}" \
  -f "${SCRIPT_DIR}/Dockerfile" \
  "${SCRIPT_DIR}"

if [[ "${PUSH_IMAGE}" == "true" ]]; then
  echo "Pushing ${IMAGE_TAG}..."
  docker push "${IMAGE_TAG}"
  echo "Pushed ${IMAGE_TAG}"
else
  echo "Skipped push (PUSH_IMAGE=${PUSH_IMAGE})."
fi
