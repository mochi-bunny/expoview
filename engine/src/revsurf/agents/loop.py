"""Deterministic QA -> developer -> manager verify loop.

The engine checks every developer try itself. A failed try goes straight back to the developer.
The manager takes over once the checks pass or the tries are used up. If it rejects work while
tries are left, the developer continues; otherwise a human decides.

LangGraph saves the state after every step. An interrupted loop continues from the next step, as
long as the code, tests, design and task are the same; a finished one starts again. The state holds
everything a later step needs, because the workspace copy is gone once a run stops. Without
langgraph, a small SQLite runner does the same.
"""

from __future__ import annotations

import json
import sqlite3
import tempfile
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, TypedDict, cast

from revsurf.agents.guards import PathGuard
from revsurf.agents.llm import LLMClient, LLMError
from revsurf.agents.prompts.builder import DesignDoc, Policy, TaskSpec
from revsurf.agents.roles.developer import run_developer
from revsurf.agents.roles.manager import run_manager_verify
from revsurf.agents.roles.qa import run_qa
from revsurf.agents.workspace import (
    Workspace,
    acceptance_tests_text,
    copy_project,
    save_qa_tests,
)
from revsurf.checks.structure import check_structure
from revsurf.checks.tests import TestRunResult, discover_and_run_tests
from revsurf.config import DEFAULT_MODELS, EngineConfig
from revsurf.graph.build import CodeGraph, build_graph
from revsurf.hashing import canonical_json, sha256_prefixed
from revsurf.model.types import AgentRunRecord, ToolCallRecord
from revsurf.parse.walker import parse_repository
from revsurf.store.repo_files import StructureMap


class LoopState(TypedDict, total=False):
    run_id: str
    node_id: str
    attempt: int
    max_retries: int
    qa_output: str
    dev_output: str
    checks_ok: bool
    feedback: str  # why the last try was not good enough
    verdict: str
    clause_id: str
    reason: str
    completed_steps: list[str]
    next_step: str  # used by the runner without LangGraph
    fingerprint: str  # what the run started from; it resumes only if this still matches
    saved: str  # JSON: changed files, agent logs and facts, so a new process can go on


STEP_NAMES = {"qa": "QA", "develop": "the developer", "verify": "the manager"}
_SAVED_FACTS = ("qa_file", "qa_tests", "try_failures", "try_changes", "verdicts", "node_hash")


@dataclass
class LoopResult:
    run_id: str
    thread_id: str
    verdict: str
    clause_id: str
    reason: str
    completed_steps: list[str] = field(default_factory=list)
    agent_runs: list[AgentRunRecord] = field(default_factory=list)
    used_langgraph: bool = False
    attempts: int = 0  # developer tries used
    resumed_at: str = ""  # the step an interrupted run continued from
    changes: str = ""  # unified diff of what the agents changed in the workspace copy
    # Facts the memory step learns from.
    qa_file: str = ""
    qa_tests: str = ""
    try_failures: list[dict[str, str]] = field(default_factory=list)  # per try: check -> error
    try_changes: list[str] = field(default_factory=list)  # per try: diff so far, if it failed
    verdicts: list[tuple[str, str]] = field(default_factory=list)  # per manager run
    lessons: list[dict[str, str]] = field(default_factory=list)  # memory decisions, for output
    node_hash: str = ""  # the node's code when the loop ended


def _blocking_failures(
    result: TestRunResult, already_failing: set[str], node_id: str
) -> dict[str, str]:
    """Failures this task must answer for: any on its own node, and any it newly caused."""
    own = {c.test_id for c in result.coverage_items if c.node_id == node_id}
    return {t: e for t, e in result.failures.items() if t in own or t not in already_failing}


@dataclass(frozen=True)
class _Checks:
    """What the engine itself found after a developer try."""

    tests_passed: bool
    report: str
    new_violations: int
    failures: dict[str, str]  # failing test or rule id -> what went wrong
    node_hash: str

    @property
    def ok(self) -> bool:
        return self.tests_passed and self.new_violations == 0

    def describe(self) -> str:
        text = self.report
        if self.new_violations:
            text += f"\n{self.new_violations} new structure map violation(s)"
        return text


class _CheckpointStore:
    """Minimal SQLite checkpoint store for resume-skipping finished steps."""

    def __init__(self, db_path: Path) -> None:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(db_path))
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS step_checkpoints (
                thread_id TEXT PRIMARY KEY,
                state_json TEXT NOT NULL
            )
            """
        )
        self._conn.commit()

    def load(self, thread_id: str) -> dict[str, Any]:
        row = self._conn.execute(
            "SELECT state_json FROM step_checkpoints WHERE thread_id=?", (thread_id,)
        ).fetchone()
        return json.loads(row[0]) if row else {}

    def save(self, thread_id: str, state: dict[str, Any]) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO step_checkpoints (thread_id, state_json) VALUES (?, ?)",
            (thread_id, json.dumps(state, sort_keys=True)),
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()


def run_delegation_loop(
    *,
    run_id: str,
    thread_id: str,
    repo_root: Path,
    loop_db_path: Path,
    graph: CodeGraph,
    structure_map: StructureMap,
    design: DesignDoc,
    policy: Policy,
    task: TaskSpec,
    llm: LLMClient,
    qa_memory: str = "",
    dev_memory: str = "",
    manager_memory: str = "",
    utility_index_text: str = "",
    max_retries: int = EngineConfig.max_developer_retries,
    excluded_dirs: tuple[str, ...] = EngineConfig.excluded_dirs,
    progress: Callable[[str], None] = lambda _: None,
    restart: bool = False,
) -> LoopResult:
    """Run the loop on a temporary copy of the project. The project itself is never changed.

    Continues an interrupted run of the same thread unless `restart` is set.
    """
    with tempfile.TemporaryDirectory(prefix="revsurf-loop-") as tmp:
        root = Path(tmp).resolve() / repo_root.name
        copy_project(repo_root, root)
        workspace = Workspace(root)
        result = _run_loop(
            run_id=run_id,
            thread_id=thread_id,
            workspace=workspace,
            loop_db_path=loop_db_path,
            graph=graph,
            structure_map=structure_map,
            design=design,
            policy=policy,
            task=task,
            llm=llm,
            qa_memory=qa_memory,
            dev_memory=dev_memory,
            manager_memory=manager_memory,
            utility_index_text=utility_index_text,
            max_retries=max_retries,
            excluded_dirs=excluded_dirs,
            progress=progress,
            restart=restart,
        )
        return replace(result, changes=workspace.diff())


def _run_loop(
    *,
    run_id: str,
    thread_id: str,
    workspace: Workspace,
    loop_db_path: Path,
    graph: CodeGraph,
    structure_map: StructureMap,
    design: DesignDoc,
    policy: Policy,
    task: TaskSpec,
    llm: LLMClient,
    qa_memory: str,
    dev_memory: str,
    manager_memory: str,
    utility_index_text: str,
    max_retries: int,
    excluded_dirs: tuple[str, ...],
    progress: Callable[[str], None],
    restart: bool,
) -> LoopResult:
    """Execute the deterministic QA -> developer -> manager verify loop."""
    root = workspace.root
    area = task.node_id.split(":", 1)[0].split(".", 1)[0]
    # The developer may add its own tests, but never touch the acceptance tests.
    writable = (*structure_map.writable_paths.get(area, []), "tests/developer")
    guard = PathGuard(repo_root=root, writable_prefixes=writable)

    def violations_in(code: CodeGraph) -> set[tuple[str, str, str]]:
        return {(v.src, v.dst, v.clause_id) for v in check_structure(root, code, structure_map)[0]}

    # Problems that were there before the task are not the developer's to answer for.
    already_failing = set(discover_and_run_tests(root).failures)
    known_violations = violations_in(graph)
    agent_runs: list[AgentRunRecord] = []
    facts = LoopResult(run_id, thread_id, verdict="", clause_id="", reason="")

    def fingerprint() -> str:
        # Reviews and role notes in .review/ may change without making the saved work wrong.
        code = {p: t for p, t in workspace.original.items() if not p.startswith(".review/")}
        label = llm.model_label(DEFAULT_MODELS["qa"])
        parts = {
            "code": code,
            "design": design.render(),
            "policy": policy.render(),
            "structure": structure_map.raw_text,
            "task": [task.node_id, task.objective, max_retries],
            "offline": label.startswith("offline-fake"),  # never build on placeholder replies
        }
        return sha256_prefixed(canonical_json(parts))

    def save() -> str:
        return json.dumps(
            {
                "files": workspace.changed_files(),
                "agent_runs": [asdict(r) for r in agent_runs],
                "facts": {name: getattr(facts, name) for name in _SAVED_FACTS},
            }
        )

    def restore(state: LoopState, step: str) -> None:
        saved = json.loads(state["saved"])
        workspace.restore(saved["files"])
        for r in saved["agent_runs"]:
            calls = tuple(ToolCallRecord(**c) for c in r["tool_calls"])
            agent_runs.append(AgentRunRecord(**{**r, "run_id": run_id, "tool_calls": calls}))
        for name, value in saved["facts"].items():
            setattr(facts, name, value)
        facts.verdicts = [(verdict, reason) for verdict, reason in facts.verdicts]
        facts.resumed_at = step
        progress(f"Continuing the interrupted run at {STEP_NAMES[step]}")

    def can_resume(state: LoopState, step: str) -> bool:
        if restart or step not in STEP_NAMES or not state.get("saved"):
            return False
        if state.get("fingerprint") == start["fingerprint"]:
            return True
        progress("Starting again: the code, design or task changed since the interrupted run")
        return False

    start: LoopState = {
        "run_id": run_id,
        "node_id": task.node_id,
        "attempt": 0,
        "max_retries": max_retries,
        "completed_steps": [],
        "fingerprint": fingerprint(),
    }

    def run_checks() -> _Checks:
        test_res = discover_and_run_tests(root)
        blocking = _blocking_failures(test_res, already_failing, task.node_id)
        try:
            parsed = parse_repository(root, excluded_dirs=excluded_dirs)
            after = build_graph(parsed.nodes, parsed.edges)
            new = violations_in(after) - known_violations
            node = after.nodes.get(task.node_id)
        except SyntaxError as exc:
            new, node = set(), None
            blocking["(syntax)"] = f"{Path(exc.filename or '').name}: {exc.msg}"
        report = "\n".join(
            [f"{test_res.passed} passed, {test_res.failed} failed"]
            + [f"FAILED {test}: {error}" for test, error in sorted(blocking.items())]
        ).replace(str(root), ".")
        rules = {clause: f"{src} -> {dst} is forbidden" for src, dst, clause in sorted(new)}
        return _Checks(
            tests_passed=not blocking,
            report=report,
            new_violations=len(new),
            failures={t: e.replace(str(root), ".") for t, e in blocking.items()} | rules,
            node_hash=node.content_hash if node else "",
        )

    def step_qa(state: LoopState) -> LoopState:
        progress("QA: writing acceptance tests from the design")
        qa_out, ar = run_qa(
            run_id=run_id,
            design=design,
            policy=policy,
            node_id=task.node_id,
            llm=llm,
            role_memory=qa_memory,
        )
        agent_runs.append(ar)
        try:
            saved = save_qa_tests(root, task.node_id, qa_out)
        except ValueError as exc:
            raise LLMError(str(exc)) from exc
        progress(f"  wrote {saved}")
        facts.qa_file, facts.qa_tests = saved, (root / saved).read_text(encoding="utf-8")
        done = list(state.get("completed_steps", []))
        if "qa" not in done:
            done.append("qa")
        return {**state, "qa_output": qa_out, "completed_steps": done, "saved": save()}

    def step_develop(state: LoopState) -> LoopState:
        attempt = int(state.get("attempt", 0)) + 1
        progress(f"Developer: attempt {attempt} of {max_retries}")
        feedback = state.get("feedback", "")
        current = task
        if feedback:
            current = replace(task, objective=f"{task.objective}. {feedback}")
        dev_out, ar = run_developer(
            run_id=run_id,
            design_slice=design,
            policy=policy,
            structure_map_text=structure_map.raw_text,
            utility_index_text=utility_index_text,
            acceptance_tests_text=acceptance_tests_text(root),
            task=current,
            workspace=workspace,
            guard=guard,
            llm=llm,
            role_memory=dev_memory,
            progress=progress,
        )
        agent_runs.append(ar)
        checks = run_checks()
        facts.try_failures.append(checks.failures)
        # The final diff hides mistakes that a later try undid, so keep each failed try.
        facts.try_changes.append("" if checks.ok else workspace.diff())
        if checks.ok:
            progress("  engine checks: pass")
        else:
            left = max_retries - attempt
            progress(
                "  engine checks: fail, "
                + (f"{left} left" if left else "no tries left, handing over to the manager")
            )
        done = list(state.get("completed_steps", []))
        if "develop" not in done:
            done.append("develop")
        return {
            **state,
            "dev_output": dev_out,
            "attempt": attempt,
            "checks_ok": checks.ok,
            "feedback": ""
            if checks.ok
            else f"Your last try failed the engine's checks: {checks.describe()}",
            "completed_steps": done,
            "saved": save(),
        }

    def step_verify(state: LoopState) -> LoopState:
        progress("Manager: rerunning every test and check")
        checks = run_checks()
        # Edits add up over the tries, so the manager sees every tool call and not only the last.
        tries = [r for r in agent_runs if r.role == "developer"]
        calls = [c for r in tries for c in r.tool_calls]
        dev_trace = replace(
            tries[-1], tool_calls=tuple(replace(c, seq=i) for i, c in enumerate(calls, 1))
        )
        verdict, ar = run_manager_verify(
            run_id=run_id,
            policy=policy,
            design=design,
            structure_map_text=structure_map.raw_text,
            utility_index_text=utility_index_text,
            task=task,
            developer_trace=dev_trace,
            tests_passed=checks.tests_passed,
            test_report=checks.report,
            changes=workspace.diff(),
            structure_violations=checks.new_violations,
            tries=f"{state.get('attempt', 0)} of {max_retries}",
            llm=llm,
            role_memory=manager_memory,
        )
        agent_runs.append(ar)
        facts.verdicts.append((verdict.verdict, verdict.reason))
        facts.node_hash = checks.node_hash
        progress(f"  {verdict.verdict}: {verdict.reason}")
        done = list(state.get("completed_steps", []))
        if "verify" not in done:
            done.append("verify")
        return {
            **state,
            "verdict": verdict.verdict,
            "clause_id": verdict.clause_id,
            "reason": verdict.reason,
            "feedback": f"The manager rejected the last try: {verdict.reason}",
            "completed_steps": done,
            "saved": save(),
        }

    def tries_left(state: LoopState) -> bool:
        return int(state.get("attempt", 0)) < max_retries

    def route_after_develop(state: LoopState) -> str:
        return "develop" if not state.get("checks_ok") and tries_left(state) else "verify"

    def route_after_verify(state: LoopState) -> str:
        verdict = state.get("verdict", "fail")
        if verdict == "pass":
            return "end"
        if verdict == "amendment" or not tries_left(state):
            return "human_gate"
        return "develop"

    # Preferred path: LangGraph StateGraph + SqliteSaver
    try:
        from langgraph.checkpoint.sqlite import SqliteSaver
        from langgraph.graph import END, START, StateGraph

        sg = StateGraph(LoopState)
        sg.add_node("qa", step_qa)
        sg.add_node("develop", step_develop)
        sg.add_node("verify", step_verify)
        sg.add_node("human_gate", lambda s: s)
        sg.add_edge(START, "qa")
        sg.add_edge("qa", "develop")
        sg.add_conditional_edges(
            "develop", route_after_develop, {"develop": "develop", "verify": "verify"}
        )
        sg.add_conditional_edges(
            "verify",
            route_after_verify,
            {"end": END, "develop": "develop", "human_gate": "human_gate"},
        )
        sg.add_edge("human_gate", END)

        loop_db_path.parent.mkdir(parents=True, exist_ok=True)
        with SqliteSaver.from_conn_string(str(loop_db_path)) as saver:
            compiled = sg.compile(checkpointer=saver)
            config: Any = {"configurable": {"thread_id": thread_id}}
            snapshot = compiled.get_state(config)
            pending = snapshot.next[0] if snapshot.next else ""
            graph_input: LoopState | None = start
            if can_resume(cast(LoopState, snapshot.values), pending):
                restore(cast(LoopState, snapshot.values), pending)
                graph_input = None  # tells LangGraph to continue from its last checkpoint
            else:
                # Otherwise values from the last run, such as its feedback, would carry over.
                saver.delete_thread(thread_id)
            # "sync" saves each step before the next one starts, so a kill loses only one step.
            final_state = compiled.invoke(graph_input, config=config, durability="sync")
        return replace(
            facts,
            verdict=str(final_state.get("verdict", "fail")),
            clause_id=str(final_state.get("clause_id", "P-1")),
            reason=str(final_state.get("reason", "")),
            completed_steps=list(final_state.get("completed_steps", [])),
            agent_runs=agent_runs,
            used_langgraph=True,
            attempts=int(final_state.get("attempt", 0)),
        )
    except ImportError:
        pass

    # Fallback without LangGraph, with the same steps, routes and resume rules.
    ckpt = _CheckpointStore(loop_db_path)
    try:
        state = cast(LoopState, ckpt.load(thread_id))
        step = state.get("next_step", "")
        if can_resume(state, step):
            restore(state, step)
        else:
            state, step = start, "qa"
        steps = {"qa": step_qa, "develop": step_develop, "verify": step_verify}
        routes: dict[str, Callable[[LoopState], str]] = {
            "qa": lambda _: "develop",
            "develop": route_after_develop,
            "verify": route_after_verify,
        }
        while step in steps:
            state = steps[step](state)
            step = routes[step](state)
            state["next_step"] = step
            ckpt.save(thread_id, dict(state))
        return replace(
            facts,
            verdict=str(state.get("verdict", "fail")),
            clause_id=str(state.get("clause_id", "P-1")),
            reason=str(state.get("reason", "")),
            completed_steps=list(state.get("completed_steps", [])),
            agent_runs=agent_runs,
            used_langgraph=False,
            attempts=int(state.get("attempt", 0)),
        )
    finally:
        ckpt.close()
