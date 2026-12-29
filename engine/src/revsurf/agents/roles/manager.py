"""Manager verification role: re-runs tests itself and reads traces, never self-reports."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass

from revsurf.agents.llm import LLMClient
from revsurf.agents.prompts.builder import (
    DesignDoc,
    Policy,
    TaskSpec,
    manager_prompt,
    test_review_prompt,
)
from revsurf.agents.tracing import AgentTraceBuilder
from revsurf.model.types import AgentRunRecord

MAX_DIFF_CHARS = 20_000


@dataclass(frozen=True)
class TestReport:
    """One suite's result from the engine's own run."""

    passed: bool
    text: str


@dataclass(frozen=True)
class ManagerVerdict:
    verdict: str  # "pass" | "fail" | "amendment"
    clause_id: str
    reason: str


def read_json(text: str) -> object:
    """The JSON object in a reply, or None if there is no readable one."""
    try:
        return json.loads(text[text.find("{") : text.rfind("}") + 1])
    except json.JSONDecodeError:
        return None


def _parse_verdict(text: str) -> ManagerVerdict:
    """Read the manager's JSON answer. Anything unreadable fails, because nobody approved it."""
    payload = read_json(text)
    if isinstance(payload, dict) and payload.get("verdict") in ("pass", "fail", "amendment"):
        return ManagerVerdict(
            verdict=str(payload["verdict"]),
            clause_id=str(payload.get("clause_id") or "none"),
            reason=str(payload.get("reason") or "no reason given"),
        )
    return ManagerVerdict("fail", "none", "The manager's reply could not be read")


def run_test_review(
    run_id: str,
    policy: Policy,
    design: DesignDoc,
    node_id: str,
    proposals: Sequence[dict[str, str]],
    results: Sequence[str],
    llm: LLMClient,
) -> tuple[list[tuple[bool, str]], AgentRunRecord]:
    """Return (approved, reason) per proposed test. Anything not clearly approved is rejected."""
    tests = "\n\n".join(
        f"### Test {n}\n- The developer's reason: {p['reason']}\n- Engine run: {result}\n"
        f"```python\n{p['code'].strip()}\n```"
        for n, (p, result) in enumerate(zip(proposals, results, strict=True), 1)
    )
    prompt = test_review_prompt(policy, design, node_id, tests)
    tracer = AgentTraceBuilder(
        run_id=run_id,
        role=prompt.role,
        model=prompt.model,
        prefix_hash=prompt.prefix_hash,
        task_node_id=node_id,
    )
    for n, result in enumerate(results, 1):
        tracer.record_tool("run_tests", {"suite": f"proposed test {n}"}, result.splitlines()[0])
    resp = llm.complete(prompt, max_tokens=1000)
    tracer.record_llm(resp)

    payload = read_json(resp.text)
    items = payload.get("decisions") if isinstance(payload, dict) else None
    found = {i.get("test"): i for i in items or [] if isinstance(i, dict)}
    decisions = []
    for n in range(1, len(proposals) + 1):
        item = found.get(n, {})
        reason = " ".join(str(item.get("reason") or "no reason given").split())
        decisions.append((item.get("decision") == "approve", reason))
    return decisions, tracer.build()


def run_manager_verify(
    run_id: str,
    policy: Policy,
    design: DesignDoc,
    structure_map_text: str,
    utility_index_text: str,
    task: TaskSpec,
    developer_trace: AgentRunRecord,
    developer_tests: TestReport,
    qa_tests: TestReport,
    proposed_tests: str,
    changes: str,
    structure_violations: int,
    llm: LLMClient,
    role_memory: str = "",
    tries: str = "1 of 1",
    reuse_violations: int = 0,
) -> tuple[ManagerVerdict, AgentRunRecord]:
    """Verify work using trace facts, independent test results, and structure checks."""
    tests_passed = developer_tests.passed and qa_tests.passed
    test_report = f"Developer tests: {developer_tests.text}\nQA tests: {qa_tests.text}"
    trace_lines = [
        f"agent_run_id={developer_trace.agent_run_id} role={developer_trace.role}",
        f"developer_tests_passed={developer_tests.passed} qa_tests_passed={qa_tests.passed} "
        f"structure_violations={structure_violations} reuse_violations={reuse_violations}",
        f"developer_tries_used={tries}",
        "tool_calls (all tries):",
    ]
    for tc in developer_trace.tool_calls:
        trace_lines.append(f"  {tc.seq}. {tc.tool}({tc.args}) -> {tc.result_ref}")
    trace_lines += ["", "engine_test_run:", test_report, ""]
    trace_lines += ["proposed_qa_tests:", proposed_tests or "none", "", "actual_changes (diff):"]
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
    for suite, report in (("developer", developer_tests), ("qa", qa_tests)):
        tracer.record_tool("run_tests", {"suite": suite}, "pass" if report.passed else "fail")
    tracer.record_tool(
        "check_structure",
        {"violations": structure_violations},
        "pass" if structure_violations == 0 else "fail",
    )
    tracer.record_tool(
        "check_reuse",
        {"new_near_duplicates": reuse_violations},
        "pass" if reuse_violations == 0 else "fail",
    )

    resp = llm.complete(prompt, max_tokens=300)
    tracer.record_llm(resp)

    verdict = _parse_verdict(resp.text)
    checks_ok = tests_passed and structure_violations == 0 and reuse_violations == 0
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
    elif structure_violations:
        verdict = ManagerVerdict(
            verdict="fail",
            clause_id="S-LAYER",
            reason=f"{structure_violations} structure map violation(s) found",
        )
    else:
        verdict = ManagerVerdict(
            verdict="fail",
            clause_id="U-DRY",
            reason=f"{reuse_violations} near-duplicate(s) of existing code added; reuse instead",
        )
    return verdict, tracer.build()
