"""Capability-based path guard for the developer agent (acceptance tests are read-only)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath


@dataclass(frozen=True)
class PathGuard:
    """Enforces writable paths from .review/structure.yaml at the tool layer."""

    repo_root: Path
    writable_prefixes: tuple[str, ...]
    readonly_prefixes: tuple[str, ...] = (
        "tests/acceptance",
        ".review/ought",
        ".review/structure.yaml",
    )

    def can_read(self, rel_path: str) -> bool:
        return self._inside(rel_path) is not None

    def can_write(self, rel_path: str) -> tuple[bool, str]:
        path = self._inside(rel_path)
        if path is None:
            return False, "P-PATH-ESCAPE: absolute, '..' and out-of-project paths are forbidden"
        # Compared without case, because macOS and Windows treat Tests/ and tests/ as one folder.
        if any(_is_under(_fold(path), _fold(_parts(ro))) for ro in self.readonly_prefixes):
            return False, f"P-READONLY: {'/'.join(path)} is read-only to the developer agent"
        if any(allow == "*" or _is_under(path, _parts(allow)) for allow in self.writable_prefixes):
            return True, "allowed"
        return False, f"P-SCOPE: {'/'.join(path)} is outside writable_paths for this task"

    def _inside(self, rel_path: str) -> tuple[str, ...] | None:
        """Return the path's parts, or None if it could leave the project, even by a symlink."""
        pure = PurePosixPath(rel_path.replace("\\", "/"))
        if not rel_path.strip() or "\0" in rel_path or pure.is_absolute() or ".." in pure.parts:
            return None
        root = self.repo_root.resolve()
        if (root / pure).resolve() != root / pure:
            return None
        return pure.parts

    def can_use_tool(self, tool_name: str, args: dict[str, object]) -> tuple[bool, str]:
        if tool_name in ("write_file", "edit_file", "delete_file"):
            path_arg = str(args.get("path", ""))
            return self.can_write(path_arg)
        if tool_name == "read_file":
            path_arg = str(args.get("path", ""))
            ok = self.can_read(path_arg)
            return ok, "allowed" if ok else "P-PATH-ESCAPE"
        if tool_name in ("run_tests", "list_files", "propose_qa_test"):
            return True, "allowed"
        return False, f"P-TOOL: tool '{tool_name}' is not permitted for the developer role"


def _parts(path: str) -> tuple[str, ...]:
    return PurePosixPath(path).parts


def _fold(parts: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(p.casefold() for p in parts)


def _is_under(path: tuple[str, ...], folder: tuple[str, ...]) -> bool:
    return path[: len(folder)] == folder
