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
    chapter_bgm_key,
    chapter_sync_key,
    clip_cache_key,
    count_voice_dataset_clips,
    get_storage_backend,
    sound_vault_key,
    upload_cover_key,
    upload_source_key,
    voice_dataset_clip_key,
    voice_dataset_transcript_key,
    voice_emotion_key,
    voice_gpt_weights_key,
    voice_lora_key,
    voice_ref_wav_key,
    voice_sovits_weights_key,
)


class _FakeS3Client:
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

    def list_objects_v2(
        self,
        *,
        Bucket: str,
        Prefix: str,
        ContinuationToken: str | None = None,
    ) -> dict[str, Any]:
        del ContinuationToken
        contents = [
            {"Key": key}
            for (_bucket, key) in self.objects
            if _bucket == Bucket and key.startswith(Prefix)
        ]
        return {"Contents": contents, "IsTruncated": False}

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

    assert upload_source_key(uid, bid, "epub") == f"uploads/{uid}/{bid}/source.epub"
    assert upload_source_key(uid, bid, ".PDF") == f"uploads/{uid}/{bid}/source.pdf"
    assert upload_cover_key(uid, bid) == f"uploads/{uid}/{bid}/cover.jpg"
    assert voice_ref_wav_key(vid) == f"voices/{vid}/ref.wav"
    assert voice_emotion_key(vid, "neutral") == f"voices/{vid}/emotions/neutral.wav"
    assert voice_gpt_weights_key(vid) == f"voices/{vid}/weights/gpt.ckpt"
    assert voice_sovits_weights_key(vid) == f"voices/{vid}/weights/sovits.pth"
    assert voice_dataset_clip_key(vid, 3) == f"voices/{vid}/dataset/003.wav"
    assert voice_dataset_transcript_key(vid, 3) == f"voices/{vid}/dataset/003.txt"
    assert voice_lora_key(vid, 2) == f"voices/{vid}/lora/v2/adapter.safetensors"
    assert sound_vault_key("bgm", "noir_tension") == "sound_vault/bgm/noir_tension.wav"
    assert sound_vault_key("sfx", "heavy wooden door creaking open") == (
        "sound_vault/sfx/heavy_wooden_door_creaking_open.wav"
    )
    assert clip_cache_key("deadbeef") == "clips/deadbeef.wav"
    assert chapter_audio_key(bid, 1) == f"books/{bid}/chapters/ch_001.m4a"
    assert chapter_bgm_key(bid, 1) == f"books/{bid}/chapters/ch_001_bgm.m4a"
    assert chapter_sync_key(bid, 1) == f"books/{bid}/chapters/ch_001_sync.json"
    assert book_m4b_key(bid) == f"books/{bid}/export/book.m4b"

    with pytest.raises(ValueError):
        upload_source_key(uid, bid, "docx")
    with pytest.raises(ValueError):
        voice_lora_key(vid, 0)
    with pytest.raises(ValueError):
        clip_cache_key("../escape")


def test_local_storage_roundtrip_existence_and_traversal_guard(tmp_path: Path) -> None:
    storage = LocalDiskStorageBackend(tmp_path / "store", public_base_url="http://localhost:8000")
    key = clip_cache_key("abc123def456")

    assert storage.object_exists(key) is False
    with pytest.raises(StorageNotFoundError):
        storage.get_bytes(key)

    payload = b"wav-bytes"
    assert storage.put_bytes(key, payload, content_type="audio/wav") == key
    assert storage.object_exists(key) is True
    assert storage.get_bytes(key) == payload
    assert "abc123def456.wav" in storage.generate_presigned_get_url(key)

    with pytest.raises(ValueError):
        storage.put_bytes("../escape.wav", b"nope")

    vid = uuid.uuid4()
    storage.put_bytes(voice_dataset_clip_key(vid, 0), b"a")
    storage.put_bytes(voice_dataset_clip_key(vid, 1), b"b")
    assert count_voice_dataset_clips(storage, vid) == 2


def test_r2_backend_roundtrip_and_cdn_get(tmp_path: Path) -> None:
    del tmp_path
    client = _FakeS3Client()
    storage = R2StorageBackend(
        bucket_name="audiobook-studio",
        endpoint_url="https://example.r2.cloudflarestorage.com",
        access_key_id="ak",
        secret_access_key="sk",
        public_cdn_url="https://cdn.example",
        s3_client=client,
    )
    key = sound_vault_key("ambience", "rain_on_window")
    storage.put_bytes(key, b"loop", content_type="audio/wav")
    assert storage.object_exists(key) is True
    assert storage.get_bytes(key) == b"loop"
    assert storage.generate_presigned_get_url(key).startswith("https://cdn.example/")
    assert key in storage.list_keys_with_prefix("sound_vault/ambience")


def test_get_storage_backend_local_mode(tmp_path: Path, monkeypatch: Any) -> None:
    del monkeypatch
    settings = Settings(
        storage_mode="local",
        local_storage_path=str(tmp_path / "local"),
        public_webhook_base_url="http://127.0.0.1:8000",
    )
    backend = get_storage_backend(settings)
    assert isinstance(backend, LocalDiskStorageBackend)
    key = voice_ref_wav_key(uuid.uuid4())
    backend.put_bytes(key, b"ref")
    assert backend.get_bytes(key) == b"ref"
