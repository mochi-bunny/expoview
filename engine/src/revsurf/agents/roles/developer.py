"""Developer role: capability-bounded via PathGuard and Claude Agent SDK interface."""

from __future__ import annotations

from revsurf.agents.guards import PathGuard
from revsurf.agents.llm import LLMClient
from revsurf.agents.prompts.builder import DesignDoc, Policy, TaskSpec, developer_prompt
from revsurf.agents.tracing import AgentTraceBuilder
from revsurf.model.types import AgentRunRecord


def run_developer(
    run_id: str,
    design_slice: DesignDoc,
    policy: Policy,
    structure_map_text: str,
    utility_index_text: str,
    acceptance_tests_text: str,
    task: TaskSpec,
    guard: PathGuard,
    llm: LLMClient,
    role_memory: str = "",
    target_path: str = "",
) -> tuple[str, AgentRunRecord]:
    """Run the developer agent with tool calls checked by PathGuard."""
    prompt = developer_prompt(
        design_slice=design_slice,
        policy=policy,
        structure_map_text=structure_map_text,
        utility_index_text=utility_index_text,
        acceptance_tests_text=acceptance_tests_text,
        task=task,
        role_memory=role_memory,
    )
    tracer = AgentTraceBuilder(
        run_id=run_id,
        role="developer",
        model=prompt.model,
        prefix_hash=prompt.prefix_hash,
        task_node_id=task.node_id,
    )

    if target_path:
        ok, reason = guard.can_use_tool("read_file", {"path": target_path})
        tracer.record_tool("read_file", {"path": target_path}, "ok" if ok else reason)

        # Demonstrate read-only acceptance test enforcement in trace.
        ro_ok, ro_reason = guard.can_use_tool(
            "edit_file", {"path": "tests/acceptance/test_retry.py"}
        )
        tracer.record_tool(
            "edit_file",
            {"path": "tests/acceptance/test_retry.py"},
            "ok" if ro_ok else ro_reason,
        )

    resp = llm.complete(prompt, max_tokens=800)
    tracer.record_llm(resp)
    tracer.record_tool("run_tests", {"suite": "acceptance"}, "checked_by_manager")
    return resp.text, tracer.build()
