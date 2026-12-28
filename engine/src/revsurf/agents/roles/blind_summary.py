"""Blind summary role: describes what code does from the source alone."""

from __future__ import annotations

from collections.abc import Sequence

from revsurf.agents.llm import LLMClient, LLMError
from revsurf.agents.prompts.builder import blind_container_prompt, blind_summary_prompt
from revsurf.agents.tracing import AgentTraceBuilder
from revsurf.model.types import AgentRunRecord, Node, SummaryRecord

_ATTEMPTS = 3


def layout_problem(text: str, outline: bool) -> str:
    """Say what is wrong with a reply's layout, or return an empty string.

    `outline` is true for classes, modules and packages, whose replies list DEFINE blocks.

    Models sometimes copy the prompt's instructions into the reply, or add remarks before
    the outline. Neither describes the code, so the reply must not be saved.
    """
    lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
    if not lines:
        return "it was empty"
    if lines[0].lower().lstrip("<").startswith("one sentence") or "at most 25 words" in text:
        return "it repeated the instructions"
    parts = [i for i, line in enumerate(lines) if line.startswith("DEFINE ")]
    if outline and parts and parts[0] != 1:
        return "it did not start with one sentence followed by the outline"
    return ""


def run_blind_summary(
    run_id: str,
    node: Node,
    llm: LLMClient,
    style_memory: str = "",
    prompt_version: str = "is-v6",
    files: Sequence[tuple[str, str]] = (),
) -> tuple[SummaryRecord, AgentRunRecord]:
    """Generate a blind IS summary from source code alone and record its trace.

    Functions are summarized from node.source. Classes, modules and packages pass the
    (path, source) pairs they cover in `files`. Takes no design text: the caller compares the
    finished summary with the design.
    """
    if files:
        is_package = node.kind == "module" and (
            node.is_folder or node.path.endswith("__init__.py")
        )
        prompt = blind_container_prompt(
            kind="package" if is_package else node.kind,
            name=node.node_id,
            files=files,
            style_memory=style_memory,
        )
    else:
        prompt = blind_summary_prompt(
            node_source=node.facts.code if node.facts else node.source,
            style_memory=style_memory,
            lang=node.lang,
        )
    tracer = AgentTraceBuilder(
        run_id=run_id,
        role="blind_summary",
        model=prompt.model,
        prefix_hash=prompt.prefix_hash,
        task_node_id=node.node_id,
    )
    for _ in range(_ATTEMPTS):
        resp = llm.complete(prompt, max_tokens=1000 if files else 500)
        tracer.record_llm(resp)
        problem = layout_problem(resp.text, outline=bool(files))
        if not problem:
            break
    else:
        raise LLMError(f"No usable summary for {node.node_id}: {problem}. Run analyse again.")
    summary = SummaryRecord(
        node_id=node.node_id,
        content_hash=node.content_hash,
        kind="is",
        text=resp.text,
        model=resp.model,
        prompt_version=prompt_version,
    )
    return summary, tracer.build()
