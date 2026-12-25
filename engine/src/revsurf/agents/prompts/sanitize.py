"""Reduce Python source to executable code so prose cannot leak intent to a blind agent."""

from __future__ import annotations

import ast
import textwrap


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
