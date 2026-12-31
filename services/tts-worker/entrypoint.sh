#!/usr/bin/env bash
set -euo pipefail

# Audiobook Studio — Stateless GPT-SoVITS v2Pro Container Entrypoint
# - In training/utility mode (SKIP_API_SERVER=1 or train_gptsovits.py / download_weights.py),
#   skip booting api_v2.py so On-Demand Training Pods keep full GPU VRAM free.
# - In Serverless inference mode, launch api_v2.py on 127.0.0.1:9880, poll readiness,
#   and then exec the RunPod handler.

SKIP_SERVER="${SKIP_API_SERVER:-0}"
for arg in "$@"; do
  case "$arg" in
    *train_gptsovits.py*|*train_voxcpm_lora.py*|*download_weights.py*)
      SKIP_SERVER="1"
      break
      ;;
  esac
done

if [[ "${SKIP_SERVER}" == "1" ]]; then
  exec "$@"
fi

REPO_DIR="${GPTSOVITS_REPO_DIR:-/opt/gptsovits}"
API_PORT="${GPTSOVITS_API_PORT:-9880}"
INFER_CONFIG="${GPTSOVITS_INFER_CONFIG:-${REPO_DIR}/GPT_SoVITS/configs/tts_infer_v2pro_cuda.yaml}"
STARTUP_TIMEOUT="${GPTSOVITS_STARTUP_TIMEOUT:-120}"

if [[ ! -f "${REPO_DIR}/api_v2.py" ]]; then
  echo "ERROR: ${REPO_DIR}/api_v2.py not found." >&2
  exit 1
fi

echo "Starting GPT-SoVITS api_v2.py on 127.0.0.1:${API_PORT} with config ${INFER_CONFIG}..."
(
  cd "${REPO_DIR}"
  exec python3 api_v2.py -a 127.0.0.1 -p "${API_PORT}" -c "${INFER_CONFIG}"
) &
API_PID=$!

cleanup() {
  if kill -0 "${API_PID}" 2>/dev/null; then
    kill "${API_PID}" 2>/dev/null || true
    wait "${API_PID}" 2>/dev/null || true
  fi
}
trap cleanup EXIT TERM INT

ELAPSED=0
MAX_POLLS=$(( STARTUP_TIMEOUT * 2 ))
READY=0
while (( ELAPSED < MAX_POLLS )); do
  if ! kill -0 "${API_PID}" 2>/dev/null; then
    echo "ERROR: GPT-SoVITS api_v2.py exited prematurely during startup." >&2
    wait "${API_PID}" || true
    exit 1
  fi
  if curl -fsS "http://127.0.0.1:${API_PORT}/docs" >/dev/null 2>&1; then
    READY=1
    break
  fi
  sleep 0.5
  ELAPSED=$(( ELAPSED + 1 ))
done

if [[ "${READY}" != "1" ]]; then
  echo "ERROR: GPT-SoVITS api_v2.py did not become ready within ${STARTUP_TIMEOUT}s." >&2
  exit 1
fi

echo "GPT-SoVITS api_v2.py is ready on 127.0.0.1:${API_PORT}. Starting handler..."
exec "$@"
