"""Stable node identity and rename/move tracking helpers."""

from __future__ import annotations

from pathlib import PurePosixPath


def module_id_from_path(rel_path: str) -> str:
    """Convert a relative Python file path into a dotted module node id."""
    p = PurePosixPath(rel_path.replace("\\", "/"))
    parts = list(p.parts)
    if parts and parts[-1].endswith(".py"):
        stem = parts[-1][:-3]
        if stem == "__init__":
            parts = parts[:-1]
        else:
            parts[-1] = stem
    return ".".join(part for part in parts if part)


def make_node_id(module_id: str, qualname: str = "") -> str:
    """Build a stable node id: <module> or <module>:<Class.func>."""
    if not qualname:
        return module_id
    return f"{module_id}:{qualname}"


def detect_renames(
    previous_hashes: dict[str, str],
    current_hashes: dict[str, str],
) -> dict[str, str]:
    """Map new_node_id -> old_node_id for nodes whose content hash moved cleanly."""
    removed = {nid: h for nid, h in previous_hashes.items() if nid not in current_hashes}
    added = {nid: h for nid, h in current_hashes.items() if nid not in previous_hashes}

    old_by_hash: dict[str, list[str]] = {}
    for nid, h in removed.items():
        old_by_hash.setdefault(h, []).append(nid)

    new_by_hash: dict[str, list[str]] = {}
    for nid, h in added.items():
        new_by_hash.setdefault(h, []).append(nid)

    renames: dict[str, str] = {}
    for h, old_ids in old_by_hash.items():
        new_ids = new_by_hash.get(h, [])
        if len(old_ids) == 1 and len(new_ids) == 1:
            renames[new_ids[0]] = old_ids[0]
    return renames
