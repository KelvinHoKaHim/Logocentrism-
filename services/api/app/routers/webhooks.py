"""HMAC-verified RunPod completion webhook endpoint (T3.3)."""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.db.models import Job, ScriptLine, Voice
from app.db.session import get_db_session
from app.schemas.api import RunPodWebhookResponse
from app.services.audio_master import re_stitch_chapter
from app.services.storage import StorageBackend
from app.tasks.pipeline import get_storage_dep

router = APIRouter(prefix="/v1/webhooks", tags=["webhooks"])


def verify_runpod_hmac(raw_body: bytes, signature: str, secret: str) -> bool:
    if not secret or not signature:
        return False
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    provided = signature.removeprefix("sha256=").strip()
    return hmac.compare_digest(expected, provided)


@router.post("/runpod", response_model=RunPodWebhookResponse)
async def handle_runpod_webhook(
    request: Request,
    x_runpod_signature: str = Header(default=""),
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    storage: StorageBackend = Depends(get_storage_dep),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> RunPodWebhookResponse:
    raw_body = await request.body()
    secret = settings.runpod_webhook_secret
    if not verify_runpod_hmac(raw_body, x_runpod_signature, secret):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-RunPod-Signature HMAC.",
        )

    payload = json.loads(raw_body.decode("utf-8"))
    job_id_str = payload.get("job_id")
    incoming_status = str(payload.get("status") or "succeeded").lower()
    succeeded = incoming_status in {"ok", "completed", "succeeded"}

    results = payload.get("results")
    chapter_id_str = payload.get("chapter_id")
    if succeeded and isinstance(results, list) and results:
        for item in results:
            line_id_str = item.get("line_id")
            if not isinstance(line_id_str, str):
                continue
            try:
                line_uuid = uuid.UUID(line_id_str)
            except ValueError:
                continue
            sl = await session.get(ScriptLine, line_uuid)
            if sl is not None:
                if item.get("clip_hash"):
                    sl.clip_hash = str(item["clip_hash"])
                if item.get("clip_r2_key"):
                    sl.clip_r2_key = str(item["clip_r2_key"])
        await session.flush()

    if succeeded and isinstance(chapter_id_str, str):
        try:
            chapter_uuid = uuid.UUID(chapter_id_str)
        except ValueError:
            chapter_uuid = None
        if chapter_uuid is not None:
            await re_stitch_chapter(session, chapter_uuid, storage)

    if isinstance(job_id_str, str):
        try:
            job_uuid = uuid.UUID(job_id_str)
        except ValueError:
            job_uuid = None
        if job_uuid is not None:
            job = await session.get(Job, job_uuid)
            if job is not None:
                job.status = "succeeded" if succeeded else "failed"
                if payload.get("error"):
                    job.error_message = str(payload["error"])
                if job.job_type == "voice_train":
                    voice = await session.get(Voice, job.target_id)
                    if voice is not None:
                        voice.training_status = "ready" if succeeded else "failed"
                        if succeeded:
                            voice.model_type = "finetuned_v2pro"
                        if payload.get("gpt_ckpt_r2_key"):
                            voice.gpt_ckpt_r2_key = str(payload["gpt_ckpt_r2_key"])
                        if payload.get("sovits_pth_r2_key"):
                            voice.sovits_pth_r2_key = str(payload["sovits_pth_r2_key"])

    await session.commit()

    return RunPodWebhookResponse(
        accepted=True,
        job_id=job_id_str if isinstance(job_id_str, str) else None,
        status=incoming_status,
    )
