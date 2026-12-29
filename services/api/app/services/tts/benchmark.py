"""RunPod Serverless endpoint deployment and 10-line EN/ZH/YUE benchmark suite (T6.3)."""

from __future__ import annotations

import io
import math
import time
import uuid
from collections.abc import Sequence
from typing import Any, Literal

import httpx
import numpy as np
import pyloudnorm as pyln
import soundfile as sf
from pydantic import BaseModel

from app.config import Settings, get_settings
from app.services.audio_master import (
    CEILING_DBTP,
    MASTER_SAMPLE_RATE,
    TARGET_LUFS,
    normalize_wav_ebu_r128,
)
from app.services.tts.base import EmotionClipConfig, TTSProvider, VoiceConfig
from app.services.tts.runpod_gptsovits import RUNPOD_GRAPHQL_URL, RunPodDispatchError

BenchmarkCategory = Literal[
    "en_nonfiction",
    "zh_fiction",
    "yue_literary",
    "yue_code_switched",
]

ARTHUR_VOICE_ID = uuid.UUID("00000000-0000-4000-8000-000000000101")
CHI_YUEN_VOICE_ID = uuid.UUID("00000000-0000-4000-8000-000000000103")
HIU_TUNG_VOICE_ID = uuid.UUID("00000000-0000-4000-8000-000000000104")
MINGXUAN_VOICE_ID = uuid.UUID("00000000-0000-4000-8000-000000000105")
WANQING_VOICE_ID = uuid.UUID("00000000-0000-4000-8000-000000000106")


class BenchmarkLineSpec(BaseModel):
    """Single line in the canonical T6.3 10-line EN/ZH/YUE benchmark suite."""

    line_index: int
    category: BenchmarkCategory
    lang: Literal["en", "zh", "yue"]
    voice_id: uuid.UUID
    voice_name: str
    model_type: Literal["zero_shot", "finetuned_v2pro"] = "finetuned_v2pro"
    emotion_slot: Literal["neutral", "warm", "tense", "sad", "excited"] = "neutral"
    speed_factor: float = 1.0
    text: str
    ref_text: str


BENCHMARK_10_LINES: list[BenchmarkLineSpec] = [
    BenchmarkLineSpec(
        line_index=0,
        category="en_nonfiction",
        lang="en",
        voice_id=ARTHUR_VOICE_ID,
        voice_name="Arthur Pendelton",
        emotion_slot="neutral",
        speed_factor=0.98,
        text=(
            "In Ch. 4, we examine why central banks struggled to anchor inflation "
            "expectations during the 1970s energy shock."
        ),
        ref_text=(
            "The ledger rested undisturbed beside the brass reading lamp "
            "as dusk settled over the library."
        ),
    ),
    BenchmarkLineSpec(
        line_index=1,
        category="en_nonfiction",
        lang="en",
        voice_id=ARTHUR_VOICE_ID,
        voice_name="Arthur Pendelton",
        emotion_slot="warm",
        speed_factor=1.0,
        text=(
            "Crucially, institutional credibility is built over decades "
            "yet can erode in a single reckless fiscal quarter."
        ),
        ref_text="You are always welcome here, no matter how late the evening train arrives.",
    ),
    BenchmarkLineSpec(
        line_index=2,
        category="en_nonfiction",
        lang="en",
        voice_id=ARTHUR_VOICE_ID,
        voice_name="Arthur Pendelton",
        emotion_slot="neutral",
        speed_factor=1.02,
        text=(
            "Between 1973 and 1981, real output slowed by 2.4 percent while "
            "benchmark yields climbed above Dr. Burns's earlier forecasts."
        ),
        ref_text=(
            "The ledger rested undisturbed beside the brass reading lamp "
            "as dusk settled over the library."
        ),
    ),
    BenchmarkLineSpec(
        line_index=3,
        category="zh_fiction",
        lang="zh",
        voice_id=MINGXUAN_VOICE_ID,
        voice_name="Mingxuan Zhou (周明軒)",
        emotion_slot="neutral",
        speed_factor=0.98,
        text="窗外的雨声渐渐低沉下来，老城石板路在夜色里泛起微弱的冷光。",
        ref_text="窗外的雨势渐渐平稳下来，书桌上的旧地图在台灯下泛出淡淡的光泽。",
    ),
    BenchmarkLineSpec(
        line_index=4,
        category="zh_fiction",
        lang="zh",
        voice_id=WANQING_VOICE_ID,
        voice_name="Wanqing Su (蘇婉清)",
        model_type="zero_shot",
        emotion_slot="sad",
        speed_factor=0.95,
        text="我把那封没寄出的信收进抽屉，终究还是没敢回头看你一眼。",
        ref_text="信纸折好了又打开，终究还是没能写下最后那句告别。",
    ),
    BenchmarkLineSpec(
        line_index=5,
        category="yue_literary",
        lang="yue",
        voice_id=CHI_YUEN_VOICE_ID,
        voice_name="Chi-Yuen Chan (陳志遠)",
        emotion_slot="neutral",
        speed_factor=0.98,
        text="維多利亞港的夜霧緩緩散開，遠處渡輪的汽笛聲在海面上迴盪。",
        ref_text="雨點打喺渡輪碼頭嘅玻璃上，遠處維港嘅燈光慢慢散開。",
    ),
    BenchmarkLineSpec(
        line_index=6,
        category="yue_literary",
        lang="yue",
        voice_id=CHI_YUEN_VOICE_ID,
        voice_name="Chi-Yuen Chan (陳志遠)",
        emotion_slot="tense",
        speed_factor=0.96,
        text="他凝視著桌上那份泛黃的檔案，明白今夜再也沒有退縮的餘地。",
        ref_text="你唔使再講，件事比我想像中更加複雜，我自己處理。",
    ),
    BenchmarkLineSpec(
        line_index=7,
        category="yue_literary",
        lang="yue",
        voice_id=CHI_YUEN_VOICE_ID,
        voice_name="Chi-Yuen Chan (陳志遠)",
        emotion_slot="warm",
        speed_factor=1.0,
        text="經歷漫長風雨之後，人們才學會珍惜眼前這盞安穩的燈火。",
        ref_text="返到嚟就好喇，唔使急，慢慢坐低飲啖熱茶先。",
    ),
    BenchmarkLineSpec(
        line_index=8,
        category="yue_code_switched",
        lang="yue",
        voice_id=HIU_TUNG_VOICE_ID,
        voice_name="Hiu-Tung Lam (林曉彤)",
        emotion_slot="warm",
        speed_factor=1.0,
        text="唔緊要呀，我同你一齊 check 一次份 draft，實趕得切個 deadline。",
        ref_text="唔緊要呀，我同你一齊睇一次份 draft，實會諗到辦法。",
    ),
    BenchmarkLineSpec(
        line_index=9,
        category="yue_code_switched",
        lang="yue",
        voice_id=HIU_TUNG_VOICE_ID,
        voice_name="Hiu-Tung Lam (林曉彤)",
        emotion_slot="excited",
        speed_factor=1.02,
        text="等陣先！你睇下個 harbor schedule，最後一班 ferry 仲有十分鐘開。",
        ref_text="你快啲過嚟睇！個展覽嘅光影效果靚到好似電影一樣。",
    ),
]


class BenchmarkLineResult(BaseModel):
    """Per-line latency, RTF, loudness, and clipping metrics."""

    line_index: int
    category: BenchmarkCategory
    lang: str
    voice_name: str
    wall_seconds: float
    audio_seconds: float
    rtf: float
    raw_clipped_samples: int
    mastered_clipped_samples: int
    mastered_lufs: float
    mastered_peak_dbtp: float


class BenchmarkReport(BaseModel):
    """Aggregate T6.3 benchmark report evaluated against cold-start, RTF, and clipping gates."""

    line_count: int
    cold_start_seconds: float
    max_cold_start_s: float
    steady_state_wall_seconds: float
    steady_state_audio_seconds: float
    steady_state_rtf: float
    overall_rtf: float
    min_rtf: float
    total_raw_clipped_samples: int
    total_mastered_clipped_samples: int
    max_mastered_peak_dbtp: float
    mean_mastered_lufs: float
    cold_start_passed: bool
    rtf_passed: bool
    zero_clipping_passed: bool
    passed: bool
    lines: list[BenchmarkLineResult]


async def deploy_serverless_endpoint(
    *,
    image_name: str,
    endpoint_name: str = "audiobook-gptsovits-v2pro",
    gpu_ids: str = "ADA_24,AMPERE_24",
    workers_min: int = 0,
    workers_max: int = 3,
    idle_timeout: int = 5,
    flashboot: bool = True,
    container_registry_auth_id: str = "",
    settings: Settings | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Create/update a stateless RunPod Serverless template and FlashBoot endpoint via GraphQL."""
    cfg = settings or get_settings()
    if not cfg.runpod_api_key:
        raise RunPodDispatchError("RUNPOD_API_KEY is required to deploy a RunPod endpoint.")

    template_mutation = """
    mutation SaveTemplate($input: SaveTemplateInput!) {
      saveTemplate(input: $input) {
        id
        name
        imageName
      }
    }
    """
    template_input: dict[str, Any] = {
        "name": f"{endpoint_name}-tpl",
        "imageName": image_name,
        "isServerless": True,
        "containerDiskInGb": 20,
        "dockerArgs": "",
        "env": [
            {"key": "R2_ENDPOINT_URL", "value": cfg.r2_endpoint_url},
            {"key": "R2_BUCKET_NAME", "value": cfg.r2_bucket_name},
            {"key": "R2_ACCESS_KEY_ID", "value": cfg.r2_access_key_id},
            {"key": "R2_SECRET_ACCESS_KEY", "value": cfg.r2_secret_access_key},
            {"key": "RUNPOD_WEBHOOK_SECRET", "value": cfg.runpod_webhook_secret},
            {"key": "MODEL_VERSION", "value": cfg.tts_model_version},
        ],
    }
    if container_registry_auth_id.strip():
        template_input["containerRegistryAuthId"] = container_registry_auth_id.strip()
    template_variables = {"input": template_input}

    endpoint_mutation = """
    mutation SaveEndpoint($input: EndpointInput!) {
      saveEndpoint(input: $input) {
        id
        name
        gpuIds
        workersMin
        workersMax
        idleTimeout
      }
    }
    """

    auth_headers = {
        "Authorization": f"Bearer {cfg.runpod_api_key}",
        "Content-Type": "application/json",
    }
    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=30.0)
    try:
        tpl_resp = await client.post(
            RUNPOD_GRAPHQL_URL,
            headers=auth_headers,
            json={"query": template_mutation, "variables": template_variables},
        )
        tpl_resp.raise_for_status()
        tpl_payload = dict(tpl_resp.json())
        if tpl_payload.get("errors"):
            raise RunPodDispatchError(f"RunPod saveTemplate failed: {tpl_payload['errors']}")
        template_id = str(tpl_payload["data"]["saveTemplate"]["id"])

        ep_variables = {
            "input": {
                "name": endpoint_name,
                "templateId": template_id,
                "gpuIds": gpu_ids,
                "workersMin": workers_min,
                "workersMax": workers_max,
                "idleTimeout": idle_timeout,
                "scalerType": "QUEUE_DELAY",
                "scalerValue": 4,
                "flashboot": flashboot,
            }
        }
        ep_resp = await client.post(
            RUNPOD_GRAPHQL_URL,
            headers=auth_headers,
            json={"query": endpoint_mutation, "variables": ep_variables},
        )
        ep_resp.raise_for_status()
        ep_payload = dict(ep_resp.json())
        if ep_payload.get("errors"):
            raise RunPodDispatchError(f"RunPod saveEndpoint failed: {ep_payload['errors']}")
        endpoint_id = str(ep_payload["data"]["saveEndpoint"]["id"])

        return {
            "template_id": template_id,
            "endpoint_id": endpoint_id,
            "gpu_ids": gpu_ids,
            "flashboot": flashboot,
            "workers_min": workers_min,
            "workers_max": workers_max,
            "idle_timeout": idle_timeout,
        }
    finally:
        if owns_client:
            await client.aclose()


def _measure_lufs(pcm: np.ndarray, sample_rate: int = MASTER_SAMPLE_RATE) -> float:
    if pcm.size == 0:
        return -70.0
    duration_s = pcm.size / sample_rate
    block_size = min(0.400, max(0.050, duration_s * 0.75))
    meter = pyln.Meter(sample_rate, block_size=block_size)
    loudness = float(meter.integrated_loudness(pcm.astype(np.float64)))
    return loudness if math.isfinite(loudness) else -70.0


async def run_ten_line_benchmark(
    tts_provider: TTSProvider,
    *,
    max_cold_start_s: float = 25.0,
    min_rtf: float = 15.0,
    simulated_wall_times_s: Sequence[float] | None = None,
) -> BenchmarkReport:
    """Run the 10-line EN/ZH/YUE benchmark and check T6.3 pass/fail criteria."""
    if simulated_wall_times_s is not None and len(simulated_wall_times_s) != len(
        BENCHMARK_10_LINES
    ):
        raise ValueError(
            f"simulated_wall_times_s must have length {len(BENCHMARK_10_LINES)}."
        )

    results: list[BenchmarkLineResult] = []
    for idx, spec in enumerate(BENCHMARK_10_LINES):
        voice_cfg = VoiceConfig(
            voice_id=spec.voice_id,
            name=spec.voice_name,
            model_type=spec.model_type,
            gpt_ckpt_r2_key=(
                f"voices/{spec.voice_id}/weights/gpt.ckpt"
                if spec.model_type == "finetuned_v2pro"
                else None
            ),
            sovits_pth_r2_key=(
                f"voices/{spec.voice_id}/weights/sovits.pth"
                if spec.model_type == "finetuned_v2pro"
                else None
            ),
        )
        emotion_cfg = EmotionClipConfig(
            slot=spec.emotion_slot,
            r2_wav_key=f"voices/{spec.voice_id}/emotions/{spec.emotion_slot}.wav",
            ref_text=spec.ref_text,
            ref_lang=spec.lang,
        )

        t0 = time.perf_counter()
        wav_bytes = await tts_provider.synthesize_line(
            text=spec.text,
            lang=spec.lang,
            voice_config=voice_cfg,
            emotion_clip=emotion_cfg,
            speed_factor=spec.speed_factor,
        )
        measured_wall = time.perf_counter() - t0
        wall_s = (
            float(simulated_wall_times_s[idx])
            if simulated_wall_times_s is not None
            else measured_wall
        )

        raw, src_sr = sf.read(io.BytesIO(wav_bytes), dtype="float32", always_2d=True)
        raw_mono = raw.mean(axis=1).astype(np.float32)
        audio_s = raw_mono.size / float(src_sr) if src_sr > 0 else 0.0
        raw_clipped = int(np.sum(np.abs(raw_mono) >= 0.999))

        mastered = normalize_wav_ebu_r128(
            wav_bytes,
            target_lufs=TARGET_LUFS,
            ceiling_dbtp=CEILING_DBTP,
            sample_rate=MASTER_SAMPLE_RATE,
        )
        mastered_clipped = int(np.sum(np.abs(mastered) >= 0.999))
        peak_linear = float(np.max(np.abs(mastered))) if mastered.size > 0 else 0.0
        peak_dbtp = 20.0 * math.log10(max(peak_linear, 1e-9))
        lufs = _measure_lufs(mastered, MASTER_SAMPLE_RATE)

        results.append(
            BenchmarkLineResult(
                line_index=spec.line_index,
                category=spec.category,
                lang=spec.lang,
                voice_name=spec.voice_name,
                wall_seconds=round(wall_s, 4),
                audio_seconds=round(audio_s, 3),
                rtf=round(audio_s / max(wall_s, 1e-6), 2),
                raw_clipped_samples=raw_clipped,
                mastered_clipped_samples=mastered_clipped,
                mastered_lufs=round(lufs, 2),
                mastered_peak_dbtp=round(peak_dbtp, 2),
            )
        )

    cold_start_s = results[0].wall_seconds
    steady_wall_s = sum(r.wall_seconds for r in results[1:])
    steady_audio_s = sum(r.audio_seconds for r in results[1:])
    total_wall_s = sum(r.wall_seconds for r in results)
    total_audio_s = sum(r.audio_seconds for r in results)

    steady_rtf = steady_audio_s / max(steady_wall_s, 1e-6)
    overall_rtf = total_audio_s / max(total_wall_s, 1e-6)

    total_raw_clipped = sum(r.raw_clipped_samples for r in results)
    total_mastered_clipped = sum(r.mastered_clipped_samples for r in results)
    max_peak_dbtp = max(r.mastered_peak_dbtp for r in results)
    mean_lufs = sum(r.mastered_lufs for r in results) / len(results)

    cold_start_passed = cold_start_s < max_cold_start_s
    rtf_passed = steady_rtf >= min_rtf
    zero_clipping_passed = (
        total_raw_clipped == 0
        and total_mastered_clipped == 0
        and max_peak_dbtp <= -1.45
    )

    return BenchmarkReport(
        line_count=len(results),
        cold_start_seconds=round(cold_start_s, 4),
        max_cold_start_s=max_cold_start_s,
        steady_state_wall_seconds=round(steady_wall_s, 4),
        steady_state_audio_seconds=round(steady_audio_s, 3),
        steady_state_rtf=round(steady_rtf, 2),
        overall_rtf=round(overall_rtf, 2),
        min_rtf=min_rtf,
        total_raw_clipped_samples=total_raw_clipped,
        total_mastered_clipped_samples=total_mastered_clipped,
        max_mastered_peak_dbtp=round(max_peak_dbtp, 2),
        mean_mastered_lufs=round(mean_lufs, 2),
        cold_start_passed=cold_start_passed,
        rtf_passed=rtf_passed,
        zero_clipping_passed=zero_clipping_passed,
        passed=cold_start_passed and rtf_passed and zero_clipping_passed,
        lines=results,
    )
