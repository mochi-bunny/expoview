"""Structure map enforcement: layer violations and prohibited directories."""

from __future__ import annotations

from pathlib import Path

from revsurf.graph.build import CodeGraph
from revsurf.graph.metrics.compute import LayerViolationEdge, detect_layer_violations
from revsurf.model.types import ReviewReason
from revsurf.store.repo_files import StructureMap


def check_structure(
    repo_root: Path,
    graph: CodeGraph,
    structure_map: StructureMap,
) -> tuple[list[LayerViolationEdge], dict[str, list[ReviewReason]]]:
    """Return layer violation edges and per-node ReviewReason findings."""
    violations = detect_layer_violations(graph, structure_map.forbidden_imports)
    reasons_by_node: dict[str, list[ReviewReason]] = {}

    for v in violations:
        reasons_by_node.setdefault(v.src, []).append(
            ReviewReason(
                kind="layer_violation",
                detail=f"{v.detail} ({v.src} -> {v.dst})",
                clause_id=v.clause_id,
            )
        )

    for prohibited in structure_map.prohibited_dirs:
        p = repo_root / prohibited
        if p.exists():
            reasons_by_node.setdefault("root", []).append(
                ReviewReason(
                    kind="prohibited_directory",
                    detail=f"Prohibited directory exists: {prohibited}",
                    clause_id="S-DIR",
                )
            )

    return violations, reasons_by_node
