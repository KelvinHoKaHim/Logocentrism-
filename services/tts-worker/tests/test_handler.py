"""Unit tests for RunPod Serverless handler R2 caching, batch handling, and HMAC webhook (T6.1)."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

from app.routers.webhooks import verify_runpod_hmac
from botocore.exceptions import ClientError

import handler as worker_handler


class _FakeR2S3:
    def __init__(self, seed_objects: dict[str, bytes]) -> None:
        self.objects = dict(seed_objects)

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        del Bucket
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey", "Message": "Missing"}}, "GetObject")
        return {"Body": io.BytesIO(self.objects[Key])}

    def head_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        del Bucket
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "404", "Message": "Missing"}}, "HeadObject")
        return {"ContentLength": len(self.objects[Key])}

    def put_object(self, *, Bucket: str, Key: str, Body: bytes, ContentType: str) -> None:
        del Bucket, ContentType
        self.objects[Key] = Body


class _MockEngine:
    def __init__(self) -> None:
        self.base_loads = 0
        self.weight_switches: list[tuple[str | None, str | None]] = []
        self.calls: list[dict[str, Any]] = []

    def load_base_weights(self, base_dir: Path) -> None:
        del base_dir
        self.base_loads += 1

    def set_voice_weights(self, gpt_ckpt_path: Path | None, sovits_pth_path: Path | None) -> None:
        self.weight_switches.append(
            (
                gpt_ckpt_path.name if gpt_ckpt_path else None,
                sovits_pth_path.name if sovits_pth_path else None,
            )
        )

    def synthesize_single_line(
        self,
        *,
        text: str,
        lang: str,
        ref_wav_path: Path,
        ref_text: str,
        ref_lang: str,
        speed_factor: float,
        cut_method: str = "cut0",
    ) -> bytes:
        assert cut_method == "cut0"
        assert ref_wav_path.is_file()
        self.calls.append(
            {
                "text": text,
                "lang": lang,
                "ref_text": ref_text,
                "ref_lang": ref_lang,
                "speed_factor": speed_factor,
            }
        )
        return f"WAV:{text}".encode()


def test_handler_caches_r2_weights_synthesizes_batch_and_signs_webhook(tmp_path: Path) -> None:
    gpt_key = "voices/v1/weights/gpt.ckpt"
    sovits_key = "voices/v1/weights/sovits.pth"
    emo_key = "voices/v1/emotions/tense.wav"
    s3 = _FakeR2S3(
        {
            gpt_key: b"ckpt-bytes",
            sovits_key: b"pth-bytes",
            emo_key: b"RIFF-EMO-WAV",
        }
    )
    cache = worker_handler.R2AssetCache(
        bucket_name="audiobook-studio",
        cache_dir=tmp_path / "r2_cache",
        s3_client=s3,
    )
    state = worker_handler.BaseWeightState(base_dir=tmp_path / "base")
    engine = _MockEngine()
    webhook_posts: list[dict[str, Any]] = []

    def _fake_post(url: str, *, content: bytes, headers: dict[str, str], timeout: float) -> None:
        del timeout
        webhook_posts.append({"url": url, "content": content, "headers": headers})

    secret = "runpod-hmac-test-secret"
    event = {
        "input": {
            "job_id": "job-123",
            "chapter_id": "ch-1",
            "webhook_url": "https://api.example.com/v1/webhooks/runpod",
            "lines": [
                {
                    "line_id": "l0",
                    "text": "Line zero.",
                    "lang": "yue",
                    "voice_id": "v1",
                    "emotion_slot": "tense",
                    "speed_factor": 0.95,
                    "emotion_r2_wav_key": emo_key,
                    "ref_text": "Ref",
                    "ref_lang": "yue",
                    "gpt_ckpt_r2_key": gpt_key,
                    "sovits_pth_r2_key": sovits_key,
                },
                {
                    "line_id": "l1",
                    "text": "Line one.",
                    "lang": "yue",
                    "voice_id": "v1",
                    "emotion_slot": "tense",
                    "speed_factor": 1.0,
                    "emotion_r2_wav_key": emo_key,
                    "ref_text": "Ref",
                    "ref_lang": "yue",
                    "gpt_ckpt_r2_key": gpt_key,
                    "sovits_pth_r2_key": sovits_key,
                },
            ],
        }
    }

    result = worker_handler.process_batch_request(
        event,
        state=state,
        engine=engine,
        r2_cache=cache,
        webhook_secret=secret,
        http_post=_fake_post,
    )

    # FlashBoot base weights loaded exactly once; re-running stays at 1
    assert engine.base_loads == 1
    # Weights and emotion clip downloaded only once across 2 lines
    assert cache.downloads == [gpt_key, sovits_key, emo_key]
    assert len(engine.weight_switches) == 1
    assert len(engine.calls) == 2
    assert result["status"] == "succeeded"
    assert len(result["results"]) == 2
    for item in result["results"]:
        assert item["cache_hit"] is False
        assert item["clip_r2_key"] == f"clips/{item['clip_hash']}.wav"
        assert item["clip_r2_key"] in s3.objects

    # Verify HMAC-signed webhook payload is accepted by FastAPI verifier
    assert len(webhook_posts) == 1
    post = webhook_posts[0]
    assert post["url"] == "https://api.example.com/v1/webhooks/runpod"
    assert verify_runpod_hmac(post["content"], post["headers"]["X-RunPod-Signature"], secret)
    assert json.loads(post["content"].decode("utf-8"))["job_id"] == "job-123"

    # Re-running the same batch hits R2 clip cache with zero additional synthesis
    second = worker_handler.process_batch_request(
        event,
        state=state,
        engine=engine,
        r2_cache=cache,
        webhook_secret=secret,
        http_post=_fake_post,
    )
    assert engine.base_loads == 1
    assert len(engine.calls) == 2
    assert all(item["cache_hit"] is True for item in second["results"])


def test_normalize_gptsovits_lang() -> None:
    assert worker_handler.normalize_gptsovits_lang("en") == "en"
    assert worker_handler.normalize_gptsovits_lang("zh") == "zh"
    assert worker_handler.normalize_gptsovits_lang("yue") == "yue"
    assert worker_handler.normalize_gptsovits_lang("mixed") == "auto_yue"
    assert worker_handler.normalize_gptsovits_lang("AUTO_YUE") == "auto_yue"
    assert worker_handler.normalize_gptsovits_lang("unknown-lang") == "auto_yue"


def test_adapter_resets_to_base_weights_and_guards_placeholders(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    base_dir = tmp_path / "pretrained_models"
    base_gpt = base_dir / "s1v3.ckpt"
    base_sovits = base_dir / "v2Pro" / "s2Gv2Pro.pth"
    base_gpt.parent.mkdir(parents=True, exist_ok=True)
    base_sovits.parent.mkdir(parents=True, exist_ok=True)
    base_gpt.write_bytes(b"g" * 2048)
    base_sovits.write_bytes(b"s" * 2048)

    placeholder_gpt = tmp_path / "mock_gpt.ckpt"
    placeholder_gpt.write_bytes(b"starter-gpt-weights:101")
    real_custom_sovits = tmp_path / "custom_sovits.pth"
    real_custom_sovits.write_bytes(b"r" * 4096)

    get_calls: list[tuple[str, dict[str, Any]]] = []
    post_calls: list[tuple[str, dict[str, Any]]] = []

    class _FakeResp:
        def __init__(self, content: bytes = b"RIFF") -> None:
            self.content = content
            self.status_code = 200

        def raise_for_status(self) -> None:
            return None

    def _fake_get(url: str, *, params: dict[str, Any] | None = None, timeout: float) -> _FakeResp:
        del timeout
        get_calls.append((url, dict(params or {})))
        return _FakeResp()

    def _fake_post(url: str, *, json: dict[str, Any], timeout: float) -> _FakeResp:
        del timeout
        post_calls.append((url, json))
        return _FakeResp(b"RIFF-SYNTH")

    monkeypatch.setattr(worker_handler.httpx, "get", _fake_get)
    monkeypatch.setattr(worker_handler.httpx, "post", _fake_post)

    adapter = worker_handler.GPTSoVITSAdapter("http://127.0.0.1:9880")
    adapter.load_base_weights(base_dir)

    # Placeholder GPT checkpoint falls back to base; valid custom SoVITS is used.
    adapter.set_voice_weights(placeholder_gpt, real_custom_sovits)
    assert get_calls[0][1]["weights_path"] == str(base_gpt)
    assert get_calls[1][1]["weights_path"] == str(real_custom_sovits)

    # Passing None (switching back to zero-shot) resets both models to base v2Pro.
    adapter.set_voice_weights(None, None)
    assert get_calls[2][1]["weights_path"] == str(base_gpt)
    assert get_calls[3][1]["weights_path"] == str(base_sovits)

    # Synthesize normalizes "mixed" to "auto_yue" so api_v2.py never rejects it.
    ref_wav = tmp_path / "ref.wav"
    ref_wav.write_bytes(b"RIFF")
    out = adapter.synthesize_single_line(
        text="Check 一次份 draft。",
        lang="mixed",
        ref_wav_path=ref_wav,
        ref_text="Ref",
        ref_lang="mixed",
        speed_factor=1.0,
    )
    assert out == b"RIFF-SYNTH"
    assert post_calls[0][1]["text_lang"] == "auto_yue"
    assert post_calls[0][1]["prompt_lang"] == "auto_yue"
    assert post_calls[0][1]["text_split_method"] == "cut0"


def test_missing_custom_weights_fall_back_to_zero_shot(tmp_path: Path) -> None:
    emo_key = "voices/v2/emotions/neutral.wav"
    s3 = _FakeR2S3({emo_key: b"RIFF-EMO-WAV"})
    cache = worker_handler.R2AssetCache(
        bucket_name="audiobook-studio",
        cache_dir=tmp_path / "r2_cache",
        s3_client=s3,
    )
    state = worker_handler.BaseWeightState(base_dir=tmp_path / "base")
    engine = _MockEngine()

    event = {
        "input": {
            "job_id": "job-missing-weights",
            "chapter_id": "ch-2",
            "lines": [
                {
                    "line_id": "l0",
                    "text": "Fallback to zero shot.",
                    "lang": "en",
                    "voice_id": "v2",
                    "emotion_slot": "neutral",
                    "speed_factor": 1.0,
                    "emotion_r2_wav_key": emo_key,
                    "ref_text": "Ref",
                    "ref_lang": "en",
                    "gpt_ckpt_r2_key": "voices/v2/weights/gpt.ckpt",
                    "sovits_pth_r2_key": "voices/v2/weights/sovits.pth",
                }
            ],
        }
    }

    result = worker_handler.process_batch_request(
        event,
        state=state,
        engine=engine,
        r2_cache=cache,
    )
    assert result["status"] == "succeeded"
    assert len(engine.calls) == 1
    assert engine.weight_switches == []
    assert state.active_gpt_ckpt is None
    assert state.active_sovits_pth is None
