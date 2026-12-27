"""Wording used in messages."""

from __future__ import annotations


def tidy_title(title: str) -> str:
    """Tidy a book title."""
    parts = [part for part in title.strip().split(" ") if part]
    return " ".join(part.capitalize() for part in parts)
