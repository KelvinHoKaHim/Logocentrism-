# Audiobook Studio — Task-by-Task Build Plan

> **Rule for Antigravity Agent:** Execute **ONE** task at a time strictly following `@docs/APP_SPEC.md`.
> List the files you will create/modify before coding. Run the task's Verification steps before checking `[x]`.
> Tasks marked `[HUMAN]` require manual device or cloud steps outside the local sandbox.

---

## Phase 0: Workspace, Database & Core Scaffolding

- [x] **T0.1 — Initialize Monorepo & Tooling**
  - **Scope:** Create `apps/mobile` (Expo Router TypeScript template), `services/api` (Python 3.11 + `pyproject.toml` with FastAPI, Pydantic v2, ARQ, pytest, ruff), `services/tts-worker`, `AGENTS.md`, and `.agents/rules/{backend-python,mobile-expo}.md`. Add `.env.example` documenting all required keys.
  - **Verification:** `ruff check services/api` and `npx tsc --noEmit` in `apps/mobile` both pass with 0 errors.

- [x] **T0.2 — Supabase Postgres Schema & Migrations**
  - **Scope:** Write SQL migrations in `services/api/migrations/` for all 8 tables in `docs/APP_SPEC.md` Section 6.1 (`voices`, `voice_emotion_clips`, `books`, `chapters`, `characters`, `script_lines`, `pronunciation_rules`, `jobs`), including indexes on `(chapter_id, line_index)`, `(book_id, chapter_index)`, and `clip_hash`. Add seed script for 6 starter voices (EN/ZH/YUE).
  - **Verification:** Run migration validation / local Postgres test fixture and confirm all tables and foreign keys create cleanly.

- [x] **T0.3 — Cloudflare R2 Client & Presigned URL Service**
  - **Scope:** Implement `services/api/app/services/storage.py` using `boto3` S3-compatible client with exact key builders from Section 6.2, presigned PUT/GET helpers, and `object_exists(key)` check. Include a local-disk mock backend when `STORAGE_MODE=local`.
  - **Verification:** `pytest tests/test_storage.py` passes upload, hash existence check, and download round-trips.

---

## Phase 1: Document Ingestion & Spoken-Script Pre-Splitter

- [x] **T1.1 — EPUB Parser (`ebooklib` + `lxml`)**
  - **Scope:** Implement `services/api/app/services/parsers/epub_parser.py` extracting metadata, cover image, ordered chapters, and clean paragraph text with `chardet` encoding safety.
  - **Verification:** Unit test parses a fixture bilingual EN/ZH `.epub` into expected chapter count and non-empty text.

- [x] **T1.2 — PDF Parser (`PyMuPDF4LLM` + Fallback Hook)**
  - **Scope:** Implement `services/api/app/services/parsers/pdf_parser.py` extracting Markdown headings and reading-order text, stripping repeating page headers/footers and page numbers. Add a clean fallback interface for `Docling`/`MinerU` on low-text/scanned PDFs.
  - **Verification:** Unit test parses a multi-page fixture PDF without page numbers bleeding into sentences.

- [x] **T1.3 — Multilingual Sentence Pre-Splitter & Cantonese Normalizer**
  - **Scope:** Implement `services/api/app/services/splitter.py` that splits chapters into numbered atomic lines (`line_index: 0..N`) respecting English, Mandarin, Cantonese punctuation, and quoted dialogue boundaries—preventing mid-thought splits for GPT-SoVITS. Add `pronunciation_rules` lookup applier.
  - **Verification:** `pytest tests/test_splitter.py` passes on EN prose, ZH dialogue, HK code-switched lines, and polyphone replacement fixtures.

---

## Phase 2: Qwen 4 Max Director & Qwen3.8-Omni-Flash Voice Categorizer

- [x] **T2.1 — Qwen Client Wrapper (Context Caching + Structured JSON)**
  - **Scope:** Implement `services/api/app/services/qwen_client.py` targeting Alibaba Cloud Model Studio (OpenAI-compatible SDK, HK/SG base URL). Enforce `enable_thinking=False` by default, structured Pydantic validation, automatic retry on malformed JSON, and static-prefix structuring for Context Caching.
  - **Verification:** Unit tests with mocked HTTP responses confirm schema validation, retry behavior, and `enable_thinking` flag enforcement.

- [x] **T2.2 — Voice Auto-Categorizer (`Qwen3.8-Omni-Flash`)**
  - **Scope:** Implement `services/api/app/services/voice_tagger.py` that slices 10–15s of uploaded audio, encodes it for `Qwen3.8-Omni-Flash`, and returns a validated `VoiceProfile` JSON (Section 7.1).
  - **Verification:** Unit test validates schema parsing and fallback handling on short/noisy clips.

- [x] **T2.3 — Non-Fiction Director Pipeline**
  - **Scope:** Implement `services/api/app/services/director/nonfiction.py` passing Heading Breadcrumb + Section Thesis + numbered lines to Qwen 4 Max. Returns index-only JSON (`emotion_slot`, `speed_factor`, `pause_after_ms`, optional footnote skip).
  - **Verification:** `pytest tests/test_director_nonfiction.py` confirms 100% line-index coverage with zero echoed source prose.

- [x] **T2.4 — Fiction Director (3-Layer Sliding Window + Alias Reconciliation)**
  - **Scope:** Implement `services/api/app/services/director/fiction.py`:
    1. Chunk loop with Annotated Trailing Overlap (12 lines), Active Scene State, and Rolling Plot Summary + Character Bible.
    2. Optional `colloquial_dialogue_yue` override generation for dialogue only.
    3. Whole-book post-pass (`enable_thinking=True`) reconciling aliases (e.g., `"the stranger"` → `"Julian Vance"`) and generating final Character Bios + line counts.
  - **Verification:** `pytest tests/test_director_fiction.py` confirms alias merging updates all earlier `script_lines` and preserves exact speaker alternation across chunk boundaries.

- [x] **T2.5 — Auto-Casting Engine**
  - **Scope:** Implement `services/api/app/services/director/casting.py` matching Character Bios against available Tab 1 Voice Profiles while penalizing duplicate voice assignments among characters sharing scenes.
  - **Verification:** Unit test confirms narrator + co-occurring leads receive distinct voices and valid `match_reason` strings.

---

## Phase 3: Pluggable TTS Layer, Audio Mastering & Backend API

- [x] **T3.1 — `TTSProvider` Abstraction + `MockTTSProvider`**
  - **Scope:** Define `TTSProvider` interface (`synthesize_line(text, lang, voice_config, emotion_clip, speed_factor) -> bytes`) in `services/api/app/services/tts/base.py`. Implement `MockTTSProvider` generating deterministic tone/speech-duration WAVs (proportional to character/word count) with exact `sha256` R2 clip caching.
  - **Verification:** `pytest tests/test_tts_cache.py` confirms identical inputs hit R2 cache without re-synthesizing.

- [x] **T3.2 — Audio Mastering, Sync Manifest & Single-Line Re-Stitching**
  - **Scope:** Implement `services/api/app/services/audio_master.py`:
    - `pyloudnorm` EBU R128 normalization to `-19.0 LUFS`
    - Subtle room-tone silence generator for `pause_after_ms`
    - `ffmpeg` concatenation to `.m4a` (AAC) + exact `ch_{n}_sync.json` manifest writer
    - `re_stitch_chapter(chapter_id)` recomputing every downstream `start_ms` / `end_ms`
    - `export_m4b(book_id)` with chapter metadata and cover art.
  - **Verification:** `pytest tests/test_audio_master.py` generates a playable `.m4a` + `sync.json`, replaces line #2 with a longer WAV, re-stitches, and asserts all subsequent `start_ms`/`end_ms` shift by the exact millisecond delta.

- [x] **T3.3 — FastAPI Endpoints & ARQ Async Workers**
  - **Scope:** Implement all REST routes in Section 8 (`voices`, `books`, `cast`, `render`, `playback`, `lines/{id}/regenerate`, `webhooks/runpod`) and ARQ background tasks (`book_direct`, `chapter_render` with Chapter 1 priority, `line_regen`, `m4b_export`). Export OpenAPI JSON to `shared/schemas/openapi.json`.
  - **Verification:** FastAPI `TestClient` end-to-end integration test runs: Upload EPUB → Direct → Approve Cast → Mock Render Ch. 1 → Fetch Playback + Sync JSON → Regenerate Line #3 → Verify updated timestamps.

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

- [x] **T4.4 — Full-Screen Synced Reader Player (`Cover` | `Text` Mode)**
  - **Scope:** Build Player modal using `FlashList` + `useProgress(0.2)` binary search:
    - Active line `Active Line Fill` highlight + smooth scroll to `viewPosition: 0.35`
    - Fiction speaker headers + 3 px colored accent bar on turns
    - Pause auto-scroll on manual drag + floating `↓ Sync to audio` pill
    - Single-tap line to `seekTo(start_ms / 1000)`
    - Long-press (500 ms + haptic) `Fix This Line` bottom sheet wired to `PATCH /v1/lines/{line_id}/regenerate`.
  - **Verification:** Player stays synced with mock chapter audio, yields cleanly to user scroll, seeks accurately on tap, and refreshes text/audio after line regeneration.

---

## Phase 5: Tab 1 (`Voices` Sandbox) & Tab 2 (`Studio` Directing & Casting)

- [x] **T5.1 — `Voices` Grid, Filter Chips & Audio Preview**
  - **Scope:** Build Tab 1 grid/list, filter chips (`All`, `My Voices`, `Trained`, `Cantonese`, `English`, `Mandarin`, `Male`, `Female`, `Young`, `Mature`), 1-tap sample playback, and training progress pills.
  - **Verification:** Filtering and in-card preview playback work smoothly with seeded starter voices.

- [x] **T5.2 — `+ New Voice` Recorder/Uploader & Auto-Tag Review Sheet**
  - **Scope:** Build in-app audio recorder (with EN/ZH/Cantonese teleprompter + live level meter) and file uploader → presigned R2 upload → instant editable `Qwen3.8-Omni-Flash` profile chips → `Save as Zero-Shot` or `Train Fine-Tuned Voice`.
  - **Verification:** Recording/uploading triggers auto-tag review and saves edited tags to Postgres.

- [x] **T5.3 — Voice Detail & 5-Slot Emotion Reference Bank**
  - **Scope:** Build Emotion Reference Bank UI (`Neutral`, `Warm`, `Tense`, `Sad`, `Excited`) with waveform trimmer (slice 4–8s clips from uploaded audio), reference text input, and `"Test Sentence"` preview box.
  - **Verification:** Trimmed emotion clips upload to R2 and persist under `voice_emotion_clips`.

- [x] **T5.4 — `Studio` Import Sheet & Live Directing Queue**
  - **Scope:** Build Tab 2 dropzone (`expo-document-picker` for PDF/EPUB), Book Settings Sheet (Mode, Cantonese Register, Pacing/Cast Scope, cost/time estimate), and live Supabase Realtime progress queue.
  - **Verification:** Uploading a test EPUB displays live transitions (`Parsing → Directing → Ready to Cast`).

- [x] **T5.5 — Signature `Cast & Script` Review Screen**
  - **Scope:** Build Cast Sheet with pinned Narrator card, line-count-sorted Character Bio cards, Minor Characters accordion, auto-matched voice strip + 1-tap Voice Picker Bottom Sheet (`"Use My Voice"` pinned), `Script Preview` tab, and sticky `Generate Audiobook` CTA.
  - **Verification:** Swapping a character's voice persists via `PATCH` and triggers Chapter 1 priority rendering.

---

## Phase 6: Real GPT-SoVITS v2Pro on RunPod

- [x] **T6.1 — RunPod Serverless Dockerfile & Handler (`services/tts-worker`)**
  - **Scope:** Build CUDA Dockerfile baking GPT-SoVITS v2Pro base weights into the image. Write RunPod Serverless `handler.py` that loads base weights at module startup (FlashBoot-safe), dynamically pulls/caches custom `.ckpt`/`.pth` + emotion WAVs from Cloudflare R2 per request, synthesizes a batch of lines, uploads WAVs to R2, and returns hashes.
  - **Verification:** Local Python unit test mocks inference engine and verifies R2 weight caching, batch handling, and HMAC webhook payload.

- [x] **T6.2 — `RunPodGPTSoVITSProvider` Backend Integration**
  - **Scope:** Implement `services/api/app/services/tts/runpod_gptsovits.py` conforming to `TTSProvider`, dispatching chapter line batches to RunPod Serverless and handling completion webhooks. Add On-Demand Pod launcher script for custom voice fine-tuning (`POST /v1/voices/{id}/train`) that auto-uploads weights to R2 and terminates the Pod.
  - **Verification:** Integration test verifies payload formatting, retry on transient worker error, and fallback to `MockTTSProvider` when `TTS_PROVIDER=mock`.

- [ ] **T6.3 — `[HUMAN]` Deploy RunPod Serverless Endpoint & Benchmark EN/ZH/YUE**
  - **Scope:** Push Docker image to GHCR/DockerHub, deploy RunPod Serverless endpoint (24 GB L4/A5000, FlashBoot enabled), run a 10-line benchmark (EN non-fiction, ZH fiction, HK Cantonese `粵讀書面語`, HK code-switched dialogue), and verify loudness/prosody quality.
  - **Verification:** Cold start under 25s, RTF faster than 15× real-time, and clean zero-clipping output.

---

## Phase 7: Hardening, Native Audio QA & Production Launch

- [x] **T7.1 — Pre-Seed Demo Chapter & Starter Voice Pack**
  - **Scope:** Generate 6–8 starter voices and 1 pre-synced 60-second demo chapter in R2 so new users immediately experience the Synced Player on first launch.
  - **Verification:** Fresh account login shows starter voices in Tab 1 and playable demo in Tab 3.

- [ ] **T7.2 — `[HUMAN]` Physical iOS/Android Device Audio QA**
  - **Scope:** Build Expo Dev Client (`eas build`), test on physical phone: screen-lock playback, AirPods next/prev track, phone call interruption recovery, offline `.m4b` airplane-mode playback, and Cantonese/English font rendering.
  - **Verification:** Zero audio dropouts across 30 minutes of locked-screen playback and chapter transitions.

- [x] **T7.3 — Deploy Production Backend & Cost Guardrails**
  - **Scope:** Deploy FastAPI + ARQ worker to Fly.io/Railway (HK/Singapore region), add per-user daily token/GPU rate limits, alert if a book exceeds $3 estimated processing cost, and verify R2 lifecycle rules for temp uploads.
  - **Verification:** Full 1-chapter real PDF/EPUB run succeeds end-to-end from mobile client to synced playback.