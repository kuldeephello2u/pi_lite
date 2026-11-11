"""Rust Semantic Impact Adapter for Pi Lite.

Provides AST-aware symbol indexing, receiver-aware direct call resolution,
trait implementation mapping, dynamic trait object polymorphic dispatch,
generic bound dispatch, macro candidate qualification, and negative-control rejection.
"""
from __future__ import annotations

import logging
from pathlib import Path
import re
from typing import Any, NamedTuple, Optional, List, Dict, Set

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


class RustToken(NamedTuple):
    kind: str
    val: str
    line: int
    col: int


def tokenize_rust(source: str) -> List[RustToken]:
    """Fast lexical tokenizer for Rust source code supporting lifetimes, macros, and attributes."""
    tokens: List[RustToken] = []
    line = 1
    col = 1
    i = 0
    n = len(source)

    while i < n:
        c = source[i]

        # Whitespace
        if c == '\n':
            line += 1
            col = 1
            i += 1
            continue
        elif c in ' \t\r':
            col += 1
            i += 1
            continue

        # Line comment: // ...
        if c == '/' and i + 1 < n and source[i + 1] == '/':
            i += 2
            while i < n and source[i] != '\n':
                i += 1
            continue

        # Block comment: /* ... */
        if c == '/' and i + 1 < n and source[i + 1] == '*':
            i += 2
            col += 2
            nesting = 1
            while i < n and nesting > 0:
                if source[i] == '\n':
                    line += 1
                    col = 1
                    i += 1
                elif source[i] == '/' and i + 1 < n and source[i + 1] == '*':
                    nesting += 1
                    i += 2
                    col += 2
                elif source[i] == '*' and i + 1 < n and source[i + 1] == '/':
                    nesting -= 1
                    i += 2
                    col += 2
                else:
                    col += 1
                    i += 1
            continue

        # Raw string: r#"..."# or r"..."
        if c == 'r' and i + 1 < n and (source[i + 1] == '"' or source[i + 1] == '#'):
            start_line = line
            start_col = col
            i += 1
            hashes = 0
            while i < n and source[i] == '#':
                hashes += 1
                i += 1
            if i < n and source[i] == '"':
                i += 1
                closing = '"' + '#' * hashes
                val_start = i
                while i < n and not source.startswith(closing, i):
                    if source[i] == '\n':
                        line += 1
                        col = 1
                    else:
                        col += 1
                    i += 1
                val = source[val_start:i]
                i += len(closing)
                tokens.append(RustToken("STRING", val, start_line, start_col))
                continue

        # String literal: "..."
        if c == '"':
            start_line = line
            start_col = col
            i += 1
            val_chars: list[str] = []
            while i < n and source[i] != '"':
                if source[i] == '\\' and i + 1 < n:
                    val_chars.append(source[i:i + 2])
                    i += 2
                    col += 2
                elif source[i] == '\n':
                    line += 1
                    col = 1
                    val_chars.append(source[i])
                    i += 1
                else:
                    val_chars.append(source[i])
                    col += 1
                    i += 1
            i += 1
            col += 1
            tokens.append(RustToken("STRING", "".join(val_chars), start_line, start_col))
            continue

        # Lifetime or character literal: 'a vs 'x'
        if c == "'":
            start_line = line
            start_col = col
            # Character literal check: 'c' or '\n'
            if i + 2 < n and (
                source[i + 2] == "'" or (source[i + 1] == '\\' and i + 3 < n and source[i + 3] == "'")
            ):
                if source[i + 1] == '\\':
                    tokens.append(RustToken("CHAR", source[i:i + 4], start_line, start_col))
                    i += 4
                    col += 4
                else:
                    tokens.append(RustToken("CHAR", source[i:i + 3], start_line, start_col))
                    i += 3
                    col += 3
                continue

            # Lifetime token: 'a, 'static, etc.
            if i + 1 < n and (source[i + 1].isalpha() or source[i + 1] == '_'):
                end = i + 1
                while end < n and (source[end].isalnum() or source[end] == '_'):
                    end += 1
                tokens.append(RustToken("LIFETIME", source[i:end], start_line, start_col))
                col += (end - i)
                i = end
                continue

        # Attributes: #[...] or #![...]
        if c == '#' and i + 1 < n and (source[i + 1] == '[' or (source[i + 1] == '!' and i + 2 < n and source[i + 2] == '[')):
            start_line = line
            start_col = col
            is_inner = source[i + 1] == '!'
            i += 3 if is_inner else 2
            col += 3 if is_inner else 2
            nesting = 1
            attr_chars: list[str] = []
            while i < n and nesting > 0:
                if source[i] == '[':
                    nesting += 1
                elif source[i] == ']':
                    nesting -= 1
                    if nesting == 0:
                        i += 1
                        col += 1
                        break
                if source[i] == '\n':
                    line += 1
                    col = 1
                else:
                    col += 1
                attr_chars.append(source[i])
                i += 1
            tokens.append(RustToken("ATTR", "".join(attr_chars), start_line, start_col))
            continue

        # Identifiers & keywords
        if c.isalpha() or c == '_':
            start_line = line
            start_col = col
            val_chars = [c]
            i += 1
            col += 1
            while i < n and (source[i].isalnum() or source[i] == '_'):
                val_chars.append(source[i])
                i += 1
                col += 1
            tokens.append(RustToken("IDENT", "".join(val_chars), start_line, start_col))
            continue

        # Numeric literals
        if c.isdigit():
            start_line = line
            start_col = col
            val_chars = [c]
            i += 1
            col += 1
            while i < n and (source[i].isalnum() or source[i] in '._'):
                val_chars.append(source[i])
                i += 1
                col += 1
            tokens.append(RustToken("NUM", "".join(val_chars), start_line, start_col))
            continue

        # Double-character symbols
        two = source[i:i + 2]
        if two in ("::", "->", "=>", "==", "!=", "<=", ">=", "&&", "||", ".."):
            tokens.append(RustToken("SYM", two, line, col))
            i += 2
            col += 2
            continue

        # Single-character symbol
        tokens.append(RustToken("SYM", c, line, col))
        i += 1
        col += 1

    return tokens


def clean_rust_type(raw_type: str) -> tuple[str, bool]:
    """Strips references, lifetimes, wrappers, and identifies trait objects.
    
    Returns:
        (base_type_name, is_trait_object)
    """
    t = raw_type.strip()
    is_trait_object = "dyn " in t or "dyn" in t

    # Strip leading references and lifetimes (&'a mut, &mut, &, etc.)
    t = re.sub(r"^&('[\w]+)?\s*", "", t)
    t = re.sub(r"^(mut|const)\s+", "", t)

    # Strip container wrappers: Box<dyn ...>, Arc<...>, Option<...>, etc.
    if "<" in t and ">" in t:
        inner = t[t.find("<") + 1 : t.rfind(">")].strip()
        if "dyn " in inner or inner.startswith("dyn"):
            is_trait_object = True
            inner = re.sub(r"^dyn\s*", "", inner).strip()
        t = inner

    if t.startswith("dyn ") or t.startswith("dyn"):
        is_trait_object = True
        t = re.sub(r"^dyn\s*", "", t).strip()

    t = re.sub(r"^&('[\w]+)?\s*", "", t)
    t = re.sub(r"^(mut|const)\s+", "", t)
    return t.strip(), is_trait_object


def _has_doc_hidden(attrs: List[str]) -> bool:
    """Return True when attributes mark an item or module with #[doc(hidden)]."""
    return any("doc(hidden)" in re.sub(r"\s+", "", a.lower()) for a in attrs)


def _parse_generic_type_params(gen_str: str) -> tuple[set[str], dict[str, str]]:
    """Parse generic parameter names and trait bounds from a `<...>` header."""
    inner = gen_str.strip()
    if inner.startswith("<") and inner.endswith(">"):
        inner = inner[1:-1]

    parts: list[str] = []
    cur: list[str] = []
    angle_depth = 0
    paren_depth = 0
    for ch in inner:
        if ch == "<":
            angle_depth += 1
        elif ch == ">":
            angle_depth = max(0, angle_depth - 1)
        elif ch == "(":
            paren_depth += 1
        elif ch == ")":
            paren_depth = max(0, paren_depth - 1)
        elif ch == "," and angle_depth == 0 and paren_depth == 0:
            parts.append("".join(cur))
            cur = []
            continue
        cur.append(ch)
    if cur:
        parts.append("".join(cur))

    param_names: set[str] = set()
    bounds: dict[str, str] = {}
    for raw_part in parts:
        part = raw_part.strip()
        if not part or part.startswith("'"):
            continue
        if ":" in part:
            g_param, g_bound = part.split(":", 1)
            pname = g_param.strip()
            if pname.startswith("const "):
                pname = pname[len("const "):].strip()
            if pname:
                param_names.add(pname)
                bounds[pname] = g_bound.strip()
        else:
            pname = part
            if pname.startswith("const "):
                pname = pname[len("const "):].strip()
            if pname:
                param_names.add(pname)
    return param_names, bounds


class RustASTParser:
    """Lightweight recursive-descent parser extracting items, traits, impls, macros, and bodies."""

    def __init__(self, tokens: List[RustToken]):
        self.tokens = tokens
        self.pos = 0
        self.n = len(tokens)

    def peek(self, offset: int = 0) -> Optional[RustToken]:
        idx = self.pos + offset
        if 0 <= idx < self.n:
            return self.tokens[idx]
        return None

    def consume(self) -> Optional[RustToken]:
        if self.pos < self.n:
            tok = self.tokens[self.pos]
            self.pos += 1
            return tok
        return None

    def match(self, kind: str, val: Optional[str] = None) -> bool:
        tok = self.peek()
        if not tok or tok.kind != kind:
            return False
        if val is not None and tok.val != val:
            return False
        return True

    def expect(self, kind: str, val: Optional[str] = None) -> RustToken:
        tok = self.consume()
        if not tok:
            raise ValueError(f"Unexpected EOF, expected {kind} {val}")
        if tok.kind != kind or (val is not None and tok.val != val):
            raise ValueError(f"Expected {kind} {val} at line {tok.line}:{tok.col}, got {tok.kind} {tok.val}")
        return tok

    def parse_file(
        self,
        enclosing_pub: bool = True,
        enclosing_doc_hidden: bool = False,
        mod_path: tuple[str, ...] = (),
    ) -> Dict[str, Any]:
        result: Dict[str, Any] = {
            "uses": [],
            "structs": {},
            "traits": {},
            "enums": {},
            "types": {},
            "impls": [],
            "functions": [],
            "macro_defs": [],
        }
        attrs: list[str] = []
        visibility = "private"  # "private", "restricted", or "pub"

        while self.pos < self.n:
            tok = self.peek()
            if not tok:
                break

            if tok.kind == "ATTR":
                attrs.append(self.consume().val)
                continue

            if tok.kind == "IDENT" and tok.val == "pub":
                visibility = "pub"
                self.consume()
                if self.match("SYM", "("):
                    visibility = "restricted"
                    self.consume()
                    depth = 1
                    while self.pos < self.n and depth > 0:
                        pt = self.consume()
                        if pt and pt.kind == "SYM" and pt.val == "(":
                            depth += 1
                        elif pt and pt.kind == "SYM" and pt.val == ")":
                            depth -= 1
                continue

            item_is_pub = enclosing_pub and (visibility == "pub")
            item_doc_hidden = enclosing_doc_hidden or _has_doc_hidden(attrs)

            # macro_rules! definition
            if tok.kind == "IDENT" and tok.val == "macro_rules":
                if self.peek(1) and self.peek(1).val == "!":
                    self.consume()  # macro_rules
                    self.consume()  # !
                    m_name = self.consume().val if self.match("IDENT") else "unnamed_macro"
                    body = self._extract_block_tokens() if self.match("SYM", "{") else []
                    is_macro_export = any("macro_export" in re.sub(r"\s+", "", a.lower()) for a in attrs)
                    result["macro_defs"].append({
                        "name": m_name,
                        "is_pub": is_macro_export,
                        "is_doc_hidden": item_doc_hidden,
                        "mod_path": mod_path,
                        "body_tokens": body,
                        "line": tok.line,
                    })
                    visibility = "private"
                    attrs = []
                    continue

            if tok.kind == "IDENT" and tok.val == "use":
                u = self._parse_use(
                    is_pub=item_is_pub,
                    attrs=attrs,
                    mod_path=mod_path,
                    is_doc_hidden=item_doc_hidden,
                )
                result["uses"].append(u)
                visibility = "private"
                attrs = []
                continue

            if tok.kind == "IDENT" and tok.val == "mod":
                self.consume()
                mod_name = ""
                if self.match("IDENT"):
                    mod_name = self.consume().val
                if self.match("SYM", ";"):
                    self.consume()
                elif self.match("SYM", "{"):
                    mod_body = self._extract_block_tokens()
                    if mod_body:
                        inner_parser = RustASTParser(mod_body)
                        next_mod_path = mod_path + ((mod_name,) if mod_name else ())
                        inner_tree = inner_parser.parse_file(
                            enclosing_pub=item_is_pub,
                            enclosing_doc_hidden=item_doc_hidden,
                            mod_path=next_mod_path,
                        )
                        result["uses"].extend(inner_tree.get("uses", []))
                        result["structs"].update(inner_tree.get("structs", {}))
                        result["traits"].update(inner_tree.get("traits", {}))
                        result["enums"].update(inner_tree.get("enums", {}))
                        result["types"].update(inner_tree.get("types", {}))
                        result["impls"].extend(inner_tree.get("impls", []))
                        result["functions"].extend(inner_tree.get("functions", []))
                        result["macro_defs"].extend(inner_tree.get("macro_defs", []))
                visibility = "private"
                attrs = []
                continue

            if tok.kind == "IDENT" and tok.val == "struct":
                s = self._parse_struct(item_is_pub, attrs)
                if s:
                    s["is_doc_hidden"] = item_doc_hidden
                    s["mod_path"] = mod_path
                    result["structs"][s["name"]] = s
                visibility = "private"
                attrs = []
                continue

            if tok.kind == "IDENT" and tok.val == "trait":
                t = self._parse_trait(item_is_pub, attrs)
                if t:
                    t["is_doc_hidden"] = item_doc_hidden
                    t["mod_path"] = mod_path
                    result["traits"][t["name"]] = t
                visibility = "private"
                attrs = []
                continue

            if tok.kind == "IDENT" and tok.val == "enum":
                e = self._parse_enum(item_is_pub, attrs, mod_path=mod_path, is_doc_hidden=item_doc_hidden)
                if e:
                    result["enums"][e["name"]] = e
                visibility = "private"
                attrs = []
                continue

            if tok.kind == "IDENT" and tok.val == "type":
                ty = self._parse_type_alias(item_is_pub, attrs, mod_path=mod_path, is_doc_hidden=item_doc_hidden)
                if ty:
                    result["types"][ty["name"]] = ty
                visibility = "private"
                attrs = []
                continue

            if tok.kind == "IDENT" and tok.val == "impl":
                imp = self._parse_impl(attrs)
                if imp:
                    imp["mod_path"] = mod_path
                    result["impls"].append(imp)
                visibility = "private"
                attrs = []
                continue

            if tok.kind == "IDENT" and tok.val == "fn":
                fn_item = self._parse_fn(item_is_pub, attrs)
                if fn_item:
                    fn_item["is_pub"] = item_is_pub
                    fn_item["is_doc_hidden"] = item_doc_hidden
                    fn_item["mod_path"] = mod_path
                    result["functions"].append(fn_item)
                visibility = "private"
                attrs = []
                continue

            self.consume()
            visibility = "private"
            attrs = []

        return result

    def _parse_enum(
        self,
        is_pub: bool,
        attrs: List[str],
        mod_path: tuple[str, ...] = (),
        is_doc_hidden: bool = False,
    ) -> Optional[Dict[str, Any]]:
        self.expect("IDENT", "enum")
        if not self.match("IDENT"):
            return None
        name_tok = self.consume()
        name = name_tok.val
        if self.match("SYM", "<"):
            self._consume_generics()
        if self.match("SYM", ";"):
            self.consume()
        elif self.match("SYM", "{"):
            self._extract_block_tokens()
        return {
            "name": name,
            "is_pub": is_pub,
            "is_doc_hidden": is_doc_hidden,
            "mod_path": mod_path,
            "line": name_tok.line,
        }

    def _parse_type_alias(
        self,
        is_pub: bool,
        attrs: List[str],
        mod_path: tuple[str, ...] = (),
        is_doc_hidden: bool = False,
    ) -> Optional[Dict[str, Any]]:
        self.expect("IDENT", "type")
        if not self.match("IDENT"):
            return None
        name_tok = self.consume()
        name = name_tok.val
        while self.pos < self.n:
            tok = self.consume()
            if not tok or (tok.kind == "SYM" and tok.val == ";"):
                break
        return {
            "name": name,
            "is_pub": is_pub,
            "is_doc_hidden": is_doc_hidden,
            "mod_path": mod_path,
            "line": name_tok.line,
        }

    def _parse_use_tree_tokens(
        self,
        toks: List[RustToken],
        idx: int,
        prefix: List[str],
    ) -> tuple[List[Dict[str, Any]], int]:
        entries: List[Dict[str, Any]] = []
        cur: List[str] = []
        n_toks = len(toks)

        def _flush_cur(alias_name: Optional[str] = None) -> None:
            if not cur and not alias_name:
                return
            segs = list(prefix)
            if cur == ["self"]:
                pass
            else:
                segs.extend(cur)
            if segs:
                entries.append({"segments": segs, "alias": alias_name, "is_wildcard": False})

        while idx < n_toks:
            tok = toks[idx]
            if tok.kind == "SYM" and tok.val == "{":
                sub_prefix = prefix + cur
                sub_entries, idx = self._parse_use_tree_tokens(toks, idx + 1, sub_prefix)
                entries.extend(sub_entries)
                cur = []
                continue
            if tok.kind == "SYM" and tok.val == "}":
                _flush_cur()
                cur = []
                idx += 1
                break
            if tok.kind == "SYM" and tok.val == ",":
                _flush_cur()
                cur = []
                idx += 1
                continue
            if tok.kind == "SYM" and tok.val == "*":
                entries.append({"segments": prefix + cur, "alias": None, "is_wildcard": True})
                cur = []
                idx += 1
                continue
            if tok.kind == "IDENT" and tok.val == "as":
                alias_name: Optional[str] = None
                if idx + 1 < n_toks and toks[idx + 1].kind == "IDENT":
                    alias_name = toks[idx + 1].val
                    idx += 2
                else:
                    idx += 1
                _flush_cur(alias_name=alias_name)
                cur = []
                continue
            if tok.kind == "SYM" and tok.val == "::":
                idx += 1
                continue
            if tok.kind == "IDENT":
                cur.append(tok.val)
                idx += 1
                continue
            idx += 1

        _flush_cur()
        return entries, idx

    def _parse_use(
        self,
        is_pub: bool,
        attrs: Optional[List[str]] = None,
        mod_path: tuple[str, ...] = (),
        is_doc_hidden: bool = False,
    ) -> Dict[str, Any]:
        use_tok = self.expect("IDENT", "use")
        stmt_tokens: list[RustToken] = []
        brace_depth = 0
        while self.pos < self.n:
            tok = self.consume()
            if not tok:
                break
            if tok.kind == "SYM" and tok.val == "{" :
                brace_depth += 1
                stmt_tokens.append(tok)
                continue
            if tok.kind == "SYM" and tok.val == "}":
                brace_depth = max(0, brace_depth - 1)
                stmt_tokens.append(tok)
                continue
            if tok.kind == "SYM" and tok.val == ";" and brace_depth == 0:
                break
            stmt_tokens.append(tok)

        entries, _ = self._parse_use_tree_tokens(stmt_tokens, 0, [])
        is_wildcard = any(e["is_wildcard"] for e in entries)
        group_items: list[str] = []
        if len(entries) > 1 or any(t.kind == "SYM" and t.val == "{" for t in stmt_tokens):
            group_items = [e["alias"] or e["segments"][-1] for e in entries if e["segments"]]

        raw_parts: list[str] = []
        depth = 0
        for st in stmt_tokens:
            if st.kind == "SYM" and st.val == "{":
                depth += 1
                continue
            if st.kind == "SYM" and st.val == "}":
                depth = max(0, depth - 1)
                continue
            if depth == 0:
                raw_parts.append(st.val)
        raw_path = "".join(raw_parts)

        return {
            "is_pub": is_pub,
            "is_doc_hidden": is_doc_hidden or _has_doc_hidden(attrs or []),
            "mod_path": mod_path,
            "raw_path": raw_path,
            "entries": entries,
            "group_items": group_items,
            "is_wildcard": is_wildcard,
            "line": use_tok.line,
        }

    def _parse_struct(self, is_pub: bool, attrs: List[str]) -> Optional[Dict[str, Any]]:
        self.expect("IDENT", "struct")
        if not self.match("IDENT"):
            return None
        name_tok = self.consume()
        name = name_tok.val
        if self.match("SYM", "<"):
            self._consume_generics()

        fields: dict[str, str] = {}
        if self.match("SYM", ";"):
            self.consume()
            return {"name": name, "is_pub": is_pub, "fields": fields, "line": name_tok.line}
        if self.match("SYM", "("):
            while self.pos < self.n and not self.match("SYM", ")"):
                self.consume()
            if self.match("SYM", ")"):
                self.consume()
            if self.match("SYM", ";"):
                self.consume()
            return {"name": name, "is_pub": is_pub, "fields": fields, "line": name_tok.line}

        if self.match("SYM", "{"):
            self.consume()
            while self.pos < self.n and not self.match("SYM", "}"):
                if self.match("IDENT", "pub"):
                    self.consume()
                    if self.match("SYM", "("):
                        self.consume()
                        while self.pos < self.n and not self.match("SYM", ")"):
                            self.consume()
                        if self.match("SYM", ")"):
                            self.consume()
                if self.match("IDENT"):
                    f_name = self.consume().val
                    if self.match("SYM", ":"):
                        self.consume()
                        f_type = self._parse_type()
                        fields[f_name] = f_type
                else:
                    self.consume()
            if self.match("SYM", "}"):
                self.consume()

        return {"name": name, "is_pub": is_pub, "fields": fields, "line": name_tok.line}

    def _parse_trait(self, is_pub: bool, attrs: List[str]) -> Optional[Dict[str, Any]]:
        self.expect("IDENT", "trait")
        if not self.match("IDENT"):
            return None
        name_tok = self.consume()
        name = name_tok.val
        if self.match("SYM", "<"):
            self._consume_generics()

        methods: list[dict[str, Any]] = []
        if self.match("SYM", "{"):
            self.consume()
            while self.pos < self.n and not self.match("SYM", "}"):
                if self.match("IDENT", "fn"):
                    m = self._parse_fn(is_pub=True, attrs=[])
                    if m:
                        methods.append(m)
                else:
                    self.consume()
            if self.match("SYM", "}"):
                self.consume()

        return {"name": name, "is_pub": is_pub, "methods": methods, "line": name_tok.line}

    def _parse_impl(self, attrs: List[str]) -> Optional[Dict[str, Any]]:
        impl_tok = self.expect("IDENT", "impl")
        impl_gen_params: set[str] = set()
        impl_generics: dict[str, str] = {}
        if self.match("SYM", "<"):
            gen_str = self._consume_generics()
            impl_gen_params, impl_generics = _parse_generic_type_params(gen_str)

        tokens_before_for: list[RustToken] = []
        tokens_after_for: list[RustToken] = []
        has_for = False

        while self.pos < self.n and not self.match("SYM", "{"):
            tok = self.consume()
            if tok.kind == "IDENT" and tok.val == "for":
                has_for = True
                continue
            if has_for:
                tokens_after_for.append(tok)
            else:
                tokens_before_for.append(tok)

        trait_name: Optional[str] = None
        struct_name = ""

        if has_for:
            trait_name = "".join(t.val for t in tokens_before_for).split("<")[0].strip()
            struct_str = "".join(t.val for t in tokens_after_for)
            struct_name = struct_str.split("where")[0].split("<")[0].strip()
        else:
            struct_str = "".join(t.val for t in tokens_before_for)
            struct_name = struct_str.split("where")[0].split("<")[0].strip()

        methods: list[dict[str, Any]] = []
        if self.match("SYM", "{"):
            self.consume()
            m_attrs: list[str] = []
            m_pub = False
            while self.pos < self.n and not self.match("SYM", "}"):
                mtok = self.peek()
                if mtok.kind == "ATTR":
                    m_attrs.append(self.consume().val)
                    continue
                if mtok.kind == "IDENT" and mtok.val == "pub":
                    m_pub = True
                    self.consume()
                    continue
                if mtok.kind == "IDENT" and mtok.val == "fn":
                    m = self._parse_fn(is_pub=m_pub, attrs=m_attrs, container=struct_name, trait_name=trait_name)
                    if m:
                        methods.append(m)
                    m_attrs = []
                    m_pub = False
                    continue
                self.consume()
                m_attrs = []
                m_pub = False
            if self.match("SYM", "}"):
                self.consume()

        is_conditional = any("cfg" in a for a in attrs)
        cfg_attrs = [a for a in attrs if "cfg" in a]

        return {
            "struct_name": struct_name,
            "trait_name": trait_name,
            "generic_params": impl_gen_params,
            "generic_bounds": impl_generics,
            "methods": methods,
            "is_conditional": is_conditional,
            "cfg_attrs": cfg_attrs,
            "line": impl_tok.line,
        }

    def _parse_fn(
        self,
        is_pub: bool,
        attrs: List[str],
        container: Optional[str] = None,
        trait_name: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        fn_tok = self.expect("IDENT", "fn")
        if not self.match("IDENT"):
            return None
        name_tok = self.consume()
        fn_name = name_tok.val

        fn_generics: dict[str, str] = {}
        if self.match("SYM", "<"):
            gen_str = self._consume_generics()
            parts = gen_str.strip("<>").split(",")
            for p in parts:
                if ":" in p:
                    g_param, g_bound = p.split(":", 1)
                    fn_generics[g_param.strip()] = g_bound.strip()

        receiver: Optional[str] = None
        params: dict[str, str] = {}
        if self.match("SYM", "("):
            self.consume()
            while self.pos < self.n and not self.match("SYM", ")"):
                tok = self.peek()
                if tok.kind == "IDENT" and tok.val == "self":
                    receiver = "self"
                    self.consume()
                elif tok.kind == "SYM" and tok.val == "&":
                    self.consume()
                    # Skip lifetime if present: &'a self
                    if self.peek() and self.peek().kind == "LIFETIME":
                        self.consume()
                    if self.match("IDENT", "mut"):
                        self.consume()
                        if self.match("IDENT", "self"):
                            receiver = "&mut self"
                            self.consume()
                    elif self.match("IDENT", "self"):
                        receiver = "&self"
                        self.consume()
                elif tok.kind == "IDENT":
                    p_name = self.consume().val
                    if self.match("SYM", ":"):
                        self.consume()
                        p_type = self._parse_type()
                        params[p_name] = p_type
                else:
                    self.consume()
            if self.match("SYM", ")"):
                self.consume()

        ret_type: Optional[str] = None
        if self.match("SYM", "->"):
            self.consume()
            ret_type = self._parse_type()

        body_tokens: list[RustToken] = []
        if self.match("SYM", ";"):
            self.consume()
        elif self.match("SYM", "{"):
            body_tokens = self._extract_block_tokens()

        is_test = any("test" in a for a in attrs) or fn_name.startswith("test_")
        is_conditional = any("cfg" in a for a in attrs)
        cfg_attrs = [a for a in attrs if "cfg" in a]

        return {
            "name": fn_name,
            "is_pub": is_pub,
            "is_test": is_test,
            "is_conditional": is_conditional,
            "cfg_attrs": cfg_attrs,
            "receiver": receiver,
            "params": params,
            "generics": fn_generics,
            "ret_type": ret_type,
            "container": container,
            "trait_name": trait_name,
            "body_tokens": body_tokens,
            "line": name_tok.line,
        }

    def _parse_type(self) -> str:
        parts: list[str] = []
        depth = 0
        while self.pos < self.n:
            tok = self.peek()
            if not tok:
                break
            if depth == 0 and tok.val in (",", ";", "{", "}", ")", "where"):
                break
            if tok.val in ("<", "(", "["):
                depth += 1
            elif tok.val in (">", ")", "]"):
                depth -= 1
            consumed = self.consume()
            if parts and (parts[-1].isalnum() or parts[-1].startswith("'")) and consumed.val.isalnum():
                parts.append(" ")
            parts.append(consumed.val)
        return "".join(parts)

    def _consume_generics(self) -> str:
        parts: list[str] = []
        depth = 0
        while self.pos < self.n:
            tok = self.peek()
            if not tok:
                break
            if tok.val == "<":
                depth += 1
            elif tok.val == ">":
                depth -= 1
                parts.append(self.consume().val)
                if depth == 0:
                    break
                continue
            parts.append(self.consume().val)
        return "".join(parts)

    def _extract_block_tokens(self) -> List[RustToken]:
        self.expect("SYM", "{")
        depth = 1
        tokens: list[RustToken] = []
        while self.pos < self.n and depth > 0:
            tok = self.consume()
            if tok.kind == "SYM" and tok.val == "{":
                depth += 1
            elif tok.kind == "SYM" and tok.val == "}":
                depth -= 1
                if depth == 0:
                    break
            tokens.append(tok)
        return tokens


def resolve_receiver_type(
    tokens_before_dot: List[RustToken],
    struct_fields: Dict[str, Dict[str, str]],
    local_vars: Dict[str, str],
    container: Optional[str],
    known_types: Set[str],
) -> tuple[Optional[str], str]:
    """Resolves receiver static type from token sequence preceding '.' in method call."""
    if not tokens_before_dot:
        return None, ""

    last = tokens_before_dot[-1]

    # Case 1: Simple identifier receiver (e.g. self, service, field)
    if last.kind == "IDENT":
        if last.val == "self":
            return container, "self"

        # Check for self.<field>
        if len(tokens_before_dot) >= 3 and tokens_before_dot[-3].val == "self" and tokens_before_dot[-2].val == ".":
            field_name = last.val
            f_type = struct_fields.get(container or "", {}).get(field_name)
            return f_type, f"self.{field_name}"

        # Local variable or function parameter
        if last.val in local_vars:
            return local_vars[last.val], last.val

        # Direct type reference (e.g. Type.method(...))
        if last.val in known_types or last.val in struct_fields:
            return last.val, last.val

        return None, last.val

    # Case 2: Chained call or constructor expression: Type::new(...).method(...)
    if last.kind == "SYM" and last.val == ")":
        depth = 1
        idx = len(tokens_before_dot) - 2
        while idx >= 0 and depth > 0:
            if tokens_before_dot[idx].val == ")":
                depth += 1
            elif tokens_before_dot[idx].val == "(":
                depth -= 1
            idx -= 1

        if idx >= 0 and tokens_before_dot[idx].kind == "IDENT":
            fn_called = tokens_before_dot[idx].val
            if idx >= 2 and tokens_before_dot[idx - 1].val == "::" and tokens_before_dot[idx - 2].kind == "IDENT":
                type_name = tokens_before_dot[idx - 2].val
                return type_name, f"{type_name}::{fn_called}(...)"

    return None, ""


class RustSemanticAdapter(LanguageSemanticAdapter):
    """Adapter for Rust AST analysis and semantic impact discovery."""

    @property
    def language(self) -> str:
        return "rust"

    @property
    def file_extensions(self) -> tuple[str, ...]:
        return (".rs",)

    _EXTERNAL_STD_CRATES = frozenset({"core", "std", "alloc", "proc_macro", "test"})

    @staticmethod
    def _file_module_path(root: Path, file_path: Path) -> tuple[str, ...]:
        """Compute crate-relative module path tuple for a Rust source file."""
        try:
            parts = file_path.relative_to(root).parts
        except ValueError:
            return (file_path.stem,)
        if parts and parts[0] == "src":
            parts = parts[1:]
        if not parts:
            return ()
        stem = Path(parts[-1]).stem
        dirs = parts[:-1]
        if stem in ("lib", "main", "mod"):
            return tuple(dirs)
        return tuple(dirs) + (stem,)

    @staticmethod
    def _parse_file_cached(file_path: Path, cache: dict[Path, dict[str, Any]]) -> dict[str, Any]:
        """Parse a Rust source file once per invocation, returning cached AST dict."""
        cached = cache.get(file_path)
        if cached is not None:
            return cached
        text = file_path.read_text(encoding="utf-8", errors="ignore")
        tree = RustASTParser(tokenize_rust(text)).parse_file()
        cache[file_path] = tree
        return tree

    @staticmethod
    def _collect_defined_symbols(tree: dict[str, Any]) -> tuple[set[str], set[str]]:
        """Collect all and publicly visible top/mod-level symbols actually defined in a file."""
        all_syms: set[str] = set()
        pub_syms: set[str] = set()

        for section in ("structs", "traits", "enums", "types"):
            for sym_name, sym_info in tree.get(section, {}).items():
                all_syms.add(sym_name)
                if sym_info.get("is_pub"):
                    pub_syms.add(sym_name)

        for fn_item in tree.get("functions", []):
            fn_name = fn_item.get("name", "")
            if fn_name:
                all_syms.add(fn_name)
                if fn_item.get("is_pub"):
                    pub_syms.add(fn_name)

        for m_def in tree.get("macro_defs", []):
            m_name = m_def.get("name", "")
            if m_name:
                all_syms.add(m_name)
                if m_def.get("is_pub"):
                    pub_syms.add(m_name)

        return all_syms, pub_syms

    @classmethod
    def _resolve_relative_use_segments(
        cls,
        scope_mod_path: tuple[str, ...],
        segments: list[str],
    ) -> Optional[list[str]]:
        """Resolve a Rust use segment list relative to scope_mod_path, rejecting std/core/alloc."""
        if not segments:
            return None
        first = segments[0]
        if first in cls._EXTERNAL_STD_CRATES:
            return None
        if first == "crate":
            return list(segments[1:])
        if first == "self":
            return list(scope_mod_path) + list(segments[1:])
        if first == "super":
            base = list(scope_mod_path)
            idx = 0
            while idx < len(segments) and segments[idx] == "super":
                if not base:
                    return None
                base.pop()
                idx += 1
            return base + list(segments[idx:])
        return list(scope_mod_path) + list(segments)

    @staticmethod
    def _find_module_file(root: Path, mod_path: tuple[str, ...]) -> Optional[Path]:
        """Locate the Rust source file corresponding to an internal module path."""
        src_base = root / "src" if (root / "src").is_dir() else root
        if not mod_path:
            for root_file in (root / "src" / "lib.rs", root / "src" / "main.rs", root / "lib.rs", root / "main.rs"):
                if root_file.is_file():
                    return root_file
            return None
        mod_rs = src_base.joinpath(*mod_path) / "mod.rs"
        if mod_rs.is_file():
            return mod_rs
        rs_file = src_base.joinpath(*mod_path[:-1]) / f"{mod_path[-1]}.rs"
        if rs_file.is_file():
            return rs_file
        return None

    def _trace_reexport_to_targets(
        self,
        root: Path,
        rf: Path,
        use_item: dict[str, Any],
        entry: dict[str, Any],
        target_index: list[tuple[Path, str, tuple[str, ...], set[str], set[str]]],
        trees_cache: dict[Path, dict[str, Any]],
        visited: frozenset[tuple[Path, str]],
    ) -> list[tuple[str, str, str]]:
        """Resolve a parsed `pub use` entry to matching `(target_rel, canonical_sym, exposed_name)` tuples."""
        rf_mod = self._file_module_path(root, rf)
        scope_mod = rf_mod + tuple(use_item.get("mod_path", ()))
        resolved = self._resolve_relative_use_segments(scope_mod, entry.get("segments", []))
        if not resolved:
            return []

        matches: list[tuple[str, str, str]] = []
        if entry.get("is_wildcard"):
            imp_mod = tuple(resolved)
            for _tf, tf_rel, tf_mod, _all_syms, pub_syms in target_index:
                if imp_mod == tf_mod:
                    for sym_name in sorted(pub_syms):
                        matches.append((tf_rel, sym_name, sym_name))
            return matches

        imp_mod = tuple(resolved[:-1])
        imp_sym = resolved[-1]
        exposed_name = entry.get("alias") or imp_sym

        # Direct module match against target files
        for _tf, tf_rel, tf_mod, all_syms, _pub_syms in target_index:
            if imp_mod == tf_mod and imp_sym in all_syms:
                matches.append((tf_rel, imp_sym, exposed_name))
        if matches or len(visited) >= 5:
            return matches

        # Transitive intermediate module re-export (e.g. `pub use engine::StorageEngine` via `engine/mod.rs`)
        prefix_of_target = any(
            len(imp_mod) < len(tf_mod) and tf_mod[: len(imp_mod)] == imp_mod
            for _tf, _tf_rel, tf_mod, _all, _pub in target_index
        )
        if not prefix_of_target:
            return matches

        inter_file = self._find_module_file(root, imp_mod)
        if not inter_file or inter_file == rf or (inter_file, imp_sym) in visited:
            return matches

        try:
            inter_tree = self._parse_file_cached(inter_file, trees_cache)
        except Exception:
            return matches

        next_visited = visited | {(inter_file, imp_sym)}
        for inter_u in inter_tree.get("uses", []):
            if not inter_u.get("is_pub"):
                continue
            for inter_entry in inter_u.get("entries", []):
                inter_segs = inter_entry.get("segments", [])
                if not inter_segs:
                    continue
                if inter_entry.get("is_wildcard"):
                    sub_matches = self._trace_reexport_to_targets(
                        root, inter_file, inter_u, inter_entry, target_index, trees_cache, next_visited
                    )
                    for tf_rel, canon_sym, _sub_exposed in sub_matches:
                        if canon_sym == imp_sym:
                            matches.append((tf_rel, canon_sym, exposed_name))
                else:
                    inter_exposed = inter_entry.get("alias") or inter_segs[-1]
                    if inter_exposed != imp_sym:
                        continue
                    sub_matches = self._trace_reexport_to_targets(
                        root, inter_file, inter_u, inter_entry, target_index, trees_cache, next_visited
                    )
                    for tf_rel, canon_sym, _sub_exposed in sub_matches:
                        matches.append((tf_rel, canon_sym, exposed_name))

        return matches

    def extract_definitions(
        self,
        abs_path: Path,
        rel_path: str,
        query_symbols: list[str],
    ) -> tuple[list[ImpactedEntity], list[str], set[str], dict[str, set[str]]]:
        entities: list[ImpactedEntity] = []
        candidate_targets: list[str] = [s for s in query_symbols if s]
        target_types: set[str] = set()
        class_to_methods: dict[str, set[str]] = {}

        try:
            text = abs_path.read_text(encoding="utf-8", errors="ignore")
            tokens = tokenize_rust(text)
            parser = RustASTParser(tokens)
            tree = parser.parse_file()

            for s_name in tree["structs"].keys():
                target_types.add(s_name)
            for t_name in tree["traits"].keys():
                target_types.add(t_name)
            for e_name in tree.get("enums", {}).keys():
                target_types.add(e_name)
            for ty_name in tree.get("types", {}).keys():
                target_types.add(ty_name)

            for imp in tree["impls"]:
                s_name = imp["struct_name"]
                t_name = imp["trait_name"]
                gen_params = imp.get("generic_params", set())
                m_names = {m["name"] for m in imp["methods"]}
                if s_name and s_name not in gen_params:
                    class_to_methods.setdefault(s_name, set()).update(m_names)
                    target_types.add(s_name)
                if t_name and t_name not in gen_params:
                    target_types.add(t_name)
                for m in imp["methods"]:
                    if not candidate_targets or m["name"] in candidate_targets:
                        if m["name"] not in candidate_targets:
                            candidate_targets.append(m["name"])

            for fn in tree["functions"]:
                if not candidate_targets or fn["name"] in candidate_targets:
                    if fn["name"] not in candidate_targets:
                        candidate_targets.append(fn["name"])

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
                for s_name in sorted(target_types):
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
                                reason=f"Target symbol defined in struct {s_name} in {rel_path}",
                                evidence=f"Definition in {rel_path}",
                                classification="target_definition",
                                direct_or_transitive="direct",
                                hop_distance=0,
                                resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                metadata={"container": s_name, "symbol": sym},
                            )
                        )
                # Qualified target definitions for traits
                for t_name in sorted(tree.get("traits", {}).keys()):
                    t_info = tree["traits"][t_name]
                    t_methods = {m["name"] for m in t_info.get("methods", [])}
                    if sym in t_methods:
                        entities.append(
                            ImpactedEntity(
                                id=f"symbol:{t_name}::{sym}@{rel_path}",
                                entity_type="symbol",
                                name=f"{t_name}::{sym}",
                                path=rel_path,
                                confidence=1.0,
                                tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                severity=ImpactSeverity.LOW.value,
                                reason=f"Target symbol defined in trait {t_name} in {rel_path}",
                                evidence=f"Trait method definition in {rel_path}",
                                classification="target_definition",
                                direct_or_transitive="direct",
                                hop_distance=0,
                                resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                metadata={"container": t_name, "symbol": sym},
                            )
                        )
        except Exception as e:
            logger.debug(f"Failed extracting Rust definitions from {rel_path}: {e}")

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
        trees_cache: dict[Path, dict[str, Any]] = {}

        ordered_target_files = sorted(target_files, key=lambda p: p.as_posix())
        target_index: list[tuple[Path, str, tuple[str, ...], set[str], set[str]]] = []
        for tf in ordered_target_files:
            try:
                tf_rel = tf.relative_to(root).as_posix()
            except ValueError:
                tf_rel = tf.name
            tf_mod = self._file_module_path(root, tf)
            if tf.is_file():
                try:
                    tf_tree = self._parse_file_cached(tf, trees_cache)
                    all_syms, pub_syms = self._collect_defined_symbols(tf_tree)
                except Exception:
                    all_syms, pub_syms = set(target_types) | set(candidate_targets), set(target_types)
            else:
                all_syms = set(target_types) | set(candidate_targets)
                pub_syms = set(target_types)
            target_index.append((tf, tf_rel, tf_mod, all_syms, pub_syms))

        crate_root_files = {
            root / "src" / "lib.rs",
            root / "src" / "main.rs",
            root / "lib.rs",
            root / "main.rs",
        }
        reexport_candidates: list[Path] = [
            root / "src" / "lib.rs",
            root / "src" / "main.rs",
            root / "lib.rs",
            root / "main.rs",
        ]
        for tf in ordered_target_files:
            cur_dir = tf.parent
            while True:
                mod_file = cur_dir / "mod.rs"
                if mod_file.is_file() and mod_file not in reexport_candidates:
                    reexport_candidates.append(mod_file)
                if cur_dir == root or cur_dir == root / "src" or cur_dir.parent == cur_dir:
                    break
                cur_dir = cur_dir.parent

        target_file_set = set(ordered_target_files)
        best_exposures: dict[tuple[str, str, str], tuple[str, str, str, str, int, str, bool, Path]] = {}

        for rf in sorted(set(reexport_candidates), key=lambda p: p.as_posix()):
            if not rf.is_file():
                continue
            try:
                rf_rel = rf.relative_to(root).as_posix()
                tree = self._parse_file_cached(rf, trees_cache)

                for u in tree.get("uses", []):
                    if not u.get("is_pub"):
                        continue
                    is_doc_hidden = bool(u.get("is_doc_hidden", False))
                    for entry in u.get("entries", []):
                        matched = self._trace_reexport_to_targets(
                            root, rf, u, entry, target_index, trees_cache, visited=frozenset()
                        )
                        for tf_rel, canon_sym, exposed_name in matched:
                            edge_key = (rf_rel, tf_rel, canon_sym)
                            candidate = (
                                rf_rel, tf_rel, canon_sym, exposed_name, u.get("line", 1), "pub use", is_doc_hidden, rf
                            )
                            prev = best_exposures.get(edge_key)
                            if prev is None or (prev[6] and not is_doc_hidden):
                                best_exposures[edge_key] = candidate

                # Direct public definitions in crate root (lib.rs / main.rs) when that root file is the analyzed target
                if rf in crate_root_files and rf in target_file_set:
                    for section in ("structs", "traits", "enums", "types"):
                        for s_name in sorted(tree.get(section, {}).keys()):
                            s_info = tree[section][s_name]
                            if not s_info.get("is_pub"):
                                continue
                            if s_name in target_types or s_name.lower() in target_stems or s_name in candidate_targets:
                                edge_key = (rf_rel, rf_rel, s_name)
                                if edge_key in best_exposures:
                                    continue
                                best_exposures[edge_key] = (
                                    rf_rel,
                                    rf_rel,
                                    s_name,
                                    s_name,
                                    s_info.get("line", 1),
                                    "direct_def",
                                    bool(s_info.get("is_doc_hidden", False)),
                                    rf,
                                )
            except Exception as e:
                logger.debug(f"Failed parsing Rust package exposure in {rf}: {e}")

        resolved_exposures = sorted(best_exposures.values(), key=lambda item: (item[0], item[1], item[2]))

        by_file: dict[str, dict[str, Any]] = {}
        for rf_rel, tf_rel, canon_sym, exposed_name, line_no, kind, is_doc_hidden, rf_path in resolved_exposures:
            pkg_id = f"file:{rf_rel}"
            attrs: dict[str, Any] = {}
            if is_doc_hidden:
                attrs["is_doc_hidden"] = True
            if exposed_name != canon_sym:
                attrs["exposed_as"] = exposed_name

            ev_text = (
                f"{rf_rel} re-exports {canon_sym} in public API"
                if kind == "pub use"
                else f"Public API {rf_rel} directly defines and exposes {canon_sym}"
            )
            edges.append(
                UnifiedImpactEdge.create_package_exposure(
                    source=pkg_id,
                    target=f"symbol:{canon_sym}@{tf_rel}",
                    exposed_symbol=canon_sym,
                    confidence=1.0,
                    evidence=ev_text,
                    line_number=line_no,
                    attributes=attrs or None,
                )
            )
            rec = by_file.setdefault(
                rf_rel,
                {
                    "rf_path": rf_path,
                    "symbols": [],
                    "has_doc_hidden": False,
                    "all_doc_hidden": True,
                    "kinds": set(),
                },
            )
            rec["symbols"].append(canon_sym)
            rec["has_doc_hidden"] = rec["has_doc_hidden"] or is_doc_hidden
            rec["all_doc_hidden"] = rec["all_doc_hidden"] and is_doc_hidden
            rec["kinds"].add(kind)

        for rf_rel in sorted(by_file.keys()):
            rec = by_file[rf_rel]
            syms = rec["symbols"]
            syms_label = ", ".join(syms)
            rf_path = rec["rf_path"]
            meta: dict[str, Any] = {
                "exposed_symbol": syms[0],
                "exposed_symbols": syms,
            }
            if rec["has_doc_hidden"]:
                meta["is_doc_hidden"] = rec["all_doc_hidden"]
            entities.append(
                ImpactedEntity(
                    id=f"file:{rf_rel}",
                    entity_type="package_export",
                    name=rf_path.parent.name,
                    path=rf_rel,
                    confidence=1.0,
                    tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                    severity=ImpactSeverity.MEDIUM.value,
                    reason=f"Public API {rf_rel} exposes {syms_label}",
                    evidence=f"{rf_rel} exposes {syms_label}",
                    classification="package_exposure",
                    direct_or_transitive="direct",
                    hop_distance=1,
                    resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                    metadata=meta,
                )
            )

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

        for candidate_file in root.rglob("*.rs"):
            if scanned_count >= max_scan_budget:
                budget_exhausted = True
                break
            if any(p in candidate_file.parts for p in (".git", "target", "vendor", ".venv", "node_modules")):
                continue
            if candidate_file in processed_target_files:
                continue

            scanned_count += 1
            try:
                cf_text = candidate_file.read_text(encoding="utf-8", errors="ignore")
                matches_sym = any(s in cf_text for s in target_set) if target_set else False
                matches_type = any(t in cf_text for t in target_types) if target_types else False
                matches_stem = any(f"::{stem}" in cf_text or f"mod {stem}" in cf_text for stem in target_stems)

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

        # Step 1: Pre-index structs, traits, and impl relationships across candidate files and target file
        file_trees: dict[Path, dict[str, Any]] = {}
        struct_fields: dict[str, dict[str, str]] = {}
        trait_impls: dict[str, set[str]] = {}  # trait_name -> set(struct_names)
        trait_defs: dict[str, dict[str, Any]] = {}  # trait_name -> {"file": str, "line": int, "methods": set[str]}
        struct_defs: dict[str, dict[str, Any]] = {}  # struct_name -> {"file": str, "line": int}
        known_types: set[str] = set(target_types)

        files_to_preindex = set(candidate_files)
        if target_rel_file:
            tf = root / target_rel_file
            if tf.is_file():
                files_to_preindex.add(tf)

        for cf in sorted(files_to_preindex):
            try:
                cf_rel = cf.relative_to(root).as_posix()
                text = cf.read_text(encoding="utf-8", errors="ignore")
                tokens = tokenize_rust(text)
                tree = RustASTParser(tokens).parse_file()
                file_trees[cf] = tree

                for s_name, s_info in tree["structs"].items():
                    struct_fields[s_name] = s_info["fields"]
                    known_types.add(s_name)
                    struct_defs[s_name] = {"file": cf_rel, "line": s_info.get("line", 1)}

                for t_name, t_info in tree["traits"].items():
                    known_types.add(t_name)
                    trait_defs[t_name] = {
                        "file": cf_rel,
                        "line": t_info.get("line", 1),
                        "methods": {m["name"] for m in t_info.get("methods", [])},
                    }

                for imp in tree["impls"]:
                    s_name = imp["struct_name"]
                    t_name = imp["trait_name"]
                    if t_name:
                        trait_impls.setdefault(t_name, set()).add(s_name)
                    known_types.add(s_name)
            except Exception as e:
                logger.debug(f"Failed pre-indexing Rust candidate {cf}: {e}")

        # Requirement 5: Emit typed implementation edges connecting concrete struct impls to trait methods
        for cf in sorted(files_to_preindex):
            tree = file_trees.get(cf)
            if not tree:
                continue
            cf_rel = cf.relative_to(root).as_posix()
            for imp in tree["impls"]:
                s_name = imp["struct_name"]
                t_name = imp["trait_name"]
                if not t_name:
                    continue
                for m in imp["methods"]:
                    m_name = m["name"]
                    if not target_set or m_name in target_set:
                        trait_file = trait_defs.get(t_name, {}).get("file", target_rel_file)
                        impl_src = f"symbol:{s_name}::{m_name}@{cf_rel}"
                        trait_tgt = f"symbol:{t_name}::{m_name}@{trait_file}"
                        result.edges.append(
                            UnifiedImpactEdge(
                                source=impl_src,
                                target=trait_tgt,
                                relationship=EdgeRelationship.CONNECTS_TO.value,
                                confidence=1.0,
                                tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                severity=ImpactSeverity.LOW.value,
                                evidence=f"Concrete type '{s_name}' implements trait method <{s_name} as {t_name}>::{m_name}",
                                classification="trait_implementation",
                                hop_distance=1,
                                resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                attributes={
                                    "implementing_struct": s_name,
                                    "implemented_trait": t_name,
                                    "method_name": m_name,
                                    "line_number": m.get("line") or imp.get("line"),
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
                                reason=f"Trait implementation <{s_name} as {t_name}>::{m_name}",
                                evidence=f"Implemented in {cf_rel}",
                                classification="trait_implementation_target",
                                direct_or_transitive="direct",
                                hop_distance=1,
                                resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                metadata={"implementing_struct": s_name, "trait": t_name, "line": m.get("line")},
                            )
                        )

        # Step 2: Semantic call-site analysis per candidate file
        for cf in sorted(candidate_files):
            tree = file_trees.get(cf)
            if not tree:
                continue

            cf_rel = cf.relative_to(root).as_posix()
            is_test_file = "test" in cf_rel.lower()

            # Check macro definitions inside candidate files:
            for m_def in tree.get("macro_defs", []):
                m_body = m_def["body_tokens"]
                mentions_target = any(t.val in target_set for t in m_body)
                if mentions_target:
                    m_label = m_def["name"]
                    m_id = f"symbol:{m_label}@{cf_rel}"
                    if m_id not in seen_caller_ids:
                        seen_caller_ids.add(m_id)
                        result.heuristic_candidates.append(
                            f"{cf_rel}::{m_label} (heuristic: macro_definition, confidence=0.45)"
                        )
                        result.edges.append(
                            UnifiedImpactEdge(
                                source=m_id,
                                target=f"symbol:{sorted(target_set)[0]}@{target_rel_file}",
                                relationship=EdgeRelationship.CONNECTS_TO.value,
                                confidence=0.45,
                                tier=ConfidenceTier.INFERRED_CONTRACT.value,
                                severity=ImpactSeverity.LOW.value,
                                evidence=f"Macro definition '{m_label}!' expands to target symbol",
                                classification="macro_definition_candidate",
                                hop_distance=1,
                                resolution_evidence=ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                                attributes={"line_number": m_def["line"]},
                            )
                        )

            callable_items: list[tuple[dict[str, Any], Optional[str], Optional[str], dict[str, str]]] = []
            for imp in tree["impls"]:
                imp_cond = imp.get("is_conditional", False)
                imp_cfg = imp.get("cfg_attrs", [])
                for m in imp["methods"]:
                    m_generics = {**imp.get("generic_bounds", {}), **m.get("generics", {})}
                    m_cond = m.get("is_conditional", False) or imp_cond
                    m_cfg = list(set(m.get("cfg_attrs", []) + imp_cfg))
                    m["is_conditional"] = m_cond
                    m["cfg_attrs"] = m_cfg
                    callable_items.append((m, imp["struct_name"], imp["trait_name"], m_generics))
            for fn in tree["functions"]:
                callable_items.append((fn, None, None, fn.get("generics", {})))

            # Sort so non-tests run before tests for transitive test-intent resolution
            callable_items.sort(key=lambda x: 1 if (x[0].get("is_test", False) or is_test_file) else 0)

            for fn_item, container, trait_name, generics in callable_items:
                start_edge_idx = len(result.edges)
                start_ent_idx = len(result.entities)
                is_cond = fn_item.get("is_conditional", False)
                cfg_list = fn_item.get("cfg_attrs", [])

                fn_name = fn_item["name"]
                is_test = fn_item.get("is_test", False) or is_test_file
                caller_label = f"{container}::{fn_name}" if container else fn_name
                caller_id = f"symbol:{caller_label}@{cf_rel}"

                body = fn_item["body_tokens"]
                local_vars = dict(fn_item.get("params", {}))
                tokens_before_dot: list[RustToken] = []

                i = 0
                n = len(body)
                while i < n:
                    tok = body[i]

                    # Local variable binding: let [mut] name [: Type] = [expr];
                    if tok.kind == "IDENT" and tok.val == "let":
                        i += 1
                        if i < n and body[i].kind == "IDENT" and body[i].val == "mut":
                            i += 1
                        var_name = body[i].val if i < n and body[i].kind == "IDENT" else None
                        i += 1
                        var_type: Optional[str] = None
                        if i < n and body[i].kind == "SYM" and body[i].val == ":":
                            i += 1
                            type_parts: list[str] = []
                            while i < n and not (body[i].kind == "SYM" and body[i].val in ("=", ";")):
                                type_parts.append(body[i].val)
                                i += 1
                            var_type = "".join(type_parts)
                        if i < n and body[i].kind == "SYM" and body[i].val == "=":
                            i += 1
                            if i < n and body[i].kind == "IDENT":
                                ctor_type = body[i].val
                                if i + 1 < n and body[i + 1].kind == "SYM" and body[i + 1].val in ("::", "{"):
                                    var_type = var_type or ctor_type
                        if var_name and var_type:
                            local_vars[var_name] = var_type
                        tokens_before_dot = []
                        continue

                    # Fully qualified call: <Type as Trait>::method(...)
                    if tok.kind == "SYM" and tok.val == "<":
                        k = i + 1
                        as_pos = None
                        close_pos = None
                        while k < n and k < i + 30:
                            if body[k].kind == "IDENT" and body[k].val == "as":
                                as_pos = k
                            elif body[k].kind == "SYM" and body[k].val == ">":
                                close_pos = k
                                break
                            elif body[k].kind == "SYM" and body[k].val in (";", "{", "}"):
                                break
                            k += 1

                        if (
                            as_pos is not None
                            and close_pos is not None
                            and close_pos + 3 < n
                            and body[close_pos + 1].kind == "SYM"
                            and body[close_pos + 1].val == "::"
                            and body[close_pos + 2].kind == "IDENT"
                            and body[close_pos + 3].kind == "SYM"
                            and body[close_pos + 3].val == "("
                        ):
                            q_type_raw = "".join(t.val for t in body[i + 1 : as_pos])
                            q_trait_raw = "".join(t.val for t in body[as_pos + 1 : close_pos])
                            clean_type, _ = clean_rust_type(q_type_raw)
                            clean_trait, _ = clean_rust_type(q_trait_raw)
                            method_tok = body[close_pos + 2]
                            method_name = method_tok.val

                            if method_name in target_set:
                                is_target_type = clean_type in target_types or any(clean_type.endswith(f"::{tt}") for tt in target_types)
                                # A. Direct concrete invocation via qualified syntax
                                if is_target_type:
                                    if caller_id not in seen_caller_ids:
                                        seen_caller_ids.add(caller_id)
                                        concrete_target = f"symbol:{clean_type.split('::')[-1]}::{method_name}@{target_rel_file}"
                                        if is_test:
                                            result.tests_affected.append(f"{cf_rel}::{caller_label}")
                                            result.edges.append(
                                                UnifiedImpactEdge.create_test_coverage(
                                                    source=caller_id,
                                                    target=concrete_target,
                                                    test_intent=TestIntent.DIRECT_EXECUTION.value,
                                                    confidence=1.0,
                                                    evidence=f"Test invokes <{clean_type} as {clean_trait}>::{method_name}",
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
                                                    evidence=f"Fully qualified direct invocation <{clean_type} as {clean_trait}>::{method_name}",
                                                    line_number=method_tok.line,
                                                    attributes={"container_class": clean_type.split("::")[-1]},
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
                                                reason=f"Direct invocation via qualified syntax <{clean_type} as {clean_trait}>::{method_name}",
                                                evidence=f"Exact AST symbol binding for {clean_type}",
                                                classification="unit_test" if is_test else "caller_function",
                                                direct_or_transitive="direct",
                                                hop_distance=1,
                                                resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                                metadata={"target_symbol": method_name, "receiver_type": clean_type, "trait": clean_trait, "line": method_tok.line},
                                            )
                                        )

                                # B. Generic bounded qualified call
                                elif clean_type in generics and (
                                    clean_trait in target_types
                                    or (clean_trait in trait_impls and any(tt in trait_impls[clean_trait] for tt in target_types))
                                ):
                                    if caller_id not in seen_caller_ids:
                                        seen_caller_ids.add(caller_id)
                                        trait_container = clean_trait.split("::")[-1]
                                        trait_file = trait_defs.get(trait_container, {}).get("file", target_rel_file)
                                        result.entities.append(
                                            ImpactedEntity(
                                                id=caller_id,
                                                entity_type="symbol",
                                                name=caller_label,
                                                path=cf_rel,
                                                confidence=0.85,
                                                tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                                severity=ImpactSeverity.MEDIUM.value,
                                                reason=f"Generic qualified dispatch <{clean_type} as {clean_trait}>::{method_name}",
                                                evidence=f"Generic parameter {clean_type}: {clean_trait}",
                                                classification="indirect_dispatch",
                                                direct_or_transitive="direct",
                                                hop_distance=1,
                                                resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                                metadata={"target_symbol": method_name, "generic_bound": clean_trait, "line": method_tok.line},
                                            )
                                        )
                                        trait_container = clean_trait.split("::")[-1]
                                        trait_file = trait_defs.get(trait_container, {}).get("file", target_rel_file)
                                        implementors = sorted(list(trait_impls.get(trait_container, set())))
                                        implementor_files = [
                                            struct_defs[s]["file"] for s in implementors if s in struct_defs
                                        ]
                                        result.edges.append(
                                            UnifiedImpactEdge.create_indirect_dispatch(
                                                source=caller_id,
                                                target=f"symbol:{trait_container}::{method_name}@{trait_file}",
                                                confidence=0.85,
                                                evidence=f"Polymorphic generic dispatch via <{clean_type} as {clean_trait}>::{method_name}",
                                                container_class=trait_container,
                                                line_number=method_tok.line,
                                                binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                                                attributes={
                                                    "container_class": trait_container,
                                                    "trait": trait_container,
                                                    "implemented_by": implementors,
                                                    "implemented_by_files": implementor_files,
                                                    "line_number": method_tok.line,
                                                },
                                            )
                                        )

                                # C. Unrelated type negative control
                                elif clean_type in known_types or clean_type in struct_fields:
                                    logger.debug(
                                        f"Rejected qualified negative-control call {caller_label} on unrelated type '{clean_type}'"
                                    )

                            tokens_before_dot = []
                            i = close_pos + 4
                            continue

                    # Static or associated call: Type::method(...) or Type::method::<...>(...) or Type::method::<...>
                    is_static_call = False
                    turbo_end = i + 4
                    if (
                        tok.kind == "IDENT"
                        and i + 2 < n
                        and body[i + 1].kind == "SYM"
                        and body[i + 1].val == "::"
                        and body[i + 2].kind == "IDENT"
                    ):
                        if i + 3 < n and body[i + 3].kind == "SYM" and body[i + 3].val == "(":
                            is_static_call = True
                            turbo_end = i + 4
                        elif (
                            i + 4 < n
                            and body[i + 3].kind == "SYM"
                            and body[i + 3].val == "::"
                            and body[i + 4].kind == "SYM"
                            and body[i + 4].val == "<"
                        ):
                            depth = 1
                            k = i + 5
                            while k < n and depth > 0:
                                if body[k].kind == "SYM" and body[k].val == "<":
                                    depth += 1
                                elif body[k].kind == "SYM" and body[k].val == ">":
                                    depth -= 1
                                k += 1
                            turbo_end = k
                            is_static_call = True

                    if is_static_call:
                        type_name = tok.val
                        method_tok = body[i + 2]
                        method_name = method_tok.val

                        if method_name in target_set:
                            clean_type, _ = clean_rust_type(type_name)
                            is_target_type = clean_type in target_types or any(clean_type.endswith(f"::{tt}") for tt in target_types)

                            # Direct call if type_name is target struct
                            if is_target_type:
                                if caller_id not in seen_caller_ids:
                                    seen_caller_ids.add(caller_id)
                                    concrete_target = f"symbol:{clean_type.split('::')[-1]}::{method_name}@{target_rel_file}"
                                    if is_test:
                                        result.tests_affected.append(f"{cf_rel}::{caller_label}")
                                        result.edges.append(
                                            UnifiedImpactEdge.create_test_coverage(
                                                source=caller_id,
                                                target=concrete_target,
                                                test_intent=TestIntent.DIRECT_EXECUTION.value,
                                                confidence=1.0,
                                                evidence=f"Test invokes associated function {clean_type}::{method_name}",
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
                                                evidence=f"Direct associated call {clean_type}::{method_name}",
                                                line_number=method_tok.line,
                                                attributes={"container_class": clean_type.split("::")[-1]},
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
                                            reason=f"Direct associated call to {clean_type}::{method_name}",
                                            evidence=f"Receiver resolved to {clean_type}",
                                            classification="unit_test" if is_test else "caller_function",
                                            direct_or_transitive="direct",
                                            hop_distance=1,
                                            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                            metadata={"target_symbol": method_name, "receiver_type": clean_type, "line": method_tok.line},
                                        )
                                    )

                            # Indirect dispatch if type_name is trait implemented by target
                            elif clean_type in trait_impls and any(tt in trait_impls[clean_type] for tt in target_types):
                                if caller_id not in seen_caller_ids:
                                    seen_caller_ids.add(caller_id)
                                    trait_container = clean_type.split("::")[-1]
                                    trait_file = trait_defs.get(trait_container, {}).get("file", target_rel_file)
                                    result.entities.append(
                                        ImpactedEntity(
                                            id=caller_id,
                                            entity_type="symbol",
                                            name=caller_label,
                                            path=cf_rel,
                                            confidence=0.85,
                                            tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                            severity=ImpactSeverity.MEDIUM.value,
                                            reason=f"Trait static dispatch via {clean_type}::{method_name}",
                                            evidence=f"Trait '{clean_type}' implemented by target",
                                            classification="indirect_dispatch",
                                            direct_or_transitive="direct",
                                            hop_distance=1,
                                            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                            metadata={"target_symbol": method_name, "trait": clean_type, "line": method_tok.line},
                                        )
                                    )
                                    trait_container = clean_type.split("::")[-1]
                                    trait_file = trait_defs.get(trait_container, {}).get("file", target_rel_file)
                                    implementors = sorted(list(trait_impls.get(trait_container, set())))
                                    implementor_files = [
                                        struct_defs[s]["file"] for s in implementors if s in struct_defs
                                    ]
                                    result.edges.append(
                                        UnifiedImpactEdge.create_indirect_dispatch(
                                            source=caller_id,
                                            target=f"symbol:{trait_container}::{method_name}@{trait_file}",
                                            confidence=0.85,
                                            evidence=f"Polymorphic static dispatch via trait {clean_type}::{method_name}",
                                            container_class=trait_container,
                                            line_number=method_tok.line,
                                            binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                                            attributes={
                                                "container_class": trait_container,
                                                "trait": trait_container,
                                                "implemented_by": implementors,
                                                "implemented_by_files": implementor_files,
                                                "line_number": method_tok.line,
                                            },
                                        )
                                    )

                            # Negative control if type_name is an unrelated known struct
                            elif clean_type in known_types or clean_type in struct_fields:
                                logger.debug(
                                    f"Rejected associated negative-control call {caller_label} on unrelated type '{clean_type}'"
                                )

                            tokens_before_dot = []
                            i = max(i + 4, turbo_end)
                            continue

                    # Method call: '.' followed by ident and '('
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

                        r_type, r_repr = resolve_receiver_type(
                            tokens_before_dot, struct_fields, local_vars, container, known_types
                        )

                        if method_name in target_set:
                            clean_type, is_trait_object = clean_rust_type(r_type or "")
                            is_target_type = clean_type in target_types or any(clean_type.endswith(f"::{tt}") for tt in target_types)

                            # 1. Inherent Direct Call
                            if is_target_type and not is_trait_object:
                                is_trait_forwarder = (
                                    trait_name is not None
                                    and (container in target_types or any(container.endswith(f"::{tt}") for tt in target_types))
                                    and fn_name == method_name
                                )
                                if not is_trait_forwarder:
                                    if caller_id not in seen_caller_ids:
                                        seen_caller_ids.add(caller_id)
                                        concrete_target = f"symbol:{clean_type.split('::')[-1]}::{method_name}@{target_rel_file}"
                                        if is_test:
                                            result.tests_affected.append(f"{cf_rel}::{caller_label}")
                                        else:
                                            result.direct_callers.append(f"{cf_rel}::{caller_label}")

                                        result.entities.append(
                                            ImpactedEntity(
                                                id=caller_id,
                                                entity_type="symbol",
                                                name=caller_label,
                                                path=cf_rel,
                                                confidence=1.0,
                                                tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                                severity=ImpactSeverity.MEDIUM.value if is_test else ImpactSeverity.HIGH.value,
                                                reason=f"Direct inherent call to {clean_type}::{method_name}",
                                                evidence=f"Receiver '{r_repr}' resolved to {clean_type}",
                                                classification="unit_test" if is_test else "caller_function",
                                                direct_or_transitive="transitive" if is_test else "direct",
                                                hop_distance=1,
                                                resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                                metadata={"target_symbol": method_name, "line": method_tok.line},
                                            )
                                        )
                                        if is_test:
                                            result.edges.append(
                                                UnifiedImpactEdge.create_test_coverage(
                                                    source=caller_id,
                                                    target=concrete_target,
                                                    test_intent=TestIntent.DIRECT_EXECUTION.value,
                                                    confidence=1.0,
                                                    evidence=f"Integration test directly exercises {clean_type}::{method_name}",
                                                    line_number=method_tok.line,
                                                )
                                            )
                                        else:
                                            result.edges.append(
                                                UnifiedImpactEdge.create_direct_call(
                                                    source=caller_id,
                                                    target=concrete_target,
                                                    binding=BindingStrength.EXACT_AST_SYMBOL.value,
                                                    confidence=1.0,
                                                    evidence=f"Direct method invocation on {clean_type} instance",
                                                    line_number=method_tok.line,
                                                    attributes={"container_class": clean_type.split("::")[-1]},
                                                )
                                            )

                            # 2. Dynamic Trait Object Polymorphic Dispatch
                            elif is_trait_object and (
                                clean_type in target_types
                                or (clean_type in trait_impls and any(tt in trait_impls[clean_type] for tt in target_types))
                            ):
                                trait_target = clean_type
                                if caller_id not in seen_caller_ids:
                                    seen_caller_ids.add(caller_id)
                                    trait_container = trait_target.split("::")[-1]
                                    trait_file = trait_defs.get(trait_container, {}).get("file", target_rel_file)
                                    implementors = sorted(list(trait_impls.get(trait_container, set())))
                                    implementor_files = [
                                        struct_defs[s]["file"] for s in implementors if s in struct_defs
                                    ]
                                    result.entities.append(
                                        ImpactedEntity(
                                            id=caller_id,
                                            entity_type="symbol",
                                            name=caller_label,
                                            path=cf_rel,
                                            confidence=0.90,
                                            tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                            severity=ImpactSeverity.MEDIUM.value,
                                            reason=f"Polymorphic dispatch through trait object '{trait_target}'",
                                            evidence=f"Trait '{trait_target}' implemented by target",
                                            classification="indirect_dispatch",
                                            direct_or_transitive="direct",
                                            hop_distance=1,
                                            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                            metadata={"target_symbol": method_name, "trait": trait_target, "line": method_tok.line},
                                        )
                                    )
                                    result.edges.append(
                                        UnifiedImpactEdge.create_indirect_dispatch(
                                            source=caller_id,
                                            target=f"symbol:{trait_container}::{method_name}@{trait_file}",
                                            confidence=0.90,
                                            evidence=f"Polymorphic dispatch via &dyn / Box<dyn {trait_target}>",
                                            container_class=trait_container,
                                            line_number=method_tok.line,
                                            binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                                            attributes={
                                                "container_class": trait_container,
                                                "trait": trait_container,
                                                "implemented_by": implementors,
                                                "implemented_by_files": implementor_files,
                                                "line_number": method_tok.line,
                                            },
                                        )
                                    )

                            # 3. Generic Trait Bound Dispatch
                            elif clean_type in generics and (
                                generics[clean_type] in target_types
                                or any(generics[clean_type].endswith(f"::{tt}") for tt in target_types)
                                or (generics[clean_type] in trait_impls and any(tt in trait_impls[generics[clean_type]] for tt in target_types))
                            ):
                                bound_trait = generics[clean_type]
                                if caller_id not in seen_caller_ids:
                                    seen_caller_ids.add(caller_id)
                                    trait_container = bound_trait.split("::")[-1]
                                    trait_file = trait_defs.get(trait_container, {}).get("file", target_rel_file)
                                    implementors = sorted(list(trait_impls.get(trait_container, set())))
                                    implementor_files = [
                                        struct_defs[s]["file"] for s in implementors if s in struct_defs
                                    ]
                                    result.entities.append(
                                        ImpactedEntity(
                                            id=caller_id,
                                            entity_type="symbol",
                                            name=caller_label,
                                            path=cf_rel,
                                            confidence=0.85,
                                            tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                            severity=ImpactSeverity.MEDIUM.value,
                                            reason=f"Generic dispatch constrained by trait bound '{bound_trait}'",
                                            evidence=f"Generic parameter {clean_type}: {bound_trait}",
                                            classification="indirect_dispatch",
                                            direct_or_transitive="direct",
                                            hop_distance=1,
                                            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                            metadata={"target_symbol": method_name, "generic_bound": bound_trait, "line": method_tok.line},
                                        )
                                    )
                                    result.edges.append(
                                        UnifiedImpactEdge.create_indirect_dispatch(
                                            source=caller_id,
                                            target=f"symbol:{trait_container}::{method_name}@{trait_file}",
                                            confidence=0.85,
                                            evidence=f"Polymorphic generic dispatch via <{clean_type}: {bound_trait}>",
                                            container_class=trait_container,
                                            line_number=method_tok.line,
                                            binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                                            attributes={
                                                "container_class": trait_container,
                                                "trait": trait_container,
                                                "implemented_by": implementors,
                                                "implemented_by_files": implementor_files,
                                                "line_number": method_tok.line,
                                            },
                                        )
                                    )

                            # 4. Same-Name Unrelated Method (Negative Control Rejection)
                            elif clean_type and not is_target_type and not is_trait_object:
                                # Rejection: caller uses an unrelated type; zero edge or caller emitted
                                logger.debug(
                                    f"Rejected negative-control call {caller_label} on unrelated type '{clean_type}'"
                                )

                            # 5. Unresolved Receiver Candidate
                            else:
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
                                        attributes={
                                            "binding_strength": BindingStrength.UNBOUND.value,
                                            "line_number": method_tok.line,
                                        },
                                    )
                                )

                        elif is_test:
                            direct_caller_symbols = {c.split("::")[-1] for c in result.direct_callers}
                            instantiates_target = any(
                                clean_rust_type(v)[0] in target_types for v in local_vars.values()
                            )
                            if method_name in direct_caller_symbols and instantiates_target:
                                if caller_id not in seen_caller_ids:
                                    seen_caller_ids.add(caller_id)
                                    result.tests_affected.append(f"{cf_rel}::{caller_label}")
                                    result.entities.append(
                                        ImpactedEntity(
                                            id=caller_id,
                                            entity_type="symbol",
                                            name=caller_label,
                                            path=cf_rel,
                                            confidence=1.0,
                                            tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                            severity=ImpactSeverity.MEDIUM.value,
                                            reason=f"Integration test exercises target through direct caller '{method_name}'",
                                            evidence=f"Test instantiates target and executes direct caller '{method_name}'",
                                            classification="unit_test",
                                            direct_or_transitive="transitive",
                                            hop_distance=2,
                                            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                            metadata={"target_symbol": sorted(target_set)[0], "line": method_tok.line},
                                        )
                                    )
                                    result.edges.append(
                                        UnifiedImpactEdge.create_test_coverage(
                                            source=caller_id,
                                            target=f"symbol:{sorted(target_set)[0]}@{target_rel_file}",
                                            test_intent=TestIntent.DIRECT_EXECUTION.value,
                                            confidence=1.0,
                                            evidence=f"Integration test exercises target through direct caller '{method_name}'",
                                            line_number=method_tok.line,
                                        )
                                    )

                        tokens_before_dot = []
                        i += 3
                        continue

                    # Macro invocation: macro_name ! (...)
                    if tok.kind == "IDENT" and i + 1 < n and body[i + 1].kind == "SYM" and body[i + 1].val == "!":
                        macro_name = tok.val
                        if macro_name in target_set:
                            if caller_id not in seen_caller_ids:
                                seen_caller_ids.add(caller_id)
                                result.heuristic_candidates.append(
                                    f"{cf_rel}::{caller_label} (heuristic: macro_candidate, confidence=0.45)"
                                )
                                result.edges.append(
                                    UnifiedImpactEdge(
                                        source=caller_id,
                                        target=f"symbol:{macro_name}@{target_rel_file}",
                                        relationship=EdgeRelationship.CONNECTS_TO.value,
                                        confidence=0.45,
                                        tier=ConfidenceTier.INFERRED_CONTRACT.value,
                                        severity=ImpactSeverity.LOW.value,
                                        evidence=f"Macro invocation '{macro_name}!' with unexpanded syntax",
                                        classification="macro_invocation_candidate",
                                        hop_distance=1,
                                        resolution_evidence=ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                                        attributes={"line_number": tok.line},
                                    )
                                )
                        tokens_before_dot = []
                        i += 2
                        continue

                    tokens_before_dot.append(tok)
                    i += 1

                if is_cond:
                    for e in result.edges[start_edge_idx:]:
                        e.confidence = 0.75
                        e.classification = "conditional_compilation_candidate"
                        e.tier = ConfidenceTier.CONFIRMED_TRANSITIVE.value
                        e.attributes["is_conditional"] = True
                        e.attributes["cfg_attributes"] = cfg_list
                    for ent in result.entities[start_ent_idx:]:
                        ent.confidence = 0.75
                        ent.classification = "conditional_compilation_candidate"
                        ent.metadata["is_conditional"] = True
                        ent.metadata["cfg_attributes"] = cfg_list

        return result
