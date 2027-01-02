"""Delete a user-owned book, related records, and stored files."""

from __future__ import annotations

import uuid

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import Book, Job, ScriptLine
from app.services.book_processing import cancel_book_tasks, mark_book_cancelled
from app.services.storage import StorageBackend

PROTECTED_SAMPLE_TITLES = frozenset(
    {
        "夜班電車 · 廣東話",
        "夜班電車 · 普通話",
        "A Short Essay on Kant",
    }
)
PROTECTED_SAMPLE_IDS = frozenset(
    {
        uuid.UUID("bcfb0864-f8c3-4c2c-a5fb-a349d8ee83c0"),
        uuid.UUID("4ee79392-52d0-4013-862c-73d868a84f5e"),
        uuid.UUID("de9805b6-c435-4acd-a1bb-cc5dbe6476ef"),
    }
)


def is_protected_sample_book(book: Book) -> bool:
    """Shared listening samples stay protected from accidental deletion."""
    if book.id in PROTECTED_SAMPLE_IDS or book.title in PROTECTED_SAMPLE_TITLES:
        return True
    return bool((book.settings_json or {}).get("is_demo"))


def can_delete_book(book: Book, user_id: uuid.UUID | None) -> bool:
    """Only the signed-in owner may delete a book that is not a shared sample."""
    if user_id is None:
        return False
    if book.user_id != user_id:
        return False
    return not is_protected_sample_book(book)


def _delete_prefix(storage: StorageBackend, prefix: str) -> None:
    for key in storage.list_keys_with_prefix(prefix):
        storage.delete_object(key)


def delete_book_storage(book: Book, storage: StorageBackend) -> None:
    """Remove source, cover, chapter audio, sync JSON, and export files for one book."""
    keys = {
        book.source_r2_key,
        book.cover_r2_key,
        book.m4b_r2_key,
    }
    for chapter in book.chapters:
        keys.update(
            {
                chapter.audio_r2_key,
                chapter.bgm_stem_r2_key,
                chapter.sync_json_r2_key,
            }
        )
    for key in keys:
        if key:
            storage.delete_object(key)
    _delete_prefix(storage, f"uploads/{book.user_id}/{book.id}")
    _delete_prefix(storage, f"books/{book.id}")


async def delete_owned_book(
    session: AsyncSession,
    *,
    book_id: uuid.UUID,
    user_id: uuid.UUID,
    storage: StorageBackend,
) -> Book | None:
    """Delete an owned book and its related records. Returns None when missing."""
    book = (
        await session.execute(
            select(Book).where(Book.id == book_id).options(selectinload(Book.chapters))
        )
    ).scalar_one_or_none()
    if book is None:
        return None
    if not can_delete_book(book, user_id):
        raise PermissionError("This book cannot be deleted.")

    mark_book_cancelled(book.id)
    cancel_book_tasks(book.id)

    chapter_ids = [chapter.id for chapter in book.chapters]
    line_ids: list[uuid.UUID] = []
    if chapter_ids:
        line_ids = list(
            (
                await session.execute(
                    select(ScriptLine.id).where(ScriptLine.chapter_id.in_(chapter_ids))
                )
            ).scalars()
        )
    target_ids = [book.id, *chapter_ids, *line_ids]
    await session.execute(delete(Job).where(Job.target_id.in_(target_ids)))
    delete_book_storage(book, storage)
    await session.delete(book)
    await session.flush()
    return book
