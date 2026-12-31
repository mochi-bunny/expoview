"""Export the SQLite index as static JSON, in the API layout of docs/02_architecture.md."""

from __future__ import annotations

import json
import re
from dataclasses import asdict
from pathlib import Path
from typing import Any

from revsurf.checks.layer_map import resolve_layers
from revsurf.config import EngineConfig
from revsurf.export.shapes import (
    AcceptanceShape,
    AgentRunShape,
    CoverageBucketShape,
    GraphEdgeShape,
    GraphNodeShape,
    GraphResponseShape,
    NodeCoverageShape,
    NodeDetailShape,
    OverlayDataShape,
    OverlayRegistryItemShape,
    ReasonShape,
    RunMetadataShape,
    SummarySideShape,
    ToolCallShape,
    TreeResponseShape,
    node_detail_to_api_dict,
)
from revsurf.graph.layers import LAYER_ABOUT, ordered_layers
from revsurf.graph.overlays import list_overlays
from revsurf.state.review_state import summarize_coverage
from revsurf.store.db import ReviewDatabase
from revsurf.store.repo_files import (
    load_acceptance,
    load_feedback,
    load_ought_entries,
    load_structure_map,
)


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def safe_filename(node_id: str) -> str:
    """The file name for a node's exported JSON.

    Public because it is the file-name half of the export data contract: hosts reading
    `nodes/`, `graph/` or `overlays/` must derive the same names. Capitals are marked,
    because `Cart` and `cart` are the same file on many computers.
    """
    return re.sub(r"([A-Z])", r"\1~", node_id.replace("/", "_").replace(":", "__"))


def export_static_site_data(config: EngineConfig, out_dir: Path) -> Path:
    """Write site/data/ matching every endpoint documented in docs/02_architecture.md section 6."""
    with ReviewDatabase(config.index_db_path) as db:
        run = db.get_latest_run()
        if run is None:
            raise RuntimeError(
                "No analysis run found in SQLite index. Run `revsurf analyse` first."
            )

        nodes, edges = db.get_graph("root")
        states = db.get_review_states(run.run_id)
        coverage_items = db.get_coverage()
        agent_runs = db.get_agent_runs(run.run_id)
        acceptance = load_acceptance(config.acceptance_path)
        ought_entries = load_ought_entries(config.ought_dir)
        feedback_by_node: dict[str, list[dict[str, str]]] = {}
        for entry in load_feedback(config.feedback_path):
            feedback_by_node.setdefault(entry.node_id, []).append(asdict(entry))

        structure = load_structure_map(config.structure_path)
        layer_view = resolve_layers(config.repo_root, nodes, edges, structure)
        layers = layer_view.guesses

        children_map: dict[str | None, list[str]] = {}
        for n in nodes:
            children_map.setdefault(n.parent_id, []).append(n.node_id)

        state_counts: dict[str, int] = {}
        for n in nodes:
            st = states[n.node_id].state if n.node_id in states else "unverified"
            state_counts[st] = state_counts.get(st, 0) + 1

        # 1. runs/latest.json
        latest = RunMetadataShape(
            run_id=run.run_id,
            commit_sha=run.commit_sha,
            design_version=run.design_version,
            harness_version=run.harness_version,
            started_at=run.started_at,
            status=run.status,
            actions_run_url=run.actions_run_url,
            node_count=len(nodes),
            state_counts=dict(sorted(state_counts.items())),
        )
        _write_json(out_dir / "runs" / "latest.json", latest.model_dump())
        # A static site cannot save feedback. `revsurf serve` answers this path itself.
        _write_json(out_dir / "session.json", {"writable": False, "reviewer": ""})

        def to_graph_node(n: Any, external: bool = False) -> GraphNodeShape:
            st = states[n.node_id].state if n.node_id in states else "unverified"
            return GraphNodeShape(
                id=n.node_id,
                kind=n.kind,
                label=n.label or n.qualname.rsplit(".", 1)[-1],
                parent=n.parent_id,
                path=n.path,
                state=st,
                has_children=bool(children_map.get(n.node_id)),
                external=external,
                layer=layers[n.node_id].layer if n.node_id in layers else "",
            )

        # 2. graph/root.json + one graph per package, module and class
        root_graph = GraphResponseShape(
            run_id=run.run_id,
            scope="root",
            nodes=[to_graph_node(n) for n in nodes],
            edges=[
                GraphEdgeShape(src=e.src_id, dst=e.dst_id, kind=e.kind, weight=e.weight)
                for e in edges
                if e.kind in ("calls", "imports", "contains")
            ],
        )
        _write_json(out_dir / "graph" / "root.json", root_graph.model_dump())

        # One graph per package, module and class. Direct neighbours outside the scope are
        # included and flagged, so each graph shows what the scope uses and what uses it.
        by_id = {n.node_id: n for n in nodes}
        for container in nodes:
            if container.kind == "function":
                continue
            scope = container.node_id
            inside = {n.node_id for n in db.get_graph(scope)[0]}
            sedges = [
                e
                for e in edges
                if e.kind in ("calls", "imports", "inherits", "contains")
                and (e.src_id in inside or e.dst_id in inside)
                and (e.kind != "contains" or {e.src_id, e.dst_id} <= inside)
                and e.src_id in by_id
                and e.dst_id in by_id
            ]
            shown = sorted(inside | {i for e in sedges for i in (e.src_id, e.dst_id)})
            sg = GraphResponseShape(
                run_id=run.run_id,
                scope=scope,
                nodes=[to_graph_node(by_id[i], external=i not in inside) for i in shown],
                edges=[
                    GraphEdgeShape(src=e.src_id, dst=e.dst_id, kind=e.kind, weight=e.weight)
                    for e in sedges
                ],
            )
            _write_json(out_dir / "graph" / f"{safe_filename(scope)}.json", sg.model_dump())

        # 2b. layers.json: each layer, its files and why, and how often layers call each other
        file_layer = {i: g for i, g in layers.items() if ":" not in i}
        crossing: dict[tuple[str, str], int] = {}
        for e in edges:
            a, b = layers.get(e.src_id), layers.get(e.dst_id)
            if e.kind in ("calls", "imports") and a and b and a.layer != b.layer:
                crossing[(a.layer, b.layer)] = crossing.get((a.layer, b.layer), 0) + e.weight
        layer_payload = {
            "run_id": run.run_id,
            "layers": [
                {
                    "name": name,
                    "about": LAYER_ABOUT.get(name, "Set in structure.yaml."),
                    "modules": [
                        {
                            "id": i,
                            "reason": g.reason,
                            "confidence": g.confidence,
                            "status": layer_view.status.get(i, "unmapped"),
                            "entry": layer_view.entry.get(i, ""),
                        }
                        for i, g in sorted(file_layer.items())
                        if g.layer == name
                    ],
                }
                for name in ordered_layers(g.layer for g in file_layer.values())
            ],
            "links": [{"src": a, "dst": b, "weight": w} for (a, b), w in sorted(crossing.items())],
            # The saved layer map in structure.yaml, and what it does not cover yet.
            "entries": [
                {
                    "path": key,
                    "layer": e.layer,
                    "status": e.status,
                    "clause_id": e.clause_id,
                    "confidence": e.confidence,
                    "evidence": e.evidence,
                    "approved_by": e.approved_by,
                    "files": sum(v == key for v in layer_view.entry.values()),
                }
                for key, e in sorted(structure.layers.items())
            ],
            "unmapped": layer_view.unmapped,
            "rule_breaks": [
                {
                    "src": b.src,
                    "dst": b.dst,
                    "src_layer": b.src_layer,
                    "dst_layer": b.dst_layer,
                    "clause_id": b.clause_id,
                    "reason": b.reason,
                    "approved": approved,
                }
                for b, approved in layer_view.breaks
            ],
        }
        _write_json(out_dir / "layers.json", layer_payload)

        # 3. tree/root.json + per-node tree files
        nodes_by_id = {n.node_id: n for n in nodes}
        root_tree = TreeResponseShape(
            run_id=run.run_id,
            root="root",
            children=[
                to_graph_node(nodes_by_id[cid]) for cid in sorted(children_map.get(None, []))
            ],
        )
        _write_json(out_dir / "tree" / "root.json", root_tree.model_dump())

        for n in nodes:
            kids = sorted(children_map.get(n.node_id, []))
            tree_payload = TreeResponseShape(
                run_id=run.run_id,
                root=n.node_id,
                children=[to_graph_node(nodes_by_id[cid]) for cid in kids],
            )
            _write_json(
                out_dir / "tree" / f"{safe_filename(n.node_id)}.json",
                tree_payload.model_dump(),
            )

        # 4. nodes/<id>.json + index map for easy static lookup
        trace_by_node = {ar.task_node_id: ar.agent_run_id for ar in agent_runs if ar.task_node_id}
        node_index: dict[str, str] = {}
        for n in nodes:
            st_rec = states.get(n.node_id)
            cov = summarize_coverage(coverage_items, n.node_id)
            is_rec = db.get_cached_summary(n.node_id, n.content_hash, "is")
            ought = ought_entries.get(n.node_id)
            acc = acceptance.get(n.node_id)
            ar_id = trace_by_node.get(n.node_id, "")

            detail = NodeDetailShape(
                id=n.node_id,
                kind=n.kind,
                label=n.label or n.node_id,
                path=n.path,
                span=[n.start_line, n.end_line],
                content_hash=n.content_hash,
                signature=n.signature,
                state=st_rec.state if st_rec else "unverified",
                all_states=list(st_rec.all_states) if st_rec else ["unverified"],
                reasons=[
                    ReasonShape(
                        kind=r.kind,
                        detail=r.detail,
                        test_id=r.test_id,
                        clause_id=r.clause_id,
                    )
                    for r in (st_rec.reasons if st_rec else ())
                ],
                is_summary=(
                    SummarySideShape(
                        text=is_rec.text,
                        model=is_rec.model,
                        prompt_version=is_rec.prompt_version,
                    )
                    if is_rec
                    else None
                ),
                ought_summary=(
                    SummarySideShape(
                        text=ought.text,
                        design_version=ought.design_version,
                        ratified_by=list(ought.ratified_by),
                    )
                    if ought
                    else None
                ),
                coverage=NodeCoverageShape(
                    acceptance=CoverageBucketShape(
                        passing=cov.acceptance_passing,
                        failing=cov.acceptance_failing,
                    ),
                    developer=CoverageBucketShape(
                        passing=cov.developer_passing,
                        failing=cov.developer_failing,
                    ),
                ),
                acceptance=(
                    AcceptanceShape(
                        accepted_hash=acc.accepted_hash,
                        reviewer=acc.reviewer,
                        accepted_at=acc.accepted_at,
                        contested=acc.contested,
                        contested_reason=acc.contested_reason,
                    )
                    if acc
                    else None
                ),
                trace_ref=f"/runs/{run.run_id}/agents#{ar_id}" if ar_id else "",
                feedback=feedback_by_node.get(n.node_id, []),
            )
            fname = f"{safe_filename(n.node_id)}.json"
            node_index[n.node_id] = f"nodes/{fname}"
            _write_json(out_dir / "nodes" / fname, node_detail_to_api_dict(detail))

        _write_json(out_dir / "nodes" / "index.json", node_index)

        # 5. overlays/index.json + overlays/<name>/root.json
        registry_items = [
            OverlayRegistryItemShape(
                name=ov.name,
                label=ov.label,
                type=ov.type,
                channel=ov.channel,
                levels=list(ov.levels),
                rollup=ov.rollup,
                range=list(ov.value_range) if ov.value_range else None,
                principle=ov.principle,
            ).model_dump()
            for ov in list_overlays()
        ]
        _write_json(out_dir / "overlays" / "index.json", registry_items)

        for ov in list_overlays():
            raw = db.get_overlay(run.run_id, ov.name)
            payload = OverlayDataShape(
                name=ov.name,
                run_id=run.run_id,
                values=raw.get("values") if "values" in raw else None,  # type: ignore[arg-type]
                edges=raw.get("edges") if "edges" in raw else None,  # type: ignore[arg-type]
            )
            _write_json(out_dir / "overlays" / ov.name / "root.json", payload.model_dump())

        # 6. runs/<run_id>/agents.json
        agents_payload = [
            AgentRunShape(
                agent_run_id=ar.agent_run_id,
                role=ar.role,
                model=ar.model,
                prefix_hash=ar.prefix_hash,
                input_tokens=ar.input_tokens,
                cache_creation_tokens=ar.cache_creation_tokens,
                cache_read_tokens=ar.cache_read_tokens,
                cost=ar.cost,
                task_node_id=ar.task_node_id,
                tool_calls=[
                    ToolCallShape(
                        seq=tc.seq,
                        tool=tc.tool,
                        args=dict(tc.args),
                        result_ref=tc.result_ref,
                    )
                    for tc in ar.tool_calls
                ],
                output=ar.output,
            ).model_dump()
            for ar in agent_runs
        ]
        _write_json(out_dir / "runs" / run.run_id / "agents.json", agents_payload)

    return out_dir
