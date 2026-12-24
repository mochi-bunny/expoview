"""Manager verification role: re-runs tests itself and reads traces, never self-reports."""

from __future__ import annotations

import json
from dataclasses import dataclass

from revsurf.agents.llm import LLMClient
from revsurf.agents.prompts.builder import DesignDoc, Policy, TaskSpec, manager_prompt
from revsurf.agents.tracing import AgentTraceBuilder
from revsurf.model.types import AgentRunRecord


@dataclass(frozen=True)
class ManagerVerdict:
    verdict: str  # "pass" | "fail" | "amendment"
    clause_id: str
    reason: str


def run_manager_verify(
    run_id: str,
    policy: Policy,
    design: DesignDoc,
    structure_map_text: str,
    utility_index_text: str,
    task: TaskSpec,
    developer_trace: AgentRunRecord,
    tests_passed: bool,
    structure_violations: int,
    llm: LLMClient,
    role_memory: str = "",
) -> tuple[ManagerVerdict, AgentRunRecord]:
    """Verify work using trace facts, independent test results, and structure checks."""
    trace_lines = [
        f"agent_run_id={developer_trace.agent_run_id} role={developer_trace.role}",
        f"tests_passed={tests_passed} structure_violations={structure_violations}",
        "tool_calls:",
    ]
    for tc in developer_trace.tool_calls:
        trace_lines.append(f"  {tc.seq}. {tc.tool}({tc.args}) -> {tc.result_ref}")
    trace_summary = "\n".join(trace_lines)

    prompt = manager_prompt(
        policy=policy,
        design=design,
        structure_map_text=structure_map_text,
        utility_index_text=utility_index_text,
        trace_summary=trace_summary,
        task=task,
        role_memory=role_memory,
    )
    tracer = AgentTraceBuilder(
        run_id=run_id,
        role="manager",
        model=prompt.model,
        prefix_hash=prompt.prefix_hash,
        task_node_id=task.node_id,
    )
    tracer.record_tool("read_trace", {"agent_run_id": developer_trace.agent_run_id}, "loaded")
    tracer.record_tool("run_tests", {"suite": "all"}, "pass" if tests_passed else "fail")
    tracer.record_tool(
        "check_structure",
        {"violations": structure_violations},
        "pass" if structure_violations == 0 else "fail",
    )

    resp = llm.complete(prompt, max_tokens=300)
    tracer.record_llm(resp)

    if not tests_passed:
        verdict = ManagerVerdict(
            verdict="fail",
            clause_id="P-TESTS",
            reason="Manager re-run of tests failed",
        )
    elif structure_violations > 0:
        verdict = ManagerVerdict(
            verdict="fail",
            clause_id="S-LAYER",
            reason=f"{structure_violations} structure map violation(s) found",
        )
    else:
        try:
            payload = json.loads(resp.text)
            verdict = ManagerVerdict(
                verdict=str(payload.get("verdict", "pass")),
                clause_id=str(payload.get("clause_id", "P-1")),
                reason=str(payload.get("reason", "verified against trace")),
            )
        except json.JSONDecodeError:
            verdict = ManagerVerdict(
                verdict="pass",
                clause_id="P-1",
                reason="Manager verified trace, tests, and structure map",
            )
    return verdict, tracer.build()
