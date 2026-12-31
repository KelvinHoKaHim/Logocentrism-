"""CLI to run the 10-line EN/ZH/YUE TTS benchmark against mock or RunPod (T6.3).

Usage:
    python -m scripts.benchmark_tts_endpoint --provider mock
    python -m scripts.benchmark_tts_endpoint --provider runpod --json-out benchmark.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from app.config import get_settings
from app.services.storage import get_storage_backend
from app.services.tts import MockTTSProvider, RunPodVoxCPMProvider, TTSProvider
from app.services.tts.benchmark import run_ten_line_benchmark


def main() -> int:
    settings = get_settings()
    parser = argparse.ArgumentParser(description="Run 10-line EN/ZH/YUE TTS benchmark.")
    parser.add_argument(
        "--provider",
        choices=("mock", "runpod"),
        default="mock" if settings.tts_provider == "mock" else "runpod",
    )
    parser.add_argument("--max-cold-start", type=float, default=25.0)
    parser.add_argument("--min-rtf", type=float, default=15.0)
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args()

    provider: TTSProvider
    if args.provider == "mock":
        provider = MockTTSProvider()
    else:
        endpoint_id = (settings.runpod_voxcpm_endpoint_id or "").strip()
        if not endpoint_id:
            raise SystemExit(
                "RUNPOD_VOXCPM_ENDPOINT_ID is required for --provider runpod "
                "(do not reuse RUNPOD_TTS_ENDPOINT_ID / GPT-SoVITS)."
            )
        provider = RunPodVoxCPMProvider(
            api_key=settings.runpod_api_key,
            endpoint_id=endpoint_id,
            storage=get_storage_backend(settings),
            model_version=settings.tts_model_version,
            webhook_base_url=settings.public_webhook_base_url,
        )

    report = asyncio.run(
        run_ten_line_benchmark(
            provider,
            max_cold_start_s=args.max_cold_start,
            min_rtf=args.min_rtf,
        )
    )

    print(
        f"{'Idx':>3}  {'Category':<18}  {'Lang':<4}  {'Wall(s)':>7}  {'Audio(s)':>8}  "
        f"{'RTF':>7}  {'LUFS':>6}  {'dBTP':>6}  {'Clip':>4}"
    )
    for line in report.lines:
        print(
            f"{line.line_index:>3}  {line.category:<18}  {line.lang:<4}  "
            f"{line.wall_seconds:>7.3f}  {line.audio_seconds:>8.2f}  {line.rtf:>7.1f}  "
            f"{line.mastered_lufs:>6.1f}  {line.mastered_peak_dbtp:>6.2f}  "
            f"{line.raw_clipped_samples:>4}"
        )
    print(
        f"\nCold start: {report.cold_start_seconds:.3f}s (< {report.max_cold_start_s:.1f}s: "
        f"{report.cold_start_passed}) | Steady RTF: {report.steady_state_rtf:.1f}x "
        f"(>= {report.min_rtf:.1f}x: {report.rtf_passed}) | Zero clipping: "
        f"{report.zero_clipping_passed} (max peak {report.max_mastered_peak_dbtp:.2f} dBTP) | "
        f"Mean LUFS: {report.mean_mastered_lufs:.1f} | OVERALL: "
        f"{'PASS' if report.passed else 'FAIL'}"
    )

    if args.json_out is not None:
        args.json_out.write_text(
            json.dumps(report.model_dump(), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
