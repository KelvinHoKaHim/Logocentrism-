# Audiobook Studio — Complete Technical & Product Specification

## 1. Product Overview
A cross-platform mobile audiobook creation and playback app that converts PDF and EPUB books into expressive, studio-mastered audiobooks supporting **English (`en`)**, **Mandarin (`zh`)**, and **Hong Kong Cantonese (`yue`)**, including Hong Kong code-switching (中英夾雜).

### Core Capabilities
- **Non-Fiction Mode:** Structured narration with clear section pacing, explicit beat/header pauses, subtle stress on core claims, and optional footnote skipping.
- **Fiction Mode:** Whole-book reading before audio generation, persistent Character Bible and bios, multi-voice acting with emotion control, automatic voice casting, and user voice overrides.
- **Custom Voice Training:** Users record or upload samples, get instant automatic categorization (gender, age, accent, timbre, style), manage emotion reference clips, and fine-tune custom GPT-SoVITS v2Pro voices.
- **Synced Reading Player:** Auto-scrolling bilingual text display synchronized to exact line timestamps, with tap-to-seek and long-press single-line regeneration.

---

## 2. Antigravity Workspace Rules (`AGENTS.md` Reference)

Place these invariants in `/AGENTS.md` at the repository root so Google Antigravity enforces them automatically across every session:

1. **Source of Truth:** Always reference `@docs/APP_SPEC.md` and `@docs/TASKS.md`. Never invent field names, API routes, color hexes, or JSON shapes that conflict with this spec.
2. **One Task Per Turn:** Execute strictly one Task ID (e.g., `T2.3`) per turn, list files before editing, run verification commands, and check `[x]` only after verification passes.
3. **Mock-First Vertical Slice:** Keep `MockTTSProvider` working so every backend and mobile flow can be tested without a live NVIDIA GPU.
4. **Index-Only LLM Output:** Pre-split chapters into numbered sentences in Python. Qwen 4 Max must output `{line_index, speaker, emotion_slot, speed_factor, pause_after_ms}` — never echo full book text in JSON.
5. **No Unbounded Thinking Mode:** Qwen 4 Max runs with thinking mode **disabled** (`enable_thinking=False`) by default. Only enable it explicitly during cross-chapter alias reconciliation.
6. **Deterministic Clip Caching:** Every synthesized line WAV is keyed in Cloudflare R2 by `sha256(normalized_text | voice_id | emotion_slot | speed_factor | model_version)`.
7. **Zero-Drift Sync Manifest:** Export chapter audio as `.m4a` / `.m4b` (AAC), never VBR MP3. Whenever a single line is regenerated, re-stitch the chapter and **recompute every downstream `start_ms` and `end_ms`** in `ch_{n}_sync.json`.
8. **GPT-SoVITS v2Pro Boundaries:** Never feed raw multi-sentence paragraphs to GPT-SoVITS's internal splitter. Pass pre-chunked lines with explicit `(voice_id, emotion_ref_wav)` pairs.
9. **Stateless RunPod:** Never store permanent user files or weights solely on RunPod containers. Cloudflare R2 is the permanent store for all binaries; Supabase Postgres is the source of truth for state.

---

## 3. Monorepo Layout

```text
audiobook-studio/
├── AGENTS.md                        # Always-on Antigravity rules
├── .agents/
│   └── rules/
│       ├── backend-python.md        # Scoped Python/FastAPI rules
│       └── mobile-expo.md           # Scoped React Native/Expo rules
├── docs/
│   ├── APP_SPEC.md                  # This specification
│   └── TASKS.md                     # Task-by-task build plan (T0.1 -> T7.3)
├── apps/
│   └── mobile/                      # React Native (Expo Router) mobile client
├── services/
│   ├── api/                         # FastAPI backend, ARQ workers, Qwen Director, ffmpeg stitcher
│   └── tts-worker/                  # RunPod Serverless Dockerfile + GPT-SoVITS v2Pro handler
└── shared/
    └── schemas/                     # Shared JSON schemas / OpenAPI exports
```

---

## 4. Tech Stack & Hosting Architecture

| Layer | Technology | Hosting / Provider | Role |
|---|---|---|---|
| **Mobile Client** | React Native (Expo + Expo Router, TypeScript), `react-native-track-player`, `@shopify/flash-list` | iOS (TestFlight / App Store) & Android | 3-tab UI, background lock-screen audio, offline `.m4a`/`.m4b` playback |
| **Backend API & Workers** | Python 3.11+, FastAPI, Pydantic v2, ARQ, `pyloudnorm`, `ffmpeg` | Fly.io / Railway / VPS (HK or Singapore region) | Ingestion, LLM directing, job orchestration, audio mastering |
| **Database & Auth** | PostgreSQL + Auth + Realtime | Supabase | Users, books, chapters, scripts, Character Bible, voice metadata |
| **Job Queue** | Redis | Upstash Redis or co-located Redis | Async pipelines (directing, TTS fan-out, stitching, training) |
| **Object Storage** | S3-compatible (`boto3`) | Cloudflare R2 (Zero egress fees) | PDFs/EPUBs, custom weights, emotion WAVs, cached clips, `.m4a`/`.m4b`, sync JSON |
| **LLM Director & Casting** | **Qwen 4 Max** (Global / HK / SG endpoint) | Alibaba Cloud Model Studio | Whole-book directing, Character Bios, auto-casting, Cantonese adaptation |
| **Voice Auto-Categorizer** | **Qwen3.8-Omni-Flash** (native audio input) | Alibaba Cloud Model Studio | Auto-tagging gender, age, languages, accent, timbre, style |
| **TTS Inference** | **GPT-SoVITS v2Pro** | RunPod Serverless (24 GB L4/A5000, scale-to-zero) | Per-line speech synthesis from baked base weights + R2 custom checkpoints |
| **Voice Training** | **GPT-SoVITS v2Pro** fine-tuning | RunPod On-Demand GPU Pod (auto-terminated on upload) | 5–15 min fine-tuning on 1–10 min user recordings |

---

## 5. Ingestion, Language & AI Pipeline Specification

### 5.1 Document Parsing (PDF & EPUB)
- **EPUB:** Parse with `ebooklib` + `lxml`/`BeautifulSoup` + `chardet`. Extract spine chapters, metadata, and cover image directly.
- **Born-digital PDF:** Parse with `PyMuPDF4LLM` to recover reading order and Markdown headings.
- **Complex / Scanned / CJK Multi-Column PDF Fallback:** Route to `MinerU` or `Docling` when text density or column order checks fail.
- **Spoken Script Normalization:** Strip running headers, footers, and page numbers. Apply user setting for footnotes (`skip` vs `inline`). Normalize ambiguous numbers/abbreviations (`Dr.`, `1984`) and split chapters into numbered atomic lines (`line_index: 0..N`) before calling the LLM.

### 5.2 Language & Cantonese Rules
- **Cantonese Register Toggle (Chinese books):**
  - `literary_yue` (**粵讀書面語**): Preserves written text verbatim for formal Cantonese reading (default for Non-Fiction).
  - `colloquial_dialogue_yue` (**口語化對白**): Keeps narrator prose literary while Qwen 4 Max adapts character dialogue into natural Hong Kong spoken Cantonese (optional for Fiction).
- **HK Code-Switching (中英夾雜):** Mark mixed spans cleanly; never strip English loanwords into broken phonetic approximations.
- **Per-Book Pronunciation Dictionary (`pronunciation_rules`):** Stores manual overrides for polyphones (多音字 / 文白異讀 such as `行`, `長`, `重`, `覺`) and character names, applied immediately before TTS synthesis.

### 5.3 Qwen 4 Max Director Architecture
- **Context Caching:** Place static Director system prompt, JSON schema, and Character Bible in the prompt prefix for cache hits across chunks.
- **Thinking Mode:** Disabled (`enable_thinking=False`) for routine chunks and non-fiction; enabled only for cross-chapter alias reconciliation.
- **Fiction Mode — 3-Layer Sliding Window:**
  1. **Annotated Trailing Overlap (~300–500 tokens):** Last 10–15 lines of the prior chunk *with resolved speaker tags* (read-only) to prevent unattributed dialogue flip-flops.
  2. **Active Scene State (~100 tokens):** `{ location, pov_character, characters_present, scene_tension }`.
  3. **Rolling Plot Summary + Character Bible (~300–600 tokens):** Chapter-level compressed summary (for irony/subtext) + canonical character registry with aliases.
- **Whole-Book Pass Before Audio:** Run directing across all chapters → reconcile forward aliases (e.g., `"the stranger"` == `"Julian Vance"`) → generate final Character Bios → run single Auto-Casting call against Tab 1 Voice Profiles → pause at `awaiting_cast_review` for user approval.
- **Non-Fiction Mode — 2-Layer Anchor:**
  1. **Heading Breadcrumb:** e.g., `Ch. 4: Monetary Policy > 1970s Stagflation`.
  2. **Section Thesis + Trailing Paragraph:** Enables slower pace / stronger emphasis on core claims and brisker pace on anecdotes.

### 5.4 GPT-SoVITS v2Pro Constraints & Synthesis Rules
- **No Cross-Sentence Context:** GPT-SoVITS resets context on sentence boundaries. Never pass raw multi-sentence paragraphs to its internal splitter; synthesize one Director-chunked line at a time.
- **Zeroed BERT on EN/YUE:** Upstream GPT-SoVITS only runs Chinese BERT on Mandarin (`zh`) and passes zeros for `en` and `yue`. Compensate via:
  1. High-quality **Emotion Reference Bank** (`neutral`, `warm`, `tense`, `sad`, `excited`) of clean 4–8s WAV clips per voice.
  2. Fine-tuning custom EN/YUE flagship voices (1–10 min clean data) rather than relying purely on zero-shot cloning.
  3. Explicit `speed_factor` (`0.85`–`1.15`) and post-clip `pause_after_ms` (`200`–`1500` ms) controlled by Qwen 4 Max.

### 5.5 Audio Mastering & Zero-Drift Sync
1. **Hash Cache Check:** Compute `clip_hash = sha256(normalized_text | voice_id | emotion_slot | speed_factor | model_version)`. Reuse `clips/{clip_hash}.wav` from R2 if present.
2. **Loudness Normalization:** Normalize every WAV clip with `pyloudnorm` to **-19.0 LUFS** (EBU R128) with `-1.5 dBTP` ceiling so shouting never clips or overwhelms calm narration.
3. **Room-Tone Stitching:** Insert subtle low-level room tone (around `-65 dBFS`, not digital zero) for each line's `pause_after_ms`.
4. **Exact Sync Manifest Generation:** Measure exact sample count of each normalized WAV + pause, accumulate `start_ms` and `end_ms`, and output `ch_{n}_sync.json` alongside `ch_{n}.m4a` (AAC 64–96 kbps).
5. **Offline Export:** Package completed books into chapterized `.m4b` with embedded cover art and chapter markers via `ffmpeg` / `mutagen`.

---

## 6. Database Schema (Supabase Postgres) & R2 Storage Layout

### 6.1 Tables
- **`voices`**: `id (uuid PK)`, `user_id (uuid nullable for starter voices)`, `name`, `is_starter (bool)`, `model_type (zero_shot | finetuned_v2pro)`, `training_status (ready | queued | training | failed)`, `gpt_ckpt_r2_key`, `sovits_pth_r2_key`, `profile_json (jsonb)`, `created_at`
- **`voice_emotion_clips`**: `id (uuid PK)`, `voice_id (FK)`, `slot (neutral | warm | tense | sad | excited)`, `r2_wav_key`, `ref_text`, `ref_lang (en | zh | yue)`, `duration_ms`
- **`books`**: `id (uuid PK)`, `user_id (FK)`, `title`, `author`, `cover_r2_key`, `source_r2_key`, `source_format (pdf | epub)`, `mode (fiction | nonfiction)`, `primary_lang (en | zh | yue)`, `cantonese_register (literary_yue | colloquial_dialogue_yue)`, `settings_json (jsonb)`, `status (uploaded | parsing | directing | awaiting_cast_review | rendering | ready | failed)`, `progress_json (jsonb)`, `m4b_r2_key`, `created_at`
- **`chapters`**: `id (uuid PK)`, `book_id (FK)`, `chapter_index (int)`, `title`, `heading_path`, `rolling_summary`, `status (pending | directed | rendering | ready | failed)`, `audio_r2_key`, `sync_json_r2_key`, `duration_ms`
- **`characters`**: `id (uuid PK)`, `book_id (FK)`, `canonical_name`, `aliases (text[])`, `line_count (int)`, `is_narrator (bool)`, `bio_text`, `vocal_traits_json (jsonb)`, `assigned_voice_id (FK -> voices)`, `match_reason`
- **`script_lines`**: `id (uuid PK)`, `chapter_id (FK)`, `line_index (int)`, `display_text`, `spoken_text`, `lang_hint (en | zh | yue | mixed)`, `character_id (FK -> characters)`, `emotion_slot (neutral | warm | tense | sad | excited)`, `speed_factor (float)`, `pause_after_ms (int)`, `pronunciation_override`, `clip_hash`, `clip_r2_key`, `start_ms (int)`, `end_ms (int)`
- **`pronunciation_rules`**: `id (uuid PK)`, `book_id (FK)`, `source_term`, `replacement_text`, `lang`
- **`jobs`**: `id (uuid PK)`, `user_id`, `job_type (voice_tag | voice_train | book_direct | chapter_render | line_regen | m4b_export)`, `target_id (uuid)`, `status`, `error_message`, `created_at`, `updated_at`

### 6.2 Cloudflare R2 Key Structure
```text
uploads/{user_id}/{book_id}/source.{pdf|epub}
uploads/{user_id}/{book_id}/cover.jpg
voices/{voice_id}/raw/{clip_id}.wav
voices/{voice_id}/emotions/{slot}.wav
voices/{voice_id}/weights/gpt.ckpt
voices/{voice_id}/weights/sovits.pth
clips/{clip_hash}.wav
books/{book_id}/chapters/ch_{chapter_index:03d}.m4a
books/{book_id}/chapters/ch_{chapter_index:03d}_sync.json
books/{book_id}/export/book.m4b
```

---

## 7. Core JSON Contracts

### 7.1 Voice Profile (`Qwen3.8-Omni-Flash` Output)
```json
{
  "gender": "male",
  "age_group": "middle_aged",
  "languages_detected": ["yue", "en"],
  "accent_dialect": "Hong Kong Cantonese",
  "timbre_tags": ["deep", "warm", "slightly_raspy"],
  "delivery_style": "restrained_authoritative",
  "summary": "Mid-40s calm Hong Kong male voice suited for reflective narration or seasoned leads."
}
```

### 7.2 Index-Only Director Output (`Qwen 4 Max` per Chunk)
```json
{
  "scene_state": {
    "location": "Kowloon Pier",
    "pov_character": "Julian Vance",
    "characters_present": ["Julian Vance", "Mei"],
    "scene_tension": "high"
  },
  "new_characters": [
    {
      "canonical_name": "Julian Vance",
      "aliases": ["the stranger"],
      "traits_observed": "Mid-40s, weary, guarded"
    }
  ],
  "lines": [
    {
      "line_index": 42,
      "speaker": "Narrator",
      "emotion_slot": "neutral",
      "speed_factor": 1.0,
      "pause_after_ms": 450,
      "spoken_text_override": null
    },
    {
      "line_index": 43,
      "speaker": "Julian Vance",
      "emotion_slot": "tense",
      "speed_factor": 0.95,
      "pause_after_ms": 650,
      "spoken_text_override": "你唔使再講，我自己處理。"
    }
  ]
}
```

### 7.3 Chapter Sync Manifest (`ch_001_sync.json`)
```json
{
  "chapter_id": "uuid",
  "chapter_index": 1,
  "duration_ms": 482310,
  "lines": [
    {
      "line_id": "uuid",
      "line_index": 0,
      "character_id": "uuid",
      "speaker_name": "Narrator",
      "is_narrator": true,
      "accent_color_idx": 0,
      "emotion_slot": "neutral",
      "display_text": "Rain drummed against the ferry terminal.",
      "start_ms": 0,
      "end_ms": 3420
    }
  ]
}
```

---

## 8. REST & Realtime API Contract (FastAPI)

- **Voices:**
  - `GET /v1/voices` (filters: `lang`, `gender`, `age_group`, `model_type`)
  - `POST /v1/voices/presign-upload` → R2 presigned PUT URL
  - `POST /v1/voices` → registers voice, triggers `Qwen3.8-Omni-Flash` auto-tagging
  - `PATCH /v1/voices/{voice_id}` → edit tags/name
  - `PUT /v1/voices/{voice_id}/emotions/{slot}` → attach trimmed emotion WAV + ref text
  - `POST /v1/voices/{voice_id}/train` → launches RunPod On-Demand training job
  - `POST /v1/voices/{voice_id}/preview` → synthesizes 1 test sentence
- **Books & Studio:**
  - `POST /v1/books/presign-upload` → R2 presigned PUT URL for PDF/EPUB
  - `POST /v1/books` → creates book with settings, enqueues `book_direct`
  - `GET /v1/books/{book_id}` → status, chapters, progress
  - `GET /v1/books/{book_id}/cast` → narrator + sorted Character Bios + auto-assigned voices
  - `PATCH /v1/books/{book_id}/characters/{char_id}` → swap assigned voice
  - `GET /v1/books/{book_id}/chapters/{chapter_id}/script` → script preview lines
  - `POST /v1/books/{book_id}/render` → starts RunPod synthesis (Chapter 1 priority queue)
- **Player & Line Fixing:**
  - `GET /v1/books/{book_id}/chapters/{chapter_id}/playback` → signed/CDN URLs for `.m4a` + `sync.json`
  - `PATCH /v1/lines/{line_id}/regenerate` → updates speaker / emotion / pronunciation override, re-synthesizes 1 clip, re-stitches chapter, returns updated `sync.json` URL
  - `POST /v1/books/{book_id}/export-m4b` → builds offline `.m4b`
- **Webhooks & Realtime:**
  - `POST /v1/webhooks/runpod` → HMAC-verified callback for TTS batch / training completion
  - Supabase Realtime subscriptions on `books`, `chapters`, and `voices` tables for live UI progress bars.

---

## 9. Mobile UI/UX Specification ("Editorial Studio")

### 9.1 Design Tokens
- **Warm Paper (Light):** Canvas `#F8F6F1`, Surface `#FFFFFF`, Primary Ink `#18181B`, Muted Ink `#6B6D76`, Brand Accent `#C85A32`, Active Line Fill `#F2E8DF`.
- **Night Ink (Dark):** Canvas `#111214`, Surface `#1B1D21`, Primary Ink `#F4F4F5`, Muted Ink `#8E919B`, Brand Accent `#E07148`, Active Line Fill `#27221E`.
- **Character Accents (6 muted literary tones):** Slate Blue `#4A6FA5`, Sage `#4F7D63`, Ochre `#B38336`, Plum `#7D5A82`, Teal `#3D7A80`, Clay `#A65D4F` (+15% lightness in Dark Mode).
- **Typography:**
  - UI Chrome: `SF Pro` / `PingFang HK` (iOS), `Roboto` / `Noto Sans CJK HK` (Android).
  - Synced Reading Canvas: `New York` / `Literata` + `Songti TC` / `Noto Serif HK` (toggleable to Sans), **18–19 pt**, **`1.75×` line-height**.

### 9.2 Navigation Shell
- **3 Floating Bottom Tabs:** `Voices` (Waveform), `Studio` (Clapperboard/Sparkles), `Library` (Bookshelf).
- **Persistent Mini-Player:** Docked directly above the tab bar across all tabs whenever a book is active; shows tiny cover, book title + current line snippet, `-15s`, and `Play/Pause`. Tap expands Full-Screen Player modal.
- **First-Run Assets:** Pre-seed 6–8 tagged starter voices (EN/ZH/YUE across male/female, young/mature) and 1 pre-synced 60-second demo chapter in `Library`.

### 9.3 Tab 1 — `Voices` (Sandbox & Trainer)
- Header with `+ New` pill CTA; horizontal filter chips (`All`, `My Voices`, `Trained`, `Cantonese`, `English`, `Mandarin`, `Male`, `Female`, `Young`, `Mature`).
- Voice cards: avatar waveform ring, name, 1-tap sample play button, training status pill, auto-tag pills, emotion coverage dots (`3/5`).
- `+ New Voice` Sheet: Record in-app (with multilingual teleprompter + noise meter) or upload audio → instant `Qwen3.8-Omni-Flash` editable profile chips → `Save as Zero-Shot` or `Train Fine-Tuned Voice`.
- Voice Detail Sheet: editable tags, `"Test Sentence"` preview box, and 5-row **Emotion Reference Bank** (`Neutral [Required]`, `Warm`, `Tense`, `Sad`, `Excited`) with audio trimmer.

### 9.4 Tab 2 — `Studio` (Import, Directing & Casting)
- Top dashed dropzone (`Import PDF or EPUB`), pinned `Needs Casting` cards, and live `In-Progress Queue` (`Parsing → Directing (14/22) → Bios → Auto-Casting`).
- Import Settings Sheet: editable title/author, Mode (`Fiction` | `Non-Fiction`), Cantonese Register (`粵讀書面語` | `口語化對白`), Pacing Preset / Cast Scope, transparent cost/time estimate, CTA `Analyze & Direct Book`.
- **Cast & Script Sheet:** Toggle `Cast` | `Script Preview`. Narrator card pinned at top; Character Bio cards sorted by line count (aliases, Qwen bio, auto-matched voice + match reason + preview + 1-tap `Change` sheet with `"Use My Voice"` shortcut); Minor Characters accordion; sticky footer CTA `Generate Audiobook`.

### 9.5 Tab 3 — `Library` & Synced Player
- `Library` Shelf: filter pills, `Continue Listening` hero card, 2-column book grid with progress bar, offline badge, and background rendering ring.
- **Full-Screen Player Modal:**
  - Top bar: dismiss chevron, tappable Chapter dropdown (TOC sheet), `Cover` | `Text` segmented pill, `Aa` typography sheet.
  - `Text` Canvas: Virtualized `FlashList`. Fiction shows subtle uppercase speaker label + 3 px accent bar only on speaker turns; active line gets `Active Line Fill` and scrolls smoothly to `viewPosition: 0.35` via `useProgress(0.2)` binary search.
  - User manual scroll pauses auto-scroll and shows floating `↓ Sync to audio` pill.
  - **Tap any line:** `TrackPlayer.seekTo(start_ms / 1000)`.
  - **Long-press any line (500 ms + haptic):** Opens `Fix This Line` bottom sheet (`Reassign Speaker`, `Change Emotion`, `Override Pronunciation`, primary CTA `Re-render Line (~3s)`).
  - Bottom transport dock: scrubber bar, Speed (`0.75×`–`2.0×`), `-15s`, `Play/Pause`, `+30s`, Sleep Timer.