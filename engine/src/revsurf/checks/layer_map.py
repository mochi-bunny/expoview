"""The layer map: guesses saved in structure.yaml as "proposed", which a person approves.

Plain code, no AI. Each analysis:
- proposes a layer for every folder or file the map does not cover yet, and refreshes earlier
  proposals, but never changes an approved entry;
- lists files no entry covers ("unmapped");
- checks calls between layers against the layer rules. A break between two approved layers is a
  structure finding with its clause id. A break that rests on a proposed layer is only shown.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path

from revsurf.graph.layers import (
    DEFAULT_LAYER_RULES,
    LayerBreak,
    LayerGuess,
    LayerRule,
    assign_layers,
    find_layer_breaks,
    map_entry_for,
    propose_layer_map,
)
from revsurf.model.types import Edge, Node
from revsurf.store.repo_files import LayerEntry, StructureMap, save_layer_map


def _read(root: Path, rel: str) -> str:
    try:
        return (root / rel).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _file_nodes(nodes: list[Node]) -> dict[str, Node]:
    parents = {n.parent_id for n in nodes if n.kind == "module"}
    return {
        n.node_id: n
        for n in nodes
        if n.kind == "module" and not n.is_folder and n.node_id not in parents
    }


def layer_rules(structure: StructureMap) -> list[LayerRule]:
    if structure.layer_rules is None:
        return list(DEFAULT_LAYER_RULES)
    return [
        LayerRule(
            str(r.get("from", "")),
            str(r.get("to", "")),
            str(r.get("clause_id", "L-RULE")),
            str(r.get("reason", f"{r.get('from')} must not use {r.get('to')}")),
        )
        for r in structure.layer_rules
        if r.get("from") and r.get("to")
    ]


@dataclass
class LayerView:
    """Every node's layer, and where each file's layer came from."""

    guesses: dict[str, LayerGuess]  # node id -> layer, for files, classes and functions
    status: dict[str, str]  # file id -> "ratified", "proposed" or "unmapped"
    entry: dict[str, str]  # file id -> the map entry that covers it
    paths: dict[str, str]  # file id -> path
    breaks: list[tuple[LayerBreak, bool]] = field(default_factory=list)  # (break, both approved)

    @property
    def unmapped(self) -> list[str]:
        return sorted(self.paths[f] for f, s in self.status.items() if s == "unmapped")


def resolve_layers(
    repo_root: Path, nodes: Iterable[Node], edges: Iterable[Edge], structure: StructureMap
) -> LayerView:
    nodes, edges = list(nodes), list(edges)
    entries = structure.layers

    def read(rel: str) -> str:
        return _read(repo_root, rel)

    mapped = assign_layers(nodes, read, {k: e.layer for k, e in entries.items()}, edges)
    # The tool's own guess, with only approved entries fixed, to explain proposed ones.
    approved = {k: e.layer for k, e in entries.items() if e.status == "ratified"}
    detected = assign_layers(nodes, read, approved, edges)
    files = _file_nodes(nodes)
    status: dict[str, str] = {}
    entry: dict[str, str] = {}
    file_guess: dict[str, LayerGuess] = {}
    for fid, n in files.items():
        key = map_entry_for(n.path, entries)
        entry[fid] = key or ""
        status[fid] = entries[key].status if key else "unmapped"
        if fid not in mapped:
            continue
        if not key:
            file_guess[fid] = mapped[fid]
        elif entries[key].status == "ratified":
            by = f" by {entries[key].approved_by}" if entries[key].approved_by else ""
            file_guess[fid] = LayerGuess(
                entries[key].layer, f"approved{by} in structure.yaml for {key}", "set"
            )
        elif fid in detected and detected[fid].layer == entries[key].layer:
            file_guess[fid] = detected[fid]
        else:
            file_guess[fid] = LayerGuess(
                entries[key].layer,
                f"proposed in structure.yaml for {key}: {entries[key].evidence}",
                entries[key].confidence or "low",
            )

    def file_of(node_id: str) -> str | None:
        module = node_id.split(":", 1)[0]
        while module and module not in files:
            module = module.rpartition(".")[0]
        return module or None

    guesses = dict(mapped)
    for nid in mapped:
        if (owner := file_of(nid)) in file_guess:
            guesses[nid] = file_guess[owner]
    view = LayerView(guesses, status, entry, {f: n.path for f, n in files.items()})

    layer_of = {nid: g.layer for nid, g in guesses.items()}
    for b in find_layer_breaks(layer_of, edges, layer_rules(structure)):
        a, z = file_of(b.src), file_of(b.dst)
        both = bool(a and z and status.get(a) == "ratified" and status.get(z) == "ratified")
        view.breaks.append((b, both))
    return view


def update_layer_proposals(
    repo_root: Path,
    structure_path: Path,
    nodes: Iterable[Node],
    edges: Iterable[Edge],
    structure: StructureMap,
) -> bool:
    """Save fresh proposals for everything not approved. Returns True if structure.yaml changed."""
    nodes, edges = list(nodes), list(edges)
    approved = {k: e for k, e in structure.layers.items() if e.status == "ratified"}
    # Guess with only the approved entries fixed, so earlier proposals can be corrected.
    guesses = assign_layers(
        nodes, lambda rel: _read(repo_root, rel), {k: e.layer for k, e in approved.items()}, edges
    )
    files = _file_nodes(nodes)
    open_files = {
        n.path: guesses[fid]
        for fid, n in files.items()
        if fid in guesses and not map_entry_for(n.path, approved)
    }
    proposals = propose_layer_map(open_files, approved)

    old_ids = {k: e.clause_id for k, e in structure.layers.items() if e.clause_id}
    used = {int(c[2:]) for c in old_ids.values() if c.startswith("L-") and c[2:].isdigit()}
    next_id = max(used, default=0) + 1
    entries = dict(approved)
    for p in proposals:
        clause = old_ids.get(p.path)
        if not clause:
            clause = f"L-{next_id:02d}"
            next_id += 1
        entries[p.path] = LayerEntry(
            layer=p.layer,
            status="proposed",
            clause_id=clause,
            confidence=p.confidence,
            evidence=p.evidence,
        )
    # Give hand-written approved entries an id too, so findings can name them.
    for k, e in list(entries.items()):
        if not e.clause_id:
            entries[k] = replace(e, clause_id=f"L-{next_id:02d}")
            next_id += 1
    if entries == structure.layers:
        return False
    return save_layer_map(structure_path, entries)


def approve_layers(
    structure_path: Path, structure: StructureMap, paths: Iterable[str] | None, approver: str
) -> list[str]:
    """Mark proposed entries approved: the given paths, or all of them if paths is None."""
    wanted = None if paths is None else {p.strip("/") for p in paths}
    entries = dict(structure.layers)
    done: list[str] = []
    for key, e in sorted(entries.items()):
        if e.status != "proposed" or (wanted is not None and key not in wanted):
            continue
        entries[key] = replace(e, status="ratified", approved_by=approver)
        done.append(key)
    missing = (wanted or set()) - set(entries)
    if missing:
        raise KeyError(f"Not in the layer map: {', '.join(sorted(missing))}")
    if done:
        save_layer_map(structure_path, entries)
    return done
