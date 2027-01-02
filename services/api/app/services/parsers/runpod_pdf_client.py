"""Runpod Serverless CPU client and deployer for offloaded PyMuPDF4LLM PDF parsing."""

from __future__ import annotations

import asyncio
import base64
import gzip
import inspect
import json
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any, Literal

import httpx

from app.config import Settings, get_settings
from app.services.offload import run_blocking
from app.services.parsers.control import ParseCancelled
from app.services.parsers.models import ParsedBook
from app.services.parsers.pdf_parser import LowTextPDFError
from app.services.storage import StorageBackend, parsed_pdf_result_key
from app.services.tts.runpod_voxcpm import (
    RUNPOD_API_BASE,
    RUNPOD_REST_API_BASE,
    RUNPOD_USER_AGENT,
    RunPodDispatchError,
)

_RETRYABLE_STATUS_CODES = frozenset({429, 502, 503, 504})
_TERMINAL_FAILURE_STATUSES = frozenset({"FAILED", "CANCELLED", "TIMED_OUT"})
_PROTECTED_TTS_ENDPOINT_IDS = frozenset({"3fd26rycjix397", "gjv214xy7c0qwa"})

DEFAULT_CPU_CONFIGS: list[dict[str, Any]] = [
    {"id": "cpu3c", "vcpuCount": 4},
    {"id": "cpu5c", "vcpuCount": 4},
    {"id": "cpu3g", "vcpuCount": 4},
    {"id": "cpu3c", "vcpuCount": 2},
]

ProgressCallback = Callable[[int, int], Awaitable[None] | None]
StopCallback = Callable[[], Awaitable[bool] | bool]
_RESULT_REAP_TIMEOUT_SECONDS = 30.0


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
    """Deserialize gzipped JSON produced by the Runpod PDF worker into ParsedBook."""
    payload = json.loads(gzip.decompress(data).decode("utf-8"))
    cover_b64 = payload.pop("cover_b64", None)
    payload["cover_bytes"] = base64.b64decode(cover_b64) if cover_b64 else None
    return ParsedBook.model_validate(payload)


def _strip_endpoint_env(data: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in data.items() if k != "env"}


class RunPodPDFParserClient:
    """Async client dispatching PyMuPDF4LLM (+ layout) parsing jobs to Runpod Serverless CPU."""

    def __init__(
        self,
        *,
        api_key: str,
        endpoint_id: str,
        storage: StorageBackend,
        timeout_seconds: float = 900.0,
        poll_interval_seconds: float = 2.0,
        page_batch_size: int = 25,
        http_client: httpx.AsyncClient | None = None,
        max_retries: int = 3,
        retry_backoff_seconds: float = 0.05,
    ) -> None:
        self.api_key = api_key
        self.endpoint_id = endpoint_id.strip()
        self.storage = storage
        self.timeout_seconds = timeout_seconds
        self.poll_interval_seconds = poll_interval_seconds
        self.page_batch_size = page_batch_size
        self._http_client = http_client
        self.max_retries = max_retries
        self.retry_backoff_seconds = retry_backoff_seconds

    @property
    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": RUNPOD_USER_AGENT,
        }

    async def _request_json_with_retry(
        self,
        client: httpx.AsyncClient,
        method: str,
        url: str,
        *,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = await client.request(
                    method,
                    url,
                    json=json_body,
                    headers=self._headers,
                )
                if resp.status_code in _RETRYABLE_STATUS_CODES:
                    last_error = RunPodDispatchError(
                        f"Transient Runpod PDF parser error {resp.status_code}: {resp.text}"
                    )
                    if attempt < self.max_retries:
                        await asyncio.sleep(self.retry_backoff_seconds * (2**attempt))
                        continue
                    raise last_error
                resp.raise_for_status()
                return dict(resp.json())
            except httpx.TransportError as exc:
                last_error = exc
                if attempt < self.max_retries:
                    await asyncio.sleep(self.retry_backoff_seconds * (2**attempt))
                    continue
                raise RunPodDispatchError(
                    f"Runpod PDF parser transport error after retries: {exc}"
                ) from exc
        raise RunPodDispatchError(f"Runpod PDF parser request failed: {last_error}")

    async def submit_job(
        self,
        payload: dict[str, Any],
        *,
        client: httpx.AsyncClient | None = None,
    ) -> str:
        owns = client is None and self._http_client is None
        active = client or self._http_client or httpx.AsyncClient(timeout=60.0)
        try:
            data = await self._request_json_with_retry(
                active,
                "POST",
                f"{RUNPOD_API_BASE}/{self.endpoint_id}/run",
                json_body={"input": payload},
            )
            job_id = str(data.get("id") or "").strip()
            if not job_id:
                raise RunPodDispatchError(f"Runpod /run did not return job id: {data}")
            return job_id
        finally:
            if owns:
                await active.aclose()

    async def cancel_job(
        self,
        job_id: str,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any] | None:
        """Best-effort cancel of a queued or in-progress Serverless job."""
        owns = client is None and self._http_client is None
        active = client or self._http_client or httpx.AsyncClient(timeout=60.0)
        try:
            return await self._request_json_with_retry(
                active,
                "POST",
                f"{RUNPOD_API_BASE}/{self.endpoint_id}/cancel/{job_id}",
            )
        except Exception:
            return None
        finally:
            if owns:
                await active.aclose()

    async def poll_job(
        self,
        job_id: str,
        *,
        on_progress: ProgressCallback | None = None,
        should_stop: StopCallback | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any]:
        owns = client is None and self._http_client is None
        active = client or self._http_client or httpx.AsyncClient(timeout=60.0)
        deadline = time.monotonic() + self.timeout_seconds
        last_progress: tuple[int, int] | None = None
        try:
            while True:
                if should_stop is not None:
                    stop_now = should_stop()
                    if inspect.isawaitable(stop_now):
                        stop_now = await stop_now
                    if stop_now:
                        await self.cancel_job(job_id, client=active)
                        raise ParseCancelled("Book parsing was cancelled.")
                status_payload = await self._request_json_with_retry(
                    active,
                    "GET",
                    f"{RUNPOD_API_BASE}/{self.endpoint_id}/status/{job_id}",
                )
                status = str(status_payload.get("status") or "").upper()
                output = status_payload.get("output")
                if status == "IN_PROGRESS" and isinstance(output, dict) and on_progress is not None:
                    pages_done = output.get("pages_done")
                    pages_total = output.get("pages_total")
                    if isinstance(pages_done, int) and isinstance(pages_total, int):
                        progress = (pages_done, pages_total)
                        if progress != last_progress:
                            last_progress = progress
                            maybe_awaitable = on_progress(pages_done, pages_total)
                            if inspect.isawaitable(maybe_awaitable):
                                await maybe_awaitable
                if status == "COMPLETED":
                    return status_payload
                if status == "CANCELLED":
                    raise ParseCancelled(f"Runpod PDF parse job {job_id} was cancelled.")
                if status in _TERMINAL_FAILURE_STATUSES:
                    err = status_payload.get("error") or status
                    raise RunPodDispatchError(f"Runpod PDF parse job {job_id} {status}: {err}")
                if time.monotonic() >= deadline:
                    raise RunPodDispatchError(
                        f"Runpod PDF parse job {job_id} timed out after {self.timeout_seconds}s."
                    )
                await asyncio.sleep(self.poll_interval_seconds)
        finally:
            if owns:
                await active.aclose()

    async def parse_pdf_from_storage(
        self,
        *,
        book_id: uuid.UUID | str,
        source_r2_key: str,
        footnote_mode: Literal["skip", "inline"] = "skip",
        min_chars_per_page: int = 35,
        on_progress: ProgressCallback | None = None,
        should_stop: StopCallback | None = None,
    ) -> ParsedBook:
        if not self.endpoint_id:
            raise RuntimeError(
                "PDF_PARSER_MODE=runpod requires RUNPOD_PDF_PARSER_ENDPOINT_ID."
            )
        if not self.api_key:
            raise RuntimeError("PDF_PARSER_MODE=runpod requires RUNPOD_API_KEY.")

        result_key = parsed_pdf_result_key(book_id)
        owns_client = self._http_client is None
        client = self._http_client or httpx.AsyncClient(timeout=60.0)
        job_id: str | None = None
        finished = False
        cancelled = False
        try:
            if should_stop is not None:
                stop_now = should_stop()
                if inspect.isawaitable(stop_now):
                    stop_now = await stop_now
                if stop_now:
                    cancelled = True
                    raise ParseCancelled("Book parsing was cancelled.")
            job_id = await self.submit_job(
                {
                    "action": "parse",
                    "book_id": str(book_id),
                    "source_r2_key": source_r2_key,
                    "result_r2_key": result_key,
                    "footnote_mode": footnote_mode,
                    "min_chars_per_page": min_chars_per_page,
                    "page_batch_size": self.page_batch_size,
                },
                client=client,
            )
            status_payload = await self.poll_job(
                job_id,
                on_progress=on_progress,
                should_stop=should_stop,
                client=client,
            )
            finished = True
            if should_stop is not None:
                stop_now = should_stop()
                if inspect.isawaitable(stop_now):
                    stop_now = await stop_now
                if stop_now:
                    cancelled = True
                    raise ParseCancelled("Book parsing was cancelled.")
            output = status_payload.get("output")
            if not isinstance(output, dict):
                raise RunPodDispatchError(
                    f"Runpod PDF parse job {job_id} completed without output dict."
                )
            if output.get("error_code") == "LOW_TEXT_PDF":
                raise LowTextPDFError(
                    str(output.get("error_message") or "PDF contains no extractable text.")
                )
            if not output.get("ok"):
                raise RunPodDispatchError(
                    f"Runpod PDF parse job {job_id} failed: "
                    f"{output.get('error_code')}: {output.get('error_message')}"
                )
            target_key = str(output.get("result_r2_key") or result_key)
            gz_bytes = await run_blocking(self.storage.get_bytes, target_key)
            return await run_blocking(deserialize_parsed_book_gz, gz_bytes)
        except ParseCancelled:
            cancelled = True
            raise
        except asyncio.CancelledError:
            cancelled = True
            raise
        finally:
            if job_id and not finished:
                await self.cancel_job(job_id, client=client)
            try:
                await run_blocking(self.storage.delete_object, result_key)
            except Exception:
                pass
            if cancelled and job_id:
                await self._reap_cancelled_result(
                    job_id,
                    result_key,
                    client=client,
                )
            if owns_client:
                await client.aclose()

    async def _reap_cancelled_result(
        self,
        job_id: str,
        result_key: str,
        *,
        client: httpx.AsyncClient,
    ) -> None:
        """Wait briefly for a cancelled worker to finish, then delete any leftover result."""
        deadline = time.monotonic() + min(_RESULT_REAP_TIMEOUT_SECONDS, self.timeout_seconds)
        try:
            while time.monotonic() < deadline:
                try:
                    status_payload = await self._request_json_with_retry(
                        client,
                        "GET",
                        f"{RUNPOD_API_BASE}/{self.endpoint_id}/status/{job_id}",
                    )
                except Exception:
                    break
                status = str(status_payload.get("status") or "").upper()
                if status in {"COMPLETED", "FAILED", "CANCELLED", "TIMED_OUT"}:
                    break
                await asyncio.sleep(self.poll_interval_seconds)
        finally:
            try:
                await run_blocking(self.storage.delete_object, result_key)
            except Exception:
                pass


async def deploy_pdf_parser_endpoint(
    *,
    image_name: str,
    endpoint_name: str = "audiobook-pdf-parser",
    cpu_configs: list[dict[str, Any]] | None = None,
    workers_min: int = 0,
    workers_max: int = 1,
    idle_timeout: int = 5,
    disk_gb: int = 10,
    timeout_ms: int = 900_000,
    settings: Settings | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Create or update a scale-to-zero Runpod Serverless CPU endpoint for PDF parsing.

    Always strips `env` from the returned dict so secrets are never printed.
    """
    cfg = settings or get_settings()
    if not cfg.runpod_api_key:
        raise RunPodDispatchError("RUNPOD_API_KEY is required to deploy a Runpod CPU endpoint.")

    env_dict: dict[str, str] = {
        "R2_ENDPOINT_URL": cfg.r2_endpoint_url,
        "R2_BUCKET_NAME": cfg.r2_bucket_name,
        "R2_ACCESS_KEY_ID": cfg.r2_access_key_id,
        "R2_SECRET_ACCESS_KEY": cfg.r2_secret_access_key,
    }
    configs = (
        list(cpu_configs)
        if cpu_configs is not None
        else [dict(c) for c in DEFAULT_CPU_CONFIGS]
    )
    mutable_body: dict[str, Any] = {
        "name": endpoint_name,
        "image": image_name,
        "disk": disk_gb,
        "env": env_dict,
        "cpu": configs,
        "workers": {
            "min": workers_min,
            "max": workers_max,
            "idleTimeout": idle_timeout,
        },
        "scaling": {
            "type": "QUEUE_DELAY",
            "queueDelay": 4,
        },
        "timeout": timeout_ms,
        "flashboot": "OFF",
    }
    headers = {
        "Authorization": f"Bearer {cfg.runpod_api_key}",
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": RUNPOD_USER_AGENT,
    }
    protected_ids = set(_PROTECTED_TTS_ENDPOINT_IDS)
    for configured_id in (cfg.runpod_tts_endpoint_id, cfg.runpod_voxcpm_endpoint_id):
        if configured_id and configured_id.strip():
            protected_ids.add(configured_id.strip())

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=30.0)
    try:
        list_resp = await client.get(f"{RUNPOD_REST_API_BASE}/serverless", headers=headers)
        if list_resp.status_code >= 400:
            raise RunPodDispatchError(
                f"Runpod endpoint list failed ({list_resp.status_code}): {list_resp.text}"
            )
        endpoints = list_resp.json().get("endpoints") or []
        existing = next((ep for ep in endpoints if ep.get("name") == endpoint_name), None)

        if existing is not None:
            endpoint_id = str(existing["id"])
            if endpoint_id in protected_ids:
                raise RunPodDispatchError(
                    f"Refusing to modify protected TTS endpoint {endpoint_id!r}."
                )
            resp = await client.patch(
                f"{RUNPOD_REST_API_BASE}/serverless/{endpoint_id}",
                headers=headers,
                json=mutable_body,
            )
            action = "updated"
        else:
            create_body = {"type": "QUEUE", **mutable_body}
            resp = await client.post(
                f"{RUNPOD_REST_API_BASE}/serverless",
                headers=headers,
                json=create_body,
            )
            action = "created"

        if resp.status_code >= 400:
            raise RunPodDispatchError(
                f"Runpod CPU endpoint {action} failed ({resp.status_code}): {resp.text}"
            )
        sanitized = _strip_endpoint_env(dict(resp.json()))
        return {
            "action": action,
            "endpoint_id": str(sanitized["id"]),
            "endpoint": sanitized,
        }
    finally:
        if owns_client:
            await client.aclose()
