"""Developer role: changes code in a workspace copy through guarded tools.

The tools run through the Claude Agent SDK, so they need a Claude provider. With any other provider
the agent has no tools and can only reply, and its trace shows that.
"""

from __future__ import annotations

from collections.abc import Callable

from revsurf.agents.agent_sdk import run_with_agent_sdk
from revsurf.agents.guards import PathGuard
from revsurf.agents.llm import AnthropicLLMClient, ClaudeCodeLLMClient, LLMClient, LLMError
from revsurf.agents.prompts.builder import DesignDoc, Policy, TaskSpec, developer_prompt
from revsurf.agents.tracing import AgentTraceBuilder
from revsurf.agents.workspace import DeveloperTools, Workspace
from revsurf.model.types import AgentRunRecord


def run_developer(
    run_id: str,
    design_slice: DesignDoc,
    policy: Policy,
    structure_map_text: str,
    utility_index_text: str,
    acceptance_tests_text: str,
    task: TaskSpec,
    workspace: Workspace,
    guard: PathGuard,
    llm: LLMClient,
    proposals: list[dict[str, str]],
    role_memory: str = "",
    progress: Callable[[str], None] = lambda _: None,
) -> tuple[str, AgentRunRecord]:
    """Ask the developer agent for the change. Only real events may be added to the trace."""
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

    if isinstance(llm, (AnthropicLLMClient, ClaudeCodeLLMClient)):
        tools = DeveloperTools(workspace, guard, tracer, progress, proposals)
        try:
            resp = run_with_agent_sdk(
                prompt,
                tools.specs(),
                tools.call,
                model_label=llm.model_label(prompt.model),
                use_login=isinstance(llm, ClaudeCodeLLMClient),
            )
        except LLMError as exc:
            # A crash or timeout uses up one try. Edits made so far stay and still get checked.
            progress(f"  stopped early: {exc}")
            note = f"[No reply. {exc}]"
            tracer.record_no_reply(llm.model_label(prompt.model), note)
            return note, tracer.build()
    else:
        progress("  no tools: only the claude-code and anthropic providers can edit code")
        resp = llm.complete(prompt, max_tokens=800)
    tracer.record_llm(resp)
    return resp.text, tracer.build()
