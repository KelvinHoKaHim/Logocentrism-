"""Tests for Section 6.2 key builders, LocalDiskStorageBackend, and R2StorageBackend (T0.3)."""

from __future__ import annotations

import io
import uuid
from pathlib import Path
from typing import Any

import pytest
from botocore.exceptions import ClientError

from app.config import Settings
from app.services.storage import (
    LocalDiskStorageBackend,
    R2StorageBackend,
    StorageNotFoundError,
    book_m4b_key,
    chapter_audio_key,
    chapter_sync_key,
    clip_cache_key,
    get_storage_backend,
    upload_cover_key,
    upload_source_key,
    voice_emotion_key,
    voice_gpt_weights_key,
    voice_raw_clip_key,
    voice_sovits_weights_key,
)


class _FakeS3Client:
    """In-memory stand-in for boto3 S3 client."""

    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], tuple[bytes, str]] = {}

    def put_object(self, *, Bucket: str, Key: str, Body: bytes, ContentType: str) -> None:
        self.objects[(Bucket, Key)] = (Body, ContentType)

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        if (Bucket, Key) not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey", "Message": "Missing"}}, "GetObject")
        body, content_type = self.objects[(Bucket, Key)]
        return {"Body": io.BytesIO(body), "ContentType": content_type}

    def head_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        if (Bucket, Key) not in self.objects:
            raise ClientError({"Error": {"Code": "404", "Message": "Not Found"}}, "HeadObject")
        return {"ContentLength": len(self.objects[(Bucket, Key)][0])}

    def delete_object(self, *, Bucket: str, Key: str) -> None:
        self.objects.pop((Bucket, Key), None)

    def generate_presigned_url(
        self,
        operation_name: str,
        *,
        Params: dict[str, Any],
        ExpiresIn: int,
    ) -> str:
        return (
            f"https://r2.example/{Params['Bucket']}/{Params['Key']}"
            f"?op={operation_name}&exp={ExpiresIn}"
        )


def test_key_builders_match_spec_section_6_2() -> None:
    uid = uuid.uuid4()
    bid = uuid.uuid4()
    vid = uuid.uuid4()
    cid = uuid.uuid4()

    assert upload_source_key(uid, bid, "epub") == f"uploads/{uid}/{bid}/source.epub"
    assert upload_source_key(uid, bid, ".PDF") == f"uploads/{uid}/{bid}/source.pdf"
    assert upload_cover_key(uid, bid) == f"uploads/{uid}/{bid}/cover.jpg"
    assert voice_raw_clip_key(vid, cid) == f"voices/{vid}/raw/{cid}.wav"
    assert voice_emotion_key(vid, "tense") == f"voices/{vid}/emotions/tense.wav"
    assert voice_gpt_weights_key(vid) == f"voices/{vid}/weights/gpt.ckpt"
    assert voice_sovits_weights_key(vid) == f"voices/{vid}/weights/sovits.pth"
    assert clip_cache_key("deadbeef") == "clips/deadbeef.wav"
    assert chapter_audio_key(bid, 1) == f"books/{bid}/chapters/ch_001.m4a"
    assert chapter_sync_key(bid, 1) == f"books/{bid}/chapters/ch_001_sync.json"
    assert book_m4b_key(bid) == f"books/{bid}/export/book.m4b"

    with pytest.raises(ValueError):
        upload_source_key(uid, bid, "docx")
    with pytest.raises(ValueError):
        voice_emotion_key(vid, "angry")
    with pytest.raises(ValueError):
        clip_cache_key("../escape")


def test_local_storage_roundtrip_existence_and_traversal_guard(tmp_path: Path) -> None:
    storage = LocalDiskStorageBackend(tmp_path / "store", public_base_url="http://localhost:8000")
    key = clip_cache_key("abc123def456")

    assert storage.object_exists(key) is False
    with pytest.raises(StorageNotFoundError):
        storage.get_bytes(key)

    stored_key = storage.put_bytes(key, b"RIFF-MOCK-WAV", content_type="audio/wav")
    assert stored_key == key
    assert storage.object_exists(key) is True
    assert storage.get_bytes(key) == b"RIFF-MOCK-WAV"

    put_url = storage.generate_presigned_put_url(key, content_type="audio/wav", expires_in=600)
    get_url = storage.generate_presigned_get_url(key, expires_in=1800)
    assert f"/v1/local-storage/{key}" in put_url
    assert "method=PUT" in put_url
    assert f"/v1/local-storage/{key}" in get_url
    assert "method=GET" in get_url

    storage.delete_object(key)
    assert storage.object_exists(key) is False

    for bad_key in ("../secret.txt", "/etc/passwd", "clips/../secret.txt"):
        with pytest.raises(ValueError):
            storage.put_bytes(bad_key, b"nope")


def test_r2_storage_backend_roundtrip_and_cdn_urls() -> None:
    fake_s3 = _FakeS3Client()
    storage = R2StorageBackend(
        bucket_name="audiobook-studio",
        endpoint_url="https://acct.r2.cloudflarestorage.com",
        access_key_id="ak",
        secret_access_key="sk",
        public_cdn_url="https://cdn.example.com",
        s3_client=fake_s3,
    )
    key = chapter_audio_key("book-1", 0)
    assert storage.object_exists(key) is False
    with pytest.raises(StorageNotFoundError):
        storage.get_bytes(key)

    storage.put_bytes(key, b"m4a-bytes", content_type="audio/mp4")
    assert storage.object_exists(key) is True
    assert storage.get_bytes(key) == b"m4a-bytes"
    assert storage.generate_presigned_get_url(key) == f"https://cdn.example.com/{key}"

    no_cdn = R2StorageBackend(
        bucket_name="audiobook-studio",
        endpoint_url="https://acct.r2.cloudflarestorage.com",
        access_key_id="ak",
        secret_access_key="sk",
        s3_client=fake_s3,
    )
    assert "op=get_object" in no_cdn.generate_presigned_get_url(key, expires_in=120)
    assert "op=put_object" in no_cdn.generate_presigned_put_url(key, "audio/mp4", expires_in=300)

    storage.delete_object(key)
    assert storage.object_exists(key) is False


def test_get_storage_backend_selects_local_or_r2(tmp_path: Path) -> None:
    local_cfg = Settings(storage_mode="local", local_storage_path=str(tmp_path / "local"))
    assert isinstance(get_storage_backend(local_cfg), LocalDiskStorageBackend)

    r2_cfg = Settings(
        storage_mode="r2",
        r2_bucket_name="bkt",
        r2_endpoint_url="https://acct.r2.cloudflarestorage.com",
        r2_access_key_id="ak",
        r2_secret_access_key="sk",
    )
    assert isinstance(get_storage_backend(r2_cfg), R2StorageBackend)
