"""Tidying up names."""

from __future__ import annotations


def tidy_name(name: str) -> str:
    """Tidy a member's name."""
    words = [word for word in name.strip().split(" ") if word]
    return " ".join(word.capitalize() for word in words)
