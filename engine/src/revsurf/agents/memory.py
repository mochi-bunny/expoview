"""Role memory: propose, manager-verify against trace, deduplicate, cap, and render."""

from __future__ import annotations

import re
from dataclasses import dataclass

from revsurf.config import ROLE_MEMORY_CHAR_CAP, ROLE_MEMORY_MAX_PROPOSALS_PER_TASK
from revsurf.model.types import AgentRunRecord, MemoryEntry, MemorySource

_ID_RE = re.compile(r"^###\s+(M-\d+)\s+·\s+(.+)$", re.MULTILINE)


@dataclass(frozen=True)
class MemoryCandidate:
    role: str
    title: str
    pattern: str
    applies_to: str
    source: MemorySource
    evidence_ref: str
    anchors: tuple[str, ...] = ()
    contradicts_design: bool = False


def verify_candidate_against_trace(
    candidate: MemoryCandidate,
    trace: AgentRunRecord,
) -> tuple[bool, str]:
    """Manager verifies candidate memory strictly against trace evidence, never self-report."""
    if candidate.role == "blind_summary":
        # Blind summary agent may only keep formatting/style lessons.
        return False, "blind_summary role cannot store project facts; only style.md is allowed"
    if not candidate.evidence_ref.strip():
        return False, "rejected: missing evidence_ref (test id, trace id, clause id, or commit)"
    if candidate.contradicts_design:
        return (
            False,
            "escalated: contradicts ratified design/policy — submit as proposed design amendment",
        )
    # Check that evidence_ref appears in the trace's tool results or matches the agent_run_id.
    matched = candidate.evidence_ref == trace.agent_run_id or any(
        candidate.evidence_ref in tc.result_ref or candidate.evidence_ref in str(tc.args)
        for tc in trace.tool_calls
    )
    if not matched:
        return False, f"rejected: evidence_ref '{candidate.evidence_ref}' not found in trace"
    return True, "accepted"


def accept_and_merge_entries(
    existing: list[MemoryEntry],
    candidates: list[MemoryCandidate],
    trace: AgentRunRecord,
    run_id: str,
    file_version: str = "v1",
) -> tuple[list[MemoryEntry], list[tuple[MemoryCandidate, str]]]:
    """Verify up to 2 proposals per task, deduplicate similar titles, enforce char cap."""
    decisions: list[tuple[MemoryCandidate, str]] = []
    updated = list(existing)

    next_num = len(existing) + 1
    for cand in candidates[:ROLE_MEMORY_MAX_PROPOSALS_PER_TASK]:
        ok, reason = verify_candidate_against_trace(cand, trace)
        decisions.append((cand, reason))
        if not ok:
            continue

        # Merge if an active entry with the same normalized title already exists.
        norm_title = cand.title.strip().lower()
        merged = False
        for idx, entry in enumerate(updated):
            if entry.title.strip().lower() == norm_title and entry.status == "active":
                updated[idx] = MemoryEntry(
                    entry_id=entry.entry_id,
                    role=entry.role,
                    agent_run_id=trace.agent_run_id,
                    title=entry.title,
                    pattern=cand.pattern,
                    applies_to=cand.applies_to,
                    source=cand.source,
                    evidence_ref=cand.evidence_ref,
                    anchors=tuple(sorted(set(entry.anchors) | set(cand.anchors))),
                    status="active",
                    uses=entry.uses + 1,
                    last_used_run=run_id,
                    file_version=file_version,
                )
                merged = True
                break

        if not merged:
            entry_id = f"M-{next_num:03d}"
            next_num += 1
            updated.append(
                MemoryEntry(
                    entry_id=entry_id,
                    role=cand.role,
                    agent_run_id=trace.agent_run_id,
                    title=cand.title,
                    pattern=cand.pattern,
                    applies_to=cand.applies_to,
                    source=cand.source,
                    evidence_ref=cand.evidence_ref,
                    anchors=cand.anchors,
                    status="active",
                    uses=1,
                    last_used_run=run_id,
                    file_version=file_version,
                )
            )

    return updated, decisions


def flag_stale_memory_entries(
    entries: list[MemoryEntry],
    current_hashes: dict[str, str],
) -> list[MemoryEntry]:
    """Flag entries whose anchored node hash changed."""
    out: list[MemoryEntry] = []
    for entry in entries:
        stale = False
        for anchor in entry.anchors:
            if "@sha256:" in anchor:
                nid, anchored_hash = anchor.split("@", 1)
                cur = current_hashes.get(nid)
                if cur and cur != anchored_hash:
                    stale = True
                    break
        if stale and entry.status == "active":
            out.append(
                MemoryEntry(
                    **{**entry.__dict__, "status": "flagged"}  # type: ignore[arg-type]
                )
            )
        else:
            out.append(entry)
    return out


def render_role_memory_md(
    role: str,
    entries: list[MemoryEntry],
    char_cap: int = ROLE_MEMORY_CHAR_CAP,
) -> str:
    """Render deterministic markdown for .review/agents/<role>.md respecting size cap."""
    header = f"# Role memory: {role}\n\n"
    blocks: list[str] = []
    used_len = len(header)
    for entry in sorted(entries, key=lambda e: e.entry_id):
        if entry.status not in ("active", "flagged"):
            continue
        anchors_str = ", ".join(entry.anchors) if entry.anchors else "none"
        block = (
            f"### {entry.entry_id} · {entry.title}\n"
            f"- **Pattern:** {entry.pattern}\n"
            f"- **Applies to:** {entry.applies_to}\n"
            f"- **Source:** {entry.source} · run {entry.agent_run_id} · {entry.evidence_ref}\n"
            f"- **Anchors:** {anchors_str}\n"
            f"- **Status:** {entry.status} · used {entry.uses}× · last used {entry.last_used_run}\n"
        )
        if used_len + len(block) > char_cap:
            break
        blocks.append(block)
        used_len += len(block) + 1
    return header + "\n".join(blocks).rstrip() + "\n"
