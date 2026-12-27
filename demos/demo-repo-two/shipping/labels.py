"""Parcel labels."""

from __future__ import annotations


def make_code(name: str) -> str:
    """Turn a name into a label code."""
    safe = "".join(c if c.isalnum() else " " for c in name.lower())
    parts = safe.split()
    return "-".join(parts)
