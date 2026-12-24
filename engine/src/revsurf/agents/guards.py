"""Capability-based path guard for the developer agent (acceptance tests are read-only)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath


@dataclass(frozen=True)
class PathGuard:
    """Enforces writable paths from .review/structure.yaml at the tool layer."""

    repo_root: Path
    writable_prefixes: tuple[str, ...]
    readonly_prefixes: tuple[str, ...] = ("tests/acceptance", ".review/ought", ".review/structure.yaml")

    def can_read(self, rel_path: str) -> bool:
        norm = _normalize_rel(rel_path)
        return not norm.startswith("..")

    def can_write(self, rel_path: str) -> tuple[bool, str]:
        norm = _normalize_rel(rel_path)
        if norm.startswith("..") or norm.startswith("/"):
            return False, "P-PATH-ESCAPE: absolute or parent-traversal paths are forbidden"
        for ro in self.readonly_prefixes:
            ro_norm = _normalize_rel(ro)
            if norm == ro_norm or norm.startswith(f"{ro_norm}/"):
                return False, f"P-READONLY: {norm} is read-only to the developer agent"
        for allow in self.writable_prefixes:
            allow_norm = _normalize_rel(allow)
            if allow_norm == "*" or norm == allow_norm or norm.startswith(f"{allow_norm}/"):
                return True, "allowed"
        return False, f"P-SCOPE: {norm} is outside writable_paths for this task"

    def can_use_tool(self, tool_name: str, args: dict[str, object]) -> tuple[bool, str]:
        if tool_name in ("write_file", "edit_file", "delete_file"):
            path_arg = str(args.get("path", ""))
            return self.can_write(path_arg)
        if tool_name == "read_file":
            path_arg = str(args.get("path", ""))
            ok = self.can_read(path_arg)
            return ok, "allowed" if ok else "P-PATH-ESCAPE"
        if tool_name in ("run_tests", "list_files"):
            return True, "allowed"
        return False, f"P-TOOL: tool '{tool_name}' is not permitted for the developer role"


def _normalize_rel(path: str) -> str:
    return PurePosixPath(path.replace("\\", "/")).as_posix().lstrip("./")
