"""Near-duplicate utility detection gate."""

from __future__ import annotations

from revsurf.graph.build import CodeGraph
from revsurf.graph.metrics.compute import DuplicatePair, detect_near_duplicates
from revsurf.model.types import ReviewReason


def check_near_duplicates(
    graph: CodeGraph,
    threshold: float = 0.72,
) -> tuple[list[DuplicatePair], dict[str, list[ReviewReason]]]:
    pairs = detect_near_duplicates(graph, threshold=threshold)
    reasons: dict[str, list[ReviewReason]] = {}
    for pair in pairs:
        detail = f"Near-duplicate utility ({pair.similarity:.0%} similar to {pair.dst})"
        reasons.setdefault(pair.src, []).append(
            ReviewReason(kind="near_duplicate", detail=detail, clause_id="U-DRY")
        )
        rev_detail = f"Near-duplicate utility ({pair.similarity:.0%} similar to {pair.src})"
        reasons.setdefault(pair.dst, []).append(
            ReviewReason(kind="near_duplicate", detail=rev_detail, clause_id="U-DRY")
        )
    return pairs, reasons
