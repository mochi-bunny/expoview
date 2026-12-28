"""Reads code in any language with Tree-sitter: definitions, calls, imports and comments.

Python has its own parser in revsurf.parse.walker. Every other language goes through here, using
patterns in the names of syntax nodes that most Tree-sitter grammars share. A language whose
grammar does not fit them is still read, as whole files without separate functions.
"""

from __future__ import annotations

import json
import re
import textwrap
import zlib
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

EXTENSIONS: dict[str, str] = json.loads(
    Path(__file__).with_name("languages.json").read_text(encoding="utf-8")
)

_LINE_COMMENTS: dict[str, bytes] = {
    **dict.fromkeys(
        ("bash", "fish", "powershell", "ruby", "perl", "r", "julia", "elixir", "gdscript", "nim")
        + ("starlark", "nix", "terraform", "hcl", "tcl", "graphql"),
        rb"#",
    ),
    **dict.fromkeys(("lua", "luau", "sql", "haskell", "elm", "purescript", "ada", "vhdl"), rb"--"),
    **dict.fromkeys(("clojure", "commonlisp", "elisp", "scheme", "racket", "fennel", "asm"), rb";"),
    **dict.fromkeys(("erlang", "matlab"), rb"%"),
    "fortran": rb"!",
    "vim": rb'"',
}
LISPS = {"clojure", "commonlisp", "elisp", "scheme", "racket", "fennel"}
# In these, one function is written as several clauses with the same name.
_CLAUSES = {"elixir", "erlang", "haskell", "purescript"}
# Files that hold a script inside markup.
_EMBEDDED = {"vue": "typescript", "svelte": "typescript"}
# Groovy's own grammar reads build scripts only; its classes and methods read well as Java.
_GRAMMARS = {"groovy": "java"}

_END = r"(_(declaration|definition|item|statement|decl|def|defn|clause|implementation|body|block))"
_FUNCTION = re.compile(
    r"^(async_|generator_|inline_|short_|local_|singleton_|member_|overridden_)*"
    r"(function|method|constructor|destructor|constructor_or_destructor|compact_constructor"
    r"|procedure|subroutine|subprogram|func|fun|defun|def|macro|task|init|deinit|modifier"
    r"|operator|function_or_value|proc|decl_def|value_function)" + _END + r"+$"
)
_FUNCTION_EXACT = {
    "method", "singleton_method", "defun", "function", "subroutine", "procedure", "bind",
    "fun_decl", "proc_declaration", "function_impl", "defProc", "subprogram_body",
}
_CLASS = re.compile(
    r"^(abstract_)?(class|struct|interface|trait|enum|union|record|object|protocol|contract"
    r"|library|module|actor|mixin|annotation_type|type_class|instance)"
    r"(_(declaration|definition|item|specifier|statement|def|interface|implementation))+$"
)
_CLASS_EXACT = {"class", "module", "class_interface", "class_implementation"}
_REOPENS = {"impl_item", "extension_declaration", "extension_definition", "category_implementation"}
_NAMESPACE = re.compile(
    r"(file_scoped_)?(namespace|package)_(definition|declaration|header|clause)$"
)
_CALL = re.compile(
    r"(^|_)(call|invocation)(_expression|_statement|_expr)?$"
    r"|^(new_expression|object_creation_expression|instance_expression|command|apply"
    r"|application|application_expression|exp_apply|exprCall|function_call_expr|jsx_self_closing_element|jsx_opening_element"
    r"|subroutine_call|message_expression)$"
)
_IMPORT = re.compile(
    r"^(import|preproc_include|preproc_import|use_|use$|using|include|open_|namespace_use"
    r"|library_import|mod_item|require_)"
)
_IMPORT_CALLS = {
    "require", "require_relative", "import", "source", ".", "load", "dofile", "include",
    "require_once", "include_once", "library",
}
_COMMENT = re.compile(r"comment|^(pod|documentation|docstring|heredoc_comment)$")
_BRANCH = re.compile(
    r"^(if|elif|elsif|elseif|else_if|unless|for|foreach|for_each|for_in|for_range|enhanced_for"
    r"|while|until|do|repeat|loop|catch|rescue|except|guard|conditional|ternary|case|when"
    r"|switch_case|switch_entry|switch_label|match_arm|match_block|when_entry|expression_case"
    r"|type_case|communication_case)(_(statement|expression|clause|modifier|item|section))*$"
)
_LOGIC = {"&&", "||", "and", "or", "??", "andalso", "orelse"}
_LITERALS = {
    "arrow_function", "function_expression", "function", "generator_function",
    "function_definition", "anonymous_function", "lambda_literal", "fn_expression",
}
_BINDING = re.compile(r"declarator|assignment|pair|field|property|binding|binary_operator")
_WRAPPERS = {"expression_list", "parenthesized_expression", "as_expression", "satisfies_expression"}
_BODY = re.compile(r"body|block|compound_statement|declaration_list")
_IDENTIFIER = re.compile(
    r"identifier|^(name|word|constant|alias|variable|symbol|sym_lit|sym_name"
    r"|atom|function_name|value_name)$",
    re.I,
)


class LanguagePackMissingError(RuntimeError):
    """The package that reads languages other than Python is not installed."""


@dataclass(frozen=True)
class SourceFacts:
    """What is known about a piece of code from its syntax tree."""

    code: str  # without comments, the only text a blind agent may see
    outline: str  # `code` with function bodies replaced by `...`
    complexity: int = 1
    shape: str = ""  # one character per token, with variable names made equal


@dataclass
class Definition:
    kind: str  # "function" or "class"
    name: str  # full name inside the file, such as Basket.add
    start: int
    end: int
    body: tuple[int, int] | None
    calls: list[tuple[str, ...]] = field(default_factory=list)


@dataclass
class SourceFile:
    lang: str
    data: bytes
    definitions: list[Definition]
    imports: list[str]
    aliases: dict[str, tuple[str, str]]  # local name -> (import path, name there or "*")
    namespaces: list[str]
    calls: list[tuple[str, ...]]  # calls outside every function
    _comments: list[tuple[int, int]]
    _roots: list[Any]

    def line_of(self, offset: int) -> int:
        return self.data.count(b"\n", 0, offset) + 1

    def text(self, start: int, end: int) -> str:
        """The original source, from the start of its first line."""
        return _dedent(self.data[self._line_start(start) : end].decode("utf-8", "replace"))

    def facts(self, start: int = 0, end: int | None = None) -> SourceFacts:
        stop = len(self.data) if end is None else end
        begin = self._line_start(start)
        cuts = [(a, b, b"") for a, b in self._comments if a < stop and b > begin]
        bodies = [
            (d.body[0], d.body[1], b"...")
            for d in self.definitions
            if d.kind == "function" and d.body and begin <= d.body[0] and d.body[1] <= stop
        ]
        complexity, shape = self._measure(start, stop)
        return SourceFacts(
            code=self._without(begin, stop, cuts),
            outline=self._without(begin, stop, cuts + bodies),
            complexity=complexity,
            shape=shape,
        )

    def _line_start(self, offset: int) -> int:
        begin = self.data.rfind(b"\n", 0, offset) + 1
        return begin if not self.data[begin:offset].strip() else offset

    def _without(self, start: int, end: int, cuts: list[tuple[int, int, bytes]]) -> str:
        out: list[bytes] = []
        at = start
        for a, b, replacement in sorted(cuts, key=lambda c: (c[0], -c[1])):
            if b <= at:
                continue  # inside a part that is already gone
            out += [self.data[at : max(a, at)], replacement or b" "]
            at = b
            if self.data[a:b].endswith(b"\n"):
                at -= 1  # some grammars count the line break as part of the comment
        out.append(self.data[at:end])
        text = b"".join(out).decode("utf-8", "replace")
        return _dedent("\n".join(line.rstrip() for line in text.splitlines() if line.strip()))

    def _measure(self, start: int, end: int) -> tuple[int, str]:
        complexity, shape = 1, []
        for root in self._roots:
            stack = [root]
            while stack:
                node = stack.pop()
                if node.end_byte <= start or node.start_byte >= end or _is_comment(node):
                    continue
                if start <= node.start_byte and node.end_byte <= end:
                    if node.is_named:
                        complexity += bool(_BRANCH.match(node.type))
                    else:
                        complexity += node.type in _LOGIC
                    if not node.child_count and self.data[node.start_byte : node.end_byte].strip():
                        plain = node.type in ("identifier", "simple_identifier", "variable_name")
                        token = b"v" if plain else self.data[node.start_byte : node.end_byte]
                        shape.append(chr(0x4E00 + zlib.crc32(token) % 20000))
                stack.extend(reversed(node.children))
        return complexity, "".join(shape)


def language_of(path: str, text: str = "") -> str:
    """The language of a file from its extension, or an empty string if it is not known code."""
    name = path.rsplit("/", 1)[-1].lower()
    if name.endswith((".d.ts", ".min.js")):
        return ""
    lang = EXTENSIONS.get(f".{name.rsplit('.', 1)[-1]}", "") if "." in name else ""
    objective_c = re.search(r"^\s*[@#](import|interface|implementation)", text, re.M)
    if lang == "objc" and text and not objective_c:
        return "matlab" if name.endswith(".m") else lang
    return lang


@cache
def _parser(lang: str) -> Any:
    try:
        from tree_sitter_language_pack import get_parser
    except ImportError as exc:
        raise LanguagePackMissingError(
            "Reading languages other than Python needs the tree-sitter-language-pack package."
        ) from exc
    return get_parser(_GRAMMARS.get(lang, lang))  # type: ignore[arg-type]


def read_source(text: str, lang: str) -> SourceFile:
    """Parse one file. Code with syntax errors is still read as far as possible."""
    data = text.encode("utf-8")
    roots = [_parser(lang).parse(data).root_node]
    code_lang = lang
    if lang in _EMBEDDED:
        code_lang = _EMBEDDED[lang]
        script = bytearray(re.sub(rb"[^\n]", b" ", data))
        for m in re.finditer(rb"<script\b[^>]*>(.*?)</script>", data, re.S | re.I):
            script[m.start(1) : m.end(1)] = m[1]
        roots.append(_parser(code_lang).parse(bytes(script)).root_node)
    reader = _Reader(data, code_lang)
    comments: list[tuple[int, int]] = []
    for root in roots:
        comments += _comments(root, data, code_lang)
        if root.has_error:
            comments += _unparsed_comments(data, code_lang)
    if lang in _EMBEDDED:
        for m in re.finditer(rb"<style\b[^>]*>.*?</style>", data, re.S | re.I):
            comments.append(m.span())  # styling is not behaviour
    reader.read(roots[-1])
    return SourceFile(
        lang=lang,
        data=data,
        definitions=reader.finish(),
        imports=list(dict.fromkeys(reader.imports)),
        aliases=reader.aliases,
        namespaces=reader.namespaces,
        calls=reader.top_calls,
        _comments=comments,
        _roots=roots[-1:],
    )


def _unparsed_comments(data: bytes, lang: str) -> list[tuple[int, int]]:
    """Comments found by their markers alone, for a file the grammar could not fully read.

    This can also remove a piece of text that only looks like a comment. That is the safe mistake:
    a comment that stays could tell a blind agent what the code is meant to do.
    """
    marker = _LINE_COMMENTS.get(lang, rb"//")
    patterns = [rb"(?m)(?:^|(?<=\s))" + marker + rb"(?![!{])[^\n]*"]
    if marker == rb"//":
        patterns.append(rb"(?s)/\*.*?\*/")
    return [m.span() for pattern in patterns for m in re.finditer(pattern, data)]


def _dedent(text: str) -> str:
    return textwrap.dedent(text.replace("\t", "    ")).strip("\n")


def _is_comment(node: Any) -> bool:
    return bool(node.is_named and _COMMENT.search(node.type))


def _comments(root: Any, data: bytes, lang: str) -> list[tuple[int, int]]:
    """Ranges of comments, and of strings that only document the code."""
    found: list[tuple[int, int]] = []
    stack = [root]
    while stack:
        node = stack.pop()
        if _is_comment(node) or _documents(node, data, lang):
            found.append((node.start_byte, node.end_byte))
        else:
            stack.extend(node.children)
    return found


def _documents(node: Any, data: bytes, lang: str) -> bool:
    if lang == "elixir":
        text = data[node.start_byte : node.start_byte + 12]
        return node.type == "unary_operator" and bool(re.match(rb"@(module|type)?doc\b", text))
    if "str" not in node.type or node.parent is None or not node.is_named:
        return False
    parent = node.parent
    if lang in LISPS:
        text = data[parent.start_byte : parent.start_byte + 16]
        last = parent.named_children[-1] == node
        if re.match(rb"\((defn-?|defun|defmacro|defmethod|defmulti|defsubst)\s", text):
            return not last  # (defn name "text" [args] ...)
        if lang == "clojure":
            return text.startswith(b"(def ") and not last
        return bool(re.match(rb"\((defvar|defparameter|defconst|defcustom)\s", text)) and (
            node in parent.named_children[3:]
        )
    if parent.type == "expression_statement":
        text = data[node.start_byte : node.end_byte]
        return parent.named_child_count == 1 and b"use strict" not in text
    top = ("source_file", "program", "module", "body", "block", "macrocall_expression")
    return lang in ("julia", "gdscript", "starlark") and parent.type in top


class _Reader:
    def __init__(self, data: bytes, lang: str) -> None:
        self.data = data
        self.lang = lang
        self.found: list[Definition] = []
        self.imports: list[str] = []
        self.aliases: dict[str, tuple[str, str]] = {}
        self.namespaces: list[str] = []
        self.top_calls: list[tuple[str, ...]] = []

    def _text(self, node: Any) -> str:
        return str(self.data[node.start_byte : node.end_byte].decode("utf-8", "replace"))

    def read(self, root: Any) -> None:
        # (node, name of the class around it, function around it)
        stack: list[tuple[Any, str, Definition | None]] = [(root, "", None)]
        while stack:
            node, owner, inside = stack.pop()
            if _is_comment(node):
                continue
            if inside is None and self.found and self.found[-1].kind == "function":
                # A body that sits next to its signature is outside the signature's node.
                last = self.found[-1]
                inside = last if last.start <= node.start_byte < last.end else None
            if inside is None and node.is_named:
                definition = self._definition(node, owner)
                if definition is not None:
                    self.found.append(definition)
                    if definition.kind == "class":
                        owner = definition.name
                    else:
                        inside = definition
                elif node.type in _REOPENS:
                    owner = self._reopened(node) or owner
                elif _NAMESPACE.match(node.type):
                    name = re.sub(r"^\s*(namespace|package)\s+", "", self._text(node))
                    self.namespaces.append(re.split(r"[\s;{]", name, maxsplit=1)[0])
                elif node.type == "mod_item" and self._name(node) in ("tests", "test"):
                    continue  # Rust keeps its tests in the same file
            if node.is_named and self._import(node):
                continue
            if node.is_named and (_CALL.search(node.type) or self._is_form(node)):
                call = self._callee(node)
                if call and not (len(call) == 1 and call[0].startswith("def")):
                    (inside.calls if inside else self.top_calls).append(call)
            stack.extend((child, owner, inside) for child in reversed(node.children))

    def finish(self) -> list[Definition]:
        """Definitions in order, each with a name that is unique even if letter case is ignored."""
        self.found.sort(key=lambda d: (d.start, -d.end))
        merged: list[Definition] = []
        for d in self.found:
            last = merged[-1] if merged else None
            if self.lang in _CLAUSES and last and last.name == d.name and last.kind == d.kind:
                last.end, last.body = d.end, None
                last.calls += d.calls
            else:
                merged.append(d)
        used: set[str] = set()
        for d in merged:
            name, n = d.name, 2
            while name in used:
                name, n = f"{d.name}~{n}", n + 1
            used.add(name)
            d.name = name
            if self.lang in ("dart", "zig") and d.kind == "function" and d.body:
                # These grammars have no node for a call.
                body = self.data[slice(*d.body)].decode("utf-8", "replace")
                d.calls += [_name_parts(m) for m in re.findall(r"([A-Za-z_][\w.]*)\s*\(", body)]
        return merged

    # ----- definitions -----

    def _definition(self, node: Any, owner: str) -> Definition | None:
        if self.lang == "elixir":
            return self._elixir(node, owner)
        if self.lang in LISPS and node.type in ("list_lit", "list"):
            return self._lisp(node)
        if _CLASS.match(node.type) or node.type in _CLASS_EXACT or self._is_go_type(node):
            name = self._name(node)
            whole = self._is_go_type(node) or node.type == "struct_item"
            if not name or not (whole or self._body(node)):
                return None
            return self._make("class", node, name, owner)
        literal = self._bound_literal(node)
        if literal is not None:
            target, name = literal
            start = node
            parent = node.parent
            declaration = r"(lexical|variable|local)_declaration$"
            if parent is not None and re.match(declaration, parent.type):
                start = parent if parent.named_child_count == 1 else node
            made = self._make("function", start, name, owner)
            if made:
                made.body = self._body(target)
            return made
        if self._is_equation(node):
            return self._make("function", node, self._name(node), owner)
        body = node.next_named_sibling
        if (
            (node.type.endswith("_signature") or node.type == "FnProto")
            and body is not None
            and body.type in ("function_body", "Block")  # next to the signature in Dart and Zig
            and node.parent.type != "method_signature"
        ):
            made = self._make("function", node, self._name(node), owner)
            if made:
                made.end, made.body = body.end_byte, (body.start_byte, body.end_byte)
            return made
        if not (_FUNCTION.match(node.type) or node.type in _FUNCTION_EXACT):
            return None
        if self.lang == "r":
            return None  # named only by what it is assigned to
        if self.lang == "haskell" and node.child_by_field_name("name") is None:
            return None  # a function type, not a function
        name = self._name(node)
        body_range = self._body(node)
        whole = node.type in ("subprogram_body", "subroutine", "function") or self.lang in LISPS
        if body_range is None and not whole and self._text(node).rstrip().endswith((";", ")")):
            return None  # a declaration without code
        return self._make("function", node, name, self._receiver(node) or owner)

    def _make(self, kind: str, node: Any, name: str, owner: str) -> Definition | None:
        name = _clean_name(name)
        if not name:
            return None
        full = name if not owner or name.startswith(f"{owner}.") else f"{owner}.{name}"
        return Definition(kind, full, node.start_byte, node.end_byte, self._body(node))

    def _is_equation(self, node: Any) -> bool:
        """Functions written as equations, such as `add x y = x + y`."""
        children = {c.type for c in node.named_children}
        if self.lang == "ocaml":
            return bool(node.type == "let_binding" and "parameter" in children)
        if self.lang == "elm":
            return bool(node.type == "value_declaration")
        if self.lang == "julia" and node.type == "assignment":
            return bool(node.named_children[0].type == "call_expression")
        return False

    def _is_go_type(self, node: Any) -> bool:
        kind = node.child_by_field_name("type") if node.type == "type_spec" else None
        return kind is not None and kind.type in ("struct_type", "interface_type")

    def _body(self, node: Any) -> tuple[int, int] | None:
        body = node.child_by_field_name("body")
        if body is None:
            body = next((c for c in node.named_children if _BODY.search(c.type)), None)
        return (body.start_byte, body.end_byte) if body is not None else None

    def _name(self, node: Any) -> str:
        """The declared name, following C-style declarators inwards."""
        for _ in range(8):
            inner = node.child_by_field_name("declarator")
            if inner is None:
                break
            node = inner
        if node.type == "qualified_identifier":
            return self._text(node)
        named = node.child_by_field_name("name") or node.child_by_field_name("function_name")
        if named is None and node.type.endswith("declarator"):
            named = next((c for c in node.named_children if "identifier" in c.type), None)
        if named is None and "identifier" in node.type:
            named = node
        if named is None:
            named = next((c for c in node.named_children if _IDENTIFIER.search(c.type)), None)
        if named is None:
            for child in node.named_children:
                if re.search(
                    r"signature|header|heading|declaration|prototype|binding|clause|spec|statement"
                    r"|declProc|function_declaration_left|call_expression",
                    child.type,
                ):
                    return self._name(child)
            return ""
        return self._text(named)

    def _receiver(self, node: Any) -> str:
        receiver = node.child_by_field_name("receiver")
        if receiver is None or self.lang != "go":
            return ""
        names = re.findall(r"\w+", self._text(receiver).split("[")[0])
        return names[-1] if names else ""

    def _reopened(self, node: Any) -> str:
        target = node.child_by_field_name("type") or node.child_by_field_name("name")
        text = self._text(target) if target is not None else self._name(node)
        return _clean_name(re.split(r"[<(\s]", text.strip(), maxsplit=1)[0])

    def _bound_literal(self, node: Any) -> tuple[Any, str] | None:
        """A function assigned to a name, such as `const add = (a, b) => a + b`."""
        if not _BINDING.search(node.type) or node.named_child_count < 2:
            return None
        fields = [node.child_by_field_name(f) for f in ("value", "right", "rhs")]
        value = next((f for f in fields if f is not None), node.named_children[-1])
        while value.type in _WRAPPERS and value.named_child_count:
            value = value.named_children[0]
        if value.type == "call_expression":  # memo(() => ...), debounce(function () ...)
            args = value.child_by_field_name("arguments")
            first = args.named_children[0] if args is not None and args.named_child_count else None
            value = first if first is not None else value
        if value.type not in _LITERALS:
            return None
        fields = [node.child_by_field_name(f) for f in ("name", "left", "lhs", "key", "pattern")]
        name = next((f for f in fields if f is not None), node.named_children[0])
        text = re.sub(r"^(module\.)?exports\.|^this\.|^window\.", "", self._text(name))
        return value, text.replace(".prototype.", ".")

    def _elixir(self, node: Any, owner: str) -> Definition | None:
        target = node.child_by_field_name("target") if node.type == "call" else None
        word = self._text(target) if target is not None else ""
        if word not in ("defmodule", "defprotocol", "def", "defp", "defmacro", "defmacrop"):
            return None
        head = next((c for c in node.named_children if c.type == "arguments"), None)
        if head is None or not head.named_child_count:
            return None
        text = re.match(r"[\w.?!]+", self._text(head.named_children[0]))
        kind = "class" if word in ("defmodule", "defprotocol") else "function"
        return self._make(kind, node, text[0] if text else "", owner)

    def _lisp(self, node: Any) -> Definition | None:
        items = node.named_children
        if len(items) < 3:
            return None
        word = self._text(items[0])
        target = items[1]
        if word == "define" and target.type in ("list", "list_lit") and target.named_child_count:
            target = target.named_children[0]
        elif not re.match(r"(defn-?|defun|defmacro|defmethod|defmulti|fn|define-\w+)$", word):
            return None
        return self._make("function", node, self._text(target), "")

    # ----- calls and imports -----

    def _is_form(self, node: Any) -> bool:
        return self.lang in LISPS and node.type in ("list", "list_lit")

    def _callee(self, node: Any) -> tuple[str, ...]:
        def first(*names: str) -> Any:
            return next(
                (c for c in map(node.child_by_field_name, names) if c is not None), None
            )

        name = first("function", "method", "constructor", "name", "type", "target")
        name = name or first("selector", "entity")
        if name is None:
            name = node.named_children[0] if node.named_child_count else None
        if name is None:
            return ()
        text = self._text(name)
        holder = first("object", "receiver", "operand", "scope")
        if holder is not None and holder != name:
            text = f"{self._text(holder)}.{text}"
        if len(text) > 200:
            return ()
        if text in _IMPORT_CALLS:
            quoted = re.search(r"""["'`]([^"'`]+)["'`]""", self._text(node)[:300])
            words = self._text(node).split()
            if quoted:
                self._add_import(quoted[1], node)
            elif self.lang in ("bash", "fish") and len(words) > 1:
                self.imports.append(words[1])
            return ()
        return _name_parts(text)

    def _import(self, node: Any) -> bool:
        source = node.child_by_field_name("source")
        exported = node.type == "export_statement" and source is not None
        if not exported and not _IMPORT.match(node.type):
            return False
        if node.type == "mod_item" and self._body(node):
            return False
        text = self._text(node)
        quoted = re.findall(r"""["'`<]([^"'`<>\n]+)["'`>]""", text)
        if quoted and self.lang not in ("java", "kotlin", "scala", "csharp", "rust"):
            for spec in quoted:
                self._add_import(spec, node)
            return True
        text = re.sub(
            r"^\s*(pub(\([^)]*\))?\s+)?(global\s+)?\w+\s+((static|qualified|function)\s+)?",
            "",
            text,
        )
        text = text.strip().rstrip(";")
        before, brace, inner = text.partition("{")
        names = inner.rstrip("} ").split(",") if brace else [""]
        for item in names:
            spec = re.split(r"\s+as\s+|\s*=>|[\s(]", (before + item.strip()).strip(), maxsplit=1)[0]
            if spec:
                self.imports.append(spec)
        return True

    def _add_import(self, spec: str, node: Any) -> None:
        self.imports.append(spec)
        if self.lang not in ("javascript", "typescript", "tsx"):
            return
        statement = node
        while statement.parent is not None and not re.search(
            r"declarator|import_statement|export_statement", statement.type
        ):
            statement = statement.parent
        text = self._text(statement)[:4000]
        head = re.split(r"\bfrom\b|=", text, maxsplit=1)[0] if "{" not in text else text
        named = re.search(r"\{([^}]*)\}", text.split("(")[0] if "require" in text else text)
        for part in (named[1].split(",") if named else []):
            words = re.findall(r"[\w$]+", re.sub(r"\btype\s+", "", part))
            if words:
                self.aliases[words[-1]] = (spec, words[0])
        whole = re.search(r"\*\s+as\s+([\w$]+)", text)
        if whole:
            self.aliases[whole[1]] = (spec, "*")
        single = re.match(r"(?:import\s+(?:type\s+)?)?([\w$]+)\s*(?:,|\s+from\b|=|$)", head)
        if single and single[1] not in ("import", "export", "type"):
            self.aliases[single[1]] = (spec, "*")


def _name_parts(text: str) -> tuple[str, ...]:
    text = re.sub(r"<[^<>]*>", "", text)
    text = re.sub(r"::|->|\?\.|!\.|\\|:", ".", text)
    parts = [p.strip().lstrip("$@&*") for p in text.split(".")]
    known = [p for p in parts if p]
    if not known or not re.fullmatch(r"[\w?!\-+*/<>=]+", known[-1]):
        return ()
    if all(re.fullmatch(r"[\w?!\-+*/<>=]+", p) for p in known):
        return tuple(known)
    return ("?", known[-1])  # called on the result of something else


def _clean_name(name: str) -> str:
    name = re.sub(r"<.*>|\s*\(.*", "", name.strip(), flags=re.S) if "operator" not in name else name
    name = re.sub(r"::|\\", ".", name.strip().strip("\"'`$@*&"))
    name = re.sub(r"[\s:/|\"'`<>*?\\]+", "_", name).strip(".")
    return name[:80] if re.search(r"\w", name) else ""


def iter_languages() -> Iterator[str]:
    yield from sorted(set(EXTENSIONS.values()) | {"matlab"})
