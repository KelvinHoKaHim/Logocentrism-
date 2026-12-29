"""Supabase JWT auth verification with deterministic dev/test fallback (T3.3)."""

from __future__ import annotations

import uuid
from functools import lru_cache

import jwt
from fastapi import Depends, Header, HTTPException, status

from app.config import Settings, get_settings

DEV_USER_ID = uuid.UUID("00000000-0000-4000-8000-000000000001")


@lru_cache(maxsize=8)
def _get_jwks_client(jwks_url: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(jwks_url, cache_keys=True)


def verify_bearer_token(token: str, settings: Settings) -> uuid.UUID:
    """Verify a Supabase Auth JWT using HS256 secret or ES256/RS256 JWKS."""
    try:
        header = jwt.get_unverified_header(token)
    except jwt.InvalidTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid Supabase JWT: {exc}",
        ) from exc

    alg = str(header.get("alg") or "")
    try:
        if alg == "HS256" and settings.supabase_jwt_secret:
            payload = jwt.decode(
                token,
                settings.supabase_jwt_secret,
                algorithms=["HS256"],
                options={"verify_aud": False},
            )
        elif alg in {"ES256", "RS256"} and settings.supabase_url:
            jwks_url = f"{settings.supabase_url.rstrip('/')}/auth/v1/.well-known/jwks.json"
            signing_key = _get_jwks_client(jwks_url).get_signing_key_from_jwt(token)
            payload = jwt.decode(
                token,
                signing_key.key,
                algorithms=["ES256", "RS256"],
                options={"verify_aud": False},
            )
        else:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Unsupported or unconfigured Supabase JWT algorithm.",
            )
    except (jwt.InvalidTokenError, jwt.PyJWKClientError) as exc:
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


def _parse_dev_user_id(x_user_id: str | None) -> uuid.UUID:
    if x_user_id:
        try:
            return uuid.UUID(x_user_id)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="X-User-Id header must be a valid UUID.",
            ) from exc
    return DEV_USER_ID


async def get_current_user_id(
    authorization: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> uuid.UUID:
    """Resolve authenticated user UUID from Supabase JWT or dev/test fallback."""
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization.split(" ", 1)[1].strip()
        if settings.supabase_jwt_secret or settings.supabase_url:
            return verify_bearer_token(token, settings)

    if settings.app_env in {"development", "test"} or (
        not settings.supabase_jwt_secret and not settings.supabase_url
    ):
        return _parse_dev_user_id(x_user_id)

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required.",
    )


async def get_optional_user_id(
    authorization: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> uuid.UUID | None:
    """Resolve user UUID if authenticated, or None for public catalog/demo browsing."""
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization.split(" ", 1)[1].strip()
        if settings.supabase_jwt_secret or settings.supabase_url:
            try:
                return verify_bearer_token(token, settings)
            except HTTPException:
                return None

    if settings.app_env in {"development", "test"} or (
        not settings.supabase_jwt_secret and not settings.supabase_url
    ):
        return _parse_dev_user_id(x_user_id)

    return None
