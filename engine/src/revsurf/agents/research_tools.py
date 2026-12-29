"""Read-only tools for the researcher agent. They work on a copy that holds no secrets."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from revsurf.agents.guards import PathGuard
from revsurf.agents.tracing import AgentTraceBuilder
from revsurf.agents.workspace import MAX_READ_CHARS, ToolSpec, read_text_files
from revsurf.graph.build import CodeGraph

MAX_MATCHES = 60


class ResearchTools:
    """Every call is written to the trace here, as it happens. No tool can change a file."""

    def __init__(
        self,
        root: Path,
        graph: CodeGraph,
        tracer: AgentTraceBuilder,
        progress: Callable[[str], None],
    ) -> None:
        self._root = root
        self._graph = graph
        self._guard = PathGuard(repo_root=root, writable_prefixes=())
        self._tracer = tracer
        self._progress = progress

    def specs(self) -> list[ToolSpec]:
        return [
            ToolSpec(
                "search_code",
                "Find lines containing this text in any file, ignoring case.",
                {"text": "Text to find, such as wishlist"},
                self._search,
            ),
            ToolSpec(
                "read_file",
                "Read one file.",
                {"path": "Path relative to the project root, such as billing/fees.py"},
                self._read,
            ),
            ToolSpec(
                "find_links",
                "Show what calls or imports an item, and what it calls or imports.",
                {"item": "An id from the outline, such as billing.fees:compute_fee"},
                self._links,
            ),
        ]

    def call(self, spec: ToolSpec, args: dict[str, Any]) -> tuple[bool, str]:
        try:
            ok, text = spec.run(args)
        except UnicodeDecodeError:
            ok, text = False, "not a text file"
        except OSError as exc:
            ok, text = False, exc.strerror or type(exc).__name__
        summary = "ok" if ok else text.splitlines()[0]
        self._tracer.record_tool(spec.name, {k: str(v)[:200] for k, v in args.items()}, summary)
        shown = " ".join(str(v)[:80] for v in args.values())
        self._progress(f"  {spec.name} {shown} → {summary}")
        return ok, text

    def _search(self, args: dict[str, Any]) -> tuple[bool, str]:
        wanted = args["text"].strip().casefold()
        if not wanted:
            return False, "give some text to find"
        found = [
            f"{path}:{n}: {line.strip()[:200]}"
            for path, text in read_text_files(self._root).items()
            if not path.startswith(".review/")
            for n, line in enumerate(text.splitlines(), 1)
            if wanted in line.casefold()
        ]
        more = [f"... and {len(found) - MAX_MATCHES} more"] if len(found) > MAX_MATCHES else []
        return True, "\n".join(found[:MAX_MATCHES] + more) or "no matches"

    def _read(self, args: dict[str, Any]) -> tuple[bool, str]:
        if not self._guard.can_read(args["path"]):
            return False, "P-PATH-ESCAPE: only files inside the project can be read"
        text = (self._root / args["path"]).read_text(encoding="utf-8")
        if len(text) > MAX_READ_CHARS:
            return True, text[:MAX_READ_CHARS] + "\n[file cut off here]"
        return True, text or "(empty file)"

    def _links(self, args: dict[str, Any]) -> tuple[bool, str]:
        item = args["item"].strip()
        if item not in self._graph.nodes:
            return False, "no such item in the outline"
        used_by, uses = self._graph.callers_of(item), self._graph.callees_of(item)
        return True, "\n".join(
            f"{label}: {', '.join(ids) or 'nothing'}"
            for label, ids in (("Used by", used_by), ("Uses", uses))
        )


def project_outline(graph: CodeGraph, cap: int = 40_000) -> str:
    """Every file with its functions and classes. Falls back to file names in a huge project."""
    files: dict[str, list[str]] = {}
    for node in graph.nodes.values():
        if node.is_folder:
            continue
        lines = files.setdefault(node.path, [])
        if node.kind == "module":
            lines.insert(0, f"{node.path} ({node.node_id})")
        else:
            lines.append(f"  - {node.node_id} {node.signature}".rstrip())
    full = "\n".join("\n".join(files[p]) for p in sorted(files))
    if len(full) <= cap:
        return full
    names = "\n".join(files[p][0] for p in sorted(files))
    return f"{names[:cap]}\n(Functions are left out because the project is large.)"


def relevant_code(root: Path, question: str, cap: int = 40_000) -> str:
    """The files sharing most words with the question, for providers without tools."""
    words = {w for w in re.findall(r"[a-z]{4,}", question.casefold())}
    scored = []
    for path, text in read_text_files(root).items():
        if path.startswith(".review/") or path.endswith((".lock", ".json", ".md")):
            continue
        low = f"{path} {text}".casefold()
        scored.append((-sum(w in low for w in words), path, text))
    out: list[str] = []
    left = cap
    for _, path, text in sorted(scored):
        if len(text) + len(path) + 20 <= left:
            out.append(f"File {path}:\n```\n{text.strip()}\n```")
            left -= len(text) + len(path) + 20
    return "\n\n".join(out)
