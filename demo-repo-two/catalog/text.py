"""Text helpers for product pages."""

from __future__ import annotations


def slugify(title: str) -> str:
    """Turn a title into a URL part."""
    cleaned = "".join(ch if ch.isalnum() else " " for ch in title.lower())
    words = cleaned.split()
    return "-".join(words)
