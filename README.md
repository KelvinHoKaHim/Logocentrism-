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
│   └── tts-worker/                  # Stateless RunPod Serverless GPT-SoVITS v2Pro handler
└── shared/schemas/                  # Shared OpenAPI / JSON schemas
```

## Quick Verification Commands

```bash
# Python lint & tests
ruff check services/api services/tts-worker
services/api/.venv/bin/pytest services/api/tests

# Mobile TypeScript check
cd apps/mobile && npx tsc --noEmit
```

## Local Mock Modes

Copy `.env.example` to `.env`. By default, `STORAGE_MODE=local`, `LLM_MODE=mock`, and `TTS_PROVIDER=mock` allow running backend and mobile vertical slices without live cloud keys or GPUs.
