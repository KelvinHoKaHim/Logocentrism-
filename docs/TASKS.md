# Audiobook Studio — Task-by-Task Build Plan (v2: VoxCPM 2 + Audio Drama)

> **Rule for Antigravity Agent:** Execute **ONE** task at a time strictly following `@docs/APP_SPEC.md`.
> List the files you will create/modify before coding. Run the task's Verification steps before checking `[x]`.
> Tasks marked `[HUMAN]` require manual device or cloud steps outside the local sandbox.

---

## Phase 0: Workspace, Database & Core Scaffolding

- [x] **T0.1 — Initialize Monorepo & Tooling**
  - **Scope:** Create `apps/mobile` (Expo Router TypeScript template), `services/api` (Python 3.11 + `pyproject.toml` with FastAPI, Pydantic v2, ARQ, pytest, ruff), `services/tts-worker`, `AGENTS.md`, and `.agents/rules/{backend-python,mobile-expo}.md`. Add `.env.example` documenting all required keys.
  - **Verification:** `ruff check services/api` and `npx tsc --noEmit` in `apps/mobile` both pass with 0 errors.

- [x] **T0.2 — Supabase Postgres Schema & Migrations**
  - **Scope:** Write SQL migrations in `services/api/migrations/` for all 8 tables in `docs/APP_SPEC.md` Section 6.1 (`voices`, `books`, `chapters`, `characters`, `script_lines`, `sound_vault_assets`, `pronunciation_rules`, `jobs`), including indexes on `(chapter_id, line_index)`, `(book_id, chapter_index)`, `clip_hash`, and `sound_vault_assets(asset_type, canonical_tag)`. Add seed script for 6 starter voices (EN/ZH/YUE) and initial Sound Vault catalog entries.
  - **Verification:** Run migration validation / local Postgres test fixture and confirm all tables, foreign keys, and seeds create cleanly.

- [x] **T0.3 — Cloudflare R2 Client & Presigned URL Service**
  - **Scope:** Implement `services/api/app/services/storage.py` using `boto3` S3-compatible client with exact key builders from Section 6.2 (including LoRA adapters and `sound_vault/`), presigned PUT/GET helpers, and `object_exists(key)` check. Include a local-disk mock backend when `STORAGE_MODE=local`.
  - **Verification:** `pytest tests/test_storage.py` passes upload, hash existence check, and download round-trips.

---

## Phase 1: Document Ingestion & Spoken-Script Pre-Splitter

- [x] **T1.1 — EPUB Parser (`ebooklib` + `lxml`)**
  - **Scope:** Implement `services/api/app/services/parsers/epub_parser.py` extracting metadata, cover image, ordered chapters, and clean paragraph text with `chardet` encoding safety.
  - **Verification:** Unit test parses a fixture bilingual EN/ZH `.epub` into expected chapter count and non-empty text.

- [x] **T1.2 — PDF Parser (`PyMuPDF4LLM` + Fallback Hook)**
  - **Scope:** Implement `services/api/app/services/parsers/pdf_parser.py` extracting Markdown headings and reading-order text, stripping repeating page headers/footers and page numbers. Add a clean fallback interface for `Docling`/`MinerU` on low-text/scanned PDFs.
  - **Verification:** Unit test parses a multi-page fixture PDF without page numbers bleeding into sentences.

- [x] **T1.3 — Multilingual Sentence Pre-Splitter & Pronunciation Applier**
  - **Scope:** Implement `services/api/app/services/splitter.py` that splits chapters into numbered atomic lines (`line_index: 0..N`) respecting English, Mandarin, Cantonese punctuation, and quoted dialogue boundaries. Add `pronunciation_rules` lookup applier.
  - **Verification:** `pytest tests/test_splitter.py` passes on EN prose, ZH dialogue, Cantonese lines, and polyphone replacement fixtures.

---

## Phase 2: Qwen 4 Max Director, Sound Designer & Voice Categorizer

- [x] **T2.1 — Qwen Client Wrapper (Context Caching + Structured JSON)**
  - **Scope:** Implement `services/api/app/services/qwen_client.py` targeting Alibaba Cloud Model Studio (OpenAI-compatible SDK, HK/SG base URL). Enforce `enable_thinking=False` by default, structured Pydantic validation, automatic retry on malformed JSON, and static-prefix structuring for Context Caching.
  - **Verification:** Unit tests with mocked HTTP responses confirm schema validation, retry behavior, and `enable_thinking` flag enforcement.

- [x] **T2.2 — Voice Auto-Categorizer (`Qwen3.8-Omni-Flash`)**
  - **Scope:** Implement `services/api/app/services/voice_tagger.py` that slices 10–15s of uploaded audio, encodes it for `Qwen3.8-Omni-Flash`, and returns a validated `VoiceProfile` JSON (Section 7.1).
  - **Verification:** Unit test validates schema parsing and fallback handling on short/noisy clips.

- [x] **T2.3 — Non-Fiction Director Pipeline**
  - **Scope:** Implement `services/api/app/services/director/nonfiction.py` passing Heading Breadcrumb + Section Thesis + numbered lines to Qwen 4 Max. Returns index-only JSON (`style_prompt`, `pause_after_ms`, optional footnote skip, optional Cantonese adaptation). Explicitly forbids BGM/SFX during prose.
  - **Verification:** `pytest tests/test_director_nonfiction.py` confirms 100% line-index coverage with zero echoed source prose.

- [x] **T2.4 — Fiction Director + Sound Designer (3-Layer Sliding Window & Alias Reconciliation)**
  - **Scope:** Implement `services/api/app/services/director/fiction.py`:
    1. Chunk loop with Annotated Trailing Overlap (12 lines), Active Scene State (including `bgm_mood` and `ambience`), and Rolling Plot Summary + Character Bible.
    2. Emits natural-language `style_prompt` for VoxCPM 2, optional `spoken_text_override` for `adapted_yue` Cantonese locking, and budgeted `sfx_cue` (hard-capped at 2–4 cues per 50 lines).
    3. Whole-book post-pass (`enable_thinking=True`) reconciling aliases (e.g., `"the stranger"` → `"Julian Vance"`) and generating final Character Bios + `voice_design_prompt` + line counts.
  - **Verification:** `pytest tests/test_director_fiction.py` confirms alias merging updates all earlier `script_lines`, preserves speaker alternation, and enforces the SFX cap.

- [x] **T2.5 — Auto-Casting Engine (Tab 1 Voices + Voice Design Fallback)**
  - **Scope:** Implement `services/api/app/services/director/casting.py` matching Character Bios against available Tab 1 Voice Profiles while penalizing duplicate assignments among co-occurring characters, and assigning `voice_design` mode automatically to minor characters when Tab 1 voices are exhausted.
  - **Verification:** Unit test confirms narrator + co-occurring leads receive distinct voices and minor characters cleanly fall back to `voice_design_prompt`.

---

## Phase 3: Pluggable TTS Layer, 3-Stem Audio Drama Mixer & Backend API

- [x] **T3.1 — `TTSProvider` Abstraction + `MockTTSProvider`**
  - **Scope:** Define `TTSProvider` interface (`synthesize_line(text, lang, voice_config, style_prompt) -> bytes`) in `services/api/app/services/tts/base.py`. Implement `MockTTSProvider` generating deterministic WAVs (duration proportional to text length) with exact `sha256` R2 clip caching.
  - **Verification:** `pytest tests/test_tts_cache.py` confirms identical inputs hit R2 cache without re-synthesizing.

- [x] **T3.2 — Curated Sound Vault Resolver & Generative SFX Fallback**
  - **Scope:** Implement `services/api/app/services/sound_vault.py` matching `bgm_mood`, `ambience`, and `sfx_cue.sound` against `sound_vault_assets` in R2. Add pluggable generative fallback hook (ElevenLabs SFX API / Stable Audio) that caches newly generated SFX permanently in R2 by canonical tag.
  - **Verification:** Unit tests confirm cache-first lookup, fallback caching, and graceful silence fallback when disabled.

- [x] **T3.3 — 3-Stem Broadcast Mixer (`ffmpeg` + `pyloudnorm`) & Sync Manifest**
  - **Scope:** Implement `services/api/app/services/audio_master.py`:
    - Stem 1 (Voice): `-19.0 LUFS` normalization, 80 Hz high-pass + 120–180 Hz warmth EQ, room-tone pauses.
    - Stem 2 (Spot SFX): `before`/`after` pause placement and `-14 dB` `under` mixing.
    - Stem 3 (BGM + Ambience): 4-second `afade`/`acrossfade` scene transitions + `sidechaincompress` ducking (-24 dB under voice, swelling on pauses).
    - Outputs `.m4a` (mixed + optional separate `_bgm.m4a` stem), exact `ch_{n}_sync.json`, `re_stitch_chapter(chapter_id)` recomputing all downstream `start_ms`/`end_ms`, and `export_m4b(book_id)`.
  - **Verification:** `pytest tests/test_audio_master.py` generates a playable 3-stem `.m4a` + `sync.json`, replaces line #2 with a longer WAV, re-stitches, and asserts all subsequent `start_ms`/`end_ms` shift by the exact millisecond delta.

- [x] **T3.4 — FastAPI Endpoints & ARQ Async Workers**
  - **Scope:** Implement all REST routes in Section 8 (`voices`, `books`, `cast`, `render`, `playback`, `lines/{id}/regenerate`, `webhooks/runpod`) and ARQ background tasks (`book_direct`, `chapter_render` with Chapter 1 priority, `line_regen`, `m4b_export`). Export OpenAPI JSON to `shared/schemas/openapi.json`.
  - **Verification:** FastAPI `TestClient` end-to-end integration test runs: Upload EPUB → Direct → Approve Cast → Mock Render Ch. 1 (Audio Drama) → Fetch Playback + Sync JSON → Regenerate Line #3 → Verify updated timestamps.

---

## Phase 4: Mobile App Foundation & Tab 3 Synced Player (Vertical Slice)

- [x] **T4.1 — Design System, Theme Provider & Floating 3-Tab Shell**
  - **Scope:** Implement Warm Paper & Night Ink tokens (Section 9.1), bilingual typography styles (`18.5pt`, `1.75` line-height), Expo Router 3-tab navigation (`Voices`, `Studio`, `Library`), and persistent docked Mini-Player scaffold.
  - **Verification:** `npx tsc --noEmit` passes; app renders all 3 tabs in light and dark mode with zero layout warnings.

- [x] **T4.2 — Generated Typed API Client & Supabase Realtime Hook**
  - **Scope:** Generate TypeScript types from `shared/schemas/openapi.json`, implement API client + Supabase auth/realtime hooks for live `books`, `chapters`, and `voices` status updates.
  - **Verification:** TypeScript strict compilation passes; mock API fetch renders starter voices and demo book.

- [x] **T4.3 — `Library` Shelf & `react-native-track-player` Audio Engine**
  - **Scope:** Build `Library` tab (Continue Listening hero card, 2-column grid, progress bars, offline download manager using `expo-file-system`). Configure `react-native-track-player` service with lock-screen controls, `-15s`/`+30s` skip, playback rate (`0.75x`–`2.0x`), and sleep timer.
  - **Verification:** Audio plays in background on dev client; Mini-Player reflects live play/pause state across tabs.

- [x] **T4.4 — Full-Screen Synced Reader Player (`Cover` | `Text` Mode + Audio Mix)**
  - **Scope:** Build Player modal using `FlashList` + `useProgress(0.2)` binary search:
    - Active line `Active Line Fill` highlight + smooth scroll to `viewPosition: 0.35`
    - Fiction speaker headers + 3 px colored accent bar on turns
    - Pause auto-scroll on manual drag + floating `↓ Sync to audio` pill
    - Single-tap line to `seekTo(start_ms / 1000)`
    - Long-press (500 ms + haptic) `Fix This Line` bottom sheet (`Reassign Speaker`, `Edit Style Prompt`, `Override Pronunciation`, `Toggle/Remove SFX`, `Re-render Line (~3s)`)
    - `Aa` & Audio Mix popover (font size/serif toggle + BGM Volume / Mute control).
  - **Verification:** Player stays synced with mock chapter audio, yields cleanly to user scroll, seeks accurately on tap, and refreshes text/audio after line regeneration.

---

## Phase 5: Tab 1 (`Voices` Sandbox) & Tab 2 (`Studio` Directing & Casting)

- [x] **T5.1 — `Voices` Grid, Filter Chips & Audio Preview**
  - **Scope:** Build Tab 1 grid/list, filter chips (`All`, `My Voices`, `LoRA Trained`, `Zero-Shot`, `Cantonese`, `English`, `Mandarin`, `Male`, `Female`, `Young`, `Mature`), 1-tap sample playback, and LoRA training progress pills.
  - **Verification:** Filtering and in-card preview playback work smoothly with seeded starter voices.

- [x] **T5.2 — Streamlined `+ New Voice` Recorder/Uploader & Auto-Tag Review Sheet**
  - **Scope:** Build in-app audio recorder (with EN/ZH/Cantonese teleprompter + live level meter) and multi-file uploader → presigned R2 upload → instant editable `Qwen3.8-Omni-Flash` profile chips → `Save as Zero-Shot` or `Train VoxCPM 2 LoRA` (when ≥5 clips uploaded).
  - **Verification:** Recording/uploading triggers auto-tag review and saves edited tags to Postgres.

- [x] **T5.3 — Voice Detail & Live Style-Prompt Tester**
  - **Scope:** Build Voice Detail sheet with editable attribute chips, LoRA training status, and a `"Test Sentence + Style Prompt"` box to preview Controllable Cloning live.
  - **Verification:** Submitting a test sentence + style prompt hits `/v1/voices/{id}/preview` and plays returned audio.

- [x] **T5.4 — `Studio` Import Sheet & Live Directing Queue**
  - **Scope:** Build Tab 2 dropzone (`expo-document-picker` for PDF/EPUB), Book Settings Sheet (Mode, Soundscape Mode `Audio Drama` vs `Clean`, Cantonese Register, optional Engine Selector, cost/time estimate), and live Supabase Realtime progress queue.
  - **Verification:** Uploading a test EPUB displays live transitions (`Parsing → Directing → Ready to Cast`).

- [x] **T5.5 — Signature `Cast & Script` Review Screen**
  - **Scope:** Build Cast Sheet with pinned Narrator card, line-count-sorted Character Bio cards (showing Tab 1 voice OR `Auto Voice Design` badge), Minor Characters accordion, 1-tap Voice Picker Bottom Sheet (`"Use My Voice"` pinned), `Script Preview` tab (displaying speaker, `style_prompt`, and BGM/SFX pills), and sticky `Generate Audiobook` CTA.
  - **Verification:** Swapping a character's voice persists via `PATCH` and triggers Chapter 1 priority rendering.

---

## Phase 6: Unified VoxCPM 2 on RunPod + Optional Doubao Plug-in

- [x] **T6.1 — RunPod Serverless Dockerfile & Handler (`Nano-vLLM-VoxCPM`)**
  - **Scope:** Build CUDA Dockerfile baking VoxCPM 2 base weights into the image with `Nano-vLLM-VoxCPM`. Write RunPod Serverless `handler.py` that loads base weights at module startup (FlashBoot-safe), dynamically pulls/caches user LoRA adapters and reference WAVs from Cloudflare R2, supports Controllable Cloning + Voice Design + LoRA inference, uploads 48 kHz WAVs to R2, and returns hashes.
  - **Verification:** Local Python unit test mocks inference engine and verifies R2 LoRA/reference caching, batch handling, and HMAC webhook payload.
  - **Code in repo (not live GHCR):** `Dockerfile.voxcpm` installs `nano-vllm-voxcpm` + OpenBMB/VoxCPM. `DOWNLOAD_VOXCPM_WEIGHTS=true` bakes public `openbmb/VoxCPM2` (tokenizer included). `.github/workflows/tts-worker-voxcpm-ghcr.yml` may publish `:voxcpm` only — never `:latest`. Human T6.4 still deploys a **new** RunPod endpoint and sets `RUNPOD_VOXCPM_ENDPOINT_ID` (do not overwrite `RUNPOD_TTS_ENDPOINT_ID`).

- [x] **T6.2 — `RunPodVoxCPMProvider` & LoRA Training Pod Launcher**
  - **Scope:** Implement `services/api/app/services/tts/runpod_voxcpm.py` conforming to `TTSProvider`, dispatching chapter line batches to RunPod Serverless and handling completion webhooks. Add On-Demand 24 GB Pod launcher for VoxCPM 2 LoRA fine-tuning (`r=32`) that uploads `adapter.safetensors` to R2 and auto-terminates the Pod.
  - **Verification:** Integration test verifies payload formatting, retry on transient worker error, and fallback to `MockTTSProvider` when `TTS_PROVIDER=mock`.
  - **Code in repo (not live pod):** `train_voxcpm_lora.py` runs OpenBMB `train_voxcpm_finetune.py` and uploads real adapter bytes. Training pods default to `:voxcpm`, not GPT-SoVITS `:latest`. Publishing that image remains T6.4.
  - **Serverless training path:** Retrain submits to `RUNPOD_VOXCPM_TRAINING_ENDPOINT_ID` when `RUNPOD_LORA_TRAINING_BACKEND=serverless` (default). The training endpoint uses the same `:voxcpm` image with `VOXCPM_WORKER_ROLE=train`. Missing training endpoint configuration fails clearly. `RUNPOD_LORA_TRAINING_BACKEND=ondemand` remains an explicit GPU-pod fallback. Human T6.4 still creates the live endpoints.

- [x] **T6.3 — Optional `DoubaoTTSProvider` Plug-in (Seed-TTS 3.0)**
  - **Scope:** Implement `services/api/app/services/tts/doubao_seed.py` conforming to `TTSProvider` via Volcengine/OpenRouter API, gated by `DOUBAO_API_KEY` env var and selectable when `book.tts_engine == "doubao_pro"`.
  - **Verification:** Unit test with mocked HTTP response verifies request mapping, clip hash caching, and graceful disablement when API key is absent.

- [ ] **T6.4 — `[HUMAN]` Deploy RunPod Serverless Endpoint & Run EN/ZH/YUE Benchmark**
  - **Scope:** Push Docker image to GHCR/DockerHub, deploy RunPod Serverless endpoint (24 GB L4/A5000/4090, FlashBoot enabled), run a 10-line benchmark (EN non-fiction, ZH dramatic fiction, Cantonese `adapted_yue`, Cantonese `literary_yue`) and optionally A/B compare Mandarin drama against Doubao Seed-TTS 3.0.
  - **Verification:** Cold start under 25s, RTF faster than 5× real-time, and clean 48 kHz output without clipping.

---

## Phase 7: Sound Vault Seeding, Native Audio QA & Production Launch

- [ ] **T7.1 — Populate Curated R2 Sound Vault & Pre-Seed Demo Book**
  - **Scope:** Upload starter CC0/royalty-free BGM loops (15–20 moods), ambience beds (rain, street, cafe, wind), and core foley SFX to Cloudflare R2 and register them in `sound_vault_assets`. Generate 6–8 starter voices and 1 pre-synced 60-second Audio Drama demo chapter.
  - **Verification:** Fresh account login shows starter voices in Tab 1 and playable Audio Drama demo in Tab 3.
  - **Code in repo (not live R2):** Additive catalog in `004_expand_sound_vault.sql` / `SOUND_VAULT_SEED`, placeholder WAV writer that never overwrites existing objects, demo chapter SFX cue. Live CC0 upload to production R2 remains `[HUMAN]`.

- [ ] **T7.2 — `[HUMAN]` Physical iOS/Android Device Audio QA**
  - **Scope:** Build Expo Dev Client (`eas build`), test on physical phone: screen-lock playback, AirPods next/prev track, phone call interruption recovery, offline `.m4b` airplane-mode playback, BGM volume/mute control, and bilingual font rendering.
  - **Verification:** Zero audio dropouts across 30 minutes of locked-screen playback and chapter transitions.

- [ ] **T7.3 — `[HUMAN]` Deploy Production Backend & Cost Guardrails**
  - **Scope:** Deploy FastAPI + ARQ worker to Fly.io/Railway (HK/Singapore region), add per-user daily token/GPU rate limits, alert if a book exceeds $3 estimated processing cost (or warn before enabling `doubao_pro`), and verify R2 lifecycle rules for temp uploads.
  - **Verification:** Full 1-chapter real PDF/EPUB run succeeds end-to-end from mobile client to synced Audio Drama playback.
  - **Code in repo (not Fly):** Daily token/GPU limits and `$3` + Doubao cost alerts are implemented. Production deploy and live R2 lifecycle verification remain `[HUMAN]`.