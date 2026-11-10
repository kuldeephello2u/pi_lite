"""Go language semantic impact adapter for Pi Lite.

Extracts AST items, receiver methods, interface definitions, package imports,
pointer/value method sets, direct invocations, interface dispatch, and test coverage.
"""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from ..models import (
    BindingStrength,
    ConfidenceTier,
    EdgeRelationship,
    ImpactSeverity,
    ImpactWarning,
    ImpactedEntity,
    ResolutionEvidence,
    TestIntent,
    UnifiedImpactEdge,
)
from .base import AdapterAnalysisResult, LanguageSemanticAdapter

logger = logging.getLogger(__name__)


@dataclass
class GoToken:
    kind: str  # "IDENT" | "SYM" | "STR" | "NUM"
    val: str
    line: int
    col: int


def tokenize_go(code: str) -> list[GoToken]:
    """Tokenize Go source code into identifiers, symbols, strings, and numbers."""
    tokens: list[GoToken] = []
    lines = code.split("\n")
    in_block_comment = False
    in_raw_string = False
    raw_str_buf: list[str] = []
    raw_str_start_line = 1
    raw_str_start_col = 1

    two_char_syms = {":=", "==", "!=", "<=", ">=", "&&", "||", "++", "--", "<-", "->", "..."}
    one_char_syms = set("(){}[],;.:*&!+-/<>=%|^~")

    for line_idx, line in enumerate(lines, 1):
        col = 1
        n = len(line)

        # Multi-line raw string literals: `...`
        if in_raw_string:
            end_tick = line.find("`")
            if end_tick == -1:
                raw_str_buf.append(line)
                continue
            else:
                raw_str_buf.append(line[:end_tick])
                tokens.append(GoToken("STR", "\n".join(raw_str_buf), raw_str_start_line, raw_str_start_col))
                in_raw_string = False
                col = end_tick + 2
                line = line[end_tick + 1 :]
                n = len(line)

        # Multi-line block comments: /* ... */
        if in_block_comment:
            end_comm = line.find("*/")
            if end_comm == -1:
                continue
            else:
                in_block_comment = False
                col = end_comm + 3
                line = line[end_comm + 2 :]
                n = len(line)

        i = 0
        while i < n:
            ch = line[i]

            # Whitespace
            if ch.isspace():
                i += 1
                continue

            # Line comments
            if ch == "/" and i + 1 < n and line[i + 1] == "/":
                break

            # Start of block comment
            if ch == "/" and i + 1 < n and line[i + 1] == "*":
                in_block_comment = True
                end_comm = line.find("*/", i + 2)
                if end_comm != -1:
                    in_block_comment = False
                    i = end_comm + 2
                else:
                    break
                continue

            # Raw string literal start: `
            if ch == "`":
                in_raw_string = True
                raw_str_buf = []
                raw_str_start_line = line_idx
                raw_str_start_col = col + i
                end_tick = line.find("`", i + 1)
                if end_tick != -1:
                    in_raw_string = False
                    tokens.append(GoToken("STR", line[i + 1 : end_tick], line_idx, col + i))
                    i = end_tick + 1
                else:
                    raw_str_buf.append(line[i + 1 :])
                    break
                continue

            # Interpreted string literal: "..."
            if ch == '"':
                start_col = col + i
                j = i + 1
                escaped = False
                while j < n:
                    if line[j] == "\\" and not escaped:
                        escaped = True
                    elif line[j] == '"' and not escaped:
                        break
                    else:
                        escaped = False
                    j += 1
                tokens.append(GoToken("STR", line[i : j + 1], line_idx, start_col))
                i = j + 1
                continue

            # Character literal: '...'
            if ch == "'":
                start_col = col + i
                j = i + 1
                escaped = False
                while j < n:
                    if line[j] == "\\" and not escaped:
                        escaped = True
                    elif line[j] == "'" and not escaped:
                        break
                    else:
                        escaped = False
                    j += 1
                tokens.append(GoToken("STR", line[i : j + 1], line_idx, start_col))
                i = j + 1
                continue

            # Numbers
            if ch.isdigit():
                start_col = col + i
                j = i
                while j < n and (line[j].isalnum() or line[j] in "._xX"):
                    j += 1
                tokens.append(GoToken("NUM", line[i:j], line_idx, start_col))
                i = j
                continue

            # Two-character symbols
            if i + 2 <= n and line[i : i + 2] in two_char_syms:
                tokens.append(GoToken("SYM", line[i : i + 2], line_idx, col + i))
                i += 2
                continue

            # Three-character symbols (...)
            if i + 3 <= n and line[i : i + 3] == "...":
                tokens.append(GoToken("SYM", "...", line_idx, col + i))
                i += 3
                continue

            # One-character symbols
            if ch in one_char_syms:
                tokens.append(GoToken("SYM", ch, line_idx, col + i))
                i += 1
                continue

            # Identifiers and keywords
            if ch.isalpha() or ch == "_":
                start_col = col + i
                j = i
                while j < n and (line[j].isalnum() or line[j] == "_"):
                    j += 1
                tokens.append(GoToken("IDENT", line[i:j], line_idx, start_col))
                i = j
                continue

            i += 1

    return tokens


def clean_go_type(raw_type: str) -> tuple[str, bool]:
    """Clean Go type representation and detect pointer receivers.
    
    Returns:
        (clean_type, is_pointer)
        e.g. "*OrderService" -> ("OrderService", True)
             "orders.OrderService" -> ("OrderService", False)
             "*orders.OrderService" -> ("OrderService", True)
    """
    t = raw_type.strip()
    is_pointer = False
    while t.startswith("[]") or t.startswith("&") or t.startswith("*"):
        if t.startswith("*") or t.startswith("&"):
            is_pointer = True
        if t.startswith("[]"):
            t = t[2:].strip()
        elif t.startswith("&") or t.startswith("*"):
            is_pointer = True
            t = t[1:].strip()

    # Strip package qualifier: orders.OrderService -> OrderService
    if "." in t:
        t = t.split(".")[-1].strip()

    return t, is_pointer


GO_BUILTIN_TYPES = {
    "bool", "byte", "complex64", "complex128", "error", "float32", "float64",
    "int", "int8", "int16", "int32", "int64", "rune", "string",
    "uint", "uint8", "uint16", "uint32", "uint64", "uintptr", "any",
}


def normalize_go_type(
    raw_type: str,
    pkg_name: str = "",
    type_aliases: Optional[dict[str, str]] = None,
) -> str:
    """Normalize Go type to preserve qualified identity, variadic flags, and aliases."""
    t = raw_type.strip()
    if not t:
        return ""

    prefix = ""
    # Variadic ...T
    if t.startswith("..."):
        prefix = "..."
        t = t[3:].strip()

    # Pointers and slices
    while t.startswith("[]") or t.startswith("*"):
        if t.startswith("[]"):
            prefix += "[]"
            t = t[2:].strip()
        elif t.startswith("*"):
            prefix += "*"
            t = t[1:].strip()

    # Resolve type aliases if known: e.g. type TargetID = string
    if type_aliases and t in type_aliases:
        alias_target = type_aliases[t]
        return prefix + normalize_go_type(alias_target, pkg_name, type_aliases)

    # Built-in primitive types have universal Go identity without package qualification
    if t in GO_BUILTIN_TYPES:
        return prefix + t

    # Explicitly qualified types (e.g. alpha.Identifier) preserve qualification
    if "." in t:
        return prefix + t

    # Unqualified user-defined type in known package: qualify to avoid collisions across packages
    if pkg_name:
        return prefix + f"{pkg_name}.{t}"

    return prefix + t


def split_param_groups(tokens: list[GoToken]) -> list[list[GoToken]]:
    """Split parameter tokens on comma at nesting depth 0."""
    groups: list[list[GoToken]] = []
    curr: list[GoToken] = []
    depth = 0
    for t in tokens:
        if t.val in ("(", "[", "{"):
            depth += 1
            curr.append(t)
        elif t.val in (")", "]", "}"):
            depth -= 1
            curr.append(t)
        elif t.val == "," and depth == 0:
            if curr:
                groups.append(curr)
                curr = []
        else:
            curr.append(t)
    if curr:
        groups.append(curr)
    return groups


def parse_param_types(
    tokens: list[GoToken],
    pkg_name: str = "",
    type_aliases: Optional[dict[str, str]] = None,
) -> list[str]:
    """Parse Go parameter list tokens into a list of normalized type strings."""
    groups = split_param_groups(tokens)
    if not groups:
        return []

    is_named = any(len(g) >= 2 and g[0].kind == "IDENT" and g[1].val != "." for g in groups)
    raw_types: list[str] = []
    if is_named:
        last_type = ""
        rev_types: list[str] = []
        for g in reversed(groups):
            if len(g) >= 2 and g[0].kind == "IDENT" and g[1].val != ".":
                type_raw = "".join(t.val for t in g[1:])
                last_type = type_raw
                rev_types.append(type_raw)
            elif len(g) == 1 and g[0].kind == "IDENT" and last_type:
                rev_types.append(last_type)
            else:
                rev_types.append("".join(t.val for t in g))
        raw_types = list(reversed(rev_types))
    else:
        for g in groups:
            raw_types.append("".join(t.val for t in g))

    return [normalize_go_type(rt, pkg_name, type_aliases) for rt in raw_types]


def parse_return_types(
    tokens: list[GoToken],
    pkg_name: str = "",
    type_aliases: Optional[dict[str, str]] = None,
) -> list[str]:
    """Parse Go return type tokens into a list of normalized type strings."""
    clean_toks = [t for t in tokens if t.val != "{"]
    if not clean_toks:
        return []
    if clean_toks[0].val == "(" and clean_toks[-1].val == ")":
        return parse_param_types(clean_toks[1:-1], pkg_name, type_aliases)
    raw = "".join(t.val for t in clean_toks)
    if not raw:
        return []
    return [normalize_go_type(raw, pkg_name, type_aliases)]


def are_go_signatures_compatible(
    sig1: dict[str, Any],
    sig2: dict[str, Any],
    type_aliases: Optional[dict[str, str]] = None,
) -> bool:
    """Check if method signature matches interface method signature with fail-closed type identity."""
    p1 = sig1.get("params", [])
    p2 = sig2.get("params", [])
    if len(p1) != len(p2):
        return False
    for a, b in zip(p1, p2):
        norm_a = normalize_go_type(a, type_aliases=type_aliases)
        norm_b = normalize_go_type(b, type_aliases=type_aliases)
        if norm_a != norm_b:
            return False

    r1 = sig1.get("returns", [])
    r2 = sig2.get("returns", [])
    if len(r1) != len(r2):
        return False
    for a, b in zip(r1, r2):
        norm_a = normalize_go_type(a, type_aliases=type_aliases)
        norm_b = normalize_go_type(b, type_aliases=type_aliases)
        if norm_a != norm_b:
            return False

    return True


class GoASTParser:
    """Lightweight recursive-descent parser for Go source files."""

    def __init__(self, tokens: list[GoToken]):
        self.tokens = tokens
        self.pos = 0
        self.n = len(tokens)
        self.package = ""
        self.type_aliases: dict[str, str] = {}

    def peek(self, offset: int = 0) -> Optional[GoToken]:
        idx = self.pos + offset
        if 0 <= idx < self.n:
            return self.tokens[idx]
        return None

    def match(self, kind: str, val: Optional[str] = None) -> bool:
        tok = self.peek()
        if not tok:
            return False
        if tok.kind != kind:
            return False
        if val is not None and tok.val != val:
            return False
        return True

    def consume(self) -> GoToken:
        tok = self.tokens[self.pos]
        self.pos += 1
        return tok

    def parse_file(self) -> dict[str, Any]:
        """Parse Go file into package, imports, structs, interfaces, methods, functions, and type aliases."""
        result: dict[str, Any] = {
            "package": "",
            "imports": {},  # identifier/alias -> imported path
            "structs": {},  # name -> {"fields": {name: type}, "line": int}
            "interfaces": {},  # name -> {"methods": {name: sig}, "line": int}
            "type_aliases": {},  # name -> target_type
            "methods": [],  # list of method dicts
            "functions": [],  # list of function dicts
            "variables": {},  # var_name -> type_or_val
        }

        while self.pos < self.n:
            tok = self.peek()
            if not tok:
                break

            # package <name>
            if tok.kind == "IDENT" and tok.val == "package":
                self.consume()
                if self.match("IDENT"):
                    self.package = self.consume().val
                    result["package"] = self.package
                continue

            # import ...
            if tok.kind == "IDENT" and tok.val == "import":
                self.consume()
                self._parse_imports(result["imports"])
                continue

            # type ...
            if tok.kind == "IDENT" and tok.val == "type":
                self.consume()
                self._parse_type_declaration(result)
                continue

            # func ...
            if tok.kind == "IDENT" and tok.val == "func":
                self.consume()
                self._parse_func_declaration(result)
                continue

            # var ...
            if tok.kind == "IDENT" and tok.val == "var":
                self.consume()
                self._parse_var_declaration(result["variables"])
                continue

            self.consume()

        return result

    def _parse_imports(self, imports_dict: dict[str, str]) -> None:
        """Parse single or grouped import statements."""
        if self.match("SYM", "("):
            self.consume()
            while self.pos < self.n and not self.match("SYM", ")"):
                alias: Optional[str] = None
                if self.match("IDENT") or (self.match("SYM") and self.peek().val in (".", "_")):
                    alias = self.consume().val

                if self.match("STR"):
                    path = self.consume().val.strip('"')
                    # Default alias is last element of path
                    default_alias = path.split("/")[-1]
                    imports_dict[alias or default_alias] = path
                else:
                    self.consume()
            if self.match("SYM", ")"):
                self.consume()
        elif self.match("IDENT") or (self.match("SYM") and self.peek().val in (".", "_")):
            alias = self.consume().val
            if self.match("STR"):
                path = self.consume().val.strip('"')
                imports_dict[alias] = path
        elif self.match("STR"):
            path = self.consume().val.strip('"')
            default_alias = path.split("/")[-1]
            imports_dict[default_alias] = path

    def _parse_type_declaration(self, result: dict[str, Any]) -> None:
        """Parse struct, interface, or type alias declarations."""
        if not self.match("IDENT"):
            return
        type_name_tok = self.consume()
        type_name = type_name_tok.val
        type_line = type_name_tok.line

        # Type alias: type PublicOrderService = orders.OrderService
        if self.match("SYM", "="):
            self.consume()
            target_parts: list[str] = []
            while self.pos < self.n and not (self.match("SYM", ";") or (self.peek() and self.peek().line > type_line)):
                target_parts.append(self.consume().val)
            target_str = "".join(target_parts)
            self.type_aliases[type_name] = target_str
            result["type_aliases"][type_name] = target_str
            return

        # Struct: type Name struct { ... }
        if self.match("IDENT", "struct"):
            self.consume()
            fields: dict[str, str] = {}
            embedded_structs: list[str] = []
            if self.match("SYM", "{"):
                self.consume()
                depth = 1
                while self.pos < self.n and depth > 0:
                    if self.match("SYM", "{"):
                        depth += 1
                        self.consume()
                    elif self.match("SYM", "}"):
                        depth -= 1
                        self.consume()
                    elif depth == 1 and self.match("IDENT"):
                        f_tok = self.consume()
                        f_name = f_tok.val
                        # Read field type
                        type_parts: list[str] = []
                        while self.pos < self.n and not (
                            self.match("SYM", "}")
                            or self.match("SYM", ";")
                            or (self.peek() and self.peek().line > f_tok.line)
                        ):
                            if self.match("STR"):  # Struct tag `json:"..."`
                                self.consume()
                                break
                            type_parts.append(self.consume().val)
                        if type_parts:
                            fields[f_name] = "".join(type_parts)
                        else:
                            # Embedded struct / anonymous field
                            clean_emb, _ = clean_go_type(f_name)
                            embedded_structs.append(clean_emb)
                            fields[f_name] = f_name
                    else:
                        self.consume()
            result["structs"][type_name] = {
                "fields": fields,
                "embedded_structs": embedded_structs,
                "line": type_line,
            }
            return

        # Interface: type Name interface { ... }
        if self.match("IDENT", "interface"):
            self.consume()
            methods: dict[str, Any] = {}
            embedded_interfaces: list[str] = []
            if self.match("SYM", "{"):
                self.consume()
                depth = 1
                while self.pos < self.n and depth > 0:
                    if self.match("SYM", "{"):
                        depth += 1
                        self.consume()
                    elif self.match("SYM", "}"):
                        depth -= 1
                        self.consume()
                    elif depth == 1 and self.match("IDENT"):
                        m_tok = self.consume()
                        m_name = m_tok.val
                        m_line = m_tok.line
                        # If followed by '(' -> method with signature
                        if self.match("SYM", "("):
                            sig_toks: list[GoToken] = []
                            while self.pos < self.n and not (
                                self.match("SYM", "}")
                                or self.match("SYM", ";")
                                or (self.peek() and self.peek().line > m_line)
                            ):
                                sig_toks.append(self.consume())
                            depth_p = 0
                            close_idx = -1
                            for idx_s, st in enumerate(sig_toks):
                                if st.val == "(":
                                    depth_p += 1
                                elif st.val == ")":
                                    depth_p -= 1
                                    if depth_p == 0:
                                        close_idx = idx_s
                                        break
                            p_toks = sig_toks[1:close_idx] if close_idx != -1 else []
                            r_toks = sig_toks[close_idx + 1 :] if close_idx != -1 else []
                            methods[m_name] = {
                                "params": parse_param_types(p_toks, pkg_name=self.package, type_aliases=self.type_aliases),
                                "returns": parse_return_types(r_toks, pkg_name=self.package, type_aliases=self.type_aliases),
                                "raw_sig": "".join(t.val for t in sig_toks),
                                "line": m_line,
                            }
                        else:
                            # Embedded interface: e.g. Reader or stream.Reader
                            emb_parts = [m_name]
                            while self.pos < self.n and not (
                                self.match("SYM", "}")
                                or self.match("SYM", ";")
                                or (self.peek() and self.peek().line > m_line)
                            ):
                                emb_parts.append(self.consume().val)
                            clean_emb, _ = clean_go_type("".join(emb_parts))
                            embedded_interfaces.append(clean_emb)
                    else:
                        self.consume()
            result["interfaces"][type_name] = {
                "methods": methods,
                "embedded_interfaces": embedded_interfaces,
                "line": type_line,
            }
            return

    def _parse_func_declaration(self, result: dict[str, Any]) -> None:
        """Parse function or receiver method declaration."""
        receiver: Optional[dict[str, Any]] = None

        # Method receiver: func (s *OrderService) Method(...)
        if self.match("SYM", "("):
            self.consume()
            rec_var = ""
            rec_type_parts: list[str] = []
            while self.pos < self.n and not self.match("SYM", ")"):
                tok = self.consume()
                if not rec_var and tok.kind == "IDENT" and self.peek() and self.peek().val not in (")", "."):
                    rec_var = tok.val
                else:
                    rec_type_parts.append(tok.val)
            if self.match("SYM", ")"):
                self.consume()

            raw_rec_type = "".join(rec_type_parts)
            clean_type, is_pointer = clean_go_type(raw_rec_type)
            receiver = {
                "var_name": rec_var,
                "raw_type": raw_rec_type,
                "clean_type": clean_type,
                "is_pointer": is_pointer,
            }

        if not self.match("IDENT"):
            return
        func_name_tok = self.consume()
        func_name = func_name_tok.val
        func_line = func_name_tok.line

        # Generic type parameters: func Name[T Constraint](...)
        generics: dict[str, str] = {}
        if self.match("SYM", "["):
            self.consume()
            depth = 1
            gen_tokens: list[GoToken] = []
            while self.pos < self.n and depth > 0:
                if self.match("SYM", "["):
                    depth += 1
                elif self.match("SYM", "]"):
                    depth -= 1
                if depth > 0:
                    gen_tokens.append(self.consume())
                else:
                    self.consume()
            gen_groups: list[list[GoToken]] = []
            g_curr: list[GoToken] = []
            for t in gen_tokens:
                if t.val == ",":
                    if g_curr:
                        gen_groups.append(g_curr)
                        g_curr = []
                else:
                    g_curr.append(t)
            if g_curr:
                gen_groups.append(g_curr)
            for gg in gen_groups:
                if len(gg) >= 2 and gg[0].kind == "IDENT":
                    t_param = gg[0].val
                    t_const = "".join(t.val for t in gg[1:])
                    clean_c, _ = clean_go_type(t_const)
                    generics[t_param] = clean_c

        # Parameters
        params: dict[str, str] = {}
        param_tokens: list[GoToken] = []
        if self.match("SYM", "("):
            self.consume()
            depth = 1
            while self.pos < self.n and depth > 0:
                if self.match("SYM", "("):
                    depth += 1
                elif self.match("SYM", ")"):
                    depth -= 1
                if depth > 0:
                    param_tokens.append(self.consume())
                else:
                    self.consume()
            # Extract basic params for local vars
            groups = split_param_groups(param_tokens)
            last_type = ""
            for g in reversed(groups):
                if len(g) >= 2 and g[0].kind == "IDENT" and g[1].val != ".":
                    type_str = "".join(t.val for t in g[1:])
                    last_type = type_str
                    params[g[0].val] = type_str
                elif len(g) == 1 and g[0].kind == "IDENT" and last_type:
                    params[g[0].val] = last_type

        # Return types (skip until {)
        ret_tokens: list[GoToken] = []
        while self.pos < self.n and not self.match("SYM", "{"):
            ret_tokens.append(self.consume())

        method_params = parse_param_types(param_tokens, pkg_name=self.package, type_aliases=self.type_aliases)
        method_returns = parse_return_types(ret_tokens, pkg_name=self.package, type_aliases=self.type_aliases)
        sig = {
            "params": method_params,
            "returns": method_returns,
        }

        # Body tokens
        body_tokens: list[GoToken] = []
        if self.match("SYM", "{"):
            self.consume()
            depth = 1
            while self.pos < self.n and depth > 0:
                if self.match("SYM", "{"):
                    depth += 1
                elif self.match("SYM", "}"):
                    depth -= 1
                if depth > 0:
                    body_tokens.append(self.consume())
                else:
                    self.consume()

        func_item = {
            "name": func_name,
            "line": func_line,
            "params": params,
            "generics": generics,
            "signature": sig,
            "receiver": receiver,
            "body_tokens": body_tokens,
            "is_test": func_name.startswith("Test"),
        }

        if receiver:
            result["methods"].append(func_item)
        else:
            result["functions"].append(func_item)

    def _parse_var_declaration(self, variables: dict[str, str]) -> None:
        """Parse package-level var declaration."""
        if self.match("IDENT"):
            v_name = self.consume().val
            v_type_parts: list[str] = []
            while self.pos < self.n and not self.match("SYM", ";") and self.peek() and self.peek().kind != "IDENT":
                if self.match("SYM", "="):
                    self.consume()
                    break
                v_type_parts.append(self.consume().val)
            if v_type_parts:
                variables[v_name] = "".join(v_type_parts)


class GoSemanticAdapter(LanguageSemanticAdapter):
    """High-accuracy semantic adapter for Go codebases."""

    @property
    def language(self) -> str:
        return "go"

    @property
    def file_extensions(self) -> tuple[str, ...]:
        return (".go",)

    def extract_definitions(
        self,
        abs_path: Path,
        rel_path: str,
        query_symbols: list[str],
    ) -> tuple[list[ImpactedEntity], list[str], set[str], dict[str, set[str]]]:
        entities: list[ImpactedEntity] = []
        candidate_targets: list[str] = list(query_symbols)
        target_types: set[str] = set()
        class_to_methods: dict[str, set[str]] = {}

        try:
            text = abs_path.read_text(encoding="utf-8", errors="ignore")
            tokens = tokenize_go(text)
            parser = GoASTParser(tokens)
            tree = parser.parse_file()

            for s_name in tree["structs"].keys():
                target_types.add(s_name)
            for i_name in tree["interfaces"].keys():
                target_types.add(i_name)

            for m in tree["methods"]:
                m_name = m["name"]
                rec = m["receiver"]
                if rec:
                    rec_type = rec["clean_type"]
                    target_types.add(rec_type)
                    class_to_methods.setdefault(rec_type, set()).add(m_name)
                if not candidate_targets or m_name in candidate_targets:
                    if m_name not in candidate_targets:
                        candidate_targets.append(m_name)

            for fn in tree["functions"]:
                fn_name = fn["name"]
                if not candidate_targets or fn_name in candidate_targets:
                    if fn_name not in candidate_targets:
                        candidate_targets.append(fn_name)

            for sym in candidate_targets:
                entities.append(
                    ImpactedEntity(
                        id=f"symbol:{sym}@{rel_path}",
                        entity_type="symbol",
                        name=sym,
                        path=rel_path,
                        confidence=1.0,
                        tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                        severity=ImpactSeverity.LOW.value,
                        reason=f"Target symbol defined in {rel_path}",
                        evidence=f"Definition in {rel_path}",
                        classification="target_definition",
                        direct_or_transitive="direct",
                        hop_distance=0,
                        resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                    )
                )
                # Qualified target definitions for concrete structs
                for s_name in target_types:
                    if sym in class_to_methods.get(s_name, set()):
                        entities.append(
                            ImpactedEntity(
                                id=f"symbol:{s_name}::{sym}@{rel_path}",
                                entity_type="symbol",
                                name=f"{s_name}::{sym}",
                                path=rel_path,
                                confidence=1.0,
                                tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                severity=ImpactSeverity.LOW.value,
                                reason=f"Target method defined on struct {s_name} in {rel_path}",
                                evidence=f"Receiver method declaration in {rel_path}",
                                classification="target_definition",
                                direct_or_transitive="direct",
                                hop_distance=0,
                                resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                metadata={"container": s_name, "symbol": sym},
                            )
                        )
                # Qualified target definitions for interfaces
                for i_name, i_info in tree.get("interfaces", {}).items():
                    if sym in i_info.get("methods", {}):
                        entities.append(
                            ImpactedEntity(
                                id=f"symbol:{i_name}::{sym}@{rel_path}",
                                entity_type="symbol",
                                name=f"{i_name}::{sym}",
                                path=rel_path,
                                confidence=1.0,
                                tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                severity=ImpactSeverity.LOW.value,
                                reason=f"Target method defined in interface {i_name} in {rel_path}",
                                evidence=f"Interface method specification in {rel_path}",
                                classification="target_definition",
                                direct_or_transitive="direct",
                                hop_distance=0,
                                resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                metadata={"container": i_name, "symbol": sym},
                            )
                        )
        except Exception as e:
            logger.debug(f"Failed extracting Go definitions from {rel_path}: {e}")

        return entities, candidate_targets, target_types, class_to_methods

    def extract_package_exposures(
        self,
        root: Path,
        target_files: list[Path],
        candidate_targets: list[str],
        target_types: set[str],
        target_stems: set[str],
    ) -> tuple[list[ImpactedEntity], list[UnifiedImpactEdge]]:
        entities: list[ImpactedEntity] = []
        edges: list[UnifiedImpactEdge] = []
        seen_pkg_ids: set[str] = set()

        for gf in root.rglob("*.go"):
            if gf in target_files or any(p in gf.parts for p in (".git", "vendor", ".venv", "node_modules")):
                continue
            try:
                gf_rel = gf.relative_to(root).as_posix()
                text = gf.read_text(encoding="utf-8", errors="ignore")
                tokens = tokenize_go(text)
                tree = GoASTParser(tokens).parse_file()

                # Check type aliases (e.g. type PublicOrderService = orders.OrderService)
                for alias_name, target_type_raw in tree.get("type_aliases", {}).items():
                    clean_target, _ = clean_go_type(target_type_raw)
                    if clean_target in target_types:
                        pkg_id = f"file:{gf_rel}"
                        if pkg_id not in seen_pkg_ids:
                            seen_pkg_ids.add(pkg_id)
                            entities.append(
                                ImpactedEntity(
                                    id=pkg_id,
                                    entity_type="package_export",
                                    name=gf.parent.name,
                                    path=gf_rel,
                                    confidence=1.0,
                                    tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                    severity=ImpactSeverity.MEDIUM.value,
                                    reason=f"Go package {gf_rel} re-exports {clean_target} via type alias {alias_name}",
                                    evidence=f"{gf_rel} defines type {alias_name} = {target_type_raw}",
                                    classification="package_exposure",
                                    direct_or_transitive="direct",
                                    hop_distance=1,
                                    resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                    metadata={"exposed_symbol": clean_target, "alias": alias_name},
                                )
                            )
                            rel_target_str = target_files[0].relative_to(root).as_posix() if target_files else ""
                            edges.append(
                                UnifiedImpactEdge.create_package_exposure(
                                    source=pkg_id,
                                    target=f"symbol:{clean_target}@{rel_target_str}",
                                    exposed_symbol=clean_target,
                                    confidence=1.0,
                                    evidence=f"{gf_rel} exposes {clean_target} through alias {alias_name}",
                                )
                            )
            except Exception as e:
                logger.debug(f"Failed parsing Go package exposure in {gf}: {e}")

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
        candidates: set[Path] = set()
        scanned_count = 0
        budget_exhausted = False

        for candidate_file in root.rglob("*.go"):
            if scanned_count >= max_scan_budget:
                budget_exhausted = True
                break
            if any(p in candidate_file.parts for p in (".git", "vendor", ".venv", "node_modules")):
                continue
            if candidate_file in processed_target_files:
                continue

            scanned_count += 1
            try:
                cf_text = candidate_file.read_text(encoding="utf-8", errors="ignore")
                matches_sym = any(s in cf_text for s in target_set) if target_set else False
                matches_type = any(t in cf_text for t in target_types) if target_types else False
                matches_stem = any(stem in cf_text for stem in target_stems)

                if matches_sym or matches_type or matches_stem:
                    candidates.add(candidate_file)
            except Exception:
                continue

        return candidates, scanned_count, budget_exhausted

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
        result = AdapterAnalysisResult()
        seen_caller_ids: set[str] = set()

        # Step 1: Pre-index structs, interfaces, methods, and packages across candidate files and target file
        file_trees: dict[Path, dict[str, Any]] = {}
        struct_fields: dict[str, dict[str, str]] = {}
        interface_methods: dict[str, dict[str, Any]] = {}
        interface_defs: dict[str, dict[str, Any]] = {}  # iface_name -> {"file": str, "line": int, "embedded_interfaces": list[str]}
        struct_defs: dict[str, dict[str, Any]] = {}  # struct_name -> {"file": str, "line": int, "embedded_structs": list[str]}
        struct_methods: dict[str, dict[str, dict[str, Any]]] = {}  # struct_name -> {method_name -> info}
        method_receivers: dict[str, dict[str, Any]] = {}  # method_name -> {"receiver_type": str, "is_pointer": bool}
        global_type_aliases: dict[str, str] = {}
        known_types: set[str] = set(target_types)

        files_to_preindex = set(candidate_files)
        if target_rel_file:
            tf = root / target_rel_file
            if tf.is_file():
                files_to_preindex.add(tf)
                # In Go, package scope is directory-level: include siblings in the same package
                files_to_preindex.update(tf.parent.glob("*.go"))

        for cf in sorted(files_to_preindex):
            try:
                cf_rel = cf.relative_to(root).as_posix()
                text = cf.read_text(encoding="utf-8", errors="ignore")
                tokens = tokenize_go(text)
                tree = GoASTParser(tokens).parse_file()
                file_trees[cf] = tree
                global_type_aliases.update(tree.get("type_aliases", {}))

                for s_name, s_info in tree["structs"].items():
                    struct_fields[s_name] = s_info["fields"]
                    known_types.add(s_name)
                    struct_defs[s_name] = {
                        "file": cf_rel,
                        "line": s_info.get("line", 1),
                        "embedded_structs": s_info.get("embedded_structs", []),
                    }

                for i_name, i_info in tree["interfaces"].items():
                    known_types.add(i_name)
                    interface_methods[i_name] = i_info["methods"]
                    interface_defs[i_name] = {
                        "file": cf_rel,
                        "line": i_info.get("line", 1),
                        "embedded_interfaces": i_info.get("embedded_interfaces", []),
                    }

                for m in tree["methods"]:
                    m_name = m["name"]
                    rec = m["receiver"]
                    if rec:
                        method_receivers.setdefault(m_name, rec)
                        rec_clean = rec["clean_type"]
                        known_types.add(rec_clean)
                        struct_methods.setdefault(rec_clean, {})[m_name] = {
                            "is_pointer": rec["is_pointer"],
                            "file": cf_rel,
                            "line": m.get("line"),
                            "signature": m.get("signature", {}),
                        }
            except Exception as e:
                logger.debug(f"Failed pre-indexing Go candidate {cf}: {e}")

        # Step 1a: Expand embedded interfaces (fixed-point expansion for nested embeddings)
        changed = True
        while changed:
            changed = False
            for i_name, i_info in interface_defs.items():
                for emb in i_info.get("embedded_interfaces", []):
                    clean_emb = emb.split(".")[-1]
                    if clean_emb in interface_methods:
                        for m_name, m_sig in interface_methods[clean_emb].items():
                            if m_name not in interface_methods[i_name]:
                                interface_methods[i_name][m_name] = m_sig
                                changed = True

        # Step 1b: Expand embedded structs (fixed-point expansion for nested struct embeddings with shadowing)
        changed = True
        while changed:
            changed = False
            for s_name, s_info in struct_defs.items():
                s_meths = struct_methods.setdefault(s_name, {})
                for emb in s_info.get("embedded_structs", []):
                    clean_emb = emb.split(".")[-1]
                    if clean_emb in struct_methods:
                        for m_name, m_info in struct_methods[clean_emb].items():
                            if m_name not in s_meths:
                                s_meths[m_name] = m_info
                                changed = True

        # Step 1c: Resolve implicit interface satisfaction
        # In Go, a type implements an interface if its method set satisfies all interface methods
        # with fully compatible signatures.
        struct_implements: dict[str, set[str]] = {}
        for s_name, s_meths in struct_methods.items():
            for i_name, i_meths in interface_methods.items():
                if not i_meths:
                    continue
                all_satisfied = True
                requires_pointer = False
                for m_name, iface_meth in i_meths.items():
                    if m_name not in s_meths:
                        all_satisfied = False
                        break
                    m_info = s_meths[m_name]
                    iface_sig = iface_meth if isinstance(iface_meth, dict) else {}
                    if not are_go_signatures_compatible(m_info.get("signature", {}), iface_sig, type_aliases=global_type_aliases):
                        all_satisfied = False
                        break
                    if m_info.get("is_pointer", False):
                        requires_pointer = True

                if all_satisfied:
                    struct_implements.setdefault(s_name, set()).add(i_name)
                    satisfies_label = f"*{s_name}" if requires_pointer else s_name
                    for m_name in i_meths:
                        if not target_set or m_name in target_set:
                            if s_name in target_types or i_name in target_types:
                                m_info = s_meths[m_name]
                                cf_rel = m_info.get("file", target_rel_file)
                                iface_file = interface_defs.get(i_name, {}).get("file", target_rel_file)
                                impl_src = f"symbol:{s_name}::{m_name}@{cf_rel}"
                                iface_tgt = f"symbol:{i_name}::{m_name}@{iface_file}"
                                result.edges.append(
                                    UnifiedImpactEdge(
                                        source=impl_src,
                                        target=iface_tgt,
                                        relationship=EdgeRelationship.CONNECTS_TO.value,
                                        confidence=1.0,
                                        tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                        severity=ImpactSeverity.LOW.value,
                                        evidence=f"Go type '{satisfies_label}' implicitly satisfies interface method '{i_name}.{m_name}'",
                                        classification="interface_implementation",
                                        hop_distance=1,
                                        resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                        attributes={
                                            "implementing_struct": s_name,
                                            "is_pointer_receiver": requires_pointer,
                                            "implemented_interface": i_name,
                                            "method_name": m_name,
                                            "line_number": m_info.get("line"),
                                        },
                                    )
                                )
                                result.entities.append(
                                    ImpactedEntity(
                                        id=impl_src,
                                        entity_type="symbol",
                                        name=f"{s_name}::{m_name}",
                                        path=cf_rel,
                                        confidence=1.0,
                                        tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                        severity=ImpactSeverity.LOW.value,
                                        reason=f"Implicit interface satisfaction: {satisfies_label} implements {i_name}",
                                        evidence=f"Method defined in {cf_rel}",
                                        classification="interface_implementation_target",
                                        direct_or_transitive="direct",
                                        hop_distance=1,
                                        resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                        metadata={"implementing_struct": s_name, "interface": i_name, "is_pointer": requires_pointer},
                                    )
                                )

        # Step 2: Semantic call-site analysis per candidate file
        for cf in sorted(candidate_files):
            tree = file_trees.get(cf)
            if not tree:
                continue

            cf_rel = cf.relative_to(root).as_posix()
            is_test_file = "test" in cf_rel.lower() or cf_rel.endswith("_test.go")

            # Check reflection calls (e.g. MethodByName):
            all_tokens = []
            for fn in tree["functions"] + tree["methods"]:
                all_tokens.extend(fn.get("body_tokens", []))
            for i, tok in enumerate(all_tokens):
                if tok.kind == "IDENT" and tok.val == "MethodByName":
                    if i + 2 < len(all_tokens) and all_tokens[i + 1].kind == "SYM" and all_tokens[i + 1].val == "(":
                        refl_id = f"symbol:MethodByName@{cf_rel}"
                        if refl_id not in seen_caller_ids:
                            seen_caller_ids.add(refl_id)
                            result.heuristic_candidates.append(
                                f"{cf_rel}::MethodByName (heuristic: reflection_call, confidence=0.45)"
                            )
                            result.edges.append(
                                UnifiedImpactEdge(
                                    source=refl_id,
                                    target=f"symbol:{list(target_set)[0]}@{target_rel_file}",
                                    relationship=EdgeRelationship.CONNECTS_TO.value,
                                    confidence=0.45,
                                    tier=ConfidenceTier.INFERRED_CONTRACT.value,
                                    severity=ImpactSeverity.LOW.value,
                                    evidence=f"Dynamic reflection call via reflect.ValueOf().MethodByName()",
                                    classification="reflection_call_candidate",
                                    hop_distance=1,
                                    resolution_evidence=ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                                    attributes={"line_number": tok.line},
                                )
                            )

            callable_items = []
            for m in tree["methods"]:
                rec = m["receiver"]
                container = rec["clean_type"] if rec else None
                callable_items.append((m, container))
            for fn in tree["functions"]:
                callable_items.append((fn, None))

            for fn_item, container in callable_items:
                fn_name = fn_item["name"]
                is_test = fn_item.get("is_test", False) or is_test_file
                caller_label = f"{container}::{fn_name}" if container else fn_name
                caller_id = f"symbol:{caller_label}@{cf_rel}"

                body = fn_item.get("body_tokens", [])
                local_vars: dict[str, str] = dict(fn_item.get("params", {}))
                generics: dict[str, str] = fn_item.get("generics", {})
                for g_var, g_bound in generics.items():
                    for p_k, p_v in list(local_vars.items()):
                        if p_v == g_var or p_v.endswith(g_var):
                            local_vars[p_k] = g_bound

                if fn_item.get("receiver"):
                    rec = fn_item["receiver"]
                    if rec.get("var_name"):
                        local_vars[rec["var_name"]] = rec["raw_type"]

                # Scan body tokens for local variable declarations and calls
                i = 0
                n = len(body)
                while i < n:
                    tok = body[i]

                    # Short variable assignment: varName := expr
                    if (
                        tok.kind == "IDENT"
                        and i + 2 < n
                        and body[i + 1].kind == "SYM"
                        and body[i + 1].val == ":="
                    ):
                        v_name = tok.val
                        v_expr_tok = body[i + 2]
                        # e.g. svc := NewOrderService(...) or svc := &orders.OrderService{}
                        if v_expr_tok.kind == "SYM" and v_expr_tok.val == "&":
                            if i + 3 < n and body[i + 3].kind == "IDENT":
                                local_vars[v_name] = "*" + body[i + 3].val
                        elif v_expr_tok.kind == "IDENT":
                            if v_expr_tok.val.startswith("New") and any(tt in v_expr_tok.val for tt in target_types):
                                for tt in target_types:
                                    if tt in v_expr_tok.val:
                                        local_vars[v_name] = f"*{tt}"
                            else:
                                local_vars[v_name] = v_expr_tok.val
                        i += 2
                        continue

                    # Method call: receiver.Method(...) or expr.field.Method(...)
                    if (
                        tok.kind == "SYM"
                        and tok.val == "."
                        and i + 2 < n
                        and body[i + 1].kind == "IDENT"
                        and body[i + 2].kind == "SYM"
                        and body[i + 2].val == "("
                    ):
                        method_tok = body[i + 1]
                        method_name = method_tok.val

                        # Identify receiver preceding the dot
                        r_tok_idx = i - 1
                        r_type_raw: Optional[str] = None
                        if r_tok_idx >= 0 and body[r_tok_idx].kind == "IDENT":
                            r_name = body[r_tok_idx].val

                            # Check if receiver is a field on self/this (e.g. c.OrderService or p.processor)
                            if (
                                r_tok_idx >= 2
                                and body[r_tok_idx - 1].kind == "SYM"
                                and body[r_tok_idx - 1].val == "."
                                and body[r_tok_idx - 2].kind == "IDENT"
                            ):
                                container_rec_var = body[r_tok_idx - 2].val
                                enclosing_struct = container or ""
                                if enclosing_struct in struct_fields:
                                    r_type_raw = struct_fields[enclosing_struct].get(r_name)
                            elif r_name in local_vars:
                                r_type_raw = local_vars[r_name]
                            elif r_name in struct_fields.get(container or "", {}):
                                r_type_raw = struct_fields[container][r_name]
                            elif r_name in known_types:
                                r_type_raw = r_name
                            elif r_name in ("s", "c", "self", "this") and container in struct_methods:
                                if method_name in struct_methods[container]:
                                    r_type_raw = container
                            elif container and container in struct_methods:
                                if method_name in struct_methods[container]:
                                    r_type_raw = container

                        if method_name in target_set:
                            clean_type, is_pointer = clean_go_type(r_type_raw or "")
                            is_target_type = clean_type in target_types

                            # 1. Concrete Direct Receiver Call
                            if is_target_type and clean_type not in interface_methods:
                                concrete_target = f"symbol:{clean_type}::{method_name}@{target_rel_file}"
                                if caller_id == concrete_target:
                                    i += 3
                                    continue
                                if caller_id not in seen_caller_ids:
                                    seen_caller_ids.add(caller_id)
                                    if is_test:
                                        result.tests_affected.append(f"{cf_rel}::{caller_label}")
                                        result.edges.append(
                                            UnifiedImpactEdge.create_test_coverage(
                                                source=caller_id,
                                                target=concrete_target,
                                                test_intent=TestIntent.DIRECT_EXECUTION.value,
                                                confidence=1.0,
                                                evidence=f"Go test directly executes {clean_type}.{method_name}",
                                                line_number=method_tok.line,
                                            )
                                        )
                                    else:
                                        result.direct_callers.append(f"{cf_rel}::{caller_label}")
                                        result.edges.append(
                                            UnifiedImpactEdge.create_direct_call(
                                                source=caller_id,
                                                target=concrete_target,
                                                binding=BindingStrength.EXACT_AST_SYMBOL.value,
                                                confidence=1.0,
                                                evidence=f"Direct Go method invocation on {r_type_raw or clean_type}",
                                                line_number=method_tok.line,
                                                attributes={"container_class": clean_type, "is_pointer": is_pointer},
                                            )
                                        )
                                    result.entities.append(
                                        ImpactedEntity(
                                            id=caller_id,
                                            entity_type="symbol",
                                            name=caller_label,
                                            path=cf_rel,
                                            confidence=1.0,
                                            tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                            severity=ImpactSeverity.MEDIUM.value if is_test else ImpactSeverity.HIGH.value,
                                            reason=f"Direct call to Go method {clean_type}.{method_name}",
                                            evidence=f"Receiver resolved to {clean_type}",
                                            classification="unit_test" if is_test else "caller_function",
                                            direct_or_transitive="transitive" if is_test else "direct",
                                            hop_distance=1,
                                            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                            metadata={"target_symbol": method_name, "receiver_type": clean_type, "line": method_tok.line},
                                        )
                                    )

                            # 2. Interface Contract Polymorphic Dispatch
                            elif clean_type in interface_methods and method_name in interface_methods[clean_type]:
                                # Target container filtering: if target is a struct, verify it implements this interface
                                target_structs = [t for t in target_types if t not in interface_methods]
                                is_satisfied = (
                                    not target_types
                                    or not target_structs
                                    or clean_type in target_types
                                    or any(clean_type in struct_implements.get(ts, set()) for ts in target_structs)
                                )
                                if not is_satisfied:
                                    logger.debug(
                                        f"Rejected indirect dispatch {caller_label}: target {target_structs} does not satisfy interface '{clean_type}'"
                                    )
                                elif caller_id not in seen_caller_ids:
                                    seen_caller_ids.add(caller_id)
                                    iface_file = interface_defs.get(clean_type, {}).get("file", target_rel_file)
                                    iface_target = f"symbol:{clean_type}::{method_name}@{iface_file}"
                                    result.entities.append(
                                        ImpactedEntity(
                                            id=caller_id,
                                            entity_type="symbol",
                                            name=caller_label,
                                            path=cf_rel,
                                            confidence=0.90,
                                            tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                            severity=ImpactSeverity.MEDIUM.value,
                                            reason=f"Polymorphic dispatch through Go interface '{clean_type}'",
                                            evidence=f"Interface '{clean_type}' method '{method_name}' invoked",
                                            classification="indirect_dispatch",
                                            direct_or_transitive="direct",
                                            hop_distance=1,
                                            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                            metadata={"target_symbol": method_name, "interface": clean_type, "line": method_tok.line},
                                        )
                                    )
                                    result.edges.append(
                                        UnifiedImpactEdge.create_indirect_dispatch(
                                            source=caller_id,
                                            target=iface_target,
                                            confidence=0.90,
                                            evidence=f"Polymorphic dispatch via Go interface {clean_type}.{method_name}",
                                            container_class=clean_type,
                                            line_number=method_tok.line,
                                            binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                                        )
                                    )

                            # 3. Same-Name Unrelated Method (Negative Control Rejection)
                            elif clean_type and not is_target_type:
                                logger.debug(
                                    f"Rejected Go negative-control call {caller_label} on unrelated receiver '{clean_type}'"
                                )

                            # 4. Unresolved receiver fallback
                            elif not clean_type:
                                result.heuristic_candidates.append(
                                    f"{cf_rel}::{caller_label} (heuristic: unlinked_method_candidate, confidence=0.35)"
                                )
                                result.edges.append(
                                    UnifiedImpactEdge(
                                        source=caller_id,
                                        target=f"symbol:{method_name}@{target_rel_file}",
                                        relationship=EdgeRelationship.CONNECTS_TO.value,
                                        confidence=0.35,
                                        tier=ConfidenceTier.INFERRED_CONTRACT.value,
                                        severity=ImpactSeverity.LOW.value,
                                        evidence=f"Unlinked name match '{method_name}' with unresolved receiver",
                                        classification="heuristic_call_candidate",
                                        hop_distance=1,
                                        resolution_evidence=ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                                        attributes={"line_number": method_tok.line},
                                    )
                                )

                        i += 3
                        continue

                    i += 1

        return result
