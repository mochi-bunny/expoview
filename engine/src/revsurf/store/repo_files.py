"""Readers and writers for committed .review/ files (human-authored/ratified)."""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from revsurf.model.types import AcceptanceRecord, FeedbackEntry

_ANCHOR_RE = re.compile(r"<!--\s*node:\s*([^\s>]+)\s*-->")


@dataclass(frozen=True)
class OughtEntry:
    node_id: str
    text: str
    design_version: str = "v1"
    ratified_by: tuple[str, ...] = ()
    source_file: str = ""


@dataclass(frozen=True)
class LayerEntry:
    """One line of the layer map: a folder or file, and the layer its code belongs to."""

    layer: str
    status: str = "ratified"  # "proposed" until a person approves it
    clause_id: str = ""
    confidence: str = ""
    evidence: str = ""
    approved_by: str = ""


@dataclass(frozen=True)
class StructureMap:
    version: str = "v1"
    owners: dict[str, str] = field(default_factory=dict)
    writable_paths: dict[str, list[str]] = field(default_factory=dict)
    forbidden_imports: list[dict[str, str]] = field(default_factory=list)
    prohibited_dirs: list[str] = field(default_factory=list)
    layers: dict[str, LayerEntry] = field(default_factory=dict)  # folder or file -> entry
    layer_rules: list[dict[str, str]] | None = None  # None: use the default rules
    raw_text: str = ""


@dataclass(frozen=True)
class HarnessProfile:
    version: str = "h1"
    hooks: dict[str, list[str]] = field(default_factory=dict)
    raw_text: str = ""


def _parse_yaml_with_fallback(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore[import-untyped]

        data = yaml.safe_load(text)
        return data if isinstance(data, dict) else {}
    except ImportError:
        # Minimal JSON-compatible fallback (our demo YAML uses valid JSON/simple YAML).
        try:
            data = json.loads(text)
            return data if isinstance(data, dict) else {}
        except json.JSONDecodeError:
            return _parse_simple_yaml(text)


def _parse_simple_yaml(text: str) -> dict[str, Any]:
    """Tiny deterministic YAML parser for simple key/value/list-of-dict structure files."""
    result: dict[str, Any] = {}
    current_key: str | None = None
    current_item: dict[str, str] | None = None

    for raw in text.splitlines():
        if not raw.strip() or raw.strip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        line = raw.strip()
        if indent == 0 and ":" in line:
            k, v = line.split(":", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            current_key = k
            current_item = None
            if v:
                result[k] = v
            else:
                result[k] = {}
        elif indent >= 2 and current_key is not None:
            if line.startswith("- "):
                if not isinstance(result[current_key], list):
                    result[current_key] = []
                rest = line[2:].strip()
                if ":" in rest:
                    ik, iv = rest.split(":", 1)
                    current_item = {ik.strip(): iv.strip().strip('"').strip("'")}
                    result[current_key].append(current_item)
                else:
                    current_item = None
                    result[current_key].append(rest.strip('"').strip("'"))
            elif ":" in line:
                ik, iv = line.split(":", 1)
                ik = ik.strip()
                iv = iv.strip().strip('"').strip("'")
                if current_item is not None and indent >= 4:
                    current_item[ik] = iv
                elif isinstance(result[current_key], dict):
                    if iv.startswith("[") and iv.endswith("]"):
                        items = [
                            x.strip().strip('"').strip("'")
                            for x in iv[1:-1].split(",")
                            if x.strip()
                        ]
                        result[current_key][ik] = items
                    else:
                        result[current_key][ik] = iv
    return result


def load_ought_entries(ought_dir: Path) -> dict[str, OughtEntry]:
    """Load ratified design statements keyed by <!-- node: <id> --> anchors."""
    if not ought_dir.exists():
        return {}

    entries: dict[str, OughtEntry] = {}
    for md_file in sorted(ought_dir.glob("*.md")):
        text = md_file.read_text(encoding="utf-8")
        design_version = "v1"
        ratified_by: tuple[str, ...] = ()

        # Parse simple header metadata lines if present.
        for line in text.splitlines()[:10]:
            low = line.lower().strip()
            if low.startswith("design-version:"):
                design_version = line.split(":", 1)[1].strip()
            elif low.startswith("ratified-by:"):
                raw_names = line.split(":", 1)[1].strip()
                ratified_by = tuple(n.strip() for n in raw_names.split(",") if n.strip())

        matches = list(_ANCHOR_RE.finditer(text))
        for idx, match in enumerate(matches):
            node_id = match.group(1).strip()
            start = match.end()
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
            chunk = text[start:end].strip()
            # Drop optional markdown heading line right after anchor.
            body_lines = [ln for ln in chunk.splitlines() if not ln.strip().startswith("#")]
            body = " ".join(ln.strip() for ln in body_lines if ln.strip())
            if body:
                entries[node_id] = OughtEntry(
                    node_id=node_id,
                    text=body,
                    design_version=design_version,
                    ratified_by=ratified_by,
                    source_file=md_file.name,
                )
    return entries


def save_ought_entries(
    ought_dir: Path, texts: dict[str, str], new_file: str, ratified_by: str
) -> list[Path]:
    """Save designs a person approved. An existing one is replaced where it is written."""
    current = load_ought_entries(ought_dir)
    changed: list[Path] = []
    for node_id, text in texts.items():
        if node_id not in current:
            continue
        path = ought_dir / current[node_id].source_file
        old = path.read_text(encoding="utf-8")
        anchors = list(_ANCHOR_RE.finditer(old))
        index = max(i for i, m in enumerate(anchors) if m.group(1).strip() == node_id)
        start = anchors[index].end()
        end = anchors[index + 1].start() if index + 1 < len(anchors) else len(old)
        lines, placed = [], False
        for line in old[start:end].splitlines():
            if line.strip() and not line.strip().startswith("#"):
                if not placed:
                    lines.append(text)
                placed = True
            else:
                lines.append(line)
        path.write_text(f"{old[:start]}{chr(10).join(lines)}\n{old[end:]}", encoding="utf-8")
        changed.append(path)
    added = {n: t for n, t in texts.items() if n not in current}
    if added:
        path = ought_dir / new_file
        ought_dir.mkdir(parents=True, exist_ok=True)
        body = (
            path.read_text(encoding="utf-8").rstrip()
            if path.exists()
            else f"Design-Version: v1\nRatified-By: {ratified_by}\n\n# Approved Design: {path.stem}"
        )
        for node_id, text in added.items():
            name = node_id.rsplit(":", 1)[-1]
            body += f"\n\n<!-- node: {node_id} -->\n## {name}\n{text}"
        path.write_text(body + "\n", encoding="utf-8")
        changed.append(path)
    return sorted(set(changed))


def load_acceptance(path: Path) -> dict[str, AcceptanceRecord]:
    if not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return {}
    records: dict[str, AcceptanceRecord] = {}
    for node_id, payload in sorted(raw.items()):
        if not isinstance(payload, dict):
            continue
        records[node_id] = AcceptanceRecord(
            node_id=node_id,
            accepted_hash=str(payload.get("accepted_hash", "")),
            reviewer=str(payload.get("reviewer", "")),
            accepted_at=str(payload.get("accepted_at", "")),
            contested=bool(payload.get("contested", False)),
            contested_reason=str(payload.get("contested_reason", "")),
        )
    return records


def save_acceptance(path: Path, records: dict[str, AcceptanceRecord]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    serializable = {
        nid: {
            "accepted_hash": rec.accepted_hash,
            "reviewer": rec.reviewer,
            "accepted_at": rec.accepted_at,
            "contested": rec.contested,
            "contested_reason": rec.contested_reason,
        }
        for nid, rec in sorted(records.items())
    }
    path.write_text(json.dumps(serializable, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def load_feedback(path: Path) -> list[FeedbackEntry]:
    """Load the review log, oldest first."""
    if not path.exists():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [FeedbackEntry(**item) for item in raw]


def append_feedback(path: Path, entry: FeedbackEntry) -> None:
    items = [asdict(e) for e in [*load_feedback(path), entry]]
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(items, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    path.write_text(text, encoding="utf-8")


def load_structure_map(path: Path) -> StructureMap:
    if not path.exists():
        return StructureMap()
    raw_text = path.read_text(encoding="utf-8")
    data = _parse_yaml_with_fallback(path)
    return StructureMap(
        version=str(data.get("version", "v1")),
        owners=data.get("owners", {}) if isinstance(data.get("owners"), dict) else {},
        writable_paths=(
            data.get("writable_paths", {}) if isinstance(data.get("writable_paths"), dict) else {}
        ),
        forbidden_imports=(
            data.get("forbidden_imports", [])
            if isinstance(data.get("forbidden_imports"), list)
            else []
        ),
        prohibited_dirs=(
            data.get("prohibited_dirs", []) if isinstance(data.get("prohibited_dirs"), list) else []
        ),
        layers=_layer_entries(data.get("layers")),
        layer_rules=(
            [r for r in data["layer_rules"] if isinstance(r, dict)]
            if isinstance(data.get("layer_rules"), list)
            else None
        ),
        raw_text=raw_text,
    )


def _layer_entries(raw: object) -> dict[str, LayerEntry]:
    """Read `layers:`. A plain `folder: Layer` line was written by a person, so it is approved."""
    if not isinstance(raw, dict):
        return {}
    out: dict[str, LayerEntry] = {}
    for key, value in raw.items():
        path = str(key).strip("/")
        if isinstance(value, dict) and value.get("layer"):
            status = str(value.get("status", "ratified"))
            out[path] = LayerEntry(
                layer=str(value["layer"]),
                status="proposed" if status == "proposed" else "ratified",
                clause_id=str(value.get("clause_id", "")),
                confidence=str(value.get("confidence", "")),
                evidence=str(value.get("evidence", "")),
                approved_by=str(value.get("approved_by", "")),
            )
        elif isinstance(value, str) and value.strip():
            out[path] = LayerEntry(layer=value.strip())
    return out


_LAYERS_HEADER = """\
# Layer map: which layer each folder or file belongs to.
# "proposed" entries are revsurf's guesses from the code. Approve them with
#   revsurf layers --approve <path>   (or --approve-all), or with Approve in the graph.
# Approved entries are never changed by the tool. Edit them by hand like any other rule.
"""


def save_layer_map(path: Path, entries: dict[str, LayerEntry]) -> bool:
    """Rewrite only the `layers:` block of structure.yaml, keeping the rest as written.

    Returns True if the file changed.
    """
    lines = ["layers:"] if entries else ["layers: {}"]
    for key in sorted(entries):
        e = entries[key]
        lines.append(f"  {json.dumps(key)}:")
        fields = {
            "layer": e.layer,
            "status": e.status,
            "clause_id": e.clause_id,
            "confidence": e.confidence,
            "evidence": e.evidence,
            "approved_by": e.approved_by,
        }
        for name, value in fields.items():
            if value:
                lines.append(f"    {name}: {json.dumps(value, ensure_ascii=False)}")
    block = _LAYERS_HEADER + "\n".join(lines) + "\n"

    old = path.read_text(encoding="utf-8") if path.exists() else ""
    kept = old.splitlines(keepends=True)
    start = next((i for i, ln in enumerate(kept) if re.match(r"layers\s*:", ln)), None)
    if start is None:
        body = old + ("" if not old or old.endswith("\n") else "\n") + ("\n" if old else "")
        new = body + block
    else:
        # Our own header comment sits just above the key; drop it so it is not repeated.
        top = start
        header_lines = _LAYERS_HEADER.splitlines(keepends=True)
        if kept[max(0, start - len(header_lines)) : start] == header_lines:
            top = start - len(header_lines)
        end = start + 1
        while end < len(kept) and (not kept[end].strip() or kept[end][0] in " \t#"):
            if (
                kept[end].startswith("#")
                and end + 1 < len(kept)
                and not kept[end + 1][:1].isspace()
            ):
                break
            end += 1
        # Keep blank lines that separate the block from the next key.
        while end > start + 1 and not kept[end - 1].strip():
            end -= 1
        new = "".join(kept[:top]) + block + "".join(kept[end:])
    if new == old:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(new, encoding="utf-8")
    return True


def load_harness_profile(path: Path) -> HarnessProfile:
    if not path.exists():
        return HarnessProfile()
    raw_text = path.read_text(encoding="utf-8")
    data = _parse_yaml_with_fallback(path)
    hooks = data.get("hooks", {}) if isinstance(data.get("hooks"), dict) else {}
    return HarnessProfile(
        version=str(data.get("version", "h1")),
        hooks=hooks,
        raw_text=raw_text,
    )


def load_policy(path: Path) -> str:
    """Product rules a person wrote in .review/policy.md, or an empty string."""
    return path.read_text(encoding="utf-8").strip() if path.exists() else ""


def load_test_commands(path: Path) -> dict[str, str]:
    """Commands that run one test file in another language, such as `node --test {file}`."""
    data = _parse_yaml_with_fallback(path) if path.exists() else {}
    return {k: str(data[k]) for k in ("acceptance", "developer") if data.get(k)}


def load_role_memory(agents_dir: Path, role: str) -> str:
    """Read only the specified role's memory file (blinding rule)."""
    filename = "style.md" if role == "blind_summary" else f"{role}.md"
    path = agents_dir / filename
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8").strip()


def load_memory_archive(agents_dir: Path, role: str) -> str:
    """Read lessons that left the role's memory. Never put this in a prompt."""
    path = agents_dir / "archive" / f"{role}.md"
    return path.read_text(encoding="utf-8") if path.exists() else ""


def save_memory_archive(agents_dir: Path, role: str, content: str) -> None:
    path = agents_dir / "archive" / f"{role}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def save_role_memory(agents_dir: Path, role: str, content: str) -> Path:
    agents_dir.mkdir(parents=True, exist_ok=True)
    filename = "style.md" if role == "blind_summary" else f"{role}.md"
    path = agents_dir / filename
    path.write_text(content.rstrip() + "\n", encoding="utf-8")
    return path


def git_user_name(repo_root: Path) -> str:
    """Use the reviewer's git name, the same one their commits carry."""
    try:
        proc = subprocess.run(
            ["git", "config", "user.name"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return "human"
    return proc.stdout.strip() or "human"
