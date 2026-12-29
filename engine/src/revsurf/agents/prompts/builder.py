"""Per-role cached prompt builders where blinding is enforced by typed parameters.

- blind_summary_prompt has NO parameter for design text, structure map, or project memory.
  It accepts only CleanCode, without comments or docstrings, because they can state the design.
- drift_check_prompt receives a finished summary and the design. It has NO parameter for source.
- qa_prompt has NO parameter for source code, developer tests, or the task objective, because an
  objective can describe what is wrong with the code.
- developer_prompt receives design slice, read-only acceptance tests, structure map, and utility
  index.
- manager_prompt receives policy, design doc, role memory, structure map, and trace summary.
- designer and researcher prompts receive the policy, approved designs and project outline. The
  designer never receives source code; it knows the code only through the research findings.
- qa_memory_prompt, like qa_prompt, has NO parameter for source code, diffs or developer results.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from revsurf.agents.llm import BuiltPrompt, CacheBlock
from revsurf.agents.prompts.sanitize import CleanCode
from revsurf.config import (
    CONTAINER_OUTLINE_CHAR_CAP,
    DEFAULT_CACHE_TTLS,
    DEFAULT_MODELS,
)
from revsurf.hashing import sha256_prefixed

QA_OBJECTIVE = "Write acceptance tests for this node from its ratified design"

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
    code: CleanCode,
    style_memory: str = "",
    model: str | None = None,
) -> BuiltPrompt:
    """Build a blind IS summary prompt.

    By construction, this function accepts NO design document, NO structure map,
    and NO project memory—only the cleaned code and optional formatting style notes.
    """
    _require_clean([code])
    role_text = _load_template("blind_summary")
    if style_memory.strip():
        role_text = f"{role_text}\n\n## Output Style Notes\n{style_memory.strip()}"
    bp1 = CacheBlock(text=role_text, cache_ttl=DEFAULT_CACHE_TTLS["policy"])
    task = (
        f"Summarize what this {code.lang} unit actually does based strictly on the code below:\n\n"
        f"```{code.lang}\n{code.text}\n```"
    )
    return BuiltPrompt(
        role="blind_summary",
        model=model or DEFAULT_MODELS["blind_summary"],
        system_blocks=(bp1,),
        task_text=task,
        tools=(),
    )


def _require_clean(files: Sequence[CleanCode]) -> None:
    """Refuse raw source at run time too: its comments could tell the blind agent the design."""
    if not all(isinstance(code, CleanCode) for code in files):
        raise TypeError("Blind prompts accept only code from code_for_ai()")


def blind_container_prompt(
    kind: str,
    name: str,
    files: Sequence[CleanCode],
    style_memory: str = "",
    model: str | None = None,
) -> BuiltPrompt:
    """Build a blind IS summary prompt for a class, module or package.

    Like blind_summary_prompt, it accepts only cleaned code and has no design parameter.
    """
    _require_clean(files)
    role_text = _load_template("blind_container")
    if style_memory.strip():
        role_text = f"{role_text}\n\n## Output Style Notes\n{style_memory.strip()}"
    texts = [f.text for f in files]
    if sum(map(len, texts)) > CONTAINER_OUTLINE_CHAR_CAP:
        share = CONTAINER_OUTLINE_CHAR_CAP // len(texts)
        texts = [t if len(t) <= share else f"{t[:share]}\n..." for t in texts]
    code = "\n\n".join(
        f"File {f.path}:\n```{f.lang}\n{text}\n```" for f, text in zip(files, texts, strict=True)
    )
    return BuiltPrompt(
        role="blind_summary",
        model=model or DEFAULT_MODELS["blind_summary"],
        system_blocks=(CacheBlock(text=role_text, cache_ttl=DEFAULT_CACHE_TTLS["policy"]),),
        task_text=(
            f"Summarize the {kind} `{name}` based strictly on the code below:\n\n{code}"
        ),
        tools=(),
    )


def drift_check_prompt(is_text: str, ought_text: str, model: str | None = None) -> BuiltPrompt:
    """Build the comparison of a finished blind summary with the ratified design."""
    return BuiltPrompt(
        role="drift_check",
        model=model or DEFAULT_MODELS["drift_check"],
        system_blocks=(
            CacheBlock(text=_load_template("drift_check"), cache_ttl=DEFAULT_CACHE_TTLS["policy"]),
        ),
        task_text=(
            f"<design>\n{ought_text.strip()}\n</design>\n\n"
            f"<summary>\n{is_text.strip()}\n</summary>"
        ),
        tools=(),
    )


def qa_prompt(
    design: DesignDoc,
    policy: Policy,
    node_id: str,
    role_memory: str = "",
    model: str | None = None,
) -> BuiltPrompt:
    """Build a blind QA prompt.

    By construction, this function accepts NO implementation source code and NO caller-written
    objective: QA always gets the same neutral one.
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
        task_text=_render_focus_block(TaskSpec(objective=QA_OBJECTIVE, node_id=node_id)),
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
        tools=(
            "edit_file",
            "list_files",
            "propose_qa_test",
            "read_file",
            "run_tests",
            "write_file",
        ),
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


def test_review_prompt(policy: Policy, design: DesignDoc, node_id: str, tests: str) -> BuiltPrompt:
    """Ask the manager to judge acceptance tests that the developer proposed."""
    role_text = f"{_load_template('test_review')}\n\n{policy.render()}"
    return BuiltPrompt(
        role="test_review",
        model=DEFAULT_MODELS["manager"],
        system_blocks=(
            CacheBlock(text=role_text, cache_ttl=DEFAULT_CACHE_TTLS["policy"]),
            CacheBlock(text=design.render(), cache_ttl=DEFAULT_CACHE_TTLS["design"]),
        ),
        task_text=f"The task is on `{node_id}`.\n\n## Proposed Tests\n{tests}",
        tools=(),
    )


def _memory_prompt(role: str, node_id: str, known: str, body: str) -> BuiltPrompt:
    template = _load_template("memory_propose")
    return BuiltPrompt(
        role=f"{role}_memory",
        model=DEFAULT_MODELS[role],
        system_blocks=(CacheBlock(text=template, cache_ttl=DEFAULT_CACHE_TTLS["policy"]),),
        task_text=(
            f"You are the {role} agent. The task was on `{node_id}`.\n\n"
            f"## Lessons You Already Have\n{known.strip() or 'none'}\n\n{body}"
        ),
        tools=(),
    )


def qa_memory_prompt(
    design: DesignDoc, qa_tests: str, evidence: str, node_id: str, known: str = ""
) -> BuiltPrompt:
    """Ask QA for lessons. It sees only the design, its own tests and that they passed."""
    body = f"{design.render()}\n\n## Your Tests\n```python\n{qa_tests.strip()}\n```\n\n"
    return _memory_prompt("qa", node_id, known, f"{body}## Evidence\n{evidence}")


def work_memory_prompt(
    role: str, design: DesignDoc, record: str, evidence: str, node_id: str, known: str = ""
) -> BuiltPrompt:
    """Ask the developer or the manager for lessons from the record of the work."""
    if role not in ("developer", "manager"):
        raise ValueError(f"{role} may not see the record of the work")
    body = f"{design.render()}\n\n## Record Of The Work\n{record.strip()}\n\n"
    return _memory_prompt(role, node_id, known, f"{body}## Evidence\n{evidence}")


def memory_review_prompt(policy: Policy, design: DesignDoc, lessons: str) -> BuiltPrompt:
    role_text = f"{_load_template('memory_review')}\n\n{policy.render()}"
    return BuiltPrompt(
        role="memory_review",
        model=DEFAULT_MODELS["manager"],
        system_blocks=(
            CacheBlock(text=role_text, cache_ttl=DEFAULT_CACHE_TTLS["policy"]),
            CacheBlock(text=design.render(), cache_ttl=DEFAULT_CACHE_TTLS["design"]),
        ),
        task_text=f"## Proposed Lessons\n{lessons}",
        tools=(),
    )


@dataclass(frozen=True)
class ProjectContext:
    """What the product design agents know about the project. It stays the same between turns."""

    policy: str
    designs: str
    outline: str

    def blocks(self, template: str) -> tuple[CacheBlock, ...]:
        return (
            CacheBlock(text=_load_template(template), cache_ttl=DEFAULT_CACHE_TTLS["policy"]),
            CacheBlock(
                text=(
                    f"## Policy\n{self.policy.strip() or 'none written'}\n\n"
                    f"## Approved Designs\n{self.designs.strip() or 'none yet'}\n\n"
                    f"## Project Outline\n{self.outline.strip()}"
                ),
                cache_ttl=DEFAULT_CACHE_TTLS["design"],
            ),
        )


def designer_prompt(
    context: ProjectContext, conversation: str, features: str, findings: str, note: str = ""
) -> BuiltPrompt:
    """One turn of the product design conversation. The designer has no tools and sees no code."""
    return BuiltPrompt(
        role="designer",
        model=DEFAULT_MODELS["designer"],
        system_blocks=context.blocks("designer"),
        task_text=_design_task(conversation, features, findings, note),
        tools=(),
    )


def design_text_prompt(
    kind: str,
    context: ProjectContext,
    conversation: str,
    features: str,
    findings: str,
    note: str = "",
) -> BuiltPrompt:
    """Write one of the two documents: kind is "design_document" or "srs"."""
    return BuiltPrompt(
        role=kind,
        model=DEFAULT_MODELS["designer"],
        system_blocks=context.blocks(kind),
        task_text=_design_task(conversation, features, findings, note),
        tools=(),
    )


def _design_task(conversation: str, features: str, findings: str, note: str) -> str:
    text = (
        f"## Conversation\n{conversation.strip()}\n\n## Features\n{features.strip() or 'none yet'}"
        f"\n\n## Research Findings\n{findings.strip() or 'none yet'}"
    )
    return f"{text}\n\n{note.strip()}" if note.strip() else text


def researcher_prompt(context: ProjectContext, features: str, code: str = "") -> BuiltPrompt:
    """Ask about features. `code` is only for providers that cannot give the agent tools."""
    task = f"## Features\n{features.strip()}"
    if code.strip():
        task += f"\n\n## Code\n{code.strip()}"
    return BuiltPrompt(
        role="researcher",
        model=DEFAULT_MODELS["researcher"],
        system_blocks=context.blocks("researcher"),
        task_text=task,
        tools=() if code.strip() else ("find_links", "read_file", "search_code"),
    )


def manager_plan_prompt(policy: str, outline: str, srs: str, note: str = "") -> BuiltPrompt:
    """Turn the approved SRS into tasks."""
    return BuiltPrompt(
        role="manager_plan",
        model=DEFAULT_MODELS["manager"],
        system_blocks=(
            CacheBlock(
                text=_load_template("manager_plan"), cache_ttl=DEFAULT_CACHE_TTLS["policy"]
            ),
            CacheBlock(
                text=f"## Policy\n{policy.strip()}\n\n## Project Outline\n{outline.strip()}",
                cache_ttl=DEFAULT_CACHE_TTLS["design"],
            ),
        ),
        task_text=f"## Approved SRS\n{srs.strip()}\n\n{note.strip()}".strip(),
        tools=(),
    )
