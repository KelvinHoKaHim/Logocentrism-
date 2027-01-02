/**
 * AUTO-GENERATED from shared/schemas/openapi.json by scripts/generate-api-types.mjs.
 * Do not edit manually; run `npm run generate:api` after backend schema changes.
 */

export interface AddVoiceSampleRequest {
  raw_r2_key: string;
}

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
  tts_engine?: "voxcpm2" | "doubao_pro" | null;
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
  description?: string | null;
  description_source?: "embedded" | "catalog" | null;
  cover_r2_key?: string | null;
  cover_url?: string | null;
  source_r2_key: string;
  source_format: "pdf" | "epub";
  mode: "fiction" | "nonfiction";
  soundscape_mode?: "clean" | "audio_drama";
  tts_engine?: "voxcpm2" | "doubao_pro";
  primary_lang: "en" | "zh" | "yue";
  cantonese_register?: "literary_yue" | "adapted_yue" | null;
  settings_json?: Record<string, unknown>;
  status: "uploaded" | "parsing" | "directing" | "awaiting_cast_review" | "rendering" | "ready" | "failed";
  progress_json?: Record<string, unknown>;
  m4b_r2_key?: string | null;
  m4b_url?: string | null;
  chapters?: Array<ChapterSummaryResponse>;
  can_delete?: boolean;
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
  bgm_stem_r2_key?: string | null;
  sync_json_r2_key?: string | null;
  duration_ms?: number | null;
}

export interface ChapterSyncManifest {
  chapter_id: string;
  chapter_index: number;
  duration_ms: number;
  soundscape_mode?: string;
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
  voice_design_prompt?: string | null;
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
  soundscape_mode?: "clean" | "audio_drama";
  tts_engine?: "voxcpm2" | "doubao_pro";
  primary_lang?: "en" | "zh" | "yue";
  cantonese_register?: "literary_yue" | "adapted_yue" | null;
  settings_json?: Record<string, unknown>;
}

export interface CreateVoiceRequest {
  id?: string | null;
  name: string;
  raw_r2_key: string;
  lang_hint?: "en" | "zh" | "yue";
  ref_text?: string;
  model_type?: "zero_shot" | "lora_voxcpm2" | "voice_design" | "doubao_preset";
}

export interface DailyUsageResponse {
  user_id: string;
  date_utc: string;
  tokens_used: number;
  token_limit: number;
  gpu_seconds_used: number;
  gpu_seconds_limit: number;
}

export interface DeleteBookResponse {
  id: string;
  deleted?: boolean;
}

export interface DeleteVoiceResponse {
  id: string;
  deleted: boolean;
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

export interface ListeningProgressItem {
  book_id: string;
  chapter_id: string;
  chapter_index: number;
  position_ms: number;
  furthest_ms: number;
  duration_ms: number;
  completed: boolean;
  updated_at: string;
}

export interface ListeningProgressResponse {
  last?: ListeningProgressItem | null;
  chapters?: Array<ListeningProgressItem>;
}

export interface ListeningProgressUpdateRequest {
  book_id: string;
  chapter_id: string;
  chapter_index: number;
  position_ms: number;
  duration_ms?: number;
  completed?: boolean;
}

export interface PlaybackResponse {
  book_id: string;
  chapter_id: string;
  chapter_index: number;
  audio_url: string;
  bgm_audio_url?: string | null;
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
  style_prompt?: string;
  emotion_slot?: "neutral" | "warm" | "tense" | "sad" | "excited" | null;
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
  style_prompt?: string | null;
  emotion_slot?: "neutral" | "warm" | "tense" | "sad" | "excited" | null;
  speed_factor?: number | null;
  pause_after_ms?: number | null;
  pronunciation_override?: string | null;
  sfx_cue?: SfxCue | Record<string, unknown> | null;
  clear_sfx?: boolean;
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
  style_prompt?: string;
  pause_after_ms: number;
  scene_bgm_mood?: string | null;
  scene_ambience?: string | null;
  sfx_cue?: SfxCue | Record<string, unknown> | null;
  pronunciation_override?: string | null;
  clip_hash?: string | null;
  start_ms?: number | null;
  end_ms?: number | null;
}

export interface SfxCue {
  sound: string;
  timing?: "before" | "after" | "under";
  intensity?: "subtle" | "medium" | "strong";
}

export interface SyncManifestLine {
  line_id: string;
  line_index: number;
  character_id: string | null;
  speaker_name: string;
  is_narrator: boolean;
  accent_color_idx: number;
  style_prompt?: string;
  display_text: string;
  start_ms: number;
  end_ms: number;
  sfx_cue?: Record<string, unknown> | null;
}

export interface UpdateCharacterVoiceRequest {
  assigned_voice_id?: string | null;
  voice_design_prompt?: string | null;
  match_reason?: string | null;
}

export interface UpdateVoiceRequest {
  name?: string | null;
  profile_json?: VoiceProfile | Record<string, unknown> | null;
  ref_text?: string | null;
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
  clip_idx?: number | null;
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
  model_type: "zero_shot" | "lora_voxcpm2" | "voice_design" | "doubao_preset";
  training_status: "ready" | "queued" | "training" | "failed";
  ref_wav_r2_key?: string | null;
  lora_r2_key?: string | null;
  lora_version?: number;
  voice_design_prompt?: string | null;
  profile_json?: Record<string, unknown>;
  sample_url?: string | null;
  dataset_clip_count?: number;
  ref_text?: string;
  created_at: string;
}

export interface VoiceSampleResponse {
  clip_idx: number;
  duration_ms: number;
  ref_text?: string;
  audio_url?: string | null;
}

export interface VoiceSamplesResponse {
  voice: VoiceResponse;
  samples?: Array<VoiceSampleResponse>;
}
