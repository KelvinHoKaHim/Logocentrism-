# Audiobook Studio — Extended Product & Technical Specification (v2)

## 1. Product Overview
A cross-platform mobile audiobook creation and playback app that converts PDF and EPUB books into studio-mastered audiobooks and immersive **Audio Dramas (AI多人有聲劇)** supporting **English (`en`)**, **Mandarin (`zh`)**, and **Cantonese (`yue`)**.

### Core Capabilities
- **Non-Fiction Mode (`Clean Narration`):** Structured narration with clear section pacing, explicit beat/header pauses, subtle stress on core claims, optional footnote skipping, and optional chapter intro/outro stingers.
- **Fiction Mode (`Audio Drama` or `Clean Narration`):** Whole-book reading before audio generation, persistent Character Bible and bios, multi-voice acting with natural-language stage directions, automatic voice casting, **Voice Design** for minor characters, user voice overrides, and 3-stem BGM + Ambience + Spot SFX broadcast mixing.
- **Custom Voice Sandbox & LoRA Training:** Users record or upload 1 clean clip for instant Controllable Cloning, or 5–50 clips to train a lightweight **VoxCPM 2 LoRA** adapter. A recording longer than the short zero-shot window keeps one clean ~6s reference clip and splits the remaining usable speech into several dataset samples, each with its own transcript. Uploaded voices are automatically categorized (gender, age, accent, timbre, delivery style) via `Qwen3.8-Omni-Flash`.
- **Synced Reading Player:** Auto-scrolling bilingual text display synchronized to exact line timestamps, with tap-to-seek, long-press single-line regeneration, and BGM volume/mute controls.

---

## 2. Antigravity Workspace Rules (`AGENTS.md` Reference)

Place these invariants in `/AGENTS.md` at the repository root so Google Antigravity enforces them automatically across every session:

1. **Source of Truth:** Always reference `@docs/APP_SPEC.md` and `@docs/TASKS.md`. Never invent field names, API routes, color hexes, or JSON shapes that conflict with this spec.
2. **One Task Per Turn:** Execute strictly one Task ID (e.g., `T2.4`) per turn, list files before editing, run verification commands, and check `[x]` only after verification passes.
3. **Mock-First Vertical Slice:** Keep `MockTTSProvider` working so every backend, mixer, and mobile flow can be tested without a live NVIDIA GPU.
4. **Index-Only LLM Output:** Pre-split chapters into numbered sentences in Python. Qwen 4 Max must output `{line_index, speaker, style_prompt, pause_after_ms, sfx_cue, spoken_text_override, scene_bgm_mood, scene_ambience}` — never echo full book text in JSON.
5. **No Unbounded Thinking Mode:** Qwen 4 Max runs with thinking mode **disabled** (`enable_thinking=False`) by default. Only enable it explicitly during whole-book cross-chapter alias reconciliation.
6. **Deterministic Clip Caching:** Every synthesized line WAV is keyed in Cloudflare R2 by `sha256(spoken_text | voice_id | lora_version | style_prompt | model_version)`.
7. **Zero-Drift Sync Manifest:** Export chapter audio as `.m4a` / `.m4b` (AAC), never VBR MP3. Whenever a single line is regenerated, re-stitch the chapter and **recompute every downstream `start_ms` and `end_ms`** in `ch_{n}_sync.json`.
8. **Strict SFX Budgeting:** Never allow more than 2–4 Spot SFX cues per 50 lines in Fiction, and disable BGM/SFX during dense Non-Fiction prose.
9. **Stateless RunPod:** Never store permanent user files, LoRA adapters, or audio solely on RunPod containers. Cloudflare R2 is the permanent store for all binaries; Supabase Postgres is the source of truth for state.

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
│   ├── APP_SPEC.md                  # This extended specification
│   └── TASKS.md                     # Task-by-task build plan (T0.1 -> T7.4)
├── apps/
│   └── mobile/                      # React Native (Expo Router) mobile client
├── services/
│   ├── api/                         # FastAPI backend, ARQ workers, Qwen Director, 3-stem ffmpeg mixer
│   └── tts-worker/                  # RunPod Serverless Dockerfile + Nano-vLLM-VoxCPM handler
└── shared/
    └── schemas/                     # Shared JSON schemas / OpenAPI exports
```

---

## 4. Tech Stack & Hosting Architecture

| Layer | Technology | Hosting / Provider | Role |
|---|---|---|---|
| **Mobile Client** | React Native (Expo + Expo Router, TypeScript), `react-native-track-player`, `@shopify/flash-list` | iOS (TestFlight / App Store) & Android | 3-tab UI, background lock-screen audio, offline `.m4a`/`.m4b` playback |
| **Backend API & Workers** | Python 3.11+, FastAPI, Pydantic v2, ARQ, `pyloudnorm`, `ffmpeg` | Fly.io / Railway / VPS (HK or Singapore region) | Ingestion, LLM directing, soundscape planning, 3-stem audio mastering |
| **Database & Auth** | PostgreSQL + Auth + Realtime | Supabase | Users, books, chapters, scripts, Character Bible, voice & sound vault metadata |
| **Job Queue** | Redis | Upstash Redis or co-located Redis | Async pipelines (directing, TTS fan-out, mixing, LoRA training) |
| **Object Storage** | S3-compatible (`boto3`) | Cloudflare R2 (Zero egress fees) | PDFs/EPUBs, reference WAVs, VoxCPM LoRAs, Sound Vault (BGM/Ambience/SFX), cached clips, `.m4a`/`.m4b`, sync JSON |
| **LLM Director & Casting** | **Qwen 4 Max** (Global / HK / SG endpoint) | Alibaba Cloud Model Studio | Whole-book directing, Character Bios, auto-casting, Cantonese phrasing adaptation, BGM/SFX cueing |
| **Voice Auto-Categorizer** | **Qwen3.8-Omni-Flash** (native audio input) | Alibaba Cloud Model Studio | Auto-tagging gender, age, languages, accent, timbre, delivery style |
| **Primary TTS Inference** | **VoxCPM 2 (2B, Apache 2.0)** via **`Nano-vLLM-VoxCPM`** | RunPod Serverless (24 GB L4/A5000/4090, scale-to-zero) | Unified 48 kHz EN/ZH/YUE Controllable Cloning, Voice Design, and hot-swapped LoRA inference |
| **Custom Voice Training** | **VoxCPM 2 LoRA** (`r=32`, 5–50 clips) | Dedicated RunPod Serverless training endpoint (same `:voxcpm` image, `VOXCPM_WORKER_ROLE=train`) | ~10 min LoRA fine-tuning producing tiny hot-swappable adapters |
| **Optional Cloud Pro TTS** | **Doubao Seed-TTS 3.0** (`DoubaoTTSProvider` plug-in) | Volcengine / OpenRouter API | Optional premium Mandarin drama cast toggle & quality benchmark |
| **Generative SFX Fallback** | **ElevenLabs SFX API** or **Stable Audio 3.0 / ACE-Step 1.5** | API / On-demand | Generates rare missing SFX/BGM cues once and caches them permanently in R2 |

---

## 5. Ingestion, Language & AI Pipeline Specification

### 5.1 Document Parsing (PDF & EPUB)
- **EPUB:** Parse with `ebooklib` + `lxml`/`BeautifulSoup` + `chardet`. Extract spine chapters, metadata, and cover image directly.
- **Born-digital PDF:** Parse with `PyMuPDF4LLM` to recover reading order and Markdown headings.
- **Complex / Scanned / CJK Multi-Column PDF Fallback:** Route to `MinerU` or `Docling` when text density or column order checks fail.
- **Spoken Script Normalization:** Strip running headers, footers, and page numbers. Apply user setting for footnotes (`skip` vs `inline`). Split chapters into numbered atomic lines (`line_index: 0..N`) before calling Qwen 4 Max.

### 5.2 Language & Cantonese Rules (Tuned for VoxCPM 2)
- **Cantonese Dialect Locking:** VoxCPM 2 stays locked in Cantonese when given natural Cantonese phrasing rather than pure Mandarin syntax.
  - **`adapted_yue` (Default for Cantonese):** Qwen 4 Max preserves original `display_text` on screen while lightly adapting Mandarin function words (`的/了/在/他/沒有/什麼`) into natural Cantonese (`嘅/咗/喺/佢/冇/乜嘢`) inside `spoken_text_override`, paired with a `(广东话, ...)` style instruction.
  - **`literary_yue` (Strict Written):** Leaves `spoken_text` untouched and passes `(广东话，书面语朗读, ...)` for users who want verbatim reading.
- **Mandarin Language Locking:** VoxCPM 2 has no separate language argument. Mandarin (`zh`) lines, including titles, keep original `display_text` and pass a `(普通话, ...)` style instruction so shared Chinese/Japanese characters are read in Mandarin. The lock stays in the parenthetical control prefix and is not spoken. Cantonese keeps the existing `(广东话, ...)` lock; English styles stay unchanged.
- **Per-Book Pronunciation Dictionary (`pronunciation_rules`):** Stores manual overrides for polyphones (多音字) and proper nouns, applied immediately before TTS synthesis.

### 5.3 Qwen 4 Max Director & Sound Designer Architecture
- **Context Caching:** Place static Director system prompt, JSON schema, Sound Vault mood/ambience vocabulary, and Character Bible in the prompt prefix for cache hits across chunks.
- **Fiction soundscape matching:** `bgm_mood` and `ambience` must be catalog tags that fit the current scene. Use rain ambience only when rain is present. Leave ambience empty when no bed fits. The director emits `scene_bgm_mood` and `scene_ambience` on every directed line so music can change inside a chunk. Carry the continuing scene's music across later lines and across 25-line chunk boundaries until the scene actually changes. Do not flip the underscore for a brief mood word or a single reflective sentence. After the director chooses a scene bed, keep it through later color-mood lines until the scene or dramatic situation changes. A dramatic bed lasts through that dramatic scene, then yields when the director stays on a different fitting bed for a sustained stretch. A BGM bed must last long enough to underscore a scene. If a proposed bed lasts only a few lines, keep the surrounding scene bed instead of inserting a short sting.
- **Thinking Mode:** Disabled (`enable_thinking=False`) for routine chunks and non-fiction; enabled only for cross-chapter alias reconciliation.
- **Fiction Mode — 3-Layer Sliding Window:**
  1. **Annotated Trailing Overlap (~300–500 tokens):** Last 10–15 lines of the prior chunk *with resolved speaker tags* (read-only).
  2. **Active Scene State (~150 tokens):** `{ location, pov_character, characters_present, scene_tension, active_bgm_mood, active_ambience }`.
  3. **Rolling Plot Summary + Character Bible (~300–600 tokens):** Chapter-level compressed summary + canonical character registry with aliases.
- **Whole-Book Pass Before Audio:** Direct all chapters → reconcile forward aliases (e.g., `"the stranger"` == `"Julian Vance"`) → generate final Character Bios + vocal design prompts → run single Auto-Casting call against Tab 1 Voice Profiles (falling back to **VoxCPM 2 Voice Design** for minor characters) → pause at `awaiting_cast_review`.
- **Non-Fiction Mode — 2-Layer Anchor:** Heading Breadcrumb + Section Thesis + trailing paragraph. Narration delivery stays steady across lines so VoxCPM does not change tone, pitch, or apparent speaker identity from sentence to sentence. Most lines stay unstressed and use `(calm, measured, natural)`. The director reserves mild stress for sentences or words that truly matter a lot: `(calm, measured, slight emphasis)` or `(calm, measured, slight stress on TERM)`. Emphasis is sparse, never theatrical, and never applied to every other sentence or in a regular alternating pattern. Deliberate pacing uses longer `pause_after_ms` after headings, definitions, and core takeaways. Fiction may still vary `style_prompt` for character-appropriate delivery.

### 5.4 Unified TTS Engine: VoxCPM 2 (with Optional Doubao Plug-in)
- **Three Synthesis Modes on One Model:**
  1. **Controllable Voice Cloning (Zero-Shot):** Pass 1 clean 5–30s `reference_wav_path` (no transcript required) + natural-language `style_prompt` in parentheses from Qwen 4 Max.
  2. **Custom Trained LoRA:** Load the user's lightweight LoRA adapter (`voices/{voice_id}/lora/adapter.safetensors`) onto the warm base model + `style_prompt`.
  3. **Voice Design (Minor Characters):** Pass `voice_design_prompt` (e.g., `(an elderly, raspy tavern keeper, slow cadence)`) directly from the Character Bio—zero reference audio needed.
- **Optional `DoubaoTTSProvider`:** Conforms to the same `TTSProvider` interface via API (Volcengine/OpenRouter), selectable per book in Studio settings as `"Studio Cast (Cloud Pro)"` for Mandarin fiction.

### 5.5 Audio Drama 3-Stem Broadcast Mixing & Zero-Drift Sync
When `soundscape_mode == "audio_drama"`, `audio_master.py` mixes three stems per chapter:

1. **Stem 1 — Voice (Foreground):**
   - Check R2 `clips/{clip_hash}.wav` cache; synthesize missing lines via `TTSProvider`.
   - Normalize every clip with `pyloudnorm` to **-19.0 LUFS** (`-1.5 dBTP` ceiling).
   - Apply gentle broadcast EQ (`highpass=f=80` to clear rumble + subtle `+1.5 dB` warmth shelf around `120–180 Hz` on narrators) and light dynamic compression.
   - Insert subtle room tone (`-65 dBFS`) for each line's `pause_after_ms`.
   - **Exact Sync Manifest:** Sum exact sample durations of every voice clip + pause (including any extended pause for `before`/`after` SFX) and write `ch_{n}_sync.json`.
2. **Stem 2 — Spot SFX (Timed Accents):**
   - Resolve `sfx_cue.sound` against the **Curated R2 Sound Vault** (200–300 tagged CC0 foley clips via semantic match). If missing and generative fallback is enabled, generate once via ElevenLabs SFX / Stable Audio 3.0 and cache permanently at `sound_vault/sfx/{canonical_tag}.wav`.
   - `before` / `after` cues sit inside the inter-line pause (auto-extending pause if needed); `under` cues mix softly at `-12 to -16 dB` below voice.
3. **Stem 3 — BGM & Ambience Bed (Smooth Ducking):**
   - Pull looping beds from R2 (`sound_vault/bgm/{mood}.wav` and `sound_vault/ambience/{env}.wav` — 30–50 curated royalty-free loops + 30–40 CC0 ambience beds).
   - Apply **3–5 second `afade` / `acrossfade`** transitions at every scene boundary (never hard-cut music).
   - Apply `ffmpeg` **`sidechaincompress`** triggered by Stem 1 (Voice): BGM ducks smoothly to **-22 to -26 dB** while speaking and swells gently by `+4 to +6 dB` during pauses.
4. **Delivery & Export:**
   - Export mixed `ch_{n}.m4a` (AAC 64–96 kbps) for offline `.m4b` export and standard playback.
   - Optionally export separate `ch_{n}_voice_sfx.m4a` + `ch_{n}_bgm.m4a` stems so the mobile player can offer an instant **BGM Volume / Mute** slider without re-rendering.

---

## 6. Database Schema (Supabase Postgres) & R2 Storage Layout

### 6.1 Tables
- **`voices`**: `id (uuid PK)`, `user_id (uuid nullable for starter voices)`, `name`, `is_starter (bool)`, `model_type (zero_shot | lora_voxcpm2 | voice_design | doubao_preset)`, `training_status (ready | queued | training | failed)`, `ref_wav_r2_key`, `lora_r2_key`, `lora_version (int)`, `voice_design_prompt`, `profile_json (jsonb)`, `created_at`
- **`books`**: `id (uuid PK)`, `user_id (FK)`, `title`, `author`, `description`, `description_source (embedded | catalog)`, `cover_r2_key`, `source_r2_key`, `source_format (pdf | epub)`, `mode (fiction | nonfiction)`, `soundscape_mode (clean | audio_drama)`, `tts_engine (voxcpm2 | doubao_pro)`, `primary_lang (en | zh | yue)`, `cantonese_register (adapted_yue | literary_yue)`, `settings_json (jsonb)`, `status (uploaded | parsing | directing | awaiting_cast_review | rendering | ready | failed)`, `progress_json (jsonb)`, `m4b_r2_key`, `created_at`
- **`chapters`**: `id (uuid PK)`, `book_id (FK)`, `chapter_index (int)`, `title`, `heading_path`, `rolling_summary`, `status (pending | directed | rendering | ready | failed)`, `audio_r2_key`, `bgm_stem_r2_key`, `sync_json_r2_key`, `duration_ms`
- **`characters`**: `id (uuid PK)`, `book_id (FK)`, `canonical_name`, `aliases (text[])`, `line_count (int)`, `is_narrator (bool)`, `bio_text`, `voice_design_prompt`, `vocal_traits_json (jsonb)`, `assigned_voice_id (FK -> voices, nullable if pure voice_design)`, `match_reason`
- **`script_lines`**: `id (uuid PK)`, `chapter_id (FK)`, `line_index (int)`, `display_text`, `spoken_text`, `lang_hint (en | zh | yue)`, `character_id (FK -> characters)`, `style_prompt`, `pause_after_ms (int)`, `scene_bgm_mood`, `scene_ambience`, `sfx_cue_json (jsonb)`, `pronunciation_override`, `clip_hash`, `clip_r2_key`, `start_ms (int)`, `end_ms (int)`
- **`sound_vault_assets`**: `id (uuid PK)`, `asset_type (bgm | ambience | sfx)`, `canonical_tag`, `mood_or_category`, `r2_wav_key`, `duration_ms`, `is_generated (bool)`, `tags (text[])`
- **`pronunciation_rules`**: `id (uuid PK)`, `book_id (FK)`, `source_term`, `replacement_text`, `lang`
- **`jobs`**: `id (uuid PK)`, `user_id`, `job_type (voice_tag | voice_lora_train | book_direct | chapter_render | line_regen | m4b_export)`, `target_id (uuid)`, `status`, `error_message`, `created_at`, `updated_at`
- **`listening_progress`**: `id (uuid PK)`, `user_id`, `book_id (FK)`, `chapter_id (FK)`, `chapter_index (int)`, `position_ms (int)`, `furthest_ms (int)`, `duration_ms (int)`, `completed (bool)`, `updated_at`. Unique on `(user_id, chapter_id)`. Stores each signed-in user's last position and furthest listened point per chapter. The most recently updated row is the global resume pointer (book, chapter, and position).

### 6.2 Cloudflare R2 Key Structure
```text
uploads/{user_id}/{book_id}/source.{pdf|epub}
uploads/{user_id}/{book_id}/cover.jpg
voices/{voice_id}/ref.wav
voices/{voice_id}/dataset/{clip_idx:03d}.wav
voices/{voice_id}/lora/v{version}/adapter.safetensors
sound_vault/bgm/{mood}.wav
sound_vault/ambience/{env}.wav
sound_vault/sfx/{canonical_tag}.wav
clips/{clip_hash}.wav
books/{book_id}/chapters/ch_{chapter_index:03d}.m4a
books/{book_id}/chapters/ch_{chapter_index:03d}_bgm.m4a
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
  "languages_detected": ["yue", "zh", "en"],
  "accent_dialect": "Cantonese",
  "timbre_tags": ["deep", "warm", "steady"],
  "delivery_style": "restrained_authoritative",
  "summary": "Mid-40s calm male voice suited for reflective narration or seasoned leads."
}
```

### 7.2 Index-Only Director + Soundscape Output (`Qwen 4 Max` per Chunk)
```json
{
  "scene_state": {
    "location": "Rainy Wharf",
    "pov_character": "Julian Vance",
    "characters_present": ["Julian Vance", "Mei"],
    "scene_tension": "high",
    "bgm_mood": "noir_tension",
    "ambience": "rain_on_window"
  },
  "new_characters": [
    {
      "canonical_name": "Julian Vance",
      "aliases": ["the stranger"],
      "traits_observed": "Mid-40s, weary, guarded",
      "voice_design_prompt": "mid-40s weary male voice, low pitch, restrained and dry"
    }
  ],
  "lines": [
    {
      "line_index": 42,
      "speaker": "Narrator",
      "style_prompt": "(calm, atmospheric, measured pace)",
      "pause_after_ms": 500,
      "sfx_cue": { "sound": "heavy wooden door creaking open", "timing": "after", "intensity": "subtle" },
      "spoken_text_override": null,
      "scene_bgm_mood": "noir_tension",
      "scene_ambience": "rain_on_window"
    },
    {
      "line_index": 43,
      "speaker": "Julian Vance",
      "style_prompt": "(广东话, low tense whisper, slightly faster)",
      "pause_after_ms": 650,
      "sfx_cue": null,
      "spoken_text_override": "你唔使再講，我自己處理。",
      "scene_bgm_mood": "noir_tension",
      "scene_ambience": "rain_on_window"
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
  "soundscape_mode": "audio_drama",
  "lines": [
    {
      "line_id": "uuid",
      "line_index": 0,
      "character_id": "uuid",
      "speaker_name": "Narrator",
      "is_narrator": true,
      "accent_color_idx": 0,
      "style_prompt": "(calm, atmospheric, measured pace)",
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
  - `POST /v1/voices` → registers voice, triggers `Qwen3.8-Omni-Flash` auto-tagging, stores a short zero-shot `ref.wav`, and writes one dataset clip per usable speech sample split from a long upload
  - `PATCH /v1/voices/{voice_id}` → edit tags/name and the neutral clip `ref_text` on a user-created voice. Starter voices cannot be edited.
  - `DELETE /v1/voices/{voice_id}` → owner-only delete of a user-created voice, its samples, and stored files. Starter voices, books, and other users' voices stay unchanged.
  - `GET /v1/voices/{voice_id}/samples` → list dataset samples for a user-created voice
  - `POST /v1/voices/{voice_id}/samples` → add an uploaded sample; long audio is split into several transcribed clips when the audio allows it
  - `DELETE /v1/voices/{voice_id}/samples/{clip_idx}` → remove one dataset sample and compact the remaining clip indexes
  - Voice responses include `ref_text` from the stored neutral emotion clip so the review sheet can show the auto-transcribed reference text.
  - `POST /v1/voices/{voice_id}/train-lora` → queues a VoxCPM 2 LoRA training job on the dedicated RunPod Serverless training endpoint `RUNPOD_VOXCPM_TRAINING_ENDPOINT_ID` (requires 5–50 dataset clips; long leftover uploads are split into samples first). After samples are added or removed, the owner can retrain that voice. The training worker uploads `voices/{voice_id}/lora/v{version}/adapter.safetensors` to R2 and posts the existing HMAC webhook so `training_status` becomes `ready` or `failed`. If the training endpoint is unset, the API returns 503 unless `RUNPOD_LORA_TRAINING_BACKEND=ondemand` is set as an explicit GPU-pod fallback.
  - `POST /v1/voices/{voice_id}/preview` → synthesizes 1 test sentence with custom `style_prompt`
- **Books & Studio:**
  - `POST /v1/books/presign-upload` → R2 presigned PUT URL for PDF/EPUB
  - `POST /v1/books` → creates book with settings (`mode`, `soundscape_mode`, `tts_engine`, `cantonese_register`), enqueues `book_direct`
  - `GET /v1/books/{book_id}` → status, chapters, progress
  - `DELETE /v1/books/{book_id}` → owner-only delete of a non-sample book, its related records, and stored files
  - `GET /v1/books/{book_id}/cast` → narrator + sorted Character Bios + auto-assigned voices (including Voice Design assignments)
  - `PATCH /v1/books/{book_id}/characters/{char_id}` → swap assigned voice or edit `voice_design_prompt`. When chapter audio already exists, regenerate only that character's lines and re-stitch the chapters those lines belong to. Other characters keep their clips. Selecting the same assignment again does not resynthesize. Shared listening samples cannot be recast. Starter voice records and reference audio stay unchanged.
  - `GET /v1/books/{book_id}/chapters/{chapter_id}/script` → script preview lines (including BGM/SFX cues)
  - `POST /v1/books/{book_id}/render` → starts RunPod synthesis + 3-stem mixing (Chapter 1 priority queue)
- **Player & Line Fixing:**
  - `GET /v1/books/{book_id}/chapters/{chapter_id}/playback` → signed/CDN URLs for `.m4a`, optional `_bgm.m4a`, and `sync.json`
  - `GET /v1/listening/progress` → last resume pointer plus every saved chapter position for the signed-in user
  - `GET /v1/books/{book_id}/listening` → chapter listening positions for one book
  - `PUT /v1/listening/progress` → upsert `{book_id, chapter_id, chapter_index, position_ms, duration_ms, completed}`
  - `PATCH /v1/lines/{line_id}/regenerate` → updates speaker / `style_prompt` / pronunciation override / `sfx_cue`, re-synthesizes 1 clip, re-mixes chapter, returns updated `sync.json` URL
  - `POST /v1/books/{book_id}/export-m4b` → builds offline `.m4b`
- **Webhooks & Realtime:**
  - `POST /v1/webhooks/runpod` → HMAC-verified callback for VoxCPM 2 TTS batch / LoRA training completion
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
- **First-Run Assets:** Pre-seed 6–8 tagged starter voices (EN/ZH/YUE) and 1 pre-synced 60-second Audio Drama demo chapter in `Library`.

### 9.3 Tab 1 — `Voices` (Sandbox & LoRA Trainer)
- Header with `+ New` pill CTA; horizontal filter chips (`All`, `My Voices`, `LoRA Trained`, `Zero-Shot`, `Cantonese`, `English`, `Mandarin`, `Male`, `Female`, `Young`, `Mature`).
- Voice cards: avatar waveform ring, name, 1-tap sample play button, status pill (`LoRA Ready`, `Zero-Shot`, `Training 64%...`), and auto-tag pills. User-created voices also show **Edit** and **Delete**. Starter voices do not.
- **`+ New Voice` Sheet (Streamlined — No Emotion Slicing Required):**
  1. Record 1 clean 10–30s clip (with multilingual teleprompter + noise meter) or upload 1–50 audio files. A long recording keeps one clean ~6s zero-shot reference and is split into several transcribed training samples when the audio allows it.
  2. Instant editable `Qwen3.8-Omni-Flash` profile chips. Review Auto-Tags keeps the extracted reference clip playable for zero-shot preview and lists every dataset sample with its own play control, duration, and transcript.
  3. CTA: `Save as Zero-Shot (Ready Now)` or `Train VoxCPM 2 LoRA (~10 min · ~$0.20)` when ≥5 clips are provided. Training uses every dataset sample, not only the extracted reference clip.
- **Voice Detail Sheet:** Editable tags, `"Test Sentence + Style Prompt"` box (e.g., type `whispering nervously` to test Controllable Cloning live), and LoRA training status. Starter voices stay read-only.
- **Edit Voice Sheet:** For a user-created voice, rename it, preview every training sample, add samples, remove samples, and retrain after the sample set changes.

### 9.4 Tab 2 — `Studio` (Import, Directing & Casting)
- Top dashed dropzone (`Import PDF or EPUB`), pinned `Needs Casting` cards, and live `In-Progress Queue` (`Parsing → Directing (14/22) → Bios & Soundscape → Auto-Casting`). While a book is `rendering`, the queue shows the current chapter number, chapter title, and line within that chapter (`Rendering · Chapter 2 of 4 · Kowloon Pier · Line 14 of 48`) instead of the directing pipeline text.
- **`progress_json` while rendering:** `stage`, `chapters_done`, `chapters_total`, `current_chapter_index`, `current_chapter_title`, `current_chapter_id`, `current_line_index`, `lines_done`, `lines_total`, `book_lines_done`, `book_lines_total`, `phase` (`synthesizing` | `mixing`), `stage_started_at`, and `estimated_render_seconds` when a prior cost estimate exists. These fields are committed as each line clip finishes so polling clients can see the live position before the book is ready.
- **`progress_json` while directing:** `stage`, `chapters_done`, `chapters_total`, `current_chapter_index`, `current_chapter_title`, `current_line_index`, `lines_done`, `lines_total`, `book_lines_done`, `book_lines_total`, `phase` (`directing` | `reconciling`), and `stage_started_at`. Fiction directing commits after each 25-line chunk; non-fiction directing commits after each chapter. The In-Progress Queue shows a loading bar, percent complete, and remaining-time estimate from live pace when enough progress exists, otherwise `Time remaining unknown`.
- **Import Settings Sheet:** Editable title/author, Mode (`Fiction` | `Non-Fiction`), **Soundscape Mode** (`Audio Drama: BGM + SFX` | `Clean Narration`), Cantonese Register (`Adapted Cantonese` | `Literary Written`), optional **Engine Selector** (`VoxCPM 2 Standard` | `Doubao Studio Pro`), transparent cost/time estimate, CTA `Analyze & Direct Book`.
- **Cast & Script Sheet:** Toggle `Cast` | `Script Preview`. Narrator card pinned at top; Character Bio cards sorted by line count (aliases, Qwen bio, auto-matched Tab 1 voice OR `Auto Voice Design` badge + match reason + preview + 1-tap `Change` sheet with `"Use My Voice"` shortcut); Minor Characters accordion; `Script Preview` shows speaker badges, `style_prompt`, and `[BGM: noir_tension]` / `[SFX: door creak]` pills; sticky footer CTA `Generate Audiobook`. After a book is ready, the owner can reopen this sheet to recast one character. Preview still does not change the assignment. Choosing a different voice regenerates only that character.

### 9.5 Tab 3 — `Library` & Synced Player
- `Library` Shelf: filter pills, `Continue Listening` hero card, 2-column book grid with progress bar, offline badge, and background rendering ring. Cards for books that are still directing or rendering show the same live position text as Studio. The Continue Listening **Resume** button restores the last book, chapter, and position. If that chapter was fully read, playback starts at the beginning of the chapter.
- **Book Detail:** Selecting a book opens a detail page first, showing title, author, cover (when available), description, and a chapter selector. Chapters with `status == ready` can be opened in the player. Chapters that are not yet rendered stay gray and cannot be selected. Each chapter card shows an `XX% Read` indicator from the furthest listened point. A fully read chapter also shows a check mark inside a circle. Opening a chapter starts playback from the last position in that chapter, or from the beginning when the chapter was fully read. The chapter list scrolls to the last listened chapter, or to the first chapter when the book was never read. Description and cover come from the uploaded file when present; otherwise the backend looks up a matching public catalog record by title/author and leaves the field empty when none is found. Catalog descriptions are labeled as catalog copy, never as the book's own text. Existing covers are never replaced. The signed-in owner can delete a non-sample book from this page. Deletion requires two separate confirmations; cancel at either step leaves the book unchanged. Shared samples stay protected. Guests keep the same listening positions in local device storage. The owner of a non-sample book that is ready or waiting for cast review can open **Recast voices** and change one character's assignment. Already rendered audio regenerates only that character's lines.
- **Full-Screen Player Modal:**
  - Top bar: dismiss chevron, tappable Chapter dropdown (TOC sheet), `Cover` | `Text` segmented pill, `Aa` typography & **Audio Mix** popover (BGM Volume slider / Mute BGM toggle).
  - `Text` Canvas: Virtualized `FlashList`. Fiction shows subtle uppercase speaker label + 3 px accent bar only on speaker turns; active line gets `Active Line Fill` and scrolls smoothly to `viewPosition: 0.35` via `useProgress(0.2)` binary search.
  - User manual scroll pauses auto-scroll and shows floating `↓ Sync to audio` pill.
  - **Tap any line:** `TrackPlayer.seekTo(start_ms / 1000)`.
  - **Long-press any line (500 ms + haptic):** Opens `Fix This Line` bottom sheet (`Reassign Speaker`, `Edit Style / Emotion Prompt`, `Override Pronunciation`, `Toggle/Remove SFX`, primary CTA `Re-render Line (~3s)`).
  - Bottom transport dock: scrubber bar, Speed (`0.75×`–`2.0×`), Sleep Timer, previous chapter, `-15s`, `Play/Pause`, `+30s`, and next chapter. When a chapter finishes, playback continues with the next chapter in book order. The last chapter stops at the end. Previous chapter is unavailable on the first chapter; next chapter is unavailable on the last chapter. Manual chapter selection from the table of contents loads the chapter at its saved position without starting playback. Chapter cards on the book page start playback from the saved position.