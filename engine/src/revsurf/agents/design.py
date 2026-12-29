"""Product design workflow, separate from the agent loop.

The user and the designer agent agree a feature list. The researcher agent reads the code for each
feature. The designer then writes a design document and an SRS. Only the user's /approve command
approves the SRS: its behaviour texts become the project's approved designs, and the manager agent
turns it into tasks. Nothing here changes source code.

Code decides every step. Agents only fill in the content, and the conversation is saved after each
one, so it can be continued later.
"""

from __future__ import annotations

import json
import re
import shlex
import tempfile
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from revsurf.agents.llm import LLMClient, LLMError
from revsurf.agents.prompts.builder import ProjectContext
from revsurf.agents.research_tools import project_outline
from revsurf.agents.roles.design import (
    run_designer,
    run_document,
    run_manager_plan,
    run_researcher,
)
from revsurf.agents.workspace import copy_project
from revsurf.graph.build import CodeGraph
from revsurf.hashing import canonical_json, sha256_prefixed
from revsurf.model.types import AgentRunRecord
from revsurf.store.repo_files import StructureMap, load_ought_entries, save_ought_entries

HELP = (
    "Type to talk to the designer. /features shows the list, /draft writes the documents, "
    "/approve approves the SRS, /quit saves and stops."
)
_MAX_ROUNDS = 3  # designer calls per message, so research cannot go on forever
_ITEM = re.compile(r"[A-Za-z_][\w.]*:[A-Za-z_][\w.]*")
_ANCHOR = re.compile(r"<!--\s*node:\s*(\S+?)\s*-->")


@dataclass
class DesignSession:
    name: str
    stage: str = "talking"  # talking -> drafted -> approved -> planned
    messages: list[dict[str, str]] = field(default_factory=list)  # {"who", "text"}
    features: list[dict[str, str]] = field(default_factory=list)
    findings: dict[str, dict[str, Any]] = field(default_factory=dict)  # feature id -> finding
    researched: dict[str, str] = field(default_factory=dict)  # feature id -> description used
    drafted_from: str = ""  # hash of the features the documents were written from
    approved_hash: str = ""
    approved_by: str = ""


_TEST_FOLDERS = (
    "Tests are always allowed in `tests/acceptance/` (written by QA) and `tests/developer/` "
    "(written by the developer), whatever the structure map lists."
)


def slug(text: str) -> str:
    words = re.sub(r"[^a-z0-9]+", "-", text.casefold()).strip("-")
    return words[:40].strip("-") or "design"


def srs_behaviour(srs: str) -> dict[str, str]:
    """Item -> approved text, from the SRS's <!-- node: ... --> entries."""
    out: dict[str, str] = {}
    anchors = list(_ANCHOR.finditer(srs))
    for i, match in enumerate(anchors):
        end = anchors[i + 1].start() if i + 1 < len(anchors) else len(srs)
        body = re.split(r"^#{1,2} ", srs[match.end() : end], maxsplit=1, flags=re.MULTILINE)[0]
        lines = [ln.strip() for ln in body.splitlines()]
        out[match.group(1)] = " ".join(ln for ln in lines if ln and not ln.startswith("#"))
    return out


def srs_problems(
    srs: str, agreed: list[dict[str, str]], graph: CodeGraph, structure: StructureMap
) -> list[str]:
    """Why this SRS cannot be approved yet. Checked by code, whoever wrote it."""
    problems = []
    behaviour = srs_behaviour(srs)
    if not behaviour:
        problems.append("“Behaviour to Approve” has no <!-- node: ... --> entries")
    if len(behaviour) != len(_ANCHOR.findall(srs)):
        problems.append("an item appears twice in “Behaviour to Approve”")
    for item, text in behaviour.items():
        if not _ITEM.fullmatch(item):
            problems.append(f"{item} is not in the form package.module:function")
            continue
        if not text:
            problems.append(f"{item} has no behaviour text")
        area = item.split(":")[0].split(".")[0]
        if item not in graph.nodes and structure.writable_paths.get(area) is None:
            known = ", ".join(sorted(structure.writable_paths)) or "none"
            problems.append(f"{item} is outside the areas in structure.yaml ({known})")
    if not re.search(r"\bR\d+\b", srs):
        problems.append("there are no numbered requirements such as R1")
    for f in agreed:
        if not re.search(rf"\b{re.escape(f['id'])}\b", srs):
            problems.append(f"agreed feature {f['id']} ({f['name']}) is missing")
    return problems


def render_finding(feature: dict[str, str], finding: dict[str, Any]) -> str:
    """The researcher's instructions for one feature, as Markdown."""

    def section(title: str, lines: list[str], empty: str) -> str:
        return f"## {title}\n" + ("\n".join(lines) if lines else empty) + "\n"

    out = [
        f"# {feature['id']}: {feature['name']}\n\n{feature['description']}\n",
        f"## Does It Exist?\n**{finding['exists'].capitalize()}.** {finding['summary']}\n",
    ]
    if finding["where"]:
        out.append("Found in: " + ", ".join(f"`{w}`" for w in finding["where"]) + "\n")
    out.append(
        section(
            "What to Change",
            [
                f"{n}. **{c['action'].capitalize()}** `{c['item']}`: {c['instructions']}"
                for n, c in enumerate(finding["changes"], 1)
            ],
            "Nothing.",
        )
    )
    out.append(
        section(
            "What Could Break",
            [f"- `{b['item']}`: {b['why']}" for b in finding["breaks"]],
            "The researcher found nothing at risk.",
        )
    )
    out.append(
        section(
            "Code That Uses What Changes",
            [f"- `{a}`" for a in finding["affected"]],
            "Nothing found. Links between languages are not tracked.",
        )
    )
    out.append(
        section(
            "Policy and Approved Designs",
            [f"- `{p['rule']}`: {p['why']}" for p in finding["policy"]],
            "No conflict found.",
        )
    )
    if finding["unknowns"]:
        out.append(section("Not Known", [f"- {u}" for u in finding["unknowns"]], ""))
    if finding["not_found"]:
        names = ", ".join(f"`{n}`" for n in finding["not_found"])
        out.append(f"> **Check these:** {names} could not be found in the code.\n")
    return "\n".join(out)


class DesignWorkflow:
    def __init__(
        self,
        *,
        repo_root: Path,
        repo_arg: str,
        provider: str,
        design_dir: Path,
        ought_dir: Path,
        name: str,
        graph: CodeGraph,
        structure: StructureMap,
        policy: str,
        run_id: str,
        reviewer: str,
        llm: LLMClient,
        ask: Callable[[str], str | None],
        say: Callable[[str], None],
        progress: Callable[[str], None],
    ) -> None:
        self.root = repo_root
        self.repo_arg, self.provider = repo_arg, provider  # for the commands in the plan
        self.folder = design_dir / name
        self.ought_dir = ought_dir
        self.graph = graph
        self.structure = structure
        self.policy = (
            f"{policy.strip()}\n\n### Structure Map\n{structure.raw_text.strip()}"
            f"\n\n{_TEST_FOLDERS}"
        ).strip()
        self.run_id = run_id
        self.reviewer = reviewer
        self.llm = llm
        self.ask, self.say, self.progress = ask, say, progress
        self.agent_runs: list[AgentRunRecord] = []
        self.outline = project_outline(graph)
        saved = self.folder / "session.json"
        self.session = (
            DesignSession(**json.loads(saved.read_text(encoding="utf-8")))
            if saved.exists()
            else DesignSession(name=name)
        )

    # --- state -----------------------------------------------------------------------------

    def save(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        text = json.dumps(asdict(self.session), indent=2, ensure_ascii=False) + "\n"
        (self.folder / "session.json").write_text(text, encoding="utf-8")

    @property
    def srs_path(self) -> Path:
        return self.folder / "srs.md"

    def agreed(self) -> list[dict[str, str]]:
        return [f for f in self.session.features if f["status"] == "agreed"]

    def _features_hash(self) -> str:
        return sha256_prefixed(
            canonical_json({f["id"]: [f["name"], f["description"]] for f in self.agreed()})
        )

    def _needs_research(self, feature: dict[str, str]) -> bool:
        return self.session.researched.get(feature["id"]) != feature["description"]

    def _context(self) -> ProjectContext:
        entries = load_ought_entries(self.ought_dir)
        designs = "\n".join(f"- `{n}`: {e.text}" for n, e in sorted(entries.items()))
        return ProjectContext(policy=self.policy, designs=designs, outline=self.outline)

    def _conversation(self) -> str:
        return "\n\n".join(f"**{m['who']}:** {m['text']}" for m in self.session.messages)

    def _features_text(self) -> str:
        return json.dumps(self.session.features, indent=1, ensure_ascii=False)

    def _findings_text(self) -> str:
        by_id = {f["id"]: f for f in self.session.features}
        parts = []
        for fid, finding in sorted(self.session.findings.items()):
            if fid in by_id and by_id[fid]["status"] != "dropped":
                parts.append(render_finding(by_id[fid], finding))
                if self._needs_research(by_id[fid]):
                    parts.append(f"(The finding for {fid} is out of date: the feature changed.)")
        return "\n\n".join(parts)

    # --- conversation ----------------------------------------------------------------------

    def run(self, idea: str = "") -> DesignSession:
        s = self.session
        if s.messages:
            self.say(f"Continuing “{s.name}”.\n{self.show_features()}")
        if s.stage in ("approved", "planned"):
            return self._finish()
        self.say(HELP)
        if not s.messages or idea:
            idea = idea or (self.ask("What would you like to build? ") or "").strip()
            if not idea:
                return s
            self._message(idea)
        while True:
            text = self.ask("\nYou: ")
            if text is None or text.strip() == "/quit":
                self.save()
                self.say(f"Saved in {self.folder}. Run the same command to continue.")
                return s
            text = text.strip()
            if not text:
                continue
            if text == "/features":
                self.say(self.show_features())
            elif text == "/draft":
                self._guarded(self.draft)
            elif text == "/approve":
                if self.approve():
                    return self._finish()
            elif text.startswith("/"):
                self.say(HELP)
            else:
                self._message(text)

    def _guarded(self, step: Callable[[], None]) -> None:
        """A failed AI call must not end the conversation."""
        try:
            step()
        except LLMError as exc:
            self.say(f"That did not work: {exc}\nNothing was lost. You can try again.")
        finally:
            self.save()

    def _message(self, text: str) -> None:
        self.session.messages.append({"who": "User", "text": text})
        self.save()
        self._guarded(self.designer_turn)

    def designer_turn(self) -> None:
        s = self.session
        for turn in range(_MAX_ROUNDS):
            self.progress("Designer: thinking")
            reply, record = run_designer(
                self.run_id,
                self._context(),
                self._conversation(),
                self._features_text() if s.features else "",
                self._findings_text(),
                self.llm,
            )
            self.agent_runs.append(record)
            self._merge(reply.features)
            s.messages.append({"who": "Designer", "text": reply.message})
            self.save()
            self.say(f"\nDesigner: {reply.message}")
            waiting = [
                f
                for f in s.features
                if f["id"] in reply.research
                and f["status"] != "dropped"
                and self._needs_research(f)
            ]
            if not waiting or turn == _MAX_ROUNDS - 1:
                break
            self.research(waiting)
        self.say(f"\n{self.show_features()}")

    def _merge(self, features: list[dict[str, str]]) -> None:
        """Update by id. A feature the designer forgot to repeat is kept."""
        current = {f["id"]: f for f in self.session.features}
        for f in features:
            if not re.fullmatch(r"F\d+", f["id"]):
                numbers = [int(k[1:]) for k in current]
                f["id"] = f"F{max(numbers, default=0) + 1}"
            current[f["id"]] = f
        self.session.features = sorted(current.values(), key=lambda f: int(f["id"][1:]))

    def show_features(self) -> str:
        marks = {"agreed": "✓", "dropped": "✗", "proposed": "·"}
        lines = [
            f"  {marks[f['status']]} {f['id']} {f['name']} ({f['status']}, {f['fit']})"
            f"{'' if f['fit'] == 'fits' or not f['fit_reason'] else ': ' + f['fit_reason']}"
            for f in self.session.features
        ]
        return "Features:\n" + "\n".join(lines) if lines else "No features yet."

    def research(self, features: list[dict[str, str]]) -> None:
        self.progress(f"Researcher: reading the code for {', '.join(f['id'] for f in features)}")
        with tempfile.TemporaryDirectory(prefix="revsurf-design-") as tmp:
            root = Path(tmp).resolve() / self.root.name
            copy_project(self.root, root)  # leaves out secrets, and nothing can touch the original
            findings, record = run_researcher(
                self.run_id, self._context(), features, root, self.graph, self.llm, self.progress
            )
        self.agent_runs.append(record)
        folder = self.folder / "research"
        folder.mkdir(parents=True, exist_ok=True)
        for f in features:
            self.session.findings[f["id"]] = findings[f["id"]]
            self.session.researched[f["id"]] = f["description"]
            path = folder / f"{f['id']}.md"
            path.write_text(render_finding(f, findings[f["id"]]), encoding="utf-8")
            self.progress(f"  {f['id']}: exists: {findings[f['id']]['exists']}, wrote {path.name}")
        self.save()

    # --- documents -------------------------------------------------------------------------

    def draft(self) -> None:
        s, agreed = self.session, self.agreed()
        if not agreed:
            self.say("No feature is agreed yet. Tell the designer which ones you want.")
            return
        if conflicts := [f for f in agreed if f["fit"] == "conflicts"]:
            names = "; ".join(f"{f['id']}: {f['fit_reason']}" for f in conflicts)
            self.say(f"These break a rule, so change or drop them first. {names}")
            return
        if stale := [f for f in agreed if self._needs_research(f)]:
            self.research(stale)
            self.designer_turn()
            self.say("There are new findings. Check them, then type /draft again.")
            return
        common = (self._context(), self._conversation(), self._features_text())
        self.progress("Designer: writing the design document")
        design, record = run_document(
            self.run_id, "design_document", *common, self._findings_text(), self.llm
        )
        self.agent_runs.append(record)
        note = f"## Design Document\n{design}"
        for _ in range(2):
            self.progress("Designer: writing the SRS")
            srs, record = run_document(
                self.run_id, "srs", *common, self._findings_text(), self.llm, note
            )
            self.agent_runs.append(record)
            problems = srs_problems(srs, agreed, self.graph, self.structure)
            if not problems:
                break
            note = f"## Design Document\n{design}\n\nFix these in your SRS: {'; '.join(problems)}"
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / "design.md").write_text(design + "\n", encoding="utf-8")
        self.srs_path.write_text(srs + "\n", encoding="utf-8")
        s.stage, s.drafted_from = "drafted", self._features_hash()
        self.say(
            f"\nWritten:\n  {self.folder / 'design.md'}\n  {self.srs_path}\n"
            "Read them. You can edit srs.md yourself, or tell the designer what to change and "
            "type /draft again. When you are happy, type /approve."
        )
        if problems:
            self.say("The SRS still has problems to fix: " + "; ".join(problems))

    def approve(self) -> bool:
        """The only way an SRS is approved. Reads the file, so the user's own edits count."""
        s = self.session
        if not self.srs_path.exists():
            self.say("There is no SRS yet. Type /draft first.")
            return False
        if s.drafted_from != self._features_hash():
            self.say("The features changed since the SRS was written. Type /draft first.")
            return False
        if any(f["fit"] == "conflicts" for f in self.agreed()):
            self.say("An agreed feature breaks a rule. Change or drop it, then type /draft.")
            return False
        srs = self.srs_path.read_text(encoding="utf-8")
        if problems := srs_problems(srs, self.agreed(), self.graph, self.structure):
            self.say("The SRS cannot be approved yet: " + "; ".join(problems))
            return False
        behaviour = srs_behaviour(srs)
        current = load_ought_entries(self.ought_dir)
        self.say(f"Approving makes these {len(behaviour)} texts the project's approved designs:")
        for item, text in behaviour.items():
            if item not in current:
                self.say(f"\n  NEW {item}\n    {text}")
            elif current[item].text != text:
                self.say(f"\n  CHANGED {item}\n    now: {current[item].text}\n    new: {text}")
        answer = (self.ask("\nApprove? Type yes to confirm: ") or "").strip().casefold()
        if answer != "yes":
            self.say("Not approved. Nothing changed.")
            return False
        if self.srs_path.read_text(encoding="utf-8") != srs:
            self.say("srs.md changed while you were deciding. Type /approve again.")
            return False
        for path in save_ought_entries(self.ought_dir, behaviour, f"{s.name}.md", self.reviewer):
            self.say(f"Saved {path}")
        s.stage, s.approved_hash, s.approved_by = "approved", sha256_prefixed(srs), self.reviewer
        self.save()
        return True

    # --- handover --------------------------------------------------------------------------

    def _finish(self) -> DesignSession:
        """Hand the approved SRS to the manager, once."""
        s = self.session
        srs = self.srs_path.read_text(encoding="utf-8")
        if sha256_prefixed(srs) != s.approved_hash:
            self.say(
                "srs.md changed after it was approved, so it was not passed on. Type /approve "
                "to approve this version, or put the approved one back."
            )
            s.stage = "drafted"
            self.save()
            return self.run()
        if s.stage == "planned":
            self.say(f"Already approved and planned. See {self.folder / 'plan.md'}")
            return s
        self.progress("Manager: planning the work from the approved SRS")
        try:
            tasks, concerns, record = run_manager_plan(
                self.run_id, self.policy, self.outline, srs, list(srs_behaviour(srs)), self.llm
            )
        except LLMError as exc:
            self.say(f"The SRS is approved, but planning failed: {exc}\nRun the command again.")
            return s
        self.agent_runs.append(record)
        text = json.dumps({"tasks": tasks, "concerns": concerns}, indent=2, ensure_ascii=False)
        (self.folder / "tasks.json").write_text(text + "\n", encoding="utf-8")
        plan = self._render_plan(tasks, concerns)
        (self.folder / "plan.md").write_text(plan, encoding="utf-8")
        s.stage = "planned"
        self.save()
        self.say(f"\n{plan}\nSaved in {self.folder / 'plan.md'}")
        return s

    def _render_plan(self, tasks: list[dict[str, Any]], concerns: list[str]) -> str:
        languages = {n.path.split("/")[0]: n.lang for n in self.graph.nodes.values()}
        out = [
            f"# Plan: {self.session.name}\n",
            f"SRS approved by {self.session.approved_by}. Do the tasks in this order. Each loop "
            "saves a patch: read and apply it before you start the next task.\n",
        ]
        for n, t in enumerate(tasks, 1):
            node = self.graph.nodes.get(t["item"])
            lang = node.lang if node else languages.get(t["item"].split(".")[0], "python")
            out.append(f"## {n}. `{t['item']}` ({'change' if node else 'new'})\n{t['objective']}\n")
            if t["requirements"]:
                out.append(f"Requirements: {', '.join(t['requirements'])}\n")
            if lang == "python":
                goal = f"{t['objective']} Full SRS: .review/design/{self.session.name}/srs.md"
                words = ["revsurf", "loop", t["item"], self.repo_arg, "--provider", self.provider]
                command = shlex.join([*words, "--objective", goal])
                out.append(f"```bash\n{command}\n```\n")
            else:
                out.append(f"Do this one by hand: the agent loop cannot change {lang} code.\n")
        if concerns:
            out.append("## The Manager's Concerns\n" + "\n".join(f"- {c}" for c in concerns) + "\n")
        return "\n".join(out)
