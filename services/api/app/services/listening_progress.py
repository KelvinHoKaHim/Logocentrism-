"""Persist and read per-user chapter listening positions."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.demo_seed import is_retired_harbor_lights_book, is_shared_demo_book
from app.db.models import Book, Chapter, ListeningProgress
from app.schemas.api import ListeningProgressItem, ListeningProgressUpdateRequest

CHAPTER_COMPLETE_SLACK_MS = 1500


def _utcnow() -> datetime:
    return datetime.now(UTC)


def chapter_is_complete(position_ms: int, duration_ms: int, completed: bool) -> bool:
    if completed:
        return True
    if duration_ms <= 0:
        return False
    return position_ms >= max(0, duration_ms - CHAPTER_COMPLETE_SLACK_MS)


def serialize_progress(row: ListeningProgress) -> ListeningProgressItem:
    return ListeningProgressItem(
        book_id=row.book_id,
        chapter_id=row.chapter_id,
        chapter_index=row.chapter_index,
        position_ms=row.position_ms,
        furthest_ms=row.furthest_ms,
        duration_ms=row.duration_ms,
        completed=row.completed,
        updated_at=row.updated_at,
    )


async def assert_book_readable(
    session: AsyncSession,
    book_id: uuid.UUID,
    user_id: uuid.UUID | None,
) -> Book:
    book = await session.get(Book, book_id)
    if book is None or is_retired_harbor_lights_book(book):
        raise LookupError("Book not found.")
    if not is_shared_demo_book(book):
        if user_id is None:
            raise PermissionError("Authentication required.")
        if book.user_id != user_id:
            raise PermissionError("Forbidden.")
    return book


async def list_listening_progress(
    session: AsyncSession,
    user_id: uuid.UUID,
    book_id: uuid.UUID | None = None,
) -> tuple[ListeningProgress | None, list[ListeningProgress]]:
    stmt = select(ListeningProgress).where(ListeningProgress.user_id == user_id)
    if book_id is not None:
        stmt = stmt.where(ListeningProgress.book_id == book_id)
    stmt = stmt.order_by(ListeningProgress.updated_at.desc())
    rows = list((await session.execute(stmt)).scalars())
    last = rows[0] if rows else None
    return last, rows


async def upsert_listening_progress(
    session: AsyncSession,
    user_id: uuid.UUID,
    body: ListeningProgressUpdateRequest,
) -> ListeningProgress:
    chapter = await session.get(Chapter, body.chapter_id)
    if chapter is None or chapter.book_id != body.book_id:
        raise LookupError("Chapter not found.")

    duration_ms = body.duration_ms or (chapter.duration_ms or 0)
    position_ms = body.position_ms
    if duration_ms > 0:
        position_ms = min(position_ms, duration_ms)

    existing = (
        await session.execute(
            select(ListeningProgress).where(
                ListeningProgress.user_id == user_id,
                ListeningProgress.chapter_id == body.chapter_id,
            )
        )
    ).scalar_one_or_none()

    furthest_ms = position_ms
    completed = chapter_is_complete(position_ms, duration_ms, body.completed)
    if existing is not None:
        furthest_ms = max(existing.furthest_ms, position_ms)
        completed = existing.completed or chapter_is_complete(
            furthest_ms, duration_ms or existing.duration_ms, body.completed
        )
        existing.chapter_index = chapter.chapter_index
        existing.position_ms = position_ms
        existing.furthest_ms = furthest_ms
        existing.duration_ms = duration_ms or existing.duration_ms
        existing.completed = completed
        existing.updated_at = _utcnow()
        await session.flush()
        return existing

    row = ListeningProgress(
        user_id=user_id,
        book_id=body.book_id,
        chapter_id=body.chapter_id,
        chapter_index=chapter.chapter_index,
        position_ms=position_ms,
        furthest_ms=furthest_ms,
        duration_ms=duration_ms,
        completed=completed,
        updated_at=_utcnow(),
    )
    session.add(row)
    await session.flush()
    return row
