"""Compute complexity, coupling, cohesion, cycles, layer violations, hotspots, and duplicates."""

from __future__ import annotations

import ast
import difflib
import subprocess
from dataclasses import dataclass
from pathlib import Path

from revsurf.graph.build import CodeGraph
from revsurf.model.types import MetricRecord


@dataclass(frozen=True)
class CycleEdge:
    src: str
    dst: str
    cycle_id: int


@dataclass(frozen=True)
class LayerViolationEdge:
    src: str
    dst: str
    clause_id: str
    detail: str


@dataclass(frozen=True)
class DuplicatePair:
    src: str
    dst: str
    similarity: float


def compute_cyclomatic_complexity(source: str) -> int:
    """Compute McCabe cyclomatic complexity using stdlib AST."""
    if not source.strip():
        return 1
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return 1
    complexity = 1
    for node in ast.walk(tree):
        if isinstance(
            node,
            (
                ast.If,
                ast.For,
                ast.AsyncFor,
                ast.While,
                ast.ExceptHandler,
                ast.With,
                ast.AsyncWith,
                ast.IfExp,
                ast.comprehension,
            ),
        ):
            complexity += 1
        elif isinstance(node, ast.BoolOp):
            complexity += max(len(node.values) - 1, 0)
    return complexity


def _normalize_ast_tokens(source: str) -> str:
    """Structural token normalization for near-duplicate utility detection."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return source.strip()

    class _Normalizer(ast.NodeTransformer):
        def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
            node.name = "fn"
            return self.generic_visit(node)

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:
            node.name = "fn"
            return self.generic_visit(node)

        def visit_arg(self, node: ast.arg) -> ast.AST:
            node.arg = "x"
            return node

        def visit_Name(self, node: ast.Name) -> ast.AST:
            if node.id not in {"Decimal", "round", "int", "float", "str", "abs", "min", "max"}:
                node.id = "v"
            return node

        def visit_Expr(self, node: ast.Expr) -> ast.AST | None:
            # Drop docstrings so prose differences don't hide duplicate logic.
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                return None
            return self.generic_visit(node)

    norm = _Normalizer().visit(tree)
    return ast.dump(norm, annotate_fields=False, include_attributes=False)


def detect_near_duplicates(
    graph: CodeGraph,
    threshold: float = 0.72,
) -> list[DuplicatePair]:
    """Find pairs of functions across different modules with high structural similarity."""
    funcs = [
        node
        for node in sorted(graph.nodes.values(), key=lambda n: n.node_id)
        if node.kind == "function" and node.source.strip()
    ]
    tokens = {
        f.node_id: f.facts.shape if f.facts else _normalize_ast_tokens(f.source) for f in funcs
    }
    pairs: list[DuplicatePair] = []
    for i, a in enumerate(funcs):
        mod_a = a.node_id.split(":", 1)[0]
        tok_a = tokens[a.node_id]
        if len(tok_a) < 35:
            continue
        for b in funcs[i + 1 :]:
            mod_b = b.node_id.split(":", 1)[0]
            if mod_a == mod_b or a.lang != b.lang:
                continue
            tok_b = tokens[b.node_id]
            if len(tok_b) < 35:
                continue
            # Shapes have one character per token, so small functions look alike more easily.
            wanted = max(threshold, 0.85) if a.facts else threshold
            if 2 * min(len(tok_a), len(tok_b)) / (len(tok_a) + len(tok_b)) < wanted:
                continue
            matcher = difflib.SequenceMatcher(None, tok_a, tok_b)
            if matcher.quick_ratio() < wanted:
                continue
            ratio = matcher.ratio()
            if ratio >= wanted:
                pairs.append(
                    DuplicatePair(src=a.node_id, dst=b.node_id, similarity=round(ratio, 3))
                )
    return pairs


def _tarjan_sccs(adj: dict[str, set[str]]) -> list[list[str]]:
    index_counter = [0]
    stack: list[str] = []
    lowlink: dict[str, int] = {}
    index: dict[str, int] = {}
    on_stack: set[str] = set()
    sccs: list[list[str]] = []

    def strongconnect(v: str) -> None:
        index[v] = index_counter[0]
        lowlink[v] = index_counter[0]
        index_counter[0] += 1
        stack.append(v)
        on_stack.add(v)

        for w in sorted(adj.get(v, set())):
            if w not in index:
                strongconnect(w)
                lowlink[v] = min(lowlink[v], lowlink[w])
            elif w in on_stack:
                lowlink[v] = min(lowlink[v], index[w])

        if lowlink[v] == index[v]:
            comp: list[str] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1:
                sccs.append(sorted(comp))

    for node in sorted(adj):
        if node not in index:
            strongconnect(node)
    return sccs


def detect_cycles(graph: CodeGraph) -> list[CycleEdge]:
    """Detect directed dependency cycles among modules using Tarjan SCC."""
    adj: dict[str, set[str]] = {
        nid: set() for nid, n in graph.nodes.items() if n.kind == "module"
    }
    for e in graph.edges:
        if e.kind == "imports" and e.src_id in adj and e.dst_id in adj:
            adj[e.src_id].add(e.dst_id)

    # Also detect function-level cycles reflected at module level when present.
    sccs = _tarjan_sccs(adj)
    cycle_edges: list[CycleEdge] = []
    for cid, comp in enumerate(sccs, start=1):
        comp_set = set(comp)
        for u in comp:
            for v in sorted(adj.get(u, set())):
                if v in comp_set and u != v:
                    cycle_edges.append(CycleEdge(src=u, dst=v, cycle_id=cid))
    return cycle_edges


def _matches_prefix(node_id: str, prefix: str) -> bool:
    clean = prefix.rstrip(".*")
    return node_id == clean or node_id.startswith(f"{clean}.") or node_id.startswith(f"{clean}:")


def detect_layer_violations(
    graph: CodeGraph,
    forbidden_imports: list[dict[str, str]],
) -> list[LayerViolationEdge]:
    """Check import edges against forbidden layer rules from .review/structure.yaml."""
    violations: list[LayerViolationEdge] = []
    for e in graph.edges:
        if e.kind != "imports":
            continue
        for rule in forbidden_imports:
            src_prefix = rule.get("from", "")
            dst_prefix = rule.get("to", "")
            clause_id = rule.get("clause_id", "S-LAYER")
            detail = rule.get("reason", f"{e.src_id} must not import {e.dst_id}")
            if (
                src_prefix
                and dst_prefix
                and _matches_prefix(e.src_id, src_prefix)
                and _matches_prefix(e.dst_id, dst_prefix)
            ):
                violations.append(
                    LayerViolationEdge(
                        src=e.src_id, dst=e.dst_id, clause_id=clause_id, detail=detail
                    )
                )
    return violations


def _git_churn_by_path(repo_root: Path) -> dict[str, int]:
    """Count git commits touching each relative path; returns empty dict if not a git repo."""
    if not (repo_root / ".git").exists():
        return {}
    try:
        proc = subprocess.run(
            ["git", "log", "--name-only", "--pretty=format:"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    if proc.returncode != 0:
        return {}
    counts: dict[str, int] = {}
    for line in proc.stdout.splitlines():
        p = line.strip()
        if p:
            counts[p] = counts.get(p, 0) + 1
    return counts


def compute_all_metrics(
    run_id: str,
    graph: CodeGraph,
    repo_root: Path,
    coverage_scores: dict[str, float] | None = None,
) -> list[MetricRecord]:
    """Compute numeric overlay metrics for every node in the graph."""
    churn = _git_churn_by_path(repo_root)
    records: list[MetricRecord] = []

    cc_by_node: dict[str, int] = {}
    for nid in sorted(graph.nodes):
        node = graph.nodes[nid]
        cc = node.facts.complexity if node.facts else compute_cyclomatic_complexity(node.source)
        cc_by_node[nid] = cc

    # Roll up complexity to parent modules/classes via max.
    for nid in sorted(graph.nodes):
        node = graph.nodes[nid]
        if node.kind in ("module", "class"):
            desc_cc = [
                cc_by_node[other]
                for other in graph.nodes
                if other == nid or other.startswith(f"{nid}.") or other.startswith(f"{nid}:")
            ]
            cc_by_node[nid] = max(desc_cc) if desc_cc else cc_by_node[nid]

    for nid in sorted(graph.nodes):
        node = graph.nodes[nid]
        cc = float(cc_by_node[nid])
        fan_in = len(graph.callers_of(nid))
        fan_out = len(graph.callees_of(nid))
        coupling = float(fan_in + fan_out)
        instability = fan_out / coupling if coupling > 0 else 0.0

        # Simple cohesion proxy in [0.1, 1.0]: single-purpose small modules score high.
        children = graph.children_of(nid)
        if node.kind in ("module", "class") and children:
            child_ids = {c.node_id for c in children}
            internal_edges = sum(
                1 for e in graph.edges if e.src_id in child_ids and e.dst_id in child_ids
            )
            possible = max(len(children) * (len(children) - 1), 1)
            cohesion = round(min(1.0, 0.35 + (internal_edges / possible) * 0.65), 3)
        else:
            cohesion = 1.0

        file_churn = max(churn.get(node.path, 1), 1)
        hotspot = round(cc * file_churn, 2)
        cov = (coverage_scores or {}).get(nid, 0.0)

        records.extend(
            [
                MetricRecord(run_id=run_id, node_id=nid, metric="complexity", value=cc),
                MetricRecord(run_id=run_id, node_id=nid, metric="coupling", value=coupling),
                MetricRecord(
                    run_id=run_id, node_id=nid, metric="instability", value=round(instability, 3)
                ),
                MetricRecord(run_id=run_id, node_id=nid, metric="cohesion", value=cohesion),
                MetricRecord(run_id=run_id, node_id=nid, metric="hotspots", value=hotspot),
                MetricRecord(run_id=run_id, node_id=nid, metric="coverage", value=round(cov, 3)),
            ]
        )

    return records
