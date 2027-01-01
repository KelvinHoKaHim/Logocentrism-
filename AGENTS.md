# Audiobook Studio — Agent Workspace Rules

These invariants apply across every session working on this repository.

1. **Source of Truth:** Always reference `@docs/APP_SPEC.md` and `@docs/TASKS.md`. Never invent field names, API routes, color hexes, or JSON shapes that conflict with `docs/APP_SPEC.md`.
2. **Sequential Task Discipline:** Execute strictly one Task ID (e.g., `T0.3`, `T1.1`) at a time in order. For each task, list target files before editing, run the task's verification commands, and check `[x]` in `docs/TASKS.md` only after verification passes. Advance sequentially across unblocked tasks when requested by the user until a `[HUMAN]` task or external blocker is reached.
3. **Mock-First Vertical Slice:** Keep `MockTTSProvider` working (`TTS_PROVIDER=mock`, `STORAGE_MODE=local`, `LLM_MODE=mock`) so every backend, mixer, and mobile flow can be tested without a live NVIDIA GPU, R2 bucket, or DashScope API key.
4. **Index-Only LLM Output:** Pre-split chapters into numbered atomic sentences in Python (`line_index: 0..N`). Qwen 4 Max must output `{line_index, speaker, style_prompt, pause_after_ms, sfx_cue, spoken_text_override, scene_bgm_mood, scene_ambience}` — never echo full book text in JSON.
5. **No Unbounded Thinking Mode:** Qwen 4 Max runs with thinking mode **disabled** (`enable_thinking=False`) by default. Only enable it explicitly during whole-book cross-chapter alias reconciliation.
6. **Deterministic Clip Caching:** Every synthesized line WAV is keyed in Cloudflare R2 by `sha256(spoken_text | voice_id | lora_version | style_prompt | model_version)`.
7. **Zero-Drift Sync Manifest:** Concatenate normalized PCM audio and room-tone pauses before encoding chapter audio as `.m4a` / `.m4b` (AAC), never VBR MP3. Whenever a single line is regenerated, re-stitch the chapter and **recompute every downstream `start_ms` and `end_ms`** in `ch_{n}_sync.json`.
8. **Strict SFX Budgeting:** Never allow more than 2–4 Spot SFX cues per 50 lines in Fiction, and disable BGM/SFX during dense Non-Fiction prose.
9. **Stateless RunPod & Data Layer Split:** Never store permanent user files, LoRA adapters, or audio solely on RunPod containers. Cloudflare R2 is the permanent store for all binaries. Supabase PostgreSQL is the source of truth for state, accessed from the Python backend via **SQLAlchemy 2.0 async + `asyncpg`** with raw SQL migrations stored in `services/api/migrations/` (while the mobile client uses Supabase Auth & Realtime directly).
