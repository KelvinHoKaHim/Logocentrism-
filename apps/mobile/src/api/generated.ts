/**
 * AUTO-GENERATED from shared/schemas/openapi.json by scripts/generate-api-types.mjs.
 * Do not edit manually; run `npm run generate:api` after backend schema changes.
 */

export interface BookCastResponse {
  book_id: string;
  status: "uploaded" | "parsing" | "directing" | "awaiting_cast_review" | "rendering" | "ready" | "failed";
  narrator?: CharacterCastItemResponse | null;
  characters?: Array<CharacterCastItemResponse>;
}

export interface BookCostEstimateRequest {
  char_count: number;
  line_count?: number | null;
  chapter_count?: number;
  mode?: "fiction" | "nonfiction";
}

export interface BookCostEstimateResponse {
  char_count: number;
  line_count: number;
  chapter_count: number;
  estimated_input_tokens: number;
  estimated_output_tokens: number;
  estimated_tokens: number;
  estimated_audio_seconds: number;
  estimated_gpu_seconds: number;
  estimated_llm_cost_usd: number;
  estimated_gpu_cost_usd: number;
  estimated_total_cost_usd: number;
  max_cost_threshold_usd: number;
  cost_alert: boolean;
  alert_message?: string | null;
}

export interface BookPresignRequest {
  book_id?: string | null;
  source_format: "pdf" | "epub";
  content_type?: string | null;
}

export interface BookResponse {
  id: string;
  user_id: string;
  title: string;
  author?: string | null;
  cover_r2_key?: string | null;
  cover_url?: string | null;
  source_r2_key: string;
  source_format: "pdf" | "epub";
  mode: "fiction" | "nonfiction";
  primary_lang: "en" | "zh" | "yue";
  cantonese_register?: "literary_yue" | "colloquial_dialogue_yue" | null;
  settings_json?: Record<string, unknown>;
  status: "uploaded" | "parsing" | "directing" | "awaiting_cast_review" | "rendering" | "ready" | "failed";
  progress_json?: Record<string, unknown>;
  m4b_r2_key?: string | null;
  m4b_url?: string | null;
  chapters?: Array<ChapterSummaryResponse>;
  created_at: string;
}

export interface ChapterScriptResponse {
  book_id: string;
  chapter_id: string;
  chapter_index: number;
  title: string;
  lines?: Array<ScriptLineResponse>;
}

export interface ChapterSummaryResponse {
  id: string;
  book_id: string;
  chapter_index: number;
  title: string;
  heading_path?: string | null;
  rolling_summary?: string | null;
  status: "pending" | "directed" | "rendering" | "ready" | "failed";
  audio_r2_key?: string | null;
  sync_json_r2_key?: string | null;
  duration_ms?: number | null;
}

export interface ChapterSyncManifest {
  chapter_id: string;
  chapter_index: number;
  duration_ms: number;
  lines: Array<SyncManifestLine>;
}

export interface CharacterCastItemResponse {
  id: string;
  book_id: string;
  canonical_name: string;
  aliases?: Array<string>;
  line_count: number;
  is_narrator: boolean;
  bio_text?: string | null;
  vocal_traits_json?: Record<string, unknown>;
  assigned_voice_id?: string | null;
  assigned_voice_name?: string | null;
  match_reason?: string | null;
  accent_color_idx?: number;
}

export interface CreateBookRequest {
  id?: string | null;
  title: string;
  author?: string | null;
  source_r2_key: string;
  source_format: "pdf" | "epub";
  mode?: "fiction" | "nonfiction";
  primary_lang?: "en" | "zh" | "yue";
  cantonese_register?: "literary_yue" | "colloquial_dialogue_yue" | null;
  settings_json?: Record<string, unknown>;
}

export interface CreateVoiceRequest {
  id?: string | null;
  name: string;
  raw_r2_key: string;
  lang_hint?: "en" | "zh" | "yue";
  ref_text?: string;
  model_type?: "zero_shot" | "finetuned_v2pro";
}

export interface DailyUsageResponse {
  user_id: string;
  date_utc: string;
  tokens_used: number;
  token_limit: number;
  gpu_seconds_used: number;
  gpu_seconds_limit: number;
}

export interface EmotionClipResponse {
  id: string;
  voice_id: string;
  slot: "neutral" | "warm" | "tense" | "sad" | "excited";
  r2_wav_key: string;
  audio_url?: string | null;
  ref_text: string;
  ref_lang: "en" | "zh" | "yue";
  duration_ms: number;
}

export interface ExportM4bResponse {
  book_id: string;
  m4b_r2_key: string;
  m4b_url: string;
  status: string;
}

export interface HTTPValidationError {
  detail?: Array<ValidationError>;
}

export interface PlaybackResponse {
  book_id: string;
  chapter_id: string;
  chapter_index: number;
  audio_url: string;
  sync_json_url: string;
  duration_ms: number;
  sync_manifest?: ChapterSyncManifest | null;
}

export interface PresignUploadResponse {
  upload_url: string;
  r2_key: string;
  expires_in?: number;
  resource_id: string;
}

export interface PreviewVoiceRequest {
  text: string;
  lang?: "en" | "zh" | "yue";
  emotion_slot?: "neutral" | "warm" | "tense" | "sad" | "excited";
  speed_factor?: number;
}

export interface PreviewVoiceResponse {
  voice_id: string;
  clip_hash: string;
  audio_url: string;
  cache_hit: boolean;
}

export interface PronunciationRuleRequest {
  source_term: string;
  replacement_text: string;
  lang?: "en" | "zh" | "yue" | "mixed";
}

export interface PronunciationRuleResponse {
  id: string;
  book_id: string;
  source_term: string;
  replacement_text: string;
  lang: "en" | "zh" | "yue" | "mixed";
}

export interface RegenerateLineRequest {
  character_id?: string | null;
  emotion_slot?: "neutral" | "warm" | "tense" | "sad" | "excited" | null;
  speed_factor?: number | null;
  pause_after_ms?: number | null;
  pronunciation_override?: string | null;
}

export interface RegenerateLineResponse {
  line: ScriptLineResponse;
  chapter_id: string;
  audio_url: string;
  sync_json_url: string;
  duration_ms: number;
  sync_manifest: ChapterSyncManifest;
}

export interface RunPodWebhookResponse {
  accepted: boolean;
  job_id?: string | null;
  status: string;
}

export interface ScriptLineResponse {
  id: string;
  chapter_id: string;
  line_index: number;
  display_text: string;
  spoken_text: string;
  lang_hint: "en" | "zh" | "yue" | "mixed";
  character_id?: string | null;
  speaker_name?: string;
  is_narrator?: boolean;
  emotion_slot: "neutral" | "warm" | "tense" | "sad" | "excited";
  speed_factor: number;
  pause_after_ms: number;
  pronunciation_override?: string | null;
  clip_hash?: string | null;
  start_ms?: number | null;
  end_ms?: number | null;
}

export interface SyncManifestLine {
  line_id: string;
  line_index: number;
  character_id: string | null;
  speaker_name: string;
  is_narrator: boolean;
  accent_color_idx: number;
  emotion_slot: string;
  display_text: string;
  start_ms: number;
  end_ms: number;
}

export interface UpdateCharacterVoiceRequest {
  assigned_voice_id: string;
  match_reason?: string | null;
}

export interface UpdateVoiceRequest {
  name?: string | null;
  profile_json?: VoiceProfile | Record<string, unknown> | null;
}

export interface UpsertEmotionClipRequest {
  r2_wav_key: string;
  ref_text?: string;
  ref_lang?: "en" | "zh" | "yue";
  duration_ms?: number;
  trim_start_ms?: number | null;
  trim_end_ms?: number | null;
}

export interface ValidationError {
  loc: Array<string | number>;
  msg: string;
  type: string;
  input?: unknown;
  ctx?: Record<string, unknown>;
}

export interface VoicePresignRequest {
  voice_id?: string | null;
  filename?: string;
  content_type?: string;
}

export interface VoiceProfile {
  gender?: "male" | "female" | "neutral";
  age_group?: "young" | "middle_aged" | "mature";
  languages_detected?: Array<"en" | "zh" | "yue">;
  accent_dialect?: string;
  timbre_tags?: Array<string>;
  delivery_style?: string;
  summary?: string;
}

export interface VoiceResponse {
  id: string;
  user_id?: string | null;
  name: string;
  is_starter: boolean;
  model_type: "zero_shot" | "finetuned_v2pro";
  training_status: "ready" | "queued" | "training" | "failed";
  gpt_ckpt_r2_key?: string | null;
  sovits_pth_r2_key?: string | null;
  profile_json?: Record<string, unknown>;
  emotion_clips?: Array<EmotionClipResponse>;
  sample_url?: string | null;
  created_at: string;
}
