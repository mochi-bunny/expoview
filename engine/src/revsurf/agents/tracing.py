"""Tracing helper recording every model and tool call into agent_runs / tool_calls."""

from __future__ import annotations

import itertools
import time
from dataclasses import dataclass, field

from revsurf.agents.llm import LLMResponse
from revsurf.model.types import AgentRunRecord, ToolCallRecord

_COUNTER = itertools.count(1)
# `analyse` and `loop` are separate processes that add to the same run, so a bare counter would
# overwrite earlier records. The start time keeps ids unique and in order.
_PROCESS_START_MS = int(time.time() * 1000)


def next_agent_run_id() -> str:
    return f"ar_{_PROCESS_START_MS}_{next(_COUNTER):04d}"


@dataclass
class AgentTraceBuilder:
    run_id: str
    role: str
    model: str
    prefix_hash: str
    task_node_id: str = ""
    agent_run_id: str = field(default_factory=next_agent_run_id)
    _tool_calls: list[ToolCallRecord] = field(default_factory=list)
    _input_tokens: int = 0
    _cache_creation_tokens: int = 0
    _cache_read_tokens: int = 0
    _cost: float = 0.0
    _output: str = ""

    def record_llm(self, response: LLMResponse) -> None:
        self.model = response.model  # includes the provider label
        self._output = response.text
        self._input_tokens += response.input_tokens
        self._cache_creation_tokens += response.cache_creation_tokens
        self._cache_read_tokens += response.cache_read_tokens
        self._cost = round(self._cost + response.cost, 6)

    def record_no_reply(self, model: str, note: str) -> None:
        self.model = model
        self._output = note

    def record_tool(
        self,
        tool: str,
        args: dict[str, object],
        result_ref: str = "",
    ) -> None:
        seq = len(self._tool_calls) + 1
        self._tool_calls.append(
            ToolCallRecord(
                agent_run_id=self.agent_run_id,
                seq=seq,
                tool=tool,
                args=dict(sorted(args.items())),
                result_ref=result_ref,
            )
        )

    def build(self) -> AgentRunRecord:
        return AgentRunRecord(
            agent_run_id=self.agent_run_id,
            run_id=self.run_id,
            role=self.role,
            model=self.model,
            prefix_hash=self.prefix_hash,
            input_tokens=self._input_tokens,
            cache_creation_tokens=self._cache_creation_tokens,
            cache_read_tokens=self._cache_read_tokens,
            cost=self._cost,
            task_node_id=self.task_node_id,
            tool_calls=tuple(self._tool_calls),
            output=self._output,
        )
