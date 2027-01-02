"""Listening-position memory endpoints."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user_id, get_optional_user_id
from app.db.session import ensure_listening_progress_table, get_db_session
from app.schemas.api import (
    ListeningProgressResponse,
    ListeningProgressUpdateRequest,
)
from app.services.listening_progress import (
    assert_book_readable,
    list_listening_progress,
    serialize_progress,
    upsert_listening_progress,
)

router = APIRouter(prefix="/v1", tags=["listening"])


@router.get("/listening/progress", response_model=ListeningProgressResponse)
async def get_listening_progress(
    user_id: uuid.UUID | None = Depends(get_optional_user_id),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> ListeningProgressResponse:
    if user_id is None:
        return ListeningProgressResponse()
    await ensure_listening_progress_table(session)
    await session.commit()
    last, rows = await list_listening_progress(session, user_id)
    return ListeningProgressResponse(
        last=serialize_progress(last) if last is not None else None,
        chapters=[serialize_progress(row) for row in rows],
    )


@router.get("/books/{book_id}/listening", response_model=ListeningProgressResponse)
async def get_book_listening_progress(
    book_id: uuid.UUID,
    user_id: uuid.UUID | None = Depends(get_optional_user_id),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> ListeningProgressResponse:
    try:
        await assert_book_readable(session, book_id, user_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PermissionError as exc:
        code = (
            status.HTTP_401_UNAUTHORIZED
            if str(exc) == "Authentication required."
            else status.HTTP_403_FORBIDDEN
        )
        raise HTTPException(status_code=code, detail=str(exc)) from exc
    if user_id is None:
        return ListeningProgressResponse()
    await ensure_listening_progress_table(session)
    await session.commit()
    last, rows = await list_listening_progress(session, user_id, book_id=book_id)
    return ListeningProgressResponse(
        last=serialize_progress(last) if last is not None else None,
        chapters=[serialize_progress(row) for row in rows],
    )


@router.put("/listening/progress", response_model=ListeningProgressResponse)
async def put_listening_progress(
    body: ListeningProgressUpdateRequest,
    user_id: uuid.UUID = Depends(get_current_user_id),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> ListeningProgressResponse:
    try:
        await assert_book_readable(session, body.book_id, user_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PermissionError as exc:
        code = (
            status.HTTP_401_UNAUTHORIZED
            if str(exc) == "Authentication required."
            else status.HTTP_403_FORBIDDEN
        )
        raise HTTPException(status_code=code, detail=str(exc)) from exc

    await ensure_listening_progress_table(session)
    try:
        await upsert_listening_progress(session, user_id, body)
        await session.commit()
    except LookupError as exc:
        await session.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    last, rows = await list_listening_progress(session, user_id)
    return ListeningProgressResponse(
        last=serialize_progress(last) if last is not None else None,
        chapters=[serialize_progress(row) for row in rows],
    )
