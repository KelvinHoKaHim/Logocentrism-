# Audiobook Studio

Cross-platform mobile audiobook creation and playback app converting PDF and EPUB books into expressive, studio-mastered audiobooks in **English (`en`)**, **Mandarin (`zh`)**, and **Hong Kong Cantonese (`yue`)** including Hong Kong code-switching (中英夾雜).

## Repository Layout

```text
.
├── AGENTS.md                        # Always-on workspace rules
├── .agents/rules/
│   ├── backend-python.md            # Scoped Python/FastAPI/worker rules
│   └── mobile-expo.md               # Scoped React Native/Expo rules
├── docs/
│   ├── APP_SPEC.md                  # Full technical & product specification
│   └── TASKS.md                     # Task-by-task build plan (T0.1 -> T7.3)
├── apps/mobile/                     # React Native (Expo Router, TypeScript) client
├── services/
│   ├── api/                         # FastAPI, SQLAlchemy 2.0 async, ARQ, Qwen, audio mastering
│   └── tts-worker/                  # Stateless RunPod Serverless VoxCPM 2 (Nano-vLLM) handler
└── shared/schemas/                  # Shared OpenAPI / JSON schemas
```

## Quick Verification Commands

```bash
# Python lint & tests
ruff check services/api services/tts-worker
services/api/.venv/bin/pytest services/api/tests

# Mobile TypeScript check
npx tsc --noEmit  # run with cwd apps/mobile

# First-run demo pack seeding
services/api/.venv/bin/python -m scripts.seed_demo_assets

# Cloudflare R2 temp-upload lifecycle rules (run with cwd services/api)
.venv/bin/python -m scripts.configure_r2_lifecycle --dry-run
.venv/bin/python -m scripts.configure_r2_lifecycle
```

## Production Deployment (HK / Singapore)

- **Fly.io (Hong Kong `hkg`):** `fly.toml` builds `services/api/Dockerfile` with separate `app` (FastAPI) and `worker` (ARQ) process groups and `/health` check. Deploy via `fly deploy` after setting Supabase, Redis, R2, DashScope, and RunPod secrets with `fly secrets set`.
- **Railway (Singapore `asia-southeast1`):** `railway.toml` builds `services/api/Dockerfile` with `/health` health check. Deploy via `railway up`.
- **R2 Lifecycle:** `infra/r2-lifecycle.json` expires `uploads/` after 7 days and aborts incomplete multipart uploads after 1 day while preserving `books/`, `voices/`, and `clips/`.
- **Automated Supabase + Cloudflare R2 Provisioning:** Export `SUPABASE_ACCESS_TOKEN`, `R2_ACCESS_KEY_ID`, and `R2_SECRET_ACCESS_KEY`, then run `.venv/bin/python -m scripts.provision_supabase_and_r2 --write-env ../../.env` from `services/api` to create the Singapore Supabase project, apply SQL migrations, create the R2 bucket with lifecycle rules, pre-seed the demo chapter, and write `.env` (`0600`).
- **RunPod Serverless (`T6.3`):** Build/push with `./services/tts-worker/build_and_push.sh`, deploy with `python -m scripts.deploy_runpod_endpoint`, and benchmark EN/ZH/YUE with `python -m scripts.benchmark_tts_endpoint --provider runpod` (run from `services/api`).
- **VoxCPM LoRA training:** Create a second Serverless endpoint from the `:voxcpm` image with `VOXCPM_WORKER_ROLE=train`, then set `RUNPOD_VOXCPM_TRAINING_ENDPOINT_ID`. Retrain queues that endpoint. See `services/tts-worker/README.md`.
- **Mobile Dev Client (`T7.2`):** Run `npx eas-cli build --profile development --platform ios|android` from `apps/mobile` and complete `docs/DEVICE_QA_CHECKLIST.md`.

## Local Mock Modes

Copy `.env.example` to `.env`. By default, `STORAGE_MODE=local`, `LLM_MODE=mock`, and `TTS_PROVIDER=mock` allow running backend and mobile vertical slices without live cloud keys or GPUs.
