"""Pure digest and serialization helpers with no project imports (safe for any layer)."""

from __future__ import annotations

import hashlib
import json
from typing import Any


def sha256_prefixed(data: str | bytes) -> str:
    """Return a sha256:<hex> digest of UTF-8 text or bytes."""
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return f"sha256:{hashlib.sha256(raw).hexdigest()}"


def canonical_json(obj: Any) -> str:
    """Serialize deterministically with sorted keys and stable separators."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
