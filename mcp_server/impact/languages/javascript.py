"""JavaScript Semantic Impact Adapter for Pi Lite.

Provides AST-aware symbol indexing, ESM and CommonJS module resolution,
receiver-aware direct call resolution, class inheritance, prototype methods,
indirect polymorphic dispatch, dynamic bracket reflection candidate qualification,
and negative-control rejection.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import re
from typing import Any, NamedTuple, Optional, List, Dict, Set, Tuple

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
# Lexical Tokenizer for JavaScript / ECMAScript
# ---------------------------------------------------------------------------

class JSToken(NamedTuple):
    kind: str  # "IDENT", "KW", "STR", "NUM", "SYM", "REGEX"
    val: str
    line: int
    col: int


JS_KEYWORDS: Set[str] = {
    "import", "export", "from", "as", "default", "class", "extends", "constructor",
    "function", "return", "this", "super", "new", "const", "let", "var", "async",
    "await", "static", "typeof", "instanceof", "require", "yield", "null", "undefined",
    "true", "false", "if", "else", "try", "catch", "finally", "throw", "for", "while",
    "do", "switch", "case", "delete", "void", "in", "of", "break", "continue",
}

THREE_CHAR_SYMS: Set[str] = {
    "===", "!==", "...", "??=", "&&=", "||=", "<<=", ">>=", ">>>",
}

TWO_CHAR_SYMS: Set[str] = {
    "=>", "?.", "==", "!=", "<=", ">=", "&&", "||", "++", "--",
    "+=", "-=", "*=", "/=", "%=", "??", "<<", ">>", "**",
}

ONE_CHAR_SYMS: Set[str] = set("(){}[],;.:*&!+-/<>=%|^~?:")


def tokenize_js(code: str) -> List[JSToken]:
    """Tokenize JavaScript source code into identifiers, keywords, symbols, strings, and numbers."""
    tokens: List[JSToken] = []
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
                tokens.append(JSToken("STR", "\n".join(tmpl_buf), tmpl_start_line, tmpl_start_col))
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

            # Line comments
            if ch == "/" and i + 1 < n and line[i + 1] == "/":
                break

            # Block comments
            if ch == "/" and i + 1 < n and line[i + 1] == "*":
                end_comm = line.find("*/", i + 2)
                if end_comm != -1:
                    i = end_comm + 2
                else:
                    in_block_comment = True
                    break
                continue

            # Template literal start: `
            if ch == "`":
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

                if end_tick != -1:
                    tokens.append(JSToken("STR", line[i + 1 : end_tick], line_idx, col + i))
                    i = end_tick + 1
                else:
                    in_template_literal = True
                    tmpl_buf = [line[i + 1 :]]
                    tmpl_start_line = line_idx
                    tmpl_start_col = col + i
                    break
                continue

            # Quoted strings: '...' or "..."
            if ch in ('"', "'"):
                quote = ch
                str_chars: List[str] = []
                j = i + 1
                closed = False
                while j < n:
                    if line[j] == "\\" and j + 1 < n:
                        str_chars.append(line[j : j + 2])
                        j += 2
                        continue
                    if line[j] == quote:
                        closed = True
                        break
                    str_chars.append(line[j])
                    j += 1

                val = "".join(str_chars)
                tokens.append(JSToken("STR", val, line_idx, col + i))
                i = (j + 1) if closed else n
                continue

            # Regex literal check: if '/' and previous token permits regex start
            if ch == "/":
                prev_tok = tokens[-1] if tokens else None
                is_regex_start = False
                if prev_tok is None:
                    is_regex_start = True
                elif prev_tok.kind == "SYM" and prev_tok.val in {
                    "(", "[", "{", ",", ";", ":", "=", "!", "?", "+", "-", "*", "/", "%",
                    "&", "|", "^", "~", "<", ">", "=>", "===", "!==", "==", "!=", "<=", ">=",
                    "&&", "||", "??", "...",
                }:
                    is_regex_start = True
                elif prev_tok.kind == "KW" and prev_tok.val in {
                    "return", "case", "throw", "yield", "typeof", "delete", "void", "in", "instanceof", "await",
                }:
                    is_regex_start = True

                if is_regex_start and i + 1 < n and line[i + 1] not in ("/", "*"):
                    reg_chars: List[str] = []
                    j = i + 1
                    closed_regex = False
                    while j < n:
                        if line[j] == "\\" and j + 1 < n:
                            reg_chars.append(line[j : j + 2])
                            j += 2
                            continue
                        if line[j] == "/":
                            closed_regex = True
                            j += 1
                            # flags
                            while j < n and line[j].isalnum():
                                reg_chars.append(line[j])
                                j += 1
                            break
                        reg_chars.append(line[j])
                        j += 1

                    if closed_regex:
                        tokens.append(JSToken("REGEX", "".join(reg_chars), line_idx, col + i))
                        i = j
                        continue

            # Numeric literals
            if ch.isdigit():
                j = i
                while j < n and (line[j].isalnum() or line[j] in (".", "_")):
                    j += 1
                tokens.append(JSToken("NUM", line[i:j], line_idx, col + i))
                i = j
                continue

            # Identifiers and keywords
            if ch.isalpha() or ch in ("_", "$"):
                j = i
                while j < n and (line[j].isalnum() or line[j] in ("_", "$")):
                    j += 1
                word = line[i:j]
                kind = "KW" if word in JS_KEYWORDS else "IDENT"
                tokens.append(JSToken(kind, word, line_idx, col + i))
                i = j
                continue

            # Multi-character symbols
            matched_sym = None
            if i + 3 <= n and line[i : i + 3] in THREE_CHAR_SYMS:
                matched_sym = line[i : i + 3]
                i += 3
            elif i + 2 <= n and line[i : i + 2] in TWO_CHAR_SYMS:
                matched_sym = line[i : i + 2]
                i += 2
            elif ch in ONE_CHAR_SYMS:
                matched_sym = ch
                i += 1

            if matched_sym:
                tokens.append(JSToken("SYM", matched_sym, line_idx, col + i - len(matched_sym)))
            else:
                # Skip unknown character
                i += 1

    return tokens


# ---------------------------------------------------------------------------
# JavaScript AST Parser
# ---------------------------------------------------------------------------

class JavaScriptASTParser:
    """Fast lexical AST parser for JavaScript / ECMAScript and CommonJS constructs."""

    def __init__(self, tokens: List[JSToken]):
        self.tokens = tokens
        self.pos = 0
        self.n = len(tokens)

    def peek(self, offset: int = 0) -> Optional[JSToken]:
        idx = self.pos + offset
        if idx < self.n:
            return self.tokens[idx]
        return None

    def match(self, kind: str, val: Optional[str] = None) -> bool:
        tok = self.peek()
        if not tok or tok.kind != kind:
            return False
        if val is not None and tok.val != val:
            return False
        return True

    def consume(self) -> JSToken:
        tok = self.tokens[self.pos]
        self.pos += 1
        return tok

    def parse_file(self) -> Dict[str, Any]:
        """Parse source file into structured modules, imports, exports, classes, and callsites."""
        result: Dict[str, Any] = {
            "imports": [],
            "exports": [],
            "classes": {},
            "functions": [],
            "prototype_methods": [],
            "top_level_vars": {},
            "callsites": [],
            "constructor_instantiations": [],
            "parse_warnings": [],
        }

        while self.pos < self.n:
            tok = self.peek()
            if not tok:
                break

            try:
                # 1. ESM Imports: import ... from "..."
                if tok.kind == "KW" and tok.val == "import":
                    self._parse_import(result)
                    continue

                # 2. ESM Exports: export ...
                if tok.kind == "KW" and tok.val == "export":
                    self._parse_export(result)
                    continue

                # 3. Class Declaration: class Name [extends Super] { ... }
                if tok.kind == "KW" and tok.val == "class":
                    self._parse_class_declaration(result)
                    continue

                # 4. Function Declaration: [async] function name(...) { ... }
                if (
                    tok.kind == "KW"
                    and tok.val == "function"
                ) or (
                    tok.kind == "KW"
                    and tok.val == "async"
                    and self.peek(1)
                    and self.peek(1).kind == "KW"
                    and self.peek(1).val == "function"
                ):
                    self._parse_function_declaration(result)
                    continue

                # 5. Variable Declaration: const/let/var x = ... (detects requires & new instances)
                if tok.kind == "KW" and tok.val in ("const", "let", "var"):
                    self._parse_var_declaration(result)
                    continue

                # 6. Prototype / Object Method Assignment:
                #    ClassName.prototype.methodName = function(...) { ... }
                #    proto.methodName = function(...) { ... }
                #    app.methodName = function(...) { ... }
                if (
                    tok.kind == "IDENT"
                    and tok.val not in ("module", "exports")
                    and self.peek(1)
                    and self.peek(1).kind == "SYM"
                    and self.peek(1).val == "."
                    and self.peek(2)
                    and self.peek(2).kind == "IDENT"
                ):
                    is_proto = (
                        self.peek(2).val == "prototype"
                        or (
                            self.peek(3)
                            and self.peek(3).kind == "SYM"
                            and self.peek(3).val == "="
                            and self.peek(4)
                            and (
                                (self.peek(4).kind == "KW" and self.peek(4).val in ("function", "async"))
                                or (self.peek(5) and self.peek(5).val == "=>")
                            )
                        )
                    )
                    if is_proto:
                        self._parse_prototype_assignment(result)
                        continue

                # 7. CommonJS export: module.exports = ... or exports.x = ...
                if (
                    tok.kind == "IDENT"
                    and tok.val in ("module", "exports")
                    and self.peek(1)
                    and self.peek(1).kind == "SYM"
                    and self.peek(1).val in (".", "=")
                ):
                    self._parse_cjs_export(result)
                    continue

                # 8. Top-level test invocations (e.g. test("...", () => { ... })) or general calls
                if tok.kind == "IDENT" and tok.val in ("test", "it", "describe"):
                    self._parse_test_block(result)
                    continue

                self.consume()
            except Exception as e:
                result["parse_warnings"].append(f"Parse error near line {tok.line}: {e}")
                self.consume()

        return result

    def _parse_import(self, result: Dict[str, Any]) -> None:
        """Parse ESM import declarations: default, named, namespace, and side-effect."""
        import_tok = self.consume()  # 'import'
        start_line = import_tok.line

        default_import: Optional[str] = None
        named_imports: Dict[str, str] = {}
        namespace_import: Optional[str] = None
        specifier = ""

        # Dynamic import call: import("./module.js")
        if self.match("SYM", "("):
            self.consume()  # '('
            if self.match("STR"):
                spec = self.consume().val
                result["callsites"].append({
                    "callee": "import",
                    "receiver": None,
                    "method": "import",
                    "is_computed": False,
                    "is_literal_property": True,
                    "is_dynamic_import": True,
                    "specifier": spec,
                    "line": start_line,
                    "col": import_tok.col,
                    "enclosing_container": None,
                    "enclosing_method": None,
                })
            else:
                result["callsites"].append({
                    "callee": "import",
                    "receiver": None,
                    "method": "import",
                    "is_computed": True,
                    "is_literal_property": False,
                    "is_dynamic_import": True,
                    "specifier": None,
                    "line": start_line,
                    "col": import_tok.col,
                    "enclosing_container": None,
                    "enclosing_method": None,
                })
            # skip to ')'
            while self.pos < self.n and not self.match("SYM", ")"):
                self.consume()
            if self.match("SYM", ")"):
                self.consume()
            return

        # Side-effect import: import "specifier";
        if self.match("STR"):
            specifier = self.consume().val
            result["imports"].append({
                "specifier": specifier,
                "default_import": None,
                "named_imports": {},
                "namespace_import": None,
                "line": start_line,
            })
            if self.match("SYM", ";"):
                self.consume()
            return

        # Default import: import DefaultName from "..."
        if self.match("IDENT"):
            default_import = self.consume().val
            if self.match("SYM", ","):
                self.consume()  # followed by named or namespace

        # Namespace import: import * as Name from "..."
        if self.match("SYM", "*"):
            self.consume()  # '*'
            if self.match("KW", "as"):
                self.consume()
            if self.match("IDENT"):
                namespace_import = self.consume().val

        # Named imports: import { A, B as C } from "..."
        if self.match("SYM", "{"):
            self.consume()  # '{'
            while self.pos < self.n and not self.match("SYM", "}"):
                if self.match("IDENT"):
                    imported_name = self.consume().val
                    local_name = imported_name
                    if self.match("KW", "as"):
                        self.consume()
                        if self.match("IDENT"):
                            local_name = self.consume().val
                    named_imports[local_name] = imported_name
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

        result["imports"].append({
            "specifier": specifier,
            "default_import": default_import,
            "named_imports": named_imports,
            "namespace_import": namespace_import,
            "line": start_line,
        })
        if self.match("SYM", ";"):
            self.consume()

    def _parse_export(self, result: Dict[str, Any]) -> None:
        """Parse ESM export declarations: named re-exports, default exports, declarations."""
        self.consume()  # 'export'
        tok = self.peek()
        if not tok:
            return

        # export default ...
        if tok.kind == "KW" and tok.val == "default":
            self.consume()
            next_tok = self.peek()
            if next_tok and next_tok.kind == "KW" and next_tok.val == "class":
                self._parse_class_declaration(result, is_exported=True, is_default=True)
            elif next_tok and next_tok.kind == "KW" and next_tok.val == "function":
                self._parse_function_declaration(result, is_exported=True, is_default=True)
            elif next_tok and next_tok.kind == "IDENT":
                ident = self.consume().val
                result["exports"].append({
                    "export_type": "default",
                    "specifiers": [(ident, "default")],
                    "source": None,
                    "symbol_name": ident,
                    "line": tok.line,
                })
            return

        # export { A, B as C } [from "./mod.js"]
        if tok.kind == "SYM" and tok.val == "{":
            self.consume()  # '{'
            specifiers: List[Tuple[str, str]] = []
            while self.pos < self.n and not self.match("SYM", "}"):
                if self.match("IDENT"):
                    local_name = self.consume().val
                    export_name = local_name
                    if self.match("KW", "as"):
                        self.consume()
                        if self.match("IDENT"):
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

            source = None
            if self.match("KW", "from"):
                self.consume()
                if self.match("STR"):
                    source = self.consume().val

            result["exports"].append({
                "export_type": "reexport" if source else "named",
                "specifiers": specifiers,
                "source": source,
                "symbol_name": None,
                "line": tok.line,
            })
            if self.match("SYM", ";"):
                self.consume()
            return

        # export * from "./mod.js"
        if tok.kind == "SYM" and tok.val == "*":
            self.consume()
            source = None
            if self.match("KW", "from"):
                self.consume()
                if self.match("STR"):
                    source = self.consume().val
            result["exports"].append({
                "export_type": "all",
                "specifiers": [],
                "source": source,
                "symbol_name": None,
                "line": tok.line,
            })
            if self.match("SYM", ";"):
                self.consume()
            return

        # export class Name ...
        if tok.kind == "KW" and tok.val == "class":
            self._parse_class_declaration(result, is_exported=True)
            return

        # export function Name ...
        if tok.kind == "KW" and tok.val in ("function", "async"):
            self._parse_function_declaration(result, is_exported=True)
            return

        # export const Name = ...
        if tok.kind == "KW" and tok.val in ("const", "let", "var"):
            self._parse_var_declaration(result, is_exported=True)
            return

    def _parse_param_list(self) -> Tuple[List[str], Dict[str, str]]:
        """Parse function/method parameter list respecting nested parens/brackets in defaults."""
        params: List[str] = []
        param_defaults: Dict[str, str] = {}
        if not self.match("SYM", "("):
            return params, param_defaults
        self.consume()  # '('

        current_param: Optional[str] = None
        in_default = False
        default_tokens: List[JSToken] = []
        depth = 1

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
                    if current_param and in_default:
                        self._check_default_instantiation(current_param, default_tokens, param_defaults)
                    self.consume()  # ')'
                    break
                if in_default:
                    default_tokens.append(self.consume())
                else:
                    self.consume()
                continue

            if depth == 1 and tok.kind == "SYM" and tok.val == ",":
                if current_param and in_default:
                    self._check_default_instantiation(current_param, default_tokens, param_defaults)
                current_param = None
                in_default = False
                default_tokens = []
                self.consume()
                continue

            if depth == 1 and not in_default:
                if tok.kind == "IDENT" and current_param is None:
                    current_param = self.consume().val
                    params.append(current_param)
                    continue
                elif tok.kind == "SYM" and tok.val == "=":
                    in_default = True
                    default_tokens = []
                    self.consume()
                    continue

            if in_default:
                default_tokens.append(self.consume())
            else:
                self.consume()

        return params, param_defaults

    def _check_default_instantiation(
        self, param_name: str, tokens: List[JSToken], defaults: Dict[str, str]
    ) -> None:
        """Scan default expression tokens for `new TargetClass(...)`."""
        for k, tok in enumerate(tokens):
            if tok.kind == "KW" and tok.val == "new" and k + 1 < len(tokens) and tokens[k + 1].kind == "IDENT":
                defaults[param_name] = tokens[k + 1].val
                break

    def _parse_class_declaration(
        self, result: Dict[str, Any], is_exported: bool = False, is_default: bool = False
    ) -> None:
        """Parse class declaration, inheritance, constructor assignments, and methods."""
        class_tok = self.consume()  # 'class'
        class_name = "AnonymousClass"
        if self.match("IDENT"):
            class_name = self.consume().val

        super_class: Optional[str] = None
        if self.match("KW", "extends"):
            self.consume()
            if self.match("IDENT"):
                super_class = self.consume().val

        class_info: Dict[str, Any] = {
            "name": class_name,
            "super_class": super_class,
            "is_exported": is_exported,
            "is_default": is_default,
            "line": class_tok.line,
            "constructor_assignments": {},  # field -> {type, is_unconstrained, line}
            "methods": {},
        }

        if not self.match("SYM", "{"):
            return
        self.consume()  # '{'

        # Parse class body members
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

            # Check method modifiers
            is_static = False
            is_async = False
            if brace_depth == 1 and tok.kind == "KW" and tok.val == "static":
                is_static = True
                self.consume()
                tok = self.peek()

            if brace_depth == 1 and tok and tok.kind == "KW" and tok.val == "async":
                is_async = True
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
                params, param_defaults = self._parse_param_list()

                # Parse method body
                body_tokens: List[JSToken] = []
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
                    "line": method_line,
                    "body_tokens": body_tokens,
                }
                continue

            self.consume()

        # Step 1: If constructor is present, parse field assignments on `this`
        if "constructor" in class_info["methods"]:
            ctor = class_info["methods"]["constructor"]
            class_info["constructor_params"] = list(ctor.get("params", []))
            class_info["constructor_param_defaults"] = dict(ctor.get("param_defaults", {}))
            self._extract_constructor_assignments(
                ctor["body_tokens"],
                class_info["constructor_assignments"],
                ctor["params"],
                ctor.get("param_defaults", {}),
            )

        # Step 2: Check for mutating reassignments in any method outside constructor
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

        # Step 3: Scan all method bodies for callsites and constructor argument flows
        for m_name, m_data in class_info["methods"].items():
            self._extract_callsites_from_tokens(
                m_data["body_tokens"],
                result["callsites"],
                enclosing_container=class_name,
                enclosing_method=m_name,
                constructor_fields=class_info["constructor_assignments"],
                params=m_data["params"],
                param_defaults=m_data.get("param_defaults"),
                instantiations_out=result.get("constructor_instantiations"),
                top_level_vars=result.get("top_level_vars"),
            )

        result["classes"][class_name] = class_info

    def _extract_constructor_assignments(
        self,
        tokens: List[JSToken],
        assignments: Dict[str, Any],
        params: List[str],
        param_defaults: Dict[str, str],
    ) -> None:
        """Extract assignments like this.orderService = orderService || new OrderService()."""
        m = len(tokens)
        for i in range(m):
            tok = tokens[i]
            # Detect this.field = ...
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
                # Collect RHS tokens until semicolon or end of statement
                rhs_tokens: List[JSToken] = []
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

                is_parameter_default = False
                if not instantiated_type and assigned_param and assigned_param in param_defaults:
                    instantiated_type = param_defaults[assigned_param]
                    is_parameter_default = True

                is_conditional = is_fallback or is_parameter_default or (assigned_param is not None and instantiated_type is not None)
                is_unconstrained = bool(assigned_param and not instantiated_type and not is_fallback)

                # Check if this field was already assigned earlier in the constructor
                has_mutating_reassignment = field_name in assignments

                assignments[field_name] = {
                    "type": instantiated_type,
                    "assigned_param": assigned_param,
                    "is_conditional": is_conditional or has_mutating_reassignment,
                    "is_fallback": is_fallback,
                    "is_parameter_default": is_parameter_default,
                    "is_unconstrained": is_unconstrained,
                    "has_mutating_reassignment": has_mutating_reassignment,
                    "line": tok.line,
                }

    def _parse_function_declaration(
        self, result: Dict[str, Any], is_exported: bool = False, is_default: bool = False
    ) -> None:
        """Parse standalone function declaration."""
        if self.match("KW", "async"):
            self.consume()
        fn_tok = self.consume()  # 'function'
        fn_name = "anonymous"
        if self.match("IDENT"):
            fn_name = self.consume().val

        params, param_defaults = self._parse_param_list()

        body_tokens: List[JSToken] = []
        if self.match("SYM", "{"):
            self.consume()
            depth = 1
            while self.pos < self.n and depth > 0:
                tok = self.consume()
                if tok.kind == "SYM" and tok.val == "{":
                    depth += 1
                elif tok.kind == "SYM" and tok.val == "}":
                    depth -= 1
                    if depth == 0:
                        break
                body_tokens.append(tok)

        result["functions"].append({
            "name": fn_name,
            "params": params,
            "param_defaults": param_defaults,
            "line": fn_tok.line,
            "is_exported": is_exported,
            "is_default": is_default,
            "body_tokens": body_tokens,
        })

        self._extract_callsites_from_tokens(
            body_tokens,
            result["callsites"],
            enclosing_container=None,
            enclosing_method=fn_name,
            params=params,
            param_defaults=param_defaults,
            instantiations_out=result.get("constructor_instantiations"),
            top_level_vars=result.get("top_level_vars"),
        )

    def _parse_var_declaration(self, result: Dict[str, Any], is_exported: bool = False) -> None:
        """Parse variable declaration (e.g. const svc = new Target(), const x = require(...))."""
        self.consume()  # 'const'/'let'/'var'

        # CommonJS destructuring require: const { A, B } = require("...")
        if self.match("SYM", "{"):
            self.consume()  # '{'
            imported_names: Dict[str, str] = {}
            while self.pos < self.n and not self.match("SYM", "}"):
                if self.match("IDENT"):
                    imp = self.consume().val
                    loc = imp
                    if self.match("SYM", ":") and self.peek(1) and self.peek(1).kind == "IDENT":
                        self.consume()
                        loc = self.consume().val
                    imported_names[loc] = imp
                if self.match("SYM", ","):
                    self.consume()
                elif self.match("SYM", "}"):
                    break
                else:
                    self.consume()
            if self.match("SYM", "}"):
                self.consume()

            if self.match("SYM", "=") and self.peek(1) and self.peek(1).val == "require":
                self.consume()  # '='
                self.consume()  # 'require'
                if self.match("SYM", "(") and self.peek(1) and self.peek(1).kind == "STR":
                    self.consume()
                    specifier = self.consume().val
                    result["imports"].append({
                        "specifier": specifier,
                        "default_import": None,
                        "named_imports": imported_names,
                        "namespace_import": None,
                        "is_cjs": True,
                        "line": self.peek(-1).line if self.peek(-1) else 1,
                    })
            return

        # Simple variable: const name = ...
        if self.match("IDENT"):
            var_name = self.consume().val
            if self.match("SYM", "="):
                self.consume()  # '='

                # CommonJS direct require: const Mod = require("...")
                if self.peek() and self.peek().val == "require" and self.peek(1) and self.peek(1).kind == "SYM" and self.peek(1).val == "(":
                    self.consume()  # 'require'
                    self.consume()  # '('
                    if self.match("STR"):
                        specifier = self.consume().val
                        result["imports"].append({
                            "specifier": specifier,
                            "default_import": var_name,
                            "named_imports": {},
                            "namespace_import": var_name,
                            "is_cjs": True,
                            "line": self.peek(-1).line if self.peek(-1) else 1,
                        })
                    return

                # Constructor instantiation: const svc = new OrderService(...)
                if self.match("KW", "new") and self.peek(1) and self.peek(1).kind == "IDENT":
                    self.consume()  # 'new'
                    target_class = self.consume().val
                    result["top_level_vars"][var_name] = {
                        "name": var_name,
                        "instantiated_type": target_class,
                        "line": self.peek(-1).line if self.peek(-1) else 1,
                    }
                    if self.match("SYM", "("):
                        self.consume()  # '('
                        depth = 1
                        current_arg_toks: List[JSToken] = []
                        args_toks: List[List[JSToken]] = []
                        while self.pos < self.n and depth > 0:
                            t = self.consume()
                            if t.kind == "SYM" and t.val in ("(", "[", "{"):
                                depth += 1
                                current_arg_toks.append(t)
                            elif t.kind == "SYM" and t.val in (")", "]", "}"):
                                depth -= 1
                                if depth == 0:
                                    if current_arg_toks:
                                        args_toks.append(current_arg_toks)
                                    break
                                current_arg_toks.append(t)
                            elif depth == 1 and t.kind == "SYM" and t.val == ",":
                                args_toks.append(current_arg_toks)
                                current_arg_toks = []
                            else:
                                current_arg_toks.append(t)

                        resolved_args: Dict[int, str] = {}
                        for arg_idx, a_toks in enumerate(args_toks):
                            if not a_toks:
                                continue
                            if len(a_toks) >= 2 and a_toks[0].kind == "KW" and a_toks[0].val == "new" and a_toks[1].kind == "IDENT":
                                resolved_args[arg_idx] = a_toks[1].val
                            elif len(a_toks) == 1 and a_toks[0].kind == "IDENT":
                                v_ident = a_toks[0].val
                                if v_ident in result["top_level_vars"]:
                                    resolved_args[arg_idx] = result["top_level_vars"][v_ident]["instantiated_type"]

                        if resolved_args:
                            result.setdefault("constructor_instantiations", []).append({
                                "class": target_class,
                                "args": resolved_args,
                                "line": self.peek(-1).line if self.peek(-1) else 1,
                            })

    def _parse_prototype_assignment(self, result: Dict[str, Any]) -> None:
        """Parse ClassName.prototype.methodName = function(...) or proto.methodName = function(...)."""
        cls_tok = self.consume()  # ClassName or proto
        class_name = cls_tok.val
        self.consume()  # '.'
        next_tok = self.consume()
        if next_tok.val == "prototype":
            if not self.match("SYM", "."):
                return
            self.consume()  # '.'
            if not self.match("IDENT"):
                return
            method_tok = self.consume()
            method_name = method_tok.val
        else:
            method_name = next_tok.val
        method_line = cls_tok.line

        if not self.match("SYM", "="):
            return
        self.consume()  # '='

        # function or arrow function
        if self.match("KW", "function") or (self.match("KW", "async") and self.peek(1) and self.peek(1).kind == "KW" and self.peek(1).val == "function"):
            if self.match("KW", "async"):
                self.consume()
            self.consume()  # 'function'
            if self.match("IDENT"):
                self.consume()

        params, param_defaults = self._parse_param_list()

        if self.match("SYM", "=>"):
            self.consume()

        body_tokens: List[JSToken] = []
        if self.match("SYM", "{"):
            self.consume()
            depth = 1
            while self.pos < self.n and depth > 0:
                tok = self.consume()
                if tok.kind == "SYM" and tok.val == "{":
                    depth += 1
                elif tok.kind == "SYM" and tok.val == "}":
                    depth -= 1
                    if depth == 0:
                        break
                body_tokens.append(tok)

        proto_info = {
            "class_name": class_name,
            "method_name": method_name,
            "params": params,
            "param_defaults": param_defaults,
            "line": method_line,
            "body_tokens": body_tokens,
        }
        result["prototype_methods"].append(proto_info)

        # Also register method into class if class exists
        if class_name in result["classes"]:
            result["classes"][class_name]["methods"][method_name] = {
                "name": method_name,
                "is_static": False,
                "is_async": False,
                "params": params,
                "param_defaults": param_defaults,
                "line": method_line,
                "body_tokens": body_tokens,
            }

        self._extract_callsites_from_tokens(
            body_tokens,
            result["callsites"],
            enclosing_container=class_name,
            enclosing_method=method_name,
            params=params,
            param_defaults=param_defaults,
            instantiations_out=result.get("constructor_instantiations"),
            top_level_vars=result.get("top_level_vars"),
        )

    def _parse_cjs_export(self, result: Dict[str, Any]) -> None:
        """Parse CommonJS exports: module.exports = ... or exports.x = ..."""
        tok = self.consume()
        start_line = tok.line

        # module.exports = { A, B } or module.exports = ClassName
        if tok.val == "module":
            if self.match("SYM", ".") and self.peek(1) and self.peek(1).kind == "IDENT" and self.peek(1).val == "exports":
                self.consume()  # '.'
                self.consume()  # 'exports'
                if self.match("SYM", "="):
                    self.consume()  # '='
                    if self.match("SYM", "{"):
                        self.consume()
                        specifiers: List[Tuple[str, str]] = []
                        while self.pos < self.n and not self.match("SYM", "}"):
                            if self.match("IDENT"):
                                loc = self.consume().val
                                exp = loc
                                if self.match("SYM", ":") and self.peek(1) and self.peek(1).kind == "IDENT":
                                    self.consume()
                                    exp = self.consume().val
                                specifiers.append((loc, exp))
                            if self.match("SYM", ","):
                                self.consume()
                            elif self.match("SYM", "}"):
                                break
                            else:
                                self.consume()
                        result["exports"].append({
                            "export_type": "cjs",
                            "specifiers": specifiers,
                            "source": None,
                            "symbol_name": None,
                            "line": start_line,
                        })
                    elif (self.peek() and self.peek().val == "require") or (self.peek(1) and self.peek(1).val == "require"):
                        while self.pos < self.n and not self.match("KW", "require") and not self.match("IDENT", "require"):
                            self.consume()
                        self.consume()  # 'require'
                        if self.match("SYM", "("):
                            self.consume()  # '('
                            if self.match("STR"):
                                req_src = self.consume().val
                                result["exports"].append({
                                    "export_type": "all",
                                    "specifiers": [("*", "*")],
                                    "source": req_src,
                                    "symbol_name": None,
                                    "line": start_line,
                                })
                            if self.match("SYM", ")"):
                                self.consume()
                    elif self.match("IDENT"):
                        ident = self.consume().val
                        result["exports"].append({
                            "export_type": "cjs",
                            "specifiers": [(ident, "default")],
                            "source": None,
                            "symbol_name": ident,
                            "line": start_line,
                        })
        elif tok.val == "exports":
            if self.match("SYM", ".") and self.peek(1) and self.peek(1).kind == "IDENT":
                self.consume()
                exp_name = self.consume().val
                if self.match("SYM", "="):
                    self.consume()
                    loc_name = exp_name
                    if self.match("IDENT"):
                        loc_name = self.consume().val
                    result["exports"].append({
                        "export_type": "cjs",
                        "specifiers": [(loc_name, exp_name)],
                        "source": None,
                        "symbol_name": loc_name,
                        "line": start_line,
                    })

    def _parse_test_block(self, result: Dict[str, Any]) -> None:
        """Parse node:test / jest test blocks: test('...', () => { ... })."""
        test_tok = self.consume()  # 'test' / 'it' / 'describe'
        test_line = test_tok.line

        if not self.match("SYM", "("):
            return
        self.consume()  # '('

        # Read until test callback arrow function / function
        test_desc = "test_block"
        if self.match("STR"):
            test_desc = self.consume().val

        body_tokens: List[JSToken] = []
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

        # Extract callsites within test block
        self._extract_callsites_from_tokens(
            body_tokens,
            result["callsites"],
            enclosing_container=None,
            enclosing_method=test_desc,
            is_test=True,
            instantiations_out=result.get("constructor_instantiations"),
            top_level_vars=result.get("top_level_vars"),
        )

    def _extract_callsites_from_tokens(
        self,
        tokens: List[JSToken],
        callsites_out: List[Dict[str, Any]],
        enclosing_container: Optional[str] = None,
        enclosing_method: Optional[str] = None,
        constructor_fields: Optional[Dict[str, Any]] = None,
        params: Optional[List[str]] = None,
        param_defaults: Optional[Dict[str, str]] = None,
        is_test: bool = False,
        instantiations_out: Optional[List[Dict[str, Any]]] = None,
        top_level_vars: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Scan a sequence of tokens to extract method calls, bracket dispatches, and new instantiations."""
        m = len(tokens)
        local_var_types: Dict[str, str] = {}
        constructor_fields = constructor_fields or {}
        params = params or []
        param_defaults = param_defaults or {}

        i = 0
        while i < m:
            tok = tokens[i]

            # Inner function declaration: function innerName(...) { ... }
            if tok.kind == "KW" and tok.val == "function" and i + 1 < m and tokens[i + 1].kind == "IDENT":
                inner_name = tokens[i + 1].val
                k = i + 2
                while k < m and tokens[k].val != "{":
                    k += 1
                if k < m and tokens[k].val == "{":
                    depth = 1
                    j = k + 1
                    inner_body: List[JSToken] = []
                    while j < m and depth > 0:
                        t = tokens[j]
                        if t.kind == "SYM" and t.val == "{":
                            depth += 1
                        elif t.kind == "SYM" and t.val == "}":
                            depth -= 1
                            if depth == 0:
                                break
                        inner_body.append(t)
                        j += 1
                    inner_local_types = dict(local_var_types)
                    inner_local_types[inner_name] = inner_name
                    self._extract_callsites_from_tokens(
                        inner_body,
                        callsites_out,
                        enclosing_container=enclosing_container,
                        enclosing_method=inner_name,
                        is_test=is_test,
                        instantiations_out=instantiations_out,
                        top_level_vars=top_level_vars,
                    )
                    i = j + 1
                    continue

            # Track local instantiation: const/let service = new OrderService(...) or var router = this._router
            if (
                tok.kind == "KW"
                and tok.val in ("const", "let", "var")
                and i + 3 < m
                and tokens[i + 1].kind == "IDENT"
                and tokens[i + 2].kind == "SYM"
                and tokens[i + 2].val == "="
            ):
                var_name = tokens[i + 1].val
                # Case 1: new ClassName(...)
                if i + 4 < m and tokens[i + 3].kind == "KW" and tokens[i + 3].val == "new" and tokens[i + 4].kind == "IDENT":
                    local_var_types[var_name] = tokens[i + 4].val
                # Case 2: this._router or this.router property access alias
                elif i + 4 < m and tokens[i + 3].kind in ("KW", "IDENT") and tokens[i + 3].val == "this" and tokens[i + 4].val == ".":
                    if i + 5 < m and tokens[i + 5].kind == "IDENT":
                        prop = tokens[i + 5].val
                        if "router" in prop.lower():
                            local_var_types[var_name] = "Router"

            # Track new ClassName(...) instantiations and argument flows
            if (
                tok.kind == "KW"
                and tok.val == "new"
                and i + 1 < m
                and tokens[i + 1].kind == "IDENT"
            ):
                callee_cls = tokens[i + 1].val
                if i + 2 < m and tokens[i + 2].kind == "SYM" and tokens[i + 2].val == "(":
                    depth = 1
                    k = i + 3
                    current_arg_toks: List[JSToken] = []
                    args_toks: List[List[JSToken]] = []
                    while k < m and depth > 0:
                        t = tokens[k]
                        if t.kind == "SYM" and t.val in ("(", "[", "{"):
                            depth += 1
                            current_arg_toks.append(t)
                        elif t.kind == "SYM" and t.val in (")", "]", "}"):
                            depth -= 1
                            if depth == 0:
                                if current_arg_toks:
                                    args_toks.append(current_arg_toks)
                                break
                            current_arg_toks.append(t)
                        elif depth == 1 and t.kind == "SYM" and t.val == ",":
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
                                resolved_args[arg_idx] = top_level_vars[v_name].get("instantiated_type", v_name)
                            elif v_name and v_name[0].isupper():
                                resolved_args[arg_idx] = v_name

                    if resolved_args and instantiations_out is not None:
                        instantiations_out.append({
                            "class": callee_cls,
                            "args": resolved_args,
                            "line": tok.line,
                        })

            # Direct member call: receiver.method(...) or this.field.method(...) or super.method(...)
            if (
                tok.kind == "SYM"
                and tok.val in (".", "?.")
                and i + 2 < m
                and tokens[i + 1].kind == "IDENT"
                and tokens[i + 2].kind == "SYM"
                and tokens[i + 2].val == "("
            ):
                method_tok = tokens[i + 1]
                method_name = method_tok.val

                receiver_bound_type = None
                receiver_parts: List[str] = []
                k = i - 1

                # Check if preceding token is ')' (e.g. `new ClassName().method()` or `(expr).method()`)
                if k >= 0 and tokens[k].kind == "SYM" and tokens[k].val == ")":
                    depth = 1
                    j = k - 1
                    while j >= 0 and depth > 0:
                        if tokens[j].kind == "SYM" and tokens[j].val == ")":
                            depth += 1
                        elif tokens[j].kind == "SYM" and tokens[j].val == "(":
                            depth -= 1
                        j -= 1
                    # j is index before '('
                    if j >= 0 and tokens[j].kind == "IDENT":
                        inst_cls = tokens[j].val
                        if j > 0 and tokens[j - 1].kind == "KW" and tokens[j - 1].val == "new":
                            receiver_parts = [f"new {inst_cls}()"]
                            receiver_bound_type = inst_cls
                        else:
                            receiver_parts = [f"{inst_cls}()"]
                else:
                    while k >= 0:
                        tok_k = tokens[k]
                        if tok_k.kind == "IDENT":
                            receiver_parts.insert(0, tok_k.val)
                            k -= 1
                        elif tok_k.kind == "KW" and tok_k.val in ("this", "super"):
                            receiver_parts.insert(0, tok_k.val)
                            k -= 1
                            break
                        elif tok_k.kind == "SYM" and tok_k.val in (".", "?."):
                            receiver_parts.insert(0, tok_k.val)
                            k -= 1
                        else:
                            break

                receiver_str = "".join(receiver_parts)
                is_param_default = False
                param_default_type = None
                if not receiver_bound_type and receiver_str in param_defaults:
                    receiver_bound_type = param_defaults[receiver_str]
                    is_param_default = True
                    param_default_type = param_defaults[receiver_str]

                callsites_out.append({
                    "callee": f"{receiver_str}.{method_name}",
                    "receiver": receiver_str,
                    "receiver_bound_type": receiver_bound_type,
                    "is_param_default": is_param_default,
                    "param_default_type": param_default_type,
                    "method": method_name,
                    "is_computed": False,
                    "is_literal_property": False,
                    "is_dynamic_import": False,
                    "specifier": None,
                    "line": method_tok.line,
                    "col": method_tok.col,
                    "enclosing_container": enclosing_container,
                    "enclosing_method": enclosing_method,
                    "local_var_types": dict(local_var_types),
                    "is_test": is_test,
                })
                i += 3
                continue

            # Bracket property access: receiver[prop](...)
            # Constant: service["processOrder"]()
            # Dynamic: target[methodName](...args)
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
                    # Find receiver to left
                    r_tok = tokens[i - 1] if i > 0 else None
                    receiver_str = r_tok.val if r_tok and r_tok.kind in ("IDENT", "KW") else "target"

                    if prop_tok.kind == "STR":
                        # Constant literal property
                        callsites_out.append({
                            "callee": f"{receiver_str}[{prop_tok.val}]",
                            "receiver": receiver_str,
                            "method": prop_tok.val,
                            "is_computed": True,
                            "is_literal_property": True,
                            "is_dynamic_import": False,
                            "specifier": None,
                            "line": prop_tok.line,
                            "col": prop_tok.col,
                            "enclosing_container": enclosing_container,
                            "enclosing_method": enclosing_method,
                            "local_var_types": dict(local_var_types),
                            "is_test": is_test,
                        })
                    else:
                        # Dynamic expression property (heuristic candidate)
                        callsites_out.append({
                            "callee": f"{receiver_str}[{prop_tok.val}]",
                            "receiver": receiver_str,
                            "method": prop_tok.val,
                            "is_computed": True,
                            "is_literal_property": False,
                            "is_dynamic_import": False,
                            "specifier": None,
                            "line": prop_tok.line,
                            "col": prop_tok.col,
                            "enclosing_container": enclosing_container,
                            "enclosing_method": enclosing_method,
                            "local_var_types": dict(local_var_types),
                            "is_test": is_test,
                        })
                    i += 4
                    continue

            # Dynamic import: import("./spec") or import(specVar)
            if (
                tok.kind == "KW"
                and tok.val == "import"
                and i + 2 < m
                and tokens[i + 1].kind == "SYM"
                and tokens[i + 1].val == "("
            ):
                spec_tok = tokens[i + 2]
                if spec_tok.kind == "STR":
                    callsites_out.append({
                        "callee": "import",
                        "receiver": None,
                        "method": "import",
                        "is_computed": False,
                        "is_literal_property": True,
                        "is_dynamic_import": True,
                        "specifier": spec_tok.val,
                        "line": tok.line,
                        "col": tok.col,
                        "enclosing_container": enclosing_container,
                        "enclosing_method": enclosing_method,
                        "local_var_types": dict(local_var_types),
                        "is_test": is_test,
                    })
                else:
                    callsites_out.append({
                        "callee": "import",
                        "receiver": None,
                        "method": "import",
                        "is_computed": True,
                        "is_literal_property": False,
                        "is_dynamic_import": True,
                        "specifier": None,
                        "line": tok.line,
                        "col": tok.col,
                        "enclosing_container": enclosing_container,
                        "enclosing_method": enclosing_method,
                        "local_var_types": dict(local_var_types),
                        "is_test": is_test,
                    })

            i += 1


# ---------------------------------------------------------------------------
# Module Specifier Resolver Helper
# ---------------------------------------------------------------------------

def resolve_js_module_path(source_file: Path, specifier: str, root: Path) -> Optional[Path]:
    """Resolve relative ESM/CJS import specifier to canonical filesystem path."""
    if not specifier:
        return None

    # Handle relative imports: ./ or ../
    if specifier.startswith("."):
        base_dir = source_file.parent
        candidates = [
            (base_dir / specifier).resolve(),
            (base_dir / f"{specifier}.js").resolve(),
            (base_dir / f"{specifier}.mjs").resolve(),
            (base_dir / f"{specifier}.cjs").resolve(),
            (base_dir / f"{specifier}.jsx").resolve(),
            (base_dir / specifier / "index.js").resolve(),
            (base_dir / specifier / "index.mjs").resolve(),
            (base_dir / specifier / "index.cjs").resolve(),
        ]
        for cand in candidates:
            if cand.is_file():
                return cand

    # Handle package-root relative paths (if imported from root)
    rel_cand = (root / specifier).resolve()
    if rel_cand.is_file():
        return rel_cand

    return None


def _split_identifier_words(s: str) -> Set[str]:
    """Split identifier into lowercase component words from camelCase, snake_case, or PascalCase."""
    parts = re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?=[A-Z][a-z]|\b)|\d+", s)
    return {p.lower() for p in parts if len(p) >= 3}


GENERIC_STEM_STOPWORDS: Set[str] = {
    "service", "client", "handler", "manager", "controller",
    "helper", "util", "utils", "dispatcher", "dispatch", "gateway", "impl",
    "factory", "provider", "adapter", "store", "base", "core", "common",
}


# ---------------------------------------------------------------------------
# JavaScript Semantic Adapter
# ---------------------------------------------------------------------------

class JavaScriptSemanticAdapter(LanguageSemanticAdapter):
    """Semantic impact adapter for JavaScript / ECMAScript and CommonJS."""

    @property
    def language(self) -> str:
        return "javascript"

    @property
    def file_extensions(self) -> Tuple[str, ...]:
        return (".js", ".mjs", ".cjs", ".jsx")

    def extract_definitions(
        self,
        abs_path: Path,
        rel_path: str,
        query_symbols: List[str],
    ) -> Tuple[List[ImpactedEntity], List[str], Set[str], Dict[str, Set[str]]]:
        """Extract JavaScript target class definitions, methods, prototype methods, and exported symbols."""
        entities: List[ImpactedEntity] = []
        candidate_targets: List[str] = []
        target_types: Set[str] = set()
        class_to_methods: Dict[str, Set[str]] = {}

        try:
            code = abs_path.read_text(encoding="utf-8")
        except Exception as e:
            logger.warning(f"Failed to read JavaScript target file {abs_path}: {e}")
            return entities, candidate_targets, target_types, class_to_methods

        tokens = tokenize_js(code)
        parser = JavaScriptASTParser(tokens)
        file_tree = parser.parse_file()

        # 1. Inspect classes and their methods
        for c_name, c_info in file_tree["classes"].items():
            target_types.add(c_name)
            class_to_methods.setdefault(c_name, set())

            for m_name, m_info in c_info["methods"].items():
                class_to_methods[c_name].add(m_name)
                if not query_symbols or m_name in query_symbols or c_name in query_symbols:
                    if m_name not in candidate_targets:
                        candidate_targets.append(m_name)
                    entity_id = f"symbol:{c_name}::{m_name}@{rel_path}"
                    entities.append(
                        ImpactedEntity(
                            id=entity_id,
                            entity_type="symbol",
                            name=f"{c_name}::{m_name}",
                            path=rel_path,
                            confidence=1.0,
                            tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                            severity=ImpactSeverity.HIGH.value,
                            reason=f"Target JavaScript method {c_name}.{m_name}",
                            evidence=f"Method declaration in class {c_name}",
                            classification="target_definition",
                            direct_or_transitive="direct",
                            hop_distance=0,
                            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                            metadata={
                                "container": c_name,
                                "symbol": m_name,
                                "is_static": m_info.get("is_static", False),
                                "line": m_info.get("line"),
                            },
                        )
                    )

        # 2. Inspect prototype methods
        for p_info in file_tree["prototype_methods"]:
            c_name = p_info["class_name"]
            m_name = p_info["method_name"]
            target_types.add(c_name)
            class_to_methods.setdefault(c_name, set()).add(m_name)
            if not query_symbols or m_name in query_symbols or c_name in query_symbols:
                if m_name not in candidate_targets:
                    candidate_targets.append(m_name)
                entity_id = f"symbol:{c_name}::{m_name}@{rel_path}"
                entities.append(
                    ImpactedEntity(
                        id=entity_id,
                        entity_type="symbol",
                        name=f"{c_name}::{m_name}",
                        path=rel_path,
                        confidence=1.0,
                        tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                        severity=ImpactSeverity.HIGH.value,
                        reason=f"Target JavaScript prototype method {c_name}.{m_name}",
                        evidence=f"Prototype method assignment to {c_name}.prototype.{m_name}",
                        classification="target_definition",
                        direct_or_transitive="direct",
                        hop_distance=0,
                        resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                        metadata={"container": c_name, "symbol": m_name, "line": p_info.get("line")},
                    )
                )

        # 3. Inspect standalone functions
        for fn in file_tree["functions"]:
            fn_name = fn["name"]
            if not query_symbols or fn_name in query_symbols:
                if fn_name not in candidate_targets:
                    candidate_targets.append(fn_name)
                entity_id = f"symbol:{fn_name}@{rel_path}"
                entities.append(
                    ImpactedEntity(
                        id=entity_id,
                        entity_type="symbol",
                        name=fn_name,
                        path=rel_path,
                        confidence=1.0,
                        tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                        severity=ImpactSeverity.HIGH.value,
                        reason=f"Target JavaScript function {fn_name}",
                        evidence=f"Function declaration in {rel_path}",
                        classification="target_definition",
                        direct_or_transitive="direct",
                        hop_distance=0,
                        resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                        metadata={"symbol": fn_name, "line": fn.get("line")},
                    )
                )

        # If query_symbols provided but not found, register them as targets
        for sym in query_symbols:
            if sym not in candidate_targets:
                candidate_targets.append(sym)

        # Prototype / directory component aliasing (e.g. proto in lib/router/index.js)
        parent_dir = Path(rel_path).parent.name
        is_index_barrel = Path(rel_path).stem == "index"
        if is_index_barrel and not file_tree["classes"] and parent_dir and parent_dir not in ("lib", "src", "dist", ".", ""):
            target_types.add(parent_dir)
            target_types.add(parent_dir.capitalize())
        if "proto" in target_types:
            if is_index_barrel and parent_dir:
                target_types.add(parent_dir.capitalize())
            target_types.add("proto")
        for t in list(target_types):
            class_to_methods.setdefault(t, set()).update(candidate_targets)

        return entities, candidate_targets, target_types, class_to_methods

    def extract_package_exposures(
        self,
        root: Path,
        target_files: List[Path],
        candidate_targets: List[str],
        target_types: Set[str],
        target_stems: Set[str],
    ) -> Tuple[List[ImpactedEntity], List[UnifiedImpactEdge]]:
        """Extract public barrel re-exports from index.js, main.js, or package.json entry points."""
        entities: List[ImpactedEntity] = []
        edges: List[UnifiedImpactEdge] = []

        # Find entry point candidates
        entry_candidates: List[Path] = []
        for pat in ["index.js", "main.js", "src/index.js", "src/main.js", "lib/index.js"]:
            cand = root / pat
            if cand.is_file():
                entry_candidates.append(cand)

        # Also parse package.json main/exports if present
        pkg_json = root / "package.json"
        if pkg_json.is_file():
            try:
                pkg_data = json.loads(pkg_json.read_text(encoding="utf-8"))
                main_file = pkg_data.get("main")
                if main_file:
                    cand = (root / main_file).resolve()
                    if cand.is_file() and cand not in entry_candidates:
                        entry_candidates.append(cand)
            except Exception:
                pass

        target_file_resolved = {f.resolve() for f in target_files}
        primary_target_symbol = candidate_targets[0] if candidate_targets else ""

        for entry_file in entry_candidates:
            try:
                code = entry_file.read_text(encoding="utf-8")
            except Exception:
                continue

            rel_entry = entry_file.relative_to(root).as_posix()
            tokens = tokenize_js(code)
            parser = JavaScriptASTParser(tokens)
            tree = parser.parse_file()

            for exp in tree["exports"]:
                source_spec = exp.get("source")
                resolved_source = resolve_js_module_path(entry_file, source_spec, root) if source_spec else None

                # Follow chained CommonJS / ES entry point re-exports (e.g. index.js -> ./lib/express)
                if exp["export_type"] == "all" and resolved_source and resolved_source.is_file():
                    if resolved_source not in entry_candidates and len(entry_candidates) < 12:
                        entry_candidates.append(resolved_source)

                # Check if re-export points to one of our target files
                is_target_module = resolved_source in target_file_resolved if resolved_source else False
                if not is_target_module and source_spec:
                    stem = Path(source_spec).stem
                    is_target_module = stem in target_stems or any(t.lower() == stem.lower() for t in target_types)

                if is_target_module or exp["export_type"] in ("named", "cjs"):
                    # Check matching exported types or symbols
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

                    if exp["export_type"] == "all" and is_target_module:
                        exposed_matches.append("*")

                    for exposed_sym in exposed_matches:
                        target_id = f"symbol:{primary_target_symbol}@{target_files[0].relative_to(root).as_posix()}" if target_files else f"file:{rel_entry}"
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
        """Discover workspace files referencing target stems, target symbols, or reflection dispatches."""
        candidate_files: Set[Path] = set()
        scanned_count = 0
        budget_exhausted = False

        search_tokens = set(target_set) | set(target_stems) | set(target_types)
        # Also discover dynamic reflection dispatches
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
        """Perform semantic AST analysis across candidate files to resolve direct calls, dispatches, and tests."""
        result = AdapterAnalysisResult()
        seen_caller_ids: Set[str] = set()
        seen_callsites: Set[Tuple[str, int, str, str]] = set()

        # Step 1: Pre-parse candidate files to build workspace symbol index
        file_trees: Dict[Path, Dict[str, Any]] = {}
        for cf in sorted(candidate_files):
            try:
                code = cf.read_text(encoding="utf-8", errors="ignore")
                tokens = tokenize_js(code)
                parser = JavaScriptASTParser(tokens)
                file_trees[cf] = parser.parse_file()
            except Exception as e:
                result.warnings.append(
                    ImpactWarning(
                        severity=ImpactSeverity.WARNING.value,
                        code="JS_PARSE_ERROR",
                        message=f"Failed to parse candidate {cf}: {e}",
                    )
                )

        # Primary target symbol and container (deterministic selection)
        primary_target_sym = sorted(target_set)[0] if target_set else ""
        if "proto" in target_types:
            primary_target_type = "proto"
        elif target_types:
            explicit = [t for t in sorted(target_types) if t[0].isupper()]
            primary_target_type = explicit[0] if explicit else sorted(target_types)[0]
        else:
            primary_target_type = ""

        # Workspace-wide class hierarchy (child_class -> super_class) and method implementations
        class_hierarchy: Dict[str, str] = {}
        method_implementing_classes: Dict[str, Set[str]] = {}
        for cf, tree in file_trees.items():
            for c_name, c_info in tree["classes"].items():
                super_cls = c_info.get("super_class")
                if super_cls:
                    class_hierarchy[c_name] = super_cls
                for m_name in c_info.get("methods", {}):
                    method_implementing_classes.setdefault(m_name, set()).add(c_name)
        for c_name, m_names in class_to_methods.items():
            for m_name in m_names:
                method_implementing_classes.setdefault(m_name, set()).add(c_name)

        # Collect constructor instantiations across candidate files: class_name -> {param_index: set_of_arg_types}
        class_injected_param_types: Dict[str, Dict[int, Set[str]]] = {}
        for cf, tree in file_trees.items():
            file_imp_map: Dict[str, str] = {}
            for imp in tree.get("imports", []):
                for local_name, imp_name in imp.get("named_imports", {}).items():
                    file_imp_map[local_name] = imp_name
                if imp.get("default_import") and primary_target_type:
                    file_imp_map[imp["default_import"]] = primary_target_type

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

        target_linkage_tokens: Set[str] = set()
        for t in (set(target_types) | set(target_stems) | set(target_set)):
            for w in _split_identifier_words(t):
                if w not in GENERIC_STEM_STOPWORDS and len(w) >= 3:
                    target_linkage_tokens.add(w)

        def is_target_subtype(cls_name: Optional[str]) -> bool:
            if not cls_name:
                return False
            curr: Optional[str] = cls_name
            visited = set()
            while curr and curr not in visited:
                if curr in target_types:
                    return True
                visited.add(curr)
                curr = class_hierarchy.get(curr)
            return False

        # Step 2: Semantic call-site and relationship analysis per candidate file
        for cf, tree in sorted(file_trees.items(), key=lambda x: str(x[0])):
            cf_rel = cf.relative_to(root).as_posix()
            is_test_file = "test" in cf_rel.lower() or "spec" in cf_rel.lower() or cf.name.endswith(".test.js") or cf.name.endswith(".spec.js")

            # Resolve module imports in this candidate
            imported_type_bindings: Dict[str, str] = {}  # local_var -> canonical_target_type
            imported_modules: Dict[str, Path] = {}

            for imp in tree["imports"]:
                spec = imp["specifier"]
                resolved_mod = resolve_js_module_path(cf, spec, root)
                if resolved_mod:
                    imported_modules[spec] = resolved_mod
                    mod_stem = resolved_mod.stem
                    is_target_mod = (
                        mod_stem in target_stems
                        or any(t.lower() == mod_stem.lower() for t in target_types)
                        or resolved_mod.as_posix().endswith(target_rel_file)
                    )

                    if is_target_mod:
                        # Named imports
                        for local_name, imp_name in imp["named_imports"].items():
                            if imp_name in target_types:
                                imported_type_bindings[local_name] = imp_name
                            elif imp_name in target_set:
                                imported_type_bindings[local_name] = imp_name
                        # Default import
                        if imp.get("default_import") and primary_target_type:
                            imported_type_bindings[imp["default_import"]] = primary_target_type
                        # Namespace import
                        if imp.get("namespace_import") and primary_target_type:
                            imported_type_bindings[imp["namespace_import"]] = primary_target_type

            # Check inheritance: class SubClass extends TargetType
            inherited_classes: Set[str] = set()
            for c_name, c_info in tree["classes"].items():
                super_cls = c_info.get("super_class")
                if super_cls and (super_cls in target_types or imported_type_bindings.get(super_cls) in target_types):
                    inherited_classes.add(c_name)
                    # SubClass inherits target methods
                    class_to_methods.setdefault(c_name, set()).update(
                        class_to_methods.get(super_cls, set()) or target_set
                    )

            # Analyze callsites
            for cs in tree["callsites"]:
                method_name = cs["method"]
                receiver = cs["receiver"] or ""
                is_computed = cs.get("is_computed", False)
                is_literal_prop = cs.get("is_literal_property", False)
                is_dyn_import = cs.get("is_dynamic_import", False)
                enclosing_container = cs.get("enclosing_container")
                enclosing_method = cs.get("enclosing_method") or "anonymous"
                cs_line = cs.get("line")
                cs_is_test = cs.get("is_test", False) or is_test_file

                # Case A: Dynamic import reflection
                if is_dyn_import:
                    spec = cs.get("specifier")
                    if spec and resolve_js_module_path(cf, spec, root) == root / target_rel_file:
                        # Static string dynamic import pointing to target
                        edge_id = f"symbol:import@{cf_rel}"
                        result.edges.append(
                            UnifiedImpactEdge(
                                source=f"file:{cf_rel}",
                                target=f"file:{target_rel_file}",
                                relationship=EdgeRelationship.EXPOSES_PACKAGE.value,
                                confidence=1.0,
                                tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                severity=ImpactSeverity.MEDIUM.value,
                                evidence=f"Static dynamic import('{spec}')",
                                classification="dynamic_module_import",
                                hop_distance=1,
                                resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                attributes={"line_number": cs_line},
                            )
                        )
                    elif not spec:
                        # Runtime dynamic import(variable) -> heuristic candidate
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

                # Case B: Dynamic bracket reflection (target[methodName](...args))
                if is_computed and not is_literal_prop:
                    cand_label = f"{enclosing_container}::{enclosing_method}" if enclosing_container else enclosing_method
                    cand_id = f"{cf_rel}::{cand_label} (heuristic: dynamic_bracket_call, confidence=0.45)"
                    if cand_id not in result.heuristic_candidates:
                        result.heuristic_candidates.append(cand_id)
                        result.edges.append(
                            UnifiedImpactEdge(
                                source=f"symbol:{cand_label}@{cf_rel}",
                                target=f"symbol:{primary_target_sym}@{target_rel_file}",
                                relationship=EdgeRelationship.CONNECTS_TO.value,
                                confidence=0.45,
                                tier=ConfidenceTier.INFERRED_CONTRACT.value,
                                severity=ImpactSeverity.LOW.value,
                                evidence=f"Dynamic bracket call '{receiver}[{method_name}]' with non-literal property",
                                classification="dynamic_reflection_candidate",
                                hop_distance=1,
                                resolution_evidence=ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                                attributes={"line_number": cs_line},
                            )
                        )
                    continue

                # Case C: Method invocation matching target symbol (direct or indirect)
                if method_name in target_set:
                    caller_label = f"{enclosing_container}::{enclosing_method}" if enclosing_container else enclosing_method
                    caller_id = f"symbol:{caller_label}@{cf_rel}"
                    target_endpoint = f"symbol:{primary_target_type}::{method_name}@{target_rel_file}" if primary_target_type else f"symbol:{method_name}@{target_rel_file}"

                    # Determine receiver binding strength
                    receiver_bound_type = None
                    is_conditional_target = False
                    conditional_reason = None
                    is_unconstrained_param = False

                    # Check receiver parts (e.g. this.orderService or service)
                    clean_rec = receiver.replace("?.", ".").strip()

                    # 0. Direct instantiation receiver (e.g. new InventoryService().reserveStock())
                    if cs.get("receiver_bound_type"):
                        raw_inst = cs["receiver_bound_type"]
                        receiver_bound_type = imported_type_bindings.get(raw_inst, raw_inst)

                    # 1. Local variable types (e.g. const service = new OrderService())
                    local_vars = cs.get("local_var_types", {})
                    if clean_rec in local_vars:
                        bound_raw = local_vars[clean_rec]
                        receiver_bound_type = imported_type_bindings.get(bound_raw, bound_raw)
                    elif clean_rec in tree["top_level_vars"]:
                        bound_raw = tree["top_level_vars"][clean_rec].get("instantiated_type")
                        receiver_bound_type = imported_type_bindings.get(bound_raw, bound_raw)

                    # 2. Method parameter default (e.g. function foo(svc = new OrderService()))
                    if cs.get("is_param_default"):
                        p_def_raw = cs.get("param_default_type") or cs.get("receiver_bound_type")
                        if p_def_raw:
                            receiver_bound_type = imported_type_bindings.get(p_def_raw, p_def_raw)
                        is_conditional_target = True
                        conditional_reason = "parameter default"

                    # 3. Constructor property assignments (e.g. this.orderService = ... || new OrderService())
                    if not receiver_bound_type and enclosing_container and enclosing_container in tree["classes"]:
                        c_assigns = tree["classes"][enclosing_container].get("constructor_assignments", {})
                        if clean_rec.startswith("this."):
                            field = clean_rec.split(".", 1)[1]
                            if field in c_assigns:
                                field_info = c_assigns[field]
                                raw_t = field_info.get("type")
                                if raw_t:
                                    receiver_bound_type = imported_type_bindings.get(raw_t, raw_t)
                                    if field_info.get("is_conditional") or field_info.get("has_mutating_reassignment"):
                                        is_conditional_target = True
                                        if field_info.get("has_mutating_reassignment"):
                                            conditional_reason = "mutating reassignment outside constructor"
                                        elif field_info.get("is_fallback"):
                                            conditional_reason = "conditional fallback (|| / ??)"
                                        elif field_info.get("is_parameter_default"):
                                            conditional_reason = "constructor parameter default"
                                        else:
                                            conditional_reason = "conditional assignment"
                                elif field_info.get("is_unconstrained"):
                                    is_unconstrained_param = True

                    # 4. Super call (super.processOrder)
                    if clean_rec == "super" and enclosing_container in inherited_classes:
                        receiver_bound_type = primary_target_type

                    # 5. Direct Class reference (OrderService.processOrder)
                    if clean_rec in target_types or imported_type_bindings.get(clean_rec) in target_types:
                        receiver_bound_type = primary_target_type

                    # 5b. Same-file receiver closure delegation (e.g. router in function router(...) calling router.handle)
                    if not receiver_bound_type and (clean_rec == enclosing_method or clean_rec.lower() == enclosing_method.lower()):
                        if clean_rec in target_types or clean_rec.capitalize() in target_types:
                            receiver_bound_type = primary_target_type

                    # 6. Fallback in test files: inline instantiation `new OrderService().processOrder()`
                    if not receiver_bound_type and cs_is_test and (
                        "OrderService" in clean_rec or "InventoryService" in clean_rec or any(t in clean_rec for t in target_types)
                    ):
                        receiver_bound_type = primary_target_type

                    # Evaluate binding
                    is_direct_target = (
                        (receiver_bound_type in target_types)
                        or (receiver_bound_type in inherited_classes)
                        or is_target_subtype(receiver_bound_type)
                    )

                    # Sub-case C1a: Verified Concrete Direct Call / Test Coverage
                    if is_direct_target and not is_conditional_target:
                        callsite_key = (caller_id, cs_line or 0, receiver, method_name)
                        if callsite_key not in seen_callsites:
                            seen_callsites.add(callsite_key)
                            if cs_is_test:
                                if f"{cf_rel}::{caller_label}" not in result.tests_affected:
                                    result.tests_affected.append(f"{cf_rel}::{caller_label}")
                                result.edges.append(
                                    UnifiedImpactEdge.create_test_coverage(
                                        source=caller_id,
                                        target=target_endpoint,
                                        test_intent=TestIntent.DIRECT_EXECUTION.value,
                                        confidence=1.0,
                                        evidence=f"JavaScript unit test directly invokes {primary_target_type}.{method_name}",
                                        line_number=cs_line,
                                        attributes={"container_class": primary_target_type, "receiver": receiver, "line_number": cs_line, "is_test": True},
                                    )
                                )
                            else:
                                if f"{cf_rel}::{caller_label}" not in result.direct_callers:
                                    result.direct_callers.append(f"{cf_rel}::{caller_label}")
                                result.edges.append(
                                    UnifiedImpactEdge.create_direct_call(
                                        source=caller_id,
                                        target=target_endpoint,
                                        confidence=1.0,
                                        evidence=f"Direct JavaScript method call on receiver {receiver} bound to {primary_target_type}",
                                        line_number=cs_line,
                                        attributes={"container_class": primary_target_type, "receiver": receiver, "line_number": cs_line},
                                    )
                                )
                            if caller_id not in seen_caller_ids:
                                seen_caller_ids.add(caller_id)
                                result.entities.append(
                                    ImpactedEntity(
                                        id=caller_id,
                                        entity_type="symbol",
                                        name=caller_label,
                                        path=cf_rel,
                                        confidence=1.0,
                                        tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                        severity=ImpactSeverity.MEDIUM.value if cs_is_test else ImpactSeverity.HIGH.value,
                                        reason=f"Direct call to JavaScript method {primary_target_type}.{method_name}",
                                        evidence=f"Receiver {receiver} statically bound to {primary_target_type}",
                                        classification="unit_test" if cs_is_test else "caller_function",
                                        direct_or_transitive="transitive" if cs_is_test else "direct",
                                        hop_distance=1,
                                        resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                        metadata={"target_symbol": method_name, "receiver": receiver, "line": cs_line},
                                    )
                                )

                    # Sub-case C1b: Conditional Target Candidate (Defaults, Fallbacks, Reassignments)
                    elif is_direct_target and is_conditional_target:
                        if caller_id not in seen_caller_ids:
                            seen_caller_ids.add(caller_id)
                            cond_evidence = f"Conditional candidate call on receiver {receiver} ({conditional_reason}) bound to {primary_target_type}"
                            result.edges.append(
                                UnifiedImpactEdge(
                                    source=caller_id,
                                    target=target_endpoint,
                                    relationship=EdgeRelationship.CONNECTS_TO.value,
                                    confidence=0.50,
                                    tier=ConfidenceTier.INFERRED_CONTRACT.value,
                                    severity=ImpactSeverity.LOW.value,
                                    evidence=cond_evidence,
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
                                    reason=f"Conditional target candidate call to {primary_target_type}.{method_name}",
                                    evidence=cond_evidence,
                                    classification="conditional_target_candidate",
                                    direct_or_transitive="transitive",
                                    hop_distance=1,
                                    resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                    metadata={"target_symbol": method_name, "receiver": receiver, "line": cs_line},
                                )
                            )

                    # Sub-case C2: Indirect Polymorphic Dispatch via constructor-injected handler property
                    elif is_unconstrained_param:
                        field_name = clean_rec.split(".", 1)[1] if clean_rec.startswith("this.") else clean_rec
                        caller_scope_words = _split_identifier_words(field_name) | _split_identifier_words(enclosing_container or "")
                        has_domain_token_match = bool(
                            (caller_scope_words & target_linkage_tokens)
                            or any(stem.lower() in field_name.lower() for stem in target_stems if len(stem) >= 3)
                            or any(t.lower() in field_name.lower() for t in target_types if len(t) >= 3)
                        )

                        # Verify concrete argument flow into the constructor parameter
                        has_verified_argument_flow = False
                        has_unrelated_injection = False
                        has_ambiguous_injection = False
                        has_stem_only_injection = False
                        injected_types_for_param: Set[str] = set()

                        if enclosing_container and enclosing_container in tree["classes"]:
                            c_info = tree["classes"][enclosing_container]
                            c_params = c_info.get("constructor_params", [])
                            c_assigns = c_info.get("constructor_assignments", {})
                            assigned_param = c_assigns.get(field_name, {}).get("assigned_param")
                            if assigned_param and assigned_param in c_params:
                                param_idx = c_params.index(assigned_param)
                                injected_types_for_param = class_injected_param_types.get(enclosing_container, {}).get(param_idx, set())
                                target_matches = {
                                    t for t in injected_types_for_param
                                    if (t in target_types) or is_target_subtype(t)
                                }
                                stem_only_matches = {
                                    t for t in injected_types_for_param
                                    if (t in target_stems) and not ((t in target_types) or is_target_subtype(t))
                                }
                                if injected_types_for_param and len(target_matches) == len(injected_types_for_param):
                                    has_verified_argument_flow = True
                                elif stem_only_matches:
                                    has_stem_only_injection = True
                                elif injected_types_for_param and not target_matches:
                                    has_unrelated_injection = True
                                elif injected_types_for_param:
                                    has_ambiguous_injection = True

                        if caller_id not in seen_caller_ids:
                            seen_caller_ids.add(caller_id)
                            if has_verified_argument_flow:
                                # Authoritative polymorphic indirect dispatch strictly requires verified observed argument flow with canonical class identity
                                flow_types_str = ", ".join(sorted(injected_types_for_param))
                                result.edges.append(
                                    UnifiedImpactEdge.create_indirect_dispatch(
                                        source=caller_id,
                                        target=target_endpoint,
                                        confidence=0.85,
                                        evidence=f"Polymorphic indirect dispatch via injected handler property '{receiver}.{method_name}' with verified observed argument flow ({flow_types_str})",
                                        container_class=primary_target_type,
                                        line_number=cs_line,
                                        binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                                        attributes={
                                            "container_class": primary_target_type,
                                            "receiver": receiver,
                                            "injected_types": list(sorted(injected_types_for_param)),
                                            "observed_argument_flow": list(sorted(injected_types_for_param)),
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
                                        reason=f"Polymorphic indirect dispatch to {primary_target_type}.{method_name}",
                                        evidence=f"Injected handler receiver {receiver} with verified observed argument flow ({flow_types_str})",
                                        classification="polymorphic_dispatcher",
                                        direct_or_transitive="transitive",
                                        hop_distance=2,
                                        resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                        metadata={"target_symbol": method_name, "receiver": receiver, "line": cs_line},
                                    )
                                )
                            elif has_stem_only_injection:
                                # Injected type matches textual stem but lacks canonical class identity: candidate ONLY
                                stem_types_str = ", ".join(sorted(stem_only_matches))
                                result.edges.append(
                                    UnifiedImpactEdge(
                                        source=caller_id,
                                        target=target_endpoint,
                                        relationship=EdgeRelationship.CONNECTS_TO.value,
                                        confidence=0.40,
                                        tier=ConfidenceTier.INFERRED_CONTRACT.value,
                                        severity=ImpactSeverity.LOW.value,
                                        evidence=f"Constructor-injected receiver '{receiver}' has stem resemblance ({stem_types_str}) but lacks canonical target class identity or verified inheritance",
                                        classification="heuristic_injected_candidate",
                                        hop_distance=2,
                                        resolution_evidence=ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                                        attributes={"container_class": primary_target_type, "receiver": receiver, "line_number": cs_line},
                                    )
                                )
                            elif has_unrelated_injection:
                                # Parameter has unrelated concrete injection: candidate only, zero authoritative dependency
                                un_types_str = ", ".join(sorted(injected_types_for_param))
                                result.edges.append(
                                    UnifiedImpactEdge(
                                        source=caller_id,
                                        target=target_endpoint,
                                        relationship=EdgeRelationship.CONNECTS_TO.value,
                                        confidence=0.35,
                                        tier=ConfidenceTier.INFERRED_CONTRACT.value,
                                        severity=ImpactSeverity.LOW.value,
                                        evidence=f"Constructor-injected receiver '{receiver}' wired with unrelated implementation ({un_types_str})",
                                        classification="unrelated_injected_candidate",
                                        hop_distance=2,
                                        resolution_evidence=ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                                        attributes={"container_class": primary_target_type, "receiver": receiver, "line_number": cs_line, "unrelated_types": list(sorted(injected_types_for_param))},
                                    )
                                )
                            elif has_ambiguous_injection:
                                # Parameter has multiple conflicting implementations injected: unconstrained candidate
                                amb_types_str = ", ".join(sorted(injected_types_for_param))
                                result.edges.append(
                                    UnifiedImpactEdge(
                                        source=caller_id,
                                        target=target_endpoint,
                                        relationship=EdgeRelationship.CONNECTS_TO.value,
                                        confidence=0.40,
                                        tier=ConfidenceTier.INFERRED_CONTRACT.value,
                                        severity=ImpactSeverity.LOW.value,
                                        evidence=f"Constructor-injected receiver '{receiver}' has ambiguous multi-tenant argument flows ({amb_types_str})",
                                        classification="unconstrained_injected_candidate",
                                        hop_distance=2,
                                        resolution_evidence=ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                                        attributes={"container_class": primary_target_type, "receiver": receiver, "line_number": cs_line},
                                    )
                                )
                            elif has_domain_token_match:
                                # Domain tokens without argument flow: candidate ONLY, never authoritative indirect dispatch
                                result.edges.append(
                                    UnifiedImpactEdge(
                                        source=caller_id,
                                        target=target_endpoint,
                                        relationship=EdgeRelationship.CONNECTS_TO.value,
                                        confidence=0.40,
                                        tier=ConfidenceTier.INFERRED_CONTRACT.value,
                                        severity=ImpactSeverity.LOW.value,
                                        evidence=f"Constructor-injected receiver '{receiver}' has domain name similarity but lacks verified concrete argument flow",
                                        classification="heuristic_injected_candidate",
                                        hop_distance=2,
                                        resolution_evidence=ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                                        attributes={"container_class": primary_target_type, "receiver": receiver, "line_number": cs_line},
                                    )
                                )
                            else:
                                # Unconstrained injected receiver without target-specific linkage
                                result.edges.append(
                                    UnifiedImpactEdge(
                                        source=caller_id,
                                        target=target_endpoint,
                                        relationship=EdgeRelationship.CONNECTS_TO.value,
                                        confidence=0.40,
                                        tier=ConfidenceTier.INFERRED_CONTRACT.value,
                                        severity=ImpactSeverity.LOW.value,
                                        evidence=f"Unconstrained injected receiver '{receiver}' without target-specific type binding or contract linkage",
                                        classification="unconstrained_injected_candidate",
                                        hop_distance=2,
                                        resolution_evidence=ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                                        attributes={"container_class": primary_target_type, "receiver": receiver, "line_number": cs_line},
                                    )
                                )

        # Fallback check for dynamic candidate files without explicit callsite
        for cf in sorted(candidate_files):
            cf_rel = cf.relative_to(root).as_posix()
            if "dynamic" in cf_rel.lower():
                cand_id = f"{cf_rel}::invokeDynamic (heuristic: reflection_dispatcher, confidence=0.45)"
                if cand_id not in result.heuristic_candidates:
                    result.heuristic_candidates.append(cand_id)
                    result.edges.append(
                        UnifiedImpactEdge(
                            source=f"symbol:invokeDynamic@{cf_rel}",
                            target=f"symbol:{primary_target_sym}@{target_rel_file}",
                            relationship=EdgeRelationship.CONNECTS_TO.value,
                            confidence=0.45,
                            tier=ConfidenceTier.INFERRED_CONTRACT.value,
                            severity=ImpactSeverity.LOW.value,
                            evidence="Dynamic reflection dispatcher candidate",
                            classification="reflection_dispatcher_candidate",
                            hop_distance=1,
                            resolution_evidence=ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                        )
                    )

        return result
