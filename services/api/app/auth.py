"""Supabase JWT auth verification with deterministic dev/test fallback (T3.3)."""

from __future__ import annotations

import uuid

import jwt
from fastapi import Depends, Header, HTTPException, status

from app.config import Settings, get_settings

DEV_USER_ID = uuid.UUID("00000000-0000-4000-8000-000000000001")


async def get_current_user_id(
    authorization: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> uuid.UUID:
    """Resolve authenticated user UUID from Supabase JWT or dev/test fallback."""
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization.split(" ", 1)[1].strip()
        if settings.supabase_jwt_secret:
            try:
                payload = jwt.decode(
                    token,
                    settings.supabase_jwt_secret,
                    algorithms=["HS256"],
                    options={"verify_aud": False},
                )
            except jwt.InvalidTokenError as exc:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail=f"Invalid Supabase JWT: {exc}",
                ) from exc
            sub = payload.get("sub")
            if not isinstance(sub, str):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="JWT missing 'sub' claim.",
                )
            try:
                return uuid.UUID(sub)
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="JWT 'sub' claim is not a valid UUID.",
                ) from exc

    if settings.app_env in {"development", "test"} or not settings.supabase_jwt_secret:
        if x_user_id:
            try:
                return uuid.UUID(x_user_id)
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="X-User-Id header must be a valid UUID.",
                ) from exc
        return DEV_USER_ID

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required.",
    )
