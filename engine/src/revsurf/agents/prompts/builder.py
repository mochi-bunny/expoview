"""Per-role cached prompt builders where blinding is enforced by typed parameters.

- blind_summary_prompt has NO parameter for design text, structure map, or project memory.
- qa_prompt has NO parameter for source code or developer tests.
- developer_prompt receives design slice, read-only acceptance tests, structure map, and utility index.
- manager_prompt receives policy, design doc, role memory, structure map, and trace summary.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from revsurf.agents.llm import BuiltPrompt, CacheBlock
from revsurf.config import DEFAULT_CACHE_TTLS, DEFAULT_MODELS
from revsurf.parse.hashing import sha256_prefixed

_TEMPLATES_DIR = Path(__file__).parent / "templates"


def _load_template(name: str) -> str:
    path = _TEMPLATES_DIR / f"{name}.md"
    return path.read_text(encoding="utf-8").strip()


@dataclass(frozen=True)
class Policy:
    version: str
    text: str

    def render(self) -> str:
        digest = sha256_prefixed(self.text)[:19]
        return f"## Policy ({self.version} · {digest})\n{self.text.strip()}"


@dataclass(frozen=True)
class DesignDoc:
    version: str
    text: str

    def render(self) -> str:
        digest = sha256_prefixed(self.text)[:19]
        return f"## Ratified Design ({self.version} · {digest})\n{self.text.strip()}"


@dataclass(frozen=True)
class TaskSpec:
    objective: str
    node_id: str
    design_sections: str = ""
    other_owners: str = ""
    output_format: str = ""
    boundaries: str = ""


def _render_focus_block(task: TaskSpec) -> str:
    return (
        f"## Task Focus (uncached)\n"
        f"- Objective: {task.objective}\n"
        f"- Node: {task.node_id}\n"
        f"- Design sections: {task.design_sections or 'specified above'}\n"
        f"- Owned by others: {task.other_owners or 'do not edit outside assigned scope'}\n"
        f"- Output format: {task.output_format or 'concise structured response'}\n"
        f"- Boundaries: {task.boundaries or 'follow policy and capability limits'}\n"
    )


def blind_summary_prompt(
    node_source: str,
    style_memory: str = "",
    model: str | None = None,
) -> BuiltPrompt:
    """Build a blind IS summary prompt.

    By construction, this function accepts NO design document, NO structure map,
    and NO project memory—only the extracted source text and optional formatting style notes.
    """
    role_text = _load_template("blind_summary")
    if style_memory.strip():
        role_text = f"{role_text}\n\n## Output Style Notes\n{style_memory.strip()}"
    bp1 = CacheBlock(text=role_text, cache_ttl=DEFAULT_CACHE_TTLS["policy"])
    task = f"Summarize what this Python unit actually does based strictly on the code below:\n\n```python\n{node_source.strip()}\n```"
    return BuiltPrompt(
        role="blind_summary",
        model=model or DEFAULT_MODELS["blind_summary"],
        system_blocks=(bp1,),
        task_text=task,
        tools=(),
    )


def qa_prompt(
    design: DesignDoc,
    policy: Policy,
    task: TaskSpec,
    role_memory: str = "",
    model: str | None = None,
) -> BuiltPrompt:
    """Build a blind QA prompt.

    By construction, this function accepts NO implementation source code.
    """
    role_text = f"{_load_template('qa')}\n\n{policy.render()}"
    bp1 = CacheBlock(text=role_text, cache_ttl=DEFAULT_CACHE_TTLS["policy"])
    design_block = design.render()
    if role_memory.strip():
        design_block = f"{design_block}\n\n## QA Role Memory\n{role_memory.strip()}"
    bp2 = CacheBlock(text=design_block, cache_ttl=DEFAULT_CACHE_TTLS["design"])
    return BuiltPrompt(
        role="qa",
        model=model or DEFAULT_MODELS["qa"],
        system_blocks=(bp1, bp2),
        task_text=_render_focus_block(task),
        tools=(),
    )


def developer_prompt(
    design_slice: DesignDoc,
    policy: Policy,
    structure_map_text: str,
    utility_index_text: str,
    acceptance_tests_text: str,
    task: TaskSpec,
    role_memory: str = "",
    model: str | None = None,
) -> BuiltPrompt:
    """Build the developer agent prompt with sorted, fixed tools and cached prefixes."""
    role_text = f"{_load_template('developer')}\n\n{policy.render()}"
    bp1 = CacheBlock(text=role_text, cache_ttl=DEFAULT_CACHE_TTLS["policy"])

    design_block = design_slice.render()
    if role_memory.strip():
        design_block = f"{design_block}\n\n## Developer Role Memory\n{role_memory.strip()}"
    bp2 = CacheBlock(text=design_block, cache_ttl=DEFAULT_CACHE_TTLS["design"])

    bp3 = CacheBlock(
        text=(
            f"## Structure Map\n{structure_map_text.strip()}\n\n"
            f"## Utility Index\n{utility_index_text.strip()}"
        ),
        cache_ttl=DEFAULT_CACHE_TTLS["structure"],
    )
    focus = (
        f"{_render_focus_block(task)}\n"
        f"## Read-Only Acceptance Tests\n```python\n{acceptance_tests_text.strip()}\n```"
    )
    return BuiltPrompt(
        role="developer",
        model=model or DEFAULT_MODELS["developer"],
        system_blocks=(bp1, bp2, bp3),
        task_text=focus,
        tools=("edit_file", "list_files", "read_file", "run_tests", "write_file"),
    )


def manager_prompt(
    policy: Policy,
    design: DesignDoc,
    structure_map_text: str,
    utility_index_text: str,
    trace_summary: str,
    task: TaskSpec,
    role_memory: str = "",
    model: str | None = None,
) -> BuiltPrompt:
    """Build the manager judgement prompt (reads traces, never agent self-reports)."""
    role_text = f"{_load_template('manager')}\n\n{policy.render()}"
    bp1 = CacheBlock(text=role_text, cache_ttl=DEFAULT_CACHE_TTLS["policy"])

    design_block = design.render()
    if role_memory.strip():
        design_block = f"{design_block}\n\n## Manager Role Memory\n{role_memory.strip()}"
    bp2 = CacheBlock(text=design_block, cache_ttl=DEFAULT_CACHE_TTLS["design"])

    bp3 = CacheBlock(
        text=(
            f"## Structure Map\n{structure_map_text.strip()}\n\n"
            f"## Utility Index\n{utility_index_text.strip()}"
        ),
        cache_ttl=DEFAULT_CACHE_TTLS["structure"],
    )
    focus = f"{_render_focus_block(task)}\n## Verified Tool Trace\n{trace_summary.strip()}"
    return BuiltPrompt(
        role="manager",
        model=model or DEFAULT_MODELS["manager"],
        system_blocks=(bp1, bp2, bp3),
        task_text=focus,
        tools=("check_reuse", "check_structure", "read_trace", "run_tests"),
    )
