#!/usr/bin/env bash
set -euo pipefail

# Build the unpublished VoxCPM 2 worker / LoRA trainer image.
# Never tags or pushes :latest — that tag is reserved for GPT-SoVITS.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IMAGE_TAG="${IMAGE_TAG:-ghcr.io/kelvinhokahim/logocentrism-tts-worker:voxcpm}"
DOWNLOAD_WEIGHTS="${DOWNLOAD_VOXCPM_WEIGHTS:-false}"
WEIGHTS_URL="${VOXCPM_WEIGHTS_URL:-}"
HF_MODEL="${VOXCPM_HF_MODEL:-openbmb/VoxCPM2}"
PUSH_IMAGE="${PUSH_IMAGE:-false}"

if [[ "${IMAGE_TAG}" == *:latest ]]; then
  echo "Refusing to tag the VoxCPM image as :latest (live GPT-SoVITS tag)." >&2
  exit 1
fi

echo "Building ${IMAGE_TAG} (linux/amd64) from ${SCRIPT_DIR}/Dockerfile.voxcpm..."
docker build \
  --platform linux/amd64 \
  --build-arg "DOWNLOAD_VOXCPM_WEIGHTS=${DOWNLOAD_WEIGHTS}" \
  --build-arg "VOXCPM_WEIGHTS_URL=${WEIGHTS_URL}" \
  --build-arg "VOXCPM_HF_MODEL=${HF_MODEL}" \
  -t "${IMAGE_TAG}" \
  -f "${SCRIPT_DIR}/Dockerfile.voxcpm" \
  "${SCRIPT_DIR}"

if [[ "${PUSH_IMAGE}" == "true" ]]; then
  echo "Pushing ${IMAGE_TAG}..."
  docker push "${IMAGE_TAG}"
  echo "Pushed ${IMAGE_TAG}"
else
  echo "Skipped push (PUSH_IMAGE=${PUSH_IMAGE})."
fi
