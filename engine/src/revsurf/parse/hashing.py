"""Deterministic content hashing and canonical serialization."""

from __future__ import annotations

import re

from revsurf.hashing import canonical_json, sha256_prefixed

__all__ = [
    "canonical_json",
    "hash_source",
    "normalize_source",
    "normalize_whitespace",
    "sha256_prefixed",
]


def normalize_source(source: str) -> str:
    """Normalize line endings and trailing whitespace for stable content hashes."""
    normalized = source.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in normalized.split("\n")]
    # Drop leading and trailing blank lines only; preserve internal structure.
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines)


def normalize_whitespace(text: str) -> str:
    """Collapse arbitrary whitespace runs for deterministic comparisons."""
    return re.sub(r"\s+", " ", text).strip()


def hash_source(source: str) -> str:
    """Hash normalized source text."""
    return sha256_prefixed(normalize_source(source))
