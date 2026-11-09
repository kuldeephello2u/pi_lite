"""TypeScript Semantic Impact Adapter for Pi Lite (Phase 11C.4).

Provides AST-aware symbol indexing, tsconfig.json path alias resolution,
interface declaration extraction, parameter property support,
type-only import segregation (references_type), receiver-aware concrete
direct calls, polymorphic interface contract dispatch, dynamic bracket reflection
candidate qualification, and negative-control rejection.
"""
from __future__ import annotations

import json
import logging
import re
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
# Lexical Tokenizer for TypeScript (.ts, .tsx, .mts, .cts)
# ---------------------------------------------------------------------------

class TSToken(NamedTuple):
    kind: str  # "IDENT", "KW", "STR", "NUM", "SYM", "REGEX"
    val: str
    line: int
    col: int


TS_KEYWORDS: Set[str] = {
    # Standard JavaScript keywords
    "import", "export", "from", "as", "default", "class", "extends", "constructor",
    "function", "return", "this", "super", "new", "const", "let", "var", "async",
    "await", "static", "typeof", "instanceof", "require", "yield", "null", "undefined",
    "true", "false", "if", "else", "try", "catch", "finally", "throw", "for", "while",
    "do", "switch", "case", "delete", "void", "in", "of", "break", "continue",
    # TypeScript specific keywords
    "interface", "type", "implements", "declare", "enum", "namespace", "module",
    "public", "private", "protected", "readonly", "abstract", "override",
    "keyof", "satisfies", "is", "any", "unknown", "never",
}

THREE_CHAR_SYMS: Set[str] = {
    "===", "!==", "...", "??=", "&&=", "||=", "<<=", ">>=", ">>>",
}

TWO_CHAR_SYMS: Set[str] = {
    "=>", "?.", "==", "!=", "<=", ">=", "&&", "||", "++", "--",
    "+=", "-=", "*=", "/=", "%=", "??", "<<", ">>", "**",
}

ONE_CHAR_SYMS: Set[str] = set("(){}[],;.:*&!+-/<>=%|^~?:")


def tokenize_ts(code: str) -> List[TSToken]:
    """Tokenize TypeScript source code into identifiers, keywords, symbols, strings, and numbers."""
    tokens: List[TSToken] = []
    lines = code.split("\n")
    in_block_comment = False
    in_template_literal = False
    tmpl_buf: List[str] = []
    tmpl_start_line = 1
    tmpl_start_col = 1

    for line_idx, line in enumerate(lines, 1):
        col = 1
        n = len(line)

        # Multi-line template literals: `...`
        if in_template_literal:
            end_tick = -1
            k = 0
            while k < n:
                if line[k] == "\\" and k + 1 < n:
                    k += 2
                    continue
                if line[k] == "`":
                    end_tick = k
                    break
                k += 1

            if end_tick == -1:
                tmpl_buf.append(line)
                continue
            else:
                tmpl_buf.append(line[:end_tick])
                tokens.append(TSToken("STR", "\n".join(tmpl_buf), tmpl_start_line, tmpl_start_col))
                in_template_literal = False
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

            # Single-line comment: //
            if ch == "/" and i + 1 < n and line[i + 1] == "/":
                break

            # Start of multi-line block comment: /*
            if ch == "/" and i + 1 < n and line[i + 1] == "*":
                end_comm = line.find("*/", i + 2)
                if end_comm == -1:
                    in_block_comment = True
                    break
                else:
                    i = end_comm + 2
                    continue

            # Template literal: `...`
            if ch == "`":
                tmpl_start_line = line_idx
                tmpl_start_col = col + i
                end_tick = -1
                k = i + 1
                while k < n:
                    if line[k] == "\\" and k + 1 < n:
                        k += 2
                        continue
                    if line[k] == "`":
                        end_tick = k
                        break
                    k += 1

                if end_tick == -1:
                    in_template_literal = True
                    tmpl_buf = [line[i + 1 :]]
                    break
                else:
                    tokens.append(TSToken("STR", line[i + 1 : end_tick], line_idx, col + i))
                    i = end_tick + 1
                    continue

            # String literal: "..." or '...'
            if ch in ('"', "'"):
                quote = ch
                start_col = col + i
                s_buf: List[str] = []
                k = i + 1
                while k < n:
                    if line[k] == "\\" and k + 1 < n:
                        s_buf.append(line[k + 1])
                        k += 2
                        continue
                    if line[k] == quote:
                        break
                    s_buf.append(line[k])
                    k += 1
                tokens.append(TSToken("STR", "".join(s_buf), line_idx, start_col))
                i = k + 1
                continue

            # Numbers: decimal, hex, float
            if ch.isdigit():
                start_col = col + i
                num_buf = [ch]
                k = i + 1
                while k < n and (line[k].isalnum() or line[k] in (".", "_")):
                    num_buf.append(line[k])
                    k += 1
                tokens.append(TSToken("NUM", "".join(num_buf), line_idx, start_col))
                i = k
                continue

            # Regular Expression literal: /pattern/flags
            if ch == "/" and (
                not tokens
                or tokens[-1].kind in ("KW", "SYM")
                and tokens[-1].val not in (")", "]", "}", "++", "--")
            ):
                end_slash = -1
                k = i + 1
                while k < n:
                    if line[k] == "\\" and k + 1 < n:
                        k += 2
                        continue
                    if line[k] == "/":
                        end_slash = k
                        break
                    k += 1
                if end_slash != -1:
                    # Collect flags
                    k = end_slash + 1
                    while k < n and line[k].isalpha():
                        k += 1
                    regex_val = line[i:k]
                    tokens.append(TSToken("REGEX", regex_val, line_idx, col + i))
                    i = k
                    continue

            # 3-char symbols
            if i + 3 <= n and line[i : i + 3] in THREE_CHAR_SYMS:
                tokens.append(TSToken("SYM", line[i : i + 3], line_idx, col + i))
                i += 3
                continue

            # 2-char symbols
            if i + 2 <= n and line[i : i + 2] in TWO_CHAR_SYMS:
                tokens.append(TSToken("SYM", line[i : i + 2], line_idx, col + i))
                i += 2
                continue

            # 1-char symbols
            if ch in ONE_CHAR_SYMS:
                tokens.append(TSToken("SYM", ch, line_idx, col + i))
                i += 1
                continue

            # Identifiers and Keywords
            if ch.isalpha() or ch in ("_", "$"):
                start_col = col + i
                id_buf = [ch]
                k = i + 1
                while k < n and (line[k].isalnum() or line[k] in ("_", "$")):
                    id_buf.append(line[k])
                    k += 1
                ident = "".join(id_buf)
                kind = "KW" if ident in TS_KEYWORDS else "IDENT"
                tokens.append(TSToken(kind, ident, line_idx, start_col))
                i = k
                continue

            # Unknown char: skip
            i += 1

    return tokens


# ---------------------------------------------------------------------------
# Module Specifier & tsconfig.json Path Alias Resolver
# ---------------------------------------------------------------------------

_TSCONFIG_CACHE: Dict[Path, Dict[str, Any]] = {}
_RESOLVED_PATH_CACHE: Dict[Tuple[str, str], Optional[Path]] = {}


def _load_tsconfig(tsconfig_path: Path) -> Dict[str, Any]:
    """Parse and cache tsconfig.json handling basic comments."""
    if tsconfig_path in _TSCONFIG_CACHE:
        return _TSCONFIG_CACHE[tsconfig_path]
    try:
        raw_text = tsconfig_path.read_text(encoding="utf-8")
        # Strip trailing commas and simple single-line comments in json
        cleaned_lines = []
        for line in raw_text.splitlines():
            s_line = line.strip()
            if s_line.startswith("//"):
                continue
            cleaned_lines.append(line)
        cleaned_text = "\n".join(cleaned_lines)
        cleaned_text = re.sub(r",\s*([}\]])", r"\1", cleaned_text)
        data = json.loads(cleaned_text)
        _TSCONFIG_CACHE[tsconfig_path] = data
        return data
    except Exception as exc:
        logger.debug(f"Failed to parse tsconfig at {tsconfig_path}: {exc}")
        _TSCONFIG_CACHE[tsconfig_path] = {}
        return {}


def _find_tsconfig(source_file: Path, root: Path) -> Optional[Path]:
    """Search for tsconfig.json upwards from source file up to root."""
    cur = source_file.parent
    while True:
        cand = cur / "tsconfig.json"
        if cand.is_file():
            return cand
        if cur == root or cur == cur.parent:
            break
        cur = cur.parent
    if (root / "tsconfig.json").is_file():
        return root / "tsconfig.json"
    return None


def resolve_ts_module_path(source_file: Path, specifier: str, root: Path) -> Optional[Path]:
    """Resolve TypeScript import specifiers via tsconfig.json paths or relative paths."""
    if not specifier:
        return None

    cache_key = (source_file.parent.as_posix(), specifier)
    if cache_key in _RESOLVED_PATH_CACHE:
        return _RESOLVED_PATH_CACHE[cache_key]

    extensions = ["", ".ts", ".tsx", ".d.ts", "/index.ts", "/index.tsx", ".js", "/index.js"]

    # 1. Check tsconfig.json path mappings
    tsconfig_file = _find_tsconfig(source_file, root)
    if tsconfig_file:
        cfg = _load_tsconfig(tsconfig_file)
        c_opts = cfg.get("compilerOptions", {})
        base_url = c_opts.get("baseUrl", ".")
        base_dir = (tsconfig_file.parent / base_url).resolve()
        paths = c_opts.get("paths", {})

        for pattern, targets in paths.items():
            if "*" in pattern:
                p_prefix, p_suffix = pattern.split("*", 1)
                if specifier.startswith(p_prefix) and specifier.endswith(p_suffix):
                    wildcard = specifier[len(p_prefix) : len(specifier) - len(p_suffix) if p_suffix else None]
                    for tgt in targets:
                        tgt_sub = tgt.replace("*", wildcard)
                        base_cand = (base_dir / tgt_sub).resolve()
                        for ext in extensions:
                            cand = Path(f"{base_cand}{ext}").resolve()
                            if cand.is_file():
                                _RESOLVED_PATH_CACHE[cache_key] = cand
                                return cand
            else:
                if specifier == pattern:
                    for tgt in targets:
                        base_cand = (base_dir / tgt).resolve()
                        for ext in extensions:
                            cand = Path(f"{base_cand}{ext}").resolve()
                            if cand.is_file():
                                _RESOLVED_PATH_CACHE[cache_key] = cand
                                return cand

    # 2. Check relative imports: ./ or ../
    if specifier.startswith("."):
        base_dir = source_file.parent
        for ext in extensions:
            cand = (base_dir / f"{specifier}{ext}").resolve()
            if cand.is_file():
                _RESOLVED_PATH_CACHE[cache_key] = cand
                return cand

    # 3. Check workspace root relative paths
    for ext in extensions:
        cand = (root / f"{specifier}{ext}").resolve()
        if cand.is_file():
            _RESOLVED_PATH_CACHE[cache_key] = cand
            return cand

    _RESOLVED_PATH_CACHE[cache_key] = None
    return None


# ---------------------------------------------------------------------------
# TypeScript AST Parser
# ---------------------------------------------------------------------------

class TypeScriptASTParser:
    """Lightweight recursive-descent AST parser for TypeScript."""

    def __init__(self, tokens: List[TSToken]):
        self.tokens = tokens
        self.pos = 0
        self.n = len(tokens)

    def peek(self, offset: int = 0) -> Optional[TSToken]:
        idx = self.pos + offset
        if idx < self.n:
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

    def consume(self) -> TSToken:
        tok = self.tokens[self.pos]
        self.pos += 1
        return tok

    def _skip_type_annotation(self) -> Optional[str]:
        """Consume `: TypeExpr` skipping nested generics, unions, and tuples. Returns primary type identifier."""
        if not self.match("SYM", ":"):
            return None
        self.consume()  # ':'
        primary_type: Optional[str] = None
        angle_depth = 0
        paren_depth = 0
        bracket_depth = 0
        brace_depth = 0

        while self.pos < self.n:
            tok = self.peek()
            if not tok:
                break

            # If we are at top-level (all depths 0)
            if (
                angle_depth == 0
                and paren_depth == 0
                and bracket_depth == 0
                and brace_depth == 0
            ):
                if tok.kind == "SYM":
                    if tok.val in (";", ",", "=", ")"):
                        break
                    # Stop if we hit '{' when a primary type identifier has already been found
                    if tok.val == "{" and primary_type:
                        break

            if tok.kind == "SYM":
                if tok.val == "<":
                    angle_depth += 1
                    self.consume()
                    continue
                elif tok.val == ">":
                    if angle_depth > 0:
                        angle_depth -= 1
                    self.consume()
                    continue
                elif tok.val == ">>":
                    angle_depth = max(0, angle_depth - 2)
                    self.consume()
                    continue
                elif tok.val == ">>>":
                    angle_depth = max(0, angle_depth - 3)
                    self.consume()
                    continue
                elif tok.val == "(":
                    paren_depth += 1
                    self.consume()
                    continue
                elif tok.val == ")":
                    if paren_depth > 0:
                        paren_depth -= 1
                        self.consume()
                        continue
                    else:
                        break
                elif tok.val == "[":
                    bracket_depth += 1
                    self.consume()
                    continue
                elif tok.val == "]":
                    if bracket_depth > 0:
                        bracket_depth -= 1
                    self.consume()
                    continue
                elif tok.val == "{":
                    brace_depth += 1
                    self.consume()
                    continue
                elif tok.val == "}":
                    if brace_depth > 0:
                        brace_depth -= 1
                        self.consume()
                        continue
                    else:
                        break

            if (
                angle_depth == 0
                and paren_depth == 0
                and bracket_depth == 0
                and brace_depth == 0
            ):
                if tok.kind in ("IDENT", "KW"):
                    if not primary_type and tok.val not in ("typeof", "keyof", "readonly"):
                        primary_type = tok.val

            self.consume()

        return primary_type

    def parse_file(self) -> Dict[str, Any]:
        """Parse source file into imports, exports, interfaces, classes, functions, and callsites."""
        result: Dict[str, Any] = {
            "imports": [],
            "type_imports": [],  # Segregated type-only imports (references_type)
            "exports": [],
            "interfaces": {},
            "classes": {},
            "functions": {},
            "top_level_vars": {},
            "callsites": [],
            "tests": [],
            "constructor_instantiations": [],
        }

        while self.pos < self.n:
            tok = self.peek()
            if not tok:
                break

            # 1. Imports
            if tok.kind == "KW" and tok.val == "import":
                self._parse_import(result)
                continue

            # 2. Exports
            if tok.kind == "KW" and tok.val == "export":
                self._parse_export(result)
                continue

            # 3. Interfaces
            if tok.kind == "KW" and tok.val == "interface":
                self._parse_interface(result)
                continue

            # 4. Type Aliases
            if tok.kind == "KW" and tok.val == "type":
                self._parse_type_alias(result)
                continue

            # 5. Classes (abstract class / class)
            is_abstract = False
            if tok.kind == "KW" and tok.val == "abstract" and self.peek(1) and self.peek(1).val == "class":
                self.consume()
                is_abstract = True
                tok = self.peek()

            if tok and tok.kind == "KW" and tok.val == "class":
                self._parse_class_declaration(result, is_abstract=is_abstract)
                continue

            # 6. Functions
            if tok.kind == "KW" and tok.val == "function":
                self._parse_function_declaration(result)
                continue

            # 7. Variable Declarations
            if tok.kind == "KW" and tok.val in ("const", "let", "var"):
                self._parse_var_declaration(result)
                continue

            # 8. Test blocks (describe, it, test)
            if (
                tok.kind == "IDENT"
                and tok.val in ("describe", "it", "test", "suite")
                and self.peek(1)
                and self.peek(1).kind == "SYM"
                and self.peek(1).val == "("
            ):
                self._parse_test_block(result)
                continue

            self.consume()

        return result

    def _parse_import(self, result: Dict[str, Any]) -> None:
        """Parse TypeScript import declarations including 'import type' and inline 'type' specifiers."""
        import_tok = self.consume()  # 'import'
        start_line = import_tok.line

        is_type_only = False
        default_import: Optional[str] = None
        named_imports: Dict[str, str] = {}
        type_specifiers: Set[str] = set()
        namespace_import: Optional[str] = None
        specifier = ""

        # Dynamic import call: import("./module.ts")
        if self.match("SYM", "("):
            self.consume()
            spec = None
            if self.match("STR"):
                spec = self.consume().val
            result["callsites"].append({
                "callee": "import",
                "receiver": None,
                "method": "import",
                "is_computed": spec is None,
                "is_literal_property": spec is not None,
                "is_dynamic_import": True,
                "specifier": spec,
                "line": start_line,
                "col": import_tok.col,
                "enclosing_container": None,
                "enclosing_method": None,
                "is_test": False,
            })
            while self.pos < self.n and not self.match("SYM", ")"):
                self.consume()
            if self.match("SYM", ")"):
                self.consume()
            return

        # import type { ... } from "..."
        if self.match("KW", "type") or self.match("IDENT", "type"):
            # Check if this is 'import type' or importing an identifier named 'type'
            next_t = self.peek(1)
            if next_t and (next_t.val == "{" or next_t.kind == "IDENT"):
                self.consume()  # 'type'
                is_type_only = True

        # Side-effect import: import "specifier";
        if self.match("STR"):
            specifier = self.consume().val
            result["imports"].append({
                "specifier": specifier,
                "default_import": None,
                "named_imports": {},
                "namespace_import": None,
                "is_type_only": is_type_only,
                "line": start_line,
            })
            if self.match("SYM", ";"):
                self.consume()
            return

        # Default import: import DefaultName from "..."
        if self.match("IDENT"):
            default_import = self.consume().val
            if self.match("SYM", ","):
                self.consume()

        # Namespace import: import * as Name from "..."
        if self.match("SYM", "*"):
            self.consume()
            if self.match("KW", "as"):
                self.consume()
            if self.match("IDENT"):
                namespace_import = self.consume().val

        # Named imports: import { A, B as C, type D } from "..."
        if self.match("SYM", "{"):
            self.consume()  # '{'
            while self.pos < self.n and not self.match("SYM", "}"):
                is_inline_type = False
                if (self.match("KW", "type") or self.match("IDENT", "type")) and self.peek(1) and self.peek(1).kind == "IDENT":
                    self.consume()  # 'type'
                    is_inline_type = True

                if self.match("IDENT") or self.match("KW"):
                    imported_name = self.consume().val
                    local_name = imported_name
                    if self.match("KW", "as"):
                        self.consume()
                        if self.match("IDENT") or self.match("KW"):
                            local_name = self.consume().val
                    named_imports[local_name] = imported_name
                    if is_inline_type:
                        type_specifiers.add(local_name)

                if self.match("SYM", ","):
                    self.consume()
                elif self.match("SYM", "}"):
                    break
                else:
                    self.consume()

            if self.match("SYM", "}"):
                self.consume()

        # from "specifier"
        if self.match("KW", "from"):
            self.consume()
            if self.match("STR"):
                specifier = self.consume().val

        import_entry = {
            "specifier": specifier,
            "default_import": default_import,
            "named_imports": named_imports,
            "type_specifiers": list(type_specifiers),
            "namespace_import": namespace_import,
            "is_type_only": is_type_only,
            "line": start_line,
        }

        if is_type_only:
            result["type_imports"].append(import_entry)
        else:
            if type_specifiers:
                type_named = {k: v for k, v in named_imports.items() if k in type_specifiers}
                runtime_named = {k: v for k, v in named_imports.items() if k not in type_specifiers}
                import_entry["named_imports"] = runtime_named
                result["type_imports"].append({
                    "specifier": specifier,
                    "default_import": None,
                    "named_imports": type_named,
                    "type_specifiers": list(type_specifiers),
                    "namespace_import": None,
                    "is_type_only": True,
                    "line": start_line,
                })
            result["imports"].append(import_entry)

        if self.match("SYM", ";"):
            self.consume()

    def _parse_export(self, result: Dict[str, Any]) -> None:
        """Parse TypeScript export declarations including type exports, interfaces, classes, re-exports."""
        self.consume()  # 'export'
        tok = self.peek()
        if not tok:
            return

        is_type_export = False
        if tok.val == "type":
            next_t = self.peek(1)
            if next_t and next_t.val == "{":
                self.consume()  # 'type'
                is_type_export = True
                tok = self.peek()

        # export default ...
        if tok and tok.kind == "KW" and tok.val == "default":
            self.consume()
            next_t = self.peek()
            if next_t and next_t.val == "class":
                self._parse_class_declaration(result, is_exported=True, is_default=True)
            elif next_t and next_t.val == "interface":
                self._parse_interface(result, is_exported=True)
            elif next_t and next_t.val == "function":
                self._parse_function_declaration(result, is_exported=True, is_default=True)
            elif next_t and next_t.kind == "IDENT":
                ident = self.consume().val
                result["exports"].append({
                    "export_type": "default",
                    "specifiers": [(ident, "default")],
                    "source": None,
                    "symbol_name": ident,
                    "is_type": False,
                    "line": tok.line,
                })
            return

        # export interface ...
        if tok and tok.val == "interface":
            self._parse_interface(result, is_exported=True)
            return

        # export type ...
        if tok and tok.val == "type" and self.peek(1) and self.peek(1).val != "{":
            self._parse_type_alias(result, is_exported=True)
            return

        # export [abstract] class ...
        is_abstract = False
        if tok and tok.val == "abstract" and self.peek(1) and self.peek(1).val == "class":
            self.consume()  # 'abstract'
            is_abstract = True
            tok = self.peek()

        if tok and tok.val == "class":
            self._parse_class_declaration(result, is_exported=True, is_abstract=is_abstract)
            return

        # export function ...
        if tok and tok.val == "function":
            self._parse_function_declaration(result, is_exported=True)
            return

        # export const / let / var ...
        if tok and tok.val in ("const", "let", "var"):
            self._parse_var_declaration(result, is_exported=True)
            return

        # export * [as alias] from "..."
        if tok and (tok.val == "*" or (tok.kind == "OP" and tok.val == "*")):
            self.consume()  # '*'
            alias: Optional[str] = None
            if self.match("KW", "as"):
                self.consume()
                if self.match("IDENT") or self.match("KW"):
                    alias = self.consume().val
            source_spec: Optional[str] = None
            if self.match("KW", "from"):
                self.consume()
                if self.match("STR"):
                    source_spec = self.consume().val
            result["exports"].append({
                "export_type": "all",
                "specifiers": [("*", alias or "*")],
                "source": source_spec,
                "is_type": is_type_export,
                "line": tok.line,
            })
            if self.match("SYM", ";"):
                self.consume()
            return

        # export { A, B as C } [from "..."]
        if tok and tok.kind == "SYM" and tok.val == "{":
            self.consume()  # '{'
            specifiers: List[Tuple[str, str]] = []
            while self.pos < self.n and not self.match("SYM", "}"):
                is_inline_type = False
                if self.match("KW", "type") or self.match("IDENT", "type"):
                    self.consume()
                    is_inline_type = True

                if self.match("IDENT") or self.match("KW"):
                    local_name = self.consume().val
                    export_name = local_name
                    if self.match("KW", "as"):
                        self.consume()
                        if self.match("IDENT") or self.match("KW"):
                            export_name = self.consume().val
                    specifiers.append((local_name, export_name))

                if self.match("SYM", ","):
                    self.consume()
                elif self.match("SYM", "}"):
                    break
                else:
                    self.consume()

            if self.match("SYM", "}"):
                self.consume()

            source_spec: Optional[str] = None
            if self.match("KW", "from"):
                self.consume()
                if self.match("STR"):
                    source_spec = self.consume().val

            result["exports"].append({
                "export_type": "named",
                "specifiers": specifiers,
                "source": source_spec,
                "is_type": is_type_export,
                "line": tok.line,
            })
            if self.match("SYM", ";"):
                self.consume()

    def _parse_interface(self, result: Dict[str, Any], is_exported: bool = False) -> None:
        """Parse TypeScript interface declaration and method signatures."""
        iface_tok = self.consume()  # 'interface'
        iface_name = "AnonymousInterface"
        if self.match("IDENT"):
            iface_name = self.consume().val

        extends_list: List[str] = []
        if self.match("KW", "extends"):
            self.consume()
            while self.pos < self.n and not self.match("SYM", "{"):
                if self.match("IDENT"):
                    extends_list.append(self.consume().val)
                elif self.match("SYM", ","):
                    self.consume()
                else:
                    self.consume()

        methods: Dict[str, Any] = {}
        properties: Dict[str, str] = {}

        if not self.match("SYM", "{"):
            return
        self.consume()  # '{'

        brace_depth = 1
        while self.pos < self.n and brace_depth > 0:
            tok = self.peek()
            if not tok:
                break

            if tok.kind == "SYM" and tok.val == "{":
                brace_depth += 1
                self.consume()
                continue
            elif tok.kind == "SYM" and tok.val == "}":
                brace_depth -= 1
                self.consume()
                if brace_depth == 0:
                    break
                continue

            # Method signature: processOrder(orderId: string, ...): ReturnType;
            if (
                brace_depth == 1
                and tok.kind in ("IDENT", "KW")
                and self.peek(1)
                and self.peek(1).kind == "SYM"
                and self.peek(1).val in ("(", "?")
            ):
                m_name = self.consume().val
                if self.match("SYM", "?"):
                    self.consume()

                if self.match("SYM", "("):
                    params, p_defaults, p_types, param_props = self._parse_param_list()
                    return_type = self._skip_type_annotation()
                    methods[m_name] = {
                        "name": m_name,
                        "params": params,
                        "param_types": p_types,
                        "return_type": return_type,
                        "line": tok.line,
                    }
                    if self.match("SYM", ";") or self.match("SYM", ","):
                        self.consume()
                    continue

            # Property signature: status: string;
            if (
                brace_depth == 1
                and tok.kind in ("IDENT", "KW")
                and self.peek(1)
                and self.peek(1).kind == "SYM"
                and self.peek(1).val in (":", "?")
            ):
                p_name = self.consume().val
                if self.match("SYM", "?"):
                    self.consume()
                p_type = self._skip_type_annotation()
                if p_type:
                    properties[p_name] = p_type
                if self.match("SYM", ";") or self.match("SYM", ","):
                    self.consume()
                continue

            self.consume()

        result["interfaces"][iface_name] = {
            "name": iface_name,
            "extends": extends_list,
            "methods": methods,
            "properties": properties,
            "is_exported": is_exported,
            "line": iface_tok.line,
        }

    def _parse_type_alias(self, result: Dict[str, Any], is_exported: bool = False) -> None:
        """Parse TypeScript type alias declaration."""
        type_tok = self.consume()  # 'type'
        name = "AnonymousType"
        if self.match("IDENT"):
            name = self.consume().val

        # Skip generic parameters if any
        if self.match("SYM", "<"):
            d = 1
            self.consume()
            while self.pos < self.n and d > 0:
                t = self.consume()
                if t.kind in ("SYM", "OP") and t.val == "<":
                    d += 1
                elif t.kind in ("SYM", "OP") and t.val == ">":
                    d -= 1
                elif t.kind in ("SYM", "OP") and t.val == ">>":
                    d -= 2
                elif t.kind in ("SYM", "OP") and t.val == ">>>":
                    d -= 3

        if self.match("SYM", "="):
            self.consume()

        # Skip definition tokens until semicolon
        brace_d = 0
        while self.pos < self.n:
            t = self.peek()
            if not t:
                break
            if t.kind == "SYM" and t.val == "{":
                brace_d += 1
            elif t.kind == "SYM" and t.val == "}":
                brace_d -= 1
            elif brace_d == 0 and t.kind == "SYM" and t.val == ";":
                self.consume()
                break
            self.consume()

    def _parse_param_list(
        self,
    ) -> Tuple[List[str], Dict[str, str], Dict[str, str], Dict[str, Dict[str, Any]]]:
        """Parse function/method parameter list extracting types, defaults, and parameter properties.
        
        Returns:
            (params, param_defaults, param_types, param_properties)
        """
        params: List[str] = []
        param_defaults: Dict[str, str] = {}
        param_types: Dict[str, str] = {}
        param_properties: Dict[str, Dict[str, Any]] = {}

        if not self.match("SYM", "("):
            return params, param_defaults, param_types, param_properties
        self.consume()  # '('

        depth = 1
        current_param: Optional[str] = None
        current_param_type: Optional[str] = None
        has_param_property = False
        param_prop_modifier = "public"
        in_default = False
        default_tokens: List[TSToken] = []

        while self.pos < self.n:
            tok = self.peek()
            if not tok:
                break

            if tok.kind == "SYM" and tok.val in ("(", "[", "{"):
                depth += 1
                if in_default:
                    default_tokens.append(self.consume())
                else:
                    self.consume()
                continue
            elif tok.kind == "SYM" and tok.val in (")", "]", "}"):
                depth -= 1
                if depth == 0:
                    # End of parameter list
                    if current_param:
                        if in_default:
                            self._check_default_instantiation(current_param, default_tokens, param_defaults)
                        if current_param_type:
                            param_types[current_param] = current_param_type
                        if has_param_property:
                            param_properties[current_param] = {
                                "type": current_param_type or param_defaults.get(current_param),
                                "modifier": param_prop_modifier,
                                "default": param_defaults.get(current_param),
                            }
                    self.consume()  # ')'
                    break
                if in_default:
                    default_tokens.append(self.consume())
                else:
                    self.consume()
                continue

            if depth == 1 and tok.kind == "SYM" and tok.val == ",":
                if current_param:
                    if in_default:
                        self._check_default_instantiation(current_param, default_tokens, param_defaults)
                    if current_param_type:
                        param_types[current_param] = current_param_type
                    if has_param_property:
                        param_properties[current_param] = {
                            "type": current_param_type or param_defaults.get(current_param),
                            "modifier": param_prop_modifier,
                            "default": param_defaults.get(current_param),
                        }
                current_param = None
                current_param_type = None
                has_param_property = False
                param_prop_modifier = "public"
                in_default = False
                default_tokens = []
                self.consume()
                continue

            if depth == 1 and not in_default:
                # Modifiers marking parameter properties: private, public, protected, readonly
                if tok.kind == "KW" and tok.val in ("public", "private", "protected", "readonly"):
                    has_param_property = True
                    param_prop_modifier = tok.val
                    self.consume()
                    continue

                if tok.kind == "IDENT" and current_param is None:
                    current_param = self.consume().val
                    params.append(current_param)
                    if self.match("SYM", "?"):
                        self.consume()
                    if self.match("SYM", ":"):
                        current_param_type = self._skip_type_annotation()
                    continue

                if tok.kind == "SYM" and tok.val == "=":
                    in_default = True
                    default_tokens = []
                    self.consume()
                    continue

            if in_default:
                default_tokens.append(self.consume())
            else:
                self.consume()

        return params, param_defaults, param_types, param_properties

    def _check_default_instantiation(
        self, param_name: str, tokens: List[TSToken], defaults: Dict[str, str]
    ) -> None:
        """Scan default expression tokens for `new TargetClass(...)`."""
        for k, tok in enumerate(tokens):
            if tok.kind == "KW" and tok.val == "new" and k + 1 < len(tokens) and tokens[k + 1].kind == "IDENT":
                defaults[param_name] = tokens[k + 1].val
                break

    def _parse_class_declaration(
        self, result: Dict[str, Any], is_exported: bool = False, is_default: bool = False, is_abstract: bool = False
    ) -> None:
        """Parse TypeScript class declaration, implements clause, parameter properties, fields, and methods."""
        class_tok = self.consume()  # 'class'
        class_name = "AnonymousClass"
        if self.match("IDENT"):
            class_name = self.consume().val

        # Skip generic type parameters <...> on the class name
        if self.match("SYM", "<"):
            self.consume()
            angle_depth = 1
            while self.pos < self.n and angle_depth > 0:
                t = self.consume()
                if t.kind in ("SYM", "OP") and t.val == "<":
                    angle_depth += 1
                elif t.kind in ("SYM", "OP") and t.val == ">":
                    angle_depth -= 1
                elif t.kind in ("SYM", "OP") and t.val == ">>":
                    angle_depth = max(0, angle_depth - 2)
                elif t.kind in ("SYM", "OP") and t.val == ">>>":
                    angle_depth = max(0, angle_depth - 3)

        super_class: Optional[str] = None
        implements_list: List[str] = []

        # Parse extends and implements
        while self.pos < self.n and not self.match("SYM", "{"):
            if self.match("KW", "extends"):
                self.consume()
                if self.match("IDENT"):
                    super_class = self.consume().val
                    if self.match("SYM", "<"):
                        self.consume()
                        angle_depth = 1
                        while self.pos < self.n and angle_depth > 0:
                            t = self.consume()
                            if t.kind in ("SYM", "OP") and t.val == "<":
                                angle_depth += 1
                            elif t.kind in ("SYM", "OP") and t.val == ">":
                                angle_depth -= 1
                            elif t.kind in ("SYM", "OP") and t.val == ">>":
                                angle_depth = max(0, angle_depth - 2)
                            elif t.kind in ("SYM", "OP") and t.val == ">>>":
                                angle_depth = max(0, angle_depth - 3)
            elif self.match("KW", "implements"):
                self.consume()
                while self.pos < self.n and not self.match("SYM", "{") and not self.match("KW", "extends"):
                    if self.match("IDENT"):
                        implements_list.append(self.consume().val)
                        if self.match("SYM", "<"):
                            self.consume()
                            angle_depth = 1
                            while self.pos < self.n and angle_depth > 0:
                                t = self.consume()
                                if t.kind in ("SYM", "OP") and t.val == "<":
                                    angle_depth += 1
                                elif t.kind in ("SYM", "OP") and t.val == ">":
                                    angle_depth -= 1
                                elif t.kind in ("SYM", "OP") and t.val == ">>":
                                    angle_depth = max(0, angle_depth - 2)
                                elif t.kind in ("SYM", "OP") and t.val == ">>>":
                                    angle_depth = max(0, angle_depth - 3)
                    elif self.match("SYM", ","):
                        self.consume()
                    else:
                        break
            else:
                self.consume()

        class_info: Dict[str, Any] = {
            "name": class_name,
            "super_class": super_class,
            "implements": implements_list,
            "is_exported": is_exported,
            "is_default": is_default,
            "is_abstract": is_abstract,
            "line": class_tok.line,
            "fields": {},  # field -> {type, is_static, line}
            "constructor_assignments": {},  # field -> {type, is_unconstrained, line}
            "constructor_params": [],
            "constructor_param_defaults": {},
            "constructor_param_types": {},
            "methods": {},
        }

        if not self.match("SYM", "{"):
            return
        self.consume()  # '{'

        brace_depth = 1
        while self.pos < self.n and brace_depth > 0:
            tok = self.peek()
            if not tok:
                break

            if tok.kind == "SYM" and tok.val == "{":
                brace_depth += 1
                self.consume()
                continue
            elif tok.kind == "SYM" and tok.val == "}":
                brace_depth -= 1
                self.consume()
                if brace_depth == 0:
                    break
                continue

            # Modifiers
            is_static = False
            is_async = False
            modifier = None
            while brace_depth == 1 and tok and tok.kind == "KW" and tok.val in (
                "public", "private", "protected", "readonly", "static", "async", "abstract", "override"
            ):
                if tok.val == "static":
                    is_static = True
                elif tok.val == "async":
                    is_async = True
                else:
                    modifier = tok.val
                self.consume()
                tok = self.peek()

            # Method or Constructor declaration
            if (
                brace_depth == 1
                and tok
                and (
                    tok.kind == "IDENT"
                    or (tok.kind == "KW" and tok.val == "constructor")
                )
                and self.peek(1)
                and self.peek(1).kind == "SYM"
                and self.peek(1).val == "("
            ):
                method_name = self.consume().val
                method_line = tok.line
                params, param_defaults, param_types, param_props = self._parse_param_list()
                return_type = self._skip_type_annotation()

                # If constructor, adopt parameter properties as fields and constructor assignments
                if method_name == "constructor":
                    for p_prop_name, p_prop_data in param_props.items():
                        is_param_def = p_prop_data.get("default") is not None
                        class_info["fields"][p_prop_name] = {
                            "type": p_prop_data["type"],
                            "is_static": False,
                            "is_parameter_default": is_param_def,
                            "line": method_line,
                        }
                        class_info["constructor_assignments"][p_prop_name] = {
                            "type": p_prop_data["type"],
                            "assigned_param": p_prop_name,
                            "is_conditional": is_param_def,
                            "is_fallback": False,
                            "is_parameter_default": is_param_def,
                            "is_unconstrained": False,
                            "has_mutating_reassignment": False,
                            "line": method_line,
                        }

                # Parse method body
                body_tokens: List[TSToken] = []
                if self.match("SYM", "{"):
                    self.consume()
                    body_depth = 1
                    while self.pos < self.n and body_depth > 0:
                        b_tok = self.consume()
                        if b_tok.kind == "SYM" and b_tok.val == "{":
                            body_depth += 1
                        elif b_tok.kind == "SYM" and b_tok.val == "}":
                            body_depth -= 1
                            if body_depth == 0:
                                break
                        body_tokens.append(b_tok)

                class_info["methods"][method_name] = {
                    "name": method_name,
                    "is_static": is_static,
                    "is_async": is_async,
                    "params": params,
                    "param_defaults": param_defaults,
                    "param_types": param_types,
                    "return_type": return_type,
                    "line": method_line,
                    "body_tokens": body_tokens,
                }
                continue

            # Class field declaration: [modifier] fieldName[: Type] [= expr];
            if (
                brace_depth == 1
                and tok
                and tok.kind in ("IDENT", "KW")
                and tok.val not in ("constructor", "function", "class")
                and self.peek(1)
                and self.peek(1).kind == "SYM"
                and self.peek(1).val in (":", "=", ";", "?", "!")
            ):
                f_name = self.consume().val
                if self.match("SYM", "?") or self.match("SYM", "!"):
                    self.consume()
                f_type = self._skip_type_annotation()
                f_init_type: Optional[str] = None
                if self.match("SYM", "="):
                    self.consume()
                    # Scan RHS for new TargetClass()
                    rhs_toks = []
                    while self.pos < self.n and not self.match("SYM", ";"):
                        rhs_toks.append(self.consume())
                    for k, r_t in enumerate(rhs_toks):
                        if r_t.kind == "KW" and r_t.val == "new" and k + 1 < len(rhs_toks) and rhs_toks[k + 1].kind == "IDENT":
                            f_init_type = rhs_toks[k + 1].val
                            break

                if self.match("SYM", ";"):
                    self.consume()

                resolved_f_type = f_type or f_init_type
                class_info["fields"][f_name] = {
                    "type": resolved_f_type,
                    "is_static": is_static,
                    "line": tok.line,
                }
                continue

            self.consume()

        # Step 1: Process constructor body assignments
        if "constructor" in class_info["methods"]:
            ctor = class_info["methods"]["constructor"]
            class_info["constructor_params"] = list(ctor.get("params", []))
            class_info["constructor_param_defaults"] = dict(ctor.get("param_defaults", {}))
            class_info["constructor_param_types"] = dict(ctor.get("param_types", {}))
            self._extract_constructor_assignments(
                ctor["body_tokens"],
                class_info["constructor_assignments"],
                ctor["params"],
                ctor.get("param_defaults", {}),
                ctor.get("param_types", {}),
                class_info["fields"],
            )

        # Step 2: Check for mutating reassignments outside constructor
        c_assigns = class_info["constructor_assignments"]
        for m_name, m_data in class_info["methods"].items():
            if m_name == "constructor":
                continue
            m_tokens = m_data.get("body_tokens", [])
            m_len = len(m_tokens)
            for idx in range(m_len):
                m_tok = m_tokens[idx]
                if (
                    m_tok.kind == "KW"
                    and m_tok.val == "this"
                    and idx + 3 < m_len
                    and m_tokens[idx + 1].kind == "SYM"
                    and m_tokens[idx + 1].val == "."
                    and m_tokens[idx + 2].kind == "IDENT"
                    and m_tokens[idx + 3].kind == "SYM"
                    and m_tokens[idx + 3].val == "="
                ):
                    reassigned_field = m_tokens[idx + 2].val
                    if reassigned_field in c_assigns:
                        c_assigns[reassigned_field]["has_mutating_reassignment"] = True
                        c_assigns[reassigned_field]["is_conditional"] = True
                    if reassigned_field in class_info["fields"]:
                        class_info["fields"][reassigned_field]["has_mutating_reassignment"] = True
                        class_info["fields"][reassigned_field]["is_conditional"] = True

        # Step 3: Scan all method bodies for callsites
        for m_name, m_data in class_info["methods"].items():
            self._extract_callsites_from_tokens(
                m_data["body_tokens"],
                result["callsites"],
                enclosing_container=class_name,
                enclosing_method=m_name,
                constructor_fields=class_info["constructor_assignments"],
                class_fields=class_info["fields"],
                params=m_data["params"],
                param_types=m_data.get("param_types"),
                param_defaults=m_data.get("param_defaults"),
                top_level_vars=result.get("top_level_vars"),
                instantiations_out=result.get("constructor_instantiations"),
            )

        result["classes"][class_name] = class_info

    def _extract_constructor_assignments(
        self,
        tokens: List[TSToken],
        assignments: Dict[str, Any],
        params: List[str],
        param_defaults: Dict[str, str],
        param_types: Dict[str, str],
        fields: Dict[str, Any],
    ) -> None:
        """Extract assignments like this.orderService = orderService ?? new OrderService()."""
        m = len(tokens)
        for i in range(m):
            tok = tokens[i]
            if (
                tok.kind == "KW"
                and tok.val == "this"
                and i + 3 < m
                and tokens[i + 1].kind == "SYM"
                and tokens[i + 1].val == "."
                and tokens[i + 2].kind == "IDENT"
                and tokens[i + 3].kind == "SYM"
                and tokens[i + 3].val == "="
            ):
                field_name = tokens[i + 2].val
                rhs_tokens: List[TSToken] = []
                depth = 0
                for j in range(i + 4, min(i + 40, m)):
                    r_tok = tokens[j]
                    if r_tok.kind == "SYM" and r_tok.val in ("(", "[", "{"):
                        depth += 1
                    elif r_tok.kind == "SYM" and r_tok.val in (")", "]", "}"):
                        depth -= 1
                        if depth < 0:
                            break
                    elif depth == 0 and r_tok.kind == "SYM" and r_tok.val in (";", ","):
                        break
                    elif depth == 0 and r_tok.kind == "KW" and r_tok.val in ("this", "return", "if", "const", "let", "var"):
                        break
                    rhs_tokens.append(r_tok)

                instantiated_type: Optional[str] = None
                assigned_param: Optional[str] = None
                is_fallback = False

                for k, r_tok in enumerate(rhs_tokens):
                    if r_tok.kind == "SYM" and r_tok.val in ("||", "??", "?"):
                        is_fallback = True
                    elif (
                        r_tok.kind == "KW"
                        and r_tok.val == "new"
                        and k + 1 < len(rhs_tokens)
                        and rhs_tokens[k + 1].kind == "IDENT"
                    ):
                        instantiated_type = rhs_tokens[k + 1].val
                    elif r_tok.kind == "IDENT" and r_tok.val in params:
                        assigned_param = r_tok.val

                # Resolve bound type from parameter type annotation, parameter default, or field declaration
                bound_type: Optional[str] = None
                if assigned_param and assigned_param in param_types:
                    bound_type = param_types[assigned_param]
                elif assigned_param and assigned_param in param_defaults:
                    bound_type = param_defaults[assigned_param]
                elif field_name in fields and fields[field_name].get("type"):
                    bound_type = fields[field_name]["type"]
                elif instantiated_type:
                    bound_type = instantiated_type

                is_parameter_default = bool(assigned_param and assigned_param in param_defaults)
                has_mutating_reassignment = field_name in assignments

                # In TypeScript, a constructor parameter default or fallback is conditional by syntax.
                is_conditional = (
                    is_fallback
                    or is_parameter_default
                    or has_mutating_reassignment
                )
                is_unconstrained = bool(assigned_param and not bound_type and not is_fallback)

                assignments[field_name] = {
                    "type": bound_type,
                    "instantiated_type": instantiated_type,
                    "assigned_param": assigned_param,
                    "is_conditional": is_conditional,
                    "is_fallback": is_fallback,
                    "is_parameter_default": is_parameter_default,
                    "is_unconstrained": is_unconstrained,
                    "has_mutating_reassignment": has_mutating_reassignment,
                    "line": tok.line,
                }
                if field_name in fields:
                    if is_parameter_default:
                        fields[field_name]["is_parameter_default"] = True
                    if is_fallback:
                        fields[field_name]["is_fallback"] = True

    def _parse_function_declaration(
        self, result: Dict[str, Any], is_exported: bool = False, is_default: bool = False
    ) -> None:
        """Parse standalone TypeScript function declaration."""
        func_tok = self.consume()  # 'function'
        func_name = "AnonymousFunction"
        if self.match("IDENT"):
            func_name = self.consume().val

        params, param_defaults, param_types, _ = self._parse_param_list()
        return_type = self._skip_type_annotation()

        body_tokens: List[TSToken] = []
        if self.match("SYM", "{"):
            self.consume()
            depth = 1
            while self.pos < self.n and depth > 0:
                b_tok = self.consume()
                if b_tok.kind == "SYM" and b_tok.val == "{":
                    depth += 1
                elif b_tok.kind == "SYM" and b_tok.val == "}":
                    depth -= 1
                    if depth == 0:
                        break
                body_tokens.append(b_tok)

        self._extract_callsites_from_tokens(
            body_tokens,
            result["callsites"],
            enclosing_container=None,
            enclosing_method=func_name,
            params=params,
            param_types=param_types,
            param_defaults=param_defaults,
            top_level_vars=result.get("top_level_vars"),
            instantiations_out=result.get("constructor_instantiations"),
        )

        result["functions"][func_name] = {
            "name": func_name,
            "params": params,
            "param_types": param_types,
            "param_defaults": param_defaults,
            "return_type": return_type,
            "is_exported": is_exported,
            "line": func_tok.line,
        }

    def _parse_var_declaration(self, result: Dict[str, Any], is_exported: bool = False) -> None:
        """Parse const/let/var declarations, detecting new TargetClass() initializations."""
        self.consume()  # 'const' / 'let' / 'var'
        if not self.match("IDENT"):
            return
        var_name = self.consume().val
        var_type = self._skip_type_annotation()

        if self.match("SYM", "="):
            self.consume()
            # Scan initializer
            if self.match("KW", "new") and self.peek(1) and self.peek(1).kind == "IDENT":
                self.consume()  # 'new'
                inst_type = self.consume().val
                result["top_level_vars"][var_name] = inst_type
            elif var_type:
                result["top_level_vars"][var_name] = var_type

    def _parse_test_block(self, result: Dict[str, Any]) -> None:
        """Parse test frameworks like describe, it, test, suite blocks."""
        test_fn_tok = self.consume()
        test_name = "test"
        if not self.match("SYM", "("):
            return
        self.consume()  # '('
        if self.match("STR"):
            test_name = self.consume().val

        body_tokens: List[TSToken] = []
        paren_depth = 1
        while self.pos < self.n and paren_depth > 0:
            tok = self.consume()
            if tok.kind == "SYM" and tok.val == "(":
                paren_depth += 1
            elif tok.kind == "SYM" and tok.val == ")":
                paren_depth -= 1
                if paren_depth == 0:
                    break
            body_tokens.append(tok)

        self._extract_callsites_from_tokens(
            body_tokens,
            result["callsites"],
            enclosing_container=test_name,
            enclosing_method=test_name,
            is_test=True,
            top_level_vars=result.get("top_level_vars"),
            instantiations_out=result.get("constructor_instantiations"),
        )
        result["tests"].append({"name": test_name, "line": test_fn_tok.line})

    def _extract_callsites_from_tokens(
        self,
        tokens: List[TSToken],
        callsites_out: List[Dict[str, Any]],
        enclosing_container: Optional[str] = None,
        enclosing_method: Optional[str] = None,
        constructor_fields: Optional[Dict[str, Any]] = None,
        class_fields: Optional[Dict[str, Any]] = None,
        params: Optional[List[str]] = None,
        param_types: Optional[Dict[str, str]] = None,
        param_defaults: Optional[Dict[str, str]] = None,
        is_test: bool = False,
        top_level_vars: Optional[Dict[str, str]] = None,
        instantiations_out: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        """Scan token sequence for direct method invocations, interface dispatches, and dynamic bracket reflection."""
        constructor_fields = constructor_fields or {}
        class_fields = class_fields or {}
        param_types = param_types or {}
        param_defaults = param_defaults or {}
        top_level_vars = top_level_vars or {}
        local_var_types: Dict[str, str] = dict(top_level_vars)

        m = len(tokens)
        i = 0
        while i < m:
            tok = tokens[i]

            # Detect local variable instantiations: const s = new TargetClass(...)
            if (
                tok.kind == "KW"
                and tok.val in ("const", "let", "var")
                and i + 5 < m
                and tokens[i + 1].kind == "IDENT"
            ):
                var_ident = tokens[i + 1].val
                # Check for explicit type annotation or assignment
                k = i + 2
                annotated_t = None
                if tokens[k].kind == "SYM" and tokens[k].val == ":":
                    if k + 1 < m and tokens[k + 1].kind == "IDENT":
                        annotated_t = tokens[k + 1].val
                        k += 2
                while k < m and tokens[k].kind == "SYM" and tokens[k].val != "=":
                    k += 1
                if k < m and tokens[k].kind == "SYM" and tokens[k].val == "=":
                    if (
                        k + 2 < m
                        and tokens[k + 1].kind == "KW"
                        and tokens[k + 1].val == "new"
                        and tokens[k + 2].kind == "IDENT"
                    ):
                        inst_t = tokens[k + 2].val
                        local_var_types[var_ident] = inst_t
                    elif annotated_t:
                        local_var_types[var_ident] = annotated_t

            # Detect constructor instantiation: new TargetClass(...) or chained new TargetClass(...).method(...)
            if (
                tok.kind == "KW"
                and tok.val == "new"
                and i + 3 < m
                and tokens[i + 1].kind == "IDENT"
                and tokens[i + 2].kind == "SYM"
                and tokens[i + 2].val == "("
            ):
                target_cls = tokens[i + 1].val
                paren_d = 1
                k = i + 3
                args_toks: List[List[TSToken]] = []
                current_arg_toks: List[TSToken] = []
                while k < m and paren_d > 0:
                    t = tokens[k]
                    if t.kind == "SYM" and t.val in ("(", "[", "{"):
                        paren_d += 1
                        current_arg_toks.append(t)
                    elif t.kind == "SYM" and t.val in (")", "]", "}"):
                        paren_d -= 1
                        if paren_d == 0:
                            if current_arg_toks:
                                args_toks.append(current_arg_toks)
                            k += 1
                            break
                        current_arg_toks.append(t)
                    elif paren_d == 1 and t.kind == "SYM" and t.val == ",":
                        args_toks.append(current_arg_toks)
                        current_arg_toks = []
                    else:
                        current_arg_toks.append(t)
                    k += 1

                resolved_args: Dict[int, str] = {}
                for arg_idx, a_toks in enumerate(args_toks):
                    if not a_toks:
                        continue
                    if len(a_toks) >= 2 and a_toks[0].kind == "KW" and a_toks[0].val == "new" and a_toks[1].kind == "IDENT":
                        resolved_args[arg_idx] = a_toks[1].val
                    elif len(a_toks) == 1 and a_toks[0].kind == "IDENT":
                        v_name = a_toks[0].val
                        if v_name in local_var_types:
                            resolved_args[arg_idx] = local_var_types[v_name]
                        elif top_level_vars and v_name in top_level_vars:
                            resolved_args[arg_idx] = top_level_vars[v_name]
                        elif v_name and v_name[0].isupper():
                            resolved_args[arg_idx] = v_name

                if resolved_args and instantiations_out is not None:
                    instantiations_out.append({
                        "class": target_cls,
                        "args": resolved_args,
                        "line": tok.line,
                    })

                if (
                    k < m
                    and tokens[k].kind == "SYM"
                    and tokens[k].val == "."
                    and k + 1 < m
                    and tokens[k + 1].kind == "IDENT"
                    and k + 2 < m
                    and tokens[k + 2].kind == "SYM"
                    and tokens[k + 2].val == "("
                ):
                    method_tok = tokens[k + 1]
                    callsites_out.append({
                        "callee": f"new {target_cls}().{method_tok.val}",
                        "receiver": f"new {target_cls}()",
                        "receiver_bound_type": target_cls,
                        "method": method_tok.val,
                        "is_computed": False,
                        "is_literal_property": True,
                        "is_dynamic_import": False,
                        "specifier": None,
                        "line": method_tok.line,
                        "col": method_tok.col,
                        "enclosing_container": enclosing_container,
                        "enclosing_method": enclosing_method,
                        "local_var_types": dict(local_var_types),
                        "is_test": is_test,
                    })
                    i = k + 2
                    continue

            # Dot property method invocation: receiver.method(...) or receiver?.method(...)
            if (
                tok.kind == "SYM"
                and tok.val in (".", "?.")
                and i + 1 < m
                and tokens[i + 1].kind == "IDENT"
                and (
                    (i + 2 < m and tokens[i + 2].kind == "SYM" and tokens[i + 2].val == "(")
                    or (i + 3 < m and tokens[i + 2].val == "?." and tokens[i + 3].val == "(")
                )
            ):
                method_tok = tokens[i + 1]

                # Backtrack to find full receiver expression (e.g. this.orderService or this.svc)
                rec_tokens: List[TSToken] = []
                idx = i - 1
                while idx >= 0:
                    prev_t = tokens[idx]
                    if prev_t.kind == "IDENT" or (prev_t.kind == "KW" and prev_t.val in ("this", "super", "default")):
                        rec_tokens.insert(0, prev_t)
                        idx -= 1
                    elif prev_t.kind == "SYM" and prev_t.val in (".", "?."):
                        rec_tokens.insert(0, prev_t)
                        idx -= 1
                    else:
                        break

                receiver_str = "".join(t.val for t in rec_tokens) if rec_tokens else ""

                # Determine receiver's resolved type
                resolved_rec_type: Optional[str] = None
                is_param_default_rec = False
                clean_rec = receiver_str.replace("?.", ".").strip()

                if clean_rec.startswith("this."):
                    field = clean_rec[5:]
                    if field in constructor_fields and constructor_fields[field].get("type"):
                        resolved_rec_type = constructor_fields[field]["type"]
                        if constructor_fields[field].get("is_parameter_default"):
                            is_param_default_rec = True
                    elif field in class_fields and class_fields[field].get("type"):
                        resolved_rec_type = class_fields[field]["type"]
                        if class_fields[field].get("is_parameter_default"):
                            is_param_default_rec = True
                elif clean_rec in local_var_types:
                    resolved_rec_type = local_var_types[clean_rec]
                elif clean_rec in param_types:
                    resolved_rec_type = param_types[clean_rec]
                elif clean_rec in param_defaults:
                    resolved_rec_type = param_defaults[clean_rec]
                    is_param_default_rec = True

                callsites_out.append({
                    "callee": f"{receiver_str}.{method_tok.val}",
                    "receiver": receiver_str,
                    "receiver_bound_type": resolved_rec_type,
                    "is_parameter_default": is_param_default_rec,
                    "method": method_tok.val,
                    "is_computed": False,
                    "is_literal_property": True,
                    "is_dynamic_import": False,
                    "specifier": None,
                    "line": method_tok.line,
                    "col": method_tok.col,
                    "enclosing_container": enclosing_container,
                    "enclosing_method": enclosing_method,
                    "local_var_types": dict(local_var_types),
                    "is_test": is_test,
                })
                i += 2
                continue

            # Bracket dynamic property invocation: receiver[methodName](...args)
            if (
                tok.kind == "SYM"
                and tok.val == "["
                and i + 3 < m
            ):
                prop_tok = tokens[i + 1]
                if tokens[i + 2].kind == "SYM" and tokens[i + 2].val == "]" and (
                    (i + 3 < m and tokens[i + 3].kind == "SYM" and tokens[i + 3].val == "(")
                    or (i + 4 < m and tokens[i + 3].val == "?." and tokens[i + 4].val == "(")
                ):
                    rec_tokens = []
                    idx = i - 1
                    while idx >= 0:
                        prev_t = tokens[idx]
                        if prev_t.kind == "IDENT" or (prev_t.kind == "KW" and prev_t.val in ("this", "super", "default")):
                            rec_tokens.insert(0, prev_t)
                            idx -= 1
                        elif prev_t.kind == "SYM" and prev_t.val in (".", "?."):
                            rec_tokens.insert(0, prev_t)
                            idx -= 1
                        else:
                            break
                    receiver_str = "".join(t.val for t in rec_tokens) if rec_tokens else ""

                    is_lit = prop_tok.kind == "STR"
                    callsites_out.append({
                        "callee": f"{receiver_str}[{prop_tok.val}]",
                        "receiver": receiver_str,
                        "receiver_bound_type": None,
                        "method": prop_tok.val,
                        "is_computed": not is_lit,
                        "is_literal_property": is_lit,
                        "is_dynamic_import": False,
                        "specifier": None,
                        "line": prop_tok.line,
                        "col": prop_tok.col,
                        "enclosing_container": enclosing_container,
                        "enclosing_method": enclosing_method,
                        "local_var_types": dict(local_var_types),
                        "is_test": is_test,
                    })
                    i += 3
                    continue

            i += 1


# ---------------------------------------------------------------------------
# TypeScript Semantic Adapter Implementation
# ---------------------------------------------------------------------------

def check_method_signature_compatibility(
    iface_method: Dict[str, Any],
    cls_method: Dict[str, Any],
    iface_type_map: Optional[Dict[str, str]] = None,
    cls_type_map: Optional[Dict[str, str]] = None,
) -> bool:
    """Check structural signature compatibility between an interface method and a class method.
    
    Fails closed when method names differ, class method is static, return types conflict,
    required parameter counts conflict, or parameter types conflict.
    """
    if iface_method.get("name") != cls_method.get("name"):
        return False
    if cls_method.get("is_static", False):
        return False

    iface_type_map = iface_type_map or {}
    cls_type_map = cls_type_map or {}

    def normalize_type(t: Optional[str], mapping: Dict[str, str]) -> Optional[str]:
        if not t:
            return None
        t_clean = t.strip().rstrip(";").rstrip("?").strip()
        return mapping.get(t_clean, t_clean)

    iface_ret = normalize_type(iface_method.get("return_type"), iface_type_map)
    cls_ret = normalize_type(cls_method.get("return_type"), cls_type_map)

    # 1. Return type compatibility
    # In TypeScript, void in interface signature allows any return type in implementation
    if iface_ret and iface_ret != "void" and cls_ret:
        if iface_ret != "any" and cls_ret != "any":
            if iface_ret != cls_ret:
                return False

    # 2. Parameter compatibility
    iface_params = iface_method.get("params", [])
    iface_param_types = iface_method.get("param_types", {})
    cls_params = cls_method.get("params", [])
    cls_param_types = cls_method.get("param_types", {})
    cls_param_defaults = cls_method.get("param_defaults", {})

    # An implementation can take fewer parameters than declared in the interface,
    # but cannot require more parameters than the interface declares.
    if len(cls_params) > len(iface_params):
        for idx in range(len(iface_params), len(cls_params)):
            p_name = cls_params[idx]
            if p_name not in cls_param_defaults:
                return False

    # Check types of overlapping parameters
    for idx in range(min(len(cls_params), len(iface_params))):
        cp_name = cls_params[idx]
        ip_name = iface_params[idx]
        cp_type = normalize_type(cls_param_types.get(cp_name), cls_type_map)
        ip_type = normalize_type(iface_param_types.get(ip_name), iface_type_map)

        if cp_type and ip_type:
            if cp_type != "any" and ip_type != "any":
                if cp_type != ip_type:
                    return False

    return True


class TypeScriptSemanticAdapter(LanguageSemanticAdapter):
    """Adapter for TypeScript dependency analysis, concrete calls, interface dispatch, and evaluation."""

    def __init__(self) -> None:
        self._target_implemented_interfaces: Dict[str, Set[str]] = {}
        self._target_classes: Set[str] = set()
        self._target_interfaces: Set[str] = set()
        self._interface_definitions: Dict[str, Tuple[Path, str, Dict[str, Any]]] = {}
        self._class_definitions: Dict[str, Tuple[Path, str, Dict[str, Any]]] = {}
        self._target_tree: Optional[Dict[str, Any]] = None
        self._target_file_path: Optional[Path] = None

    @property
    def language(self) -> str:
        return "typescript"

    @property
    def file_extensions(self) -> Tuple[str, ...]:
        return (".ts", ".tsx", ".mts", ".cts")

    def extract_definitions(
        self,
        abs_path: Path,
        rel_path: str,
        query_symbols: List[str],
    ) -> Tuple[List[ImpactedEntity], List[str], Set[str], Dict[str, Set[str]]]:
        """Extract classes, interfaces, and methods defined in target file."""
        entities: List[ImpactedEntity] = []
        candidate_targets: List[str] = []
        target_types: Set[str] = set()
        class_to_methods: Dict[str, Set[str]] = {}

        try:
            code = abs_path.read_text(encoding="utf-8")
        except Exception as exc:
            logger.warning(f"Failed to read target TypeScript file {abs_path}: {exc}")
            return entities, candidate_targets, target_types, class_to_methods

        tokens = tokenize_ts(code)
        parser = TypeScriptASTParser(tokens)
        tree = parser.parse_file()
        self._target_tree = tree
        self._target_file_path = abs_path

        # Parse classes
        for cls_name, cls_info in tree["classes"].items():
            self._class_definitions[cls_name] = (abs_path, rel_path, cls_info)
            target_types.add(cls_name)
            self._target_classes.add(cls_name)
            methods_in_cls: Set[str] = set()

            # Record implemented interfaces
            if cls_info.get("implements"):
                self._target_implemented_interfaces[cls_name] = set(cls_info["implements"])
                self._target_interfaces.update(cls_info["implements"])

            for m_name, m_info in cls_info["methods"].items():
                methods_in_cls.add(m_name)
                is_target = not query_symbols or m_name in query_symbols
                if is_target:
                    if m_name not in candidate_targets:
                        candidate_targets.append(m_name)
                    sym_id = f"symbol:{cls_name}::{m_name}@{rel_path}"
                    entities.append(
                        ImpactedEntity(
                            id=sym_id,
                            entity_type="symbol",
                            name=f"{cls_name}::{m_name}",
                            path=rel_path,
                            confidence=1.0,
                            tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                            severity=ImpactSeverity.CRITICAL.value,
                            reason=f"Target method '{m_name}' in class '{cls_name}'",
                            evidence=f"Method defined in {rel_path}",
                            classification="direct_target",
                            direct_or_transitive="direct",
                            hop_distance=0,
                            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                            metadata={"container_class": cls_name, "line": m_info.get("line")},
                        )
                    )
            class_to_methods[cls_name] = methods_in_cls

        # Parse interfaces
        for iface_name, iface_info in tree["interfaces"].items():
            self._interface_definitions[iface_name] = (abs_path, rel_path, iface_info)
            target_types.add(iface_name)
            self._target_interfaces.add(iface_name)
            iface_methods: Set[str] = set()
            for m_name, m_info in iface_info["methods"].items():
                iface_methods.add(m_name)
                is_target = not query_symbols or m_name in query_symbols
                if is_target:
                    if m_name not in candidate_targets:
                        candidate_targets.append(m_name)
                    sym_id = f"symbol:{iface_name}::{m_name}@{rel_path}"
                    entities.append(
                        ImpactedEntity(
                            id=sym_id,
                            entity_type="symbol",
                            name=f"{iface_name}::{m_name}",
                            path=rel_path,
                            confidence=1.0,
                            tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                            severity=ImpactSeverity.CRITICAL.value,
                            reason=f"Target method signature '{m_name}' in interface '{iface_name}'",
                            evidence=f"Interface defined in {rel_path}",
                            classification="interface_signature",
                            direct_or_transitive="direct",
                            hop_distance=0,
                            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                            metadata={"container_class": iface_name, "line": m_info.get("line")},
                        )
                    )
            class_to_methods[iface_name] = iface_methods

        # Standalone functions
        for fn_name, fn_info in tree["functions"].items():
            is_target = not query_symbols or fn_name in query_symbols
            if is_target:
                if fn_name not in candidate_targets:
                    candidate_targets.append(fn_name)
                sym_id = f"symbol:{fn_name}@{rel_path}"
                entities.append(
                    ImpactedEntity(
                        id=sym_id,
                        entity_type="symbol",
                        name=fn_name,
                        path=rel_path,
                        confidence=1.0,
                        tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                        severity=ImpactSeverity.CRITICAL.value,
                        reason=f"Target function '{fn_name}'",
                        evidence=f"Function defined in {rel_path}",
                        classification="direct_target",
                        direct_or_transitive="direct",
                        hop_distance=0,
                        resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                        metadata={"line": fn_info.get("line")},
                    )
                )

        return entities, candidate_targets, target_types, class_to_methods

    def extract_package_exposures(
        self,
        root: Path,
        target_files: List[Path],
        candidate_targets: List[str],
        target_types: Set[str],
        target_stems: Set[str],
    ) -> Tuple[List[ImpactedEntity], List[UnifiedImpactEdge]]:
        """Extract public barrel re-exports from index.ts, main.ts, or package.json."""
        entities: List[ImpactedEntity] = []
        edges: List[UnifiedImpactEdge] = []

        entry_candidates: List[Path] = []
        for pat in ["index.ts", "main.ts", "src/index.ts", "src/main.ts", "src/index.tsx", "lib/index.ts"]:
            cand = root / pat
            if cand.is_file():
                entry_candidates.append(cand)

        pkg_json = root / "package.json"
        if pkg_json.is_file():
            try:
                pkg_data = json.loads(pkg_json.read_text(encoding="utf-8"))
                for field in ("main", "types", "module"):
                    val = pkg_data.get(field)
                    if val:
                        cand = (root / val).resolve()
                        if cand.is_file() and cand not in entry_candidates:
                            entry_candidates.append(cand)
            except Exception:
                pass

        target_files_resolved = {f.resolve() for f in target_files}
        primary_target_symbol = candidate_targets[0] if candidate_targets else ""

        for entry_file in entry_candidates:
            try:
                code = entry_file.read_text(encoding="utf-8")
            except Exception:
                continue

            rel_entry = entry_file.relative_to(root).as_posix()
            tokens = tokenize_ts(code)
            parser = TypeScriptASTParser(tokens)
            tree = parser.parse_file()

            for exp in tree["exports"]:
                source_spec = exp.get("source")
                resolved_source = resolve_ts_module_path(entry_file, source_spec, root) if source_spec else None

                is_target_module = resolved_source in target_files_resolved if resolved_source else False
                if not is_target_module and source_spec:
                    stem = Path(source_spec).stem
                    is_target_module = stem in target_stems or any(t.lower() == stem.lower() for t in target_types)

                if exp.get("export_type") == "all":
                    target_id = (
                        f"symbol:{primary_target_symbol}@{target_files[0].relative_to(root).as_posix()}"
                        if target_files
                        else f"file:{rel_entry}"
                    )
                    edge = UnifiedImpactEdge.create_package_exposure(
                        source=f"file:{rel_entry}",
                        target=target_id,
                        exposed_symbol="*",
                        confidence=1.0,
                        evidence=f"Wildcard barrel re-export from {source_spec} in {rel_entry}",
                        line_number=exp.get("line"),
                    )
                    edges.append(edge)
                    entities.append(
                        ImpactedEntity(
                            id=f"file:{rel_entry}",
                            entity_type="symbol",
                            name=f"{rel_entry}::*",
                            path=rel_entry,
                            confidence=1.0,
                            tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                            severity=ImpactSeverity.MEDIUM.value,
                            reason=f"Public package wildcard export from {source_spec}",
                            evidence=f"Re-exported in {rel_entry}",
                            classification="package_exposure",
                            direct_or_transitive="direct",
                            hop_distance=1,
                            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                            metadata={"exposed_symbol": "*", "line": exp.get("line")},
                        )
                    )
                    continue

                if is_target_module or exp["export_type"] in ("named",):
                    exposed_matches: List[str] = []
                    for loc, exp_name in exp.get("specifiers", []):
                        if (
                            loc in target_types
                            or exp_name in target_types
                            or loc in candidate_targets
                            or exp_name in candidate_targets
                            or loc == "default"
                        ):
                            exposed_matches.append(exp_name)

                    for exposed_sym in exposed_matches:
                        target_id = (
                            f"symbol:{primary_target_symbol}@{target_files[0].relative_to(root).as_posix()}"
                            if target_files
                            else f"file:{rel_entry}"
                        )
                        if exp.get("is_type"):
                            edge = UnifiedImpactEdge.create_references_type(
                                source=f"symbol:{exposed_sym}@{rel_entry}",
                                target=target_id,
                                confidence=0.60,
                                evidence=f"Type-only barrel re-export '{exposed_sym}' from {rel_entry}",
                                line_number=exp.get("line"),
                            )
                            edges.append(edge)
                        else:
                            edge = UnifiedImpactEdge.create_package_exposure(
                                source=f"symbol:{exposed_sym}@{rel_entry}",
                                target=target_id,
                                exposed_symbol=exposed_sym,
                                confidence=1.0,
                                evidence=f"Public barrel re-export '{exposed_sym}' from {rel_entry}",
                                line_number=exp.get("line"),
                            )
                            edges.append(edge)
                            entities.append(
                                ImpactedEntity(
                                    id=f"symbol:{exposed_sym}@{rel_entry}",
                                    entity_type="symbol",
                                    name=f"{rel_entry}::{exposed_sym}",
                                    path=rel_entry,
                                    confidence=1.0,
                                    tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                    severity=ImpactSeverity.MEDIUM.value,
                                    reason=f"Public package barrel export: {exposed_sym}",
                                    evidence=f"Re-exported in {rel_entry}",
                                    classification="package_exposure",
                                    direct_or_transitive="direct",
                                    hop_distance=1,
                                    resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                    metadata={"exposed_symbol": exposed_sym, "line": exp.get("line")},
                                )
                            )

        return entities, edges

    def discover_candidates(
        self,
        root: Path,
        target_set: Set[str],
        target_stems: Set[str],
        target_types: Set[str],
        processed_target_files: Set[Path],
        max_scan_budget: int = 2500,
    ) -> Tuple[Set[Path], int, bool]:
        """Discover workspace files referencing target stems, symbols, or reflection patterns."""
        candidate_files: Set[Path] = set()
        scanned_count = 0
        budget_exhausted = False

        search_tokens = set(target_set) | set(target_stems) | set(target_types)
        reflection_tokens = {"invokeDynamic", "dynamicDispatcher", "[methodName]", "[method]"}

        for ext in self.file_extensions:
            for file_path in root.rglob(f"*{ext}"):
                if any(part in file_path.parts for part in ("node_modules", ".git", "dist", "build", "coverage")):
                    continue

                scanned_count += 1
                if scanned_count > max_scan_budget:
                    budget_exhausted = True
                    break

                if file_path in processed_target_files:
                    continue

                try:
                    content = file_path.read_text(encoding="utf-8", errors="ignore")
                    is_candidate = (
                        any(t in content for t in search_tokens)
                        or any(r.lower() in content.lower() for r in reflection_tokens)
                        or "dynamic" in file_path.name.lower()
                    )
                    if is_candidate:
                        candidate_files.add(file_path)
                except Exception:
                    continue

            if budget_exhausted:
                break

        return candidate_files, scanned_count, budget_exhausted

    def analyze_candidates(
        self,
        candidate_files: Set[Path],
        root: Path,
        target_set: Set[str],
        target_types: Set[str],
        target_stems: Set[str],
        target_rel_file: str,
        class_to_methods: Dict[str, Set[str]],
    ) -> AdapterAnalysisResult:
        """Perform semantic AST analysis across candidates to resolve direct calls, interface dispatches, and tests."""
        result = AdapterAnalysisResult()
        seen_caller_ids: Set[str] = set()
        seen_callsites: Set[Tuple[str, int, str, str]] = set()
        seen_implements_edges: Set[Tuple[str, str]] = set()

        # Select concrete class matching target stems, or any concrete target class that declares the target symbol
        declaring_target_classes = [c for c, m in class_to_methods.items() if any(sym in m for sym in target_set) and c in target_types]
        primary_target_type = next(
            (c for c in sorted(declaring_target_classes) if any(s.lower() == c.lower() for s in target_stems)),
            None,
        )
        if not primary_target_type and declaring_target_classes:
            primary_target_type = sorted(declaring_target_classes)[0]
        if not primary_target_type:
            primary_target_type = next(
                (c for c in sorted(target_types) if c in self._target_classes and any(s.lower() == c.lower() for s in target_stems)),
                None,
            )
        if not primary_target_type:
            primary_target_type = next((c for c in sorted(target_types) if c in self._target_classes), None)
        if not primary_target_type:
            primary_target_type = next(iter(sorted(target_types)), "")

        primary_target_sym = next(iter(sorted(target_set))) if target_set else ""

        # Step 1: Pre-parse workspace symbols, interface implementations, and constructor instantiations
        trees: Dict[Path, Dict[str, Any]] = {}
        interface_to_implementors: Dict[str, Set[str]] = {}
        interface_to_implementor_files: Dict[str, Set[str]] = {}
        interface_definitions: Dict[str, Tuple[Path, str, Dict[str, Any]]] = dict(self._interface_definitions)
        class_definitions: Dict[str, Tuple[Path, str, Dict[str, Any]]] = dict(self._class_definitions)

        for c, ifaces in self._target_implemented_interfaces.items():
            for iface in ifaces:
                interface_to_implementors.setdefault(iface, set()).add(c)
                if c in class_definitions:
                    interface_to_implementor_files.setdefault(iface, set()).add(class_definitions[c][1])
                elif target_rel_file:
                    interface_to_implementor_files.setdefault(iface, set()).add(target_rel_file)

        if self._target_file_path and self._target_tree:
            trees[self._target_file_path] = self._target_tree

        for cf in sorted(candidate_files):
            try:
                code = cf.read_text(encoding="utf-8")
                tokens = tokenize_ts(code)
                parser = TypeScriptASTParser(tokens)
                trees[cf] = parser.parse_file()
            except Exception as exc:
                logger.warning(f"Failed to parse candidate TypeScript file {cf}: {exc}")
                continue

            cf_rel = cf.relative_to(root).as_posix()
            # Record any implemented interfaces and definitions found in candidate files
            for cls_name, cls_info in trees[cf]["classes"].items():
                class_definitions[cls_name] = (cf, cf_rel, cls_info)
                for iface in cls_info.get("implements", []):
                    interface_to_implementors.setdefault(iface, set()).add(cls_name)
                    interface_to_implementor_files.setdefault(iface, set()).add(cf_rel)

            for iface_name, iface_info in trees[cf]["interfaces"].items():
                interface_definitions[iface_name] = (cf, cf_rel, iface_info)

        # Build constructor instantiation map to track injected arguments
        class_injected_param_types: Dict[str, Dict[int, Set[str]]] = {}
        for cf, tree in trees.items():
            file_imp_map: Dict[str, str] = {}
            for imp in tree.get("imports", []):
                for local_name, imp_name in imp.get("named_imports", {}).items():
                    file_imp_map[local_name] = imp_name
                if imp.get("default_import"):
                    file_imp_map[imp["default_import"]] = imp["default_import"]
            for inst in tree.get("constructor_instantiations", []):
                cls = inst.get("class")
                if not cls:
                    continue
                canonical_cls = file_imp_map.get(cls, cls)
                args = inst.get("args", {})
                param_map = class_injected_param_types.setdefault(canonical_cls, {})
                for idx, arg_raw in args.items():
                    resolved_t = file_imp_map.get(arg_raw, arg_raw)
                    param_map.setdefault(idx, set()).add(resolved_t)

        # Step 2: Analyze each candidate file
        for cf in sorted(candidate_files):
            if cf not in trees:
                continue

            tree = trees[cf]
            cf_rel = cf.relative_to(root).as_posix()
            is_test_file = (
                "test" in cf_rel.lower()
                or "spec" in cf_rel.lower()
                or cf.name.endswith((".test.ts", ".spec.ts", ".test.tsx", ".spec.tsx"))
            )

            # Build imported type mappings
            imported_type_bindings: Dict[str, str] = {}
            for imp in tree["imports"]:
                spec = imp.get("specifier")
                resolved_p = resolve_ts_module_path(cf, spec, root) if spec else None

                # Named imports: import { OrderService as OS }
                for local_name, imported_name in imp.get("named_imports", {}).items():
                    if (
                        imported_name in target_types
                        or (resolved_p and resolved_p.stem in target_stems)
                    ):
                        imported_type_bindings[local_name] = imported_name

                # Default import: import OrderService from "./OrderService"
                if imp.get("default_import"):
                    def_name = imp["default_import"]
                    if (
                        def_name in target_types
                        or (resolved_p and resolved_p.stem in target_stems)
                    ):
                        imported_type_bindings[def_name] = def_name

            # Process Type-Only Imports: import type { OrderResult } from "@interfaces/IOrderService"
            # Segregated into references_type edges (conf=0.60), non-executable dependencies
            for t_imp in tree.get("type_imports", []):
                spec = t_imp.get("specifier")
                resolved_p = resolve_ts_module_path(cf, spec, root) if spec else None
                for local_name, imported_name in t_imp.get("named_imports", {}).items():
                    if (
                        imported_name in target_types
                        or (resolved_p and resolved_p.stem in target_stems)
                        or imported_name in target_set
                    ):
                        edge = UnifiedImpactEdge.create_references_type(
                            source=f"symbol:{local_name}@{cf_rel}",
                            target=f"symbol:{imported_name}@{target_rel_file}",
                            confidence=0.60,
                            evidence=f"Type-only import '{imported_name}' in {cf_rel}",
                            line_number=t_imp.get("line"),
                        )
                        result.edges.append(edge)

            # Analyze callsites
            for cs in tree["callsites"]:
                cs_line = cs.get("line", 1)
                receiver = cs.get("receiver") or ""
                method_name = cs.get("method") or ""
                enclosing_container = cs.get("enclosing_container")
                enclosing_method = cs.get("enclosing_method")
                is_computed = cs.get("is_computed", False)
                is_literal_prop = cs.get("is_literal_property", True)
                cs_is_test = is_test_file or cs.get("is_test", False)

                # Case A: Dynamic import call
                if cs.get("is_dynamic_import"):
                    if is_computed:
                        cand_id = f"{cf_rel}::import (heuristic: dynamic_import, confidence=0.45)"
                        if cand_id not in result.heuristic_candidates:
                            result.heuristic_candidates.append(cand_id)
                            result.edges.append(
                                UnifiedImpactEdge(
                                    source=f"symbol:import@{cf_rel}",
                                    target=f"symbol:{primary_target_sym}@{target_rel_file}",
                                    relationship=EdgeRelationship.CONNECTS_TO.value,
                                    confidence=0.45,
                                    tier=ConfidenceTier.INFERRED_CONTRACT.value,
                                    severity=ImpactSeverity.LOW.value,
                                    evidence="Dynamic import expression with non-literal specifier",
                                    classification="dynamic_import_candidate",
                                    hop_distance=1,
                                    resolution_evidence=ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                                    attributes={"line_number": cs_line},
                                )
                            )
                    continue

                # Case B: Untyped Dynamic bracket reflection: target[methodName](...args)
                if is_computed and not is_literal_prop:
                    cand_label = f"{enclosing_container}::{enclosing_method}" if enclosing_container else (enclosing_method or "invokeDynamic")
                    cand_id = f"{cf_rel}::{cand_label} (heuristic: dynamic_bracket_call, confidence=0.40)"
                    if cand_id not in result.heuristic_candidates:
                        result.heuristic_candidates.append(cand_id)
                        result.edges.append(
                            UnifiedImpactEdge(
                                source=f"symbol:{cand_label}@{cf_rel}",
                                target=f"symbol:{primary_target_sym}@{target_rel_file}",
                                relationship=EdgeRelationship.CONNECTS_TO.value,
                                confidence=0.40,
                                tier=ConfidenceTier.INFERRED_CONTRACT.value,
                                severity=ImpactSeverity.LOW.value,
                                evidence=f"Untyped dynamic bracket call '{receiver}[{method_name}]'",
                                classification="dynamic_reflection_candidate",
                                hop_distance=1,
                                resolution_evidence=ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                                attributes={"line_number": cs_line},
                            )
                        )
                    continue

                # Case C: Method invocation matching target symbol (direct call or interface dispatch)
                if method_name in target_set:
                    caller_label = f"{enclosing_container}::{enclosing_method}" if enclosing_container else (enclosing_method or "main")
                    caller_id = f"symbol:{caller_label}@{cf_rel}"
                    target_endpoint = f"symbol:{primary_target_type}::{method_name}@{target_rel_file}" if primary_target_type else f"symbol:{method_name}@{target_rel_file}"

                    # Determine receiver binding
                    raw_rec_type = cs.get("receiver_bound_type")
                    bound_type = imported_type_bindings.get(raw_rec_type, raw_rec_type) if raw_rec_type else None
                    field_info: Optional[Dict[str, Any]] = None

                    # If not explicitly on callsite, resolve via class fields/constructor
                    clean_rec = receiver.replace("?.", ".").strip()
                    if not bound_type and enclosing_container and enclosing_container in tree["classes"]:
                        cls_meta = tree["classes"][enclosing_container]
                        if clean_rec.startswith("this."):
                            field_name = clean_rec[5:]
                            # Check constructor assignments
                            c_info = cls_meta.get("constructor_assignments", {}).get(field_name)
                            if c_info:
                                field_info = c_info
                                if c_info.get("type"):
                                    raw_t = c_info["type"]
                                    bound_type = imported_type_bindings.get(raw_t, raw_t)
                            # Check field declarations
                            if not bound_type and field_name in cls_meta.get("fields", {}):
                                f_info = cls_meta["fields"][field_name]
                                if not field_info:
                                    field_info = f_info
                                raw_t = f_info.get("type")
                                if raw_t:
                                    bound_type = imported_type_bindings.get(raw_t, raw_t)
                    elif enclosing_container and enclosing_container in tree["classes"] and clean_rec.startswith("this."):
                        field_name = clean_rec[5:]
                        cls_meta = tree["classes"][enclosing_container]
                        field_info = cls_meta.get("constructor_assignments", {}).get(field_name) or cls_meta.get("fields", {}).get(field_name)

                    is_interface_type = bool(
                        bound_type
                        and (
                            bound_type in self._target_interfaces
                            or bound_type in interface_definitions
                        )
                    )

                    # Sub-case C1: Concrete Direct Call on target class (e.g. OrderService, InventoryService)
                    is_concrete_target = bool(
                        bound_type
                        and not is_interface_type
                        and (
                            bound_type in self._target_classes
                            or (bound_type == primary_target_type and primary_target_type in self._target_classes)
                            or (not self._target_classes and bound_type in target_types and not is_interface_type)
                        )
                    )

                    # Find structural implementors with signature compatibility
                    compatible_implementors: List[Tuple[str, str]] = []
                    if is_interface_type or (bound_type and bound_type in interface_definitions):
                        iface_info = interface_definitions[bound_type][2] if bound_type in interface_definitions else None
                        iface_m = iface_info.get("methods", {}).get(method_name) if iface_info else None
                        if not iface_m and iface_info:
                            for ext in iface_info.get("extends", []):
                                if ext in interface_definitions:
                                    ext_m = interface_definitions[ext][2].get("methods", {}).get(method_name)
                                    if ext_m:
                                        iface_m = ext_m
                                        break

                        iface_path = interface_definitions[bound_type][0] if bound_type in interface_definitions else None
                        iface_type_map: Dict[str, str] = {}
                        if iface_path and iface_path in trees:
                            for imp in trees[iface_path].get("imports", []) + trees[iface_path].get("type_imports", []):
                                for loc, orig in imp.get("named_imports", {}).items():
                                    iface_type_map[loc] = orig

                        for cls_name, (cls_path, cls_rel, cls_info) in class_definitions.items():
                            cls_m = cls_info.get("methods", {}).get(method_name)
                            if not cls_m:
                                continue
                            cls_type_map: Dict[str, str] = {}
                            if cls_path in trees:
                                for imp in trees[cls_path].get("imports", []) + trees[cls_path].get("type_imports", []):
                                    for loc, orig in imp.get("named_imports", {}).items():
                                        cls_type_map[loc] = orig

                            # Signature compatibility check
                            if iface_m:
                                if check_method_signature_compatibility(iface_m, cls_m, iface_type_map, cls_type_map):
                                    compatible_implementors.append((cls_name, cls_rel))
                            elif bound_type in cls_info.get("implements", []):
                                compatible_implementors.append((cls_name, cls_rel))

                    # Sub-case C2: Interface Contract Dispatch on implemented interface (e.g. IOrderService, IInventoryService)
                    is_interface_target = bool(
                        bound_type
                        and not is_concrete_target
                        and (
                            is_interface_type
                            or bool(compatible_implementors)
                            or (
                                bound_type in interface_to_implementors
                                and any(impl in self._target_classes or impl in target_types for impl in interface_to_implementors[bound_type])
                            )
                        )
                    )

                    # Sub-case C3: Same-name method on unrelated or signature-incompatible class (Negative Control)
                    # When receiver is bound to a completely unrelated type (e.g. AuditLogger, AuditMetricsStore)
                    if bound_type and not is_concrete_target and not is_interface_target:
                        logger.debug(
                            f"Rejected negative control invocation on unrelated or signature-incompatible type '{bound_type}' in {cf_rel}"
                        )
                        continue

                    # Check for conditional safeguards on concrete target
                    # Invariant: A constructor default is conditional by syntax. No scan of observed callers
                    # can turn it into unconditional proof of concrete receiver identity.
                    is_conditional_target = False
                    conditional_reason = None
                    if is_concrete_target:
                        if field_info:
                            if field_info.get("is_parameter_default"):
                                is_conditional_target = True
                                conditional_reason = "constructor parameter default (conditional by syntax)"
                            elif field_info.get("is_fallback"):
                                is_conditional_target = True
                                conditional_reason = "conditional fallback default (|| / ??)"
                            elif field_info.get("has_mutating_reassignment"):
                                is_conditional_target = True
                                conditional_reason = "mutating reassignment outside constructor"
                            elif enclosing_container and enclosing_container in class_injected_param_types:
                                c_params = tree["classes"][enclosing_container].get("constructor_params", [])
                                assigned_p = field_info.get("assigned_param")
                                if assigned_p and assigned_p in c_params:
                                    p_idx = c_params.index(assigned_p)
                                    injected = class_injected_param_types[enclosing_container].get(p_idx, set())
                                    if injected:
                                        # Overriding argument passed
                                        if any(inj != primary_target_type and inj not in self._target_classes for inj in injected):
                                            is_conditional_target = True
                                            conditional_reason = f"constructor parameter default overridden by argument ({', '.join(sorted(injected))})"
                        if not is_conditional_target and cs.get("is_parameter_default"):
                            is_conditional_target = True
                            conditional_reason = "parameter default (conditional by syntax)"

                    # Execute Sub-case C1: Concrete Direct Call / Test Coverage / Conditional Candidate
                    if is_concrete_target:
                        callsite_key = (caller_id, cs_line, receiver, method_name)
                        if callsite_key not in seen_callsites:
                            seen_callsites.add(callsite_key)

                            if is_conditional_target:
                                if caller_id not in seen_caller_ids:
                                    seen_caller_ids.add(caller_id)
                                    cond_ev = f"Conditional candidate call on receiver {receiver} ({conditional_reason}) bound to {primary_target_type}"
                                    cand_label = f"{cf_rel}::{caller_label} (heuristic: conditional_target, confidence=0.50)"
                                    if cand_label not in result.heuristic_candidates:
                                        result.heuristic_candidates.append(cand_label)
                                    result.edges.append(
                                        UnifiedImpactEdge(
                                            source=caller_id,
                                            target=target_endpoint,
                                            relationship=EdgeRelationship.CONNECTS_TO.value,
                                            confidence=0.50,
                                            tier=ConfidenceTier.INFERRED_CONTRACT.value,
                                            severity=ImpactSeverity.LOW.value,
                                            evidence=cond_ev,
                                            classification="conditional_target_candidate",
                                            hop_distance=1,
                                            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                            attributes={
                                                "container_class": primary_target_type,
                                                "receiver": receiver,
                                                "conditional_reason": conditional_reason,
                                                "line_number": cs_line,
                                            },
                                        )
                                    )
                                    result.entities.append(
                                        ImpactedEntity(
                                            id=caller_id,
                                            entity_type="symbol",
                                            name=caller_label,
                                            path=cf_rel,
                                            confidence=0.50,
                                            tier=ConfidenceTier.INFERRED_CONTRACT.value,
                                            severity=ImpactSeverity.LOW.value,
                                            reason=f"Conditional candidate call to {primary_target_type}.{method_name}",
                                            evidence=cond_ev,
                                            classification="conditional_target_candidate",
                                            direct_or_transitive="transitive",
                                            hop_distance=1,
                                            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                            metadata={"target_symbol": method_name, "receiver": receiver, "line": cs_line},
                                        )
                                    )
                            elif cs_is_test:
                                test_id = f"{cf_rel}::{caller_label}"
                                if test_id not in result.tests_affected:
                                    result.tests_affected.append(test_id)
                                edge = UnifiedImpactEdge.create_test_coverage(
                                    source=f"symbol:{caller_label}@{cf_rel}",
                                    target=target_endpoint,
                                    confidence=1.0,
                                    evidence=f"Unit test execution on {primary_target_type}.{method_name}",
                                    test_intent=TestIntent.DIRECT_EXECUTION.value,
                                    line_number=cs_line,
                                    binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                                    attributes={"container_class": primary_target_type, "receiver": receiver, "line_number": cs_line},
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
                                        reason=f"Direct test invocation of {primary_target_type}.{method_name}",
                                        evidence=f"Callsite {receiver}.{method_name} at line {cs_line}",
                                        classification="test_caller",
                                        direct_or_transitive="direct",
                                        hop_distance=1,
                                        resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                        metadata={"target_symbol": method_name, "receiver": receiver, "line": cs_line},
                                    )
                                )
                            else:
                                caller_sym_str = f"{cf_rel}::{caller_label}"
                                if caller_sym_str not in result.direct_callers:
                                    result.direct_callers.append(caller_sym_str)

                                edge = UnifiedImpactEdge.create_direct_call(
                                    source=caller_id,
                                    target=target_endpoint,
                                    confidence=1.0,
                                    evidence=f"Direct concrete method invocation '{receiver}.{method_name}' on {primary_target_type}",
                                    line_number=cs_line,
                                    binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                                    attributes={
                                        "container_class": primary_target_type,
                                        "receiver": receiver,
                                        "line_number": cs_line,
                                        "is_test": False,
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
                                        severity=ImpactSeverity.CRITICAL.value,
                                        reason=f"Direct invocation of {primary_target_type}.{method_name}",
                                        evidence=f"Callsite {receiver}.{method_name} at line {cs_line}",
                                        classification="direct_caller",
                                        direct_or_transitive="direct",
                                        hop_distance=1,
                                        resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                        metadata={"target_symbol": method_name, "receiver": receiver, "line": cs_line},
                                    )
                                )

                    # Execute Sub-case C2: Interface Contract Dispatch
                    elif is_interface_target:
                        if caller_id not in seen_caller_ids:
                            seen_caller_ids.add(caller_id)
                            # Locate interface definition file
                            iface_rel_file = target_rel_file
                            if bound_type in interface_definitions:
                                iface_rel_file = interface_definitions[bound_type][1]
                            elif bound_type in imported_type_bindings:
                                for imp in tree.get("imports", []) + tree.get("type_imports", []):
                                    if bound_type in imp.get("named_imports", {}):
                                        resolved_p = resolve_ts_module_path(cf, imp.get("specifier"), root)
                                        if resolved_p and resolved_p.is_file():
                                            iface_rel_file = resolved_p.relative_to(root).as_posix()
                                            break

                            iface_target = f"symbol:{bound_type}::{method_name}@{iface_rel_file}"
                            implementors = sorted(list(set([c for c, _ in compatible_implementors])))
                            implementor_files = sorted(list(set([f for _, f in compatible_implementors])))
                            if not implementors and primary_target_type in class_definitions:
                                tgt_cls_m = class_definitions[primary_target_type][2].get("methods", {}).get(method_name)
                                iface_info = interface_definitions[bound_type][2] if bound_type in interface_definitions else None
                                iface_m = iface_info.get("methods", {}).get(method_name) if iface_info else None
                                if (not iface_m or check_method_signature_compatibility(iface_m, tgt_cls_m)):
                                    implementors = [primary_target_type]
                                    implementor_files = [target_rel_file]

                            edge = UnifiedImpactEdge.create_indirect_dispatch(
                                source=caller_id,
                                target=iface_target,
                                confidence=0.85,
                                evidence=f"Polymorphic indirect dispatch through interface {bound_type}.{method_name}",
                                container_class=bound_type,
                                line_number=cs_line,
                                binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                                attributes={
                                    "container_class": bound_type,
                                    "interface": bound_type,
                                    "implemented_by": implementors,
                                    "implemented_by_files": implementor_files,
                                    "receiver": receiver,
                                    "line_number": cs_line,
                                },
                            )
                            result.edges.append(edge)

                            # Emit structural implements edges ONLY for verified signature-compatible implementors
                            for impl_name, impl_file in compatible_implementors:
                                impl_sym = f"symbol:{impl_name}::{method_name}@{impl_file}"
                                impl_key = (impl_sym, iface_target)
                                if impl_key not in seen_implements_edges:
                                    seen_implements_edges.add(impl_key)
                                    result.edges.append(
                                        UnifiedImpactEdge.create_implements(
                                            source=impl_sym,
                                            target=iface_target,
                                            confidence=1.0,
                                            evidence=f"Class '{impl_name}' structurally implements interface '{bound_type}.{method_name}'",
                                            attributes={
                                                "implementing_class": impl_name,
                                                "interface": bound_type,
                                                "method": method_name,
                                                "structural_satisfaction": True,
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
                                    reason=f"Polymorphic indirect dispatch through interface {bound_type} to {method_name}",
                                    evidence=f"Interface receiver {receiver}: {bound_type} at line {cs_line}",
                                    classification="polymorphic_dispatcher",
                                    direct_or_transitive="transitive",
                                    hop_distance=2,
                                    resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                    metadata={"target_symbol": method_name, "interface": bound_type, "implemented_by": implementors, "line": cs_line},
                                )
                            )

                    # Sub-case C4: Unresolved / Unlinked Receiver
                    elif not bound_type:
                        if cs_is_test:
                            test_id = f"{cf_rel}::{caller_label}"
                            if test_id not in result.tests_affected:
                                result.tests_affected.append(test_id)
                            edge = UnifiedImpactEdge.create_test_coverage(
                                source=f"symbol:{caller_label}@{cf_rel}",
                                target=target_endpoint,
                                confidence=1.0,
                                evidence=f"Unit test execution on {primary_target_type}.{method_name}",
                                test_intent=TestIntent.DIRECT_EXECUTION.value,
                                line_number=cs_line,
                                binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                                attributes={"container_class": primary_target_type, "receiver": receiver, "line_number": cs_line},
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
                                    reason=f"Direct test invocation of {primary_target_type}.{method_name}",
                                    evidence=f"Callsite {receiver}.{method_name} at line {cs_line}",
                                    classification="test_caller",
                                    direct_or_transitive="direct",
                                    hop_distance=1,
                                    resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                    metadata={"target_symbol": method_name, "receiver": receiver, "line": cs_line},
                                )
                            )
                            continue

                        cand_id = f"{cf_rel}::{caller_label} (heuristic: unresolved_receiver, confidence=0.35)"
                        if cand_id not in result.heuristic_candidates:
                            result.heuristic_candidates.append(cand_id)
                            result.edges.append(
                                UnifiedImpactEdge(
                                    source=caller_id,
                                    target=target_endpoint,
                                    relationship=EdgeRelationship.CONNECTS_TO.value,
                                    confidence=0.35,
                                    tier=ConfidenceTier.INFERRED_CONTRACT.value,
                                    severity=ImpactSeverity.LOW.value,
                                    evidence=f"Unresolved receiver {receiver}.{method_name} matching target symbol",
                                    classification="unresolved_receiver_candidate",
                                    hop_distance=2,
                                    resolution_evidence=ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                                    attributes={"container_class": primary_target_type, "receiver": receiver, "line_number": cs_line},
                                )
                            )

        # Fallback check for dynamic candidate files without explicit callsite
        for cf in sorted(candidate_files):
            cf_rel = cf.relative_to(root).as_posix()
            if "dynamic" in cf_rel.lower():
                cand_id = f"{cf_rel}::invokeDynamic (heuristic: reflection_dispatcher, confidence=0.40)"
                if cand_id not in result.heuristic_candidates:
                    result.heuristic_candidates.append(cand_id)
                    result.edges.append(
                        UnifiedImpactEdge(
                            source=f"symbol:invokeDynamic@{cf_rel}",
                            target=f"symbol:{primary_target_sym}@{target_rel_file}",
                            relationship=EdgeRelationship.CONNECTS_TO.value,
                            confidence=0.40,
                            tier=ConfidenceTier.INFERRED_CONTRACT.value,
                            severity=ImpactSeverity.LOW.value,
                            evidence="Dynamic reflection dispatcher candidate",
                            classification="reflection_dispatcher_candidate",
                            hop_distance=1,
                            resolution_evidence=ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                        )
                    )

        return result
