"""Stop in-flight book work when an owner deletes a processing book."""

from __future__ import annotations

import asyncio
import threading
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Book

_CANCELLED_BOOKS: set[uuid.UUID] = set()
_BOOK_TASKS: dict[uuid.UUID, set[asyncio.Task[object]]] = {}
_CANCEL_EVENTS: dict[uuid.UUID, threading.Event] = {}


class BookProcessingStopped(Exception):
    """Raised when a pipeline job must stop because the book was deleted."""


def mark_book_cancelled(book_id: uuid.UUID) -> None:
    """Record that this book must not continue background processing."""
    _CANCELLED_BOOKS.add(book_id)
    event = _CANCEL_EVENTS.get(book_id)
    if event is not None:
        event.set()


def register_cancel_event(book_id: uuid.UUID, event: threading.Event) -> None:
    """Let parser threads observe delete without opening another DB session."""
    _CANCEL_EVENTS[book_id] = event
    if book_id in _CANCELLED_BOOKS:
        event.set()


def is_book_cancelled(book_id: uuid.UUID) -> bool:
    """Return True after delete has requested that this book's work stop."""
    return book_id in _CANCELLED_BOOKS


def clear_book_cancelled(book_id: uuid.UUID) -> None:
    """Drop cancel state after the job has fully exited."""
    _CANCELLED_BOOKS.discard(book_id)
    _BOOK_TASKS.pop(book_id, None)
    _CANCEL_EVENTS.pop(book_id, None)


def register_book_task(book_id: uuid.UUID, task: asyncio.Task[object]) -> None:
    """Track an inline background task so delete can cancel it."""
    _BOOK_TASKS.setdefault(book_id, set()).add(task)

    def _discard(done: asyncio.Task[object]) -> None:
        tasks = _BOOK_TASKS.get(book_id)
        if tasks is None:
            return
        tasks.discard(done)
        if not tasks:
            _BOOK_TASKS.pop(book_id, None)

    task.add_done_callback(_discard)


def cancel_book_tasks(book_id: uuid.UUID) -> None:
    """Cancel tracked inline tasks for one book."""
    for task in list(_BOOK_TASKS.get(book_id, ())):
        if not task.done():
            task.cancel()


def book_has_running_task(book_id: uuid.UUID) -> bool:
    """Return True when an inline parse/direct/render task is still active."""
    return any(not task.done() for task in _BOOK_TASKS.get(book_id, ()))


async def book_still_exists(session: AsyncSession, book_id: uuid.UUID) -> bool:
    """Return whether the book row is still present in this session's database."""
    found = await session.scalar(select(Book.id).where(Book.id == book_id))
    return found is not None


async def ensure_book_active(session: AsyncSession, book_id: uuid.UUID) -> Book:
    """Reload the book or stop work if it was deleted or cancelled."""
    if is_book_cancelled(book_id):
        raise BookProcessingStopped(f"Book {book_id} was deleted.")
    # session.begin() owns the transaction; committing here would close that block.
    if session.sync_session._trans_context_manager is None:
        await session.commit()
    book = await session.get(Book, book_id)
    if book is None:
        mark_book_cancelled(book_id)
        raise BookProcessingStopped(f"Book {book_id} was deleted.")
    await session.refresh(book)
    return book
