"""Structure map enforcement: layer violations and prohibited directories."""

from __future__ import annotations

from pathlib import Path

from revsurf.checks.layer_map import resolve_layers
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

    # Calls between layers that a layer rule forbids. Only approved layers count as findings.
    view = resolve_layers(repo_root, graph.nodes.values(), graph.edges, structure_map)
    for b, approved in view.breaks:
        if not approved:
            continue
        detail = f"{b.reason}: the {b.src_layer} layer uses the {b.dst_layer} layer"
        violations.append(LayerViolationEdge(b.src, b.dst, b.clause_id, detail))
        reasons_by_node.setdefault(b.src, []).append(
            ReviewReason(
                kind="layer_violation",
                detail=f"{detail} ({b.src} -> {b.dst})",
                clause_id=b.clause_id,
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
