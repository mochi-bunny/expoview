"""Retry helper (contains intentional row-two drift bug)."""

from __future__ import annotations

import time
from typing import Callable, TypeVar

T = TypeVar("T")


def with_backoff(fn: Callable[[], T], max_attempts: int = 5, delay: float = 2.0) -> T | None:
    """Retry a callable.

    SEEDED DRIFT: Ratified design specifies 3 attempts, exponential backoff,
    and re-raising on final failure. This implementation retries 5 times with
    a fixed 2s delay and swallows the final exception by returning None.
    """
    last_error: Exception | None = None
    for attempt in range(max_attempts):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            if attempt < max_attempts - 1:
                time.sleep(delay)
    _ = last_error
    return None
