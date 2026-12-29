"""Local-disk presigned PUT/GET mock endpoint (STORAGE_MODE=local)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import FileResponse

from app.services.storage import LocalDiskStorageBackend, StorageBackend, StorageNotFoundError
from app.tasks.pipeline import get_storage_dep

router = APIRouter(prefix="/v1/local-storage", tags=["local-storage"])

_CONTENT_TYPE_BY_SUFFIX = {
    ".m4a": "audio/mp4",
    ".m4b": "audio/mp4",
    ".wav": "audio/wav",
    ".json": "application/json",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".epub": "application/epub+zip",
    ".pdf": "application/pdf",
}


@router.put("/{key:path}", status_code=status.HTTP_200_OK)
async def local_storage_put(
    key: str,
    request: Request,
    storage: StorageBackend = Depends(get_storage_dep),  # noqa: B008
) -> dict[str, str]:
    if not isinstance(storage, LocalDiskStorageBackend):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Local storage endpoint is disabled when STORAGE_MODE != local.",
        )
    body = await request.body()
    content_type = request.headers.get("content-type", "application/octet-stream")
    try:
        stored_key = storage.put_bytes(key, body, content_type=content_type)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return {"key": stored_key, "status": "uploaded"}


@router.get("/{key:path}")
async def local_storage_get(
    key: str,
    storage: StorageBackend = Depends(get_storage_dep),  # noqa: B008
) -> Response:
    if not isinstance(storage, LocalDiskStorageBackend):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Local storage endpoint is disabled when STORAGE_MODE != local.",
        )
    try:
        file_path = storage.resolve_local_path(key)
    except StorageNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    media_type = "application/octet-stream"
    lowered = key.lower()
    for suffix, ctype in _CONTENT_TYPE_BY_SUFFIX.items():
        if lowered.endswith(suffix):
            media_type = ctype
            break
    return FileResponse(file_path, media_type=media_type)
