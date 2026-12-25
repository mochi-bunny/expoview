"""Stale-by-dependency calculation."""

from __future__ import annotations

from revsurf.graph.build import CodeGraph
from revsurf.model.types import AcceptanceRecord


def find_stale_nodes(
    graph: CodeGraph,
    acceptance: dict[str, AcceptanceRecord],
) -> set[str]:
    """Identify accepted nodes whose dependency changed content hash."""
    changed: set[str] = set()
    for nid, node in graph.nodes.items():
        acc = acceptance.get(nid)
        # A contested node that was never accepted has no hash, so nothing changed under it.
        if acc is not None and acc.accepted_hash and acc.accepted_hash != node.content_hash:
            changed.add(nid)
    if not changed:
        return set()
    callers = graph.transitive_callers(changed, kinds=("calls", "imports"))
    return {
        nid
        for nid in callers
        if nid in acceptance and acceptance[nid].accepted_hash == graph.nodes[nid].content_hash
    }
