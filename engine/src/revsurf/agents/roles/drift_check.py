"""Drift check role: compares a finished blind summary with the ratified design."""

from __future__ import annotations

import json
from dataclasses import dataclass

from revsurf.agents.llm import LLMClient, LLMError
from revsurf.agents.prompts.builder import drift_check_prompt
from revsurf.agents.tracing import AgentTraceBuilder
from revsurf.model.types import AgentRunRecord

_VERDICTS = ("match", "differs", "unclear")
_ATTEMPTS = 2


@dataclass(frozen=True)
class DriftVerdict:
    diverges: bool
    detail: str  # one "Design: ... → Code: ..." entry per difference, joined with "; "


def parse_verdict(text: str) -> DriftVerdict:
    """Read the model's JSON answer. Raises ValueError unless every check is well formed."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON object in the answer")
    payload = json.loads(text[start : end + 1])
    checks = payload.get("checks") if isinstance(payload, dict) else None
    if not isinstance(checks, list) or not checks:
        raise ValueError("no checks in the answer")
    differences: list[str] = []
    for check in checks:
        if not isinstance(check, dict) or check.get("verdict") not in _VERDICTS:
            raise ValueError("a check has no valid verdict")
        if check["verdict"] == "differs":
            # "; " separates differences, so it cannot also appear inside one.
            design, code = (
                " ".join(str(check.get(key, "")).split()).replace(";", ",").rstrip(".")
                for key in ("design", "code")
            )
            differences.append(f"Design: {design} → Code: {code}")
    return DriftVerdict(bool(differences), "; ".join(differences))


def run_drift_check(
    run_id: str,
    node_id: str,
    is_text: str,
    ought_text: str,
    llm: LLMClient,
) -> tuple[DriftVerdict, AgentRunRecord]:
    """Compare the two texts. An unreadable answer is an error, never a match."""
    prompt = drift_check_prompt(is_text=is_text, ought_text=ought_text)
    tracer = AgentTraceBuilder(
        run_id=run_id,
        role="drift_check",
        model=prompt.model,
        prefix_hash=prompt.prefix_hash,
        task_node_id=node_id,
    )
    problem = ""
    for _ in range(_ATTEMPTS):
        resp = llm.complete(prompt, max_tokens=1500)
        tracer.record_llm(resp)
        try:
            return parse_verdict(resp.text), tracer.build()
        except ValueError as exc:  # includes json.JSONDecodeError
            problem = str(exc)
    raise LLMError(f"Drift check for {node_id} gave no readable answer: {problem}")
