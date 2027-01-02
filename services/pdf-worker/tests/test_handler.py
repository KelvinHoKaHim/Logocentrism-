"""Unit tests for the Runpod Serverless CPU PDF parser worker."""

from __future__ import annotations

import base64
import importlib.util
import io
import sys
from pathlib import Path
from typing import Any

import pymupdf

_WORKER_DIR = Path(__file__).resolve().parents[1]
_API_DIR = _WORKER_DIR.parent / "api"
if str(_API_DIR) not in sys.path:
    sys.path.insert(0, str(_API_DIR))

from app.services.parsers.pdf_parser import parse_pdf


def _load_worker_module() -> Any:
    spec = importlib.util.spec_from_file_location("pdf_worker_handler", _WORKER_DIR / "handler.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _FakeS3Client:
    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        return {"Body": io.BytesIO(self.objects[(Bucket, Key)])}

    def put_object(self, *, Bucket: str, Key: str, Body: bytes, ContentType: str = "") -> None:
        del ContentType
        self.objects[(Bucket, Key)] = bytes(Body)


def _make_sample_pdf(pages: int = 3) -> bytes:
    doc = pymupdf.open()
    doc.set_metadata({"title": "Sample Study", "author": "Test Author"})
    for idx in range(pages):
        page = doc.new_page()
        page.insert_text((72, 36), "SAMPLE STUDY", fontsize=9)
        if idx == 0:
            pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 220, 220), False)
            pix.clear_with(180)
            page.insert_image(pymupdf.Rect(72, 60, 292, 280), pixmap=pix)
            page.insert_text((72, 310), f"Chapter {idx + 1}", fontsize=20)
            y_body = 350
        else:
            page.insert_text((72, 90), f"Chapter {idx + 1}", fontsize=20)
            y_body = 130
        page.insert_text(
            (72, y_body),
            (
                f"Paragraph content for page {idx + 1} discussing analytical methods "
                "and careful verification across chapters."
            ),
            fontsize=11,
        )
        page.insert_text((280, 760), str(idx + 1), fontsize=9)
    data = doc.tobytes()
    doc.close()
    return data


def _make_blank_pdf() -> bytes:
    doc = pymupdf.open()
    doc.new_page()
    data = doc.tobytes()
    doc.close()
    return data


def test_warmup_layout_models() -> None:
    worker = _load_worker_module()
    elapsed = worker.warmup_layout_models()
    assert elapsed >= 0.0
    ping = worker.handler({"input": {"action": "warmup"}})
    assert ping["ok"] is True
    assert ping["cpu_count"] >= 1


def test_parse_action_matches_direct_parse_pdf() -> None:
    worker = _load_worker_module()
    pdf_bytes = _make_sample_pdf(pages=3)
    expected = parse_pdf(pdf_bytes)

    s3 = _FakeS3Client()
    s3.objects[("test-bucket", "uploads/u1/b1/source.pdf")] = pdf_bytes
    result = worker.handler(
        {
            "input": {
                "action": "parse",
                "book_id": "b1",
                "source_r2_key": "uploads/u1/b1/source.pdf",
                "result_r2_key": "books/b1/parsed_pdf.json.gz",
                "footnote_mode": "skip",
                "page_batch_size": 2,
            }
        },
        s3_client=s3,
        bucket_name="test-bucket",
    )

    assert result["ok"] is True
    assert result["book_id"] == "b1"
    assert result["page_count"] == 3
    assert result["chapter_count"] == len(expected.chapters)
    assert result["result_gz_bytes"] > 0
    assert result["peak_rss_mb"] > 0
    raw_gz = s3.objects[("test-bucket", "books/b1/parsed_pdf.json.gz")]
    actual = worker.deserialize_parsed_book_gz(raw_gz)
    assert actual == expected


def test_low_text_pdf_returns_error_code() -> None:
    worker = _load_worker_module()
    blank_b64 = base64.b64encode(_make_blank_pdf()).decode("ascii")
    result = worker.handler({"input": {"action": "parse", "pdf_b64": blank_b64}})
    assert result["ok"] is False
    assert result["error_code"] == "LOW_TEXT_PDF"


def test_benchmark_action_repeats_pages() -> None:
    worker = _load_worker_module()
    pdf_bytes = _make_sample_pdf(pages=3)
    s3 = _FakeS3Client()
    s3.objects[("test-bucket", "uploads/u1/bench/source.pdf")] = pdf_bytes
    result = worker.handler(
        {
            "input": {
                "action": "benchmark",
                "source_r2_key": "uploads/u1/bench/source.pdf",
                "repeat_pages_to": 12,
                "page_batch_size": 4,
            }
        },
        s3_client=s3,
        bucket_name="test-bucket",
    )
    assert result["ok"] is True
    assert result["action"] == "benchmark"
    assert result["source_pages"] == 3
    assert result["page_count"] == 12
    assert result["chapter_count"] >= 1
    assert result["non_space_chars"] > 100
    assert result["parse_seconds"] >= 0.0
    assert result["seconds_per_page"] >= 0.0
