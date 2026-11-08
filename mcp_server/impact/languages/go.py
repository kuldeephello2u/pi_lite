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


class GoASTParser:
    """Lightweight recursive-descent parser for Go source files."""

    def __init__(self, tokens: list[GoToken]):
        self.tokens = tokens
        self.pos = 0
        self.n = len(tokens)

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
                    result["package"] = self.consume().val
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
            result["type_aliases"][type_name] = "".join(target_parts)
            return

        # Struct: type Name struct { ... }
        if self.match("IDENT", "struct"):
            self.consume()
            fields: dict[str, str] = {}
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
                            # Embedded field (anonymous)
                            fields[f_name] = f_name
                    else:
                        self.consume()
            result["structs"][type_name] = {"fields": fields, "line": type_line}
            return

        # Interface: type Name interface { ... }
        if self.match("IDENT", "interface"):
            self.consume()
            methods: dict[str, str] = {}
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
                        # Parse signature: (params...) (returns...)
                        sig_parts: list[str] = []
                        while self.pos < self.n and not (
                            self.match("SYM", "}")
                            or self.match("SYM", ";")
                            or (self.peek() and self.peek().line > m_tok.line)
                        ):
                            sig_parts.append(self.consume().val)
                        methods[m_name] = "".join(sig_parts)
                    else:
                        self.consume()
            result["interfaces"][type_name] = {"methods": methods, "line": type_line}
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

        # Parameters
        params: dict[str, str] = {}
        if self.match("SYM", "("):
            self.consume()
            depth = 1
            param_tokens: list[GoToken] = []
            while self.pos < self.n and depth > 0:
                if self.match("SYM", "("):
                    depth += 1
                elif self.match("SYM", ")"):
                    depth -= 1
                if depth > 0:
                    param_tokens.append(self.consume())
                else:
                    self.consume()
            # Extract basic params
            for idx, ptok in enumerate(param_tokens):
                if ptok.kind == "IDENT" and idx + 1 < len(param_tokens):
                    next_tok = param_tokens[idx + 1]
                    if next_tok.kind in ("IDENT", "SYM") and next_tok.val not in (",", ")"):
                        params[ptok.val] = next_tok.val

        # Return types (skip until {)
        while self.pos < self.n and not self.match("SYM", "{"):
            self.consume()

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
        interface_methods: dict[str, dict[str, str]] = {}
        interface_defs: dict[str, dict[str, Any]] = {}  # iface_name -> {"file": str, "line": int}
        struct_defs: dict[str, dict[str, Any]] = {}  # struct_name -> {"file": str, "line": int}
        method_receivers: dict[str, dict[str, Any]] = {}  # method_name -> {"receiver_type": str, "is_pointer": bool}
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
                tokens = tokenize_go(text)
                tree = GoASTParser(tokens).parse_file()
                file_trees[cf] = tree

                for s_name, s_info in tree["structs"].items():
                    struct_fields[s_name] = s_info["fields"]
                    known_types.add(s_name)
                    struct_defs[s_name] = {"file": cf_rel, "line": s_info.get("line", 1)}

                for i_name, i_info in tree["interfaces"].items():
                    known_types.add(i_name)
                    interface_methods[i_name] = i_info["methods"]
                    interface_defs[i_name] = {"file": cf_rel, "line": i_info.get("line", 1)}

                for m in tree["methods"]:
                    m_name = m["name"]
                    rec = m["receiver"]
                    if rec:
                        method_receivers.setdefault(m_name, rec)
                        known_types.add(rec["clean_type"])
            except Exception as e:
                logger.debug(f"Failed pre-indexing Go candidate {cf}: {e}")

        # Step 1b: Resolve implicit interface satisfaction
        # In Go, type T or *T implements interface I if its method set contains all methods in I.
        for cf in sorted(files_to_preindex):
            tree = file_trees.get(cf)
            if not tree:
                continue
            cf_rel = cf.relative_to(root).as_posix()

            for m in tree["methods"]:
                m_name = m["name"]
                rec = m["receiver"]
                if not rec:
                    continue
                s_name = rec["clean_type"]
                is_pointer = rec["is_pointer"]
                full_rec_label = f"*{s_name}" if is_pointer else s_name

                # Check if this method fulfills an interface method
                for i_name, i_methods in interface_methods.items():
                    if m_name in i_methods:
                        if not target_set or m_name in target_set:
                            if s_name in target_types or i_name in target_types:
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
                                        evidence=f"Go type '{full_rec_label}' implicitly satisfies interface method '{i_name}.{m_name}'",
                                        classification="interface_implementation",
                                        hop_distance=1,
                                        resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                        attributes={
                                            "implementing_struct": s_name,
                                            "is_pointer_receiver": is_pointer,
                                            "implemented_interface": i_name,
                                            "method_name": m_name,
                                            "line_number": m.get("line"),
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
                                        reason=f"Implicit interface satisfaction: {full_rec_label} implements {i_name}",
                                        evidence=f"Method defined in {cf_rel}",
                                        classification="interface_implementation_target",
                                        direct_or_transitive="direct",
                                        hop_distance=1,
                                        resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                        metadata={"implementing_struct": s_name, "interface": i_name, "is_pointer": is_pointer},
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

                        if method_name in target_set:
                            clean_type, is_pointer = clean_go_type(r_type_raw or "")
                            is_target_type = clean_type in target_types

                            # 1. Concrete Direct Receiver Call
                            if is_target_type and clean_type not in interface_methods:
                                if caller_id not in seen_caller_ids:
                                    seen_caller_ids.add(caller_id)
                                    concrete_target = f"symbol:{clean_type}::{method_name}@{target_rel_file}"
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
                                if caller_id not in seen_caller_ids:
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
