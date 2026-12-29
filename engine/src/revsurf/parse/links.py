"""Turns the import paths and call names found in source files into links between nodes."""

from __future__ import annotations

import posixpath
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from revsurf.model.types import Edge
from revsurf.syntax import SourceFile

_FAMILIES = {
    "c": "c", "cpp": "c", "cuda": "c", "arduino": "c", "objc": "c",
    "javascript": "js", "typescript": "js", "tsx": "js", "vue": "js", "svelte": "js",
    "java": "jvm", "kotlin": "jvm", "scala": "jvm", "groovy": "jvm",
}
_SELF = {"this", "self", "super", "Self", "static", "parent", "cls", "base"}


@dataclass
class ReadFile:
    path: str
    module_id: str
    source: SourceFile

    @property
    def folder(self) -> str:
        return posixpath.dirname(self.path)

    @property
    def family(self) -> str:
        return _FAMILIES.get(self.source.lang, self.source.lang)


class Linker:
    """Finds what each import and call refers to. Leaves out anything that is not certain."""

    def __init__(self, files: list[ReadFile], folder_ids: dict[str, str], root: Path) -> None:
        self.files = files
        self.folder_ids = folder_ids  # folder path -> package node id
        self.by_path = {f.path: f for f in files}
        self.by_module = {f.module_id: f for f in files}
        self.names = {f.module_id: {d.name for d in f.source.definitions} for f in files}
        self.by_stem: dict[str, list[ReadFile]] = defaultdict(list)
        self.named: dict[tuple[str, str], list[tuple[ReadFile, str]]] = defaultdict(list)
        self.namespaces: dict[str, set[str]] = defaultdict(set)
        for f in files:
            self.by_stem[posixpath.splitext(f.path)[0].lower()].append(f)
            for d in f.source.definitions:
                self.named[f.family, d.name.rsplit(".", 1)[-1]].append((f, d.name))
            for name in f.source.namespaces:
                self.namespaces[name].add(f.folder)
        self.go_modules: list[tuple[str, str]] = []
        for folder in sorted({"", *folder_ids}):
            mod = root / folder / "go.mod"
            if mod.is_file():
                found = re.search(r"^module\s+(\S+)", mod.read_text("utf-8", "replace"), re.M)
                if found:
                    self.go_modules.append((found[1], folder))

    def edges(self) -> list[Edge]:
        edges: list[Edge] = []
        for f in self.files:
            imported = {spec: self._resolve_import(spec, f) for spec in f.source.imports}
            targets = {t for t in imported.values() if t and t != f.module_id}
            calls: dict[tuple[str, str], int] = defaultdict(int)
            for d in f.source.definitions:
                owner = f"{f.module_id}:{d.name}"
                for call in d.calls:
                    target = self._resolve_call(call, f, d.name, imported)
                    if target and target != owner:
                        calls[owner, target] += 1
            for call in f.source.calls:
                target = self._resolve_call(call, f, "", imported)
                if target and target.split(":")[0] != f.module_id:
                    calls[f.module_id, target] += 1
            for (src, dst), weight in calls.items():
                edges.append(Edge(src, dst, "calls", weight))
                other = self.by_module[dst.split(":")[0]]
                # Some languages use code from other folders without naming the file.
                if other.folder != f.folder and self.folder_ids.get(other.folder) not in targets:
                    targets.add(other.module_id)
            edges += [Edge(f.module_id, t, "imports", 1) for t in sorted(targets)]
        return edges

    def _resolve_import(self, spec: str, f: ReadFile) -> str:
        if f.source.lang == "go":
            for module, folder in self.go_modules:
                if spec == module or spec.startswith(f"{module}/"):
                    inside = posixpath.join(folder, spec[len(module) :].strip("/")).strip("/")
                    return self.folder_ids.get(inside, "")
            return ""
        if spec.startswith(".") and not re.match(r"\.+\w", spec):
            return self._file_at(posixpath.normpath(posixpath.join(f.folder, spec)), f)
        if "/" in spec or re.search(r"\.(h|hh|hpp|hxx|dart|sol|sh|rb|lua|zig|proto|php)$", spec):
            near = self._file_at(posixpath.normpath(posixpath.join(f.folder, spec)), f)
            return near or self._ending_with(re.sub(r"^(@|~|#|\$lib)/", "", spec), f)
        parts = [p for p in re.split(r"::|\\|\.", spec) if p and p not in ("*", "_")]
        inner = f.source.lang == "rust" and parts[:1] in (["crate"], ["self"], ["super"])
        if inner:
            parts = [p for p in parts if p not in ("crate", "self", "super")]
        if not parts:
            return ""
        if f.source.lang == "rust" and len(parts) == 1:  # mod name;
            return self._file_at(posixpath.join(f.folder, parts[0]), f)
        # a.b.C is a file a/b/C, or something inside the file a/b, or everything in the folder.
        for tries in (parts, parts[:-1]):
            if not tries or (len(tries) == 1 and len(parts) > 1 and not inner):
                continue
            found = self._ending_with("/".join(tries), f)
            if found:
                return found
        folders = self.namespaces.get(".".join(parts)) or self.namespaces.get(spec) or set()
        if len(folders) == 1 and f.folder not in folders:
            return self.folder_ids.get(next(iter(folders)), "")
        if f.source.lang == "php" and len(parts) > 2:
            return self._ending_with("/".join(parts[1:]), f)
        return ""

    def _file_at(self, path: str, f: ReadFile) -> str:
        if path in self.by_path:
            return self.by_path[path].module_id
        bare = re.sub(r"\.(js|jsx|mjs|cjs)$", "", path)  # TypeScript imports "./a.js" for a.ts
        inside = [f"{path}/{name}" for name in ("index", "mod", "init", "__init__")]
        for stem in (path, bare, *inside):
            same = [x for x in self.by_stem.get(stem.lower(), []) if x.family == f.family]
            if same:
                return same[0].module_id
        return self.folder_ids.get(path, "") if f.family not in ("js", "c") else ""

    def _ending_with(self, path: str, f: ReadFile) -> str:
        """The only file whose path ends with `path`, with or without its extension."""
        want = path.lower()
        stem = posixpath.splitext(want)[0] if "." in want.rsplit("/", 1)[-1] else want
        found = {
            x.module_id
            for key, group in self.by_stem.items()
            if key in (stem, f"{stem}/index") or key.endswith((f"/{stem}", f"/{stem}/index"))
            for x in group
            if x.family == f.family and (stem == want or x.path.lower().endswith(want))
        }
        return found.pop() if len(found) == 1 and f.module_id not in found else ""

    def _resolve_call(
        self, call: tuple[str, ...], f: ReadFile, inside: str, imported: dict[str, str]
    ) -> str:
        *root, name = call
        own = self.names[f.module_id]
        owner = inside.rsplit(".", 1)[0] if "." in inside else ""
        if root and root[0] in _SELF:
            root = root[1:]
            if not root:
                return self._in_class(owner, name, f)
        if not root:
            if f.family != "js" and owner and f"{owner}.{name}" in own:
                return f"{f.module_id}:{owner}.{name}"
            if name in own:
                return f"{f.module_id}:{name}"
            if name in f.source.aliases:
                spec, original = f.source.aliases[name]
                module = imported.get(spec, "")
                original = name if original in ("*", "default") else original
                return self._defined(module, original)
            if f.family == "js":
                return ""
            return self._nearest(name, f, set(imported.values()))
        if len(root) == 1 and root[0] in f.source.aliases:
            spec, original = f.source.aliases[root[0]]
            module = imported.get(spec, "")
            return self._defined(module, name) or self._defined(
                module, f"{root[0] if original == '*' else original}.{name}"
            )
        holder = root[-1]
        if holder == "?":
            return ""
        exact = [(x, n) for x, n in self.named[f.family, name] if n.endswith(f"{holder}.{name}")]
        exact = exact or [
            (x, n)
            for x, n in self.named[f.family, name]
            if "." not in n
            and holder.lower()
            in (posixpath.basename(x.folder).lower(), x.module_id.rsplit(".", 1)[-1].lower())
        ]
        return f"{exact[0][0].module_id}:{exact[0][1]}" if len(exact) == 1 else ""

    def _defined(self, module: str, name: str) -> str:
        return f"{module}:{name}" if name in self.names.get(module, ()) else ""

    def _in_class(self, owner: str, name: str, f: ReadFile) -> str:
        if not owner:
            return ""
        local = self._defined(f.module_id, f"{owner}.{name}")
        same = [x for x, n in self.named[f.family, name] if n == f"{owner}.{name}"]
        return local or (f"{same[0].module_id}:{owner}.{name}" if len(same) == 1 else "")

    def _nearest(self, name: str, f: ReadFile, imported: set[str]) -> str:
        """A plain name: from an imported file, then the same folder, then the only one anywhere."""
        plain = [(x, n) for x, n in self.named[f.family, name] if "." not in n]
        for group in (
            [c for c in plain if c[0].module_id in imported],
            [c for c in plain if c[0].folder == f.folder],
            plain,
        ):
            if len(group) == 1:
                return f"{group[0][0].module_id}:{group[0][1]}"
            if group:
                return ""
        return ""
