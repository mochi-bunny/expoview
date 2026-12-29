"""Temporary copy of the project for the developer agent, and the tools that act on it."""

from __future__ import annotations

import difflib
import itertools
import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from revsurf.agents.guards import PathGuard
from revsurf.agents.tracing import AgentTraceBuilder
from revsurf.checks.tests import TestRunResult, discover_and_run_tests
from revsurf.parse import is_installed_packages

MAX_READ_CHARS = 60_000
MAX_PROPOSED_TESTS = 3  # per task
_PROPOSED = "_proposed"  # tests/<this> exists only while the manager runs a proposed test
# Left out of the copy: history, caches, and anything likely to hold secrets.
_NOT_COPIED = shutil.ignore_patterns(
    ".git", ".venv", "node_modules", "__pycache__", "cache", ".env", ".env.*", "SUMMARY.md"
)


def copy_project(source: Path, target: Path) -> None:
    def ignore(folder: str, names: list[str]) -> set[str]:
        packages = {n for n in names if is_installed_packages(Path(folder, n))}
        return _NOT_COPIED(folder, names) | packages

    shutil.copytree(source, target, ignore=ignore, symlinks=True)


def read_text_files(root: Path) -> dict[str, str]:
    files: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if path.is_symlink() or not path.is_file() or "__pycache__" in rel.parts:
            continue
        try:
            files[rel.as_posix()] = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
    return files


@dataclass
class Workspace:
    """The copy at `root`, with its starting contents kept so changes can be shown as a patch."""

    root: Path
    original: dict[str, str] = field(init=False)

    def __post_init__(self) -> None:
        self.original = read_text_files(self.root)

    def changed_files(self) -> dict[str, str | None]:
        """New contents of every changed file, or None if it was deleted."""
        current = read_text_files(self.root)
        names = sorted(self.original.keys() | current.keys())
        return {n: current.get(n) for n in names if current.get(n) != self.original.get(n)}

    def restore(self, files: dict[str, str | None]) -> None:
        """Put back changes that changed_files() returned for an identical starting copy."""
        for rel, text in files.items():
            path = self.root / rel
            if text is None:
                path.unlink(missing_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")

    def diff(self) -> str:
        """Unified diff of every change, in the form `patch -p1` accepts."""
        current = read_text_files(self.root)
        out: list[str] = []
        for rel in sorted(self.original.keys() | current.keys()):
            before, after = self.original.get(rel), current.get(rel)
            if before == after:
                continue
            for line in difflib.unified_diff(
                (before or "").splitlines(keepends=True),
                (after or "").splitlines(keepends=True),
                "/dev/null" if before is None else f"a/{rel}",
                "/dev/null" if after is None else f"b/{rel}",
            ):
                end = "" if line.endswith("\n") else "\n\\ No newline at end of file\n"
                out.append(line + end)
        return "".join(out)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    params: dict[str, str]  # name -> description; every parameter is a required string
    run: Callable[[dict[str, Any]], tuple[bool, str]]  # returns (ok, text for the model)


class DeveloperTools:
    """The developer's only way to touch the project.

    Each call goes through PathGuard and is written to the trace here, as it happens, so the trace
    does not depend on what the agent says it did.
    """

    def __init__(
        self,
        workspace: Workspace,
        guard: PathGuard,
        tracer: AgentTraceBuilder,
        progress: Callable[[str], None],
        proposals: list[dict[str, str]],
    ) -> None:
        self._root = workspace.root
        self._guard = guard
        self._tracer = tracer
        self._progress = progress
        self._proposals = proposals

    def specs(self) -> list[ToolSpec]:
        path = {"path": "Path relative to the project root, such as billing/fees.py"}
        return [
            ToolSpec("list_files", "List every file in the project.", {}, self._list),
            ToolSpec("read_file", "Read one file.", path, self._read),
            ToolSpec(
                "edit_file",
                "Replace old_text, which must occur exactly once in the file, with new_text.",
                {**path, "old_text": "Exact text to replace", "new_text": "Replacement text"},
                self._edit,
            ),
            ToolSpec(
                "write_file",
                "Create a file, or replace all of its contents.",
                {**path, "content": "The complete file contents"},
                self._write,
            ),
            ToolSpec(
                "run_tests",
                "Run the developer tests in tests/developer. QA's acceptance tests run later.",
                {},
                self._tests,
            ),
            ToolSpec(
                "propose_qa_test",
                "Propose an extra acceptance test. The manager runs and judges it first.",
                {
                    "content": "A complete Python test file, in the same format as QA's tests",
                    "reason": "The design statement that this test checks",
                },
                self._propose,
            ),
        ]

    def call(self, spec: ToolSpec, args: dict[str, Any]) -> tuple[bool, str]:
        allowed, reason = self._guard.can_use_tool(spec.name, args)
        if not allowed:
            ok, text = False, reason
        else:
            try:
                ok, text = spec.run(args)
            except UnicodeDecodeError:
                ok, text = False, "not a text file"
            except OSError as exc:
                ok, text = False, exc.strerror or type(exc).__name__
        summary = "ok" if ok else text.splitlines()[0]
        if ok and spec.name == "run_tests":
            summary, *failed = text.splitlines()
            names = [m[1] for line in failed if (m := re.match(r"FAILED (.+?): ", line))]
            summary += f": {', '.join(names[:10])}" if names else ""
        logged = {"path": str(args["path"])} if "path" in args else {}
        self._tracer.record_tool(spec.name, dict(logged), summary)
        self._progress(f"  {spec.name} {logged.get('path', '')} → {summary}".replace("  →", " →"))
        return ok, text

    def _list(self, _: dict[str, Any]) -> tuple[bool, str]:
        return True, "\n".join(read_text_files(self._root))

    def _read(self, args: dict[str, Any]) -> tuple[bool, str]:
        text = (self._root / args["path"]).read_text(encoding="utf-8")
        if len(text) > MAX_READ_CHARS:
            return True, text[:MAX_READ_CHARS] + "\n[file cut off here]"
        return True, text or "(empty file)"

    def _edit(self, args: dict[str, Any]) -> tuple[bool, str]:
        target = self._root / args["path"]
        text = target.read_text(encoding="utf-8")
        count = text.count(args["old_text"]) if args["old_text"] else 0
        if count != 1:
            return False, f"old_text occurs {count} times; it must occur exactly once"
        target.write_text(text.replace(args["old_text"], args["new_text"]), encoding="utf-8")
        return True, "edited"

    def _write(self, args: dict[str, Any]) -> tuple[bool, str]:
        target = self._root / args["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(args["content"], encoding="utf-8")
        return True, "written"

    def _tests(self, _: dict[str, Any]) -> tuple[bool, str]:
        result = discover_and_run_tests(self._root, suites=("developer",))
        return True, describe_tests(result, self._root)


    def _propose(self, args: dict[str, Any]) -> tuple[bool, str]:
        try:
            code = _python_file(args["content"])
        except ValueError as exc:
            return False, f"the test is {exc}"
        if not re.search(r"^def test_\w+\(\)", code, re.MULTILINE):
            return False, "the file needs a top-level function named test_... with no arguments"
        if any(p["code"] == code for p in self._proposals):
            return False, "this test was already proposed"
        if len(self._proposals) >= MAX_PROPOSED_TESTS:
            return False, f"only {MAX_PROPOSED_TESTS} tests can be proposed per task"
        self._proposals.append(
            {"code": code, "reason": args["reason"], "status": "pending", "decision": ""}
        )
        return True, "sent to the manager"


def _python_file(text: str) -> str:
    """The reply without a code fence. Raises ValueError if it is not Python."""
    code = re.sub(r"\A```\w*\n|\n```\s*\Z", "", text.strip()) + "\n"
    try:
        compile(code, "tests", "exec")
    except (SyntaxError, ValueError) as exc:
        where = f"{exc.msg}, line {exc.lineno}" if isinstance(exc, SyntaxError) else str(exc)
        raise ValueError(f"not valid Python: {where}") from exc
    return code


def _file_name(node_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", node_id)


def run_proposed_test(root: Path, code: str) -> str:
    """Run one proposed test by itself, without adding it to any suite."""
    folder = root / "tests" / _PROPOSED
    folder.mkdir(parents=True)
    try:
        (folder / "test_proposed.py").write_text(code, encoding="utf-8")
        return describe_tests(discover_and_run_tests(root, suites=(_PROPOSED,)), root)
    finally:
        shutil.rmtree(folder)


def save_approved_test(root: Path, node_id: str, code: str) -> str:
    """Add an approved test to the acceptance tests, without replacing an existing file."""
    folder = root / "tests" / "acceptance"
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"test_proposed_{_file_name(node_id)}"
    n = next(n for n in itertools.count(1) if not (folder / f"{stem}_{n}.py").exists())
    path = folder / f"{stem}_{n}.py"
    path.write_text(f"# Proposed by the developer, approved by the manager.\n{code}", "utf-8")
    return path.relative_to(root).as_posix()


def describe_tests(
    result: TestRunResult, root: Path, failures: dict[str, str] | None = None
) -> str:
    """Counts and failures as text, with the temporary folder's path left out."""
    shown = result.failures if failures is None else failures
    lines = [f"{result.passed} passed, {result.failed} failed"]
    lines += [f"FAILED {test}: {error}" for test, error in sorted(shown.items())]
    return "\n".join(lines).replace(str(root), ".")


def save_qa_tests(root: Path, node_id: str, text: str) -> str:
    """Write QA's reply as an acceptance test file. Raises ValueError if it is not Python."""
    try:
        code = _python_file(text)
    except ValueError as exc:
        raise ValueError(f"QA's tests are {exc}") from exc
    rel = f"tests/acceptance/test_qa_{_file_name(node_id)}.py"
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(code, encoding="utf-8")
    return rel


def acceptance_tests_text(root: Path) -> str:
    folder = root / "tests" / "acceptance"
    return "\n\n".join(
        f"File {p.relative_to(root).as_posix()}:\n{p.read_text(encoding='utf-8').strip()}"
        for p in sorted(folder.glob("test_*.py"))
    )
