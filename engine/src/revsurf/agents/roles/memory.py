"""Role memory steps: each agent proposes lessons, and the manager reviews them."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from revsurf.agents.llm import BuiltPrompt, LLMClient, LLMError
from revsurf.agents.memory import Evidence, MemoryCandidate
from revsurf.agents.prompts.builder import DesignDoc, Policy, memory_review_prompt
from revsurf.agents.tracing import AgentTraceBuilder
from revsurf.config import ROLE_MEMORY_MAX_PROPOSALS_PER_TASK
from revsurf.model.types import AgentRunRecord

# Leaves room for thinking, which counts toward the limit on direct API calls.
_MAX_TOKENS = 3000


def _ask(
    prompt: BuiltPrompt, key: str, run_id: str, node_id: str, llm: LLMClient
) -> tuple[list[dict[str, Any]], AgentRunRecord]:
    tracer = AgentTraceBuilder(
        run_id=run_id,
        role=prompt.role,
        model=prompt.model,
        prefix_hash=prompt.prefix_hash,
        task_node_id=node_id,
    )
    resp = llm.complete(prompt, max_tokens=_MAX_TOKENS)
    tracer.record_llm(resp)
    try:
        items = json.loads(resp.text[resp.text.find("{") : resp.text.rfind("}") + 1])[key]
    except (ValueError, KeyError, TypeError) as exc:
        raise LLMError(f"{prompt.role} gave no readable answer") from exc
    if not isinstance(items, list):
        raise LLMError(f"{prompt.role} gave no readable answer")
    return [i for i in items if isinstance(i, dict)], tracer.build()


def _line(value: object) -> str:
    """One line of text, so a lesson cannot add headings or fields to the file."""
    return " ".join(str(value or "").split())


def run_memory_proposal(
    role: str, prompt: BuiltPrompt, run_id: str, node_id: str, llm: LLMClient
) -> tuple[list[MemoryCandidate], AgentRunRecord]:
    items, record = _ask(prompt, "lessons", run_id, node_id, llm)
    return [
        MemoryCandidate(
            role=role,
            title=_line(i.get("title")),
            pattern=_line(i.get("pattern")),
            applies_to=_line(i.get("applies_to")),
            evidence_ref=_line(i.get("evidence")),
        )
        for i in items[:ROLE_MEMORY_MAX_PROPOSALS_PER_TASK]
    ], record


def run_memory_review(
    candidates: Sequence[MemoryCandidate],
    evidence: dict[str, list[Evidence]],
    policy: Policy,
    design: DesignDoc,
    run_id: str,
    node_id: str,
    llm: LLMClient,
) -> tuple[list[tuple[str, str]], AgentRunRecord]:
    """Return one (decision, reason) per candidate. Anything not clearly accepted is rejected."""
    described = []
    for n, c in enumerate(candidates, 1):
        proof = next(e for e in evidence[c.role] if e.ref == c.evidence_ref)
        described.append(
            f"### Lesson {n}, for the {c.role} agent\n- Title: {c.title}\n- Pattern: {c.pattern}\n"
            f"- Applies to: {c.applies_to}\n- Evidence: {proof.ref} ({proof.kind}): {proof.detail}"
        )
    prompt = memory_review_prompt(policy, design, "\n\n".join(described))
    items, record = _ask(prompt, "decisions", run_id, node_id, llm)
    found = {i.get("lesson"): i for i in items}
    out = []
    for n in range(1, len(candidates) + 1):
        item = found.get(n, {})
        decision = item.get("decision")
        if decision not in ("accept", "amendment"):
            decision = "reject"
        out.append((str(decision), _line(item.get("reason")) or "no reason given"))
    return out, record
