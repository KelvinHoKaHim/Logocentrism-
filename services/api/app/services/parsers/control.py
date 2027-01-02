"""Cooperative cancel and progress hooks for document parsers."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

ProgressCallback = Callable[[dict[str, Any]], None]


class ParseCancelled(Exception):
    """Raised when parsing stops because the book was deleted."""


def raise_if_cancelled(cancel_event: threading.Event | None) -> None:
    """Abort parsing when the owning book has been deleted."""
    if cancel_event is not None and cancel_event.is_set():
        raise ParseCancelled("Book parsing was cancelled.")


def emit_progress(
    on_progress: ProgressCallback | None,
    payload: dict[str, Any],
) -> None:
    """Send a real completed-work update when a listener is attached."""
    if on_progress is not None:
        on_progress(payload)
