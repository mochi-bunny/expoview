"""Deterministic QA -> developer -> manager verify loop.

Each agent answers for its own tests, and the engine runs them on its behalf:

1. The developer runs only tests/developer. The engine reruns those and checks the structure rules.
2. If the developer proposed acceptance tests, the manager runs and judges them first. Only approved
   ones join tests/acceptance.
3. QA's tests in tests/acceptance run. QA never sees or runs the developer's tests.
4. The manager gets fresh results for both suites and ends the loop by passing the work.

Failed developer or QA tests go straight back to the developer. The manager also takes over when the
tries are used up. If it rejects work while tries are left, the developer continues; otherwise a
human decides.

LangGraph saves the state after every step. An interrupted loop continues from the next step, as
long as the code, tests, design and task are the same; a finished one starts again. The state holds
everything a later step needs, because the workspace copy is gone once a run stops. Without
langgraph, a small SQLite runner does the same.
"""

from __future__ import annotations

import json
import re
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
from revsurf.agents.roles.manager import TestReport, run_manager_verify, run_test_review
from revsurf.agents.roles.qa import run_qa
from revsurf.agents.workspace import (
    Workspace,
    acceptance_tests_text,
    copy_project,
    describe_tests,
    run_proposed_test,
    save_approved_test,
    save_qa_tests,
)
from revsurf.checks.reuse import check_near_duplicates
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
    checks_ok: bool  # whether the last engine check in this try passed
    feedback: str  # why the last try was not good enough
    verdict: str
    clause_id: str
    reason: str
    completed_steps: list[str]
    next_step: str  # used by the runner without LangGraph
    fingerprint: str  # what the run started from; it resumes only if this still matches
    saved: str  # JSON: changed files, agent logs and facts, so a new process can go on


STEP_NAMES = {
    "qa": "QA",
    "develop": "the developer",
    "review_tests": "the manager's review of proposed tests",
    "run_qa": "QA's test run",
    "verify": "the manager",
}
# Part of the fingerprint: progress saved by a loop with other steps cannot be continued.
_LOOP_VERSION = 3
_SAVED_FACTS = (
    "qa_file",
    "qa_tests",
    "try_failures",
    "try_changes",
    "verdicts",
    "node_hash",
    "proposals",
)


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
    # QA tests the developer proposed, with the manager's decision on each.
    proposals: list[dict[str, str]] = field(default_factory=list)
    verdicts: list[tuple[str, str]] = field(default_factory=list)  # per manager run
    lessons: list[dict[str, str]] = field(default_factory=list)  # memory decisions, for output
    node_hash: str = ""  # the node's code when the loop ended


def _blocking_failures(
    result: TestRunResult, already_failing: set[str], node_id: str
) -> dict[str, str]:
    """Failures this task must answer for: any on its own node, and any it newly caused."""
    own = {c.test_id for c in result.coverage_items if c.node_id == node_id}
    return {t: e for t, e in result.failures.items() if t in own or t not in already_failing}


SUITE_NAMES = {"developer": "Developer tests", "acceptance": "QA tests"}


@dataclass(frozen=True)
class _Checks:
    """What the engine itself found when it ran some of the tests."""

    suites: dict[str, TestReport]
    new_violations: int
    new_duplicates: int  # near-copies of existing code that this work added
    failures: dict[str, str]  # failing test or rule id -> what went wrong
    node_hash: str

    @property
    def ok(self) -> bool:
        return (
            all(r.passed for r in self.suites.values())
            and self.new_violations == 0
            and self.new_duplicates == 0
        )

    def describe(self) -> str:
        text = "\n".join(f"{SUITE_NAMES[s]}: {r.text}" for s, r in self.suites.items())
        if self.new_violations:
            text += f"\n{self.new_violations} new structure map violation(s)"
        if self.new_duplicates:
            text += f"\n{self.new_duplicates} new near-duplicate(s) of existing code (U-DRY)"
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
    already_failing = {
        suite: set(discover_and_run_tests(root, suites=(suite,)).failures) for suite in SUITE_NAMES
    }
    known_violations = violations_in(graph)

    def duplicates_in(code: CodeGraph) -> set[tuple[str, str]]:
        return {(p.src, p.dst) for p in check_near_duplicates(code)[0]}

    known_duplicates = duplicates_in(graph)
    agent_runs: list[AgentRunRecord] = []
    facts = LoopResult(run_id, thread_id, verdict="", clause_id="", reason="")

    def fingerprint() -> str:
        # Reviews and role notes in .review/ may change without making the saved work wrong.
        code = {p: t for p, t in workspace.original.items() if not p.startswith(".review/")}
        label = llm.model_label(DEFAULT_MODELS["qa"])
        parts = {
            "loop": _LOOP_VERSION,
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

    def run_checks(*suites: str) -> _Checks:
        found: dict[str, tuple[TestRunResult, dict[str, str]]] = {}
        for suite in suites:
            res = discover_and_run_tests(root, suites=(suite,))
            found[suite] = res, _blocking_failures(res, already_failing[suite], task.node_id)
        failures = {t: e for _, blocking in found.values() for t, e in blocking.items()}
        try:
            parsed = parse_repository(root, excluded_dirs=excluded_dirs)
            after = build_graph(parsed.nodes, parsed.edges)
            new = violations_in(after) - known_violations
            copies = duplicates_in(after) - known_duplicates
            node = after.nodes.get(task.node_id)
        except SyntaxError as exc:
            new, copies, node = set(), set(), None
            broken = {"(syntax)": f"{Path(exc.filename or '').name}: {exc.msg}"}
            failures |= broken
            for _, blocking in found.values():
                blocking.update(broken)
        rules = {clause: f"{src} -> {dst} is forbidden" for src, dst, clause in sorted(new)}
        rules |= {f"U-DRY {a}": f"{a} nearly copies {b}; reuse it" for a, b in sorted(copies)}
        return _Checks(
            suites={
                suite: TestReport(not blocking, describe_tests(res, root, blocking))
                for suite, (res, blocking) in found.items()
            },
            new_violations=len(new),
            new_duplicates=len(copies),
            failures={t: e.replace(str(root), ".") for t, e in failures.items()} | rules,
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
            proposals=facts.proposals,
            role_memory=dev_memory,
            progress=progress,
        )
        agent_runs.append(ar)
        checks = run_checks("developer")
        facts.try_failures.append(checks.failures)
        # The final diff hides mistakes that a later try undid, so keep each failed try.
        facts.try_changes.append("" if checks.ok else workspace.diff())
        report_checks("developer tests and structure", checks, attempt)
        return {
            **state,
            "dev_output": dev_out,
            "attempt": attempt,
            "checks_ok": checks.ok,
            "feedback": ""
            if checks.ok
            else f"Your last try failed the engine's checks: {checks.describe()}",
            "completed_steps": finished(state, "develop"),
            "saved": save(),
        }

    def report_checks(what: str, checks: _Checks, attempt: int) -> None:
        left = max_retries - attempt
        after = f"{left} left" if left else "no tries left, handing over to the manager"
        progress(f"  {what}: " + ("pass" if checks.ok else f"fail, {after}"))

    def finished(state: LoopState, step: str) -> list[str]:
        done = list(state.get("completed_steps", []))
        return done if step in done else [*done, step]

    def pending_proposals() -> list[dict[str, str]]:
        return [p for p in facts.proposals if p["status"] == "pending"]

    def describe_proposals(status: str = "") -> str:
        return "\n".join(
            f"- {', '.join(re.findall(r'^def (test_[^(]+)', p['code'], re.MULTILINE))}: "
            f"{p['status']}. {p['decision']}".rstrip()
            for p in facts.proposals
            if status in ("", p["status"])
        )

    def step_review_tests(state: LoopState) -> LoopState:
        progress("Manager: running and judging the QA tests the developer proposed")
        waiting = pending_proposals()
        results = [run_proposed_test(root, p["code"]) for p in waiting]
        decisions, ar = run_test_review(
            run_id=run_id,
            policy=policy,
            design=design,
            node_id=task.node_id,
            proposals=waiting,
            results=results,
            llm=llm,
        )
        agent_runs.append(ar)
        for proposal, (approved, reason) in zip(waiting, decisions, strict=True):
            proposal["status"] = "approved" if approved else "rejected"
            proposal["decision"] = reason
            if approved:
                proposal["file"] = save_approved_test(root, task.node_id, proposal["code"])
            progress(f"  {proposal['status']}: {reason}")
        done = finished(state, "review_tests")
        return {**state, "completed_steps": done, "saved": save()}

    def step_run_qa(state: LoopState) -> LoopState:
        progress("QA: running the acceptance tests")
        checks = run_checks("acceptance")
        report_checks("QA tests", checks, int(state.get("attempt", 0)))
        feedback = ""
        if not checks.ok:
            facts.try_failures[-1] = facts.try_failures[-1] | checks.failures
            facts.try_changes[-1] = workspace.diff()
            feedback = f"Your last try failed the engine's checks: {checks.describe()}"
            if rejected := describe_proposals("rejected"):
                feedback += f"\nTests you proposed that the manager rejected:\n{rejected}"
        return {
            **state,
            "checks_ok": checks.ok,
            "feedback": feedback,
            "completed_steps": finished(state, "run_qa"),
            "saved": save(),
        }

    def step_verify(state: LoopState) -> LoopState:
        progress("Manager: checking the developer's and QA's test results")
        checks = run_checks(*SUITE_NAMES)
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
            developer_tests=checks.suites["developer"],
            qa_tests=checks.suites["acceptance"],
            proposed_tests=describe_proposals(),
            changes=workspace.diff(),
            structure_violations=checks.new_violations,
            reuse_violations=checks.new_duplicates,
            tries=f"{state.get('attempt', 0)} of {max_retries}",
            llm=llm,
            role_memory=manager_memory,
        )
        agent_runs.append(ar)
        facts.verdicts.append((verdict.verdict, verdict.reason))
        facts.node_hash = checks.node_hash
        progress(f"  {verdict.verdict}: {verdict.reason}")
        done = finished(state, "verify")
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
        if state.get("checks_ok"):
            return "review_tests" if pending_proposals() else "run_qa"
        return "develop" if tries_left(state) else "verify"

    def route_after_run_qa(state: LoopState) -> str:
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
        sg.add_node("review_tests", step_review_tests)
        sg.add_node("run_qa", step_run_qa)
        sg.add_node("verify", step_verify)
        sg.add_node("human_gate", lambda s: s)
        sg.add_edge(START, "qa")
        sg.add_edge("qa", "develop")
        sg.add_conditional_edges(
            "develop",
            route_after_develop,
            {s: s for s in ("develop", "review_tests", "run_qa", "verify")},
        )
        sg.add_edge("review_tests", "run_qa")
        sg.add_conditional_edges(
            "run_qa", route_after_run_qa, {"develop": "develop", "verify": "verify"}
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
        steps = {
            "qa": step_qa,
            "develop": step_develop,
            "review_tests": step_review_tests,
            "run_qa": step_run_qa,
            "verify": step_verify,
        }
        routes: dict[str, Callable[[LoopState], str]] = {
            "qa": lambda _: "develop",
            "develop": route_after_develop,
            "review_tests": lambda _: "run_qa",
            "run_qa": route_after_run_qa,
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
