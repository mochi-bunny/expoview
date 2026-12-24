"""Blind summary role and deterministic divergence check against ratified OUGHT text."""

from __future__ import annotations

import re

from revsurf.agents.llm import LLMClient
from revsurf.agents.prompts.builder import blind_summary_prompt
from revsurf.agents.tracing import AgentTraceBuilder
from revsurf.model.types import AgentRunRecord, Node, SummaryRecord

_NUM_RE = re.compile(r"\b(\d+)\s*(?:x|×|times|attempts?|s|sec|seconds?)?\b", re.IGNORECASE)
_STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "if", "in",
    "into", "is", "it", "of", "on", "or", "that", "the", "this", "to", "up", "with",
}


def detect_divergence(is_text: str, ought_text: str) -> tuple[bool, str]:
    """Compare blind IS summary against ratified OUGHT text for concrete drift signals."""
    is_low = is_text.lower()
    ought_low = ought_text.lower()

    reasons: list[str] = []

    # 1. Error-handling polarity mismatch (re-raises vs swallows/returns None).
    if ("re-raise" in ought_low or "reraise" in ought_low or "raise" in ought_low) and (
        "swallow" in is_low or "returns none" in is_low or "returning none" in is_low
    ):
        reasons.append("error handling differs (IS swallows/returns None, OUGHT re-raises)")

    # 2. Backoff strategy mismatch (exponential vs fixed).
    if "exponential" in ought_low and "fixed" in is_low:
        reasons.append("backoff strategy differs (IS fixed delay, OUGHT exponential)")

    # 3. Retry count / explicit numeric contract mismatch.
    is_nums = [int(m.group(1)) for m in _NUM_RE.finditer(is_low)]
    ought_nums = [int(m.group(1)) for m in _NUM_RE.finditer(ought_low)]
    if "retr" in ought_low and "retr" in is_low and is_nums and ought_nums:
        if is_nums[0] != ought_nums[0]:
            reasons.append(f"retry count differs (IS {is_nums[0]}×, OUGHT {ought_nums[0]}×)")

    if reasons:
        return True, "; ".join(reasons)

    # 4. Very low content-word overlap fallback (only when both descriptions are substantive).
    is_words = {w for w in re.findall(r"[a-z]{3,}", is_low) if w not in _STOP_WORDS}
    ought_words = {w for w in re.findall(r"[a-z]{3,}", ought_low) if w not in _STOP_WORDS}
    if len(ought_words) >= 5 and len(is_words) >= 5:
        overlap = len(is_words & ought_words) / len(ought_words)
        if overlap < 0.25:
            return True, f"low semantic overlap with ratified design ({overlap:.0%})"

    return False, ""


def run_blind_summary(
    run_id: str,
    node: Node,
    llm: LLMClient,
    style_memory: str = "",
    ought_text: str | None = None,
    prompt_version: str = "is-v1",
) -> tuple[SummaryRecord, AgentRunRecord]:
    """Generate a blind IS summary from node.source alone and record its trace."""
    prompt = blind_summary_prompt(node_source=node.source, style_memory=style_memory)
    tracer = AgentTraceBuilder(
        run_id=run_id,
        role="blind_summary",
        model=prompt.model,
        prefix_hash=prompt.prefix_hash,
        task_node_id=node.node_id,
    )
    resp = llm.complete(prompt, max_tokens=200)
    tracer.record_llm(resp)

    diverges: bool | None = None
    detail = ""
    if ought_text:
        diverges, detail = detect_divergence(resp.text, ought_text)

    summary = SummaryRecord(
        node_id=node.node_id,
        content_hash=node.content_hash,
        kind="is",
        text=resp.text,
        model=resp.model,
        prompt_version=prompt_version,
        diverges=diverges,
        divergence_detail=detail,
    )
    return summary, tracer.build()
