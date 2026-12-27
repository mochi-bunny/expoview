"""In-memory graph wrapper over nodes and edges (uses networkx when installed)."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from revsurf.model.types import Edge, Node


@dataclass
class CodeGraph:
    nodes: dict[str, Node] = field(default_factory=dict)
    edges: list[Edge] = field(default_factory=list)
    _children: dict[str | None, list[str]] = field(default_factory=dict, repr=False)
    _out: dict[str, list[Edge]] = field(default_factory=dict, repr=False)
    _in: dict[str, list[Edge]] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        self.rebuild_indices()

    def rebuild_indices(self) -> None:
        self._children = {}
        self._out = {}
        self._in = {}
        for nid in sorted(self.nodes):
            node = self.nodes[nid]
            self._children.setdefault(node.parent_id, []).append(nid)
        for e in self.edges:
            self._out.setdefault(e.src_id, []).append(e)
            self._in.setdefault(e.dst_id, []).append(e)

    def children_of(self, parent_id: str | None) -> list[Node]:
        return [self.nodes[nid] for nid in self._children.get(parent_id, []) if nid in self.nodes]

    def has_children(self, node_id: str) -> bool:
        return bool(self._children.get(node_id))

    def callers_of(self, node_id: str, kinds: tuple[str, ...] = ("calls", "imports")) -> list[str]:
        return sorted(
            {
                e.src_id
                for e in self._in.get(node_id, [])
                if e.kind in kinds and e.src_id in self.nodes
            }
        )

    def callees_of(self, node_id: str, kinds: tuple[str, ...] = ("calls", "imports")) -> list[str]:
        return sorted(
            {
                e.dst_id
                for e in self._out.get(node_id, [])
                if e.kind in kinds and e.dst_id in self.nodes
            }
        )

    def transitive_callers(
        self,
        node_ids: set[str],
        kinds: tuple[str, ...] = ("calls", "imports"),
    ) -> set[str]:
        visited: set[str] = set()
        queue = deque(node_ids)
        while queue:
            cur = queue.popleft()
            for caller in self.callers_of(cur, kinds=kinds):
                if caller not in visited and caller not in node_ids:
                    visited.add(caller)
                    queue.append(caller)
        return visited

    def scope_subgraph(
        self,
        scope: str = "root",
        edge_kinds: tuple[str, ...] = ("calls", "imports"),
    ) -> tuple[list[Node], list[Edge]]:
        if scope == "root":
            selected_ids = set(self.nodes.keys())
        else:
            selected_ids = {
                nid
                for nid in self.nodes
                if nid == scope or nid.startswith(f"{scope}.") or nid.startswith(f"{scope}:")
            }
        nodes = [self.nodes[nid] for nid in sorted(selected_ids)]
        edges = [
            e
            for e in self.edges
            if e.kind in edge_kinds and e.src_id in selected_ids and e.dst_id in selected_ids
        ]
        return nodes, edges

    def to_networkx(self) -> object:
        """Convert to a networkx DiGraph when networkx is installed."""
        import networkx as nx  # type: ignore[import-untyped]

        g = nx.DiGraph()
        for nid, node in self.nodes.items():
            g.add_node(nid, kind=node.kind, path=node.path, label=node.label)
        for edge in self.edges:
            g.add_edge(edge.src_id, edge.dst_id, kind=edge.kind, weight=edge.weight)
        return g


def build_graph(nodes: list[Node], edges: list[Edge]) -> CodeGraph:
    """Build a deterministic CodeGraph from parsed nodes and edges."""
    node_map = {n.node_id: n for n in sorted(nodes, key=lambda item: item.node_id)}
    sorted_edges = sorted(edges, key=lambda e: (e.src_id, e.dst_id, e.kind))
    return CodeGraph(nodes=node_map, edges=sorted_edges)
