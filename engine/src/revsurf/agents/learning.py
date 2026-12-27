"""After a loop: collect evidence, ask each agent for lessons, have the manager review them."""

from __future__ import annotations

import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from revsurf.agents.llm import BuiltPrompt, LLMClient, LLMError
from revsurf.agents.loop import LoopResult
from revsurf.agents.memory import (
    Evidence,
    MemoryCandidate,
    RoleMemory,
    check_candidate,
    enforce_cap,
    merge_entries,
)
from revsurf.agents.prompts.builder import (
    DesignDoc,
    Policy,
    qa_memory_prompt,
    work_memory_prompt,
)
from revsurf.agents.roles.memory import run_memory_proposal, run_memory_review
from revsurf.model.types import AgentRunRecord

MEMORY_ROLES = ("qa", "developer", "manager")
_REFUSED = re.compile(r"[A-Z]+-[A-Z-]+")
_MAX_DIFF_CHARS = 20_000


@dataclass(frozen=True)
class LessonDecision:
    role: str
    title: str
    decision: str  # "saved" | "rejected" | "needs_human"
    reason: str


@dataclass
class LearningResult:
    memories: dict[str, RoleMemory]
    decisions: list[LessonDecision] = field(default_factory=list)
    agent_runs: list[AgentRunRecord] = field(default_factory=list)


def work_evidence(result: LoopResult) -> list[Evidence]:
    """What went wrong or was approved, taken from tool logs, engine checks and verdicts."""
    found: dict[str, Evidence] = {}

    def add(ref: str, detail: str) -> None:
        found.setdefault(ref, Evidence(ref, "assumption_wrong", detail))

    # Engine checks come first: they carry the error message, which the tool log does not.
    for n, failures in enumerate(result.try_failures, 1):
        for ref, error in failures.items():
            add(ref, f"failed the engine's check after try {n}: {error}")
    tries = [r for r in result.agent_runs if r.role == "developer"]
    for n, run in enumerate(tries, 1):
        edited = False
        for call in run.tool_calls:
            if call.tool in ("edit_file", "write_file") and call.result_ref == "ok":
                edited = True
            elif call.tool == "run_tests" and edited and ": " in call.result_ref:
                # Tests that failed before any edit show the original bug, not a wrong assumption.
                for test in call.result_ref.split(": ", 1)[1].split(", "):
                    add(test, f"still failed after an edit in try {n}")
            elif refused := _REFUSED.match(call.result_ref):
                add(refused[0], f"{call.tool} was refused in try {n}: {call.result_ref}")
    managers = [r for r in result.agent_runs if r.role == "manager"]
    for run, (verdict, reason) in zip(managers, result.verdicts, strict=False):
        if verdict == "pass":
            found[run.agent_run_id] = Evidence(run.agent_run_id, "approved", reason)
        else:
            add(run.agent_run_id, f"the manager's verdict was {verdict}: {reason}")
    return list(found.values())


def qa_evidence(result: LoopResult) -> list[Evidence]:
    """Only QA's own tests, and only once they passed. Failures would describe the code."""
    if result.verdict != "pass":
        return []
    stem = result.qa_file.rsplit("/", 1)[-1].removesuffix(".py")
    names = re.findall(r"^\s*def (test_\w+)", result.qa_tests, re.MULTILINE)
    return [Evidence(f"{stem}::{n}", "approved", "passed on the approved work") for n in names]


def _work_record(result: LoopResult) -> str:
    lines = []
    tries = [r for r in result.agent_runs if r.role == "developer"]
    for n, run in enumerate(tries, 1):
        lines.append(f"### Developer try {n}")
        lines += [f"- {c.tool} {c.args.get('path', '')} -> {c.result_ref}" for c in run.tool_calls]
        if n <= len(result.try_changes) and result.try_changes[n - 1]:
            diff = result.try_changes[n - 1][:_MAX_DIFF_CHARS]
            lines.append(f"Changes when try {n} failed the checks:\n{diff}")
    lines += [f"### Manager\n- {v}: {reason}" for v, reason in result.verdicts]
    lines.append(f"### Final diff\n{result.changes[:_MAX_DIFF_CHARS] or 'no file was changed'}")
    return "\n".join(lines)


def learn_from_loop(
    *,
    result: LoopResult,
    memories: dict[str, RoleMemory],
    design: DesignDoc,
    policy: Policy,
    node_id: str,
    llm: LLMClient,
    progress: Callable[[str], None] = lambda _: None,
) -> LearningResult:
    """Update the memories from one finished loop. A failure here never affects the loop's work."""
    out = LearningResult(memories=dict(memories))
    work = work_evidence(result)
    evidence = {"qa": qa_evidence(result), "developer": work, "manager": work}
    record = _work_record(result)
    prompts: dict[str, BuiltPrompt] = {}
    for role in MEMORY_ROLES:
        if not evidence[role]:
            continue
        known = memories[role].for_prompt()
        listed = "\n".join(f"- `{e.ref}` ({e.kind}): {e.detail}" for e in evidence[role])
        prompts[role] = (
            qa_memory_prompt(design, result.qa_tests, listed, node_id, known)
            if role == "qa"
            else work_memory_prompt(role, design, record, listed, node_id, known)
        )
    if not prompts:
        return out
    progress("Memory: asking each agent what it learned")

    def propose(role: str) -> tuple[list[MemoryCandidate], AgentRunRecord] | LLMError:
        try:
            return run_memory_proposal(role, prompts[role], result.run_id, node_id, llm)
        except LLMError as exc:
            return exc

    def decide(c: MemoryCandidate, decision: str, reason: str) -> None:
        out.decisions.append(LessonDecision(c.role, c.title, decision, reason))
        progress(f"  {c.role}: {decision.replace('_', ' ')} “{c.title}” ({reason})")

    candidates: list[MemoryCandidate] = []
    source_run: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=len(prompts)) as pool:
        for role, answer in zip(prompts, pool.map(propose, prompts), strict=True):
            if isinstance(answer, LLMError):
                progress(f"  {role}: skipped, {answer}")
                continue
            proposed, run = answer
            out.agent_runs.append(run)
            source_run[role] = run.agent_run_id
            if not proposed:
                progress(f"  {role}: nothing new")
            for c in proposed:
                if problem := check_candidate(c, evidence[role]):
                    decide(c, "rejected", problem)
                else:
                    candidates.append(c)
    if not candidates:
        return out
    try:
        verdicts, run = run_memory_review(
            candidates, evidence, policy, design, result.run_id, node_id, llm
        )
    except LLMError as exc:
        progress(f"  nothing saved, the manager could not review the lessons: {exc}")
        return out
    out.agent_runs.append(run)

    accepted: dict[str, list[MemoryCandidate]] = {}
    for c, (decision, reason) in zip(candidates, verdicts, strict=True):
        if decision == "accept":
            accepted.setdefault(c.role, []).append(c)
        names = {"accept": "saved", "amendment": "needs_human", "reject": "rejected"}
        decide(c, names[decision], reason)
    anchors = (f"{node_id}@{result.node_hash}",) if result.node_hash else ()
    for role, lessons in accepted.items():
        merged = merge_entries(
            out.memories[role], lessons, evidence[role], source_run[role], result.run_id, anchors
        )
        out.memories[role] = enforce_cap(merged, result.run_id)
    return out
