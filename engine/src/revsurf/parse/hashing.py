"""Deterministic content hashing and canonical serialization."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any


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


def sha256_prefixed(data: str | bytes) -> str:
    """Return a sha256:<hex> digest of UTF-8 text or bytes."""
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return f"sha256:{hashlib.sha256(raw).hexdigest()}"


def hash_source(source: str) -> str:
    """Hash normalized source text."""
    return sha256_prefixed(normalize_source(source))


def canonical_json(obj: Any) -> str:
    """Serialize deterministically with sorted keys and stable separators."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
