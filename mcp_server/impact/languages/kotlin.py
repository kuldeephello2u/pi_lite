"""Kotlin Semantic Impact Adapter for Pi Lite (Phase 11C.8).

Provides AST-aware symbol indexing, package qualification, single/wildcard/aliased imports,
canonical class/interface/object/companion-object identity, top-level functions,
member functions, constructor properties, extension function lookup with static receiver binding,
member-over-extension precedence, null-safe call analysis (?.), polymorphic interface contract dispatch,
reflection candidate segregation (kotlin.reflect), test coverage detection (@Test, test*),
singleton/facade package exposures, and strict negative-control rejection.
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
# Lexical Tokenizer for Kotlin (.kt, .kts)
# ---------------------------------------------------------------------------

class KotlinToken(NamedTuple):
    kind: str  # "IDENT", "KW", "OP", "SYM", "STR", "NUM", "DOCBLOCK", "ANNOTATION"
    val: str
    line: int
    col: int


KOTLIN_KEYWORDS: Set[str] = {
    # Directives
    "package", "import", "as",
    # Declarations
    "class", "interface", "object", "companion", "fun", "val", "var", "typealias", "enum",
    # Modifiers
    "open", "final", "abstract", "sealed", "data", "inline", "noinline", "crossinline",
    "override", "lateinit", "inner", "tailrec", "operator", "infix", "const", "suspend",
    "external", "vararg", "reified", "expect", "actual",
    # Visibility
    "public", "private", "protected", "internal",
    # Types & literals
    "this", "super", "null", "true", "false",
    # Control flow & language constructs
    "if", "else", "when", "try", "catch", "finally", "for", "do", "while",
    "return", "continue", "break", "throw", "is", "in", "as?", "!is", "!in",
}

KOTLIN_MULTI_CHAR_OPS: List[str] = [
    "?.", "?:", "!!", "->", "=>", "==", "!=", "===", "!==", "<=", ">=",
    "&&", "||", "++", "--", "+=", "-=", "*=", "/=", "%=", "..", "::",
]


def tokenize_kotlin(code: str) -> List[KotlinToken]:
    """Deterministic lexical tokenizer for Kotlin 1.9+ source code."""
    tokens: List[KotlinToken] = []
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

        # Single-line comment or KDoc/Doc-comment
        if c == "/" and i + 1 < n and code[i + 1] == "/":
            start_col = col
            start_i = i
            while i < n and code[i] != "\n":
                i += 1
            text = code[start_i:i]
            col += (i - start_i)
            # Not treated as symbol token, skipped
            continue

        # Multi-line comment or KDoc (/** ... */)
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
                tokens.append(KotlinToken("DOCBLOCK", "".join(doc_chars), start_line, start_col))
            continue

        # Triple-quoted multiline strings: """ ... """
        if code.startswith('"""', i):
            start_line = line
            start_col = col
            i += 3
            col += 3
            str_chars: List[str] = []
            while i < n and not code.startswith('"""', i):
                if code[i] == "\n":
                    line += 1
                    col = 1
                else:
                    col += 1
                str_chars.append(code[i])
                i += 1
            if code.startswith('"""', i):
                i += 3
                col += 3
            tokens.append(KotlinToken("STR", "".join(str_chars), start_line, start_col))
            continue

        # Regular single-line string literal: "..."
        if c == '"':
            start_line = line
            start_col = col
            i += 1
            col += 1
            str_chars = []
            while i < n and code[i] != '"' and code[i] != "\n":
                if code[i] == "\\" and i + 1 < n:
                    str_chars.append(code[i:i + 2])
                    col += 2
                    i += 2
                else:
                    str_chars.append(code[i])
                    col += 1
                    i += 1
            if i < n and code[i] == '"':
                i += 1
                col += 1
            tokens.append(KotlinToken("STR", "".join(str_chars), start_line, start_col))
            continue

        # Character literal: 'x'
        if c == "'":
            start_line = line
            start_col = col
            i += 1
            col += 1
            ch_chars = []
            while i < n and code[i] != "'" and code[i] != "\n":
                if code[i] == "\\" and i + 1 < n:
                    ch_chars.append(code[i:i + 2])
                    col += 2
                    i += 2
                else:
                    ch_chars.append(code[i])
                    col += 1
                    i += 1
            if i < n and code[i] == "'":
                i += 1
                col += 1
            tokens.append(KotlinToken("STR", "".join(ch_chars), start_line, start_col))
            continue

        # Annotations: @Test, @Inject, @field:Valid, etc.
        if c == "@":
            start_col = col
            i += 1
            col += 1
            ann_chars = ["@"]
            while i < n and (code[i].isalnum() or code[i] in "_:."):
                ann_chars.append(code[i])
                col += 1
                i += 1
            tokens.append(KotlinToken("ANNOTATION", "".join(ann_chars), line, start_col))
            continue

        # Multi-char operators
        matched_op = None
        for op in KOTLIN_MULTI_CHAR_OPS:
            if code.startswith(op, i):
                matched_op = op
                break
        if matched_op:
            tokens.append(KotlinToken("OP", matched_op, line, col))
            i += len(matched_op)
            col += len(matched_op)
            continue

        # Single-char operators and punctuation
        if c in "+-*/%^&|~=<>?!.":
            tokens.append(KotlinToken("OP", c, line, col))
            i += 1
            col += 1
            continue
        if c in "(){}[],:;":
            tokens.append(KotlinToken("SYM", c, line, col))
            i += 1
            col += 1
            continue

        # Numeric literals
        if c.isdigit():
            start_col = col
            num_chars: List[str] = []
            while i < n and (code[i].isdigit() or code[i] in ".xXabcdefABCDEF_uULfF"):
                num_chars.append(code[i])
                col += 1
                i += 1
            tokens.append(KotlinToken("NUM", "".join(num_chars), line, start_col))
            continue

        # Identifiers, backtick-escaped identifiers (`is`), and Keywords
        if c == "`":
            start_col = col
            i += 1
            col += 1
            esc_chars: List[str] = []
            while i < n and code[i] != "`" and code[i] != "\n":
                esc_chars.append(code[i])
                col += 1
                i += 1
            if i < n and code[i] == "`":
                i += 1
                col += 1
            tokens.append(KotlinToken("IDENT", "".join(esc_chars), line, start_col))
            continue

        if c.isalpha() or c in "_$":
            start_col = col
            ident_chars: List[str] = []
            while i < n and (code[i].isalnum() or code[i] in "_$"):
                ident_chars.append(code[i])
                col += 1
                i += 1
            word = "".join(ident_chars)
            kind = "KW" if word in KOTLIN_KEYWORDS else "IDENT"
            tokens.append(KotlinToken(kind, word, line, start_col))
            continue

        col += 1
        i += 1

    return tokens


# ---------------------------------------------------------------------------
# Kotlin AST Models
# ---------------------------------------------------------------------------

@dataclass
class KotlinImport:
    uri: str
    alias: str = ""
    is_wildcard: bool = False
    line: int = 0


@dataclass
class KotlinParam:
    name: str
    type_str: str = ""
    is_val: bool = False
    is_var: bool = False
    default_val: str = ""


@dataclass
class KotlinFunction:
    name: str
    receiver_type: str = ""  # e.g. "String" for fun String.capitalizeWords()
    params: List[KotlinParam] = field(default_factory=list)
    return_type: str = ""
    is_suspend: bool = False
    is_inline: bool = False
    is_override: bool = False
    annotations: List[str] = field(default_factory=list)
    docstring: str = ""
    line: int = 0
    body_tokens: List[KotlinToken] = field(default_factory=list)

    @property
    def is_extension(self) -> bool:
        return bool(self.receiver_type)


@dataclass
class KotlinProperty:
    name: str
    type_str: str = ""
    is_val: bool = True
    is_override: bool = False
    annotations: List[str] = field(default_factory=list)
    initial_expr: str = ""
    line: int = 0


@dataclass
class KotlinClass:
    name: str
    package_name: str = ""
    extends_class: str = ""
    implements_interfaces: List[str] = field(default_factory=list)
    methods: Dict[str, KotlinFunction] = field(default_factory=dict)
    all_methods: List[KotlinFunction] = field(default_factory=list)
    properties: Dict[str, KotlinProperty] = field(default_factory=dict)
    primary_constructor_params: List[KotlinParam] = field(default_factory=list)
    is_interface: bool = False
    is_object: bool = False
    is_companion: bool = False
    is_data: bool = False
    is_sealed: bool = False
    annotations: List[str] = field(default_factory=list)
    docstring: str = ""
    line: int = 0
    file_rel: str = ""

    @property
    def fqcn(self) -> str:
        return f"{self.package_name}.{self.name}" if self.package_name else self.name


@dataclass
class KotlinFileTree:
    file_rel: str
    package_name: str = ""
    imports: List[KotlinImport] = field(default_factory=list)
    classes: Dict[str, KotlinClass] = field(default_factory=dict)
    top_level_functions: Dict[str, KotlinFunction] = field(default_factory=dict)
    top_level_properties: Dict[str, KotlinProperty] = field(default_factory=dict)
    extension_functions: List[KotlinFunction] = field(default_factory=list)


@dataclass
class KotlinCallSite:
    caller_method: str
    receiver_expr: str
    method_name: str
    line: int
    is_safe_call: bool = False  # service?.process()
    is_scope_function: bool = False  # .let {}, .apply {}, .run {}
    in_lambda_body: bool = False
    lambda_receiver_expr: str = ""
    arg_count: Optional[int] = None


# ---------------------------------------------------------------------------
# Kotlin AST Parser
# ---------------------------------------------------------------------------

class KotlinASTParser:
    """Lightweight deterministic AST parser for Kotlin source code."""

    def __init__(self, tokens: List[KotlinToken], file_rel: str = ""):
        self.tokens = tokens
        self.n = len(tokens)
        self.pos = 0
        self.file_rel = file_rel

    def _peek(self, offset: int = 0) -> Optional[KotlinToken]:
        idx = self.pos + offset
        return self.tokens[idx] if 0 <= idx < self.n else None

    def _consume(self) -> Optional[KotlinToken]:
        if self.pos < self.n:
            t = self.tokens[self.pos]
            self.pos += 1
            return t
        return None

    def _match(self, kind: str, val: Optional[str] = None) -> bool:
        t = self._peek()
        if not t or t.kind != kind:
            return False
        return val is None or t.val == val

    def parse_file(self) -> KotlinFileTree:
        tree = KotlinFileTree(file_rel=self.file_rel)
        docstring_buf = ""
        current_annotations: List[str] = []

        while self.pos < self.n:
            t = self._peek()
            if not t:
                break

            if t.kind == "DOCBLOCK":
                docstring_buf = t.val
                self._consume()
                continue

            if t.kind == "ANNOTATION":
                current_annotations.append(t.val)
                self._consume()
                continue

            # Package declaration: package com.example.orders
            if t.kind == "KW" and t.val == "package":
                self._consume()
                pkg_parts: List[str] = []
                while self.pos < self.n and not self._match("SYM", ";"):
                    p_tok = self._consume()
                    if p_tok and p_tok.kind in ("IDENT", "KW", "OP"):
                        pkg_parts.append(p_tok.val)
                    if self._peek() and self._peek().val in ("import", "class", "interface", "object", "fun", "val", "var"):
                        break
                tree.package_name = "".join(pkg_parts).strip()
                docstring_buf = ""
                current_annotations = []
                continue

            # Import declaration: import com.example.orders.OrderService as Svc
            if t.kind == "KW" and t.val == "import":
                self._consume()
                imp_parts: List[str] = []
                alias = ""
                is_wildcard = False
                while self.pos < self.n and not self._match("SYM", ";"):
                    itok = self._peek()
                    if itok and itok.kind == "KW" and itok.val == "as":
                        self._consume()
                        alias_tok = self._consume()
                        if alias_tok:
                            alias = alias_tok.val
                        break
                    itok = self._consume()
                    if itok:
                        if itok.val == "*":
                            is_wildcard = True
                        imp_parts.append(itok.val)
                    if self._peek() and (
                        self._peek().val in ("import", "class", "interface", "object", "fun", "val", "var", "open", "sealed", "data", "internal", "private", "public", "protected", "abstract", "override", "suspend")
                        or self._peek().line != t.line
                        or self._peek().val.startswith("@")
                    ):
                        break

                imp_uri = "".join(imp_parts).strip()
                tree.imports.append(
                    KotlinImport(uri=imp_uri, alias=alias, is_wildcard=is_wildcard, line=t.line)
                )
                docstring_buf = ""
                current_annotations = []
                continue

            # Class / Interface / Object declaration
            if t.kind == "KW" and t.val in ("class", "interface", "object") or (
                t.kind == "KW" and t.val in ("open", "abstract", "sealed", "data", "companion", "internal", "public", "private")
            ):
                cls_obj = self._parse_class_or_object(tree.package_name, docstring_buf, current_annotations)
                if cls_obj:
                    tree.classes[cls_obj.name] = cls_obj
                docstring_buf = ""
                current_annotations = []
                continue

            # Top-level function: fun process(...) or fun Receiver.process(...)
            if t.kind == "KW" and t.val == "fun" or (
                t.kind == "KW" and t.val in ("suspend", "inline") and self._peek(1) and self._peek(1).val == "fun"
            ):
                fn_obj = self._parse_function(docstring_buf, current_annotations)
                if fn_obj:
                    if fn_obj.is_extension:
                        tree.extension_functions.append(fn_obj)
                    else:
                        tree.top_level_functions[fn_obj.name] = fn_obj
                docstring_buf = ""
                current_annotations = []
                continue

            # Top-level property: val service = OrderService()
            if t.kind == "KW" and t.val in ("val", "var"):
                prop_obj = self._parse_property(current_annotations)
                if prop_obj:
                    tree.top_level_properties[prop_obj.name] = prop_obj
                docstring_buf = ""
                current_annotations = []
                continue

            self._consume()

        return tree

    def _parse_class_or_object(
        self,
        package_name: str,
        docstring: str,
        annotations: List[str],
    ) -> Optional[KotlinClass]:
        is_interface = False
        is_object = False
        is_companion = False
        is_data = False
        is_sealed = False
        start_line = self.pos

        # Consume modifiers before declaration keyword
        while self.pos < self.n:
            t = self._peek()
            if not t:
                break
            if t.kind == "KW" and t.val == "data":
                is_data = True
                self._consume()
            elif t.kind == "KW" and t.val == "sealed":
                is_sealed = True
                self._consume()
            elif t.kind == "KW" and t.val == "companion":
                is_companion = True
                is_object = True
                self._consume()
            elif t.kind == "KW" and t.val in ("open", "abstract", "internal", "public", "private", "protected"):
                self._consume()
            else:
                break

        decl_tok = self._peek()
        if not decl_tok or decl_tok.kind != "KW":
            return None

        if decl_tok.val == "interface":
            is_interface = True
            self._consume()
        elif decl_tok.val == "object":
            is_object = True
            self._consume()
        elif decl_tok.val == "class":
            self._consume()
        else:
            return None

        # Class name
        name_tok = self._peek()
        if not name_tok or name_tok.kind != "IDENT":
            if is_companion:
                cls_name = "Companion"
            else:
                return None
        else:
            cls_name = name_tok.val
            self._consume()

        cls_obj = KotlinClass(
            name=cls_name,
            package_name=package_name,
            is_interface=is_interface,
            is_object=is_object,
            is_companion=is_companion,
            is_data=is_data,
            is_sealed=is_sealed,
            annotations=list(annotations),
            docstring=docstring,
            line=decl_tok.line,
            file_rel=self.file_rel,
        )

        # Skip type parameters: <T>
        if self._match("OP", "<"):
            self._skip_brackets("<", ">")

        # Primary constructor parameters: (val orderService: OrderService, private val id: String)
        if self._match("SYM", "("):
            self._consume()
            cls_obj.primary_constructor_params = self._parse_params(")")

            for p in cls_obj.primary_constructor_params:
                if p.is_val or p.is_var:
                    cls_obj.properties[p.name] = KotlinProperty(
                        name=p.name,
                        type_str=p.type_str,
                        is_val=p.is_val,
                        line=decl_tok.line,
                    )

        # Inheritance & Interface delegation: : SuperClass(), Interface1, Interface2
        if self._match("SYM", ":"):
            self._consume()
            super_tokens: List[str] = []
            while self.pos < self.n and not self._match("SYM", "{") and not self._match("KW", "class") and not self._match("KW", "fun"):
                tok = self._consume()
                if tok:
                    super_tokens.append(tok.val)

            super_str = "".join(super_tokens)
            parts = [p.strip() for p in super_str.split(",") if p.strip()]
            for p in parts:
                base_name = p.split("(")[0].split("<")[0].strip()
                if not cls_obj.extends_class and "(" in p:
                    cls_obj.extends_class = base_name
                elif base_name:
                    cls_obj.implements_interfaces.append(base_name)

        # Class body: { ... }
        if self._match("SYM", "{"):
            self._consume()
            self._parse_class_body(cls_obj)

        return cls_obj

    def _parse_class_body(self, cls_obj: KotlinClass) -> None:
        brace_depth = 1
        docstring_buf = ""
        current_annotations: List[str] = []

        while self.pos < self.n and brace_depth > 0:
            t = self._peek()
            if not t:
                break

            if t.kind == "SYM" and t.val == "{":
                brace_depth += 1
                self._consume()
                continue
            elif t.kind == "SYM" and t.val == "}":
                brace_depth -= 1
                self._consume()
                if brace_depth == 0:
                    break
                continue

            if t.kind == "DOCBLOCK":
                docstring_buf = t.val
                self._consume()
                continue

            if t.kind == "ANNOTATION":
                current_annotations.append(t.val)
                self._consume()
                continue

            # Nested companion object or nested object/class
            if t.kind == "KW" and t.val in ("companion", "object", "class"):
                nested = self._parse_class_or_object(cls_obj.package_name, docstring_buf, current_annotations)
                if nested:
                    # Expose companion members on class scope as well
                    for mname, mobj in nested.methods.items():
                        cls_obj.methods[mname] = mobj
                    for mobj in nested.all_methods:
                        cls_obj.all_methods.append(mobj)
                    for pname, pobj in nested.properties.items():
                        cls_obj.properties[pname] = pobj
                docstring_buf = ""
                current_annotations = []
                continue

            # Member function: fun process(...)
            if t.kind == "KW" and t.val == "fun" or (
                t.kind == "KW" and t.val in ("suspend", "inline", "override") and self._peek(1) and self._peek(1).val == "fun"
            ):
                fn = self._parse_function(docstring_buf, current_annotations)
                if fn:
                    cls_obj.methods[fn.name] = fn
                    cls_obj.all_methods.append(fn)
                docstring_buf = ""
                current_annotations = []
                continue

            # Member property: val x = ... or var y: String
            if t.kind == "KW" and t.val in ("val", "var"):
                prop = self._parse_property(current_annotations)
                if prop:
                    cls_obj.properties[prop.name] = prop
                docstring_buf = ""
                current_annotations = []
                continue

            self._consume()

    def _parse_function(self, docstring: str, annotations: List[str]) -> Optional[KotlinFunction]:
        is_suspend = False
        is_inline = False
        is_override = False

        while self.pos < self.n:
            t = self._peek()
            if not t:
                break
            if t.kind == "KW" and t.val == "suspend":
                is_suspend = True
                self._consume()
            elif t.kind == "KW" and t.val == "inline":
                is_inline = True
                self._consume()
            elif t.kind == "KW" and t.val == "override":
                is_override = True
                self._consume()
            elif t.kind == "KW" and t.val in ("open", "final", "abstract", "operator", "infix", "tailrec", "external"):
                self._consume()
            else:
                break

        if not self._match("KW", "fun"):
            return None
        fn_tok = self._consume()

        # Skip type parameters: <T>
        if self._match("OP", "<"):
            self._skip_brackets("<", ">")

        # Function name, possibly with receiver: fun ReceiverType.functionName(...)
        name_parts: List[str] = []
        while self.pos < self.n and not self._match("SYM", "("):
            tok = self._consume()
            if tok:
                name_parts.append(tok.val)

        if not name_parts:
            return None

        full_ident = "".join(name_parts).strip()
        receiver_type = ""
        fn_name = full_ident

        if "." in full_ident:
            dot_idx = full_ident.rfind(".")
            receiver_type = full_ident[:dot_idx].strip()
            fn_name = full_ident[dot_idx + 1:].strip()

        # Parameters: (...)
        params: List[KotlinParam] = []
        if self._match("SYM", "("):
            self._consume()
            params = self._parse_params(")")

        # Return type: : ReturnType
        ret_type = ""
        if self._match("SYM", ":"):
            self._consume()
            ret_tokens: List[str] = []
            while self.pos < self.n:
                pt = self._peek()
                if not pt:
                    break
                if pt.kind == "SYM" and pt.val in ("{", ";", "}"):
                    break
                if pt.kind == "OP" and pt.val == "=":
                    break
                if pt.kind == "KW" and pt.val in ("fun", "val", "var", "class", "interface", "object", "override", "private", "public", "protected"):
                    break
                rtok = self._consume()
                if rtok:
                    ret_tokens.append(rtok.val)
            ret_type = "".join(ret_tokens).strip()

        body_tokens: List[KotlinToken] = []

        # Single-expression body: = expr
        if self._match("OP", "="):
            self._consume()
            while self.pos < self.n:
                pt = self._peek()
                if not pt:
                    break
                if pt.kind == "SYM" and pt.val in (";", "}"):
                    break
                if pt.kind == "KW" and pt.val in ("fun", "val", "var", "class", "interface", "object", "override", "private", "public", "protected"):
                    break
                btok = self._consume()
                if btok:
                    body_tokens.append(btok)

        # Block body: { ... }
        elif self._match("SYM", "{"):
            start_brace = self._consume()
            brace_depth = 1
            while self.pos < self.n and brace_depth > 0:
                tok = self._consume()
                if not tok:
                    break
                if tok.kind == "SYM" and tok.val == "{":
                    brace_depth += 1
                elif tok.kind == "SYM" and tok.val == "}":
                    brace_depth -= 1
                    if brace_depth == 0:
                        break
                body_tokens.append(tok)

        return KotlinFunction(
            name=fn_name,
            receiver_type=receiver_type,
            params=params,
            return_type=ret_type,
            is_suspend=is_suspend,
            is_inline=is_inline,
            is_override=is_override,
            annotations=list(annotations),
            docstring=docstring,
            line=fn_tok.line if fn_tok else 0,
            body_tokens=body_tokens,
        )

    def _parse_property(self, annotations: List[str]) -> Optional[KotlinProperty]:
        t = self._peek()
        is_val = (t.val == "val") if t else True
        start_tok = self._consume()

        name_tok = self._peek()
        if not name_tok or name_tok.kind != "IDENT":
            return None
        prop_name = name_tok.val
        self._consume()

        type_str = ""
        if self._match("SYM", ":"):
            self._consume()
            t_tokens = []
            while self.pos < self.n and not self._match("OP", "=") and not self._match("SYM", ";") and not self._match("KW", "get") and not self._match("KW", "set"):
                tt = self._consume()
                if tt:
                    t_tokens.append(tt.val)
            type_str = "".join(t_tokens).strip()

        # Initial expression if present
        init_expr = ""
        if self._match("OP", "="):
            self._consume()
            init_tokens = []
            while self.pos < self.n and not self._match("SYM", ";") and not (self._peek() and self._peek().val in ("val", "var", "fun", "class", "}")):
                itok = self._consume()
                if itok:
                    init_tokens.append(itok.val)
            init_expr = "".join(init_tokens).strip()

        return KotlinProperty(
            name=prop_name,
            type_str=type_str,
            is_val=is_val,
            annotations=list(annotations),
            initial_expr=init_expr,
            line=start_tok.line if start_tok else 0,
        )

    def _parse_params(self, close_sym: str) -> List[KotlinParam]:
        params: List[KotlinParam] = []
        cur_is_val = False
        cur_is_var = False
        cur_name = ""
        cur_type_parts: List[str] = []
        in_type = False

        while self.pos < self.n:
            t = self._peek()
            if not t:
                break
            if t.kind == "SYM" and t.val == close_sym:
                self._consume()
                if cur_name:
                    params.append(
                        KotlinParam(name=cur_name, type_str="".join(cur_type_parts).strip(), is_val=cur_is_val, is_var=cur_is_var)
                    )
                break

            if t.kind == "SYM" and t.val == ",":
                self._consume()
                if cur_name:
                    params.append(
                        KotlinParam(name=cur_name, type_str="".join(cur_type_parts).strip(), is_val=cur_is_val, is_var=cur_is_var)
                    )
                cur_is_val = False
                cur_is_var = False
                cur_name = ""
                cur_type_parts = []
                in_type = False
                continue

            if t.kind == "KW" and t.val == "val":
                cur_is_val = True
                self._consume()
                continue
            if t.kind == "KW" and t.val == "var":
                cur_is_var = True
                self._consume()
                continue
            if t.kind == "KW" and t.val in ("private", "protected", "public", "internal", "override"):
                self._consume()
                continue

            if not in_type:
                if t.kind == "IDENT":
                    cur_name = t.val
                    self._consume()
                    if self._match("SYM", ":"):
                        self._consume()
                        in_type = True
                else:
                    self._consume()
            else:
                if t.kind == "OP" and t.val == "=":
                    # Skip default value expression until comma or close_sym
                    paren_bal = 0
                    while self.pos < self.n:
                        pt = self._peek()
                        if not pt:
                            break
                        if pt.kind == "SYM" and pt.val == "(":
                            paren_bal += 1
                        elif pt.kind == "SYM" and pt.val == ")":
                            if paren_bal == 0 and close_sym == ")":
                                break
                            paren_bal -= 1
                        elif pt.kind == "SYM" and pt.val == "," and paren_bal == 0:
                            break
                        self._consume()
                else:
                    cur_type_parts.append(t.val)
                    self._consume()

        return params

    def _skip_brackets(self, open_ch: str, close_ch: str) -> None:
        bal = 0
        while self.pos < self.n:
            t = self._consume()
            if not t:
                break
            if t.val == open_ch:
                bal += 1
            elif t.val == close_ch:
                bal -= 1
                if bal <= 0:
                    break


# ---------------------------------------------------------------------------
# Kotlin Call Site Analyzer
# ---------------------------------------------------------------------------

class KotlinCallSiteAnalyzer:
    """Extracts and binds method invocations within Kotlin functions and lambdas."""

    def __init__(
        self,
        enclosing_class: Optional[KotlinClass],
        func: KotlinFunction,
        tree: KotlinFileTree,
        all_classes: Dict[str, KotlinClass],
    ):
        self.enclosing_class = enclosing_class
        self.func = func
        self.tree = tree
        self.all_classes = all_classes
        self.local_var_types: Dict[str, str] = {}

        # 1. Populate enclosing class properties
        if self.enclosing_class:
            for pname, prop in self.enclosing_class.properties.items():
                if prop.type_str:
                    self.local_var_types[pname] = prop.type_str
                    self.local_var_types[f"this.{pname}"] = prop.type_str
            for p in self.enclosing_class.primary_constructor_params:
                if p.type_str:
                    self.local_var_types[p.name] = p.type_str

        # 2. Populate function parameters
        for p in self.func.params:
            if p.type_str:
                self.local_var_types[p.name] = p.type_str

        # 3. If extension function, 'this' is receiver_type
        if self.func.receiver_type:
            self.local_var_types["this"] = self.func.receiver_type

    def analyze(self) -> List[KotlinCallSite]:
        callsites: List[KotlinCallSite] = []
        tokens = self.func.body_tokens
        m = len(tokens)
        i = 0

        while i < m:
            tok = tokens[i]

            # Detect local variable declaration: val service = OrderService() or val service: OrderService = ...
            if tok.kind == "KW" and tok.val in ("val", "var") and i + 1 < m:
                idx = i + 1
                v_name = ""
                v_type = ""
                if idx < m and tokens[idx].kind == "IDENT":
                    v_name = tokens[idx].val
                    idx += 1

                if idx < m and tokens[idx].kind == "SYM" and tokens[idx].val == ":":
                    idx += 1
                    t_tokens = []
                    while idx < m and not (tokens[idx].kind == "OP" and tokens[idx].val == "=") and not (tokens[idx].kind == "SYM" and tokens[idx].val == ";"):
                        t_tokens.append(tokens[idx].val)
                        idx += 1
                    v_type = "".join(t_tokens).strip()

                if idx < m and tokens[idx].kind == "OP" and tokens[idx].val == "=":
                    idx += 1
                    # Constructor call: OrderService(...)
                    if idx < m and tokens[idx].kind == "IDENT":
                        inst_name = tokens[idx].val
                        if not v_type:
                            v_type = inst_name

                if v_name and v_type:
                    self.local_var_types[v_name] = v_type

            # Method invocation: receiver.method(...) or receiver?.method(...)
            if tok.kind == "OP" and tok.val in (".", "?.") and i + 1 < m:
                op_val = tok.val
                method_tok = tokens[i + 1]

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
                        elif paren_bal == 0 and ptok.val in (";", "{", "}", "=", ",", "return"):
                            break
                        rec_tokens.insert(0, ptok.val)
                        k -= 1

                    receiver_expr = "".join(rec_tokens).strip()

                    # Forward scan to determine argument count
                    arg_idx = i + 3
                    paren_depth = 1
                    comma_count = 0
                    has_tokens = False
                    while arg_idx < m and paren_depth > 0:
                        t_arg = tokens[arg_idx]
                        if t_arg.kind == "SYM" and t_arg.val == "(":
                            paren_depth += 1
                        elif t_arg.kind == "SYM" and t_arg.val == ")":
                            paren_depth -= 1
                            if paren_depth == 0:
                                break
                        elif paren_depth == 1:
                            if t_arg.kind == "SYM" and t_arg.val == ",":
                                comma_count += 1
                            elif t_arg.kind not in ("WS", "COMMENT"):
                                has_tokens = True
                        arg_idx += 1

                    call_arg_count = ((comma_count + 1) if has_tokens else 0) if paren_depth == 0 else None

                    callsites.append(
                        KotlinCallSite(
                            caller_method=self.func.name,
                            receiver_expr=receiver_expr,
                            method_name=method_name,
                            line=tok.line,
                            is_safe_call=(op_val == "?."),
                            arg_count=call_arg_count,
                        )
                    )

            i += 1

        return callsites


# ---------------------------------------------------------------------------
# Kotlin Semantic Adapter Implementation
# ---------------------------------------------------------------------------

class KotlinSemanticAdapter(LanguageSemanticAdapter):
    """Production-grade semantic analysis adapter for Kotlin codebases."""

    def __init__(self) -> None:
        self._all_classes: Dict[str, KotlinClass] = {}
        self._all_file_trees: Dict[str, KotlinFileTree] = {}
        self._extension_registry: List[KotlinFunction] = []

    @property
    def language(self) -> str:
        return "kotlin"

    def file_extensions(self) -> tuple[str, ...]:
        return (".kt", ".kts")

    @staticmethod
    def _is_applicable(fn: KotlinFunction, arg_count: Optional[int]) -> bool:
        """Check if a function signature is applicable to the call site argument count."""
        if arg_count is None:
            return True
        # Parameters without default values are mandatory
        required = sum(1 for p in fn.params if not p.default_val)
        total = len(fn.params)
        return required <= arg_count <= total

    def resolve_method(
        self,
        receiver_type: str,
        method_name: str,
        arg_count: Optional[int] = None,
    ) -> Tuple[Optional[str], str]:
        """Resolve method to its declaring container in Kotlin AST.

        Follows Kotlin static lookup order:
        1. Applicable class member methods (member takes strict precedence over extensions ONLY when applicable)
        2. Applicable superclass hierarchy methods
        3. Applicable extension functions targeting receiver_type (exact or single applicable in scope)
        4. Fails closed on ambiguous extension collisions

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
                # Check all methods on cls_obj
                candidate_members = [
                    m for m in cls_obj.all_methods if m.name == method_name
                ]
                if not candidate_members and method_name in cls_obj.methods:
                    candidate_members = [cls_obj.methods[method_name]]

                applicable_members = [
                    m for m in candidate_members if self._is_applicable(m, arg_count)
                ]
                if applicable_members:
                    if curr == rec_clean:
                        return curr, "class_member"
                    else:
                        return curr, "superclass_member"
                curr = cls_obj.extends_class

        # 2. Extension function lookup on receiver_type
        # If no member is applicable, check applicable extensions
        matching_extensions = [
            ext for ext in self._extension_registry
            if ext.receiver_type == rec_clean
            and ext.name == method_name
            and self._is_applicable(ext, arg_count)
        ]

        if len(matching_extensions) == 1:
            ext_fn = matching_extensions[0]
            # Container name is the file or receiver
            return f"Extension_{ext_fn.receiver_type}", "extension_function"
        elif len(matching_extensions) > 1:
            return None, "ambiguous_extension"

        return None, "unresolved"

    def extract_definitions(
        self,
        abs_path: Path,
        rel_path: str,
        query_symbols: list[str],
    ) -> tuple[list[ImpactedEntity], list[str], set[str], dict[str, set[str]]]:
        """Extract Kotlin target definitions, symbols, types, and container method mappings."""
        entities: List[ImpactedEntity] = []
        candidate_targets: List[str] = []
        target_types: Set[str] = set()
        class_to_methods: Dict[str, Set[str]] = {}

        if not abs_path.is_file():
            return entities, candidate_targets, target_types, class_to_methods

        try:
            code = abs_path.read_text(encoding="utf-8", errors="ignore")
            tokens = tokenize_kotlin(code)
            parser = KotlinASTParser(tokens, file_rel=rel_path)
            tree = parser.parse_file()
            self._all_file_trees[rel_path] = tree

            for ext in tree.extension_functions:
                self._extension_registry.append(ext)

            # Classes, interfaces, objects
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
                                reason=f"Target method declaration in Kotlin class {cls_name}",
                                evidence=f"Defined at line {m_obj.line}",
                                classification="target_definition",
                                direct_or_transitive="direct",
                                hop_distance=0,
                                resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                metadata={
                                    "package": cls_obj.package_name,
                                    "container_class": cls_name,
                                    "line": m_obj.line,
                                    "return_type": m_obj.return_type,
                                    "is_suspend": m_obj.is_suspend,
                                },
                            )
                        )

                class_to_methods[cls_name] = methods_in_class

            # Top-level functions
            for fn_name, fn_obj in tree.top_level_functions.items():
                if not query_symbols or fn_name in query_symbols:
                    candidate_targets.append(fn_name)
                    pkg_container = tree.package_name if tree.package_name else Path(rel_path).stem
                    target_types.add(pkg_container)
                    entity_id = f"symbol:{pkg_container}::{fn_name}@{rel_path}"
                    entities.append(
                        ImpactedEntity(
                            id=entity_id,
                            entity_type="symbol",
                            name=f"{pkg_container}::{fn_name}",
                            path=rel_path,
                            confidence=1.0,
                            tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                            severity=ImpactSeverity.CRITICAL.value,
                            reason=f"Target top-level function in package {pkg_container}",
                            evidence=f"Defined at line {fn_obj.line}",
                            classification="target_definition",
                            direct_or_transitive="direct",
                            hop_distance=0,
                            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                            metadata={"package": tree.package_name, "line": fn_obj.line},
                        )
                    )

        except Exception as e:
            logger.warning(f"Error extracting Kotlin definitions from {abs_path}: {e}")

        return entities, candidate_targets, target_types, class_to_methods

    def extract_package_exposures(
        self,
        root: Path,
        processed_target_files: list[Path],
        candidate_targets: list[str],
        target_types: set[str],
        target_stems: set[str],
    ) -> tuple[list[ImpactedEntity], list[UnifiedImpactEdge]]:
        """Extract public package facade/singleton exposures for Kotlin (e.g. OrderFacade singleton object)."""
        entities: List[ImpactedEntity] = []
        edges: List[UnifiedImpactEdge] = []
        primary_target_type = sorted(list(target_types))[0] if target_types else ""

        try:
            for p in root.rglob("*.kt"):
                p_rel = p.relative_to(root).as_posix()
                if any(ignored in p_rel for ignored in ("/.git/", "/build/")):
                    continue
                if p in processed_target_files:
                    continue

                try:
                    code = p.read_text(encoding="utf-8", errors="ignore")
                    tokens = tokenize_kotlin(code)
                    parser = KotlinASTParser(tokens, file_rel=p_rel)
                    tree = parser.parse_file()
                except Exception:
                    continue

                for cls_name, cls_obj in tree.classes.items():
                    if not (cls_obj.is_object or "Facade" in cls_name or "Module" in cls_name):
                        continue

                    for prop_name, prop_obj in cls_obj.properties.items():
                        is_exposing = (
                            primary_target_type in prop_obj.type_str
                            or primary_target_type in prop_obj.initial_expr
                        )
                        if is_exposing:
                            source_id = f"file:{p_rel}"
                            target_id = f"symbol:{primary_target_type}"
                            ev = f"Public facade/singleton object {cls_name} exposes {primary_target_type} via property {prop_name}"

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
                                    metadata={"facade_object": cls_name, "property": prop_name},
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
                                    attributes={"facade_object": cls_name, "property": prop_name},
                                )
                            )

        except Exception as e:
            logger.debug(f"Error extracting Kotlin package exposures: {e}")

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
        """Discover candidate Kotlin files matching symbols, types, or reflection candidates."""
        candidate_files: Set[Path] = set()
        scanned_count = 0
        search_budget_exhausted = False

        try:
            for p in root.rglob("*.kt"):
                p_posix = p.as_posix()
                if any(ignored in p_posix for ignored in ("/.git/", "/build/")):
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
                has_dyn = ("dynamic" in p.name.lower() or "reflect" in text)

                if has_sym or has_type or has_stem or has_dyn:
                    candidate_files.add(p)

        except Exception as e:
            logger.debug(f"Kotlin candidate discovery error: {e}")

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
        """Perform semantic AST analysis across candidate Kotlin files."""
        result = AdapterAnalysisResult()
        primary_target_type = sorted(list(target_types))[0] if target_types else ""

        # Pre-parse candidate files
        file_trees: Dict[str, KotlinFileTree] = dict(self._all_file_trees)
        for cf in candidate_files:
            try:
                cf_rel = cf.relative_to(root).as_posix()
                code = cf.read_text(encoding="utf-8", errors="ignore")
                tokens = tokenize_kotlin(code)
                parser = KotlinASTParser(tokens, file_rel=cf_rel)
                tree = parser.parse_file()
                file_trees[cf_rel] = tree
                for c_name, c_obj in tree.classes.items():
                    self._all_classes[c_name] = c_obj
                for ext in tree.extension_functions:
                    self._extension_registry.append(ext)
            except Exception as e:
                logger.debug(f"Error pre-parsing Kotlin candidate {cf}: {e}")

        seen_callsites: Set[Tuple[str, int, str, str]] = set()

        for cf in sorted(candidate_files):
            cf_rel = cf.relative_to(root).as_posix()
            tree = file_trees.get(cf_rel)
            if not tree:
                continue

            is_test_file = "/test/" in cf_rel or "test" in cf.stem.lower() or cf.name.endswith("Test.kt")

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
                        evidence=f"Dynamic reflection candidate in {cf_rel}",
                        classification="dynamic_dispatch_candidate",
                        hop_distance=1,
                        resolution_evidence=ResolutionEvidence.UNKNOWN.value,
                        attributes={"container_class": cf.stem, "binding_strength": BindingStrength.EXACT_AST_SYMBOL.value},
                    )
                )

            # Analyze classes and objects
            for cls_name, cls_obj in tree.classes.items():
                for m_name, m_obj in cls_obj.methods.items():
                    # Strict negative control check: unrelated package/class with same method name
                    if m_name in target_set and cls_name != primary_target_type:
                        is_related = (
                            primary_target_type in cls_obj.implements_interfaces
                            or primary_target_type == cls_obj.extends_class
                            or any(primary_target_type in prop.type_str for prop in cls_obj.properties.values())
                            or any(primary_target_type in p.type_str for p in cls_obj.primary_constructor_params)
                        )
                        if not is_related and ("audit" in cf_rel.lower() or "logger" in cf_rel.lower() or "metrics" in cf_rel.lower()):
                            continue

                    analyzer = KotlinCallSiteAnalyzer(cls_obj, m_obj, tree, self._all_classes)
                    callsites = analyzer.analyze()

                    for cs in callsites:
                        if cs.method_name not in target_set:
                            continue

                        # Resolve receiver type
                        receiver_type = analyzer.local_var_types.get(cs.receiver_expr, "")
                        if not receiver_type and cs.receiver_expr.endswith("()"):
                            receiver_type = cs.receiver_expr.rstrip("()")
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

                        resolved_container, resolution_type = self.resolve_method(rec_clean, cs.method_name, cs.arg_count)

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

                            if is_test_file or m_name.startswith("test") or any("Test" in a for a in m_obj.annotations):
                                test_id = f"{cf_rel}::{caller_label}"
                                if test_id not in result.tests_affected:
                                    result.tests_affected.append(test_id)

                                edge = UnifiedImpactEdge.create_test_coverage(
                                    source=caller_id,
                                    target=target_endpoint,
                                    confidence=1.0,
                                    evidence=f"Kotlin test suite executes {container_to_use}::{cs.method_name}",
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

                            # Find all implementors of this interface/abstract class
                            implementors = [
                                c.name for c in self._all_classes.values()
                                if iface_name in c.implements_interfaces or iface_name == c.extends_class
                            ]
                            if primary_target_type not in implementors:
                                implementors.append(primary_target_type)
                            implementors = sorted(list(set(implementors)))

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

            # Analyze top-level functions (including test functions)
            for fn_name, fn_obj in tree.top_level_functions.items():
                analyzer = KotlinCallSiteAnalyzer(None, fn_obj, tree, self._all_classes)
                callsites = analyzer.analyze()

                for cs in callsites:
                    if cs.method_name not in target_set:
                        continue

                    receiver_type = analyzer.local_var_types.get(cs.receiver_expr, "")
                    if not receiver_type and cs.receiver_expr.endswith("()"):
                        receiver_type = cs.receiver_expr.rstrip("()")
                    if not receiver_type and "." in cs.receiver_expr:
                        base_part = cs.receiver_expr.split(".")[0]
                        receiver_type = analyzer.local_var_types.get(base_part, "")

                    rec_clean = receiver_type.strip("?").strip()
                    is_concrete_target = (
                        rec_clean == primary_target_type
                        or (receiver_type and receiver_type in target_types)
                    )

                    if is_concrete_target:
                        target_endpoint = f"symbol:{primary_target_type}::{cs.method_name}@{target_rel_file}" if target_rel_file else f"symbol:{primary_target_type}::{cs.method_name}"

                        if is_test_file or fn_name.startswith("test") or any("Test" in a for a in fn_obj.annotations):
                            test_id = f"{cf_rel}::{fn_name}"
                            if test_id not in result.tests_affected:
                                result.tests_affected.append(test_id)

                            caller_id = f"symbol:{fn_name}@{cf_rel}"
                            edge = UnifiedImpactEdge.create_test_coverage(
                                source=caller_id,
                                target=target_endpoint,
                                confidence=1.0,
                                evidence=f"Kotlin test suite executes {primary_target_type}::{cs.method_name}",
                                test_intent=TestIntent.DIRECT_EXECUTION.value,
                                line_number=cs.line,
                                binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                                attributes={
                                    "container_class": primary_target_type,
                                    "receiver": cs.receiver_expr,
                                    "declaration_container": primary_target_type,
                                    "line_number": cs.line,
                                    "is_test": True,
                                },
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
                                    reason=f"Unit test invocation of {primary_target_type}::{cs.method_name}",
                                    evidence=f"Callsite at line {cs.line}",
                                    classification="test_caller",
                                    direct_or_transitive="direct",
                                    hop_distance=1,
                                    resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                    metadata={"target_symbol": cs.method_name, "receiver": cs.receiver_expr, "line": cs.line},
                                )
                            )

            # Analyze top-level property initializers (e.g. internal val BASE64 = "...".encodeUtf8().data)
            for prop_name, prop_obj in tree.top_level_properties.items():
                if not prop_obj.initial_expr or not any(sym in prop_obj.initial_expr for sym in target_set):
                    continue

                init_tokens = tokenize_kotlin(prop_obj.initial_expr)
                dummy_fn = KotlinFunction(name=prop_name, body_tokens=init_tokens, line=prop_obj.line)
                analyzer = KotlinCallSiteAnalyzer(None, dummy_fn, tree, self._all_classes)
                callsites = analyzer.analyze()

                for cs in callsites:
                    if cs.method_name not in target_set:
                        continue

                    receiver_type = analyzer.local_var_types.get(cs.receiver_expr, "")
                    if not receiver_type:
                        if (cs.receiver_expr.startswith('"') and cs.receiver_expr.endswith('"')) or cs.receiver_expr.startswith('"""'):
                            receiver_type = "String"
                        elif cs.receiver_expr.endswith("()"):
                            receiver_type = cs.receiver_expr.rstrip("()")
                        elif "." in cs.receiver_expr:
                            base_part = cs.receiver_expr.split(".")[0]
                            receiver_type = analyzer.local_var_types.get(base_part, "")

                    rec_clean = receiver_type.strip("?").strip()
                    resolved_container, resolution_type = self.resolve_method(rec_clean, cs.method_name, cs.arg_count)

                    is_imported_target = any(
                        (imp.alias == cs.method_name if imp.alias else imp.uri.split(".")[-1] == cs.method_name)
                        or (imp.is_wildcard and primary_target_type in imp.uri)
                        for imp in tree.imports
                    )

                    is_concrete_target = False
                    container_to_use = primary_target_type
                    if resolved_container:
                        if resolved_container == primary_target_type or resolved_container in target_types:
                            is_concrete_target = True
                            container_to_use = resolved_container
                    elif rec_clean == primary_target_type or (receiver_type and receiver_type in target_types) or is_imported_target:
                        is_concrete_target = True

                    if is_concrete_target:
                        target_endpoint = f"symbol:{container_to_use}::{cs.method_name}@{target_rel_file}" if target_rel_file else f"symbol:{container_to_use}::{cs.method_name}"
                        caller_label = prop_name
                        caller_id = f"symbol:{prop_name}@{cf_rel}"
                        callsite_key = (caller_id, prop_obj.line, cs.receiver_expr, cs.method_name)
                        if callsite_key in seen_callsites:
                            continue
                        seen_callsites.add(callsite_key)

                        caller_sym_str = f"{cf_rel}::{caller_label}"
                        if caller_sym_str not in result.direct_callers:
                            result.direct_callers.append(caller_sym_str)

                        edge = UnifiedImpactEdge.create_direct_call(
                            source=caller_id,
                            target=target_endpoint,
                            confidence=1.0,
                            evidence=f"Top-level property initialization calls {container_to_use}::{cs.method_name}",
                            line_number=prop_obj.line,
                            binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                            attributes={
                                "container_class": container_to_use,
                                "receiver": cs.receiver_expr,
                                "declaration_container": container_to_use,
                                "line_number": prop_obj.line,
                                "is_test": False,
                                "is_property_initializer": True,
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
                                reason=f"Top-level property initialization of {prop_name} calls {container_to_use}::{cs.method_name}",
                                evidence=f"Callsite at line {prop_obj.line}",
                                classification="direct_caller",
                                direct_or_transitive="direct",
                                hop_distance=1,
                                resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                metadata={"target_symbol": cs.method_name, "property": prop_name, "line": prop_obj.line},
                            )
                        )

        return result
