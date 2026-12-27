"""Role memory files: parse, check evidence, merge, flag, expire, cap and render.

The markdown files in .review/agents/ are the source of truth, because people review them in git.
Anything in them that is not a well-formed entry is kept word for word as a human note. Entries that
leave a file move to .review/agents/archive/, which is never loaded into a prompt.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from fnmatch import fnmatchcase

from revsurf.config import (
    ROLE_MEMORY_CHAR_CAP,
    ROLE_MEMORY_EXPIRY_RUNS,
    ROLE_MEMORY_MAX_PROPOSALS_PER_TASK,
)
from revsurf.model.types import MemoryEntry, MemorySource

MAX_TITLE_CHARS = 90
MAX_PATTERN_CHARS = 400
_PLACEHOLDER = "No notes yet."
_ENTRY_START = re.compile(r"^(?=### M-\d+ )", re.MULTILINE)
_ENTRY = re.compile(
    r"### (?P<id>M-\d+) · (?P<title>.+)\n"
    r"- \*\*Pattern:\*\* (?P<pattern>.+)\n"
    r"- \*\*Applies to:\*\* (?P<applies>.+)\n"
    r"- \*\*Source:\*\* (?P<source>approved|assumption_wrong) · run (?P<run>\S+) · (?P<ref>.+)\n"
    r"- \*\*Anchors:\*\* (?P<anchors>.+)\n"
    r"- \*\*Status:\*\* (?P<status>active|flagged) · used (?P<uses>\d+)× · last used (?P<last>\S+)"
)


@dataclass(frozen=True)
class Evidence:
    """One thing the engine recorded. Its kind decides an entry's source, not the agent."""

    ref: str
    kind: MemorySource
    detail: str


@dataclass(frozen=True)
class MemoryCandidate:
    role: str
    title: str
    pattern: str
    applies_to: str
    evidence_ref: str


@dataclass(frozen=True)
class RoleMemory:
    role: str
    notes: str = ""  # text written by people, never changed or removed
    entries: tuple[MemoryEntry, ...] = ()
    archived: tuple[tuple[MemoryEntry, str], ...] = ()  # entries leaving the file, and why
    last_archived_id: int = 0  # so an archived id is never given to a new entry

    def for_prompt(self) -> str:
        """Lessons only. Counters are left out, so using a lesson does not change the prompt."""
        lines = [self.notes] if self.notes else []
        for e in self.entries:
            check = " (the code has changed since; check before relying on it)"
            lines.append(
                f"- **{e.title}** [{e.applies_to}]: {e.pattern}"
                + (check if e.status == "flagged" else "")
            )
        return "\n".join(lines)


def parse_role_memory(role: str, text: str, archive: str = "") -> RoleMemory:
    head, *blocks = _ENTRY_START.split(text.replace("\r\n", "\n"))
    head = re.sub(r"\A\s*# Role memory: .*\n?", "", head).replace(_PLACEHOLDER, "").strip()
    notes = [head] if head else []
    entries: list[MemoryEntry] = []
    for block in blocks:
        m = _ENTRY.fullmatch(block.strip())
        if not m:
            notes.append(block.strip())
            continue
        entries.append(
            MemoryEntry(
                entry_id=m["id"],
                role=role,
                agent_run_id=m["run"],
                title=m["title"],
                pattern=m["pattern"],
                applies_to=m["applies"],
                source="approved" if m["source"] == "approved" else "assumption_wrong",
                evidence_ref=m["ref"],
                anchors=() if m["anchors"] == "none" else tuple(m["anchors"].split(", ")),
                status="flagged" if m["status"] == "flagged" else "active",
                uses=int(m["uses"]),
                last_used_run=m["last"],
            )
        )
    return RoleMemory(
        role, "\n\n".join(notes), tuple(entries), last_archived_id=max(_ids(archive), default=0)
    )


def _ids(text: str) -> list[int]:
    return [int(n) for n in re.findall(r"^### M-(\d+)", text, re.MULTILINE)]


def _render_entry(e: MemoryEntry) -> str:
    return (
        f"### {e.entry_id} · {e.title}\n"
        f"- **Pattern:** {e.pattern}\n"
        f"- **Applies to:** {e.applies_to}\n"
        f"- **Source:** {e.source} · run {e.agent_run_id} · {e.evidence_ref}\n"
        f"- **Anchors:** {', '.join(e.anchors) or 'none'}\n"
        f"- **Status:** {e.status} · used {e.uses}× · "
        f"last used {e.last_used_run or 'never'}"
    )


def render_role_memory_md(memory: RoleMemory) -> str:
    parts = [f"# Role memory: {memory.role}"]
    if memory.notes:
        parts.append(memory.notes)
    parts += [_render_entry(e) for e in memory.entries]
    if len(parts) == 1:
        parts.append(_PLACEHOLDER)
    return "\n\n".join(parts) + "\n"


def render_archive_md(memory: RoleMemory, existing: str, run_id: str) -> str:
    """Add the entries that are leaving to the end of the role's archive file."""
    head = existing.strip() or (
        f"# Archived lessons: {memory.role}\n\nAgents never read this file. To bring a "
        f"lesson back, move its entry to `../{memory.role}.md`, delete its Archived line and "
        "change its last used run to `never`, so it does not expire again at once."
    )
    parts = [
        f"{_render_entry(e)}\n- **Archived:** {why} · run {run_id}" for e, why in memory.archived
    ]
    return "\n\n".join([head, *parts]) + "\n"


def check_candidate(candidate: MemoryCandidate, evidence: Iterable[Evidence]) -> str:
    """Return why a proposal is refused without asking the manager, or "" if it may go ahead."""
    if candidate.role == "blind_summary":
        return "the blind summary agent may not store project facts"
    if not (candidate.title and candidate.pattern and candidate.applies_to):
        return "incomplete"
    if len(candidate.title) > MAX_TITLE_CHARS or len(candidate.pattern) > MAX_PATTERN_CHARS:
        return "too long"
    if candidate.evidence_ref not in {e.ref for e in evidence}:
        return f"its evidence {candidate.evidence_ref!r} is not in the record"
    return ""


def merge_entries(
    memory: RoleMemory,
    accepted: Sequence[MemoryCandidate],
    evidence: Iterable[Evidence],
    agent_run_id: str,
    run_id: str,
    anchors: tuple[str, ...] = (),
) -> RoleMemory:
    """Add accepted lessons. One with an existing title updates that entry instead."""
    kinds = {e.ref: e.kind for e in evidence}
    entries = list(memory.entries)
    # Ids inside human notes count too, so an id is never used twice.
    next_num = max([memory.last_archived_id, *_ids(render_role_memory_md(memory))]) + 1
    archived = list(memory.archived)
    for cand in accepted[:ROLE_MEMORY_MAX_PROPOSALS_PER_TASK]:
        new = MemoryEntry(
            entry_id=f"M-{next_num:03d}",
            role=memory.role,
            agent_run_id=agent_run_id,
            title=cand.title,
            pattern=cand.pattern,
            applies_to=cand.applies_to,
            source=kinds[cand.evidence_ref],
            evidence_ref=cand.evidence_ref,
            anchors=anchors,
            status="active",
            uses=0,
            last_used_run=run_id,
        )
        for i, old in enumerate(entries):
            if old.title.casefold() == cand.title.casefold():
                if old.pattern != cand.pattern:
                    archived.append((old, "replaced by a newer version"))
                entries[i] = replace(new, entry_id=old.entry_id, uses=old.uses)
                break
        else:
            entries.append(new)
            next_num += 1
    return replace(memory, entries=tuple(entries), archived=tuple(archived))


def applies(entry: MemoryEntry, node_id: str) -> bool:
    return any(fnmatchcase(node_id, p.strip()) for p in entry.applies_to.split(","))


def mark_used(memory: RoleMemory, node_id: str, run_id: str) -> RoleMemory:
    return replace(
        memory,
        entries=tuple(
            replace(e, uses=e.uses + 1, last_used_run=run_id) if applies(e, node_id) else e
            for e in memory.entries
        ),
    )


def refresh(
    memory: RoleMemory, current_hashes: dict[str, str], run_ids: Sequence[str]
) -> RoleMemory:
    """Flag entries whose anchored code changed, and archive those unused for many runs."""
    kept: list[MemoryEntry] = []
    archived = list(memory.archived)
    for e in memory.entries:
        # A run this machine does not know, such as a teammate's, never counts as old.
        if e.last_used_run in run_ids:
            age = len(run_ids) - 1 - list(run_ids).index(e.last_used_run)
            if age > ROLE_MEMORY_EXPIRY_RUNS:
                archived.append((e, f"not used in {ROLE_MEMORY_EXPIRY_RUNS} runs"))
                continue
        changed = any(
            current_hashes.get(node) != digest
            for node, _, digest in (a.partition("@") for a in e.anchors)
        )
        kept.append(replace(e, status="flagged" if changed else "active"))
    return replace(memory, entries=tuple(kept), archived=tuple(archived))


def enforce_cap(memory: RoleMemory, run_id: str, cap: int = ROLE_MEMORY_CHAR_CAP) -> RoleMemory:
    """Archive the least useful entries until the file fits. This run's entries go last."""
    entries = list(memory.entries)
    archived = list(memory.archived)
    while entries and len(render_role_memory_md(replace(memory, entries=tuple(entries)))) > cap:
        least = min(
            entries,
            key=lambda e: (e.last_used_run == run_id, e.status == "active", e.uses, e.entry_id),
        )
        entries.remove(least)
        archived.append((least, "the file was full"))
    return replace(memory, entries=tuple(entries), archived=tuple(archived))
