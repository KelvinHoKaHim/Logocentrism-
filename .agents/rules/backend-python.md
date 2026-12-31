---
paths:
  - services/api/**
  - services/tts-worker/**
---

# Backend & Worker Python Rules

- **Runtime & Typing:** Target Python 3.11+ with strict type annotations on all functions, methods, and return types. Pass `ruff check services/api services/tts-worker` with 0 errors (`select = ["E", "F", "I", "UP", "B"]`, line length 100).
- **Schemas & Validation:** Use Pydantic v2 (`pydantic>=2.9`, `pydantic-settings>=2.5`) for all API request/response models, LLM JSON contracts, sync manifests, and configuration.
- **Database Access:** Use SQLAlchemy 2.0 async (`AsyncSession`) with `asyncpg` (`DATABASE_URL`). Wrap multi-step writes (bulk `script_lines` inserts, cross-chapter alias reconciliation, single-line timestamp re-computation) in explicit ACID transactions (`async with session.begin():`). Keep raw SQL migrations in `services/api/migrations/`.
- **Qwen LLM Client:** Read model slugs from environment variables (`QWEN_DIRECTOR_MODEL`, `QWEN_OMNI_MODEL`). Enforce `enable_thinking=False` by default; enable it only for cross-chapter alias reconciliation. Keep static system prompts, JSON schemas, Sound Vault vocabulary, and Character Bible in the prompt prefix for Context Caching.
- **Audio Drama Mixing:** Normalize every WAV clip with `pyloudnorm` to `-19.0 LUFS` (EBU R128) with `-1.5 dBTP` ceiling. Stitch subtle `-65 dBFS` room tone (not digital zero) for `pause_after_ms` in PCM before encoding to `.m4a`/`.m4b` (AAC). Mix optional BGM/ambience/SFX stems when `soundscape_mode == "audio_drama"`. Never output VBR MP3.
- **Mock-Mode Parity:** Maintain full local operation when `STORAGE_MODE=local`, `LLM_MODE=mock`, and `TTS_PROVIDER=mock`. Never hard-require GPU/cloud credentials in unit or integration tests.
- **Stateless Worker (`services/tts-worker`):** Bake VoxCPM 2 base weights into the image; dynamically pull/cache LoRA adapters and reference WAVs from Cloudflare R2; synthesize one pre-split line per invocation.
