"""Poll helpers for books whose directing now continues after POST /v1/books."""

from __future__ import annotations

import time
from typing import Any

from fastapi.testclient import TestClient


def wait_for_book_status(
    client: TestClient,
    book_id: str,
    *,
    wanted: set[str] | None = None,
    headers: dict[str, str] | None = None,
    timeout_s: float = 15.0,
) -> dict[str, Any]:
    """Return the book JSON once status is in ``wanted`` or a terminal state."""
    target = wanted or {"awaiting_cast_review", "ready", "failed"}
    deadline = time.monotonic() + timeout_s
    last: dict[str, Any] | None = None
    while time.monotonic() < deadline:
        response = client.get(f"/v1/books/{book_id}", headers=headers)
        if response.status_code == 200:
            last = response.json()
            if last.get("status") in target:
                return last
        time.sleep(0.05)
    raise AssertionError(
        f"Book {book_id} did not reach {sorted(target)} within {timeout_s:.1f}s; last={last}"
    )
