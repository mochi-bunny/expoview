"""Domain dataclasses for nodes, edges, summaries, states, traces, and memory."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from revsurf.syntax import SourceFacts

NodeKind = Literal["module", "class", "function"]
EdgeKind = Literal["contains", "calls", "imports", "inherits", "dataflow"]
SummaryKind = Literal["is", "ought"]
TestOrigin = Literal["acceptance", "developer"]
ReviewStateName = Literal[
    "needs_correction",
    "unverified",
    "contested",
    "created",
    "edited",
    "deleted",
    "renamed",
    "stale",
    "accepted",
]
MemoryStatus = Literal["proposed", "active", "flagged", "expired", "rejected"]
MemorySource = Literal["approved", "assumption_wrong"]


@dataclass(frozen=True)
class Node:
    node_id: str
    kind: NodeKind
    path: str
    qualname: str
    parent_id: str | None
    start_line: int
    end_line: int
    content_hash: str
    lang: str = "python"
    signature: str = ""
    source: str = ""
    label: str = ""
    # From the syntax tree, for every language but Python. Not stored.
    facts: SourceFacts | None = field(default=None, compare=False, repr=False)

    @property
    def is_folder(self) -> bool:
        """A package made from a folder, with no code of its own."""
        return self.kind == "module" and self.signature.startswith("package ")


@dataclass(frozen=True)
class Edge:
    src_id: str
    dst_id: str
    kind: EdgeKind
    weight: int = 1


@dataclass(frozen=True)
class SummaryRecord:
    node_id: str
    content_hash: str
    kind: SummaryKind
    text: str
    model: str
    prompt_version: str
    design_version: str = ""
    ratified_by: tuple[str, ...] = ()
    diverges: bool | None = None
    divergence_detail: str = ""


FeedbackKind = Literal["accept", "contest", "comment"]


@dataclass(frozen=True)
class FeedbackEntry:
    """One human review action, tied to the version of the code it was made on."""

    node_id: str
    kind: FeedbackKind
    author: str
    created_at: str
    content_hash: str
    text: str = ""


@dataclass(frozen=True)
class AcceptanceRecord:
    node_id: str
    accepted_hash: str
    reviewer: str
    accepted_at: str
    contested: bool = False
    contested_reason: str = ""


@dataclass(frozen=True)
class ReviewReason:
    kind: str
    detail: str
    test_id: str | None = None
    clause_id: str | None = None


@dataclass(frozen=True)
class ReviewStateRecord:
    run_id: str
    node_id: str
    state: ReviewStateName
    reasons: tuple[ReviewReason, ...] = ()
    all_states: tuple[ReviewStateName, ...] = ()


@dataclass(frozen=True)
class MetricRecord:
    run_id: str
    node_id: str
    metric: str
    value: float


@dataclass(frozen=True)
class CoverageItem:
    node_id: str
    test_id: str
    origin: TestOrigin
    passed: bool


@dataclass(frozen=True)
class CoverageSummary:
    acceptance_passing: int = 0
    acceptance_failing: int = 0
    developer_passing: int = 0
    developer_failing: int = 0

    @property
    def total_tests(self) -> int:
        return (
            self.acceptance_passing
            + self.acceptance_failing
            + self.developer_passing
            + self.developer_failing
        )

    @property
    def acceptance_total(self) -> int:
        return self.acceptance_passing + self.acceptance_failing

    @property
    def developer_total(self) -> int:
        return self.developer_passing + self.developer_failing


@dataclass(frozen=True)
class RunRecord:
    run_id: str
    commit_sha: str
    design_version: str
    harness_version: str
    started_at: str
    status: str
    thread_id: str = ""
    actions_run_url: str = ""


@dataclass(frozen=True)
class ToolCallRecord:
    agent_run_id: str
    seq: int
    tool: str
    args: dict[str, object] = field(default_factory=dict)
    result_ref: str = ""


@dataclass(frozen=True)
class AgentRunRecord:
    agent_run_id: str
    run_id: str
    role: str
    model: str
    prefix_hash: str
    input_tokens: int
    cache_creation_tokens: int
    cache_read_tokens: int
    cost: float
    task_node_id: str = ""
    tool_calls: tuple[ToolCallRecord, ...] = ()
    output: str = ""  # the model's reply, word for word


@dataclass(frozen=True)
class MemoryEntry:
    entry_id: str
    role: str
    agent_run_id: str
    title: str
    pattern: str
    applies_to: str
    source: MemorySource
    evidence_ref: str
    anchors: tuple[str, ...] = ()
    status: MemoryStatus = "proposed"
    uses: int = 0
    last_used_run: str = ""
    file_version: str = "v1"


@dataclass(frozen=True)
class OverlayDefinition:
    name: str
    label: str
    type: Literal["number", "edges", "badge"]
    channel: str
    levels: tuple[NodeKind, ...]
    rollup: str | None = None
    value_range: tuple[float, float] | None = None
    principle: str = ""
