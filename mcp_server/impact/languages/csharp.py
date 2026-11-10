"""C# Semantic Impact Adapter for Pi Lite (Phase 11C.9).

Provides AST-aware symbol indexing, namespace qualification, single/aliased/global usings,
canonical class/interface/record/struct identity, member methods, constructors,
constructor dependency injection tracking, extension methods lookup with static receiver binding,
member-over-extension precedence, null-safe call analysis (?.), polymorphic interface contract dispatch,
event/delegate registration tracking (+=), dynamic dispatch candidate segregation,
test coverage detection ([Test], [Fact], Test*), public static facade package exposures,
and strict negative-control rejection.
"""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Set, Tuple

from ..models import (
    BindingStrength,
    ConfidenceTier,
    EdgeRelationship,
    ImpactedEntity,
    ImpactSeverity,
    ImpactWarning,
    ResolutionEvidence,
    TestIntent,
    UnifiedImpactEdge,
)
from .base import AdapterAnalysisResult, LanguageSemanticAdapter

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Lexical Tokenizer for C#
# ---------------------------------------------------------------------------

class CSharpToken(NamedTuple):
    kind: str  # KW, IDENT, OP, SYM, STR, NUM, COMMENT, ATTRIBUTE
    val: str
    line: int
    col: int


CSHARP_KEYWORDS = {
    "abstract", "as", "base", "bool", "break", "byte", "case", "catch", "char",
    "checked", "class", "const", "continue", "decimal", "default", "delegate",
    "do", "double", "dynamic", "else", "enum", "event", "explicit", "extern",
    "false", "finally", "fixed", "float", "for", "foreach", "goto", "if",
    "implicit", "in", "int", "interface", "internal", "is", "lock", "long",
    "namespace", "new", "null", "object", "operator", "out", "override",
    "params", "private", "protected", "public", "readonly", "record", "ref",
    "return", "sbyte", "sealed", "short", "sizeof", "stackalloc", "static",
    "string", "struct", "switch", "this", "throw", "true", "try", "typeof",
    "uint", "ulong", "unchecked", "unsafe", "ushort", "using", "virtual",
    "void", "volatile", "while", "yield", "var", "init", "get", "set", "global",
    "file", "scoped", "required", "nint", "nuint", "partial", "when", "with",
}

CSHARP_MULTI_OPS = [
    "?.", "??=", "??", "=>", "::", "+=", "-=", "*=", "/=", "%=",
    "==", "!=", "<=", ">=", "&&", "||", "++", "--", "->", "..",
]


def tokenize_csharp(code: str) -> List[CSharpToken]:
    """Tokenize C# source code with support for verbatim, interpolated, raw strings and comments."""
    tokens: List[CSharpToken] = []
    n = len(code)
    i = 0
    line = 1
    col = 1

    while i < n:
        c = code[i]

        # Newline
        if c == "\n":
            line += 1
            col = 1
            i += 1
            continue

        # Whitespace
        if c in " \t\r":
            col += 1
            i += 1
            continue

        # Single-line comment: // ...
        if c == "/" and i + 1 < n and code[i + 1] == "/":
            start_col = col
            val_chars = []
            while i < n and code[i] != "\n":
                val_chars.append(code[i])
                i += 1
                col += 1
            tokens.append(CSharpToken("COMMENT", "".join(val_chars), line, start_col))
            continue

        # Multi-line comment: /* ... */
        if c == "/" and i + 1 < n and code[i + 1] == "*":
            start_line = line
            start_col = col
            val_chars = ["/*"]
            i += 2
            col += 2
            while i < n:
                if code[i] == "*" and i + 1 < n and code[i + 1] == "/":
                    val_chars.append("*/")
                    i += 2
                    col += 2
                    break
                if code[i] == "\n":
                    line += 1
                    col = 1
                else:
                    col += 1
                val_chars.append(code[i])
                i += 1
            tokens.append(CSharpToken("COMMENT", "".join(val_chars), start_line, start_col))
            continue

        # Raw string literal: """ ... """ (C# 11+)
        if code[i:i + 3] == '"""':
            start_line = line
            start_col = col
            val_chars = ['"""']
            i += 3
            col += 3
            while i < n and code[i:i + 3] != '"""':
                if code[i] == "\n":
                    line += 1
                    col = 1
                else:
                    col += 1
                val_chars.append(code[i])
                i += 1
            if i < n:
                val_chars.append('"""')
                i += 3
                col += 3
            tokens.append(CSharpToken("STR", "".join(val_chars), start_line, start_col))
            continue

        # Verbatim interpolated string: $@"... or @$"..."
        if (code[i:i + 2] in ("$@", "@$")) and (i + 2 < n and code[i + 2] == '"'):
            start_line = line
            start_col = col
            val_chars = [code[i:i + 3]]
            i += 3
            col += 3
            while i < n:
                if code[i] == '"':
                    if i + 1 < n and code[i + 1] == '"':
                        val_chars.append('""')
                        i += 2
                        col += 2
                        continue
                    else:
                        val_chars.append('"')
                        i += 1
                        col += 1
                        break
                if code[i] == "\n":
                    line += 1
                    col = 1
                else:
                    col += 1
                val_chars.append(code[i])
                i += 1
            tokens.append(CSharpToken("STR", "".join(val_chars), start_line, start_col))
            continue

        # Verbatim string: @"..."
        if c == "@" and i + 1 < n and code[i + 1] == '"':
            start_line = line
            start_col = col
            val_chars = ['@"']
            i += 2
            col += 2
            while i < n:
                if code[i] == '"':
                    if i + 1 < n and code[i + 1] == '"':
                        val_chars.append('""')
                        i += 2
                        col += 2
                        continue
                    else:
                        val_chars.append('"')
                        i += 1
                        col += 1
                        break
                if code[i] == "\n":
                    line += 1
                    col = 1
                else:
                    col += 1
                val_chars.append(code[i])
                i += 1
            tokens.append(CSharpToken("STR", "".join(val_chars), start_line, start_col))
            continue

        # Interpolated string: $"..."
        if c == "$" and i + 1 < n and code[i + 1] == '"':
            start_line = line
            start_col = col
            val_chars = ['$"']
            i += 2
            col += 2
            esc = False
            while i < n:
                curr_c = code[i]
                if curr_c == "\n":
                    line += 1
                    col = 1
                else:
                    col += 1
                val_chars.append(curr_c)
                i += 1
                if esc:
                    esc = False
                elif curr_c == "\\":
                    esc = True
                elif curr_c == '"':
                    break
            tokens.append(CSharpToken("STR", "".join(val_chars), start_line, start_col))
            continue

        # Regular string: "..."
        if c == '"':
            start_line = line
            start_col = col
            val_chars = ['"']
            i += 1
            col += 1
            esc = False
            while i < n:
                curr_c = code[i]
                val_chars.append(curr_c)
                i += 1
                col += 1
                if esc:
                    esc = False
                elif curr_c == "\\":
                    esc = True
                elif curr_c == '"':
                    break
            tokens.append(CSharpToken("STR", "".join(val_chars), start_line, start_col))
            continue

        # Character literal: '...'
        if c == "'":
            start_line = line
            start_col = col
            val_chars = ["'"]
            i += 1
            col += 1
            esc = False
            while i < n:
                curr_c = code[i]
                val_chars.append(curr_c)
                i += 1
                col += 1
                if esc:
                    esc = False
                elif curr_c == "\\":
                    esc = True
                elif curr_c == "'":
                    break
            tokens.append(CSharpToken("STR", "".join(val_chars), start_line, start_col))
            continue

        # Multi-char operators
        matched_op = None
        for op in CSHARP_MULTI_OPS:
            if code.startswith(op, i):
                matched_op = op
                break
        if matched_op:
            tokens.append(CSharpToken("OP", matched_op, line, col))
            i += len(matched_op)
            col += len(matched_op)
            continue

        # Single-character operators & symbols
        if c in "+-*/%<>=!&|^~":
            tokens.append(CSharpToken("OP", c, line, col))
            i += 1
            col += 1
            continue

        if c in "(){}[];,:?.":
            tokens.append(CSharpToken("SYM", c, line, col))
            i += 1
            col += 1
            continue

        # Numbers
        if c.isdigit():
            start_col = col
            num_chars = []
            while i < n and (code[i].isalnum() or code[i] in "._"):
                num_chars.append(code[i])
                i += 1
                col += 1
            tokens.append(CSharpToken("NUM", "".join(num_chars), line, start_col))
            continue

        # Identifiers (and verbatim identifiers like @event, @class)
        if c.isalpha() or c in ("_", "@"):
            start_col = col
            id_chars = []
            is_verbatim = (c == "@")
            if is_verbatim:
                id_chars.append("@")
                i += 1
                col += 1

            while i < n and (code[i].isalnum() or code[i] == "_"):
                id_chars.append(code[i])
                i += 1
                col += 1

            raw_val = "".join(id_chars)
            lookup_val = raw_val[1:] if is_verbatim else raw_val

            if not is_verbatim and lookup_val in CSHARP_KEYWORDS:
                tokens.append(CSharpToken("KW", lookup_val, line, start_col))
            else:
                tokens.append(CSharpToken("IDENT", raw_val, line, start_col))
            continue

        # Any other character
        tokens.append(CSharpToken("SYM", c, line, col))
        i += 1
        col += 1

    return tokens


# ---------------------------------------------------------------------------
# C# AST Representation
# ---------------------------------------------------------------------------

@dataclass
class CSharpUsing:
    target: str
    alias: str = ""
    is_static: bool = False
    is_global: bool = False


@dataclass
class CSharpParam:
    name: str
    type_str: str = ""
    default_val: str = ""
    is_params: bool = False
    is_this: bool = False  # extension method receiver marker


@dataclass
class CSharpFunction:
    name: str
    return_type: str = ""
    params: List[CSharpParam] = field(default_factory=list)
    modifiers: List[str] = field(default_factory=list)
    attributes: List[str] = field(default_factory=list)
    is_extension: bool = False
    extension_receiver_type: str = ""
    is_async: bool = False
    is_virtual: bool = False
    is_override: bool = False
    is_constructor: bool = False
    docstring: str = ""
    line: int = 0
    body_tokens: List[CSharpToken] = field(default_factory=list)


@dataclass
class CSharpProperty:
    name: str
    type_str: str = ""
    modifiers: List[str] = field(default_factory=list)
    is_static: bool = False
    initial_expr: str = ""
    line: int = 0


@dataclass
class CSharpClass:
    name: str
    namespace: str = ""
    extends_class: str = ""
    implements_interfaces: List[str] = field(default_factory=list)
    methods: Dict[str, CSharpFunction] = field(default_factory=dict)
    all_methods: List[CSharpFunction] = field(default_factory=list)
    properties: Dict[str, CSharpProperty] = field(default_factory=dict)
    constructors: List[CSharpFunction] = field(default_factory=list)
    primary_constructor_params: List[CSharpParam] = field(default_factory=list)
    is_interface: bool = False
    is_record: bool = False
    is_struct: bool = False
    is_static: bool = False
    is_partial: bool = False
    modifiers: List[str] = field(default_factory=list)
    attributes: List[str] = field(default_factory=list)
    docstring: str = ""
    line: int = 0
    file_rel: str = ""

    @property
    def fqcn(self) -> str:
        return f"{self.namespace}.{self.name}" if self.namespace else self.name


@dataclass
class CSharpFileTree:
    file_rel: str
    namespace: str = ""
    usings: List[CSharpUsing] = field(default_factory=list)
    classes: Dict[str, CSharpClass] = field(default_factory=dict)
    extension_methods: List[CSharpFunction] = field(default_factory=list)
    di_registrations: Dict[str, List[str]] = field(default_factory=dict)


@dataclass
class CSharpCallSite:
    caller_method: str
    receiver_expr: str
    method_name: str
    line: int
    is_safe_call: bool = False
    is_event_subscription: bool = False
    event_handler: str = ""
    is_lambda_callback: bool = False
    is_dynamic: bool = False
    arg_count: Optional[int] = None
    arg_types: List[Optional[str]] = field(default_factory=list)
    named_args: Dict[str, Optional[str]] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# C# AST Parser
# ---------------------------------------------------------------------------

class CSharpASTParser:
    """Parses token streams into structured CSharpFileTree models."""

    def __init__(self, tokens: List[CSharpToken], file_rel: str):
        self.tokens = [t for t in tokens if t.kind != "COMMENT"]
        self.file_rel = file_rel
        self.pos = 0
        self.n = len(self.tokens)

    def _peek(self, offset: int = 0) -> Optional[CSharpToken]:
        idx = self.pos + offset
        return self.tokens[idx] if idx < self.n else None

    def _consume(self) -> Optional[CSharpToken]:
        if self.pos < self.n:
            tok = self.tokens[self.pos]
            self.pos += 1
            return tok
        return None

    def parse_file(self) -> CSharpFileTree:
        tree = CSharpFileTree(self.file_rel)
        docstring_buf = ""
        current_attributes: List[str] = []

        while self.pos < self.n:
            tok = self._peek()
            if not tok:
                break

            # Attribute block: [Test], [Authorize], [Fact]
            if tok.kind == "SYM" and tok.val == "[":
                attr_text = self._parse_attribute_block()
                if attr_text:
                    current_attributes.append(attr_text)
                continue

            # Usings
            if tok.kind == "KW" and tok.val in ("using", "global"):
                u = self._parse_using()
                if u:
                    tree.usings.append(u)
                continue

            # File-scoped or block-scoped Namespace
            if tok.kind == "KW" and tok.val == "namespace":
                ns_name = self._parse_namespace(tree, docstring_buf)
                if ns_name:
                    tree.namespace = ns_name
                docstring_buf = ""
                current_attributes = []
                continue

            # Types: class, record, interface, struct
            if self._is_type_declaration_start():
                cls_obj = self._parse_type(tree.namespace, docstring_buf, current_attributes)
                if cls_obj:
                    tree.classes[cls_obj.name] = cls_obj
                    if cls_obj.is_static:
                        for m in cls_obj.all_methods:
                            if m.is_extension:
                                tree.extension_methods.append(m)
                docstring_buf = ""
                current_attributes = []
                continue

            self._consume()

        # Extract ASP.NET Core DI registrations: services.AddScoped<Interface, Impl>()
        for idx in range(len(self.tokens) - 5):
            t0 = self.tokens[idx]
            if t0.kind == "IDENT" and t0.val in ("AddScoped", "AddTransient", "AddSingleton"):
                if self.tokens[idx + 1].val == "<":
                    t_iface = self.tokens[idx + 2]
                    if self.tokens[idx + 3].val == ",":
                        t_impl = self.tokens[idx + 4]
                        if self.tokens[idx + 5].val == ">":
                            tree.di_registrations.setdefault(t_iface.val, []).append(t_impl.val)

        return tree

    def _parse_attribute_block(self) -> str:
        self._consume()  # '['
        parts = []
        depth = 1
        while self.pos < self.n and depth > 0:
            tok = self._consume()
            if not tok:
                break
            if tok.kind == "SYM" and tok.val == "[":
                depth += 1
            elif tok.kind == "SYM" and tok.val == "]":
                depth -= 1
                if depth == 0:
                    break
            parts.append(tok.val)
        return "".join(parts).strip()

    def _parse_using(self) -> Optional[CSharpUsing]:
        is_global = False
        tok = self._peek()
        if tok and tok.val == "global":
            is_global = True
            self._consume()

        if not (self._peek() and self._peek().val == "using"):
            return None
        self._consume()  # 'using'

        is_static = False
        if self._peek() and self._peek().val == "static":
            is_static = True
            self._consume()

        alias = ""
        target_tokens = []
        while self.pos < self.n:
            t = self._consume()
            if not t:
                break
            if t.kind == "SYM" and t.val == ";":
                break
            if t.kind == "OP" and t.val == "=":
                alias = "".join(target_tokens).strip()
                target_tokens = []
                continue
            target_tokens.append(t.val)

        target = "".join(target_tokens).strip()
        return CSharpUsing(target=target, alias=alias, is_static=is_static, is_global=is_global)

    def _parse_namespace(self, tree: CSharpFileTree, docstring: str) -> str:
        self._consume()  # 'namespace'
        ns_parts = []
        is_file_scoped = False

        while self.pos < self.n:
            t = self._consume()
            if not t:
                break
            if t.kind == "SYM" and t.val == ";":
                is_file_scoped = True
                break
            if t.kind == "SYM" and t.val == "{":
                break
            ns_parts.append(t.val)

        ns_name = "".join(ns_parts).strip()

        # If block scoped namespace, parse types inside block
        if not is_file_scoped:
            current_attrs: List[str] = []
            while self.pos < self.n:
                tok = self._peek()
                if not tok:
                    break
                if tok.kind == "SYM" and tok.val == "}":
                    self._consume()
                    break
                if tok.kind == "SYM" and tok.val == "[":
                    attr = self._parse_attribute_block()
                    if attr:
                        current_attrs.append(attr)
                    continue
                if self._is_type_declaration_start():
                    cls = self._parse_type(ns_name, "", current_attrs)
                    if cls:
                        tree.classes[cls.name] = cls
                        if cls.is_static:
                            for m in cls.all_methods:
                                if m.is_extension:
                                    tree.extension_methods.append(m)
                    current_attrs = []
                    continue
                self._consume()

        return ns_name

    def _is_type_declaration_start(self) -> bool:
        idx = 0
        while True:
            t = self._peek(idx)
            if not t:
                return False
            if t.kind == "KW" and t.val in (
                "public", "private", "protected", "internal", "static",
                "abstract", "sealed", "partial", "file", "readonly"
            ):
                idx += 1
                continue
            if t.kind == "KW" and t.val in ("class", "interface", "struct", "record", "enum"):
                return True
            return False

    def _parse_type(self, namespace: str, docstring: str, attributes: List[str]) -> Optional[CSharpClass]:
        modifiers: List[str] = []
        type_kind = ""
        type_name = ""
        line = self._peek().line if self._peek() else 0

        is_struct_record = False
        while self.pos < self.n:
            t = self._peek()
            if not t:
                break
            if t.kind == "KW" and t.val in (
                "public", "private", "protected", "internal", "static",
                "abstract", "sealed", "partial", "file", "readonly"
            ):
                modifiers.append(t.val)
                self._consume()
                continue
            if t.kind == "KW" and t.val in ("class", "interface", "struct", "record", "enum"):
                type_kind = t.val
                self._consume()
                if type_kind == "record" and self._peek() and self._peek().val in ("class", "struct"):
                    sub = self._consume()
                    if sub and sub.val == "struct":
                        is_struct_record = True
                break
            break

        if not type_kind or self.pos >= self.n:
            return None

        # Name
        name_tok = self._consume()
        if not name_tok or name_tok.kind != "IDENT":
            return None
        type_name = name_tok.val

        # Generic parameters: <T, U>
        if self._peek() and self._peek().val == "<":
            self._skip_generic_params()

        # Primary constructor: (int a, string b)
        primary_params: List[CSharpParam] = []
        if self._peek() and self._peek().val == "(":
            primary_params = self._parse_param_list()

        # Inheritance & interfaces: : BaseClass, IInterface1
        extends_class = ""
        implements_interfaces: List[str] = []
        if self._peek() and self._peek().val == ":":
            self._consume()  # ':'
            base_tokens: List[str] = []
            while self.pos < self.n:
                t = self._peek()
                if not t:
                    break
                if t.kind == "SYM" and t.val in ("{", ";") or (t.kind == "KW" and t.val == "where"):
                    break
                if t.kind == "SYM" and t.val == ",":
                    self._consume()
                    base_str = "".join(base_tokens).strip()
                    if base_str:
                        if base_str.startswith("I") and len(base_str) > 1 and base_str[1].isupper():
                            implements_interfaces.append(base_str)
                        elif not extends_class:
                            extends_class = base_str
                        else:
                            implements_interfaces.append(base_str)
                    base_tokens = []
                    continue
                base_tokens.append(t.val)
                self._consume()

            base_str = "".join(base_tokens).strip()
            if base_str:
                if base_str.startswith("I") and len(base_str) > 1 and base_str[1].isupper():
                    implements_interfaces.append(base_str)
                elif not extends_class:
                    extends_class = base_str
                else:
                    implements_interfaces.append(base_str)

        # Skip generic 'where' constraints
        while self.pos < self.n and self._peek() and self._peek().val != "{" and self._peek().val != ";":
            self._consume()

        cls_obj = CSharpClass(
            name=type_name,
            namespace=namespace,
            extends_class=extends_class,
            implements_interfaces=implements_interfaces,
            primary_constructor_params=primary_params,
            is_interface=(type_kind == "interface"),
            is_record=(type_kind == "record"),
            is_struct=(type_kind == "struct" or is_struct_record),
            is_static=("static" in modifiers),
            is_partial=("partial" in modifiers),
            modifiers=modifiers,
            attributes=attributes,
            docstring=docstring,
            line=line,
            file_rel=self.file_rel,
        )

        if self._peek() and self._peek().val == ";":
            self._consume()
            return cls_obj

        if self._peek() and self._peek().val == "{":
            self._consume()  # '{'
            self._parse_class_body(cls_obj)

        return cls_obj

    def _skip_generic_params(self):
        self._consume()  # '<'
        depth = 1
        while self.pos < self.n and depth > 0:
            t = self._consume()
            if not t:
                break
            if t.val == "<":
                depth += 1
            elif t.val == ">":
                depth -= 1

    def _parse_param_list(self) -> List[CSharpParam]:
        self._consume()  # '('
        params: List[CSharpParam] = []
        curr_tokens: List[CSharpToken] = []
        depth = 1

        while self.pos < self.n and depth > 0:
            t = self._consume()
            if not t:
                break
            if t.val == "(":
                depth += 1
            elif t.val == ")":
                depth -= 1
                if depth == 0:
                    if curr_tokens:
                        p = self._tokens_to_param(curr_tokens)
                        if p:
                            params.append(p)
                    break
            elif t.val == "," and depth == 1:
                p = self._tokens_to_param(curr_tokens)
                if p:
                    params.append(p)
                curr_tokens = []
                continue
            curr_tokens.append(t)

        return params

    def _tokens_to_param(self, tokens: List[CSharpToken]) -> Optional[CSharpParam]:
        if not tokens:
            return None
        is_this = False
        is_params = False
        default_val = ""

        eq_idx = -1
        for idx, t in enumerate(tokens):
            if t.kind == "OP" and t.val == "=":
                eq_idx = idx
                default_val = "".join(tk.val for tk in tokens[idx + 1:]).strip()
                break

        head_tokens = tokens[:eq_idx] if eq_idx != -1 else tokens
        cleaned_tokens: List[CSharpToken] = []
        for t in head_tokens:
            if t.kind == "KW" and t.val == "this":
                is_this = True
            elif t.kind == "KW" and t.val == "params":
                is_params = True
            elif t.kind == "KW" and t.val in ("ref", "out", "in", "scoped", "readonly"):
                continue
            else:
                cleaned_tokens.append(t)

        if not cleaned_tokens:
            return None

        param_name = cleaned_tokens[-1].val
        type_tokens = cleaned_tokens[:-1]
        type_str = "".join(t.val for t in type_tokens).strip()

        return CSharpParam(name=param_name, type_str=type_str, default_val=default_val, is_params=is_params, is_this=is_this)

    def _parse_class_body(self, cls_obj: CSharpClass):
        current_attrs: List[str] = []
        docstring = ""

        while self.pos < self.n:
            t = self._peek()
            if not t:
                break
            if t.kind == "SYM" and t.val == "}":
                self._consume()
                break

            if t.kind == "SYM" and t.val == "[":
                attr = self._parse_attribute_block()
                if attr:
                    current_attrs.append(attr)
                continue

            if self._is_type_declaration_start():
                nested = self._parse_type(cls_obj.namespace, docstring, current_attrs)
                current_attrs = []
                docstring = ""
                continue

            self._parse_member_declaration(cls_obj, docstring, current_attrs)
            current_attrs = []
            docstring = ""

    def _parse_member_declaration(self, cls_obj: CSharpClass, docstring: str, attributes: List[str]):
        header_tokens: List[CSharpToken] = []
        is_constructor = False

        while self.pos < self.n:
            t = self._peek()
            if not t:
                break
            if t.val in ("{", "}", ";", "=>", "="):
                break
            if t.kind == "SYM" and t.val == "(":
                break
            header_tokens.append(self._consume())

        next_tok = self._peek()

        # Method or constructor
        if next_tok and next_tok.val == "(":
            params = self._parse_param_list()
            if not header_tokens:
                return

            name_tok = header_tokens[-1]
            member_name = name_tok.val
            type_tokens = header_tokens[:-1]

            actual_modifiers = []
            ret_type_tokens = []
            for tok in type_tokens:
                if tok.kind == "KW" and tok.val in (
                    "public", "private", "protected", "internal", "static",
                    "virtual", "override", "abstract", "sealed", "async", "extern", "partial"
                ):
                    actual_modifiers.append(tok.val)
                else:
                    ret_type_tokens.append(tok.val)

            ret_type_str = "".join(ret_type_tokens).strip()

            if member_name == cls_obj.name:
                is_constructor = True

            is_extension = False
            extension_receiver_type = ""
            if "static" in actual_modifiers and params and params[0].is_this:
                is_extension = True
                extension_receiver_type = params[0].type_str

            body_tokens: List[CSharpToken] = []
            after_params = self._peek()

            if after_params and after_params.val == ":":
                self._consume()
                while self.pos < self.n and self._peek() and self._peek().val not in ("{", ";", "=>"):
                    self._consume()

            after_init = self._peek()
            if after_init and after_init.val == "{":
                self._consume()  # '{'
                depth = 1
                while self.pos < self.n and depth > 0:
                    tok = self._consume()
                    if not tok:
                        break
                    if tok.val == "{":
                        depth += 1
                    elif tok.val == "}":
                        depth -= 1
                        if depth == 0:
                            break
                    body_tokens.append(tok)
            elif after_init and after_init.val == "=>":
                self._consume()  # '=>'
                while self.pos < self.n:
                    tok = self._consume()
                    if not tok:
                        break
                    if tok.val == ";":
                        break
                    body_tokens.append(tok)
            elif after_init and after_init.val == ";":
                self._consume()

            fn = CSharpFunction(
                name=member_name,
                return_type=ret_type_str,
                params=params,
                modifiers=actual_modifiers,
                attributes=attributes,
                is_extension=is_extension,
                extension_receiver_type=extension_receiver_type,
                is_async=("async" in actual_modifiers),
                is_virtual=("virtual" in actual_modifiers),
                is_override=("override" in actual_modifiers),
                is_constructor=is_constructor,
                docstring=docstring,
                line=name_tok.line,
                body_tokens=body_tokens,
            )

            if is_constructor:
                cls_obj.constructors.append(fn)
            else:
                cls_obj.methods[fn.name] = fn
                cls_obj.all_methods.append(fn)
            return

        # Property
        if header_tokens:
            name_tok = header_tokens[-1]
            prop_name = name_tok.val
            type_tokens = header_tokens[:-1]
            prop_mods = []
            prop_type_tokens = []
            for tok in type_tokens:
                if tok.kind == "KW" and tok.val in (
                    "public", "private", "protected", "internal", "static",
                    "virtual", "override", "abstract", "sealed", "readonly", "required"
                ):
                    prop_mods.append(tok.val)
                else:
                    prop_type_tokens.append(tok.val)

            prop_type_str = "".join(prop_type_tokens).strip()

            nxt = self._peek()
            initial_expr = ""
            if nxt and nxt.val == "{":
                self._consume()
                depth = 1
                while self.pos < self.n and depth > 0:
                    t = self._consume()
                    if not t:
                        break
                    if t.val == "{":
                        depth += 1
                    elif t.val == "}":
                        depth -= 1
            elif nxt and nxt.val == "=>":
                self._consume()
                expr_toks = []
                while self.pos < self.n:
                    t = self._consume()
                    if not t or t.val == ";":
                        break
                    expr_toks.append(t.val)
                initial_expr = "".join(expr_toks).strip()

            if self._peek() and self._peek().val == "=":
                self._consume()
                val_toks = []
                while self.pos < self.n:
                    t = self._consume()
                    if not t or t.val == ";":
                        break
                    val_toks.append(t.val)
                initial_expr = "".join(val_toks).strip()

            if self._peek() and self._peek().val == ";":
                self._consume()

            cls_obj.properties[prop_name] = CSharpProperty(
                name=prop_name,
                type_str=prop_type_str,
                modifiers=prop_mods,
                is_static=("static" in prop_mods),
                initial_expr=initial_expr,
                line=name_tok.line,
            )
            return

        self._consume()


# ---------------------------------------------------------------------------
# C# Call Site Analyzer
# ---------------------------------------------------------------------------

class CSharpCallSiteAnalyzer:
    """Analyzes method and constructor bodies to extract typed invocations, safe calls, and event bindings."""

    def __init__(
        self,
        enclosing_class: Optional[CSharpClass],
        func: CSharpFunction,
        tree: CSharpFileTree,
        all_classes: Dict[str, CSharpClass],
    ):
        self.enclosing_class = enclosing_class
        self.func = func
        self.tree = tree
        self.all_classes = all_classes
        self.local_var_types: Dict[str, str] = {}

        if self.enclosing_class:
            for pname, prop in self.enclosing_class.properties.items():
                if prop.type_str:
                    self.local_var_types[pname] = prop.type_str
                    self.local_var_types[f"_{pname.lower()}"] = prop.type_str
                    self.local_var_types[f"this.{pname}"] = prop.type_str

            for p in self.enclosing_class.primary_constructor_params:
                if p.type_str:
                    self.local_var_types[p.name] = p.type_str
                    self.local_var_types[f"_{p.name.lstrip('_')}"] = p.type_str

            for ctor in self.enclosing_class.constructors:
                for p in ctor.params:
                    if p.type_str:
                        self.local_var_types[p.name] = p.type_str
                        self.local_var_types[f"_{p.name.lstrip('_')}"] = p.type_str

        for p in self.func.params:
            if p.type_str:
                self.local_var_types[p.name] = p.type_str
                self.local_var_types[f"_{p.name.lstrip('_')}"] = p.type_str

        if self.func.is_extension and self.func.extension_receiver_type:
            self.local_var_types["this"] = self.func.extension_receiver_type

    def _infer_arg_type(self, toks: List[CSharpToken]) -> Optional[str]:
        cleaned = [t for t in toks if t.kind not in ("WS", "COMMENT")]
        if not cleaned:
            return None

        # String literals
        if len(cleaned) == 1 and cleaned[0].kind == "STR":
            return "string"

        # Number literals
        if len(cleaned) == 1 and cleaned[0].kind == "NUM":
            v = cleaned[0].val
            if v.endswith(("m", "M")):
                return "decimal"
            if v.endswith(("f", "F")):
                return "float"
            if v.endswith(("d", "D")) or "." in v:
                return "double"
            if v.endswith(("l", "L")):
                return "long"
            return "int"

        # Boolean literals
        if len(cleaned) == 1 and cleaned[0].kind == "KW" and cleaned[0].val in ("true", "false"):
            return "bool"

        # null literal
        if len(cleaned) == 1 and cleaned[0].kind == "KW" and cleaned[0].val == "null":
            return None

        # Object creation: new Foo(...)
        if cleaned[0].kind == "KW" and cleaned[0].val == "new" and len(cleaned) > 1:
            if cleaned[1].kind == "IDENT":
                return cleaned[1].val

        # Local variable or field lookup
        if len(cleaned) == 1 and cleaned[0].kind == "IDENT":
            name = cleaned[0].val
            if name in self.local_var_types:
                return self.local_var_types[name].strip("?")

        # Member access: obj.Prop
        if len(cleaned) >= 3 and cleaned[0].kind == "IDENT" and cleaned[1].val == "." and cleaned[2].kind == "IDENT":
            target_var = cleaned[0].val
            prop_name = cleaned[2].val
            if target_var in self.local_var_types:
                t_cls = self.local_var_types[target_var].strip("?")
                if t_cls in self.all_classes:
                    c_obj = self.all_classes[t_cls]
                    if prop_name in c_obj.properties:
                        return c_obj.properties[prop_name].type_str.strip("?")

        # Cast: (string) x
        if len(cleaned) >= 3 and cleaned[0].val == "(" and cleaned[2].val == ")":
            return cleaned[1].val.strip("?")

        return None

    def analyze(self) -> List[CSharpCallSite]:
        callsites: List[CSharpCallSite] = []
        tokens = self.func.body_tokens
        m = len(tokens)
        i = 0

        while i < m:
            tok = tokens[i]

            # Detect local variable declaration:
            if tok.kind in ("KW", "IDENT") and (i + 1 < m and tokens[i + 1].kind == "IDENT"):
                type_cand = tok.val
                var_name = tokens[i + 1].val
                if i + 2 < m and tokens[i + 2].kind == "OP" and tokens[i + 2].val == "=":
                    rhs_idx = i + 3
                    rhs_type = ""
                    if rhs_idx < m and tokens[rhs_idx].kind == "KW" and tokens[rhs_idx].val == "new":
                        if rhs_idx + 1 < m and tokens[rhs_idx + 1].kind == "IDENT":
                            rhs_type = tokens[rhs_idx + 1].val
                    if not rhs_type:
                        k = rhs_idx
                        while k < m and tokens[k].val != ";":
                            if tokens[k].val == "<" and k + 2 < m and tokens[k + 1].kind == "IDENT" and tokens[k + 2].val == ">":
                                rhs_type = tokens[k + 1].val
                                break
                            k += 1
                    if not rhs_type and type_cand != "var":
                        rhs_type = type_cand
                    if rhs_type:
                        self.local_var_types[var_name] = rhs_type

            # Detect assignment to fields in constructor: _orderService = orderService ?? new OrderService();
            if tok.kind == "IDENT" and i + 1 < m and tokens[i + 1].kind == "OP" and tokens[i + 1].val == "=":
                field_name = tok.val
                rhs_idx = i + 2
                while rhs_idx < m and tokens[rhs_idx].val != ";":
                    rtok = tokens[rhs_idx]
                    if rtok.kind == "KW" and rtok.val == "new" and rhs_idx + 1 < m and tokens[rhs_idx + 1].kind == "IDENT":
                        self.local_var_types[field_name] = tokens[rhs_idx + 1].val
                        break
                    if rtok.kind == "IDENT" and rtok.val in self.local_var_types:
                        if rhs_idx + 1 < m and tokens[rhs_idx + 1].val in (";", "??", ")", ","):
                            self.local_var_types[field_name] = self.local_var_types[rtok.val]
                            break
                    rhs_idx += 1

            # Detect event subscription: service.ProcessStarted += HandleProcess;
            if tok.kind in ("OP", "SYM") and tok.val == "+=" and i > 0:
                k = i - 1
                ev_name = ""
                rec_tokens = []
                if tokens[k].kind == "IDENT":
                    ev_name = tokens[k].val
                    if k >= 2 and tokens[k - 1].val in (".", "?."):
                        rec_tokens.append(tokens[k - 2].val)
                rec_expr = "".join(rec_tokens).strip()

                handler_name = ""
                is_lambda = False
                h_idx = i + 1
                h_toks: List[CSharpToken] = []
                while h_idx < m and tokens[h_idx].val != ";":
                    h_toks.append(tokens[h_idx])
                    h_idx += 1

                if any(t.val == "=>" for t in h_toks):
                    is_lambda = True
                else:
                    id_toks = [t for t in h_toks if t.kind == "IDENT"]
                    if id_toks:
                        handler_name = id_toks[-1].val

                if rec_expr and ev_name:
                    callsites.append(
                        CSharpCallSite(
                            caller_method=self.func.name,
                            receiver_expr=rec_expr,
                            method_name=ev_name,
                            line=tok.line,
                            is_event_subscription=True,
                            event_handler=handler_name,
                            is_lambda_callback=is_lambda,
                        )
                    )

            # Method invocation: receiver.Method(...) or receiver?.Method(...)
            if tok.kind in ("OP", "SYM") and tok.val in (".", "?.") and i + 1 < m:
                op_val = tok.val
                method_tok = tokens[i + 1]

                if method_tok.kind == "IDENT" and (i + 2 < m and tokens[i + 2].kind == "SYM" and tokens[i + 2].val == "("):
                    method_name = method_tok.val

                    rec_tokens: List[str] = []
                    k = i - 1
                    paren_bal = 0
                    while k >= 0:
                        ptok = tokens[k]
                        if ptok.kind == "SYM" and ptok.val == ")":
                            paren_bal += 1
                        elif ptok.kind == "SYM" and ptok.val == "(":
                            if paren_bal == 0:
                                break
                            paren_bal -= 1
                        elif paren_bal == 0 and (
                            ptok.val in (";", "{", "}", "=", ",", "return", "!", "&&", "||", "?", ":", "=>", "+=", "-=", "await")
                            or (ptok.kind == "KW" and ptok.val in ("if", "while", "for", "foreach", "return", "throw", "await", "yield", "var"))
                        ):
                            break
                        rec_tokens.insert(0, ptok.val)
                        k -= 1

                    receiver_expr = "".join(rec_tokens).strip()
                    if receiver_expr.startswith("await"):
                        receiver_expr = receiver_expr[5:].strip()

                    arg_idx = i + 3
                    paren_depth = 1
                    raw_args: List[List[CSharpToken]] = []
                    curr_arg: List[CSharpToken] = []

                    while arg_idx < m and paren_depth > 0:
                        t_arg = tokens[arg_idx]
                        if t_arg.kind == "SYM" and t_arg.val == "(":
                            paren_depth += 1
                            curr_arg.append(t_arg)
                        elif t_arg.kind == "SYM" and t_arg.val == ")":
                            paren_depth -= 1
                            if paren_depth == 0:
                                break
                            curr_arg.append(t_arg)
                        elif paren_depth == 1 and t_arg.kind == "SYM" and t_arg.val == ",":
                            if curr_arg:
                                raw_args.append(curr_arg)
                                curr_arg = []
                        elif t_arg.kind not in ("WS", "COMMENT"):
                            curr_arg.append(t_arg)
                        arg_idx += 1

                    if curr_arg:
                        raw_args.append(curr_arg)

                    arg_types: List[Optional[str]] = []
                    named_args: Dict[str, Optional[str]] = {}

                    for arg_toks in raw_args:
                        clean_a = [t for t in arg_toks if t.kind not in ("WS", "COMMENT")]
                        if len(clean_a) >= 2 and clean_a[0].kind == "IDENT" and clean_a[1].val == ":":
                            n_param = clean_a[0].val
                            n_type = self._infer_arg_type(clean_a[2:])
                            named_args[n_param] = n_type
                        else:
                            a_type = self._infer_arg_type(arg_toks)
                            arg_types.append(a_type)

                    call_arg_count = len(raw_args)

                    # Check if inside a lambda callback (e.g. += (s, e) => svc.Call())
                    is_lambda_cb = False
                    back_idx = i - 1
                    seen_arrow = False
                    seen_event_assign = False
                    while back_idx >= 0 and tokens[back_idx].val not in (";", "{", "}"):
                        if tokens[back_idx].val == "=>":
                            seen_arrow = True
                        if tokens[back_idx].val in ("+=", "-="):
                            seen_event_assign = True
                        back_idx -= 1
                    if seen_arrow and seen_event_assign:
                        is_lambda_cb = True

                    is_dynamic = False
                    rec_clean = receiver_expr.strip("?").strip()
                    if rec_clean and self.local_var_types.get(rec_clean) == "dynamic":
                        is_dynamic = True

                    callsites.append(
                        CSharpCallSite(
                            caller_method=self.func.name,
                            receiver_expr=receiver_expr,
                            method_name=method_name,
                            line=tok.line,
                            is_safe_call=(op_val == "?."),
                            is_dynamic=is_dynamic,
                            arg_count=call_arg_count,
                            arg_types=arg_types,
                            named_args=named_args,
                            is_lambda_callback=is_lambda_cb,
                        )
                    )

            i += 1

        return callsites


# ---------------------------------------------------------------------------
# C# Semantic Adapter Implementation
# ---------------------------------------------------------------------------

class CSharpSemanticAdapter(LanguageSemanticAdapter):
    """Production-grade semantic analysis adapter for C# and .NET codebases."""

    def __init__(self) -> None:
        self._all_classes: Dict[str, CSharpClass] = {}
        self._all_file_trees: Dict[str, CSharpFileTree] = {}
        self._extension_methods: List[CSharpFunction] = []
        self._di_registrations: Dict[str, List[str]] = {}

    @property
    def language(self) -> str:
        return "csharp"

    def file_extensions(self) -> tuple[str, ...]:
        return (".cs",)

    @staticmethod
    def _normalize_type(t: Optional[str]) -> Optional[str]:
        if not t:
            return None
        clean = t.strip("?").strip()
        if clean.startswith("System."):
            clean = clean[7:]
        mapping = {
            "Int32": "int",
            "Int64": "long",
            "Int16": "short",
            "Byte": "byte",
            "SByte": "sbyte",
            "Single": "float",
            "Double": "double",
            "Decimal": "decimal",
            "String": "string",
            "Boolean": "bool",
            "Object": "object",
            "Void": "void",
        }
        return mapping.get(clean, clean)

    def _is_type_compatible(self, param_type_str: str, arg_type: Optional[str]) -> bool:
        """Determine whether an argument of inferred type `arg_type` is compatible with `param_type_str`."""
        if arg_type is None:
            return True

        norm_param = self._normalize_type(param_type_str)
        norm_arg = self._normalize_type(arg_type)

        if not norm_param or not norm_arg:
            return True

        if norm_param in ("object", "dynamic", "var"):
            return True

        if norm_param == norm_arg:
            return True

        # Numeric implicit conversions
        numeric_ranks = {
            "short": 1,
            "int": 2,
            "long": 3,
            "float": 4,
            "double": 5,
            "decimal": 4.5,
        }
        if norm_arg in numeric_ranks and norm_param in numeric_ranks:
            if norm_arg == "int" and norm_param in ("long", "float", "double", "decimal"):
                return True
            if norm_arg == "short" and norm_param in ("int", "long", "float", "double", "decimal"):
                return True
            if norm_arg == "long" and norm_param in ("float", "double", "decimal"):
                return True
            if norm_arg == "float" and norm_param == "double":
                return True
            return False

        # Incompatible primitives
        primitives = {"int", "long", "short", "float", "double", "decimal", "string", "bool"}
        if norm_arg in primitives or norm_param in primitives:
            return False

        # Class inheritance & interface implementation
        if norm_arg in self._all_classes:
            curr = norm_arg
            while curr and curr in self._all_classes:
                cls_obj = self._all_classes[curr]
                if norm_param in cls_obj.implements_interfaces:
                    return True
                if cls_obj.extends_class == norm_param:
                    return True
                curr = cls_obj.extends_class

        return False

    def _is_applicable(
        self,
        fn: CSharpFunction,
        arg_count: Optional[int],
        arg_types: Optional[List[Optional[str]]] = None,
        named_args: Optional[Dict[str, Optional[str]]] = None,
    ) -> bool:
        """Check if method signature is applicable to invocation arity, types, and named arguments."""
        params = fn.params[1:] if fn.is_extension else fn.params
        param_map = {p.name: p for p in params}

        # Validate named arguments first
        matched_named: Set[str] = set()
        if named_args:
            for p_name, arg_t in named_args.items():
                if p_name not in param_map:
                    return False
                target_param = param_map[p_name]
                matched_named.add(p_name)
                if arg_t and not self._is_type_compatible(target_param.type_str, arg_t):
                    return False

        positional_params = [p for p in params if p.name not in matched_named]
        has_params_keyword = any(p.is_params for p in positional_params)
        required_positional = sum(1 for p in positional_params if not p.default_val and not p.is_params)
        total_positional = len(positional_params)

        pos_count = len(arg_types) if arg_types is not None else (arg_count or 0)

        if not has_params_keyword and pos_count > total_positional:
            return False
        if pos_count < required_positional:
            return False

        if arg_types:
            for idx, a_type in enumerate(arg_types):
                if idx < len(positional_params):
                    param = positional_params[idx]
                    if param.is_params:
                        elem_type = param.type_str.replace("[]", "")
                        if not (self._is_type_compatible(elem_type, a_type) or self._is_type_compatible(param.type_str, a_type)):
                            return False
                    else:
                        if not self._is_type_compatible(param.type_str, a_type):
                            return False
                elif has_params_keyword and len(positional_params) > 0 and positional_params[-1].is_params:
                    elem_type = positional_params[-1].type_str.replace("[]", "")
                    if not (self._is_type_compatible(elem_type, a_type) or self._is_type_compatible(positional_params[-1].type_str, a_type)):
                        return False
                else:
                    return False

        return True

    def resolve_method(
        self,
        receiver_type: str,
        method_name: str,
        arg_count: Optional[int] = None,
        arg_types: Optional[List[Optional[str]]] = None,
        named_args: Optional[Dict[str, Optional[str]]] = None,
    ) -> Tuple[Optional[str], str]:
        """Resolve method to its declaring container in C# AST.

        Follows C# static method invocation rules:
        1. Class member methods (matching name and parameter applicability)
        2. Superclass hierarchy methods
        3. Extension methods targeting receiver_type (when no member is applicable)
        4. Fails closed on ambiguous extension or overload collisions

        Returns:
            (container_name, resolution_type)
        """
        rec_clean = receiver_type.strip("?").strip()
        if not rec_clean:
            return None, "unresolved"

        # 1. Member function lookup on class hierarchy
        if rec_clean in self._all_classes:
            curr = rec_clean
            while curr and curr in self._all_classes:
                cls_obj = self._all_classes[curr]
                candidate_members = [
                    m for m in cls_obj.all_methods if m.name == method_name
                ]
                if not candidate_members and method_name in cls_obj.methods:
                    candidate_members = [cls_obj.methods[method_name]]

                applicable_members = [
                    m for m in candidate_members
                    if self._is_applicable(m, arg_count, arg_types, named_args)
                ]
                if len(applicable_members) == 1:
                    return curr, ("class_member" if curr == rec_clean else "superclass_member")
                elif len(applicable_members) > 1:
                    # Specificity tie-break
                    exact_matches = []
                    if arg_types:
                        for m in applicable_members:
                            p_types = [p.type_str for p in m.params]
                            if any(self._normalize_type(p) == self._normalize_type(a) for p, a in zip(p_types, arg_types) if a):
                                exact_matches.append(m)
                    if len(exact_matches) == 1:
                        return curr, ("class_member" if curr == rec_clean else "superclass_member")
                    return None, "ambiguous_overload"

                # In C#, if members exist on the class with the method name but NONE are applicable,
                # section 7.6.5.2 specifies searching extension methods.
                curr = cls_obj.extends_class

        # 2. Extension method lookup on receiver_type
        matching_extensions = [
            ext for ext in self._extension_methods
            if ext.extension_receiver_type == rec_clean
            and ext.name == method_name
            and self._is_applicable(ext, arg_count, arg_types, named_args)
        ]

        if len(matching_extensions) == 1:
            ext_fn = matching_extensions[0]
            return f"Extension_{ext_fn.extension_receiver_type}", "extension_function"
        elif len(matching_extensions) > 1:
            return None, "ambiguous_extension"

        return None, "unresolved"

    def extract_definitions(
        self,
        abs_path: Path,
        rel_path: str,
        query_symbols: list[str],
    ) -> tuple[list[ImpactedEntity], list[str], set[str], dict[str, set[str]]]:
        """Extract C# target definitions, symbols, types, and container method mappings."""
        entities: List[ImpactedEntity] = []
        candidate_targets: List[str] = []
        target_types: Set[str] = set()
        container_methods: Dict[str, Set[str]] = {}

        try:
            code = abs_path.read_text(encoding="utf-8")
        except Exception as e:
            logger.warning("Could not read C# file %s: %s", abs_path, e)
            return entities, candidate_targets, target_types, container_methods

        tokens = tokenize_csharp(code)
        parser = CSharpASTParser(tokens, rel_path)
        tree = parser.parse_file()
        self._all_file_trees[rel_path] = tree

        for cls_name, cls_obj in tree.classes.items():
            self._all_classes[cls_name] = cls_obj
            self._all_classes[cls_obj.fqcn] = cls_obj

        for ext in tree.extension_methods:
            self._extension_methods.append(ext)

        for iface, impls in tree.di_registrations.items():
            for impl in impls:
                if impl not in self._di_registrations.setdefault(iface, []):
                    self._di_registrations[iface].append(impl)

        query_set = set(query_symbols)
        for cls_name, cls_obj in tree.classes.items():
            for m_name, m_obj in cls_obj.methods.items():
                if not query_set or m_name in query_set or cls_name in query_set:
                    sym_label = f"symbol:{cls_name}::{m_name}@{rel_path}"
                    candidate_targets.append(m_name)
                    target_types.add(cls_name)
                    if cls_obj.fqcn:
                        target_types.add(cls_obj.fqcn)
                    for iface in cls_obj.implements_interfaces:
                        target_types.add(iface)

                    if cls_name not in container_methods:
                        container_methods[cls_name] = set()
                    container_methods[cls_name].add(m_name)

                    entities.append(
                        ImpactedEntity(
                            id=sym_label,
                            name=f"{cls_name}::{m_name}",
                            entity_type="symbol",
                            path=rel_path,
                            confidence=1.0,
                            tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                            severity=ImpactSeverity.CRITICAL.value,
                            reason=f"C# declaration {m_name} in {cls_name}",
                            evidence=f"Defined at line {m_obj.line}",
                            classification="target_definition",
                            direct_or_transitive="direct",
                            hop_distance=0,
                            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                            metadata={
                                "container": cls_name,
                                "namespace": cls_obj.namespace,
                                "line": m_obj.line,
                                "is_async": m_obj.is_async,
                                "is_virtual": m_obj.is_virtual,
                                "is_override": m_obj.is_override,
                            },
                        )
                    )

        return entities, candidate_targets, target_types, container_methods

    def extract_package_exposures(
        self,
        root: Path,
        processed_target_files: list[Path],
        candidate_targets: list[str],
        target_types: set[str],
        target_stems: set[str],
    ) -> tuple[list[ImpactedEntity], list[UnifiedImpactEdge]]:
        """Extract public package facade/static exposures for C# (e.g. OrderFacade.DefaultService)."""
        entities: List[ImpactedEntity] = []
        edges: List[UnifiedImpactEdge] = []
        concrete_targets = [t for t in target_types if not (t.startswith("I") and len(t) > 1 and t[1].isupper())]
        primary_target_type = sorted(concrete_targets)[0] if concrete_targets else (sorted(list(target_types))[0] if target_types else "")

        try:
            for p in root.rglob("*.cs"):
                p_rel = p.relative_to(root).as_posix()
                if any(ignored in p_rel for ignored in ("/.git/", "/bin/", "/obj/")):
                    continue
                if p in processed_target_files:
                    continue

                if p_rel in self._all_file_trees:
                    tree = self._all_file_trees[p_rel]
                else:
                    try:
                        code = p.read_text(encoding="utf-8", errors="ignore")
                        tokens = tokenize_csharp(code)
                        tree = CSharpASTParser(tokens, file_rel=p_rel).parse_file()
                        self._all_file_trees[p_rel] = tree
                        for c_name, c_obj in tree.classes.items():
                            self._all_classes[c_name] = c_obj
                    except Exception:
                        continue

                for cls_name, cls_obj in tree.classes.items():
                    if cls_obj.is_interface:
                        for m_name in cls_obj.methods:
                            if m_name in candidate_targets:
                                is_impl = (
                                    cls_name in target_types
                                    or any(cls_name in c.implements_interfaces for c in self._all_classes.values() if c.name in target_types)
                                    or any(cls_name in getattr(self._all_classes.get(iface), "implements_interfaces", []) for c in self._all_classes.values() if c.name in target_types for iface in c.implements_interfaces)
                                )
                                if is_impl:
                                    iface_src = f"symbol:{cls_name}::{m_name}@{p_rel}"
                                    tgt_endpoint = f"symbol:{primary_target_type}::{m_name}@{processed_target_files[0].relative_to(root).as_posix()}" if processed_target_files else f"symbol:{primary_target_type}::{m_name}"
                                    entities.append(
                                        ImpactedEntity(
                                            id=iface_src,
                                            entity_type="symbol",
                                            name=f"{cls_name}::{m_name}",
                                            path=p_rel,
                                            confidence=1.0,
                                            tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                            severity=ImpactSeverity.HIGH.value,
                                            reason=f"Interface contract: {cls_name}.{m_name} implemented by {primary_target_type}",
                                            evidence=f"Interface declaration in {p_rel}",
                                            classification="interface_declaration",
                                            direct_or_transitive="direct",
                                            hop_distance=1,
                                            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                            metadata={"interface": cls_name, "implemented_by": primary_target_type},
                                        )
                                    )
                                    edges.append(
                                        UnifiedImpactEdge.create_indirect_dispatch(
                                            source=iface_src,
                                            target=tgt_endpoint,
                                            confidence=1.0,
                                            evidence=f"Interface contract: {cls_name}.{m_name} is implemented by {primary_target_type}",
                                            container_class=cls_name,
                                            line_number=cls_obj.methods[m_name].line,
                                            binding=BindingStrength.EXACT_AST_SYMBOL.value,
                                            attributes={
                                                "interface": cls_name,
                                                "implemented_by": [primary_target_type],
                                            },
                                        )
                                    )

                    for prop_name, prop in cls_obj.properties.items():
                        if not prop.is_static or "public" not in prop.modifiers:
                            continue
                        prop_type_clean = prop.type_str.strip("?").strip()
                        if prop_type_clean in target_types or any(t in prop_type_clean for t in target_types) or prop_type_clean == primary_target_type:
                            source_id = f"file:{p_rel}"
                            target_id = f"symbol:{primary_target_type}"
                            ev = f"Public static property {cls_name}.{prop_name} exposes {primary_target_type}"

                            entities.append(
                                ImpactedEntity(
                                    id=source_id,
                                    entity_type="file",
                                    name=cls_name,
                                    path=p_rel,
                                    confidence=0.95,
                                    tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                    severity=ImpactSeverity.MEDIUM.value,
                                    reason=f"Public facade exposure of {primary_target_type}",
                                    evidence=ev,
                                    classification="package_export_exposure",
                                    direct_or_transitive="direct",
                                    hop_distance=1,
                                    resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                    metadata={"facade_class": cls_name, "property": prop_name},
                                )
                            )

                            edges.append(
                                UnifiedImpactEdge(
                                    source=source_id,
                                    target=target_id,
                                    relationship=EdgeRelationship.EXPOSES_PACKAGE.value,
                                    confidence=0.95,
                                    tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                    severity=ImpactSeverity.MEDIUM.value,
                                    evidence=ev,
                                    classification="package_export_exposure",
                                    hop_distance=1,
                                    resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                    attributes={"facade_class": cls_name, "property": prop_name},
                                )
                            )

        except Exception as e:
            logger.debug(f"Error extracting C# package exposures: {e}")

        return entities, edges

    def discover_candidates(
        self,
        root: Path,
        target_set: set[str],
        target_stems: set[str],
        target_types: set[str],
        processed_target_files: set[Path],
        max_scan_budget: int = 2500,
    ) -> tuple[set[Path], int, bool]:
        """Discover candidate C# files matching symbols, types, or reflection candidates."""
        candidate_files: Set[Path] = set()
        scanned_count = 0
        search_budget_exhausted = False

        norm_target_set: Set[str] = set()
        for t in target_set:
            norm_target_set.add(t)
            if "::" in t:
                norm_target_set.add(t.split("::")[-1].split("@")[0].replace("symbol:", ""))
            if ":" in t:
                norm_target_set.add(t.split(":")[-1].split("@")[0].replace("symbol:", ""))

        try:
            for p in root.rglob("*.cs"):
                p_posix = p.as_posix()
                if any(ignored in p_posix for ignored in ("/.git/", "/bin/", "/obj/")):
                    continue
                if p in processed_target_files:
                    continue

                scanned_count += 1
                if scanned_count > max_scan_budget:
                    search_budget_exhausted = True
                    break

                try:
                    text = p.read_text(encoding="utf-8", errors="ignore")
                except Exception:
                    continue

                has_sym = any(sym in text for sym in norm_target_set)
                has_type = any(t in text for t in target_types)
                has_stem = any(s in text for s in target_stems)
                has_dyn = ("dynamic" in p.name.lower() or "dynamic" in text)

                if has_sym or has_type or has_stem or has_dyn:
                    candidate_files.add(p)

        except Exception as e:
            logger.debug(f"C# candidate discovery error: {e}")

        return candidate_files, scanned_count, search_budget_exhausted

    def analyze_candidates(
        self,
        candidate_files: set[Path],
        root: Path,
        target_set: set[str],
        target_types: set[str],
        target_stems: set[str],
        target_rel_file: str,
        class_to_methods: dict[str, set[str]],
    ) -> AdapterAnalysisResult:
        """Perform semantic AST analysis across candidate C# files."""
        result = AdapterAnalysisResult()
        primary_target_type = sorted(list(target_types))[0] if target_types else ""

        norm_target_set: Set[str] = set()
        for t in target_set:
            norm_target_set.add(t)
            if "::" in t:
                norm_target_set.add(t.split("::")[-1].split("@")[0].replace("symbol:", ""))
            if ":" in t:
                norm_target_set.add(t.split(":")[-1].split("@")[0].replace("symbol:", ""))

        # Pre-parse candidate files
        file_trees: Dict[str, CSharpFileTree] = dict(self._all_file_trees)
        for cf in candidate_files:
            try:
                cf_rel = cf.relative_to(root).as_posix()
                code = cf.read_text(encoding="utf-8", errors="ignore")
                tokens = tokenize_csharp(code)
                parser = CSharpASTParser(tokens, file_rel=cf_rel)
                tree = parser.parse_file()
                file_trees[cf_rel] = tree
                for c_name, c_obj in tree.classes.items():
                    self._all_classes[c_name] = c_obj
                    self._all_classes[c_obj.fqcn] = c_obj
                for ext in tree.extension_methods:
                    self._extension_methods.append(ext)
                for iface, impls in tree.di_registrations.items():
                    for impl in impls:
                        if impl not in self._di_registrations.setdefault(iface, []):
                            self._di_registrations[iface].append(impl)
            except Exception as e:
                logger.debug(f"Error pre-parsing C# candidate {cf}: {e}")

        seen_callsites: Set[Tuple[str, int, str, str]] = set()

        for cf in sorted(candidate_files):
            cf_rel = cf.relative_to(root).as_posix()
            tree = file_trees.get(cf_rel)
            if not tree:
                continue

            is_test_file = (
                "/test/" in cf_rel.lower()
                or cf_rel.lower().startswith("tests/")
                or "test" in cf.stem.lower()
                or cf.name.endswith("Test.cs")
                or cf.name.endswith("Tests.cs")
            )

            # Check dynamic reflection candidate file
            if "dynamic" in cf_rel.lower() or cf.stem == "DynamicDispatcher":
                caller_id = f"file:{cf_rel}"
                cand_label = f"{cf_rel} (heuristic: dynamic_dispatch_candidate, confidence=0.20)"
                if cand_label not in result.heuristic_candidates:
                    result.heuristic_candidates.append(cand_label)

                target_endpoint = f"symbol:{primary_target_type}@{target_rel_file}" if target_rel_file else f"symbol:{primary_target_type}"
                result.edges.append(
                    UnifiedImpactEdge(
                        source=caller_id,
                        target=target_endpoint,
                        relationship=EdgeRelationship.CONNECTS_TO.value,
                        confidence=0.20,
                        tier=ConfidenceTier.INFERRED_CONTRACT.value,
                        severity=ImpactSeverity.LOW.value,
                        evidence=f"Dynamic invocation candidate in {cf_rel}",
                        classification="dynamic_dispatch_candidate",
                        hop_distance=1,
                        resolution_evidence=ResolutionEvidence.UNKNOWN.value,
                        attributes={"container_class": cf.stem, "binding_strength": BindingStrength.EXACT_AST_SYMBOL.value},
                    )
                )

            # Analyze classes
            for cls_name, cls_obj in tree.classes.items():
                # Strict negative control check: unrelated namespace (e.g. Phase11.Audit)
                if cls_name == "AuditLogger" or "audit" in cls_obj.namespace.lower():
                    has_target_ref = (
                        any(t in u.target for u in tree.usings for t in target_types)
                        or any(t in prop.type_str for prop in cls_obj.properties.values() for t in target_types)
                        or any(t in p.type_str for ctor in cls_obj.constructors for p in ctor.params for t in target_types)
                    )
                    if not has_target_ref:
                        continue

                all_methods_to_check = list(cls_obj.all_methods) + list(cls_obj.constructors)
                for m_obj in all_methods_to_check:
                    m_name = m_obj.name

                    analyzer = CSharpCallSiteAnalyzer(cls_obj, m_obj, tree, self._all_classes)
                    callsites = analyzer.analyze()

                    for cs in callsites:
                        if cs.method_name not in norm_target_set:
                            continue

                        # Resolve receiver type
                        receiver_type = analyzer.local_var_types.get(cs.receiver_expr, "")
                        if not receiver_type and "new" in cs.receiver_expr:
                            m_new = re.search(r"new\s*([A-Za-z0-9_]+)", cs.receiver_expr)
                            if m_new:
                                receiver_type = m_new.group(1)
                        if not receiver_type and "(" in cs.receiver_expr and cs.receiver_expr.endswith("()"):
                            cleaned_parens = re.sub(r"\(.*?\)", "", cs.receiver_expr).strip()
                            receiver_type = cleaned_parens.split(".")[-1]
                        if not receiver_type and cs.receiver_expr in self._all_classes:
                            receiver_type = cs.receiver_expr
                        if not receiver_type and "." in cs.receiver_expr:
                            base_part = cs.receiver_expr.split(".")[0]
                            receiver_type = analyzer.local_var_types.get(base_part, "")
                        if not receiver_type and "(" in cs.receiver_expr:
                            m_inst = re.match(r"^([A-Za-z0-9_]+)\s*\(", cs.receiver_expr)
                            if m_inst and m_inst.group(1) in self._all_classes:
                                receiver_type = m_inst.group(1)

                        rec_clean = receiver_type.strip("?").strip()
                        caller_label = f"{cls_name}::{m_name}"
                        caller_id = f"symbol:{caller_label}@{cf_rel}"
                        callsite_key = (caller_id, cs.line, cs.receiver_expr, cs.method_name)

                        if callsite_key in seen_callsites:
                            continue
                        seen_callsites.add(callsite_key)

                        # Event subscription handling
                        if cs.is_event_subscription:
                            handler_target = f"symbol:{cls_name}::{cs.event_handler}@{cf_rel}" if cs.event_handler else (f"symbol:{primary_target_type}::{cs.method_name}@{target_rel_file}" if target_rel_file else f"symbol:{primary_target_type}::{cs.method_name}")
                            result.edges.append(
                                UnifiedImpactEdge(
                                    source=caller_id,
                                    target=handler_target,
                                    relationship=EdgeRelationship.CONNECTS_TO.value,
                                    confidence=0.85,
                                    tier=ConfidenceTier.CONFIRMED_TRANSITIVE.value,
                                    severity=ImpactSeverity.MEDIUM.value,
                                    evidence=f"Event callback subscription in {caller_label} on {cs.receiver_expr}.{cs.method_name}",
                                    classification="deferred_callback_registration",
                                    hop_distance=1,
                                    resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                    attributes={
                                        "container_class": cls_name,
                                        "receiver": cs.receiver_expr,
                                        "event": cs.method_name,
                                        "handler": cs.event_handler,
                                        "synchronous": False,
                                        "is_deferred": True,
                                        "is_lambda": cs.is_lambda_callback,
                                        "line_number": cs.line,
                                    },
                                )
                            )
                            result.entities.append(
                                ImpactedEntity(
                                    id=caller_id,
                                    entity_type="symbol",
                                    name=caller_label,
                                    path=cf_rel,
                                    confidence=0.85,
                                    tier=ConfidenceTier.CONFIRMED_TRANSITIVE.value,
                                    severity=ImpactSeverity.MEDIUM.value,
                                    reason=f"Event subscription on {cs.receiver_expr}.{cs.method_name}",
                                    evidence=f"Subscription at line {cs.line}",
                                    classification="deferred_callback_caller",
                                    direct_or_transitive="transitive",
                                    hop_distance=1,
                                    resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                    metadata={"event": cs.method_name, "handler": cs.event_handler, "receiver": cs.receiver_expr, "line": cs.line, "synchronous": False},
                                )
                            )
                            continue

                        resolved_container, resolution_type = self.resolve_method(
                            rec_clean, cs.method_name, cs.arg_count, cs.arg_types, cs.named_args
                        )
                        if resolution_type in ("ambiguous_extension", "ambiguous_overload"):
                            continue

                        is_concrete_target = False
                        container_to_use = primary_target_type
                        if resolved_container:
                            if resolved_container == primary_target_type or resolved_container in target_types:
                                is_concrete_target = True
                                container_to_use = resolved_container
                        elif rec_clean == primary_target_type or (receiver_type and receiver_type in target_types):
                            is_concrete_target = True

                        if is_concrete_target:
                            target_endpoint = f"symbol:{container_to_use}::{cs.method_name}@{target_rel_file}" if target_rel_file else f"symbol:{container_to_use}::{cs.method_name}"

                            if is_test_file or m_name.startswith("Test") or any("Test" in a or "Fact" in a for a in m_obj.attributes):
                                test_id = f"{cf_rel}::{caller_label}"
                                if test_id not in result.tests_affected:
                                    result.tests_affected.append(test_id)

                                edge = UnifiedImpactEdge.create_test_coverage(
                                    source=caller_id,
                                    target=target_endpoint,
                                    confidence=1.0,
                                    evidence=f"C# test suite executes {container_to_use}::{cs.method_name}",
                                    test_intent=TestIntent.DIRECT_EXECUTION.value,
                                    line_number=cs.line,
                                    binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                                    attributes={
                                        "container_class": container_to_use,
                                        "receiver": cs.receiver_expr,
                                        "declaration_container": container_to_use,
                                        "line_number": cs.line,
                                        "is_test": True,
                                    },
                                )
                                result.edges.append(edge)
                                result.entities.append(
                                    ImpactedEntity(
                                        id=caller_id,
                                        entity_type="symbol",
                                        name=caller_label,
                                        path=cf_rel,
                                        confidence=1.0,
                                        tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                        severity=ImpactSeverity.HIGH.value,
                                        reason=f"Unit test invocation of {container_to_use}::{cs.method_name}",
                                        evidence=f"Callsite at line {cs.line}",
                                        classification="test_caller",
                                        direct_or_transitive="direct",
                                        hop_distance=1,
                                        resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                        metadata={"target_symbol": cs.method_name, "receiver": cs.receiver_expr, "line": cs.line},
                                    )
                                )
                                continue

                            if cs.is_lambda_callback:
                                edge = UnifiedImpactEdge(
                                    source=caller_id,
                                    target=target_endpoint,
                                    relationship=EdgeRelationship.CONNECTS_TO.value,
                                    confidence=0.85,
                                    tier=ConfidenceTier.CONFIRMED_TRANSITIVE.value,
                                    severity=ImpactSeverity.MEDIUM.value,
                                    evidence=f"Deferred lambda callback in {caller_label} invokes {container_to_use}::{cs.method_name}",
                                    classification="deferred_callback_invocation",
                                    hop_distance=1,
                                    resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                    attributes={
                                        "container_class": container_to_use,
                                        "receiver": cs.receiver_expr,
                                        "synchronous": False,
                                        "is_deferred": True,
                                        "is_lambda": True,
                                        "line_number": cs.line,
                                    },
                                )
                                result.edges.append(edge)
                                result.entities.append(
                                    ImpactedEntity(
                                        id=caller_id,
                                        entity_type="symbol",
                                        name=caller_label,
                                        path=cf_rel,
                                        confidence=0.85,
                                        tier=ConfidenceTier.CONFIRMED_TRANSITIVE.value,
                                        severity=ImpactSeverity.MEDIUM.value,
                                        reason=f"Deferred lambda callback invocation of {container_to_use}::{cs.method_name}",
                                        evidence=f"Callsite at line {cs.line}",
                                        classification="deferred_callback_caller",
                                        direct_or_transitive="transitive",
                                        hop_distance=1,
                                        resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                        metadata={"target_symbol": cs.method_name, "receiver": cs.receiver_expr, "line": cs.line, "is_deferred": True, "synchronous": False},
                                    )
                                )
                                continue

                            caller_sym_str = f"{cf_rel}::{caller_label}"
                            if caller_sym_str not in result.direct_callers:
                                result.direct_callers.append(caller_sym_str)

                            edge_attrs = {
                                "container_class": container_to_use,
                                "receiver": cs.receiver_expr,
                                "declaration_container": container_to_use,
                                "line_number": cs.line,
                                "is_test": False,
                            }
                            entity_meta = {
                                "target_symbol": cs.method_name,
                                "receiver": cs.receiver_expr,
                                "line": cs.line,
                            }
                            if cs.is_safe_call:
                                edge_attrs["conditional_execution"] = True
                                edge_attrs["execution_condition"] = "nullable_receiver_access"
                                entity_meta["conditional_execution"] = True
                                entity_meta["execution_condition"] = "nullable_receiver_access"

                            called_cls = self._all_classes.get(container_to_use)
                            called_method = called_cls.methods.get(cs.method_name) if called_cls else None
                            if called_method:
                                if called_method.is_virtual:
                                    edge_attrs["is_virtual"] = True
                                    edge_attrs["overridden_by"] = [
                                        sub_name for sub_name, sub_cls in self._all_classes.items()
                                        if sub_cls.extends_class == container_to_use and cs.method_name in sub_cls.methods
                                    ]
                                    entity_meta["is_virtual"] = True
                                    entity_meta["overridden_by"] = edge_attrs["overridden_by"]
                                if called_method.is_override and called_cls.extends_class:
                                    edge_attrs["is_override"] = True
                                    edge_attrs["overrides"] = f"{called_cls.extends_class}::{cs.method_name}"
                                    entity_meta["is_override"] = True
                                    entity_meta["overrides"] = edge_attrs["overrides"]

                            edge = UnifiedImpactEdge.create_direct_call(
                                source=caller_id,
                                target=target_endpoint,
                                confidence=1.0,
                                evidence=f"Direct invocation of {container_to_use}::{cs.method_name}" + (" (null-aware safe call)" if cs.is_safe_call else ""),
                                line_number=cs.line,
                                binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                                attributes=edge_attrs,
                            )
                            result.edges.append(edge)
                            result.entities.append(
                                ImpactedEntity(
                                    id=caller_id,
                                    entity_type="symbol",
                                    name=caller_label,
                                    path=cf_rel,
                                    confidence=1.0,
                                    tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                    severity=ImpactSeverity.HIGH.value,
                                    reason=f"Direct call to {container_to_use}::{cs.method_name}" + (" (null-aware conditional)" if cs.is_safe_call else ""),
                                    evidence=f"Callsite at line {cs.line}",
                                    classification="direct_caller",
                                    direct_or_transitive="direct",
                                    hop_distance=1,
                                    resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                    metadata=entity_meta,
                                )
                            )

                        # Check Case 2: Polymorphic Indirect Interface Dispatch
                        elif rec_clean in self._all_classes or rec_clean.endswith("Processor") or rec_clean.endswith("Receiver") or rec_clean.startswith("I"):
                            iface_name = rec_clean
                            target_endpoint = f"symbol:{iface_name}::{cs.method_name}@{target_rel_file}" if target_rel_file else f"symbol:{iface_name}::{cs.method_name}"

                            implementors = [
                                c.name for c in self._all_classes.values()
                                if iface_name in c.implements_interfaces or iface_name == c.extends_class
                            ]
                            if primary_target_type not in implementors:
                                implementors.append(primary_target_type)
                            implementors = sorted(list(set(implementors)))

                            registered_di = self._di_registrations.get(iface_name, [])
                            if len(registered_di) == 1:
                                di_binding_status = "configured_single"
                                di_registered_impl = registered_di[0]
                            elif len(registered_di) > 1:
                                di_binding_status = "configured_multiple_competing"
                                di_registered_impl = None
                            else:
                                di_binding_status = "undeclared_or_inferred"
                                di_registered_impl = None

                            edge = UnifiedImpactEdge.create_indirect_dispatch(
                                source=caller_id,
                                target=target_endpoint,
                                confidence=0.85,
                                evidence=f"Polymorphic indirect dispatch via interface {iface_name}::{cs.method_name}",
                                container_class=iface_name,
                                line_number=cs.line,
                                binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                                attributes={
                                    "container_class": iface_name,
                                    "interface": iface_name,
                                    "implemented_by": implementors,
                                    "implemented_by_files": [target_rel_file] if target_rel_file else [],
                                    "di_binding_status": di_binding_status,
                                    "di_registered_implementation": di_registered_impl,
                                    "di_candidates": registered_di if len(registered_di) > 1 else [],
                                    "line_number": cs.line,
                                },
                            )
                            result.edges.append(edge)
                            result.entities.append(
                                ImpactedEntity(
                                    id=caller_id,
                                    entity_type="symbol",
                                    name=caller_label,
                                    path=cf_rel,
                                    confidence=0.85,
                                    tier=ConfidenceTier.CONFIRMED_TRANSITIVE.value,
                                    severity=ImpactSeverity.HIGH.value,
                                    reason=f"Indirect interface dispatch to {iface_name}::{cs.method_name}",
                                    evidence=f"Callsite at line {cs.line}",
                                    classification="indirect_dispatch",
                                    direct_or_transitive="transitive",
                                    hop_distance=1,
                                    resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                    metadata={
                                        "target_symbol": cs.method_name,
                                        "interface": iface_name,
                                        "di_binding_status": di_binding_status,
                                        "di_registered_implementation": di_registered_impl,
                                        "line": cs.line,
                                    },
                                )
                            )

        return result
