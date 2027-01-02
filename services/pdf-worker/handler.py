"""Stateless Runpod Serverless CPU worker for PyMuPDF4LLM (+ layout models) PDF parsing."""

from __future__ import annotations

import base64
import gzip
import importlib.metadata
import json
import os
import resource
import sys
import time
from pathlib import Path
from typing import Any, Literal

import boto3
import pymupdf
import pymupdf4llm
from botocore.config import Config

# Allow running directly as /app/handler.py or importing from services/pdf-worker/tests.
_HERE = Path(__file__).resolve().parent
_API_ROOT = _HERE.parent / "api"
if (_HERE / "app" / "services" / "parsers").is_dir() and str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))
elif (_API_ROOT / "app" / "services" / "parsers").is_dir() and str(_API_ROOT) not in sys.path:
    sys.path.insert(0, str(_API_ROOT))

from app.services.parsers.models import ParsedBook
from app.services.parsers.pdf_parser import (
    LowTextPDFError,
    configure_onnx_cpu_runtime,
    parse_pdf,
)

_WARMED_UP = False
_RUNTIME_INFO: dict[str, Any] = {}
_DEFAULT_PAGE_BATCH_SIZE = 25


def serialize_parsed_book_gz(parsed: ParsedBook) -> bytes:
    """Losslessly serialize ParsedBook (including base64 cover bytes) as gzipped UTF-8 JSON."""
    payload: dict[str, Any] = {
        "title": parsed.title,
        "author": parsed.author,
        "language": parsed.language,
        "description": parsed.description,
        "cover_b64": (
            base64.b64encode(parsed.cover_bytes).decode("ascii")
            if parsed.cover_bytes is not None
            else None
        ),
        "cover_mime_type": parsed.cover_mime_type,
        "chapters": [chapter.model_dump() for chapter in parsed.chapters],
    }
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return gzip.compress(raw, compresslevel=6)


def deserialize_parsed_book_gz(data: bytes) -> ParsedBook:
    """Deserialize gzipped JSON produced by serialize_parsed_book_gz into ParsedBook."""
    payload = json.loads(gzip.decompress(data).decode("utf-8"))
    cover_b64 = payload.pop("cover_b64", None)
    payload["cover_bytes"] = base64.b64decode(cover_b64) if cover_b64 else None
    return ParsedBook.model_validate(payload)


def _create_s3_client() -> Any:
    endpoint_url = os.environ.get("R2_ENDPOINT_URL", "")
    access_key_id = os.environ.get("R2_ACCESS_KEY_ID", "")
    secret_access_key = os.environ.get("R2_SECRET_ACCESS_KEY", "")
    if not endpoint_url or not access_key_id or not secret_access_key:
        raise ValueError(
            "R2_ENDPOINT_URL, R2_ACCESS_KEY_ID, and R2_SECRET_ACCESS_KEY must be set."
        )
    return boto3.client(
        "s3",
        endpoint_url=endpoint_url,
        aws_access_key_id=access_key_id,
        aws_secret_access_key=secret_access_key,
        region_name="auto",
        config=Config(signature_version="s3v4"),
    )


def _bucket_name() -> str:
    return os.environ.get("R2_BUCKET_NAME", "audiobook-studio")


def _cpu_model() -> str:
    cpuinfo = Path("/proc/cpuinfo")
    if cpuinfo.is_file():
        for line in cpuinfo.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.lower().startswith("model name") and ":" in line:
                return line.split(":", 1)[1].strip()
    return "unknown"


def _pymupdf4llm_version() -> str:
    try:
        return importlib.metadata.version("pymupdf4llm")
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


def _peak_rss_mb() -> float:
    # Linux reports ru_maxrss in KiB.
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2)


def _cgroup_cpu_max() -> str:
    path = Path("/sys/fs/cgroup/cpu.max")
    if path.is_file():
        return path.read_text(encoding="utf-8", errors="ignore").strip()
    return "unavailable"


def _runtime_telemetry() -> dict[str, Any]:
    global _RUNTIME_INFO
    if not _RUNTIME_INFO:
        _RUNTIME_INFO = configure_onnx_cpu_runtime()
    return {
        "effective_cpus": _RUNTIME_INFO.get("effective_cpus"),
        "cpu_limit_source": _RUNTIME_INFO.get("cpu_limit_source"),
        "os_cpu_count": _RUNTIME_INFO.get("os_cpu_count"),
        "cgroup_cpu_max": _cgroup_cpu_max(),
    }


def warmup_layout_models() -> float:
    """Initialize PyMuPDF4LLM + BoxRFDGNN ONNX sessions on a tiny synthetic PDF."""
    global _WARMED_UP, _RUNTIME_INFO
    _RUNTIME_INFO = configure_onnx_cpu_runtime()
    t0 = time.perf_counter()
    doc = pymupdf.open()
    try:
        page = doc.new_page()
        page.insert_text((72, 72), "Warmup Heading", fontsize=18)
        page.insert_text((72, 120), "Warmup paragraph for layout initialization.", fontsize=11)
        pymupdf4llm.to_markdown(doc, page_chunks=True)
    finally:
        doc.close()
    _WARMED_UP = True
    return round(time.perf_counter() - t0, 3)


def _report_progress(event: dict[str, Any], pages_done: int, pages_total: int) -> None:
    if not event.get("id"):
        return
    try:
        import runpod  # type: ignore[import-untyped]

        runpod.serverless.progress_update(
            event,
            {
                "stage": "parsing",
                "phase": (
                    "splitting_chapters"
                    if pages_total > 0 and pages_done >= pages_total
                    else "reading_source"
                ),
                "pages_done": pages_done,
                "pages_total": pages_total,
            },
        )
    except Exception:  # noqa: BLE001
        # Progress reporting is best-effort and must never abort parsing.
        return


def _assemble_repeated_pdf(source_bytes: bytes, target_pages: int) -> tuple[bytes, int, int]:
    """Repeat pages from a real PDF sample up to target_pages for layout benchmarking."""
    src_doc = pymupdf.open(stream=source_bytes, filetype="pdf")
    try:
        src_pages = len(src_doc)
        if src_pages == 0 or src_pages >= target_pages:
            return source_bytes, src_pages, src_pages
        bench_doc = pymupdf.open()
        try:
            if src_doc.metadata:
                bench_doc.set_metadata(src_doc.metadata)
            remaining = target_pages
            while remaining > 0:
                take = min(src_pages, remaining)
                bench_doc.insert_pdf(src_doc, from_page=0, to_page=take - 1)
                remaining -= take
            return bench_doc.tobytes(), src_pages, len(bench_doc)
        finally:
            bench_doc.close()
    finally:
        src_doc.close()


def _parse_event(
    event: dict[str, Any],
    *,
    s3_client: Any | None = None,
    bucket_name: str | None = None,
) -> dict[str, Any]:
    payload = event.get("input") or {}
    t_total_start = time.perf_counter()
    footnote_mode: Literal["skip", "inline"] = (
        "inline" if payload.get("footnote_mode") == "inline" else "skip"
    )
    min_chars_per_page = int(payload.get("min_chars_per_page") or 35)
    raw_batch = payload.get("page_batch_size", _DEFAULT_PAGE_BATCH_SIZE)
    page_batch_size = int(raw_batch) if raw_batch is not None else None
    source_r2_key = str(payload.get("source_r2_key") or "").strip()
    result_r2_key = str(payload.get("result_r2_key") or "").strip()
    pdf_b64 = payload.get("pdf_b64")
    bucket = bucket_name or _bucket_name()
    client = s3_client

    download_s = 0.0
    if source_r2_key:
        client = client or _create_s3_client()
        t_dl = time.perf_counter()
        resp = client.get_object(Bucket=bucket, Key=source_r2_key)
        pdf_bytes = bytes(resp["Body"].read())
        download_s = time.perf_counter() - t_dl
    elif pdf_b64:
        pdf_bytes = base64.b64decode(str(pdf_b64))
    else:
        return {
            "ok": False,
            "error_code": "MISSING_SOURCE",
            "error_message": "Either source_r2_key or pdf_b64 is required.",
        }

    pages_total = 0

    def _on_progress(done: int, total: int) -> None:
        nonlocal pages_total
        pages_total = total
        _report_progress(event, done, total)

    t_parse = time.perf_counter()
    try:
        parsed = parse_pdf(
            pdf_bytes,
            footnote_mode=footnote_mode,
            min_chars_per_page=min_chars_per_page,
            page_batch_size=page_batch_size,
            progress_callback=_on_progress,
        )
    except LowTextPDFError as exc:
        return {
            "ok": False,
            "error_code": "LOW_TEXT_PDF",
            "error_message": str(exc),
        }
    parse_s = time.perf_counter() - t_parse

    serialized_gz = serialize_parsed_book_gz(parsed)
    upload_s = 0.0
    extra: dict[str, Any] = {}
    if result_r2_key:
        client = client or _create_s3_client()
        t_up = time.perf_counter()
        client.put_object(
            Bucket=bucket,
            Key=result_r2_key,
            Body=serialized_gz,
            ContentType="application/gzip",
        )
        upload_s = time.perf_counter() - t_up
    else:
        extra["result_gz_b64"] = base64.b64encode(serialized_gz).decode("ascii")

    total_s = time.perf_counter() - t_total_start
    paragraph_count = sum(len(ch.paragraphs) for ch in parsed.chapters)
    char_count = sum(len(p) for ch in parsed.chapters for p in ch.paragraphs)
    return {
        "ok": True,
        "book_id": payload.get("book_id"),
        "result_r2_key": result_r2_key or None,
        "page_count": pages_total,
        "chapter_count": len(parsed.chapters),
        "paragraph_count": paragraph_count,
        "char_count": char_count,
        "result_gz_bytes": len(serialized_gz),
        "source_bytes": len(pdf_bytes),
        "peak_rss_mb": _peak_rss_mb(),
        "cpu_count": os.cpu_count(),
        **_runtime_telemetry(),
        "layout_loaded": "pymupdf.layout" in sys.modules,
        "timings": {
            "download_seconds": round(download_s, 3),
            "parse_seconds": round(parse_s, 3),
            "upload_seconds": round(upload_s, 3),
            "total_seconds": round(total_s, 3),
        },
        **extra,
    }


def _benchmark_event(
    event: dict[str, Any],
    *,
    s3_client: Any | None = None,
    bucket_name: str | None = None,
) -> dict[str, Any]:
    payload = event.get("input") or {}
    footnote_mode: Literal["skip", "inline"] = (
        "inline" if payload.get("footnote_mode") == "inline" else "skip"
    )
    min_chars_per_page = int(payload.get("min_chars_per_page") or 35)
    raw_batch = payload.get("page_batch_size")
    page_batch_size = int(raw_batch) if raw_batch is not None else None
    repeat_pages_to = int(payload.get("repeat_pages_to") or 0)
    source_r2_key = str(payload.get("source_r2_key") or "").strip()
    result_r2_key = str(payload.get("result_r2_key") or "").strip()
    bucket = bucket_name or _bucket_name()
    client = s3_client

    download_s = 0.0
    if source_r2_key:
        client = client or _create_s3_client()
        t_dl = time.perf_counter()
        resp = client.get_object(Bucket=bucket, Key=source_r2_key)
        pdf_bytes = bytes(resp["Body"].read())
        download_s = time.perf_counter() - t_dl
    elif payload.get("pdf_b64"):
        pdf_bytes = base64.b64decode(str(payload["pdf_b64"]))
    else:
        return {
            "ok": False,
            "error_code": "MISSING_SOURCE",
            "error_message": "Either source_r2_key or pdf_b64 is required.",
        }

    assemble_s = 0.0
    if repeat_pages_to > 0:
        t_asm = time.perf_counter()
        pdf_bytes, source_pages, page_count = _assemble_repeated_pdf(pdf_bytes, repeat_pages_to)
        assemble_s = time.perf_counter() - t_asm
    else:
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        try:
            source_pages = len(doc)
            page_count = source_pages
        finally:
            doc.close()

    def _on_progress(done: int, total: int) -> None:
        _report_progress(event, done, total)

    t_parse = time.perf_counter()
    parsed = parse_pdf(
        pdf_bytes,
        footnote_mode=footnote_mode,
        min_chars_per_page=min_chars_per_page,
        page_batch_size=page_batch_size,
        progress_callback=_on_progress,
    )
    parse_s = time.perf_counter() - t_parse

    upload_s = 0.0
    result_gz_bytes = 0
    if result_r2_key:
        serialized_gz = serialize_parsed_book_gz(parsed)
        result_gz_bytes = len(serialized_gz)
        client = client or _create_s3_client()
        t_up = time.perf_counter()
        client.put_object(
            Bucket=bucket,
            Key=result_r2_key,
            Body=serialized_gz,
            ContentType="application/gzip",
        )
        upload_s = time.perf_counter() - t_up

    paragraph_count = sum(len(ch.paragraphs) for ch in parsed.chapters)
    non_space_chars = sum(len("".join(ch.text.split())) for ch in parsed.chapters)
    return {
        "ok": True,
        "action": "benchmark",
        "source_pages": source_pages,
        "page_count": page_count,
        "page_batch_size": page_batch_size,
        "source_bytes": len(pdf_bytes),
        "result_gz_bytes": result_gz_bytes,
        "chapter_count": len(parsed.chapters),
        "paragraph_count": paragraph_count,
        "non_space_chars": non_space_chars,
        "download_seconds": round(download_s, 3),
        "assemble_seconds": round(assemble_s, 3),
        "parse_seconds": round(parse_s, 3),
        "upload_seconds": round(upload_s, 3),
        "seconds_per_page": round(parse_s / max(1, page_count), 4),
        "peak_rss_mb": _peak_rss_mb(),
        "cpu_count": os.cpu_count(),
        "cpu_model": _cpu_model(),
        **_runtime_telemetry(),
        "pymupdf4llm_version": _pymupdf4llm_version(),
        "layout_loaded": "pymupdf.layout" in sys.modules,
    }


def handler(
    event: dict[str, Any],
    *,
    s3_client: Any | None = None,
    bucket_name: str | None = None,
) -> dict[str, Any]:
    """Runpod Serverless entrypoint supporting warmup, parse, and benchmark actions."""
    payload = event.get("input") or {}
    action = str(payload.get("action") or "parse").strip().lower()
    if action in {"warmup", "ping"}:
        warmup_s = 0.0 if _WARMED_UP else warmup_layout_models()
        return {
            "ok": True,
            "action": action,
            "cpu_count": os.cpu_count(),
            "cpu_model": _cpu_model(),
            **_runtime_telemetry(),
            "pymupdf4llm_version": _pymupdf4llm_version(),
            "layout_loaded": "pymupdf.layout" in sys.modules,
            "warmup_seconds": warmup_s,
            "peak_rss_mb": _peak_rss_mb(),
        }
    if action == "benchmark":
        return _benchmark_event(event, s3_client=s3_client, bucket_name=bucket_name)
    if action == "parse":
        return _parse_event(event, s3_client=s3_client, bucket_name=bucket_name)
    return {
        "ok": False,
        "error_code": "UNKNOWN_ACTION",
        "error_message": f"Unsupported action: {action!r}",
    }


if __name__ == "__main__":
    import runpod  # type: ignore[import-untyped]

    warmup_s = warmup_layout_models()
    print(f"PDF layout worker warmed up in {warmup_s:.3f}s {_runtime_telemetry()}", flush=True)
    runpod.serverless.start({"handler": handler})
