"""Benchmark the Runpod Serverless CPU PDF parser against local PyMuPDF4LLM timings.

Never prints book prose or secrets; reports only timings, counts, RSS, parity booleans,
and estimated Runpod CPU cost.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

from app.config import get_settings
from app.services.parsers.pdf_parser import parse_pdf
from app.services.parsers.runpod_pdf_client import (
    RunPodPDFParserClient,
    deserialize_parsed_book_gz,
)
from app.services.storage import get_storage_backend
from app.services.tts.runpod_voxcpm import RUNPOD_REST_API_BASE, RUNPOD_USER_AGENT

DEFAULT_R2_PDF_KEY = (
    "uploads/00000000-0000-4000-8000-000000000001/"
    "4681891c-010b-44e3-9875-03dfa7b7b362/source.pdf"
)
LOCAL_FULL_BOOK_SECONDS = 219.03
LOCAL_FULL_BOOK_PAGES = 1710
FLY_APPROX_SECONDS_PER_PAGE = 10.0

SERVERLESS_RATE_PER_VCPU_HR: dict[str, float] = {
    "cpu3c": 0.036,
    "cpu3g": 0.050,
    "cpu5c": 0.042,
    "cpu5g": 0.055,
}


async def _fetch_endpoint_cpu_specs(api_key: str, endpoint_id: str) -> list[dict[str, Any]]:
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(
            f"{RUNPOD_REST_API_BASE}/serverless/{endpoint_id}",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Accept": "application/json",
                "User-Agent": RUNPOD_USER_AGENT,
            },
        )
        resp.raise_for_status()
        data = resp.json()
        return list(data.get("cpu") or [])


def _estimate_cpu_costs(
    parse_seconds: float,
    cpu_specs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    estimates: list[dict[str, Any]] = []
    for spec in cpu_specs:
        cpu_id = str(spec.get("id") or "")
        vcpus = int(spec.get("vcpuCount") or 0)
        rate = SERVERLESS_RATE_PER_VCPU_HR.get(cpu_id)
        if rate is not None and vcpus > 0:
            usd = (parse_seconds / 3600.0) * vcpus * rate
            estimates.append(
                {
                    "id": cpu_id,
                    "vcpuCount": vcpus,
                    "hourly_usd": round(vcpus * rate, 4),
                    "estimated_parse_usd": round(usd, 5),
                }
            )
    return estimates


async def run_benchmark(
    *,
    endpoint_id: str,
    r2_key: str,
    local_pdf_path: Path | None,
    repeat_pages_to: int,
    page_batch_size: int,
) -> dict[str, Any]:
    settings = get_settings()
    storage = get_storage_backend(settings)
    client = RunPodPDFParserClient(
        api_key=settings.runpod_api_key,
        endpoint_id=endpoint_id,
        storage=storage,
        timeout_seconds=settings.runpod_pdf_parser_timeout_seconds,
        page_batch_size=page_batch_size,
    )

    temp_source_key: str | None = None
    source_key = r2_key
    result_keys: list[str] = []
    try:
        if local_pdf_path is not None:
            temp_source_key = f"benchmarks/pdf-parser/{uuid.uuid4()}.pdf"
            storage.put_bytes(
                temp_source_key,
                local_pdf_path.read_bytes(),
                content_type="application/pdf",
            )
            source_key = temp_source_key

        source_bytes = storage.get_bytes(source_key)
        t_local = time.perf_counter()
        local_parsed = parse_pdf(source_bytes)
        local_parse_s = round(time.perf_counter() - t_local, 3)
        print(
            f"[bench] local_source_parse={local_parse_s:.3f}s bytes={len(source_bytes)}",
            file=sys.stderr,
            flush=True,
        )

        cpu_specs = await _fetch_endpoint_cpu_specs(settings.runpod_api_key, endpoint_id)

        # Phase 1: Cold-start + parse with full parity check against local parse_pdf.
        cold_result_key = f"benchmarks/pdf-parser/{uuid.uuid4()}_cold.json.gz"
        result_keys.append(cold_result_key)
        print("[bench] phase 1: cold parse submitting...", file=sys.stderr, flush=True)
        t_cold = time.perf_counter()
        cold_job = await client.submit_job(
            {
                "action": "parse",
                "book_id": "bench-cold",
                "source_r2_key": source_key,
                "result_r2_key": cold_result_key,
                "footnote_mode": "skip",
                "page_batch_size": page_batch_size,
            }
        )
        cold_status = await client.poll_job(cold_job)
        cold_wall_s = round(time.perf_counter() - t_cold, 3)
        cold_out = cold_status.get("output") or {}
        if not cold_out.get("ok"):
            raise RuntimeError(f"Cold parse failed: {cold_out}")
        remote_parsed = deserialize_parsed_book_gz(storage.get_bytes(cold_result_key))
        exact_parity = remote_parsed == local_parsed
        chapters_equal = len(remote_parsed.chapters) == len(local_parsed.chapters)
        local_paras = sum(len(c.paragraphs) for c in local_parsed.chapters)
        remote_paras = sum(len(c.paragraphs) for c in remote_parsed.chapters)
        text_equal = [c.text for c in remote_parsed.chapters] == [
            c.text for c in local_parsed.chapters
        ]
        print(
            f"[bench] phase 1 done: wall={cold_wall_s:.2f}s "
            f"delay_ms={cold_status.get('delayTime')} "
            f"exec_ms={cold_status.get('executionTime')} "
            f"parse_s={cold_out.get('timings', {}).get('parse_seconds')} "
            f"effective_cpus={cold_out.get('effective_cpus')} "
            f"os_cpu_count={cold_out.get('os_cpu_count')} "
            f"cgroup={cold_out.get('cgroup_cpu_max')} "
            f"exact_equal={exact_parity}",
            file=sys.stderr,
            flush=True,
        )

        # Phase 2: Warm parse on same source PDF.
        warm_result_key = f"benchmarks/pdf-parser/{uuid.uuid4()}_warm.json.gz"
        result_keys.append(warm_result_key)
        print("[bench] phase 2: warm parse submitting...", file=sys.stderr, flush=True)
        t_warm = time.perf_counter()
        warm_job = await client.submit_job(
            {
                "action": "parse",
                "book_id": "bench-warm",
                "source_r2_key": source_key,
                "result_r2_key": warm_result_key,
                "footnote_mode": "skip",
                "page_batch_size": page_batch_size,
            }
        )
        warm_status = await client.poll_job(warm_job)
        warm_wall_s = round(time.perf_counter() - t_warm, 3)
        warm_out = warm_status.get("output") or {}
        if not warm_out.get("ok"):
            raise RuntimeError(f"Warm parse failed: {warm_out}")
        print(
            f"[bench] phase 2 done: wall={warm_wall_s:.2f}s "
            f"delay_ms={warm_status.get('delayTime')} "
            f"exec_ms={warm_status.get('executionTime')} "
            f"parse_s={warm_out.get('timings', {}).get('parse_seconds')}",
            file=sys.stderr,
            flush=True,
        )

        # Phase 3: Full-length benchmark (repeat_pages_to=1710 when using a shorter slice).
        bench_out: dict[str, Any] | None = None
        bench_wall_s: float | None = None
        bench_costs: list[dict[str, Any]] = []
        if repeat_pages_to >= 0:
            print(
                f"[bench] phase 3: full benchmark (repeat_pages_to={repeat_pages_to})...",
                file=sys.stderr,
                flush=True,
            )

            def _log_progress(done: int, total: int) -> None:
                print(
                    f"[bench] phase 3 progress: {done}/{total} pages",
                    file=sys.stderr,
                    flush=True,
                )

            t_bench = time.perf_counter()
            bench_job = await client.submit_job(
                {
                    "action": "benchmark",
                    "source_r2_key": source_key,
                    "repeat_pages_to": repeat_pages_to,
                    "footnote_mode": "skip",
                    "page_batch_size": page_batch_size,
                }
            )
            bench_status = await client.poll_job(bench_job, on_progress=_log_progress)
            bench_wall_s = round(time.perf_counter() - t_bench, 3)
            bench_out = bench_status.get("output") or {}
            if not bench_out.get("ok"):
                raise RuntimeError(f"Full benchmark failed: {bench_out}")
            bench_costs = _estimate_cpu_costs(float(bench_out["parse_seconds"]), cpu_specs)
            print(
                f"[bench] phase 3 done: wall={bench_wall_s:.2f}s "
                f"parse_s={bench_out.get('parse_seconds')} "
                f"s_per_page={bench_out.get('seconds_per_page')} "
                f"rss_mb={bench_out.get('peak_rss_mb')}",
                file=sys.stderr,
                flush=True,
            )

        return {
            "endpoint_id": endpoint_id,
            "configured_cpu_specs": cpu_specs,
            "source_key": source_key if temp_source_key is None else "<temp_uploaded_pdf>",
            "source_bytes": len(source_bytes),
            "local_source_parse_seconds": local_parse_s,
            "cold_parse": {
                "wall_seconds": cold_wall_s,
                "delay_time_ms": cold_status.get("delayTime"),
                "execution_time_ms": cold_status.get("executionTime"),
                **{k: v for k, v in cold_out.items() if k != "result_gz_b64"},
                "parity": {
                    "exact_parsed_book_equal": exact_parity,
                    "chapters_equal": chapters_equal,
                    "text_equal": text_equal,
                    "local_paragraphs": local_paras,
                    "remote_paragraphs": remote_paras,
                },
            },
            "warm_parse": {
                "wall_seconds": warm_wall_s,
                "delay_time_ms": warm_status.get("delayTime"),
                "execution_time_ms": warm_status.get("executionTime"),
                **{k: v for k, v in warm_out.items() if k != "result_gz_b64"},
            },
            "full_benchmark": (
                {
                    "wall_seconds": bench_wall_s,
                    "delay_time_ms": bench_status.get("delayTime"),
                    "execution_time_ms": bench_status.get("executionTime"),
                    **bench_out,
                    "estimated_cost_by_configured_cpu": bench_costs,
                    "comparison": {
                        "local_1710p_seconds": LOCAL_FULL_BOOK_SECONDS,
                        "local_1710p_sec_per_page": round(
                            LOCAL_FULL_BOOK_SECONDS / LOCAL_FULL_BOOK_PAGES, 4
                        ),
                        "fly_est_sec_per_page": FLY_APPROX_SECONDS_PER_PAGE,
                        "speedup_vs_local_1710p": (
                            round(LOCAL_FULL_BOOK_SECONDS / bench_out["parse_seconds"], 2)
                            if bench_out["parse_seconds"] > 0
                            else None
                        ),
                        "speedup_vs_fly_est": (
                            round(
                                FLY_APPROX_SECONDS_PER_PAGE / bench_out["seconds_per_page"],
                                1,
                            )
                            if bench_out["seconds_per_page"] > 0
                            else None
                        ),
                    },
                }
                if bench_out is not None
                else None
            ),
        }
    finally:
        for key in result_keys:
            try:
                storage.delete_object(key)
            except Exception:
                pass
        if temp_source_key is not None:
            try:
                storage.delete_object(temp_source_key)
            except Exception:
                pass


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark Runpod CPU PDF parser endpoint.")
    parser.add_argument("--endpoint-id", default="")
    parser.add_argument("--r2-key", default=DEFAULT_R2_PDF_KEY)
    parser.add_argument("--pdf", type=Path, default=None)
    parser.add_argument("--repeat-pages-to", type=int, default=1710)
    parser.add_argument("--page-batch-size", type=int, default=25)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    settings = get_settings()
    endpoint_id = (args.endpoint_id or settings.runpod_pdf_parser_endpoint_id).strip()
    if not endpoint_id:
        raise SystemExit("Pass --endpoint-id or set RUNPOD_PDF_PARSER_ENDPOINT_ID.")

    report = asyncio.run(
        run_benchmark(
            endpoint_id=endpoint_id,
            r2_key=args.r2_key,
            local_pdf_path=args.pdf,
            repeat_pages_to=args.repeat_pages_to,
            page_batch_size=args.page_batch_size,
        )
    )
    rendered = json.dumps(report, indent=2)
    if args.out is not None:
        args.out.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
