"""Cloudflare R2 (S3-compatible) and local-disk storage service (T0.3).

Key builders follow docs/APP_SPEC.md Section 6.2 verbatim.
"""

from __future__ import annotations

import os
import re
import tempfile
import time
import uuid
from abc import ABC, abstractmethod
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from app.config import Settings, get_settings

_VALID_SOURCE_FORMATS = frozenset({"pdf", "epub"})
_VALID_SOUND_TYPES = frozenset({"bgm", "ambience", "sfx"})
_NOT_FOUND_CODES = frozenset({"404", "NoSuchKey", "NotFound"})


class StorageNotFoundError(FileNotFoundError):
    """Raised when an object key does not exist in storage."""


def _validate_key(key: str) -> str:
    """Reject empty, absolute, or parent-traversing object keys."""
    if not key or key.startswith("/") or "\\" in key:
        raise ValueError(f"Invalid storage key: {key!r}")
    parts = PurePosixPath(key).parts
    if not parts or any(part in ("", ".", "..") for part in parts):
        raise ValueError(f"Invalid storage key path segments: {key!r}")
    return "/".join(parts)


# ---------------------------------------------------------------------------
# Section 6.2 R2 key builders
# ---------------------------------------------------------------------------


def upload_source_key(user_id: uuid.UUID | str, book_id: uuid.UUID | str, ext: str) -> str:
    normalized_ext = ext.lower().lstrip(".")
    if normalized_ext not in _VALID_SOURCE_FORMATS:
        raise ValueError(f"Unsupported source format: {ext!r}. Expected 'pdf' or 'epub'.")
    return _validate_key(f"uploads/{user_id}/{book_id}/source.{normalized_ext}")


def upload_cover_key(user_id: uuid.UUID | str, book_id: uuid.UUID | str) -> str:
    return _validate_key(f"uploads/{user_id}/{book_id}/cover.jpg")


def voice_ref_wav_key(voice_id: uuid.UUID | str) -> str:
    return _validate_key(f"voices/{voice_id}/ref.wav")


def voice_emotion_key(voice_id: uuid.UUID | str, slot: str) -> str:
    """Live starter/reference WAVs shipped as voices/{id}/emotions/{slot}.wav."""
    return _validate_key(f"voices/{voice_id}/emotions/{slot}.wav")


def voice_gpt_weights_key(voice_id: uuid.UUID | str) -> str:
    return _validate_key(f"voices/{voice_id}/weights/gpt.ckpt")


def voice_sovits_weights_key(voice_id: uuid.UUID | str) -> str:
    return _validate_key(f"voices/{voice_id}/weights/sovits.pth")


def voice_dataset_clip_key(voice_id: uuid.UUID | str, clip_idx: int) -> str:
    if clip_idx < 0:
        raise ValueError("clip_idx must be >= 0.")
    return _validate_key(f"voices/{voice_id}/dataset/{clip_idx:03d}.wav")


def voice_dataset_transcript_key(voice_id: uuid.UUID | str, clip_idx: int) -> str:
    if clip_idx < 0:
        raise ValueError("clip_idx must be >= 0.")
    return _validate_key(f"voices/{voice_id}/dataset/{clip_idx:03d}.txt")


def voice_raw_clip_key(voice_id: uuid.UUID | str, clip_id: uuid.UUID | str) -> str:
    """Legacy helper used by existing upload routes; maps to dataset-style keys."""
    return _validate_key(f"voices/{voice_id}/dataset/{clip_id}.wav")


def voice_lora_key(voice_id: uuid.UUID | str, version: int) -> str:
    if version < 1:
        raise ValueError("lora version must be >= 1.")
    return _validate_key(f"voices/{voice_id}/lora/v{version}/adapter.safetensors")


def sound_vault_key(asset_type: str, canonical_tag: str) -> str:
    if asset_type not in _VALID_SOUND_TYPES:
        raise ValueError(f"Unsupported sound vault type: {asset_type!r}.")
    slug = canonical_tag.strip().lower().replace(" ", "_")
    if not slug or "/" in slug or ".." in slug:
        raise ValueError(f"Invalid canonical tag: {canonical_tag!r}")
    return _validate_key(f"sound_vault/{asset_type}/{slug}.wav")


def clip_cache_key(clip_hash: str) -> str:
    if not clip_hash or "/" in clip_hash or ".." in clip_hash:
        raise ValueError(f"Invalid clip hash: {clip_hash!r}")
    return _validate_key(f"clips/{clip_hash}.wav")


def chapter_audio_key(book_id: uuid.UUID | str, chapter_index: int) -> str:
    if chapter_index < 0:
        raise ValueError("chapter_index must be >= 0.")
    return _validate_key(f"books/{book_id}/chapters/ch_{chapter_index:03d}.m4a")


def chapter_bgm_key(book_id: uuid.UUID | str, chapter_index: int) -> str:
    if chapter_index < 0:
        raise ValueError("chapter_index must be >= 0.")
    return _validate_key(f"books/{book_id}/chapters/ch_{chapter_index:03d}_bgm.m4a")


def chapter_sync_key(book_id: uuid.UUID | str, chapter_index: int) -> str:
    if chapter_index < 0:
        raise ValueError("chapter_index must be >= 0.")
    return _validate_key(f"books/{book_id}/chapters/ch_{chapter_index:03d}_sync.json")


def chapter_mix_batch_prefix(book_id: uuid.UUID | str, chapter_index: int) -> str:
    """Scratch prefix for in-progress chapter mix batches. Deleted after assembly."""
    if chapter_index < 0:
        raise ValueError("chapter_index must be >= 0.")
    return _validate_key(f"books/{book_id}/chapters/ch_{chapter_index:03d}_mix")


def chapter_mix_batch_key(
    book_id: uuid.UUID | str,
    chapter_index: int,
    batch_index: int,
    *,
    stem: str = "mix",
) -> str:
    if batch_index < 0:
        raise ValueError("batch_index must be >= 0.")
    if stem not in {"mix", "bgm", "voice"}:
        raise ValueError(f"Unsupported mix batch stem: {stem!r}")
    prefix = chapter_mix_batch_prefix(book_id, chapter_index)
    return _validate_key(f"{prefix}/{stem}_{batch_index:03d}.wav")


def book_m4b_key(book_id: uuid.UUID | str) -> str:
    return _validate_key(f"books/{book_id}/export/book.m4b")


def parsed_pdf_result_key(book_id: uuid.UUID | str) -> str:
    return _validate_key(f"books/{book_id}/parsed_pdf.json.gz")


# ---------------------------------------------------------------------------
# Storage backend abstraction
# ---------------------------------------------------------------------------


class StorageBackend(ABC):
    """Abstract binary object store matching Cloudflare R2 operations."""

    @abstractmethod
    def put_bytes(
        self,
        key: str,
        data: bytes,
        content_type: str = "application/octet-stream",
    ) -> str:
        """Upload raw bytes under key and return key."""

    @abstractmethod
    def get_bytes(self, key: str) -> bytes:
        """Download raw bytes for key, raising StorageNotFoundError if absent."""

    def get_object_size(self, key: str) -> int:
        """Return object size in bytes without downloading full body when supported."""
        return len(self.get_bytes(key))

    @abstractmethod
    def object_exists(self, key: str) -> bool:
        """Return True iff key exists in storage."""

    @abstractmethod
    def delete_object(self, key: str) -> None:
        """Delete object under key if it exists."""

    @abstractmethod
    def generate_presigned_put_url(
        self,
        key: str,
        content_type: str = "application/octet-stream",
        expires_in: int = 900,
    ) -> str:
        """Return a presigned PUT URL for client upload."""

    @abstractmethod
    def generate_presigned_get_url(self, key: str, expires_in: int = 3600) -> str:
        """Return a presigned or CDN GET URL for client download/playback."""

    @abstractmethod
    def list_keys_with_prefix(self, prefix: str) -> list[str]:
        """Return object keys under prefix (non-recursive listing of matching keys)."""


class LocalDiskStorageBackend(StorageBackend):
    """Local filesystem mock storage used when STORAGE_MODE=local."""

    def __init__(self, base_dir: Path, public_base_url: str = "http://localhost:8000") -> None:
        self.base_dir = base_dir.resolve()
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.public_base_url = public_base_url.rstrip("/")

    def _resolve_key(self, key: str) -> Path:
        clean_key = _validate_key(key)
        resolved = (self.base_dir / clean_key).resolve()
        try:
            resolved.relative_to(self.base_dir)
        except ValueError as exc:
            raise ValueError(f"Storage key escapes base directory: {key!r}") from exc
        return resolved

    def put_bytes(
        self,
        key: str,
        data: bytes,
        content_type: str = "application/octet-stream",
    ) -> str:
        del content_type
        clean_key = _validate_key(key)
        target = self._resolve_key(clean_key)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=".tmp_")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
            os.replace(tmp_name, target)
        except BaseException:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise
        return clean_key

    def get_bytes(self, key: str) -> bytes:
        return self.resolve_local_path(key).read_bytes()

    def get_object_size(self, key: str) -> int:
        return int(self.resolve_local_path(key).stat().st_size)

    def resolve_local_path(self, key: str) -> Path:
        target = self._resolve_key(key)
        if not target.is_file():
            raise StorageNotFoundError(f"Object not found: {key}")
        return target

    def object_exists(self, key: str) -> bool:
        return self._resolve_key(key).is_file()

    def delete_object(self, key: str) -> None:
        target = self._resolve_key(key)
        if target.is_file():
            target.unlink()

    def generate_presigned_put_url(
        self,
        key: str,
        content_type: str = "application/octet-stream",
        expires_in: int = 900,
    ) -> str:
        clean_key = _validate_key(key)
        expires = int(time.time()) + expires_in
        encoded_key = quote(clean_key, safe="/")
        encoded_ct = quote(content_type, safe="")
        return (
            f"{self.public_base_url}/v1/local-storage/{encoded_key}"
            f"?method=PUT&expires={expires}&content_type={encoded_ct}"
        )

    def generate_presigned_get_url(self, key: str, expires_in: int = 3600) -> str:
        clean_key = _validate_key(key)
        expires = int(time.time()) + expires_in
        encoded_key = quote(clean_key, safe="/")
        return f"{self.public_base_url}/v1/local-storage/{encoded_key}?method=GET&expires={expires}"

    def list_keys_with_prefix(self, prefix: str) -> list[str]:
        clean_prefix = _validate_key(prefix.rstrip("/")) + "/"
        root = self._resolve_key(clean_prefix.rstrip("/"))
        if root.is_file():
            return [clean_prefix.rstrip("/")]
        if not root.is_dir():
            return []
        matches: list[str] = []
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            rel = path.relative_to(self.base_dir).as_posix()
            if rel.startswith(clean_prefix):
                matches.append(rel)
        return sorted(matches)


class R2StorageBackend(StorageBackend):
    """Cloudflare R2 S3-compatible storage backend using boto3."""

    def __init__(
        self,
        bucket_name: str,
        endpoint_url: str,
        access_key_id: str,
        secret_access_key: str,
        public_cdn_url: str = "",
        s3_client: Any | None = None,
    ) -> None:
        self.bucket_name = bucket_name
        self.public_cdn_url = public_cdn_url.rstrip("/")
        if s3_client is not None:
            self._client = s3_client
        else:
            self._client = boto3.client(
                "s3",
                endpoint_url=endpoint_url,
                aws_access_key_id=access_key_id,
                aws_secret_access_key=secret_access_key,
                region_name="auto",
                config=Config(signature_version="s3v4"),
            )

    def put_bytes(
        self,
        key: str,
        data: bytes,
        content_type: str = "application/octet-stream",
    ) -> str:
        clean_key = _validate_key(key)
        self._client.put_object(
            Bucket=self.bucket_name,
            Key=clean_key,
            Body=data,
            ContentType=content_type,
        )
        return clean_key

    def get_bytes(self, key: str) -> bytes:
        clean_key = _validate_key(key)
        try:
            response = self._client.get_object(Bucket=self.bucket_name, Key=clean_key)
            return bytes(response["Body"].read())
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in _NOT_FOUND_CODES:
                raise StorageNotFoundError(f"Object not found in R2: {clean_key}") from exc
            raise

    def get_object_size(self, key: str) -> int:
        clean_key = _validate_key(key)
        try:
            response = self._client.head_object(Bucket=self.bucket_name, Key=clean_key)
            return int(response["ContentLength"])
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in _NOT_FOUND_CODES:
                raise StorageNotFoundError(f"Object not found in R2: {clean_key}") from exc
            raise

    def object_exists(self, key: str) -> bool:
        clean_key = _validate_key(key)
        try:
            self._client.head_object(Bucket=self.bucket_name, Key=clean_key)
            return True
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in _NOT_FOUND_CODES:
                return False
            raise

    def delete_object(self, key: str) -> None:
        clean_key = _validate_key(key)
        self._client.delete_object(Bucket=self.bucket_name, Key=clean_key)

    def generate_presigned_put_url(
        self,
        key: str,
        content_type: str = "application/octet-stream",
        expires_in: int = 900,
    ) -> str:
        clean_key = _validate_key(key)
        return str(
            self._client.generate_presigned_url(
                "put_object",
                Params={
                    "Bucket": self.bucket_name,
                    "Key": clean_key,
                    "ContentType": content_type,
                },
                ExpiresIn=expires_in,
            )
        )

    def generate_presigned_get_url(self, key: str, expires_in: int = 3600) -> str:
        clean_key = _validate_key(key)
        if self.public_cdn_url:
            return f"{self.public_cdn_url}/{quote(clean_key, safe='/')}"
        return str(
            self._client.generate_presigned_url(
                "get_object",
                Params={"Bucket": self.bucket_name, "Key": clean_key},
                ExpiresIn=expires_in,
            )
        )

    def list_keys_with_prefix(self, prefix: str) -> list[str]:
        clean_prefix = _validate_key(prefix.rstrip("/")) + "/"
        keys: list[str] = []
        continuation: str | None = None
        while True:
            kwargs: dict[str, Any] = {
                "Bucket": self.bucket_name,
                "Prefix": clean_prefix,
            }
            if continuation:
                kwargs["ContinuationToken"] = continuation
            response = self._client.list_objects_v2(**kwargs)
            for item in response.get("Contents") or []:
                key = str(item.get("Key") or "")
                if key:
                    keys.append(key)
            if not response.get("IsTruncated"):
                break
            continuation = response.get("NextContinuationToken")
            if not continuation:
                break
        return sorted(keys)


_DATASET_CLIP_NAME = re.compile(r"/dataset/\d{3}\.wav$")
_STORAGE_BACKENDS: dict[tuple[str, ...], StorageBackend] = {}


def count_voice_dataset_clips(storage: StorageBackend, voice_id: uuid.UUID | str) -> int:
    """Count numbered LoRA clips voices/{id}/dataset/000.wav .. 049.wav."""
    prefix = f"voices/{voice_id}/dataset/"
    return sum(1 for key in storage.list_keys_with_prefix(prefix) if _DATASET_CLIP_NAME.search(key))


def reset_storage_backend_cache() -> None:
    """Drop cached storage clients. Used by tests that swap storage settings."""
    _STORAGE_BACKENDS.clear()


def _storage_cache_key(cfg: Settings) -> tuple[str, ...]:
    if cfg.storage_mode == "local":
        base_url = cfg.public_webhook_base_url or f"http://127.0.0.1:{cfg.api_port}"
        return ("local", str(Path(cfg.local_storage_path).resolve()), base_url)
    return (
        "r2",
        cfg.r2_bucket_name,
        cfg.r2_endpoint_url,
        cfg.r2_access_key_id,
        cfg.r2_public_cdn_url,
    )


def get_storage_backend(settings: Settings | None = None) -> StorageBackend:
    """Return configured storage backend (local disk mock or Cloudflare R2)."""
    cfg = settings or get_settings()
    cache_key = _storage_cache_key(cfg)
    cached = _STORAGE_BACKENDS.get(cache_key)
    if cached is not None:
        return cached
    if cfg.storage_mode == "local":
        base_url = cfg.public_webhook_base_url or f"http://127.0.0.1:{cfg.api_port}"
        backend: StorageBackend = LocalDiskStorageBackend(
            base_dir=Path(cfg.local_storage_path),
            public_base_url=base_url,
        )
    else:
        backend = R2StorageBackend(
            bucket_name=cfg.r2_bucket_name,
            endpoint_url=cfg.r2_endpoint_url,
            access_key_id=cfg.r2_access_key_id,
            secret_access_key=cfg.r2_secret_access_key,
            public_cdn_url=cfg.r2_public_cdn_url,
        )
    _STORAGE_BACKENDS[cache_key] = backend
    return backend
