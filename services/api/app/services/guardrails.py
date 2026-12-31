"""Per-user daily token/GPU rate limits and $3.00 book cost alert guardrails (T7.3)."""

from __future__ import annotations

import logging
import uuid
from collections import defaultdict
from datetime import UTC, datetime
from typing import Literal

from fastapi import HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.demo_seed import DEMO_BOOK_ID
from app.db.models import Book

logger = logging.getLogger(__name__)

# Blended pricing assumptions for Qwen 4 Max (DashScope intl) & RunPod L4 Serverless
_INPUT_USD_PER_1M = 0.45
_OUTPUT_USD_PER_1M = 2.40
_RUNPOD_L4_USD_PER_SEC = 0.00035

# In-memory daily delta tracker for non-book operations (voice_tag, voice_train, line_regen)
# keyed by (user_id, YYYY-MM-DD UTC). Book usage is derived directly from DB rows.
_EXTRA_USAGE: dict[tuple[uuid.UUID, str], dict[str, float]] = defaultdict(
    lambda: {"tokens": 0.0, "gpu_seconds": 0.0}
)


def _today_utc_str() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


def _today_utc_start() -> datetime:
    now = datetime.now(UTC)
    return datetime(now.year, now.month, now.day, tzinfo=UTC)


def record_user_usage(
    user_id: uuid.UUID,
    *,
    tokens: int = 0,
    gpu_seconds: float = 0.0,
    date_utc: str | None = None,
) -> None:
    """Record incremental token or GPU usage for a user on the given UTC day."""
    key = (user_id, date_utc or _today_utc_str())
    bucket = _EXTRA_USAGE[key]
    bucket["tokens"] += max(0, int(tokens))
    bucket["gpu_seconds"] += max(0.0, float(gpu_seconds))


def reset_in_memory_usage() -> None:
    """Clear in-memory daily usage deltas (primarily for isolated tests)."""
    _EXTRA_USAGE.clear()


class CostEstimate(BaseModel):
    """Estimated processing cost and threshold alert payload for a book."""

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


class DailyUsageSummary(BaseModel):
    """Current UTC-day token and GPU quota consumption for a user."""

    user_id: uuid.UUID
    date_utc: str
    tokens_used: int
    token_limit: int
    gpu_seconds_used: float
    gpu_seconds_limit: float


def estimate_book_cost(
    *,
    char_count: int,
    line_count: int | None = None,
    chapter_count: int = 1,
    mode: Literal["fiction", "nonfiction"] = "fiction",
    tts_engine: str | None = None,
    max_cost_usd: float = 3.00,
) -> CostEstimate:
    """Estimate Qwen token + RunPod L4 GPU cost and flag if > max_cost_usd."""
    safe_chars = max(0, int(char_count))
    safe_chapters = max(1, int(chapter_count))
    est_lines = (
        max(0, int(line_count))
        if line_count is not None
        else max(1, round(safe_chars / 72.0)) if safe_chars > 0 else 0
    )

    input_tokens = int(safe_chars * 1.15) + est_lines * 18
    output_tokens = est_lines * 32 + safe_chapters * (250 if mode == "fiction" else 80)
    total_tokens = input_tokens + output_tokens

    audio_seconds = max(est_lines * 3.5, safe_chars / 14.0) if safe_chars > 0 else 0.0
    gpu_seconds = round(audio_seconds / 15.0 + safe_chapters * 1.5, 3)

    llm_cost = (
        input_tokens * _INPUT_USD_PER_1M + output_tokens * _OUTPUT_USD_PER_1M
    ) / 1_000_000.0
    gpu_cost = gpu_seconds * _RUNPOD_L4_USD_PER_SEC
    if tts_engine == "doubao_pro":
        gpu_cost += max(0.35, est_lines * 0.004)
    total_cost = round(llm_cost + gpu_cost, 4)

    cost_alert = total_cost > max_cost_usd
    alert_message: str | None = None
    if tts_engine == "doubao_pro":
        doubao_note = (
            "Doubao Studio Pro is a paid Cloud Pro engine; confirm cost before enabling."
        )
        if cost_alert:
            alert_message = (
                f"Estimated processing cost ${total_cost:.2f} exceeds "
                f"${max_cost_usd:.2f} alert threshold. {doubao_note}"
            )
        else:
            alert_message = doubao_note
            cost_alert = True
    elif cost_alert:
        alert_message = (
            f"Estimated processing cost ${total_cost:.2f} exceeds "
            f"${max_cost_usd:.2f} alert threshold."
        )
    if cost_alert and alert_message:
        logger.warning(
            "COST_ALERT: mode=%s engine=%s chapters=%d chars=%d lines=%d %s",
            mode,
            tts_engine or "default",
            safe_chapters,
            safe_chars,
            est_lines,
            alert_message,
        )

    return CostEstimate(
        char_count=safe_chars,
        line_count=est_lines,
        chapter_count=safe_chapters,
        estimated_input_tokens=input_tokens,
        estimated_output_tokens=output_tokens,
        estimated_tokens=total_tokens,
        estimated_audio_seconds=round(audio_seconds, 2),
        estimated_gpu_seconds=gpu_seconds,
        estimated_llm_cost_usd=round(llm_cost, 4),
        estimated_gpu_cost_usd=round(gpu_cost, 4),
        estimated_total_cost_usd=total_cost,
        max_cost_threshold_usd=round(max_cost_usd, 2),
        cost_alert=cost_alert,
        alert_message=alert_message,
    )


async def get_daily_user_usage(
    session: AsyncSession,
    user_id: uuid.UUID,
    settings: Settings,
) -> DailyUsageSummary:
    """Aggregate UTC-day LLM tokens and GPU seconds from DB books + in-memory deltas."""
    date_str = _today_utc_str()
    day_start = _today_utc_start()

    stmt = select(Book).where(
        Book.user_id == user_id,
        Book.id != DEMO_BOOK_ID,
        Book.created_at >= day_start,
    )
    books = list((await session.execute(stmt)).scalars())

    tokens_used = 0
    gpu_seconds_used = 0.0
    for book in books:
        progress = book.progress_json or {}
        tokens_used += int(progress.get("tokens_used", 0) or 0)
        gpu_seconds_used += float(progress.get("gpu_seconds_used", 0.0) or 0.0)

    extra = _EXTRA_USAGE.get((user_id, date_str))
    if extra:
        tokens_used += int(extra["tokens"])
        gpu_seconds_used += float(extra["gpu_seconds"])

    return DailyUsageSummary(
        user_id=user_id,
        date_utc=date_str,
        tokens_used=tokens_used,
        token_limit=settings.daily_user_token_limit,
        gpu_seconds_used=round(gpu_seconds_used, 3),
        gpu_seconds_limit=float(settings.daily_user_gpu_seconds_limit),
    )


async def enforce_daily_token_limit(
    session: AsyncSession,
    user_id: uuid.UUID,
    settings: Settings,
    *,
    requested_tokens: int = 0,
) -> DailyUsageSummary:
    """Raise HTTP 429 if user would exceed daily_user_token_limit."""
    usage = await get_daily_user_usage(session, user_id, settings)
    projected = usage.tokens_used + max(0, int(requested_tokens))
    if projected > usage.token_limit:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                f"Daily token limit exceeded ({usage.tokens_used}/{usage.token_limit} used; "
                f"request requires ~{requested_tokens} tokens)."
            ),
        )
    return usage


async def enforce_daily_gpu_limit(
    session: AsyncSession,
    user_id: uuid.UUID,
    settings: Settings,
    *,
    requested_gpu_seconds: float = 0.0,
) -> DailyUsageSummary:
    """Raise HTTP 429 if user would exceed daily_user_gpu_seconds_limit."""
    usage = await get_daily_user_usage(session, user_id, settings)
    projected = usage.gpu_seconds_used + max(0.0, float(requested_gpu_seconds))
    if projected > usage.gpu_seconds_limit:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                f"Daily GPU quota exceeded "
                f"({usage.gpu_seconds_used:.1f}s/{usage.gpu_seconds_limit:.1f}s used; "
                f"request requires ~{requested_gpu_seconds:.1f}s)."
            ),
        )
    return usage
