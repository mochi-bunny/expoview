"""AST parsing behind a Parser interface, deterministic hashing, and node identity."""

from revsurf.parse.hashing import canonical_json, normalize_source, sha256_prefixed
from revsurf.parse.identity import make_node_id, module_id_from_path
from revsurf.parse.walker import (
    Parser,
    ParseResult,
    PythonAstParser,
    is_installed_packages,
    parse_repository,
)

__all__ = [
    "ParseResult",
    "Parser",
    "PythonAstParser",
    "canonical_json",
    "is_installed_packages",
    "make_node_id",
    "module_id_from_path",
    "normalize_source",
    "parse_repository",
    "sha256_prefixed",
]
