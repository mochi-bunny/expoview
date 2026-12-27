"""Blind summary role: describes what code does from the source alone."""

from __future__ import annotations

from collections.abc import Sequence

from revsurf.agents.llm import LLMClient
from revsurf.agents.prompts.builder import blind_container_prompt, blind_summary_prompt
from revsurf.agents.tracing import AgentTraceBuilder
from revsurf.model.types import AgentRunRecord, Node, SummaryRecord


def run_blind_summary(
    run_id: str,
    node: Node,
    llm: LLMClient,
    style_memory: str = "",
    prompt_version: str = "is-v4",
    files: Sequence[tuple[str, str]] = (),
) -> tuple[SummaryRecord, AgentRunRecord]:
    """Generate a blind IS summary from source code alone and record its trace.

    Functions are summarized from node.source. Classes, modules and packages pass the
    (path, source) pairs they cover in `files`. Takes no design text: the caller compares the
    finished summary with the design.
    """
    if files:
        is_package = node.kind == "module" and (
            node.path.endswith("__init__.py") or not node.path.endswith(".py")
        )
        prompt = blind_container_prompt(
            kind="package" if is_package else node.kind,
            name=node.node_id,
            files=files,
            style_memory=style_memory,
        )
    else:
        prompt = blind_summary_prompt(node_source=node.source, style_memory=style_memory)
    tracer = AgentTraceBuilder(
        run_id=run_id,
        role="blind_summary",
        model=prompt.model,
        prefix_hash=prompt.prefix_hash,
        task_node_id=node.node_id,
    )
    resp = llm.complete(prompt, max_tokens=1000 if files else 500)
    tracer.record_llm(resp)
    summary = SummaryRecord(
        node_id=node.node_id,
        content_hash=node.content_hash,
        kind="is",
        text=resp.text,
        model=resp.model,
        prompt_version=prompt_version,
    )
    return summary, tracer.build()
