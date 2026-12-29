"""Runs a prompt with tools through the Claude Agent SDK."""

from __future__ import annotations

import asyncio
import tempfile
from collections.abc import Callable
from typing import Any

from revsurf.agents.llm import BuiltPrompt, LLMError, LLMResponse
from revsurf.agents.workspace import ToolSpec

SERVER = "project"
MAX_TURNS = 40
MAX_BUDGET_USD = 2.0
TIMEOUT_S = 600.0


def build_options(prompt: BuiltPrompt, tools: list[Any], cwd: str, use_login: bool) -> Any:
    """Only our own tools exist for the agent: no shell, no built-in file tools, no settings."""
    from claude_agent_sdk import ClaudeAgentOptions, create_sdk_mcp_server

    return ClaudeAgentOptions(
        model=prompt.model,
        system_prompt="\n\n".join(b.text for b in prompt.system_blocks),
        tools=[],
        mcp_servers={SERVER: create_sdk_mcp_server(SERVER, tools=tools)},
        strict_mcp_config=True,
        allowed_tools=[f"mcp__{SERVER}__{t.name}" for t in tools],
        permission_mode="dontAsk",
        setting_sources=[],
        max_turns=MAX_TURNS,
        max_budget_usd=MAX_BUDGET_USD,
        cwd=cwd,
        # An empty key makes Claude Code use the local login instead.
        env={"ANTHROPIC_API_KEY": "", "ANTHROPIC_AUTH_TOKEN": ""} if use_login else {},
    )


def run_with_agent_sdk(
    prompt: BuiltPrompt,
    specs: list[ToolSpec],
    call: Callable[[ToolSpec, dict[str, Any]], tuple[bool, str]],
    model_label: str,
    use_login: bool,
) -> LLMResponse:
    try:
        from claude_agent_sdk import ClaudeSDKError, ResultMessage, query, tool
    except ImportError as exc:
        raise LLMError(f"The {prompt.role} agent needs the claude-agent-sdk package.") from exc

    def wrap(spec: ToolSpec) -> Any:
        async def handler(args: dict[str, Any]) -> dict[str, Any]:
            ok, text = call(spec, args)
            return {"content": [{"type": "text", "text": text}], "is_error": not ok}

        schema = {
            "type": "object",
            "properties": {
                name: {"type": "string", "description": text} for name, text in spec.params.items()
            },
            "required": list(spec.params),
        }
        return tool(spec.name, spec.description, schema)(handler)

    async def run() -> Any:
        final = None
        with tempfile.TemporaryDirectory(prefix="isolated-") as empty_dir:
            options = build_options(prompt, [wrap(s) for s in specs], empty_dir, use_login)
            async with asyncio.timeout(TIMEOUT_S):
                async for message in query(prompt=prompt.task_text, options=options):
                    if isinstance(message, ResultMessage):
                        final = message
        return final

    try:
        result = asyncio.run(run())
    except TimeoutError as exc:
        raise LLMError(f"The {prompt.role} agent timed out after {TIMEOUT_S:.0f}s") from exc
    except ClaudeSDKError as exc:
        raise LLMError(f"Claude Agent SDK failed: {str(exc)[:500]}") from exc
    if result is None or result.is_error:
        reason = result.subtype if result else "no result"
        detail = (result.result or "") if result else ""
        raise LLMError(f"The {prompt.role} agent did not finish ({reason}): {detail[:500]}")
    usage = result.usage or {}
    return LLMResponse(
        text=(result.result or "").strip(),
        model=model_label,
        prefix_hash=prompt.prefix_hash,
        input_tokens=int(usage.get("input_tokens") or 0),
        cache_creation_tokens=int(usage.get("cache_creation_input_tokens") or 0),
        cache_read_tokens=int(usage.get("cache_read_input_tokens") or 0),
        cost=round(float(result.total_cost_usd or 0.0), 6),
    )
