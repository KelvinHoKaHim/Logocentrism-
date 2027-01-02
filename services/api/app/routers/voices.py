"""Voice sandbox and trainer REST endpoints (docs/APP_SPEC.md Section 8)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth import get_current_user_id, get_optional_user_id
from app.config import Settings, get_settings
from app.db.demo_seed import seed_starter_voice_assets
from app.db.models import Job, Voice, VoiceEmotionClip
from app.db.session import get_db_session
from app.schemas.api import (
    AddVoiceSampleRequest,
    CreateVoiceRequest,
    DeleteVoiceResponse,
    EmotionClipResponse,
    PresignUploadResponse,
    PreviewVoiceRequest,
    PreviewVoiceResponse,
    UpdateVoiceRequest,
    UpsertEmotionClipRequest,
    VoicePresignRequest,
    VoiceResponse,
    VoiceSampleResponse,
    VoiceSamplesResponse,
)
from app.services.guardrails import (
    enforce_daily_gpu_limit,
    enforce_daily_token_limit,
    record_user_usage,
)
from app.services.storage import (
    StorageBackend,
    count_voice_dataset_clips,
    voice_dataset_clip_key,
    voice_dataset_transcript_key,
    voice_emotion_key,
    voice_raw_clip_key,
)
from app.services.tts import TTSProvider
from app.services.tts.speech_prep import lock_mandarin_style, prepare_preview_text
from app.services.voice_library import (
    append_voice_samples,
    can_manage_custom_voice,
    delete_owned_voice,
    describe_voice_samples,
    remove_voice_sample,
)
from app.services.voice_tagger import transcribe_reference_clip, wav_duration_seconds
from app.tasks.arq_client import enqueue_arq_job
from app.tasks.pipeline import (
    build_voice_config,
    get_qwen_client_dep,
    get_storage_dep,
    get_tts_provider_dep,
    run_voice_tag_job,
    run_voice_train_job,
)

router = APIRouter(prefix="/v1/voices", tags=["voices"])


def _voice_ref_text(voice: Voice) -> str:
    clips = list(getattr(voice, "emotion_clips", None) or [])
    for clip in clips:
        if clip.slot == "neutral" and clip.ref_text:
            return clip.ref_text
    if clips and clips[0].ref_text:
        return clips[0].ref_text
    return ""


async def _load_voice_with_clips(session: AsyncSession, voice_id: uuid.UUID) -> Voice | None:
    return (
        await session.execute(
            select(Voice)
            .where(Voice.id == voice_id)
            .options(selectinload(Voice.emotion_clips))
        )
    ).scalar_one_or_none()


def _serialize_voice(voice: Voice, storage: StorageBackend) -> VoiceResponse:
    sample_url = None
    if voice.ref_wav_r2_key and storage.object_exists(voice.ref_wav_r2_key):
        sample_url = storage.generate_presigned_get_url(voice.ref_wav_r2_key)
    return VoiceResponse(
        id=voice.id,
        user_id=voice.user_id,
        name=voice.name,
        is_starter=voice.is_starter,
        model_type=voice.model_type,  # type: ignore[arg-type]
        training_status=voice.training_status,  # type: ignore[arg-type]
        ref_wav_r2_key=voice.ref_wav_r2_key,
        lora_r2_key=voice.lora_r2_key,
        lora_version=voice.lora_version,
        voice_design_prompt=voice.voice_design_prompt,
        profile_json=voice.profile_json,
        sample_url=sample_url,
        dataset_clip_count=count_voice_dataset_clips(storage, voice.id),
        ref_text=_voice_ref_text(voice),
        created_at=voice.created_at,
    )


@router.get("", response_model=list[VoiceResponse])
async def list_voices(
    lang: str | None = Query(default=None),
    gender: str | None = Query(default=None),
    age_group: str | None = Query(default=None),
    model_type: str | None = Query(default=None),
    mine_only: bool = Query(default=False),
    trained_only: bool = Query(default=False),
    user_id: uuid.UUID | None = Depends(get_optional_user_id),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    storage: StorageBackend = Depends(get_storage_dep),  # noqa: B008
    tts_provider: TTSProvider = Depends(get_tts_provider_dep),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> list[VoiceResponse]:
    if settings.auto_seed_demo:
        starter_rows = list(
            (
                await session.execute(
                    select(Voice)
                    .where(Voice.is_starter.is_(True))
                )
            ).scalars()
        )
        needs_seed = len(starter_rows) < 6 or any(
            not v.ref_wav_r2_key or not storage.object_exists(v.ref_wav_r2_key)
            for v in starter_rows
        )
        if needs_seed:
            await seed_starter_voice_assets(
                session,
                storage=storage,
                tts_provider=tts_provider,
                settings=settings,
            )
            await session.commit()

    if user_id is None:
        if mine_only:
            return []
        owner_filter = Voice.is_starter.is_(True)
    elif mine_only:
        owner_filter = Voice.user_id == user_id
    else:
        owner_filter = or_(Voice.is_starter.is_(True), Voice.user_id == user_id)

    stmt = (
        select(Voice)
        .where(owner_filter)
        .options(selectinload(Voice.emotion_clips))
        .order_by(Voice.is_starter.desc(), Voice.created_at.desc())
    )
    if model_type:
        stmt = stmt.where(Voice.model_type == model_type)
    elif trained_only:
        stmt = stmt.where(Voice.model_type == "lora_voxcpm2")

    voices = list((await session.execute(stmt)).scalars())
    filtered: list[VoiceResponse] = []
    for voice in voices:
        profile = voice.profile_json or {}
        if lang and lang not in (profile.get("languages_detected") or []):
            continue
        if gender and str(profile.get("gender") or "").lower() != gender.lower():
            continue
        if age_group and str(profile.get("age_group") or "").lower() != age_group.lower():
            continue
        filtered.append(_serialize_voice(voice, storage))
    return filtered


@router.post("/presign-upload", response_model=PresignUploadResponse)
async def presign_voice_upload(
    body: VoicePresignRequest,
    user_id: uuid.UUID = Depends(get_current_user_id),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    storage: StorageBackend = Depends(get_storage_dep),  # noqa: B008
) -> PresignUploadResponse:
    voice_id = body.voice_id or uuid.uuid4()
    if body.voice_id is not None:
        voice = await session.get(Voice, body.voice_id)
        if voice is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Voice not found.")
        if not can_manage_custom_voice(voice, user_id):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden.")
    if body.clip_idx is not None:
        key = voice_dataset_clip_key(voice_id, body.clip_idx)
    else:
        clip_id = uuid.uuid4()
        key = voice_raw_clip_key(voice_id, clip_id)
    upload_url = storage.generate_presigned_put_url(
        key,
        content_type=body.content_type,
        expires_in=900,
    )
    return PresignUploadResponse(
        upload_url=upload_url,
        r2_key=key,
        expires_in=900,
        resource_id=voice_id,
    )


@router.post("", response_model=VoiceResponse, status_code=status.HTTP_201_CREATED)
async def create_voice(
    body: CreateVoiceRequest,
    user_id: uuid.UUID = Depends(get_current_user_id),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    storage: StorageBackend = Depends(get_storage_dep),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> VoiceResponse:
    if not storage.object_exists(body.raw_r2_key):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Uploaded raw audio not found at key: {body.raw_r2_key}",
        )

    await enforce_daily_token_limit(session, user_id, settings, requested_tokens=1500)

    voice_id = body.id or uuid.uuid4()
    voice = Voice(
        id=voice_id,
        user_id=user_id,
        name=body.name,
        is_starter=False,
        model_type=body.model_type,
        training_status="ready",
        profile_json={},
    )
    job = Job(
        user_id=user_id,
        job_type="voice_tag",
        target_id=voice_id,
        status="queued",
    )
    session.add_all([voice, job])
    await session.flush()
    dataset_zero = voice_dataset_clip_key(voice_id, 0)
    if body.raw_r2_key != dataset_zero and storage.object_exists(body.raw_r2_key):
        storage.put_bytes(
            dataset_zero,
            storage.get_bytes(body.raw_r2_key),
            content_type="audio/wav",
        )

    if settings.job_execution_mode == "arq":
        record_user_usage(user_id, tokens=1500)
        await session.commit()
        await enqueue_arq_job(
            settings,
            "voice_tag_task",
            str(voice_id),
            body.raw_r2_key,
            body.lang_hint,
            body.ref_text,
            str(job.id),
        )
    else:
        qwen_client = get_qwen_client_dep(settings)
        await run_voice_tag_job(
            session,
            voice_id=voice_id,
            raw_r2_key=body.raw_r2_key,
            lang_hint=body.lang_hint,
            ref_text=body.ref_text,
            storage=storage,
            qwen_client=qwen_client,
            settings=settings,
            job_id=job.id,
        )
        record_user_usage(user_id, tokens=1500)
        await session.commit()

    refreshed = await _load_voice_with_clips(session, voice_id)
    if refreshed is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Voice was created but could not be reloaded.",
        )
    return _serialize_voice(refreshed, storage)


@router.patch("/{voice_id}", response_model=VoiceResponse)
async def update_voice(
    voice_id: uuid.UUID,
    body: UpdateVoiceRequest,
    user_id: uuid.UUID = Depends(get_current_user_id),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    storage: StorageBackend = Depends(get_storage_dep),  # noqa: B008
) -> VoiceResponse:
    voice = await _load_voice_with_clips(session, voice_id)
    if voice is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Voice not found.")
    if voice.is_starter:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Starter voices cannot be edited.",
        )
    if voice.user_id != user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden.")

    if body.name is not None:
        voice.name = body.name
    if body.profile_json is not None:
        if hasattr(body.profile_json, "model_dump"):
            voice.profile_json = body.profile_json.model_dump()  # type: ignore[union-attr]
        else:
            voice.profile_json = dict(body.profile_json)
    if body.ref_text is not None:
        edited_ref_text = body.ref_text.strip()
        neutral_clip = next((clip for clip in voice.emotion_clips if clip.slot == "neutral"), None)
        if neutral_clip is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Voice has no neutral reference clip to update.",
            )
        neutral_clip.ref_text = edited_ref_text
        transcript_key = voice_dataset_transcript_key(voice.id, 0)
        if edited_ref_text and (
            storage.object_exists(transcript_key)
            or storage.object_exists(voice_dataset_clip_key(voice.id, 0))
        ):
            storage.put_bytes(
                transcript_key,
                edited_ref_text.encode("utf-8"),
                content_type="text/plain",
            )
    await session.commit()
    refreshed = await _load_voice_with_clips(session, voice_id)
    if refreshed is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Voice not found.")
    return _serialize_voice(refreshed, storage)


def _voice_lang_hint(voice: Voice) -> str:
    profile = voice.profile_json or {}
    langs = profile.get("languages_detected") or []
    if langs and langs[0] in {"en", "zh", "yue"}:
        return str(langs[0])
    return "en"


def _serialize_samples(
    voice: Voice,
    storage: StorageBackend,
) -> VoiceSamplesResponse:
    samples: list[VoiceSampleResponse] = []
    for item in describe_voice_samples(storage, voice.id):
        clip_idx = int(item["clip_idx"])
        wav_key = voice_dataset_clip_key(voice.id, clip_idx)
        samples.append(
            VoiceSampleResponse(
                clip_idx=clip_idx,
                duration_ms=int(item["duration_ms"]),
                ref_text=str(item["ref_text"] or ""),
                audio_url=(
                    storage.generate_presigned_get_url(wav_key)
                    if storage.object_exists(wav_key)
                    else None
                ),
            )
        )
    return VoiceSamplesResponse(voice=_serialize_voice(voice, storage), samples=samples)


async def _require_owned_custom_voice(
    session: AsyncSession,
    voice_id: uuid.UUID,
    user_id: uuid.UUID,
) -> Voice:
    voice = await _load_voice_with_clips(session, voice_id)
    if voice is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Voice not found.")
    if voice.is_starter:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Starter voices cannot be edited.",
        )
    if voice.user_id != user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden.")
    return voice


@router.delete("/{voice_id}", response_model=DeleteVoiceResponse)
async def delete_voice(
    voice_id: uuid.UUID,
    user_id: uuid.UUID = Depends(get_current_user_id),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    storage: StorageBackend = Depends(get_storage_dep),  # noqa: B008
) -> DeleteVoiceResponse:
    try:
        deleted = await delete_owned_voice(
            session,
            voice_id=voice_id,
            user_id=user_id,
            storage=storage,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    if deleted is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Voice not found.")
    await session.commit()
    return DeleteVoiceResponse(id=voice_id, deleted=True)


@router.get("/{voice_id}/samples", response_model=VoiceSamplesResponse)
async def list_voice_samples(
    voice_id: uuid.UUID,
    user_id: uuid.UUID = Depends(get_current_user_id),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    storage: StorageBackend = Depends(get_storage_dep),  # noqa: B008
) -> VoiceSamplesResponse:
    voice = await _require_owned_custom_voice(session, voice_id, user_id)
    return _serialize_samples(voice, storage)


@router.post("/{voice_id}/samples", response_model=VoiceSamplesResponse)
async def add_voice_sample(
    voice_id: uuid.UUID,
    body: AddVoiceSampleRequest,
    user_id: uuid.UUID = Depends(get_current_user_id),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    storage: StorageBackend = Depends(get_storage_dep),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> VoiceSamplesResponse:
    voice = await _require_owned_custom_voice(session, voice_id, user_id)
    if not storage.object_exists(body.raw_r2_key):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Uploaded raw audio not found at key: {body.raw_r2_key}",
        )
    lang_hint = _voice_lang_hint(voice)
    qwen_client = get_qwen_client_dep(settings)

    async def _transcribe(wav_bytes: bytes):
        return await transcribe_reference_clip(
            wav_bytes,
            lang_hint=lang_hint,  # type: ignore[arg-type]
            qwen_client=qwen_client,
            llm_mode=settings.llm_mode,
        )

    try:
        await append_voice_samples(
            storage,
            voice.id,
            storage.get_bytes(body.raw_r2_key),
            transcribe=_transcribe,
            lang_hint=lang_hint,  # type: ignore[arg-type]
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if voice.ref_wav_r2_key is None or not storage.object_exists(voice.ref_wav_r2_key):
        first_key = voice_dataset_clip_key(voice.id, 0)
        if storage.object_exists(first_key):
            voice.ref_wav_r2_key = first_key
    await session.commit()
    refreshed = await _load_voice_with_clips(session, voice_id)
    if refreshed is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Voice not found.")
    return _serialize_samples(refreshed, storage)


@router.delete("/{voice_id}/samples/{clip_idx}", response_model=VoiceSamplesResponse)
async def delete_voice_sample(
    voice_id: uuid.UUID,
    clip_idx: int,
    user_id: uuid.UUID = Depends(get_current_user_id),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    storage: StorageBackend = Depends(get_storage_dep),  # noqa: B008
) -> VoiceSamplesResponse:
    voice = await _require_owned_custom_voice(session, voice_id, user_id)
    try:
        remaining = await remove_voice_sample(storage, voice.id, clip_idx)
    except IndexError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    if remaining > 0:
        first_key = voice_dataset_clip_key(voice.id, 0)
        if storage.object_exists(first_key):
            first_wav = storage.get_bytes(first_key)
            ref_key = voice.ref_wav_r2_key
            if clip_idx == 0 or not ref_key or not storage.object_exists(ref_key):
                from app.services.storage import voice_ref_wav_key

                new_ref = voice_ref_wav_key(voice.id)
                storage.put_bytes(new_ref, first_wav, content_type="audio/wav")
                voice.ref_wav_r2_key = new_ref
                neutral = next(
                    (clip for clip in voice.emotion_clips if clip.slot == "neutral"),
                    None,
                )
                if neutral is not None:
                    neutral.r2_wav_key = new_ref
                    txt_key = voice_dataset_transcript_key(voice.id, 0)
                    if storage.object_exists(txt_key):
                        neutral.ref_text = storage.get_bytes(txt_key).decode("utf-8").strip()
                    try:
                        neutral.duration_ms = max(
                            1, round(wav_duration_seconds(first_wav) * 1000.0)
                        )
                    except Exception:
                        pass
    await session.commit()
    refreshed = await _load_voice_with_clips(session, voice_id)
    if refreshed is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Voice not found.")
    return _serialize_samples(refreshed, storage)


@router.put("/{voice_id}/emotions/{slot}", response_model=EmotionClipResponse)
async def upsert_emotion_clip(
    voice_id: uuid.UUID,
    slot: str,
    body: UpsertEmotionClipRequest,
    user_id: uuid.UUID = Depends(get_current_user_id),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    storage: StorageBackend = Depends(get_storage_dep),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> EmotionClipResponse:
    try:
        canonical_key = voice_emotion_key(voice_id, slot)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    voice = await session.get(Voice, voice_id)
    if voice is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Voice not found.")
    if voice.is_starter:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Starter voices cannot be edited.",
        )
    if voice.user_id != user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden.")

    from app.services.voice_tagger import (
        extract_clean_reference_clip,
        transcribe_reference_clip,
    )

    wav_key = body.r2_wav_key
    actual_duration_ms = body.duration_ms
    extracted_wav: bytes | None = None
    if storage.object_exists(body.r2_wav_key):
        raw_bytes = storage.get_bytes(body.r2_wav_key)
        try:
            extracted_wav, actual_duration_ms = extract_clean_reference_clip(
                raw_bytes,
                trim_start_ms=body.trim_start_ms,
                trim_end_ms=body.trim_end_ms,
            )
            storage.put_bytes(canonical_key, extracted_wav, content_type="audio/wav")
            wav_key = canonical_key
        except Exception:
            if wav_key != canonical_key:
                storage.put_bytes(canonical_key, raw_bytes, content_type="audio/wav")
                wav_key = canonical_key

    final_ref_text = body.ref_text.strip()
    final_ref_lang = body.ref_lang
    if not final_ref_text and extracted_wav is not None:
        tx, tx_lang = await transcribe_reference_clip(
            extracted_wav,
            lang_hint=body.ref_lang,
            qwen_client=get_qwen_client_dep(settings),
            llm_mode=settings.llm_mode,
        )
        final_ref_text = tx.strip() or f"Auto-extracted {slot} clip."
        final_ref_lang = tx_lang
    elif not final_ref_text:
        final_ref_text = f"{slot.capitalize()} reference clip."

    existing = (
        await session.execute(
            select(VoiceEmotionClip).where(
                VoiceEmotionClip.voice_id == voice_id,
                VoiceEmotionClip.slot == slot,
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        clip = VoiceEmotionClip(
            voice_id=voice_id,
            slot=slot,
            r2_wav_key=wav_key,
            ref_text=final_ref_text,
            ref_lang=final_ref_lang,
            duration_ms=actual_duration_ms,
        )
        session.add(clip)
    else:
        clip = existing
        clip.r2_wav_key = wav_key
        clip.ref_text = final_ref_text
        clip.ref_lang = final_ref_lang
        clip.duration_ms = actual_duration_ms

    await session.commit()
    await session.refresh(clip)
    return EmotionClipResponse(
        id=clip.id,
        voice_id=clip.voice_id,
        slot=clip.slot,  # type: ignore[arg-type]
        r2_wav_key=clip.r2_wav_key,
        audio_url=(
            storage.generate_presigned_get_url(clip.r2_wav_key)
            if storage.object_exists(clip.r2_wav_key)
            else None
        ),
        ref_text=clip.ref_text,
        ref_lang=clip.ref_lang,  # type: ignore[arg-type]
        duration_ms=clip.duration_ms,
    )


@router.post("/{voice_id}/train-lora", response_model=VoiceResponse)
@router.post("/{voice_id}/train", response_model=VoiceResponse)
async def train_voice(
    voice_id: uuid.UUID,
    user_id: uuid.UUID = Depends(get_current_user_id),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    storage: StorageBackend = Depends(get_storage_dep),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> VoiceResponse:
    voice = await _load_voice_with_clips(session, voice_id)
    if voice is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Voice not found.")
    if voice.is_starter:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Starter voices cannot be retrained.",
        )
    if voice.user_id != user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden.")

    from app.services.lora_dataset import expand_long_dataset_clips

    expand_long_dataset_clips(storage, voice_id)

    clip_count = count_voice_dataset_clips(storage, voice_id)
    if clip_count < 5 or clip_count > 50:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "VoxCPM 2 LoRA training requires 5–50 uploaded dataset clips "
                f"(found {clip_count})."
            ),
        )

    await enforce_daily_gpu_limit(session, user_id, settings, requested_gpu_seconds=600.0)

    job = Job(user_id=user_id, job_type="voice_lora_train", target_id=voice_id, status="queued")
    session.add(job)
    await session.flush()

    if settings.job_execution_mode == "arq":
        voice.training_status = "queued"
        record_user_usage(user_id, gpu_seconds=600.0)
        await session.commit()
        await enqueue_arq_job(settings, "voice_train_task", str(voice_id), str(job.id))
    else:
        from app.services.tts.runpod_voxcpm import LoraTrainingDispatchError

        try:
            await run_voice_train_job(
                session,
                voice_id=voice_id,
                settings=settings,
                job_id=job.id,
                storage=storage,
            )
        except LoraTrainingDispatchError as exc:
            await session.commit()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=str(exc),
            ) from exc
        record_user_usage(user_id, gpu_seconds=600.0)
        await session.commit()
    refreshed = await _load_voice_with_clips(session, voice_id)
    if refreshed is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Voice not found.")
    return _serialize_voice(refreshed, storage)


@router.post("/{voice_id}/preview", response_model=PreviewVoiceResponse)
async def preview_voice(
    voice_id: uuid.UUID,
    body: PreviewVoiceRequest,
    user_id: uuid.UUID | None = Depends(get_optional_user_id),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    storage: StorageBackend = Depends(get_storage_dep),  # noqa: B008
    tts_provider: TTSProvider = Depends(get_tts_provider_dep),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> PreviewVoiceResponse:
    voice = (
        await session.execute(
            select(Voice)
            .where(Voice.id == voice_id)
            .options(selectinload(Voice.emotion_clips))
        )
    ).scalar_one_or_none()
    if voice is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Voice not found.")
    if not voice.is_starter:
        if user_id is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required.",
            )
        if voice.user_id != user_id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden.")

    voice_cfg = build_voice_config(voice, settings)
    preview_text, preview_lang = prepare_preview_text(text=body.text, lang=body.lang)
    preview_style = lock_mandarin_style(body.style_prompt, lang=preview_lang)
    result = await tts_provider.synthesize_cached(
        text=preview_text,
        lang=preview_lang,
        voice_config=voice_cfg,
        style_prompt=preview_style,
        storage=storage,
        emotion_slot=body.emotion_slot,
        speed_factor=body.speed_factor,
    )
    return PreviewVoiceResponse(
        voice_id=voice.id,
        clip_hash=result.clip_hash,
        audio_url=storage.generate_presigned_get_url(result.r2_key),
        cache_hit=result.cache_hit,
    )
