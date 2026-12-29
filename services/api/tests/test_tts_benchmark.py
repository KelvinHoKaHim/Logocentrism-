"""Tests for T6.3 RunPod Serverless deployment helper and 10-line EN/ZH/YUE benchmark."""

from __future__ import annotations

import io
import json

import httpx
import numpy as np
import soundfile as sf

from app.config import Settings
from app.services.tts import EmotionClipConfig, MockTTSProvider, TTSProvider, VoiceConfig
from app.services.tts.benchmark import (
    BENCHMARK_10_LINES,
    deploy_serverless_endpoint,
    run_ten_line_benchmark,
)


class _ClippedTTSProvider(TTSProvider):
    async def synthesize_line(
        self,
        text: str,
        lang: str,
        voice_config: VoiceConfig,
        emotion_clip: EmotionClipConfig | None,
        speed_factor: float,
    ) -> bytes:
        del text, lang, voice_config, emotion_clip, speed_factor
        sr = 32_000
        pcm = np.ones(sr, dtype=np.float32)  # full-scale clipped square wave
        buf = io.BytesIO()
        sf.write(buf, pcm, sr, format="WAV", subtype="PCM_16")
        return buf.getvalue()


def test_benchmark_suite_covers_all_required_categories() -> None:
    assert len(BENCHMARK_10_LINES) == 10
    categories = {item.category for item in BENCHMARK_10_LINES}
    assert categories == {"en_nonfiction", "zh_fiction", "yue_literary", "yue_code_switched"}
    langs = {item.lang for item in BENCHMARK_10_LINES}
    assert langs == {"en", "zh", "yue"}


async def test_mock_benchmark_passes_all_t63_gates() -> None:
    report = await run_ten_line_benchmark(MockTTSProvider())
    assert report.line_count == 10
    assert report.cold_start_passed is True
    assert report.rtf_passed is True
    assert report.zero_clipping_passed is True
    assert report.passed is True
    assert report.cold_start_seconds < 25.0
    assert report.steady_state_rtf >= 15.0
    assert report.max_mastered_peak_dbtp <= -1.45
    assert -21.0 <= report.mean_mastered_lufs <= -17.0


async def test_benchmark_detects_slow_cold_start_low_rtf_and_clipping() -> None:
    slow_times = [28.0] + [3.0] * 9
    slow_report = await run_ten_line_benchmark(
        MockTTSProvider(),
        simulated_wall_times_s=slow_times,
    )
    assert slow_report.cold_start_passed is False
    assert slow_report.rtf_passed is False
    assert slow_report.zero_clipping_passed is True
    assert slow_report.passed is False

    clipped_report = await run_ten_line_benchmark(_ClippedTTSProvider())
    assert clipped_report.total_raw_clipped_samples > 0
    assert clipped_report.zero_clipping_passed is False
    assert clipped_report.passed is False


async def test_deploy_serverless_endpoint_sends_flashboot_and_r2_env() -> None:
    captured: list[dict] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        assert "api_key" not in request.url.params
        assert request.headers.get("Authorization") == "Bearer rp-test-key"
        body = json.loads(request.content.decode("utf-8"))
        captured.append(body)
        if "SaveTemplate" in body["query"]:
            return httpx.Response(
                200,
                json={"data": {"saveTemplate": {"id": "tpl-123"}}},
            )
        return httpx.Response(
            200,
            json={"data": {"saveEndpoint": {"id": "ep-456"}}},
        )

    settings = Settings(
        runpod_api_key="rp-test-key",
        r2_endpoint_url="https://acct.r2.cloudflarestorage.com",
        r2_bucket_name="audiobook-studio",
        r2_access_key_id="ak",
        r2_secret_access_key="sk",
        runpod_webhook_secret="whsec",
        tts_model_version="gptsovits-v2pro-1.0",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
        result = await deploy_serverless_endpoint(
            image_name="ghcr.io/kelvinhokahim/logocentrism-tts-worker:latest",
            settings=settings,
            http_client=client,
        )

    assert result["template_id"] == "tpl-123"
    assert result["endpoint_id"] == "ep-456"
    assert result["flashboot"] is True
    assert len(captured) == 2

    tpl_env = {entry["key"]: entry["value"] for entry in captured[0]["variables"]["input"]["env"]}
    assert tpl_env["R2_BUCKET_NAME"] == "audiobook-studio"
    assert tpl_env["RUNPOD_WEBHOOK_SECRET"] == "whsec"
    assert captured[0]["variables"]["input"]["isServerless"] is True

    ep_input = captured[1]["variables"]["input"]
    assert ep_input["templateId"] == "tpl-123"
    assert ep_input["gpuIds"] == "ADA_24,AMPERE_24"
    assert ep_input["flashboot"] is True
