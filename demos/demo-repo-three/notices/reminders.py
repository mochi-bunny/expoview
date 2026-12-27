"""Reminders about books that are due."""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import date


def send_reminder(send: Callable[[], None], attempts: int = 3, delay: float = 1.0) -> bool:
    """Send a reminder."""
    for attempt in range(attempts):
        try:
            send()
            return True
        except ConnectionError:
            if attempt < attempts - 1:
                time.sleep(delay)
    return False


def needs_reminder(due: date, today: date) -> bool:
    """Check whether to remind a member today."""
    return 0 <= (due - today).days <= 2
