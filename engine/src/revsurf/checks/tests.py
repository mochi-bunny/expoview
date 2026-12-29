"""Run acceptance and developer tests and map outcomes to node ids."""

from __future__ import annotations

import ast
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from revsurf.model.types import CoverageItem, TestOrigin
from revsurf.syntax import language_of

_NODE_MARKER_RE = re.compile(r"#\s*revsurf:\s*node=([^\s]+)")

_ANY_MARKER_RE = re.compile(r"revsurf:\s*node=([^\s*]+)")


@dataclass
class TestRunResult:
    passed: int = 0
    failed: int = 0
    coverage_items: list[CoverageItem] = field(default_factory=list)
    stdout: str = ""
    stderr: str = ""
    exit_code: int = 0
    failures: dict[str, str] = field(default_factory=dict)  # "<file>::<test>" -> error

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and self.failed == 0


def _extract_test_targets(test_file: Path, origin: TestOrigin) -> list[tuple[str, str]]:
    """Find (test_func_name, target_node_id) pairs declared via '# revsurf: node=<id>' comments."""
    text = test_file.read_text(encoding="utf-8")
    lines = text.splitlines()
    try:
        tree = ast.parse(text, filename=str(test_file))
    except SyntaxError:
        return []

    out: list[tuple[str, str]] = []
    for stmt in tree.body:
        if isinstance(stmt, ast.FunctionDef) and stmt.name.startswith("test_"):
            # Look at the 3 lines above the def and the docstring/first body line.
            lo = max(stmt.lineno - 4, 0)
            hi = min((stmt.end_lineno or stmt.lineno), len(lines))
            snippet = "\n".join(lines[lo:hi])
            for match in _NODE_MARKER_RE.finditer(snippet):
                node_id = match.group(1).strip()
                out.append((f"{test_file.stem}::{stmt.name}", node_id))
    return out


def _run_other_language(repo_root: Path, test_file: Path, command: str) -> str:
    """Run one test file with the project's own command. Returns an error, or "" if it passed."""
    rel = test_file.relative_to(repo_root).as_posix()
    words = [w.replace("{file}", rel) for w in shlex.split(command)]
    program = shutil.which(words[0]) if words else None
    if program is None:
        return f"The test command could not be found: {words[0] if words else command}"
    try:
        proc = subprocess.run(
            [program, *words[1:]],
            cwd=repo_root,
            env=_safe_env(),
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
    except subprocess.TimeoutExpired:
        return "Timed out after 120s"
    lines = (proc.stderr or proc.stdout).strip().splitlines()
    return "" if proc.returncode == 0 else (lines or [f"Exit code {proc.returncode}"])[-1][:300]


def _safe_env() -> dict[str, str]:
    """Tests can be written by a model, so they must not see API keys or tokens."""
    keep = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "SYSTEMROOT", "TEMP", "TMP")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    # Cached bytecode can hide an edit made within the same second.
    return {**env, "PYTHONDONTWRITEBYTECODE": "1"}


def discover_and_run_tests(
    repo_root: Path,
    commands: Mapping[str, str] | None = None,
    suites: Sequence[str] = ("acceptance", "developer"),
) -> TestRunResult:
    """Execute the test files in tests/<suite> for each suite.

    Python tests run function by function. Test files in other languages run one by one with the
    given commands (from .review/tests.yaml), and pass if the command succeeds.
    """
    tests_dir = repo_root / "tests"
    if not tests_dir.exists():
        return TestRunResult()

    coverage_items: list[CoverageItem] = []
    passed_total = 0
    failed_total = 0
    failures: dict[str, str] = {}
    stdout_chunks: list[str] = []
    stderr_chunks: list[str] = []

    for origin in suites:
        suite_dir = tests_dir / origin
        if not suite_dir.exists():
            continue
        command = (commands or {}).get(origin, "")
        for tf in sorted(suite_dir.rglob("*")) if command else []:
            if tf.suffix == ".py" or not tf.is_file() or not language_of(tf.name):
                continue
            marked = _ANY_MARKER_RE.findall(tf.read_text(encoding="utf-8", errors="replace"))
            if not marked:
                continue  # a helper file, not a test
            test_id = tf.relative_to(suite_dir).as_posix()
            error = _run_other_language(repo_root, tf, command)
            if error:
                failed_total += 1
                failures[f"{test_id}::(whole file)"] = error
            else:
                passed_total += 1
            coverage_items += [
                CoverageItem(n, test_id, origin, passed=not error)  # type: ignore[arg-type]
                for n in dict.fromkeys(marked)
            ]
        test_files = sorted(suite_dir.glob("test_*.py"))
        for tf in test_files:
            targets = _extract_test_targets(tf, origin)  # type: ignore[arg-type]
            # Try executing each test function directly in an isolated subprocess
            # so it works identically with or without pytest installed.
            runner_code = f"""
import importlib.util, json, sys, traceback
sys.path.insert(0, {str(repo_root)!r})
spec = importlib.util.spec_from_file_location("mod", {str(tf)!r})
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
results = {{}}
for name in sorted(dir(mod)):
    if name.startswith("test_") and callable(getattr(mod, name)):
        fn = getattr(mod, name)
        try:
            fn()
            results[name] = {{"passed": True, "error": ""}}
        except BaseException as exc:
            results[name] = {{"passed": False, "error": f"{{type(exc).__name__}}: {{exc}}"}}
print("REVSURF_RESULTS=" + json.dumps(results))
"""
            try:
                proc = subprocess.run(
                    [sys.executable, "-c", runner_code],
                    cwd=repo_root,
                    env=_safe_env(),
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=30,
                )
            except subprocess.TimeoutExpired:
                proc = subprocess.CompletedProcess([], 1, "", "Timed out after 30s")
            stdout_chunks.append(proc.stdout)
            if proc.stderr:
                stderr_chunks.append(proc.stderr)

            parsed_results: dict[str, dict[str, object]] | None = None
            for line in proc.stdout.splitlines():
                if line.startswith("REVSURF_RESULTS="):
                    parsed_results = json.loads(line.split("=", 1)[1])

            if parsed_results is None:
                # The file never ran, for example because the code it imports is broken.
                error = (proc.stderr.strip().splitlines() or ["The test file did not run"])[-1]
                names = [test_id.split("::", 1)[1] for test_id, _ in targets] or ["(whole file)"]
                parsed_results = {name: {"passed": False, "error": error} for name in names}

            for fn_name, info in sorted(parsed_results.items()):
                if info.get("passed"):
                    passed_total += 1
                else:
                    failed_total += 1
                    failures[f"{tf.stem}::{fn_name}"] = str(info.get("error", ""))

            for test_id, node_id in targets:
                fn_name = test_id.split("::", 1)[1]
                ok = bool(parsed_results.get(fn_name, {}).get("passed", False))
                coverage_items.append(
                    CoverageItem(
                        node_id=node_id,
                        test_id=test_id,
                        origin=origin,  # type: ignore[arg-type]
                        passed=ok,
                    )
                )

    return TestRunResult(
        passed=passed_total,
        failed=failed_total,
        coverage_items=coverage_items,
        stdout="\n".join(stdout_chunks),
        stderr="\n".join(stderr_chunks),
        exit_code=0 if failed_total == 0 else 1,
        failures=failures,
    )
