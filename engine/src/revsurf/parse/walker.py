"""Reads a project: Python with the stdlib ast module, other languages with revsurf.syntax."""

from __future__ import annotations

import ast
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from revsurf.model.types import Edge, Node, NodeKind
from revsurf.parse.hashing import hash_source
from revsurf.parse.identity import make_node_id, module_id_from_path
from revsurf.parse.links import Linker, ReadFile
from revsurf.syntax import language_of, read_source


@dataclass
class ParseResult:
    nodes: list[Node] = field(default_factory=list)
    edges: list[Edge] = field(default_factory=list)
    import_targets: dict[str, list[str]] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)  # files that could not be read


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
                # Names are only guesses here; links to unknown ids are dropped later.
                targets: list[str] = []
                func = sub.func
                if isinstance(func, ast.Name):
                    if func.id in local_defs:
                        targets = [local_defs[func.id]]
                    elif func.id in import_aliases:
                        targets = [import_aliases[func.id]]
                elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
                    root = func.value.id
                    if root in import_aliases:
                        base_target = import_aliases[root]
                        if ":" in base_target:
                            # `from shop import stock`: stock is a file, or a class in shop.
                            as_file = base_target.replace(":", ".")
                            targets = [f"{as_file}:{func.attr}", f"{base_target}.{func.attr}"]
                        else:
                            targets = [f"{base_target}:{func.attr}"]
                    elif root == "self" and "." in owner_id.split(":")[1]:
                        targets = [f"{owner_id.rsplit('.', 1)[0]}.{func.attr}"]
                for target_id in targets:
                    if target_id != owner_id:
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


# Folders of other languages that hold downloaded, built or test code.
_NOT_SOURCE = {
    "node_modules", "bower_components", "vendor", "dist", "build", "out", "target", "bin", "obj",
    "Pods", "Carthage", "DerivedData", "deps", "_build", "coverage", "generated", "third_party",
    "test", "tests", "spec", "specs", "__tests__", "__mocks__", "androidTest",
}
_TEST_FILE = re.compile(r"([._-](test|tests|spec|stories)|(?<=[a-z0-9])Tests?)\.\w+$|^test_")
_LARGEST = 1_000_000  # bytes; anything larger is data or generated


def _is_source(rel: str) -> bool:
    *folders, name = rel.split("/")
    if any(f in _NOT_SOURCE or f.startswith(".") for f in folders):
        return False
    return not rel.endswith(".py") and not _TEST_FILE.search(name) and bool(language_of(name))


def _other_module_ids(paths: list[str], taken: set[str]) -> dict[str, str]:
    """A node id for each file: its path with dots, without the extension.

    When that is already used, by another file or a folder, the extension is added.
    """
    plain: dict[str, str] = {}
    for rel in paths:
        *folders, name = rel.split("/")
        parts = [re.sub(r"[.:\s]", "_", part) for part in [*folders, name.rsplit(".", 1)[0]]]
        plain[rel] = ".".join(parts)
    counts: dict[str, int] = {}
    for used in [*taken, *plain.values()]:
        counts[used.lower()] = counts.get(used.lower(), 0) + 1
    folders_used = {
        ".".join(i.split(".")[:n]).lower()
        for i in [*taken, *plain.values()]
        for n in range(1, i.count(".") + 1)
    }
    ids: dict[str, str] = {}
    for rel, plain_id in plain.items():
        extension = rel.rsplit(".", 1)[-1]
        clash = counts[plain_id.lower()] > 1 or plain_id.lower() in folders_used
        ids[rel] = f"{plain_id}_{extension}" if clash else plain_id
    return ids


def _parse_other_languages(
    repo_root: Path, paths: list[str], taken: set[str], skipped: list[str]
) -> ParseResult:
    result = ParseResult()
    ids = _other_module_ids(paths, taken)
    files: list[ReadFile] = []
    for rel in paths:
        try:
            text = (repo_root / rel).read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            skipped.append(rel)
            continue
        lines = text.count("\n") + 1
        if len(text) / lines > 300:  # minified or generated
            skipped.append(rel)
            continue
        source = read_source(text, language_of(rel, text))
        module_id = ids[rel]
        files.append(ReadFile(rel, module_id, source))
        result.nodes.append(
            Node(
                node_id=module_id,
                kind="module",
                path=rel,
                qualname=module_id,
                parent_id=module_id.rsplit(".", 1)[0] if "." in module_id else None,
                start_line=1,
                end_line=lines,
                content_hash=hash_source(text),
                lang=source.lang,
                signature=f"module {module_id}",
                source=text,
                label=rel.rsplit("/", 1)[-1],
                facts=source.facts(),
            )
        )
        classes = {d.name for d in source.definitions if d.kind == "class"}
        for d in source.definitions:
            owner = d.name.rsplit(".", 1)[0] if "." in d.name else ""
            parent = f"{module_id}:{owner}" if owner in classes else module_id
            code = source.text(d.start, d.end)
            node_id = make_node_id(module_id, d.name)
            kind: NodeKind = "class" if d.kind == "class" else "function"
            result.nodes.append(
                Node(
                    node_id=node_id,
                    kind=kind,
                    path=rel,
                    qualname=d.name,
                    parent_id=parent,
                    start_line=source.line_of(d.start),
                    end_line=source.line_of(d.end),
                    content_hash=hash_source(code),
                    lang=source.lang,
                    signature=code.split("\n", 1)[0].rstrip(" {")[:200],
                    source=code,
                    label=d.name.rsplit(".", 1)[-1] if owner in classes else d.name,
                    facts=source.facts(d.start, d.end),
                )
            )
            result.edges.append(Edge(parent, node_id, "contains", 1))
    folder_ids: dict[str, str] = {}
    for f in files:
        folder, package = f.folder, f.module_id.rpartition(".")[0]
        while folder:
            folder_ids[folder] = package
            folder, package = folder.rpartition("/")[0], package.rpartition(".")[0]
    result.edges += Linker(files, folder_ids, repo_root).edges()
    return result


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
    skip_broken: bool = False,
) -> ParseResult:
    """Walk repo_root deterministically and parse the source files of every known language.

    A Python file that is not valid raises, or is listed in `skipped` if `skip_broken` is set.
    """
    active_parser: Parser = parser or PythonAstParser()
    excluded = set(excluded_dirs)

    real_root = Path(repo_root).resolve()
    py_files: list[Path] = []
    other_files: list[str] = []
    for folder, subfolders, files in os.walk(repo_root):
        # Changing the list in place stops os.walk from entering the skipped folders.
        subfolders[:] = [
            d
            for d in subfolders
            if d not in excluded and not is_installed_packages(Path(folder, d))
        ]
        # A link can point outside the project, so only files that resolve inside it are read.
        py_files += [
            Path(folder, f)
            for f in files
            if f.endswith(".py") and Path(folder, f).resolve().is_relative_to(real_root)
        ]
        for name in files:
            path = Path(folder, name)
            rel = path.relative_to(repo_root).as_posix()
            if (
                _is_source(rel)
                and path.resolve().is_relative_to(real_root)
                and path.stat().st_size <= _LARGEST
            ):
                other_files.append(rel)
    py_files.sort(key=lambda p: p.relative_to(repo_root).as_posix())

    all_nodes: list[Node] = []
    all_edges: list[Edge] = []
    all_imports: dict[str, list[str]] = {}
    package_nodes_added: set[str] = set()

    # Collect known node ids first for edge filtering.
    parsed_per_file: list[ParseResult] = []
    skipped: list[str] = []
    for f in py_files:
        try:
            parsed_per_file.append(active_parser.parse_file(f, repo_root))
        except (SyntaxError, ValueError):  # ValueError covers text that is not UTF-8
            if not skip_broken:
                raise
            skipped.append(f.relative_to(repo_root).as_posix())

    if other_files:
        taken = {res.nodes[0].node_id for res in parsed_per_file if res.nodes}
        parsed_per_file.append(
            _parse_other_languages(Path(repo_root), sorted(other_files), taken, skipped)
        )

    for res in parsed_per_file:
        all_nodes.extend(res.nodes)
        all_edges.extend(res.edges)
        for mod, targets in res.import_targets.items():
            all_imports[mod] = targets

    known_ids = {n.node_id for n in all_nodes}

    # Synthesize package module nodes if parent packages have no __init__.py node.
    for n in list(all_nodes):
        pkg_id = n.parent_id if n.kind == "module" else None
        while pkg_id and pkg_id not in known_ids:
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
                pkg_id = parent_of_pkg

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

    return ParseResult(
        nodes=all_nodes, edges=clean_edges, import_targets=all_imports, skipped=skipped
    )
