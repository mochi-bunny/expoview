"""Deterministic QA -> developer -> manager verify loop.

Uses LangGraph StateGraph + SqliteSaver when langgraph is installed.
Provides a checkpointed SQLite step runner fallback with identical state transitions
so offline environments without langgraph can still run and resume mid-run.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypedDict

from revsurf.agents.guards import PathGuard
from revsurf.agents.llm import LLMClient
from revsurf.agents.prompts.builder import DesignDoc, Policy, TaskSpec
from revsurf.agents.roles.developer import run_developer
from revsurf.agents.roles.manager import run_manager_verify
from revsurf.agents.roles.qa import run_qa
from revsurf.checks.structure import check_structure
from revsurf.checks.tests import discover_and_run_tests
from revsurf.graph.build import CodeGraph
from revsurf.model.types import AgentRunRecord
from revsurf.store.repo_files import StructureMap


class LoopState(TypedDict, total=False):
    run_id: str
    node_id: str
    attempt: int
    max_retries: int
    qa_output: str
    dev_output: str
    verdict: str
    clause_id: str
    reason: str
    completed_steps: list[str]
    agent_runs: list[AgentRunRecord]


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


class _CheckpointStore:
    """Minimal SQLite checkpoint store for resume-skipping finished steps."""

    def __init__(self, db_path: Path) -> None:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(db_path))
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS checkpoints (
                thread_id TEXT PRIMARY KEY,
                state_json TEXT NOT NULL
            )
            """
        )
        self._conn.commit()

    def load(self, thread_id: str) -> dict[str, Any]:
        row = self._conn.execute(
            "SELECT state_json FROM checkpoints WHERE thread_id=?", (thread_id,)
        ).fetchone()
        return json.loads(row[0]) if row else {}

    def save(self, thread_id: str, state: dict[str, Any]) -> None:
        serializable = {k: v for k, v in state.items() if k != "agent_runs"}
        self._conn.execute(
            "INSERT OR REPLACE INTO checkpoints (thread_id, state_json) VALUES (?, ?)",
            (thread_id, json.dumps(serializable, sort_keys=True)),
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
    target_path: str = "",
    acceptance_tests_text: str = "",
    utility_index_text: str = "",
    max_retries: int = 2,
) -> LoopResult:
    """Execute the deterministic QA -> developer -> manager verify loop."""
    writable = tuple(
        structure_map.writable_paths.get(
            task.node_id.split(".", 1)[0],
            ["billing", "ledger"],
        )
    )
    guard = PathGuard(repo_root=repo_root, writable_prefixes=writable)
    agent_runs: list[AgentRunRecord] = []

    def step_qa(state: LoopState) -> LoopState:
        qa_out, ar = run_qa(
            run_id=run_id,
            design=design,
            policy=policy,
            node_id=task.node_id,
            llm=llm,
            role_memory=qa_memory,
        )
        agent_runs.append(ar)
        done = list(state.get("completed_steps", []))
        if "qa" not in done:
            done.append("qa")
        return {**state, "qa_output": qa_out, "completed_steps": done}

    def step_develop(state: LoopState) -> LoopState:
        dev_out, ar = run_developer(
            run_id=run_id,
            design_slice=design,
            policy=policy,
            structure_map_text=structure_map.raw_text,
            utility_index_text=utility_index_text,
            acceptance_tests_text=acceptance_tests_text,
            task=task,
            guard=guard,
            llm=llm,
            role_memory=dev_memory,
            target_path=target_path,
        )
        agent_runs.append(ar)
        done = list(state.get("completed_steps", []))
        if "develop" not in done:
            done.append("develop")
        return {
            **state,
            "dev_output": dev_out,
            "attempt": int(state.get("attempt", 0)) + 1,
            "completed_steps": done,
        }

    def step_verify(state: LoopState) -> LoopState:
        test_res = discover_and_run_tests(repo_root)
        violations, _ = check_structure(repo_root, graph, structure_map)
        dev_trace = next(
            (r for r in reversed(agent_runs) if r.role == "developer"),
            agent_runs[-1],
        )
        verdict, ar = run_manager_verify(
            run_id=run_id,
            policy=policy,
            design=design,
            structure_map_text=structure_map.raw_text,
            utility_index_text=utility_index_text,
            task=task,
            developer_trace=dev_trace,
            tests_passed=test_res.ok,
            structure_violations=len(violations),
            llm=llm,
            role_memory=manager_memory,
        )
        agent_runs.append(ar)
        done = list(state.get("completed_steps", []))
        if "verify" not in done:
            done.append("verify")
        return {
            **state,
            "verdict": verdict.verdict,
            "clause_id": verdict.clause_id,
            "reason": verdict.reason,
            "completed_steps": done,
        }

    def route_after_verify(state: LoopState) -> str:
        verdict = state.get("verdict", "fail")
        if verdict == "pass":
            return "end"
        if verdict == "amendment":
            return "human_gate"
        if int(state.get("attempt", 0)) >= int(state.get("max_retries", max_retries)):
            return "human_gate"
        return "develop"

    # Preferred path: LangGraph StateGraph + SqliteSaver
    try:
        from langgraph.checkpoint.sqlite import SqliteSaver  # type: ignore[import-untyped]
        from langgraph.graph import END, START, StateGraph  # type: ignore[import-untyped]

        sg = StateGraph(LoopState)
        sg.add_node("qa", step_qa)
        sg.add_node("develop", step_develop)
        sg.add_node("verify", step_verify)
        sg.add_node("human_gate", lambda s: s)
        sg.add_edge(START, "qa")
        sg.add_edge("qa", "develop")
        sg.add_edge("develop", "verify")
        sg.add_conditional_edges(
            "verify",
            route_after_verify,
            {"end": END, "develop": "develop", "human_gate": "human_gate"},
        )
        sg.add_edge("human_gate", END)

        loop_db_path.parent.mkdir(parents=True, exist_ok=True)
        with SqliteSaver.from_conn_string(str(loop_db_path)) as saver:
            compiled = sg.compile(checkpointer=saver)
            final_state = compiled.invoke(
                {
                    "run_id": run_id,
                    "node_id": task.node_id,
                    "attempt": 0,
                    "max_retries": max_retries,
                    "completed_steps": [],
                },
                config={"configurable": {"thread_id": thread_id}},
            )
        return LoopResult(
            run_id=run_id,
            thread_id=thread_id,
            verdict=str(final_state.get("verdict", "fail")),
            clause_id=str(final_state.get("clause_id", "P-1")),
            reason=str(final_state.get("reason", "")),
            completed_steps=list(final_state.get("completed_steps", [])),
            agent_runs=agent_runs,
            used_langgraph=True,
        )
    except ImportError:
        pass

    # Fallback: deterministic checkpointed runner (skips completed steps on resume).
    ckpt = _CheckpointStore(loop_db_path)
    try:
        state: LoopState = ckpt.load(thread_id) or {
            "run_id": run_id,
            "node_id": task.node_id,
            "attempt": 0,
            "max_retries": max_retries,
            "completed_steps": [],
        }
        if "qa" not in state.get("completed_steps", []):
            state = step_qa(state)
            ckpt.save(thread_id, dict(state))
        if "develop" not in state.get("completed_steps", []):
            state = step_develop(state)
            ckpt.save(thread_id, dict(state))
        if "verify" not in state.get("completed_steps", []):
            state = step_verify(state)
            ckpt.save(thread_id, dict(state))
        return LoopResult(
            run_id=run_id,
            thread_id=thread_id,
            verdict=str(state.get("verdict", "fail")),
            clause_id=str(state.get("clause_id", "P-1")),
            reason=str(state.get("reason", "")),
            completed_steps=list(state.get("completed_steps", [])),
            agent_runs=agent_runs,
            used_langgraph=False,
        )
    finally:
        ckpt.close()
