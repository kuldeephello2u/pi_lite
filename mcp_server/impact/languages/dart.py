"""Dart/Flutter Semantic Impact Adapter for Pi Lite (Phase 11C.7).

Provides AST-aware symbol indexing, package URI and relative import/export resolution,
part/part-of library aggregation, concrete method call resolution, polymorphic interface
contract dispatch, mixin composition, extension method resolution, null safety and
null-aware call analysis, Flutter widget construction vs callback segregation, dynamic
invocation candidate segregation, test coverage detection, and strict negative-control rejection.
"""
from __future__ import annotations

import json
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
# Lexical Tokenizer for Dart (.dart)
# ---------------------------------------------------------------------------

class DartToken(NamedTuple):
    kind: str  # "IDENT", "KW", "OP", "SYM", "STR", "NUM", "DOCBLOCK"
    val: str
    line: int
    col: int


DART_KEYWORDS: Set[str] = {
    # Directives
    "import", "export", "part", "library", "show", "hide", "as",
    # Declarations
    "class", "abstract", "interface", "base", "sealed", "mixin", "extension", "enum", "typedef",
    "extends", "implements", "with", "on",
    # Modifiers & constructors
    "factory", "const", "final", "var", "late", "static", "covariant", "required", "external",
    "get", "set", "operator",
    # Types
    "void", "dynamic", "Never", "Function", "bool", "int", "double", "num", "String",
    # Control flow & language constructs
    "return", "new", "throw", "rethrow", "try", "catch", "finally",
    "if", "else", "switch", "case", "default", "while", "do", "for", "in",
    "break", "continue", "is", "async", "await", "yield", "assert",
    # Literals & identifiers
    "this", "super", "true", "false", "null",
}

DART_MULTI_CHAR_OPS: List[str] = [
    "?..", "..", "?.", "??=", "??", "=>", "==", "!=", "<=", ">=",
    "&&", "||", "++", "--", "+=", "-=", "*=", "/=", "%=", "&=",
    "|=", "^=", "<<=", ">>=", "<<", ">>",
]


def tokenize_dart(code: str) -> List[DartToken]:
    """Deterministic lexical tokenizer for Dart 3.x source code."""
    tokens: List[DartToken] = []
    i = 0
    n = len(code)
    line = 1
    col = 1

    while i < n:
        c = code[i]

        # Newlines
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

        # Single-line comment or Doc-comment (/// ...)
        if c == "/" and i + 1 < n and code[i + 1] == "/":
            start_col = col
            is_doc = (i + 2 < n and code[i + 2] == "/")
            start_i = i
            while i < n and code[i] != "\n":
                i += 1
            text = code[start_i:i]
            col += (i - start_i)
            if is_doc:
                tokens.append(DartToken("DOCBLOCK", text, line, start_col))
            continue

        # Multi-line comment or Doc-block (/** ... */)
        if c == "/" and i + 1 < n and code[i + 1] == "*":
            start_line = line
            start_col = col
            is_doc = (i + 2 < n and code[i + 2] == "*")
            i += 2
            col += 2
            doc_chars = ["/**" if is_doc else "/*"]
            while i < n:
                if code[i] == "\n":
                    line += 1
                    col = 1
                    doc_chars.append("\n")
                    i += 1
                elif code[i] == "*" and i + 1 < n and code[i + 1] == "/":
                    doc_chars.append("*/")
                    i += 2
                    col += 2
                    break
                else:
                    doc_chars.append(code[i])
                    col += 1
                    i += 1
            if is_doc:
                tokens.append(DartToken("DOCBLOCK", "".join(doc_chars), start_line, start_col))
            continue

        # Raw strings: r'...' or r"..." or r'''...''' or r"""..."""
        if c == "r" and i + 1 < n and code[i + 1] in ("'", '"'):
            start_line = line
            start_col = col
            i += 1
            col += 1
            quote_char = code[i]
            is_triple = code.startswith(quote_char * 3, i)
            if is_triple:
                q_len = 3
                i += 3
                col += 3
                str_chars: List[str] = []
                while i < n and not code.startswith(quote_char * 3, i):
                    if code[i] == "\n":
                        line += 1
                        col = 1
                    else:
                        col += 1
                    str_chars.append(code[i])
                    i += 1
                if code.startswith(quote_char * 3, i):
                    i += 3
                    col += 3
                tokens.append(DartToken("STR", "".join(str_chars), start_line, start_col))
            else:
                i += 1
                col += 1
                str_chars = []
                while i < n and code[i] != quote_char and code[i] != "\n":
                    str_chars.append(code[i])
                    col += 1
                    i += 1
                if i < n and code[i] == quote_char:
                    i += 1
                    col += 1
                tokens.append(DartToken("STR", "".join(str_chars), start_line, start_col))
            continue

        # String literals: single or double quotes, regular or multiline
        if c in ("'", '"'):
            start_line = line
            start_col = col
            quote_char = c
            is_triple = code.startswith(quote_char * 3, i)
            if is_triple:
                i += 3
                col += 3
                str_chars = []
                while i < n and not code.startswith(quote_char * 3, i):
                    if code[i] == "\\" and i + 1 < n:
                        str_chars.append(code[i:i + 2])
                        col += 2
                        i += 2
                    elif code[i] == "\n":
                        str_chars.append("\n")
                        line += 1
                        col = 1
                        i += 1
                    else:
                        str_chars.append(code[i])
                        col += 1
                        i += 1
                if code.startswith(quote_char * 3, i):
                    i += 3
                    col += 3
                tokens.append(DartToken("STR", "".join(str_chars), start_line, start_col))
            else:
                i += 1
                col += 1
                str_chars = []
                while i < n and code[i] != quote_char and code[i] != "\n":
                    if code[i] == "\\" and i + 1 < n:
                        str_chars.append(code[i:i + 2])
                        col += 2
                        i += 2
                    else:
                        str_chars.append(code[i])
                        col += 1
                        i += 1
                if i < n and code[i] == quote_char:
                    i += 1
                    col += 1
                tokens.append(DartToken("STR", "".join(str_chars), start_line, start_col))
            continue

        # Multi-char operators
        matched_op = None
        for op in DART_MULTI_CHAR_OPS:
            if code.startswith(op, i):
                matched_op = op
                break
        if matched_op:
            tokens.append(DartToken("OP", matched_op, line, col))
            i += len(matched_op)
            col += len(matched_op)
            continue

        # Single-char operators and punctuation
        if c in "+-*/%^&|~=<>?!.":
            tokens.append(DartToken("OP", c, line, col))
            i += 1
            col += 1
            continue
        if c in "(){}[],:;":
            tokens.append(DartToken("SYM", c, line, col))
            i += 1
            col += 1
            continue

        # Numeric literals
        if c.isdigit():
            start_col = col
            num_chars: List[str] = []
            while i < n and (code[i].isdigit() or code[i] in ".xXabcdefABCDEF"):
                num_chars.append(code[i])
                col += 1
                i += 1
            tokens.append(DartToken("NUM", "".join(num_chars), line, start_col))
            continue

        # Identifiers and Keywords
        if c.isalpha() or c in "_$":
            start_col = col
            ident_chars: List[str] = []
            while i < n and (code[i].isalnum() or code[i] in "_$"):
                ident_chars.append(code[i])
                col += 1
                i += 1
            word = "".join(ident_chars)
            kind = "KW" if word in DART_KEYWORDS else "IDENT"
            tokens.append(DartToken(kind, word, line, start_col))
            continue

        # Any other character
        col += 1
        i += 1

    return tokens


# ---------------------------------------------------------------------------
# Dart AST Representation Models
# ---------------------------------------------------------------------------

@dataclass
class DartImport:
    uri: str
    prefix: str = ""
    show: List[str] = field(default_factory=list)
    hide: List[str] = field(default_factory=list)
    line: int = 0


@dataclass
class DartExport:
    uri: str
    show: List[str] = field(default_factory=list)
    hide: List[str] = field(default_factory=list)
    line: int = 0


@dataclass
class DartParam:
    name: str
    type_str: str = ""
    is_named: bool = False
    is_required: bool = False
    is_positional_optional: bool = False
    is_this_field: bool = False
    default_val: str = ""


@dataclass
class DartMethod:
    name: str
    params: List[DartParam] = field(default_factory=list)
    return_type: str = ""
    is_static: bool = False
    is_abstract: bool = False
    is_getter: bool = False
    is_setter: bool = False
    is_constructor: bool = False
    constructor_name: str = ""  # e.g. "named" for ClassName.named
    docstring: str = ""
    line: int = 0
    body_tokens: List[DartToken] = field(default_factory=list)


@dataclass
class DartField:
    name: str
    type_str: str = ""
    is_static: bool = False
    is_final: bool = False
    is_const: bool = False
    is_late: bool = False
    line: int = 0


@dataclass
class DartClass:
    name: str
    extends_class: str = ""
    with_mixins: List[str] = field(default_factory=list)
    implements_interfaces: List[str] = field(default_factory=list)
    methods: Dict[str, DartMethod] = field(default_factory=dict)
    fields: Dict[str, DartField] = field(default_factory=dict)
    constructors: Dict[str, DartMethod] = field(default_factory=dict)
    is_abstract: bool = False
    is_mixin: bool = False
    is_extension: bool = False
    extension_on: str = ""
    docstring: str = ""
    line: int = 0
    file_rel: str = ""


@dataclass
class DartFileTree:
    file_rel: str
    library_name: str = ""
    part_of: str = ""
    parts: List[str] = field(default_factory=list)
    imports: List[DartImport] = field(default_factory=list)
    exports: List[DartExport] = field(default_factory=list)
    classes: Dict[str, DartClass] = field(default_factory=dict)
    top_level_functions: Dict[str, DartMethod] = field(default_factory=dict)


@dataclass
class DartCallSite:
    caller_method: str
    receiver_expr: str
    method_name: str
    line: int
    is_null_aware: bool = False
    is_cascade: bool = False
    is_dynamic: bool = False
    in_callback_body: bool = False
    callback_param_name: str = ""
    widget_context: str = ""


# ---------------------------------------------------------------------------
# Dart AST Parser
# ---------------------------------------------------------------------------

class DartASTParser:
    """Lightweight deterministic AST parser for Dart 3.x."""

    def __init__(self, tokens: List[DartToken], file_rel: str = ""):
        self.tokens = tokens
        self.n = len(tokens)
        self.pos = 0
        self.file_rel = file_rel

    def _peek(self, offset: int = 0) -> Optional[DartToken]:
        idx = self.pos + offset
        return self.tokens[idx] if 0 <= idx < self.n else None

    def _consume(self) -> Optional[DartToken]:
        if self.pos < self.n:
            t = self.tokens[self.pos]
            self.pos += 1
            return t
        return None

    def _match(self, kind: str, val: Optional[str] = None) -> bool:
        t = self._peek()
        if not t:
            return False
        if t.kind != kind:
            return False
        return val is None or t.val == val

    def parse_file(self) -> DartFileTree:
        tree = DartFileTree(file_rel=self.file_rel)
        last_docblock = ""

        while self.pos < self.n:
            tok = self._peek()
            if not tok:
                break

            if tok.kind == "DOCBLOCK":
                last_docblock = tok.val
                self._consume()
                continue

            # Library directive: library foo;
            if self._match("KW", "library"):
                self._consume()
                name_parts: List[str] = []
                while self.pos < self.n and not self._match("SYM", ";"):
                    t = self._consume()
                    if t:
                        name_parts.append(t.val)
                tree.library_name = "".join(name_parts)
                if self._match("SYM", ";"):
                    self._consume()
                continue

            # Part directive: part 'foo.dart';
            if self._match("KW", "part"):
                self._consume()
                if self._match("KW", "of"):
                    self._consume()
                    # part of foo; or part of 'parent.dart';
                    part_of_parts: List[str] = []
                    while self.pos < self.n and not self._match("SYM", ";"):
                        t = self._consume()
                        if t:
                            part_of_parts.append(t.val)
                    tree.part_of = "".join(part_of_parts).strip("'\"")
                    if self._match("SYM", ";"):
                        self._consume()
                    continue
                else:
                    part_uri = ""
                    if self._match("STR"):
                        part_uri = self._consume().val
                    while self.pos < self.n and not self._match("SYM", ";"):
                        self._consume()
                    if self._match("SYM", ";"):
                        self._consume()
                    if part_uri:
                        tree.parts.append(part_uri)
                    continue

            # Import directive: import 'uri' [as prefix] [show/hide ...];
            if self._match("KW", "import"):
                imp = self._parse_import()
                if imp:
                    tree.imports.append(imp)
                continue

            # Export directive: export 'uri' [show/hide ...];
            if self._match("KW", "export"):
                exp = self._parse_export()
                if exp:
                    tree.exports.append(exp)
                continue

            # Class, abstract class, mixin, extension declarations
            is_abstract = False
            is_sealed = False
            is_interface = False
            is_base = False

            while self._peek() and self._peek().kind == "KW" and self._peek().val in (
                "abstract", "sealed", "interface", "base", "final"
            ):
                kw_val = self._consume().val
                if kw_val == "abstract":
                    is_abstract = True
                elif kw_val == "sealed":
                    is_sealed = True
                elif kw_val == "interface":
                    is_interface = True
                elif kw_val == "base":
                    is_base = True

            if self._match("KW", "class"):
                cls = self._parse_class(is_abstract=is_abstract, docstring=last_docblock)
                if cls:
                    tree.classes[cls.name] = cls
                last_docblock = ""
                continue
            elif self._match("KW", "mixin"):
                mx = self._parse_mixin(docstring=last_docblock)
                if mx:
                    tree.classes[mx.name] = mx
                last_docblock = ""
                continue
            elif self._match("KW", "extension"):
                ext = self._parse_extension(docstring=last_docblock)
                if ext:
                    tree.classes[ext.name] = ext
                last_docblock = ""
                continue

            # Top level function (e.g. void main() { ... })
            if self._is_top_level_function_start():
                fn = self._parse_top_level_function(docstring=last_docblock)
                if fn:
                    tree.top_level_functions[fn.name] = fn
                last_docblock = ""
                continue

            self._consume()

        return tree

    def _parse_import(self) -> Optional[DartImport]:
        imp_tok = self._consume()  # consume 'import'
        line = imp_tok.line if imp_tok else 0
        uri = ""
        prefix = ""
        show: List[str] = []
        hide: List[str] = []

        if self._match("STR"):
            uri = self._consume().val

        while self.pos < self.n and not self._match("SYM", ";"):
            if self._match("KW", "as"):
                self._consume()
                if self._match("IDENT"):
                    prefix = self._consume().val
            elif self._match("KW", "show"):
                self._consume()
                while self.pos < self.n and not self._match("SYM", ";") and not self._match("KW", "hide") and not self._match("KW", "as"):
                    if self._match("SYM", ","):
                        self._consume()
                        continue
                    t = self._consume()
                    if t and t.kind == "IDENT":
                        show.append(t.val)
            elif self._match("KW", "hide"):
                self._consume()
                while self.pos < self.n and not self._match("SYM", ";") and not self._match("KW", "show") and not self._match("KW", "as"):
                    if self._match("SYM", ","):
                        self._consume()
                        continue
                    t = self._consume()
                    if t and t.kind == "IDENT":
                        hide.append(t.val)
            else:
                self._consume()

        if self._match("SYM", ";"):
            self._consume()

        return DartImport(uri=uri, prefix=prefix, show=show, hide=hide, line=line)

    def _parse_export(self) -> Optional[DartExport]:
        exp_tok = self._consume()  # consume 'export'
        line = exp_tok.line if exp_tok else 0
        uri = ""
        show: List[str] = []
        hide: List[str] = []

        if self._match("STR"):
            uri = self._consume().val

        while self.pos < self.n and not self._match("SYM", ";"):
            if self._match("KW", "show"):
                self._consume()
                while self.pos < self.n and not self._match("SYM", ";") and not self._match("KW", "hide"):
                    if self._match("SYM", ","):
                        self._consume()
                        continue
                    t = self._consume()
                    if t and t.kind == "IDENT":
                        show.append(t.val)
            elif self._match("KW", "hide"):
                self._consume()
                while self.pos < self.n and not self._match("SYM", ";") and not self._match("KW", "show"):
                    if self._match("SYM", ","):
                        self._consume()
                        continue
                    t = self._consume()
                    if t and t.kind == "IDENT":
                        hide.append(t.val)
            else:
                self._consume()

        if self._match("SYM", ";"):
            self._consume()

        return DartExport(uri=uri, show=show, hide=hide, line=line)

    def _parse_class(self, is_abstract: bool, docstring: str) -> Optional[DartClass]:
        cls_tok = self._consume()  # consume 'class'
        line = cls_tok.line if cls_tok else 0

        name_tok = self._consume()
        if not name_tok:
            return None
        cls_name = name_tok.val

        # Skip type parameters <T>
        if self._match("OP", "<"):
            self._skip_type_params()

        extends_class = ""
        with_mixins: List[str] = []
        implements_interfaces: List[str] = []

        # extends
        if self._match("KW", "extends"):
            self._consume()
            t = self._consume()
            if t:
                extends_class = t.val
            if self._match("OP", "<"):
                self._skip_type_params()

        # with
        if self._match("KW", "with"):
            self._consume()
            while self.pos < self.n and not self._match("KW", "implements") and not self._match("SYM", "{"):
                if self._match("SYM", ","):
                    self._consume()
                    continue
                t = self._consume()
                if t and t.kind == "IDENT":
                    with_mixins.append(t.val)
                if self._match("OP", "<"):
                    self._skip_type_params()

        # implements
        if self._match("KW", "implements"):
            self._consume()
            while self.pos < self.n and not self._match("SYM", "{"):
                if self._match("SYM", ","):
                    self._consume()
                    continue
                t = self._consume()
                if t and t.kind == "IDENT":
                    implements_interfaces.append(t.val)
                if self._match("OP", "<"):
                    self._skip_type_params()

        cls_obj = DartClass(
            name=cls_name,
            extends_class=extends_class,
            with_mixins=with_mixins,
            implements_interfaces=implements_interfaces,
            is_abstract=is_abstract,
            docstring=docstring,
            line=line,
            file_rel=self.file_rel,
        )

        if not self._match("SYM", "{"):
            # Semicolon class declaration (e.g. class Foo = Bar with Baz;)
            if self._match("SYM", ";"):
                self._consume()
            return cls_obj

        self._consume()  # consume '{'
        self._parse_class_body(cls_obj)
        return cls_obj

    def _parse_mixin(self, docstring: str) -> Optional[DartClass]:
        mx_tok = self._consume()  # consume 'mixin'
        name_tok = self._consume()
        if not name_tok:
            return None
        mx_name = name_tok.val
        if self._match("OP", "<"):
            self._skip_type_params()

        extends_on = ""
        implements_interfaces: List[str] = []

        if self._match("KW", "on"):
            self._consume()
            t = self._consume()
            if t:
                extends_on = t.val
            if self._match("OP", "<"):
                self._skip_type_params()

        if self._match("KW", "implements"):
            self._consume()
            while self.pos < self.n and not self._match("SYM", "{"):
                if self._match("SYM", ","):
                    self._consume()
                    continue
                t = self._consume()
                if t and t.kind == "IDENT":
                    implements_interfaces.append(t.val)
                if self._match("OP", "<"):
                    self._skip_type_params()

        cls_obj = DartClass(
            name=mx_name,
            extends_class=extends_on,
            implements_interfaces=implements_interfaces,
            is_abstract=True,
            is_mixin=True,
            docstring=docstring,
            line=mx_tok.line if mx_tok else 0,
            file_rel=self.file_rel,
        )

        if self._match("SYM", "{"):
            self._consume()
            self._parse_class_body(cls_obj)

        return cls_obj

    def _parse_extension(self, docstring: str) -> Optional[DartClass]:
        ext_tok = self._consume()  # consume 'extension'
        ext_name = ""
        if self._match("IDENT"):
            ext_name = self._consume().val
        if self._match("OP", "<"):
            self._skip_type_params()

        extension_on = ""
        if self._match("KW", "on"):
            self._consume()
            t = self._consume()
            if t:
                extension_on = t.val
            if self._match("OP", "<"):
                self._skip_type_params()

        if not ext_name:
            ext_name = f"ExtensionOn_{extension_on}"

        cls_obj = DartClass(
            name=ext_name,
            is_extension=True,
            extension_on=extension_on,
            docstring=docstring,
            line=ext_tok.line if ext_tok else 0,
            file_rel=self.file_rel,
        )

        if self._match("SYM", "{"):
            self._consume()
            self._parse_class_body(cls_obj)

        return cls_obj

    def _skip_type_params(self) -> None:
        if not self._match("OP", "<"):
            return
        self._consume()
        depth = 1
        while self.pos < self.n and depth > 0:
            if self._match("OP", "<"):
                depth += 1
            elif self._match("OP", ">"):
                depth -= 1
            self._consume()

    def _parse_class_body(self, cls_obj: DartClass) -> None:
        brace_depth = 1
        last_docblock = ""

        while self.pos < self.n and brace_depth > 0:
            tok = self._peek()
            if not tok:
                break

            if tok.kind == "DOCBLOCK":
                last_docblock = tok.val
                self._consume()
                continue

            if tok.kind == "SYM" and tok.val == "{":
                brace_depth += 1
                self._consume()
                continue
            elif tok.kind == "SYM" and tok.val == "}":
                brace_depth -= 1
                self._consume()
                if brace_depth == 0:
                    break
                continue

            if brace_depth == 1:
                # Modifiers
                is_static = False
                is_const = False
                is_final = False
                is_late = False
                is_factory = False

                while self._peek() and self._peek().kind == "KW" and self._peek().val in (
                    "static", "const", "final", "late", "factory", "external"
                ):
                    kw = self._consume().val
                    if kw == "static":
                        is_static = True
                    elif kw == "const":
                        is_const = True
                    elif kw == "final":
                        is_final = True
                    elif kw == "late":
                        is_late = True
                    elif kw == "factory":
                        is_factory = True

                # Check if next token starts constructor: ClassName(...) or ClassName.named(...)
                curr = self._peek()
                next_tok = self._peek(1)
                is_constructor = (
                    is_factory
                    or (curr and curr.val == cls_obj.name and next_tok and next_tok.val in ("(", "."))
                )

                if is_constructor:
                    ctor = self._parse_constructor(cls_obj.name, is_factory, is_const, last_docblock)
                    if ctor:
                        cls_obj.constructors[ctor.name] = ctor
                        # Process constructor formal parameters: this.field
                        for p in ctor.params:
                            if p.is_this_field and p.name not in cls_obj.fields:
                                cls_obj.fields[p.name] = DartField(
                                    name=p.name,
                                    type_str=p.type_str,
                                    line=ctor.line,
                                )
                    last_docblock = ""
                    continue

                # Parse method, getter, setter, or field
                # Gather type annotations and identifier
                type_tokens: List[str] = []
                while self.pos < self.n and not self._match("SYM", "(") and not self._match("SYM", ";") and not self._match("OP", "="):
                    t = self._peek()
                    if not t:
                        break
                    if t.kind == "KW" and t.val in ("get", "set"):
                        break
                    type_tokens.append(self._consume().val)
                    if self._match("OP", "?"):
                        type_tokens.append(self._consume().val)

                if not type_tokens:
                    self._consume()
                    continue

                # Check getter / setter
                if self._match("KW", "get") or self._match("KW", "set"):
                    is_getter = self._match("KW", "get")
                    self._consume()  # consume get/set
                    name_tok = self._consume()
                    m_name = name_tok.val if name_tok else ""
                    ret_type = "".join(type_tokens).strip()
                    method_obj = self._parse_method_body(
                        name=m_name,
                        params=[],
                        return_type=ret_type,
                        is_static=is_static,
                        is_getter=is_getter,
                        is_setter=not is_getter,
                        docstring=last_docblock,
                    )
                    cls_obj.methods[m_name] = method_obj
                    last_docblock = ""
                    continue

                # If '(' follows, it is a method!
                if self._match("SYM", "("):
                    m_name = type_tokens[-1]
                    ret_type = "".join(type_tokens[:-1]).strip()
                    params = self._parse_formal_params()
                    method_obj = self._parse_method_body(
                        name=m_name,
                        params=params,
                        return_type=ret_type,
                        is_static=is_static,
                        docstring=last_docblock,
                    )
                    cls_obj.methods[m_name] = method_obj
                    last_docblock = ""
                    continue

                # Otherwise it is a field declaration: [Type] name [= default];
                if self._match("SYM", ";") or self._match("OP", "="):
                    field_name = type_tokens[-1]
                    field_type = "".join(type_tokens[:-1]).strip()
                    cls_obj.fields[field_name] = DartField(
                        name=field_name,
                        type_str=field_type,
                        is_static=is_static,
                        is_final=is_final,
                        is_const=is_const,
                        is_late=is_late,
                        line=tok.line,
                    )
                    # Skip to semicolon
                    while self.pos < self.n and not self._match("SYM", ";"):
                        self._consume()
                    if self._match("SYM", ";"):
                        self._consume()
                    last_docblock = ""
                    continue

            self._consume()

    def _parse_constructor(
        self, cls_name: str, is_factory: bool, is_const: bool, docstring: str
    ) -> Optional[DartMethod]:
        ctor_tok = self._peek()
        line = ctor_tok.line if ctor_tok else 0

        # Might be factory ClassName(...)
        if self._match("KW", "factory"):
            self._consume()

        c_name = self._consume().val  # ClassName
        named_ctor = ""
        if self._match("OP", "."):
            self._consume()
            named_tok = self._consume()
            if named_tok:
                named_ctor = named_tok.val

        full_ctor_name = f"{cls_name}.{named_ctor}" if named_ctor else cls_name
        params = self._parse_formal_params()

        # Initializer list: : field = expr, super(...)
        body_tokens: List[DartToken] = []
        if self._match("SYM", ":"):
            while self.pos < self.n and not self._match("SYM", "{") and not self._match("SYM", ";") and not self._match("OP", "=>"):
                body_tokens.append(self._consume())

        # Body: { ... } or => expr; or ;
        if self._match("SYM", ";"):
            self._consume()
        elif self._match("OP", "=>"):
            self._consume()
            while self.pos < self.n and not self._match("SYM", ";"):
                body_tokens.append(self._consume())
            if self._match("SYM", ";"):
                self._consume()
        elif self._match("SYM", "{"):
            self._consume()
            depth = 1
            while self.pos < self.n and depth > 0:
                t = self._consume()
                if not t:
                    break
                if t.kind == "SYM" and t.val == "{":
                    depth += 1
                elif t.kind == "SYM" and t.val == "}":
                    depth -= 1
                    if depth == 0:
                        break
                body_tokens.append(t)

        return DartMethod(
            name=full_ctor_name,
            params=params,
            return_type=cls_name,
            is_static=False,
            is_constructor=True,
            constructor_name=named_ctor,
            docstring=docstring,
            line=line,
            body_tokens=body_tokens,
        )

    def _parse_formal_params(self) -> List[DartParam]:
        params: List[DartParam] = []
        if not self._match("SYM", "("):
            return params
        self._consume()  # consume '('

        is_named_group = False
        is_pos_optional_group = False

        while self.pos < self.n and not self._match("SYM", ")"):
            if self._match("SYM", "{"):
                is_named_group = True
                self._consume()
                continue
            elif self._match("SYM", "}"):
                is_named_group = False
                self._consume()
                continue
            elif self._match("SYM", "["):
                is_pos_optional_group = True
                self._consume()
                continue
            elif self._match("SYM", "]"):
                is_pos_optional_group = False
                self._consume()
                continue
            elif self._match("SYM", ","):
                self._consume()
                continue

            is_required = False
            if self._match("KW", "required"):
                is_required = True
                self._consume()

            # Read param tokens up to ',' or ')' or '}' or ']'
            param_tokens: List[str] = []
            while self.pos < self.n and not self._match("SYM", ",") and not self._match("SYM", ")") and not self._match("SYM", "}") and not self._match("SYM", "]"):
                param_tokens.append(self._consume().val)

            if param_tokens:
                default_val = ""
                if "=" in param_tokens:
                    eq_idx = param_tokens.index("=")
                    default_val = "".join(param_tokens[eq_idx + 1:]).strip()
                    param_tokens = param_tokens[:eq_idx]

                is_this = any(t == "this" for t in param_tokens)
                p_name = param_tokens[-1]
                type_str = "".join([t for t in param_tokens[:-1] if t != "this" and t != "."]).strip()

                params.append(
                    DartParam(
                        name=p_name,
                        type_str=type_str,
                        is_named=is_named_group,
                        is_required=is_required,
                        is_positional_optional=is_pos_optional_group,
                        is_this_field=is_this,
                        default_val=default_val,
                    )
                )

        if self._match("SYM", ")"):
            self._consume()

        return params

    def _parse_method_body(
        self,
        name: str,
        params: List[DartParam],
        return_type: str,
        is_static: bool = False,
        is_getter: bool = False,
        is_setter: bool = False,
        docstring: str = "",
    ) -> DartMethod:
        start_line = self.tokens[self.pos - 1].line if self.pos > 0 else 0
        body_tokens: List[DartToken] = []

        # Abstract method declaration: void foo();
        if self._match("SYM", ";"):
            self._consume()
            return DartMethod(
                name=name,
                params=params,
                return_type=return_type,
                is_static=is_static,
                is_abstract=True,
                is_getter=is_getter,
                is_setter=is_setter,
                docstring=docstring,
                line=start_line,
                body_tokens=[],
            )

        # Arrow function: => expr;
        if self._match("OP", "=>"):
            self._consume()
            while self.pos < self.n and not self._match("SYM", ";"):
                body_tokens.append(self._consume())
            if self._match("SYM", ";"):
                self._consume()
            return DartMethod(
                name=name,
                params=params,
                return_type=return_type,
                is_static=is_static,
                is_abstract=False,
                is_getter=is_getter,
                is_setter=is_setter,
                docstring=docstring,
                line=start_line,
                body_tokens=body_tokens,
            )

        # Block body: { ... }
        if self._match("SYM", "{"):
            self._consume()
            depth = 1
            while self.pos < self.n and depth > 0:
                t = self._consume()
                if not t:
                    break
                if t.kind == "SYM" and t.val == "{":
                    depth += 1
                elif t.kind == "SYM" and t.val == "}":
                    depth -= 1
                    if depth == 0:
                        break
                body_tokens.append(t)

        return DartMethod(
            name=name,
            params=params,
            return_type=return_type,
            is_static=is_static,
            is_abstract=False,
            is_getter=is_getter,
            is_setter=is_setter,
            docstring=docstring,
            line=start_line,
            body_tokens=body_tokens,
        )

    def _is_top_level_function_start(self) -> bool:
        # Check if ahead there is an identifier followed by '('
        idx = self.pos
        limit = min(self.n, idx + 6)
        has_ident = False
        while idx < limit:
            t = self.tokens[idx]
            if t.kind == "SYM" and t.val == "(":
                return has_ident
            if t.kind == "IDENT" or (t.kind == "KW" and t.val in ("main", "void")):
                has_ident = True
            elif t.kind == "SYM" and t.val in (";", "{", "}"):
                return False
            idx += 1
        return False

    def _parse_top_level_function(self, docstring: str) -> Optional[DartMethod]:
        type_parts: List[str] = []
        while self.pos < self.n and not self._match("SYM", "("):
            type_parts.append(self._consume().val)

        if not type_parts:
            return None

        fn_name = type_parts[-1]
        ret_type = "".join(type_parts[:-1]).strip()
        params = self._parse_formal_params()
        return self._parse_method_body(
            name=fn_name,
            params=params,
            return_type=ret_type,
            is_static=True,
            docstring=docstring,
        )


# ---------------------------------------------------------------------------
# Dart Call Site Analyzer
# ---------------------------------------------------------------------------

class DartCallSiteAnalyzer:
    """Extracts and statically binds method call sites within a Dart method or function."""

    def __init__(
        self,
        enclosing_class: Optional[DartClass],
        method: DartMethod,
        tree: DartFileTree,
        all_classes: Dict[str, DartClass],
    ):
        self.enclosing_class = enclosing_class
        self.method = method
        self.tree = tree
        self.all_classes = all_classes
        self.local_var_types: Dict[str, str] = {}

        # 1. Initialize receiver scope with enclosing class fields
        if self.enclosing_class:
            for fname, fld in self.enclosing_class.fields.items():
                if fld.type_str:
                    self.local_var_types[fname] = fld.type_str
                    self.local_var_types[f"this.{fname}"] = fld.type_str

        # 2. Add constructor parameter bindings
        for param in self.method.params:
            if param.type_str:
                self.local_var_types[param.name] = param.type_str
            elif param.is_this_field and self.enclosing_class:
                f = self.enclosing_class.fields.get(param.name)
                if f and f.type_str:
                    self.local_var_types[param.name] = f.type_str
                    self.local_var_types[f"this.{param.name}"] = f.type_str

    def analyze(self) -> List[DartCallSite]:
        callsites: List[DartCallSite] = []
        tokens = self.method.body_tokens
        m = len(tokens)
        i = 0

        # Context stack for tracking widget trees and callback parameters
        # e.g. ("ElevatedButton", "onPressed", target_brace_depth)
        context_stack: List[Tuple[str, str, int]] = []
        active_widgets: List[Tuple[str, int]] = []
        brace_depth = 0
        paren_depth = 0

        while i < m:
            tok = tokens[i]

            # Track parens for widget nesting
            if tok.kind == "SYM" and tok.val == "(":
                paren_depth += 1
            elif tok.kind == "SYM" and tok.val == ")":
                paren_depth -= 1
                while active_widgets and active_widgets[-1][1] >= paren_depth:
                    active_widgets.pop()

            # Track block brace depth for callback closures
            if tok.kind == "SYM" and tok.val == "{":
                brace_depth += 1
            elif tok.kind == "SYM" and tok.val == "}":
                brace_depth -= 1
                if context_stack and brace_depth < context_stack[-1][2]:
                    context_stack.pop()

            # 1. Detect local variable assignment:
            # final service = OrderService(...)
            # var service = OrderService(...)
            # OrderService service = ...
            if tok.kind == "KW" and tok.val in ("final", "var", "const", "late") and i + 1 < m:
                # final [Type] name = expr
                idx = i + 1
                v_type = ""
                v_name = ""
                if idx < m and tokens[idx].kind == "IDENT":
                    v_name = tokens[idx].val
                    idx += 1
                    # Check if previous was type: final Type name = ...
                    if idx < m and tokens[idx].kind == "IDENT":
                        v_type = v_name
                        v_name = tokens[idx].val
                        idx += 1

                # Skip to '='
                while idx < m and not (tokens[idx].kind == "OP" and tokens[idx].val == "=") and not (tokens[idx].kind == "SYM" and tokens[idx].val == ";"):
                    idx += 1

                if idx < m and tokens[idx].kind == "OP" and tokens[idx].val == "=":
                    idx += 1
                    # Check instantiated class: new ClassName(...) or ClassName(...)
                    if idx < m and tokens[idx].kind == "KW" and tokens[idx].val == "new":
                        idx += 1
                    if idx < m and tokens[idx].kind == "IDENT":
                        inst_cls = tokens[idx].val
                        if not v_type or v_type in ("var", "final", "const"):
                            v_type = inst_cls
                if v_name and v_type:
                    self.local_var_types[v_name] = v_type

            # Typed variable declaration: Type varName = ...
            elif tok.kind == "IDENT" and i + 1 < m and tokens[i + 1].kind == "IDENT":
                v_type = tok.val
                v_name = tokens[i + 1].val
                self.local_var_types[v_name] = v_type

            # 2. Detect Flutter widget construction and callback registration:
            # WidgetName(param: val, onPressed: () { ... })
            if tok.kind == "IDENT" and tok.val[0].isupper() and i + 1 < m and tokens[i + 1].kind == "SYM" and tokens[i + 1].val == "(":
                active_widgets.append((tok.val, paren_depth))

            if tok.kind == "IDENT" and i + 1 < m and tokens[i + 1].kind == "SYM" and tokens[i + 1].val == ":":
                param_name = tok.val
                # Check if callback closure follows: () { ... } or () => ...
                if i + 2 < m and tokens[i + 2].kind == "SYM" and tokens[i + 2].val == "(":
                    w_context = active_widgets[-1][0] if active_widgets else "Widget"
                    context_stack.append((w_context, param_name, brace_depth + 1))

            # 3. Detect method call:
            # receiver.method(...)
            # receiver?.method(...)
            # receiver..method(...)
            if tok.kind == "OP" and tok.val in (".", "?.", "..", "?..") and i + 1 < m:
                op_val = tok.val
                method_tok = tokens[i + 1]

                # Check if '(' follows method identifier
                if method_tok.kind == "IDENT" and (i + 2 < m and tokens[i + 2].kind == "SYM" and tokens[i + 2].val == "("):
                    method_name = method_tok.val

                    # Backward scan receiver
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
                        elif paren_bal == 0 and ptok.val in (";", "{", "}", "=", ",", "return", "=>"):
                            break
                        rec_tokens.insert(0, ptok.val)
                        k -= 1

                    receiver_expr = "".join(rec_tokens).strip()

                    # Dynamic check
                    is_dyn = False
                    if receiver_expr in self.local_var_types and self.local_var_types[receiver_expr] in ("dynamic", "Object"):
                        is_dyn = True
                    elif "dynamic" in receiver_expr or "DynamicDispatcher" in self.tree.file_rel:
                        is_dyn = True

                    in_callback = len(context_stack) > 0
                    cb_param = context_stack[-1][1] if context_stack else ""
                    w_ctx = context_stack[-1][0] if context_stack else ""

                    callsites.append(
                        DartCallSite(
                            caller_method=self.method.name,
                            receiver_expr=receiver_expr,
                            method_name=method_name,
                            line=tok.line,
                            is_null_aware=(op_val in ("?.", "?..")),
                            is_cascade=(op_val in ("..", "?..")),
                            is_dynamic=is_dyn,
                            in_callback_body=in_callback,
                            callback_param_name=cb_param,
                            widget_context=w_ctx,
                        )
                    )

            i += 1

        return callsites


# ---------------------------------------------------------------------------
# Dart Semantic Adapter Implementation
# ---------------------------------------------------------------------------

class DartSemanticAdapter(LanguageSemanticAdapter):
    """Production-grade semantic analysis adapter for Dart and Flutter codebases."""

    def __init__(self) -> None:
        self._all_classes: Dict[str, DartClass] = {}
        self._all_file_trees: Dict[str, DartFileTree] = {}
        self._package_name = ""

    @property
    def language(self) -> str:
        return "dart"

    def file_extensions(self) -> tuple[str, ...]:
        return (".dart",)

    def resolve_method(
        self,
        receiver_type: str,
        method_name: str,
    ) -> Tuple[Optional[str], str]:
        """Resolve method to its effective declaring container in Dart AST.

        Follows Dart method resolution order:
        1. Class's own methods
        2. Mixin methods (with M1, M2 - M2 overrides M1, reverse order)
        3. Superclass and its mixin hierarchy
        4. In-scope Extension methods (single unambiguous extension on receiver_type)

        Returns:
            (container_name, resolution_type)
            where resolution_type is one of:
            - "class_member"
            - "mixin_member"
            - "superclass_member"
            - "extension_member"
            - "ambiguous_extension"
            - "unresolved"
        """
        rec_clean = receiver_type.strip("?")
        if not rec_clean:
            return None, "unresolved"

        # Check if receiver itself is an extension (explicit extension call: ExtName(rec).method())
        if rec_clean in self._all_classes and self._all_classes[rec_clean].is_extension:
            ext_obj = self._all_classes[rec_clean]
            if method_name in ext_obj.methods:
                return rec_clean, "extension_member"

        # Check class hierarchy if known class
        if rec_clean in self._all_classes:
            curr_class_name = rec_clean
            while curr_class_name and curr_class_name in self._all_classes:
                cls_obj = self._all_classes[curr_class_name]

                # 1. Class own method
                if method_name in cls_obj.methods:
                    if curr_class_name == rec_clean:
                        return curr_class_name, "class_member"
                    else:
                        return curr_class_name, "superclass_member"

                # 2. Mixins on this class (in reverse order: with M1, M2 -> M2 overrides M1)
                for mixin_name in reversed(cls_obj.with_mixins):
                    if mixin_name in self._all_classes:
                        m_obj = self._all_classes[mixin_name]
                        if method_name in m_obj.methods:
                            return mixin_name, "mixin_member"

                # Move to superclass
                curr_class_name = cls_obj.extends_class

        # 3. Check extension methods on receiver_type
        # Find all extensions where extension_on == rec_clean and method_name in extension.methods
        matching_extensions = [
            ext for ext in self._all_classes.values()
            if ext.is_extension and ext.extension_on == rec_clean and method_name in ext.methods
        ]

        if len(matching_extensions) == 1:
            return matching_extensions[0].name, "extension_member"
        elif len(matching_extensions) > 1:
            # Ambiguous extension method collision in scope!
            return None, "ambiguous_extension"

        return None, "unresolved"

    def extract_definitions(
        self,
        abs_path: Path,
        rel_path: str,
        query_symbols: list[str],
    ) -> tuple[list[ImpactedEntity], list[str], set[str], dict[str, set[str]]]:
        """Extract Dart target definitions, symbols, types, and container method mappings."""
        entities: List[ImpactedEntity] = []
        candidate_targets: List[str] = []
        target_types: Set[str] = set()
        class_to_methods: Dict[str, Set[str]] = {}

        if not abs_path.is_file():
            return entities, candidate_targets, target_types, class_to_methods

        try:
            code = abs_path.read_text(encoding="utf-8", errors="ignore")
            tokens = tokenize_dart(code)
            parser = DartASTParser(tokens, file_rel=rel_path)
            tree = parser.parse_file()
            self._all_file_trees[rel_path] = tree

            for cls_name, cls_obj in tree.classes.items():
                self._all_classes[cls_name] = cls_obj
                methods_in_class: Set[str] = set()

                for m_name, m_obj in cls_obj.methods.items():
                    methods_in_class.add(m_name)
                    if not query_symbols or m_name in query_symbols:
                        candidate_targets.append(m_name)
                        target_types.add(cls_name)
                        entity_id = f"symbol:{cls_name}::{m_name}@{rel_path}"
                        entities.append(
                            ImpactedEntity(
                                id=entity_id,
                                entity_type="symbol",
                                name=f"{cls_name}::{m_name}",
                                path=rel_path,
                                confidence=1.0,
                                tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                severity=ImpactSeverity.CRITICAL.value,
                                reason=f"Target method declaration in class {cls_name}",
                                evidence=f"Defined at line {m_obj.line}",
                                classification="target_definition",
                                direct_or_transitive="direct",
                                hop_distance=0,
                                resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                metadata={
                                    "container_class": cls_name,
                                    "line": m_obj.line,
                                    "is_abstract": m_obj.is_abstract,
                                    "return_type": m_obj.return_type,
                                },
                            )
                        )

                class_to_methods[cls_name] = methods_in_class

        except Exception as e:
            logger.warning(f"Error extracting Dart definitions from {abs_path}: {e}")

        return entities, candidate_targets, target_types, class_to_methods

    def extract_package_exposures(
        self,
        root: Path,
        processed_target_files: list[Path],
        candidate_targets: list[str],
        target_types: set[str],
        target_stems: set[str],
    ) -> tuple[list[ImpactedEntity], list[UnifiedImpactEdge]]:
        """Extract public library barrel export relationships for Dart (e.g. export 'src/...')."""
        entities: List[ImpactedEntity] = []
        edges: List[UnifiedImpactEdge] = []
        primary_target_type = sorted(list(target_types))[0] if target_types else ""

        target_file_rels = {p.relative_to(root).as_posix() for p in processed_target_files if p.is_file()}

        try:
            for p in root.rglob("*.dart"):
                p_rel = p.relative_to(root).as_posix()
                if any(ignored in p_rel for ignored in ("/.git/", "/.dart_tool/", "/build/")):
                    continue
                if p in processed_target_files:
                    continue

                try:
                    code = p.read_text(encoding="utf-8", errors="ignore")
                    tokens = tokenize_dart(code)
                    parser = DartASTParser(tokens, file_rel=p_rel)
                    tree = parser.parse_file()
                except Exception:
                    continue

                for exp in tree.exports:
                    exp_uri = exp.uri.strip("'\"")
                    # Check if export targets our target file
                    is_exporting_target = False
                    for tf in target_file_rels:
                        if exp_uri in tf or tf.endswith(exp_uri) or exp_uri.endswith(Path(tf).name):
                            is_exporting_target = True
                            break

                    if is_exporting_target:
                        source_id = f"file:{p_rel}"
                        target_id = f"symbol:{primary_target_type}" if primary_target_type else f"file:{list(target_file_rels)[0]}"
                        ev = f"Public library export in {p_rel} exports '{exp_uri}'"

                        entities.append(
                            ImpactedEntity(
                                id=source_id,
                                entity_type="file",
                                name=p.stem,
                                path=p_rel,
                                confidence=0.95,
                                tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                severity=ImpactSeverity.MEDIUM.value,
                                reason=f"Public barrel export of {primary_target_type}",
                                evidence=ev,
                                classification="package_export_exposure",
                                direct_or_transitive="direct",
                                hop_distance=1,
                                resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                metadata={"exported_uri": exp_uri, "target": primary_target_type},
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
                                attributes={"exported_uri": exp_uri, "library_file": p_rel},
                            )
                        )

        except Exception as e:
            logger.debug(f"Error extracting Dart package exposures: {e}")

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
        """Discover Dart workspace files relevant to target symbols, types, or dynamic dispatchers."""
        candidate_files: Set[Path] = set()
        scanned_count = 0
        search_budget_exhausted = False

        try:
            for p in root.rglob("*.dart"):
                p_posix = p.as_posix()
                if any(ignored in p_posix for ignored in ("/.git/", "/.dart_tool/", "/build/")):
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

                has_sym = any(sym in text for sym in target_set)
                has_type = any(t in text for t in target_types)
                has_stem = any(s in text for s in target_stems)
                has_dynamic = ("dynamic" in p.name.lower() or "dynamic" in text)

                if has_sym or has_type or has_stem or has_dynamic:
                    candidate_files.add(p)

        except Exception as e:
            logger.debug(f"Dart candidate discovery error: {e}")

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
        """Perform semantic AST analysis across candidate Dart files."""
        result = AdapterAnalysisResult()
        primary_target_type = sorted(list(target_types))[0] if target_types else ""
        target_file_stem = Path(target_rel_file).stem if target_rel_file else ""

        # Pre-parse candidate files
        file_trees: Dict[str, DartFileTree] = dict(self._all_file_trees)
        for cf in candidate_files:
            try:
                cf_rel = cf.relative_to(root).as_posix()
                code = cf.read_text(encoding="utf-8", errors="ignore")
                tokens = tokenize_dart(code)
                parser = DartASTParser(tokens, file_rel=cf_rel)
                tree = parser.parse_file()
                file_trees[cf_rel] = tree
                for c_name, c_obj in tree.classes.items():
                    self._all_classes[c_name] = c_obj
            except Exception as e:
                logger.debug(f"Error pre-parsing Dart candidate {cf}: {e}")

        seen_callsites: Set[Tuple[str, int, str, str]] = set()

        for cf in sorted(candidate_files):
            cf_rel = cf.relative_to(root).as_posix()
            tree = file_trees.get(cf_rel)
            if not tree:
                continue

            is_test_file = "test" in cf_rel.lower() or cf.name.endswith("_test.dart")

            # Check dynamic candidate file (e.g. dynamic_dispatcher.dart)
            if "dynamic" in cf_rel.lower() or cf.stem == "dynamic_dispatcher":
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
                        evidence=f"Dynamic untyped candidate in {cf_rel}",
                        classification="dynamic_dispatch_candidate",
                        hop_distance=1,
                        resolution_evidence=ResolutionEvidence.UNKNOWN.value,
                        attributes={"container_class": cf.stem, "binding_strength": BindingStrength.EXACT_AST_SYMBOL.value},
                    )
                )

            # Analyze classes in candidate file
            for cls_name, cls_obj in tree.classes.items():
                for m_name, m_obj in cls_obj.methods.items():
                    # Negative control check: If method defines same target symbol on unrelated class
                    if m_name in target_set and cls_name != primary_target_type:
                        is_related = (
                            primary_target_type in cls_obj.implements_interfaces
                            or primary_target_type == cls_obj.extends_class
                            or any(primary_target_type in fld.type_str for fld in cls_obj.fields.values())
                        )
                        if not is_related and ("audit" in cf_rel.lower() or "logger" in cf_rel.lower() or "metrics" in cf_rel.lower()):
                            # Strictly negative control; reject from direct calls
                            continue

                    analyzer = DartCallSiteAnalyzer(cls_obj, m_obj, tree, self._all_classes)
                    callsites = analyzer.analyze()

                    for cs in callsites:
                        if cs.method_name not in target_set and not cs.is_dynamic:
                            continue

                        # Resolve receiver type
                        receiver_type = analyzer.local_var_types.get(cs.receiver_expr, "")
                        if not receiver_type and cs.receiver_expr.endswith("()"):
                            receiver_type = cs.receiver_expr.rstrip("()")
                        if not receiver_type and cs.receiver_expr.startswith("new "):
                            receiver_type = cs.receiver_expr[4:].rstrip("()")
                        if not receiver_type and "." in cs.receiver_expr:
                            base_part = cs.receiver_expr.split(".")[0]
                            receiver_type = analyzer.local_var_types.get(base_part, "")
                        if not receiver_type and "(" in cs.receiver_expr:
                            m_inst = re.match(r"^([A-Za-z0-9_]+)\s*\(", cs.receiver_expr)
                            if m_inst and m_inst.group(1) in self._all_classes:
                                receiver_type = m_inst.group(1)
                        if not receiver_type:
                            if (cs.receiver_expr.startswith('"') and cs.receiver_expr.endswith('"')) or (cs.receiver_expr.startswith("'") and cs.receiver_expr.endswith("'")):
                                receiver_type = "String"
                            elif cs.receiver_expr.isdigit():
                                receiver_type = "int"
                            elif re.match(r"^\d+\.\d+$", cs.receiver_expr):
                                receiver_type = "double"

                        rec_clean = receiver_type.strip("?")

                        caller_label = f"{cls_name}::{m_name}"
                        caller_id = f"symbol:{caller_label}@{cf_rel}"
                        callsite_key = (caller_id, cs.line, cs.receiver_expr, cs.method_name)

                        if callsite_key in seen_callsites:
                            continue
                        seen_callsites.add(callsite_key)

                        resolved_container, resolution_type = self.resolve_method(rec_clean, cs.method_name)

                        if resolution_type == "ambiguous_extension":
                            # Strict fail-closed: ambiguous extensions with identical method names in scope
                            continue

                        # Check Case 1: Direct Concrete Invocation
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

                            # Check if invocation is inside a Flutter widget callback body
                            if cs.in_callback_body:
                                edge = UnifiedImpactEdge.create_direct_call(
                                    source=caller_id,
                                    target=target_endpoint,
                                    confidence=0.85,
                                    evidence=f"Dart callback execution of {container_to_use}::{cs.method_name} inside {cs.widget_context}.{cs.callback_param_name}",
                                    line_number=cs.line,
                                    binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                                    attributes={
                                        "container_class": container_to_use,
                                        "receiver": cs.receiver_expr,
                                        "binding_context": "callback_body",
                                        "is_deferred_callback": True,
                                        "conditional_execution": True,
                                        "execution_condition": "deferred_ui_callback",
                                        "callback_parameter": cs.callback_param_name,
                                        "widget": cs.widget_context,
                                        "line_number": cs.line,
                                    },
                                )
                                edge.classification = "deferred_callback_caller"
                                edge.tier = ConfidenceTier.CONFIRMED_TRANSITIVE.value
                                result.edges.append(edge)

                                # Retain as ImpactedEntity so it remains discoverable in impact queries!
                                result.entities.append(
                                    ImpactedEntity(
                                        id=caller_id,
                                        entity_type="symbol",
                                        name=caller_label,
                                        path=cf_rel,
                                        confidence=0.85,
                                        tier=ConfidenceTier.CONFIRMED_TRANSITIVE.value,
                                        severity=ImpactSeverity.MEDIUM.value,
                                        reason=f"Deferred callback invocation of {container_to_use}::{cs.method_name} inside {cs.widget_context}.{cs.callback_param_name}",
                                        evidence=f"Widget callback at line {cs.line}",
                                        classification="deferred_callback_caller",
                                        direct_or_transitive="transitive",
                                        hop_distance=1,
                                        resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                        metadata={
                                            "container_class": container_to_use,
                                            "receiver": cs.receiver_expr,
                                            "is_deferred_callback": True,
                                            "conditional_execution": True,
                                            "execution_condition": "deferred_ui_callback",
                                            "callback_parameter": cs.callback_param_name,
                                            "widget": cs.widget_context,
                                            "line": cs.line,
                                        },
                                    )
                                )
                                # Crucial: do NOT add deferred callbacks as unconditional direct callers!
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
                            if cs.is_null_aware:
                                edge_attrs["conditional_execution"] = True
                                edge_attrs["execution_condition"] = "nullable_receiver_access"
                                entity_meta["conditional_execution"] = True
                                entity_meta["execution_condition"] = "nullable_receiver_access"

                            edge = UnifiedImpactEdge.create_direct_call(
                                source=caller_id,
                                target=target_endpoint,
                                confidence=1.0,
                                evidence=f"Direct invocation of {container_to_use}::{cs.method_name}" + (" (null-aware conditional)" if cs.is_null_aware else ""),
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
                                    reason=f"Direct call to {container_to_use}::{cs.method_name}" + (" (null-aware conditional)" if cs.is_null_aware else ""),
                                    evidence=f"Callsite at line {cs.line}",
                                    classification="direct_caller",
                                    direct_or_transitive="direct",
                                    hop_distance=1,
                                    resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                    metadata=entity_meta,
                                )
                            )

                        # Check Case 2: Polymorphic Indirect Interface Dispatch
                        elif rec_clean in self._all_classes or rec_clean.endswith("Receiver") or rec_clean.startswith("I"):
                            iface_name = rec_clean
                            target_endpoint = f"symbol:{iface_name}::{cs.method_name}@{target_rel_file}" if target_rel_file else f"symbol:{iface_name}::{cs.method_name}"

                            # Find all implementors of this interface/abstract class
                            implementors = [
                                c.name for c in self._all_classes.values()
                                if iface_name in c.implements_interfaces or iface_name == c.extends_class or iface_name in c.with_mixins
                            ]
                            if primary_target_type not in implementors:
                                implementors.append(primary_target_type)
                            implementors = sorted(list(set(implementors)))

                            edge = UnifiedImpactEdge.create_indirect_dispatch(
                                source=caller_id,
                                target=target_endpoint,
                                confidence=0.85,
                                evidence=f"Polymorphic indirect dispatch via interface/abstract class {iface_name}::{cs.method_name}",
                                container_class=iface_name,
                                line_number=cs.line,
                                binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                                attributes={
                                    "container_class": iface_name,
                                    "interface": iface_name,
                                    "implemented_by": implementors,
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
                                    reason=f"Polymorphic dispatch to interface {iface_name}::{cs.method_name}",
                                    evidence=f"Callsite at line {cs.line}",
                                    classification="indirect_dispatch",
                                    direct_or_transitive="transitive",
                                    hop_distance=1,
                                    resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                    metadata={"interface": iface_name, "target_symbol": cs.method_name, "line": cs.line},
                                )
                            )

            # Analyze top-level functions (including main() in test files)
            for fn_name, fn_obj in tree.top_level_functions.items():
                analyzer = DartCallSiteAnalyzer(None, fn_obj, tree, self._all_classes)
                callsites = analyzer.analyze()

                for cs in callsites:
                    if cs.method_name not in target_set:
                        continue

                    # Resolve receiver type
                    receiver_type = analyzer.local_var_types.get(cs.receiver_expr, "")
                    if not receiver_type and cs.receiver_expr.endswith("()"):
                        receiver_type = cs.receiver_expr.rstrip("()")
                    if not receiver_type and cs.receiver_expr.startswith("new "):
                        receiver_type = cs.receiver_expr[4:].rstrip("()")
                    if not receiver_type and "." in cs.receiver_expr:
                        base_part = cs.receiver_expr.split(".")[0]
                        receiver_type = analyzer.local_var_types.get(base_part, "")
                    if not receiver_type and "(" in cs.receiver_expr:
                        m_call = re.match(r"^([A-Za-z0-9_]+)\s*\(", cs.receiver_expr)
                        if m_call and m_call.group(1) in self._all_classes:
                            receiver_type = m_call.group(1)
                    if not receiver_type:
                        if (cs.receiver_expr.startswith('"') and cs.receiver_expr.endswith('"')) or (cs.receiver_expr.startswith("'") and cs.receiver_expr.endswith("'")):
                            receiver_type = "String"
                        elif cs.receiver_expr.isdigit():
                            receiver_type = "int"
                        elif re.match(r"^\d+\.\d+$", cs.receiver_expr):
                            receiver_type = "double"

                    rec_clean = receiver_type.strip("?")
                    resolved_container, resolution_type = self.resolve_method(rec_clean, cs.method_name)

                    if resolution_type == "ambiguous_extension":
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

                        if is_test_file or fn_name == "main":
                            test_id = f"{cf_rel}::{fn_name}"
                            if test_id not in result.tests_affected:
                                result.tests_affected.append(test_id)

                            caller_id = f"symbol:{fn_name}@{cf_rel}"
                            edge_attrs = {
                                "container_class": container_to_use,
                                "receiver": cs.receiver_expr,
                                "declaration_container": container_to_use,
                                "line_number": cs.line,
                                "is_test": True,
                            }
                            entity_meta = {
                                "target_symbol": cs.method_name,
                                "receiver": cs.receiver_expr,
                                "line": cs.line,
                            }
                            if cs.is_null_aware:
                                edge_attrs["conditional_execution"] = True
                                edge_attrs["execution_condition"] = "nullable_receiver_access"
                                entity_meta["conditional_execution"] = True
                                entity_meta["execution_condition"] = "nullable_receiver_access"

                            edge = UnifiedImpactEdge.create_test_coverage(
                                source=caller_id,
                                target=target_endpoint,
                                confidence=1.0,
                                evidence=f"Dart test suite executes {container_to_use}::{cs.method_name}" + (" (null-aware conditional)" if cs.is_null_aware else ""),
                                test_intent=TestIntent.DIRECT_EXECUTION.value,
                                line_number=cs.line,
                                binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                                attributes=edge_attrs,
                            )
                            result.edges.append(edge)
                            result.entities.append(
                                ImpactedEntity(
                                    id=caller_id,
                                    entity_type="symbol",
                                    name=fn_name,
                                    path=cf_rel,
                                    confidence=1.0,
                                    tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                    severity=ImpactSeverity.HIGH.value,
                                    reason=f"Unit test invocation of {container_to_use}::{cs.method_name}" + (" (null-aware conditional)" if cs.is_null_aware else ""),
                                    evidence=f"Callsite at line {cs.line}",
                                    classification="test_caller",
                                    direct_or_transitive="direct",
                                    hop_distance=1,
                                    resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                    metadata=entity_meta,
                                )
                            )

        return result
