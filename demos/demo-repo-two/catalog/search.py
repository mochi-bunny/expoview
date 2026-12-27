"""Product search."""

from __future__ import annotations

from shipping.labels import make_code


def find_products(names: list[str], query: str, limit: int = 20) -> list[str]:
    """Find products by name."""
    wanted = make_code(query)
    if not wanted:
        return []
    matches = [name for name in names if wanted in make_code(name)]
    return sorted(matches)[:limit]
