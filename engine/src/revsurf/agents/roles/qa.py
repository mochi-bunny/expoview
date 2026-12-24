"""Blind QA role: generates acceptance tests from ratified design alone (no source code)."""

from __future__ import annotations

from revsurf.agents.llm import LLMClient
from revsurf.agents.prompts.builder import DesignDoc, Policy, TaskSpec, qa_prompt
from revsurf.agents.tracing import AgentTraceBuilder
from revsurf.model.types import AgentRunRecord


def run_qa(
    run_id: str,
    design: DesignDoc,
    policy: Policy,
    task: TaskSpec,
    llm: LLMClient,
    role_memory: str = "",
) -> tuple[str, AgentRunRecord]:
    """Run the blind QA role (has zero access to source code)."""
    prompt = qa_prompt(design=design, policy=policy, task=task, role_memory=role_memory)
    tracer = AgentTraceBuilder(
        run_id=run_id,
        role="qa",
        model=prompt.model,
        prefix_hash=prompt.prefix_hash,
        task_node_id=task.node_id,
    )
    resp = llm.complete(prompt, max_tokens=600)
    tracer.record_llm(resp)
    return resp.text, tracer.build()
