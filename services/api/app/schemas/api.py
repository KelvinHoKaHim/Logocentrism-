"""Pydantic v2 request and response schemas for all Section 8 REST endpoints (T3.3)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.services.audio_master import ChapterSyncManifest
from app.services.director.schemas import SfxCue
from app.services.voice_tagger import VoiceProfile

LangCode = Literal["en", "zh", "yue"]
EmotionSlot = Literal["neutral", "warm", "tense", "sad", "excited"]
LangHint = Literal["en", "zh", "yue", "mixed"]
ModelType = Literal["zero_shot", "lora_voxcpm2", "voice_design", "doubao_preset"]
TrainingStatus = Literal["ready", "queued", "training", "failed"]
BookMode = Literal["fiction", "nonfiction"]
SoundscapeMode = Literal["clean", "audio_drama"]
TtsEngine = Literal["voxcpm2", "doubao_pro"]
SourceFormat = Literal["pdf", "epub"]
CantoneseRegister = Literal["literary_yue", "adapted_yue"]
BookStatus = Literal[
    "uploaded",
    "parsing",
    "directing",
    "awaiting_cast_review",
    "rendering",
    "ready",
    "failed",
]
ChapterStatus = Literal["pending", "directed", "rendering", "ready", "failed"]


# ---------------------------------------------------------------------------
# Presign & Shared
# ---------------------------------------------------------------------------


class PresignUploadResponse(BaseModel):
    upload_url: str
    r2_key: str
    expires_in: int = 900
    resource_id: uuid.UUID


class JobResponse(BaseModel):
    id: uuid.UUID
    job_type: str
    target_id: uuid.UUID
    status: str
    error_message: str | None = None


# ---------------------------------------------------------------------------
# Voices
# ---------------------------------------------------------------------------


class VoicePresignRequest(BaseModel):
    voice_id: uuid.UUID | None = None
    filename: str = "sample.wav"
    content_type: str = "audio/wav"
    clip_idx: int | None = Field(default=None, ge=0, le=49)


class EmotionClipResponse(BaseModel):
    id: uuid.UUID
    voice_id: uuid.UUID
    slot: EmotionSlot
    r2_wav_key: str
    audio_url: str | None = None
    ref_text: str
    ref_lang: LangCode
    duration_ms: int


class VoiceResponse(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID | None = None
    name: str
    is_starter: bool
    model_type: ModelType
    training_status: TrainingStatus
    ref_wav_r2_key: str | None = None
    lora_r2_key: str | None = None
    lora_version: int = 0
    voice_design_prompt: str | None = None
    profile_json: dict[str, Any] = Field(default_factory=dict)
    sample_url: str | None = None
    dataset_clip_count: int = 0
    ref_text: str = ""
    created_at: datetime


class CreateVoiceRequest(BaseModel):
    id: uuid.UUID | None = None
    name: str = Field(min_length=1, max_length=120)
    raw_r2_key: str
    lang_hint: LangCode = "yue"
    ref_text: str = ""
    model_type: ModelType = "zero_shot"


class UpdateVoiceRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    profile_json: VoiceProfile | dict[str, Any] | None = None
    ref_text: str | None = None


class DeleteVoiceResponse(BaseModel):
    id: uuid.UUID
    deleted: bool


class VoiceSampleResponse(BaseModel):
    clip_idx: int
    duration_ms: int
    ref_text: str = ""
    audio_url: str | None = None


class VoiceSamplesResponse(BaseModel):
    voice: VoiceResponse
    samples: list[VoiceSampleResponse] = Field(default_factory=list)


class AddVoiceSampleRequest(BaseModel):
    raw_r2_key: str


class UpsertEmotionClipRequest(BaseModel):
    r2_wav_key: str
    ref_text: str = ""
    ref_lang: LangCode = "en"
    duration_ms: int = Field(default=6000, gt=0)
    trim_start_ms: int | None = Field(default=None, ge=0)
    trim_end_ms: int | None = Field(default=None, gt=0)


class PreviewVoiceRequest(BaseModel):
    text: str = Field(min_length=1, max_length=300)
    lang: LangCode = "en"
    style_prompt: str = "(calm, measured, natural)"
    emotion_slot: EmotionSlot | None = None
    speed_factor: float = Field(default=1.0, ge=0.85, le=1.15)


class PreviewVoiceResponse(BaseModel):
    voice_id: uuid.UUID
    clip_hash: str
    audio_url: str
    cache_hit: bool


# ---------------------------------------------------------------------------
# Books, Cast, Script & Pronunciation Rules
# ---------------------------------------------------------------------------


class BookPresignRequest(BaseModel):
    book_id: uuid.UUID | None = None
    source_format: SourceFormat
    content_type: str | None = None


class CreateBookRequest(BaseModel):
    id: uuid.UUID | None = None
    title: str = Field(min_length=1, max_length=250)
    author: str | None = None
    source_r2_key: str
    source_format: SourceFormat
    mode: BookMode = "fiction"
    soundscape_mode: SoundscapeMode = "clean"
    tts_engine: TtsEngine = "voxcpm2"
    primary_lang: LangCode = "en"
    cantonese_register: CantoneseRegister | None = "literary_yue"
    settings_json: dict[str, Any] = Field(default_factory=dict)


class ChapterSummaryResponse(BaseModel):
    id: uuid.UUID
    book_id: uuid.UUID
    chapter_index: int
    title: str
    heading_path: str | None = None
    rolling_summary: str | None = None
    status: ChapterStatus
    audio_r2_key: str | None = None
    bgm_stem_r2_key: str | None = None
    sync_json_r2_key: str | None = None
    duration_ms: int | None = None


class BookResponse(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    title: str
    author: str | None = None
    description: str | None = None
    description_source: Literal["embedded", "catalog"] | None = None
    cover_r2_key: str | None = None
    cover_url: str | None = None
    source_r2_key: str
    source_format: SourceFormat
    mode: BookMode
    soundscape_mode: SoundscapeMode = "clean"
    tts_engine: TtsEngine = "voxcpm2"
    primary_lang: LangCode
    cantonese_register: CantoneseRegister | None = None
    settings_json: dict[str, Any] = Field(default_factory=dict)
    status: BookStatus
    progress_json: dict[str, Any] = Field(default_factory=dict)
    m4b_r2_key: str | None = None
    m4b_url: str | None = None
    chapters: list[ChapterSummaryResponse] = Field(default_factory=list)
    can_delete: bool = False
    created_at: datetime


class DeleteBookResponse(BaseModel):
    id: uuid.UUID
    deleted: bool = True


class CharacterCastItemResponse(BaseModel):
    id: uuid.UUID
    book_id: uuid.UUID
    canonical_name: str
    aliases: list[str] = Field(default_factory=list)
    line_count: int
    is_narrator: bool
    bio_text: str | None = None
    voice_design_prompt: str | None = None
    vocal_traits_json: dict[str, Any] = Field(default_factory=dict)
    assigned_voice_id: uuid.UUID | None = None
    assigned_voice_name: str | None = None
    match_reason: str | None = None
    accent_color_idx: int = 0


class BookCastResponse(BaseModel):
    book_id: uuid.UUID
    status: BookStatus
    narrator: CharacterCastItemResponse | None = None
    characters: list[CharacterCastItemResponse] = Field(default_factory=list)


class UpdateCharacterVoiceRequest(BaseModel):
    assigned_voice_id: uuid.UUID | None = None
    voice_design_prompt: str | None = None
    match_reason: str | None = None


class ScriptLineResponse(BaseModel):
    id: uuid.UUID
    chapter_id: uuid.UUID
    line_index: int
    display_text: str
    spoken_text: str
    lang_hint: LangHint
    character_id: uuid.UUID | None = None
    speaker_name: str = "Narrator"
    is_narrator: bool = True
    style_prompt: str = "(calm, measured, natural)"
    pause_after_ms: int
    scene_bgm_mood: str | None = None
    scene_ambience: str | None = None
    sfx_cue: SfxCue | dict[str, Any] | None = None
    pronunciation_override: str | None = None
    clip_hash: str | None = None
    start_ms: int | None = None
    end_ms: int | None = None


class ChapterScriptResponse(BaseModel):
    book_id: uuid.UUID
    chapter_id: uuid.UUID
    chapter_index: int
    title: str
    lines: list[ScriptLineResponse] = Field(default_factory=list)


class PronunciationRuleRequest(BaseModel):
    source_term: str = Field(min_length=1, max_length=100)
    replacement_text: str = Field(min_length=1, max_length=200)
    lang: LangHint = "yue"


class PronunciationRuleResponse(BaseModel):
    id: uuid.UUID
    book_id: uuid.UUID
    source_term: str
    replacement_text: str
    lang: LangHint


class BookCostEstimateRequest(BaseModel):
    char_count: int = Field(gt=0)
    line_count: int | None = Field(default=None, ge=0)
    chapter_count: int = Field(default=1, ge=1)
    mode: BookMode = "fiction"
    tts_engine: TtsEngine | None = None


class BookCostEstimateResponse(BaseModel):
    char_count: int
    line_count: int
    chapter_count: int
    estimated_input_tokens: int
    estimated_output_tokens: int
    estimated_tokens: int
    estimated_audio_seconds: float
    estimated_gpu_seconds: float
    estimated_llm_cost_usd: float
    estimated_gpu_cost_usd: float
    estimated_total_cost_usd: float
    max_cost_threshold_usd: float
    cost_alert: bool
    alert_message: str | None = None


class DailyUsageResponse(BaseModel):
    user_id: uuid.UUID
    date_utc: str
    tokens_used: int
    token_limit: int
    gpu_seconds_used: float
    gpu_seconds_limit: float


# ---------------------------------------------------------------------------
# Playback, Line Regeneration, M4B Export & Webhooks
# ---------------------------------------------------------------------------


class PlaybackResponse(BaseModel):
    book_id: uuid.UUID
    chapter_id: uuid.UUID
    chapter_index: int
    audio_url: str
    bgm_audio_url: str | None = None
    sync_json_url: str
    duration_ms: int
    sync_manifest: ChapterSyncManifest | None = None


class RegenerateLineRequest(BaseModel):
    character_id: uuid.UUID | None = None
    style_prompt: str | None = None
    emotion_slot: EmotionSlot | None = None
    speed_factor: float | None = Field(default=None, ge=0.85, le=1.15)
    pause_after_ms: int | None = Field(default=None, ge=200, le=1500)
    pronunciation_override: str | None = None
    sfx_cue: SfxCue | dict[str, Any] | None = None
    clear_sfx: bool = False


class RegenerateLineResponse(BaseModel):
    line: ScriptLineResponse
    chapter_id: uuid.UUID
    audio_url: str
    sync_json_url: str
    duration_ms: int
    sync_manifest: ChapterSyncManifest


class ExportM4bResponse(BaseModel):
    book_id: uuid.UUID
    m4b_r2_key: str
    m4b_url: str
    status: str


class ListeningProgressItem(BaseModel):
    book_id: uuid.UUID
    chapter_id: uuid.UUID
    chapter_index: int
    position_ms: int
    furthest_ms: int
    duration_ms: int
    completed: bool
    updated_at: datetime


class ListeningProgressResponse(BaseModel):
    last: ListeningProgressItem | None = None
    chapters: list[ListeningProgressItem] = Field(default_factory=list)


class ListeningProgressUpdateRequest(BaseModel):
    book_id: uuid.UUID
    chapter_id: uuid.UUID
    chapter_index: int = Field(ge=0)
    position_ms: int = Field(ge=0)
    duration_ms: int = Field(default=0, ge=0)
    completed: bool = False


class RunPodWebhookResponse(BaseModel):
    accepted: bool
    job_id: str | None = None
    status: str
