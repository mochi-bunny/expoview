"""Remove comments and docstrings, in any language, so prose cannot leak intent to a blind agent.

Prompts for the blind agent accept only CleanCode, which comes from code_for_ai or files_for_ai.
"""

from __future__ import annotations

import ast
import textwrap
from collections.abc import Iterable
from dataclasses import dataclass

from revsurf.config import CONTAINER_SOURCE_CHAR_CAP
from revsurf.model.types import Node


@dataclass(frozen=True)
class CleanCode:
    """Code without comments or docstrings. Create it with code_for_ai, not directly."""

    path: str
    lang: str
    text: str


def code_for_ai(node: Node, outline: bool = False) -> CleanCode:
    """The node's code without comments or docstrings, in any language.

    With `outline`, function bodies are replaced by `...` as well.
    """
    if node.facts:
        # Finding comments in these languages needs the whole file, so revsurf.syntax removed
        # them when the file was read.
        text = node.facts.outline if outline else node.facts.code
    else:
        text = outline_only(node.source) if outline else executable_code_only(node.source)
    return CleanCode(path=node.path, lang=node.lang, text=text)


def files_for_ai(nodes: Iterable[Node]) -> list[CleanCode]:
    """The clean code of several files, as outlines if together they are very large."""
    files = [(node, code_for_ai(node)) for node in nodes]
    files = [(node, code) for node, code in files if code.text.strip()]
    if sum(len(code.text) for _, code in files) > CONTAINER_SOURCE_CHAR_CAP:
        return [code_for_ai(node, outline=True) for node, _ in files]
    return [code for _, code in files]


def executable_code_only(source: str) -> str:
    """Return source without comments, docstrings or other bare string statements.

    Raises SyntaxError if the source cannot be parsed: a blind prompt must never fall back to
    unfiltered text.
    """
    tree = ast.parse(textwrap.dedent(source))
    for node in ast.walk(tree):
        for field in ("body", "orelse", "finalbody"):
            stmts = getattr(node, field, None)
            if not isinstance(stmts, list):
                continue
            kept = [s for s in stmts if not _is_bare_string(s)]
            if not kept and stmts and not isinstance(node, ast.Module):
                kept = [ast.Pass()]
            setattr(node, field, kept)
    return ast.unparse(tree)


def outline_only(source: str) -> str:
    """Return executable code with every function body replaced by `...` (for very large input)."""
    tree = ast.parse(executable_code_only(source))
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            node.body = [ast.Expr(ast.Constant(...))]
    return ast.unparse(tree)


def _is_bare_string(stmt: ast.AST) -> bool:
    return (
        isinstance(stmt, ast.Expr)
        and isinstance(stmt.value, ast.Constant)
        and isinstance(stmt.value.value, str)
    )
