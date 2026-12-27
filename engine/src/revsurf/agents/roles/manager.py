"""Manager verification role: re-runs tests itself and reads traces, never self-reports."""

from __future__ import annotations

import json
from dataclasses import dataclass

from revsurf.agents.llm import LLMClient
from revsurf.agents.prompts.builder import DesignDoc, Policy, TaskSpec, manager_prompt
from revsurf.agents.tracing import AgentTraceBuilder
from revsurf.model.types import AgentRunRecord

MAX_DIFF_CHARS = 20_000


@dataclass(frozen=True)
class ManagerVerdict:
    verdict: str  # "pass" | "fail" | "amendment"
    clause_id: str
    reason: str


def _parse_verdict(text: str) -> ManagerVerdict:
    """Read the manager's JSON answer. Anything unreadable fails, because nobody approved it."""
    try:
        payload = json.loads(text[text.find("{") : text.rfind("}") + 1])
    except json.JSONDecodeError:
        payload = None
    if isinstance(payload, dict) and payload.get("verdict") in ("pass", "fail", "amendment"):
        return ManagerVerdict(
            verdict=str(payload["verdict"]),
            clause_id=str(payload.get("clause_id") or "none"),
            reason=str(payload.get("reason") or "no reason given"),
        )
    return ManagerVerdict("fail", "none", "The manager's reply could not be read")


def run_manager_verify(
    run_id: str,
    policy: Policy,
    design: DesignDoc,
    structure_map_text: str,
    utility_index_text: str,
    task: TaskSpec,
    developer_trace: AgentRunRecord,
    tests_passed: bool,
    test_report: str,
    changes: str,
    structure_violations: int,
    llm: LLMClient,
    role_memory: str = "",
    tries: str = "1 of 1",
) -> tuple[ManagerVerdict, AgentRunRecord]:
    """Verify work using trace facts, independent test results, and structure checks."""
    trace_lines = [
        f"agent_run_id={developer_trace.agent_run_id} role={developer_trace.role}",
        f"tests_passed={tests_passed} structure_violations={structure_violations}",
        f"developer_tries_used={tries}",
        "tool_calls (all tries):",
    ]
    for tc in developer_trace.tool_calls:
        trace_lines.append(f"  {tc.seq}. {tc.tool}({tc.args}) -> {tc.result_ref}")
    trace_lines += ["", "engine_test_run:", test_report, "", "actual_changes (diff):"]
    trace_lines.append(changes[:MAX_DIFF_CHARS] or "none: no file was changed")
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

    verdict = _parse_verdict(resp.text)
    checks_ok = tests_passed and structure_violations == 0
    if checks_ok or verdict.verdict == "amendment":
        pass  # the manager decides, and may send an unclear design to a human
    elif not tests_passed:
        verdict = ManagerVerdict(
            verdict="fail",
            clause_id="P-TESTS",
            reason=f"{verdict.reason} Engine test run: {test_report}"
            if verdict.verdict == "fail"
            else f"Engine test run failed. {test_report}",
        )
    else:
        verdict = ManagerVerdict(
            verdict="fail",
            clause_id="S-LAYER",
            reason=f"{structure_violations} structure map violation(s) found",
        )
    return verdict, tracer.build()
