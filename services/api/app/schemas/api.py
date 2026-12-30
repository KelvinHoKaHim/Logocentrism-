"""Pydantic v2 request and response schemas for all Section 8 REST endpoints (T3.3)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.services.audio_master import ChapterSyncManifest
from app.services.director.schemas import EmotionSlot
from app.services.voice_tagger import VoiceProfile

LangCode = Literal["en", "zh", "yue"]
LangHint = Literal["en", "zh", "yue", "mixed"]
ModelType = Literal["zero_shot", "finetuned_v2pro"]
TrainingStatus = Literal["ready", "queued", "training", "failed"]
BookMode = Literal["fiction", "nonfiction"]
SourceFormat = Literal["pdf", "epub"]
CantoneseRegister = Literal["literary_yue", "colloquial_dialogue_yue"]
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
    gpt_ckpt_r2_key: str | None = None
    sovits_pth_r2_key: str | None = None
    profile_json: dict[str, Any] = Field(default_factory=dict)
    emotion_clips: list[EmotionClipResponse] = Field(default_factory=list)
    sample_url: str | None = None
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
    emotion_slot: EmotionSlot = "neutral"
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
    sync_json_r2_key: str | None = None
    duration_ms: int | None = None


class BookResponse(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    title: str
    author: str | None = None
    cover_r2_key: str | None = None
    cover_url: str | None = None
    source_r2_key: str
    source_format: SourceFormat
    mode: BookMode
    primary_lang: LangCode
    cantonese_register: CantoneseRegister | None = None
    settings_json: dict[str, Any] = Field(default_factory=dict)
    status: BookStatus
    progress_json: dict[str, Any] = Field(default_factory=dict)
    m4b_r2_key: str | None = None
    m4b_url: str | None = None
    chapters: list[ChapterSummaryResponse] = Field(default_factory=list)
    created_at: datetime


class CharacterCastItemResponse(BaseModel):
    id: uuid.UUID
    book_id: uuid.UUID
    canonical_name: str
    aliases: list[str] = Field(default_factory=list)
    line_count: int
    is_narrator: bool
    bio_text: str | None = None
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
    assigned_voice_id: uuid.UUID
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
    emotion_slot: EmotionSlot
    speed_factor: float
    pause_after_ms: int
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
    sync_json_url: str
    duration_ms: int
    sync_manifest: ChapterSyncManifest | None = None


class RegenerateLineRequest(BaseModel):
    character_id: uuid.UUID | None = None
    emotion_slot: EmotionSlot | None = None
    speed_factor: float | None = Field(default=None, ge=0.85, le=1.15)
    pause_after_ms: int | None = Field(default=None, ge=200, le=1500)
    pronunciation_override: str | None = None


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


class RunPodWebhookResponse(BaseModel):
    accepted: bool
    job_id: str | None = None
    status: str
