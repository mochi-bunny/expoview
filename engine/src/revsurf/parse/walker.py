"""Stdlib AST parser behind a Parser protocol (ready for tree-sitter later)."""

from __future__ import annotations

import ast
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from revsurf.model.types import Edge, Node
from revsurf.parse.hashing import hash_source
from revsurf.parse.identity import make_node_id, module_id_from_path


@dataclass
class ParseResult:
    nodes: list[Node] = field(default_factory=list)
    edges: list[Edge] = field(default_factory=list)
    import_targets: dict[str, list[str]] = field(default_factory=dict)


class Parser(Protocol):
    """Language-agnostic parser interface."""

    lang: str

    def parse_file(self, file_path: Path, repo_root: Path) -> ParseResult:
        ...


def _format_signature(node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> str:
    if isinstance(node, ast.ClassDef):
        bases = [ast.unparse(b) for b in node.bases]
        return f"class {node.name}({', '.join(bases)})" if bases else f"class {node.name}"
    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    args = ast.unparse(node.args)
    ret = f" -> {ast.unparse(node.returns)}" if node.returns is not None else ""
    return f"{prefix} {node.name}({args}){ret}"


def _extract_source_slice(lines: list[str], start_line: int, end_line: int) -> str:
    lo = max(start_line - 1, 0)
    hi = min(end_line, len(lines))
    return "\n".join(lines[lo:hi])


def _resolve_import_module(current_mod: str, node: ast.ImportFrom) -> str:
    if node.level == 0:
        return node.module or ""
    parts = current_mod.split(".")
    # Pop the file itself plus (level - 1) packages.
    drop = min(node.level, len(parts))
    base = parts[:-drop]
    if node.module:
        base.extend(node.module.split("."))
    return ".".join(base)


class PythonAstParser:
    """Parses Python source files using the stdlib ast module."""

    lang: str = "python"

    def parse_file(self, file_path: Path, repo_root: Path) -> ParseResult:
        rel_path = file_path.relative_to(repo_root).as_posix()
        mod_id = module_id_from_path(rel_path)
        if not mod_id:
            return ParseResult()

        text = file_path.read_text(encoding="utf-8")
        lines = text.splitlines()
        tree = ast.parse(text, filename=rel_path)

        nodes: list[Node] = []
        edges: list[Edge] = []
        import_aliases: dict[str, str] = {}
        raw_imports: list[str] = []

        # Module node
        end_line = max(len(lines), 1)
        parent_pkg = mod_id.rsplit(".", 1)[0] if "." in mod_id else None
        mod_node = Node(
            node_id=mod_id,
            kind="module",
            path=rel_path,
            qualname=mod_id,
            parent_id=parent_pkg,
            start_line=1,
            end_line=end_line,
            content_hash=hash_source(text),
            lang=self.lang,
            signature=f"module {mod_id}",
            source=text,
            label=mod_id.rsplit(".", 1)[-1],
        )
        nodes.append(mod_node)

        # Collect imports for call/import resolution.
        for item in ast.walk(tree):
            if isinstance(item, ast.Import):
                for alias in item.names:
                    target = alias.name
                    raw_imports.append(target)
                    import_aliases[alias.asname or alias.name.split(".")[0]] = target
            elif isinstance(item, ast.ImportFrom):
                base = _resolve_import_module(mod_id, item)
                if base:
                    raw_imports.append(base)
                for alias in item.names:
                    if alias.name == "*":
                        continue
                    bound = alias.asname or alias.name
                    import_aliases[bound] = f"{base}:{alias.name}" if base else alias.name
                    if base:
                        raw_imports.append(f"{base}.{alias.name}")

        local_defs: dict[str, str] = {}

        def _visit_body(
            body: list[ast.stmt],
            parent_id: str,
            prefix: str,
        ) -> None:
            for stmt in body:
                if isinstance(stmt, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                    qname = f"{prefix}.{stmt.name}" if prefix else stmt.name
                    nid = make_node_id(mod_id, qname)
                    s_line = stmt.lineno
                    e_line = stmt.end_lineno or stmt.lineno
                    src = _extract_source_slice(lines, s_line, e_line)
                    kind = "class" if isinstance(stmt, ast.ClassDef) else "function"
                    nodes.append(
                        Node(
                            node_id=nid,
                            kind=kind,
                            path=rel_path,
                            qualname=qname,
                            parent_id=parent_id,
                            start_line=s_line,
                            end_line=e_line,
                            content_hash=hash_source(src),
                            lang=self.lang,
                            signature=_format_signature(stmt),
                            source=src,
                            label=stmt.name,
                        )
                    )
                    edges.append(Edge(src_id=parent_id, dst_id=nid, kind="contains", weight=1))
                    local_defs[stmt.name] = nid
                    if isinstance(stmt, ast.ClassDef):
                        for base in stmt.bases:
                            base_name = ast.unparse(base)
                            if base_name in import_aliases:
                                edges.append(
                                    Edge(
                                        src_id=nid,
                                        dst_id=import_aliases[base_name],
                                        kind="inherits",
                                        weight=1,
                                    )
                                )
                        _visit_body(stmt.body, nid, qname)

        _visit_body(tree.body, mod_id, "")

        # Extract call edges inside every function/method.
        call_weights: dict[tuple[str, str], int] = {}

        def _collect_calls(func_node: ast.AST, owner_id: str) -> None:
            for sub in ast.walk(func_node):
                if not isinstance(sub, ast.Call):
                    continue
                target_id: str | None = None
                func = sub.func
                if isinstance(func, ast.Name):
                    if func.id in local_defs:
                        target_id = local_defs[func.id]
                    elif func.id in import_aliases:
                        target_id = import_aliases[func.id]
                elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
                    root = func.value.id
                    if root in import_aliases:
                        base_target = import_aliases[root]
                        if ":" not in base_target:
                            target_id = f"{base_target}:{func.attr}"
                if target_id and target_id != owner_id:
                    key = (owner_id, target_id)
                    call_weights[key] = call_weights.get(key, 0) + 1

        for stmt in tree.body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                owner = make_node_id(mod_id, stmt.name)
                _collect_calls(stmt, owner)
            elif isinstance(stmt, ast.ClassDef):
                for inner in stmt.body:
                    if isinstance(inner, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        owner = make_node_id(mod_id, f"{stmt.name}.{inner.name}")
                        _collect_calls(inner, owner)

        for (src, dst), weight in sorted(call_weights.items()):
            edges.append(Edge(src_id=src, dst_id=dst, kind="calls", weight=weight))

        return ParseResult(
            nodes=nodes,
            edges=edges,
            import_targets={mod_id: sorted(set(raw_imports))},
        )


def is_installed_packages(folder: Path) -> bool:
    """True for a virtual environment (venv or conda), whatever it is called, or site-packages."""
    return (
        folder.name == "site-packages"
        or (folder / "pyvenv.cfg").is_file()
        or (folder / "conda-meta").is_dir()
    )


def parse_repository(
    repo_root: Path,
    excluded_dirs: tuple[str, ...] = (),
    parser: Parser | None = None,
) -> ParseResult:
    """Walk repo_root deterministically and parse all Python source files."""
    active_parser: Parser = parser or PythonAstParser()
    excluded = set(excluded_dirs)

    py_files: list[Path] = []
    for folder, subfolders, files in os.walk(repo_root):
        # Changing the list in place stops os.walk from entering the skipped folders.
        subfolders[:] = [
            d
            for d in subfolders
            if d not in excluded and not is_installed_packages(Path(folder, d))
        ]
        py_files += [Path(folder, f) for f in files if f.endswith(".py")]
    py_files.sort(key=lambda p: p.relative_to(repo_root).as_posix())

    all_nodes: list[Node] = []
    all_edges: list[Edge] = []
    all_imports: dict[str, list[str]] = {}
    package_nodes_added: set[str] = set()

    # Collect known node ids first for edge filtering.
    parsed_per_file = [active_parser.parse_file(f, repo_root) for f in py_files]

    for res in parsed_per_file:
        all_nodes.extend(res.nodes)
        all_edges.extend(res.edges)
        for mod, targets in res.import_targets.items():
            all_imports[mod] = targets

    known_ids = {n.node_id for n in all_nodes}

    # Synthesize package module nodes if parent packages have no __init__.py node.
    for n in list(all_nodes):
        if n.kind == "module" and n.parent_id and n.parent_id not in known_ids:
            pkg_id = n.parent_id
            if pkg_id not in package_nodes_added:
                package_nodes_added.add(pkg_id)
                pkg_path = pkg_id.replace(".", "/")
                parent_of_pkg = pkg_id.rsplit(".", 1)[0] if "." in pkg_id else None
                pkg_node = Node(
                    node_id=pkg_id,
                    kind="module",
                    path=pkg_path,
                    qualname=pkg_id,
                    parent_id=parent_of_pkg,
                    start_line=1,
                    end_line=1,
                    content_hash=hash_source(pkg_id),
                    lang="python",
                    signature=f"package {pkg_id}",
                    source="",
                    label=pkg_id.rsplit(".", 1)[-1],
                )
                all_nodes.append(pkg_node)
                known_ids.add(pkg_id)

    # Resolve module-level import edges only to known internal modules.
    import_edge_set: set[tuple[str, str]] = set()
    for src_mod, targets in sorted(all_imports.items()):
        for tgt in targets:
            if tgt in known_ids and tgt != src_mod:
                import_edge_set.add((src_mod, tgt))
            elif "." in tgt:
                parent_tgt = tgt.rsplit(".", 1)[0]
                if parent_tgt in known_ids and parent_tgt != src_mod:
                    import_edge_set.add((src_mod, parent_tgt))

    for src_mod, tgt_mod in sorted(import_edge_set):
        all_edges.append(Edge(src_id=src_mod, dst_id=tgt_mod, kind="imports", weight=1))

    # Filter edges to known internal nodes for clean graphs.
    clean_edges = [e for e in all_edges if e.src_id in known_ids and e.dst_id in known_ids]

    # Deterministic ordering everywhere.
    all_nodes.sort(key=lambda n: n.node_id)
    clean_edges.sort(key=lambda e: (e.src_id, e.dst_id, e.kind))

    return ParseResult(nodes=all_nodes, edges=clean_edges, import_targets=all_imports)
