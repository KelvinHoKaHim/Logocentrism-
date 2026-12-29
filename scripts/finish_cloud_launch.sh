#!/usr/bin/env bash
set -euo pipefail

# Audiobook Studio — One-Command Cloud Launch Finisher (T6.3 & T7.3)
# Prerequisites (export in your shell before running):
#   - SUPABASE_ACCESS_TOKEN
#   - R2_ENDPOINT_URL (or R2_ACCOUNT_ID)
#   - R2_ACCESS_KEY_ID
#   - R2_SECRET_ACCESS_KEY
#   - RUNPOD_API_KEY (or sign in via `runpod login --agent --email <you>`)
#   - Optional: OPENROUTER_API_KEY (preferred) or DASHSCOPE_API_KEY,
#               FLY_API_TOKEN, RUNPOD_REGISTRY_AUTH_ID, PRODUCTION_API_URL

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
API_DIR="${REPO_ROOT}/services/api"
PYTHON="${API_DIR}/.venv/bin/python"
if [[ ! -x "${PYTHON}" ]]; then
  PYTHON="python3"
fi

echo "=== [1/4] Provisioning Supabase (ap-southeast-1), R2 lifecycle & spoken demo pack ==="
(
  cd "${API_DIR}"
  "${PYTHON}" -m scripts.provision_supabase_and_r2 \
    --bootstrap-speech \
    --write-env "${REPO_ROOT}/.env"
)

echo "=== [2/4] Deploying RunPod Serverless GPT-SoVITS v2Pro endpoint ==="
DEPLOY_ARGS=(
  --image "${TTS_WORKER_IMAGE:-ghcr.io/kelvinhokahim/logocentrism-tts-worker:latest}"
)
if [[ -n "${RUNPOD_REGISTRY_AUTH_ID:-}" ]]; then
  DEPLOY_ARGS+=(--registry-auth-id "${RUNPOD_REGISTRY_AUTH_ID}")
fi
(
  cd "${API_DIR}"
  "${PYTHON}" -m scripts.deploy_runpod_endpoint "${DEPLOY_ARGS[@]}"
)

echo "=== [3/4] Running 10-line EN/ZH/YUE TTS benchmark (T6.3) ==="
(
  cd "${API_DIR}"
  "${PYTHON}" -m scripts.benchmark_tts_endpoint \
    --provider runpod \
    --json-out "${REPO_ROOT}/benchmark_t63.json"
)

if command -v flyctl >/dev/null 2>&1 && [[ -n "${FLY_API_TOKEN:-}" ]]; then
  echo "=== [4/4] Deploying backend to Fly.io (hkg) ==="
  (
    cd "${REPO_ROOT}"
    flyctl deploy --remote-only
  )
else
  echo "=== [4/4] Skipping flyctl deploy (install flyctl and set FLY_API_TOKEN to deploy) ==="
fi

if [[ -n "${PRODUCTION_API_URL:-}" ]]; then
  echo "=== Running live end-to-end verification against ${PRODUCTION_API_URL} ==="
  (
    cd "${API_DIR}"
    "${PYTHON}" -m scripts.verify_production_e2e --api-url "${PRODUCTION_API_URL}"
  )
fi

echo "Done! Review ${REPO_ROOT}/benchmark_t63.json and update docs/TASKS.md once physical QA passes."
