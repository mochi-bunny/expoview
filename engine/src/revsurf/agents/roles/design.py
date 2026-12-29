"""Product design roles: designer, researcher, and the manager's planning step."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from revsurf.agents.agent_sdk import run_with_agent_sdk
from revsurf.agents.llm import (
    AnthropicLLMClient,
    BuiltPrompt,
    ClaudeCodeLLMClient,
    LLMClient,
    LLMError,
)
from revsurf.agents.prompts.builder import (
    ProjectContext,
    design_text_prompt,
    designer_prompt,
    manager_plan_prompt,
    researcher_prompt,
)
from revsurf.agents.research_tools import ResearchTools, relevant_code
from revsurf.agents.roles.manager import read_json
from revsurf.agents.tracing import AgentTraceBuilder
from revsurf.graph.build import CodeGraph
from revsurf.model.types import AgentRunRecord

FITS = ("fits", "conflicts", "unclear")
STATUSES = ("proposed", "agreed", "dropped")


def _line(value: object) -> str:
    return " ".join(str(value or "").split())


def _items(value: object) -> list[dict[str, Any]]:
    return [i for i in value if isinstance(i, dict)] if isinstance(value, list) else []


def _strings(value: object) -> list[str]:
    return [_line(v) for v in value if _line(v)] if isinstance(value, list) else []


@dataclass
class DesignerReply:
    message: str
    features: list[dict[str, str]]
    research: list[str] = field(default_factory=list)


def _tracer(run_id: str, prompt: BuiltPrompt) -> AgentTraceBuilder:
    return AgentTraceBuilder(
        run_id=run_id,
        role=prompt.role,
        model=prompt.model,
        prefix_hash=prompt.prefix_hash,
        task_node_id="",
    )


def _ask(run_id: str, prompt: BuiltPrompt, llm: LLMClient) -> tuple[str, AgentRunRecord]:
    tracer = _tracer(run_id, prompt)
    resp = llm.complete(prompt, max_tokens=6000)
    tracer.record_llm(resp)
    return resp.text.strip(), tracer.build()


def run_designer(
    run_id: str,
    context: ProjectContext,
    conversation: str,
    features: str,
    findings: str,
    llm: LLMClient,
) -> tuple[DesignerReply, AgentRunRecord]:
    text, record = _ask(
        run_id, designer_prompt(context, conversation, features, findings), llm
    )
    payload = read_json(text)
    if not isinstance(payload, dict) or not _line(payload.get("message")):
        raise LLMError("The designer's reply could not be read. Send your message again.")
    found = []
    for item in _items(payload.get("features")):
        name, description = _line(item.get("name")), _line(item.get("description"))
        if not name or not description:
            continue
        fit, status = item.get("fit"), item.get("status")
        found.append(
            {
                "id": _line(item.get("id")),
                "name": name,
                "description": description,
                "fit": str(fit) if fit in FITS else "unclear",
                "fit_reason": _line(item.get("fit_reason")),
                "status": str(status) if status in STATUSES else "proposed",
            }
        )
    message = str(payload["message"]).strip()
    return DesignerReply(message, found, _strings(payload.get("research"))), record


def run_researcher(
    run_id: str,
    context: ProjectContext,
    features: list[dict[str, str]],
    root: Path,
    graph: CodeGraph,
    llm: LLMClient,
    progress: Callable[[str], None],
) -> tuple[dict[str, dict[str, Any]], AgentRunRecord]:
    """Return one finding per feature. Items that are not in the code are marked, not trusted."""
    listed = "\n".join(f"- {f['id']} {f['name']}: {f['description']}" for f in features)
    if isinstance(llm, (AnthropicLLMClient, ClaudeCodeLLMClient)):
        prompt = researcher_prompt(context, listed)
        tracer = _tracer(run_id, prompt)
        tools = ResearchTools(root, graph, tracer, progress)
        resp = run_with_agent_sdk(
            prompt,
            tools.specs(),
            tools.call,
            model_label=llm.model_label(prompt.model),
            use_login=isinstance(llm, ClaudeCodeLLMClient),
        )
        tracer.record_llm(resp)
        text, record = resp.text, tracer.build()
    else:
        progress("  no tools with this provider: sending the most relevant files instead")
        text, record = _ask(
            run_id, researcher_prompt(context, listed, relevant_code(root, listed)), llm
        )

    payload = read_json(text)
    wanted = {f["id"] for f in features}
    findings = {}
    for item in _items(payload.get("findings") if isinstance(payload, dict) else None):
        if item.get("feature") in wanted and item.get("exists") in ("no", "partly", "yes"):
            findings[str(item["feature"])] = _check_finding(item, root, graph)
    if missing := sorted(wanted - findings.keys()):
        raise LLMError(f"The researcher gave no readable answer about {', '.join(missing)}.")
    return findings, record


def _check_finding(item: dict[str, Any], root: Path, graph: CodeGraph) -> dict[str, Any]:
    """Keep the known fields, and check every item it names against the code."""

    def exists(name: str) -> bool:
        if name in graph.nodes:
            return True
        path = (root / name).resolve()
        return bool(name) and path.is_relative_to(root) and path.exists()

    where = _strings(item.get("where"))
    changes = [
        {
            "action": "add" if c.get("action") == "add" else "modify",
            "item": _line(c.get("item")),
            "instructions": _line(c.get("instructions")),
        }
        for c in _items(item.get("changes"))
    ]
    breaks = [
        {"item": _line(b.get("item")), "why": _line(b.get("why"))}
        for b in _items(item.get("breaks"))
    ]
    named = where + [c["item"] for c in changes if c["action"] == "modify"]
    named += [b["item"] for b in breaks]
    modified = {c["item"] for c in changes if c["action"] == "modify"} & graph.nodes.keys()
    return {
        "exists": str(item["exists"]),
        "summary": _line(item.get("summary")),
        "where": where,
        "changes": changes,
        "breaks": breaks,
        "policy": [
            {"rule": _line(p.get("rule")), "why": _line(p.get("why"))}
            for p in _items(item.get("policy"))
        ],
        "unknowns": _strings(item.get("unknowns")),
        # Worked out by the engine, not the model.
        "not_found": sorted({n for n in named if not exists(n)}),
        "affected": [
            n
            for n in sorted({c for m in modified for c in graph.callers_of(m)} - modified)
            if graph.nodes[n].kind != "module"
        ],
    }


def run_document(
    run_id: str,
    kind: str,
    context: ProjectContext,
    conversation: str,
    features: str,
    findings: str,
    llm: LLMClient,
    note: str = "",
) -> tuple[str, AgentRunRecord]:
    """Write the design document or the SRS as Markdown."""
    prompt = design_text_prompt(kind, context, conversation, features, findings, note)
    text, record = _ask(run_id, prompt, llm)
    if text.startswith("```"):
        text = text.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    return text, record


def run_manager_plan(
    run_id: str, policy: str, outline: str, srs: str, items: list[str], llm: LLMClient
) -> tuple[list[dict[str, Any]], list[str], AgentRunRecord]:
    """Return the tasks in working order, plus the manager's concerns."""
    note = ""
    for _ in range(2):
        text, record = _ask(run_id, manager_plan_prompt(policy, outline, srs, note), llm)
        payload = read_json(text)
        payload = payload if isinstance(payload, dict) else {}
        tasks = [
            {
                "id": _line(t.get("id")),
                "item": _line(t.get("item")),
                "objective": _line(t.get("objective")),
                "requirements": _strings(t.get("requirements")),
                "after": _strings(t.get("after")),
            }
            for t in _items(payload.get("tasks"))
        ]
        problem = _plan_problem(tasks, items)
        if not problem:
            return _in_order(tasks), _strings(payload.get("concerns")), record
        note = f"Your last answer could not be used: {problem}"
    raise LLMError(f"The manager's plan could not be used: {problem}")


def _plan_problem(tasks: list[dict[str, Any]], items: list[str]) -> str:
    if sorted(t["item"] for t in tasks) != sorted(items):
        return f"it needs exactly one task for each of these items: {', '.join(items)}"
    ids = [t["id"] for t in tasks]
    if len(set(ids)) != len(ids) or not all(ids):
        return "every task needs its own id"
    if not all(t["objective"] for t in tasks):
        return "every task needs an objective"
    if any(a not in ids for t in tasks for a in t["after"]):
        return "`after` may only name tasks in the plan"
    return "" if len(_in_order(tasks)) == len(tasks) else "tasks wait for each other in a circle"


def _in_order(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Tasks sorted so each follows the ones it needs. Tasks in a circle are left out."""
    done: list[dict[str, Any]] = []
    left = list(tasks)
    while ready := [t for t in left if set(t["after"]) <= {d["id"] for d in done}]:
        done.append(ready[0])
        left.remove(ready[0])
    return done
