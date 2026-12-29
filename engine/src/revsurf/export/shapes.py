"""Single source of truth for API and static JSON response shapes.

Uses pydantic BaseModel when pydantic is installed; falls back to dataclass models
with the same `.model_dump()` method when running in a stdlib-only environment.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

try:
    from pydantic import BaseModel, Field  # type: ignore[import-untyped]

    _USE_PYDANTIC = True
except ImportError:
    _USE_PYDANTIC = False


if _USE_PYDANTIC:

    class RunMetadataShape(BaseModel):
        run_id: str
        commit_sha: str
        design_version: str
        harness_version: str
        started_at: str
        status: str
        actions_run_url: str = ""
        node_count: int = 0
        state_counts: dict[str, int] = Field(default_factory=dict)

    class GraphNodeShape(BaseModel):
        id: str
        kind: str
        label: str
        parent: str | None = None
        path: str = ""
        state: str = "unverified"
        has_children: bool = False
        external: bool = False  # outside the requested scope, shown as a neighbour
        layer: str = ""  # Front end, API, Logic, Data, Background jobs or Operations

    class GraphEdgeShape(BaseModel):
        src: str
        dst: str
        kind: str
        weight: int = 1

    class GraphResponseShape(BaseModel):
        run_id: str
        scope: str
        nodes: list[GraphNodeShape] = Field(default_factory=list)
        edges: list[GraphEdgeShape] = Field(default_factory=list)

    class TreeResponseShape(BaseModel):
        run_id: str
        root: str
        children: list[GraphNodeShape] = Field(default_factory=list)

    class ReasonShape(BaseModel):
        kind: str
        detail: str
        test_id: str | None = None
        clause_id: str | None = None

    class SummarySideShape(BaseModel):
        text: str
        model: str = ""
        prompt_version: str = ""
        design_version: str = ""
        ratified_by: list[str] = Field(default_factory=list)

    class CoverageBucketShape(BaseModel):
        passing: int = 0
        failing: int = 0

    class NodeCoverageShape(BaseModel):
        acceptance: CoverageBucketShape = Field(default_factory=CoverageBucketShape)
        developer: CoverageBucketShape = Field(default_factory=CoverageBucketShape)

    class AcceptanceShape(BaseModel):
        accepted_hash: str
        reviewer: str
        accepted_at: str
        contested: bool = False
        contested_reason: str = ""

    class NodeDetailShape(BaseModel):
        id: str
        kind: str
        label: str
        path: str
        span: list[int]
        content_hash: str
        signature: str = ""
        state: str
        all_states: list[str] = Field(default_factory=list)
        reasons: list[ReasonShape] = Field(default_factory=list)
        is_summary: SummarySideShape | None = None
        ought_summary: SummarySideShape | None = None
        coverage: NodeCoverageShape = Field(default_factory=NodeCoverageShape)
        acceptance: AcceptanceShape | None = None
        trace_ref: str = ""
        feedback: list[dict[str, str]] = Field(default_factory=list)

    class OverlayRegistryItemShape(BaseModel):
        name: str
        label: str
        type: str
        channel: str
        levels: list[str]
        rollup: str | None = None
        range: list[float] | None = None
        principle: str = ""

    class OverlayDataShape(BaseModel):
        name: str
        run_id: str
        values: dict[str, float] | None = None
        edges: list[dict[str, Any]] | None = None

    class ToolCallShape(BaseModel):
        seq: int
        tool: str
        args: dict[str, Any] = Field(default_factory=dict)
        result_ref: str = ""

    class AgentRunShape(BaseModel):
        agent_run_id: str
        role: str
        model: str
        prefix_hash: str
        input_tokens: int
        cache_creation_tokens: int = 0
        cache_read_tokens: int = 0
        cost: float
        task_node_id: str = ""
        tool_calls: list[ToolCallShape] = Field(default_factory=list)
        output: str = ""

else:

    class _CompatBase:
        def model_dump(self) -> dict[str, Any]:
            return asdict(self)  # type: ignore[arg-type]

    @dataclass
    class RunMetadataShape(_CompatBase):  # type: ignore[no-redef]
        run_id: str
        commit_sha: str
        design_version: str
        harness_version: str
        started_at: str
        status: str
        actions_run_url: str = ""
        node_count: int = 0
        state_counts: dict[str, int] = field(default_factory=dict)

    @dataclass
    class GraphNodeShape(_CompatBase):  # type: ignore[no-redef]
        id: str
        kind: str
        label: str
        parent: str | None = None
        path: str = ""
        state: str = "unverified"
        has_children: bool = False
        external: bool = False  # outside the requested scope, shown as a neighbour
        layer: str = ""  # Front end, API, Logic, Data, Background jobs or Operations

    @dataclass
    class GraphEdgeShape(_CompatBase):  # type: ignore[no-redef]
        src: str
        dst: str
        kind: str
        weight: int = 1

    @dataclass
    class GraphResponseShape(_CompatBase):  # type: ignore[no-redef]
        run_id: str
        scope: str
        nodes: list[GraphNodeShape] = field(default_factory=list)
        edges: list[GraphEdgeShape] = field(default_factory=list)

    @dataclass
    class TreeResponseShape(_CompatBase):  # type: ignore[no-redef]
        run_id: str
        root: str
        children: list[GraphNodeShape] = field(default_factory=list)

    @dataclass
    class ReasonShape(_CompatBase):  # type: ignore[no-redef]
        kind: str
        detail: str
        test_id: str | None = None
        clause_id: str | None = None

    @dataclass
    class SummarySideShape(_CompatBase):  # type: ignore[no-redef]
        text: str
        model: str = ""
        prompt_version: str = ""
        design_version: str = ""
        ratified_by: list[str] = field(default_factory=list)

    @dataclass
    class CoverageBucketShape(_CompatBase):  # type: ignore[no-redef]
        passing: int = 0
        failing: int = 0

    @dataclass
    class NodeCoverageShape(_CompatBase):  # type: ignore[no-redef]
        acceptance: CoverageBucketShape = field(default_factory=CoverageBucketShape)
        developer: CoverageBucketShape = field(default_factory=CoverageBucketShape)

    @dataclass
    class AcceptanceShape(_CompatBase):  # type: ignore[no-redef]
        accepted_hash: str
        reviewer: str
        accepted_at: str
        contested: bool = False
        contested_reason: str = ""

    @dataclass
    class NodeDetailShape(_CompatBase):  # type: ignore[no-redef]
        id: str
        kind: str
        label: str
        path: str
        span: list[int]
        content_hash: str
        signature: str = ""
        state: str = "unverified"
        all_states: list[str] = field(default_factory=list)
        reasons: list[ReasonShape] = field(default_factory=list)
        is_summary: SummarySideShape | None = None
        ought_summary: SummarySideShape | None = None
        coverage: NodeCoverageShape = field(default_factory=NodeCoverageShape)
        acceptance: AcceptanceShape | None = None
        trace_ref: str = ""
        feedback: list[dict[str, str]] = field(default_factory=list)

    @dataclass
    class OverlayRegistryItemShape(_CompatBase):  # type: ignore[no-redef]
        name: str
        label: str
        type: str
        channel: str
        levels: list[str] = field(default_factory=list)
        rollup: str | None = None
        range: list[float] | None = None
        principle: str = ""

    @dataclass
    class OverlayDataShape(_CompatBase):  # type: ignore[no-redef]
        name: str
        run_id: str
        values: dict[str, float] | None = None
        edges: list[dict[str, Any]] | None = None

    @dataclass
    class ToolCallShape(_CompatBase):  # type: ignore[no-redef]
        seq: int
        tool: str
        args: dict[str, Any] = field(default_factory=dict)
        result_ref: str = ""

    @dataclass
    class AgentRunShape(_CompatBase):  # type: ignore[no-redef]
        agent_run_id: str
        role: str
        model: str
        prefix_hash: str
        input_tokens: int
        cache_creation_tokens: int = 0
        cache_read_tokens: int = 0
        cost: float = 0.0
        task_node_id: str = ""
        tool_calls: list[ToolCallShape] = field(default_factory=list)
        output: str = ""


def node_detail_to_api_dict(detail: NodeDetailShape) -> dict[str, Any]:
    """Rename Python-safe field names to the exact API keys ('is' and 'ought')."""
    d = detail.model_dump()
    d["is"] = d.pop("is_summary")
    d["ought"] = d.pop("ought_summary")
    return d
