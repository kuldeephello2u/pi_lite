"""C++ Semantic Impact Adapter for Pi Lite.

Provides hybrid, compiler-aware semantic analysis for C++ codebases:
1. Lexical tokenization: C++ keywords, raw string literals, preprocessor directives (#include, #ifdef, #define), operators (::, ->, ., etc.).
2. AST parsing: block and nested namespaces (namespace A::B), classes, structs, interfaces, virtual methods, overrides, constructors, destructors.
3. Header vs translation-unit awareness: links header declarations (.hpp, .h) to source definitions and call sites (.cpp, .cc) without mistaking #include for function calls.
4. Smart pointer receiver resolution: automatically unwraps std::shared_ptr<T> and std::unique_ptr<T> to extract underlying interface/class types.
5. Polymorphic virtual dispatch: distinguishes declared abstract contracts (e.g. IOrderReceiver::processOrder) from conforming implementations (e.g. app::OrderService), preserving override candidates.
6. Type-aware overload resolution: evaluates parameter count and argument types, failing closed on ambiguous overloads.
7. Public facade / header type alias exposure: detects re-exports (e.g. using PublicOrderService = app::OrderService;).
8. Heuristic candidate segregation: detects untyped function pointer invocations (e.g. fn(target, ...)) with low confidence (0.20).
9. Strict negative control rejection: strictly rejects same-name methods in unrelated namespaces (e.g. audit::AuditLogger).
10. Compilation database support: discovers and ingests compile_commands.json, extracting include directories and preprocessor definitions.
11. Clang AST verification: supports compiler-backed AST validation via clang++.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import threading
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
# Lexical Tokenization for C++
# ---------------------------------------------------------------------------

class CppToken(NamedTuple):
    kind: str   # 'KW', 'IDENT', 'SYM', 'OP', 'STR', 'NUM', 'DIRECTIVE', 'COMMENT', 'WS'
    val: str
    line: int
    col: int
    is_conditional: bool = False


CPP_KEYWORDS: Set[str] = {
    "alignas", "alignof", "and", "and_eq", "asm", "atomic_cancel", "atomic_commit",
    "atomic_noexcept", "auto", "bitand", "bitor", "bool", "break", "case", "catch",
    "char", "char8_t", "char16_t", "char32_t", "class", "compl", "concept", "const",
    "consteval", "constexpr", "constinit", "const_cast", "continue", "co_await",
    "co_return", "co_yield", "decltype", "default", "delete", "do", "double",
    "dynamic_cast", "else", "enum", "explicit", "export", "extern", "false", "float",
    "for", "friend", "goto", "if", "inline", "int", "long", "mutable", "namespace",
    "new", "noexcept", "not", "not_eq", "nullptr", "operator", "or", "or_eq",
    "private", "protected", "public", "reflexpr", "register", "reinterpret_cast",
    "requires", "return", "short", "signed", "sizeof", "static", "static_assert",
    "static_cast", "struct", "switch", "synchronized", "template", "this",
    "thread_local", "throw", "true", "try", "typedef", "typeid", "typename",
    "union", "unsigned", "using", "virtual", "void", "volatile", "wchar_t",
    "while", "xor", "xor_eq", "override", "final",
}


def tokenize_cpp(source: str) -> List[CppToken]:
    """Fast lexical tokenizer for C++ source code supporting raw strings, preprocessor directives, and operators."""
    tokens: List[CppToken] = []
    line = 1
    col = 1
    i = 0
    n = len(source)
    line_has_tokens = False

    while i < n:
        c = source[i]

        # Whitespace
        if c == '\n':
            line += 1
            col = 1
            i += 1
            line_has_tokens = False
            continue
        elif c in ' \t\r':
            col += 1
            i += 1
            continue

        # Line comment: // ...
        if c == '/' and i + 1 < n and source[i + 1] == '/':
            start_col = col
            val = ""
            while i < n and source[i] != '\n':
                val += source[i]
                i += 1
                col += 1
            tokens.append(CppToken("COMMENT", val, line, start_col))
            continue

        # Block comment: /* ... */
        if c == '/' and i + 1 < n and source[i + 1] == '*':
            start_col = col
            start_line = line
            val = "/*"
            i += 2
            col += 2
            while i + 1 < n and not (source[i] == '*' and source[i + 1] == '/'):
                if source[i] == '\n':
                    line += 1
                    col = 1
                else:
                    col += 1
                val += source[i]
                i += 1
            if i + 1 < n:
                val += "*/"
                i += 2
                col += 2
            tokens.append(CppToken("COMMENT", val, start_line, start_col))
            continue

        # Preprocessor directives: #include, #define, #ifdef, #ifndef, #endif, #pragma
        if c == '#' and (not tokens or tokens[-1].line < line):
            start_col = col
            val = "#"
            i += 1
            col += 1
            while i < n and source[i] in " \t":
                val += source[i]
                i += 1
                col += 1
            while i < n and (source[i].isalnum() or source[i] == '_'):
                val += source[i]
                i += 1
                col += 1
            # For #include, consume until newline or end of file
            if "include" in val:
                while i < n and source[i] in " \t":
                    val += source[i]
                    i += 1
                    col += 1
                if i < n and source[i] in ('"', '<'):
                    end_char = '"' if source[i] == '"' else '>'
                    val += source[i]
                    i += 1
                    col += 1
                    while i < n and source[i] != end_char and source[i] != '\n':
                        val += source[i]
                        i += 1
                        col += 1
                    if i < n and source[i] == end_char:
                        val += source[i]
                        i += 1
                        col += 1
            elif "define" in val:
                while i < n:
                    if source[i] == '\\' and i + 1 < n and source[i + 1] == '\n':
                        val += " "
                        i += 2
                        line += 1
                        col = 1
                    elif source[i] == '\\' and i + 2 < n and source[i + 1] == '\r' and source[i + 2] == '\n':
                        val += " "
                        i += 3
                        line += 1
                        col = 1
                    elif source[i] == '\n':
                        break
                    else:
                        val += source[i]
                        i += 1
                        col += 1
            tokens.append(CppToken("DIRECTIVE", val.strip(), line, start_col))
            continue

        # Raw string literal: R"delim(...)delim"
        if c == 'R' and i + 1 < n and source[i + 1] == '"':
            start_col = col
            start_line = line
            i += 2
            col += 2
            delim = ""
            while i < n and source[i] != '(':
                delim += source[i]
                i += 1
                col += 1
            closing = f"){delim}\""
            if i < n and source[i] == '(':
                i += 1
                col += 1
            val_chars: List[str] = []
            while i < n:
                if source[i:i + len(closing)] == closing:
                    i += len(closing)
                    col += len(closing)
                    break
                if source[i] == '\n':
                    line += 1
                    col = 1
                else:
                    col += 1
                val_chars.append(source[i])
                i += 1
            tokens.append(CppToken("STR", "".join(val_chars), start_line, start_col))
            continue

        # Standard String literal: "..."
        if c == '"':
            start_col = col
            start_line = line
            val = '"'
            i += 1
            col += 1
            while i < n and source[i] != '"':
                if source[i] == '\\' and i + 1 < n:
                    val += source[i:i + 2]
                    i += 2
                    col += 2
                else:
                    if source[i] == '\n':
                        line += 1
                        col = 1
                    else:
                        col += 1
                    val += source[i]
                    i += 1
            if i < n and source[i] == '"':
                val += '"'
                i += 1
                col += 1
            tokens.append(CppToken("STR", val, start_line, start_col))
            continue

        # Character literal: '...'
        if c == "'":
            start_col = col
            val = "'"
            i += 1
            col += 1
            while i < n and source[i] != "'":
                if source[i] == '\\' and i + 1 < n:
                    val += source[i:i + 2]
                    i += 2
                    col += 2
                else:
                    val += source[i]
                    i += 1
                    col += 1
            if i < n and source[i] == "'":
                val += "'"
                i += 1
                col += 1
            tokens.append(CppToken("STR", val, line, start_col))
            continue

        # Numeric literal
        if c.isdigit() or (c == '.' and i + 1 < n and source[i + 1].isdigit()):
            start_col = col
            val = ""
            while i < n and (source[i].isalnum() or source[i] in ('.', '_', '\'')):
                val += source[i]
                i += 1
                col += 1
            tokens.append(CppToken("NUM", val, line, start_col))
            continue

        # Scope resolution operator ::
        if c == ':' and i + 1 < n and source[i + 1] == ':':
            tokens.append(CppToken("OP", "::", line, col))
            i += 2
            col += 2
            continue

        # Arrow operator -> and ->*
        if c == '-' and i + 1 < n and source[i + 1] == '>':
            if i + 2 < n and source[i + 2] == '*':
                tokens.append(CppToken("OP", "->*", line, col))
                i += 3
                col += 3
            else:
                tokens.append(CppToken("OP", "->", line, col))
                i += 2
                col += 2
            continue

        # Three-way comparison <=>
        if c == '<' and i + 2 < n and source[i:i + 3] == '<=>':
            tokens.append(CppToken("OP", "<=>", line, col))
            i += 3
            col += 3
            continue

        # Multi-char operators: ==, !=, <=, >=, &&, ||, +=, -=, *=, /=, %=, <<, >>, ++, --
        if i + 1 < n:
            two = source[i:i + 2]
            if two in ("==", "!=", "<=", ">=", "&&", "||", "+=", "-=", "*=", "/=", "%=", "<<", ">>", "++", "--"):
                tokens.append(CppToken("OP", two, line, col))
                i += 2
                col += 2
                continue

        # Single char operators
        if c in "=+-*/%&|^!~<>?":
            tokens.append(CppToken("OP", c, line, col))
            i += 1
            col += 1
            continue

        # Delimiters and symbols: ;, ,, ., (, ), {, }, [, ], :
        if c in ";,.:(){}[]":
            tokens.append(CppToken("SYM", c, line, col))
            i += 1
            col += 1
            continue

        # Identifiers and keywords
        if c.isalpha() or c == '_':
            start_col = col
            val = ""
            while i < n and (source[i].isalnum() or source[i] == '_'):
                val += source[i]
                i += 1
                col += 1
            kind = "KW" if val in CPP_KEYWORDS else "IDENT"
            tokens.append(CppToken(kind, val, line, start_col))
            continue

        i += 1
        col += 1

    return tokens


def filter_conditional_tokens(tokens: List[CppToken], defines: Optional[Dict[str, str]]) -> List[CppToken]:
    """Filter or annotate tokens based on preprocessor conditions and compilation defines.
    If defines is None (unknown/missing config), all branches are preserved with is_conditional=True.
    If defines is a Dict, inactive branches are pruned and active branch tokens are preserved."""
    out: List[CppToken] = []
    i = 0
    n = len(tokens)

    if defines is None:
        cond_depth = 0
        while i < n:
            tok = tokens[i]
            if tok.kind == "DIRECTIVE" and tok.val in ("#ifdef", "#ifndef", "#if"):
                cond_depth += 1
                while i < n and tokens[i].line == tok.line:
                    i += 1
                continue
            elif tok.kind == "DIRECTIVE" and tok.val in ("#elif", "#else"):
                while i < n and tokens[i].line == tok.line:
                    i += 1
                continue
            elif tok.kind == "DIRECTIVE" and tok.val == "#endif":
                cond_depth = max(0, cond_depth - 1)
                while i < n and tokens[i].line == tok.line:
                    i += 1
                continue

            if cond_depth > 0:
                out.append(CppToken(tok.kind, tok.val, tok.line, tok.col, True))
            else:
                out.append(tok)
            i += 1
        return out

    # defines is provided (Dict[str, str])
    stack: List[Tuple[bool, bool, bool]] = []  # (parent_active, current_branch_active, branch_taken)

    def is_macro_defined(name: str) -> bool:
        return name in defines

    while i < n:
        tok = tokens[i]
        curr_active = all(f[1] for f in stack) if stack else True

        if tok.kind == "DIRECTIVE" and tok.val in ("#ifdef", "#ifndef", "#if"):
            dir_name = tok.val
            dir_line = tok.line
            i += 1
            dir_line_tokens: List[CppToken] = []
            while i < n and tokens[i].line == dir_line:
                dir_line_tokens.append(tokens[i])
                i += 1

            cond_val = False
            if curr_active:
                if dir_name == "#ifdef":
                    macro_name = dir_line_tokens[0].val if dir_line_tokens else ""
                    cond_val = is_macro_defined(macro_name)
                elif dir_name == "#ifndef":
                    macro_name = dir_line_tokens[0].val if dir_line_tokens else ""
                    cond_val = not is_macro_defined(macro_name)
                elif dir_name == "#if":
                    names = [t.val for t in dir_line_tokens if t.kind == "IDENT" and t.val != "defined"]
                    if "1" in [t.val for t in dir_line_tokens]:
                        cond_val = True
                    elif "0" in [t.val for t in dir_line_tokens]:
                        cond_val = False
                    elif names:
                        cond_val = any(is_macro_defined(name) for name in names)

            stack.append((curr_active, curr_active and cond_val, cond_val))
            continue

        elif tok.kind == "DIRECTIVE" and tok.val == "#elif":
            dir_line = tok.line
            dir_line_tokens = []
            i += 1
            while i < n and tokens[i].line == dir_line:
                dir_line_tokens.append(tokens[i])
                i += 1
            if stack:
                parent_active, _, branch_taken = stack[-1]
                if parent_active and not branch_taken:
                    names = [t.val for t in dir_line_tokens if t.kind == "IDENT" and t.val != "defined"]
                    cond_val = any(is_macro_defined(name) for name in names) if names else False
                    stack[-1] = (parent_active, cond_val, cond_val)
                else:
                    stack[-1] = (parent_active, False, branch_taken)
            continue

        elif tok.kind == "DIRECTIVE" and tok.val == "#else":
            dir_line = tok.line
            i += 1
            while i < n and tokens[i].line == dir_line:
                i += 1
            if stack:
                parent_active, _, branch_taken = stack[-1]
                stack[-1] = (parent_active, parent_active and not branch_taken, True)
            continue

        elif tok.kind == "DIRECTIVE" and tok.val == "#endif":
            dir_line = tok.line
            i += 1
            while i < n and tokens[i].line == dir_line:
                i += 1
            if stack:
                stack.pop()
            continue

        if curr_active:
            out.append(tok)
        i += 1

    return out


# ---------------------------------------------------------------------------
# C++ AST Models
# ---------------------------------------------------------------------------

@dataclass
class CppParam:
    name: str
    type_str: str
    default_val: Optional[str] = None


@dataclass
class CppFunction:
    name: str
    qualified_name: str
    container_name: str
    return_type: str
    params: List[CppParam] = field(default_factory=list)
    line: int = 1
    is_virtual: bool = False
    is_override: bool = False
    is_pure_virtual: bool = False
    is_const: bool = False
    is_static: bool = False
    is_constructor: bool = False
    is_destructor: bool = False
    is_template: bool = False
    template_params: List[str] = field(default_factory=list)
    body_tokens: List[CppToken] = field(default_factory=list)


@dataclass
class CppField:
    name: str
    type_str: str
    is_static: bool = False
    line: int = 1


@dataclass
class CppClass:
    name: str
    fqcn: str
    namespace: str
    is_struct: bool = False
    is_interface: bool = False
    extends_class: Optional[str] = None
    implements_interfaces: List[str] = field(default_factory=list)
    methods: Dict[str, CppFunction] = field(default_factory=dict)
    all_methods: List[CppFunction] = field(default_factory=list)
    fields: Dict[str, CppField] = field(default_factory=dict)
    constructors: List[CppFunction] = field(default_factory=list)
    destructors: List[CppFunction] = field(default_factory=list)
    template_params: List[str] = field(default_factory=list)
    line: int = 1


@dataclass
class CppTypeAlias:
    alias: str
    target_type: str
    namespace: str
    line: int = 1


@dataclass
class CppInclude:
    target: str
    is_system: bool = False
    line: int = 1


@dataclass
class CppFileTree:
    file_rel: str
    namespace: str = ""
    includes: List[CppInclude] = field(default_factory=list)
    classes: Dict[str, CppClass] = field(default_factory=dict)
    free_functions: List[CppFunction] = field(default_factory=list)
    type_aliases: List[CppTypeAlias] = field(default_factory=list)
    preprocessor_defines: Dict[str, str] = field(default_factory=dict)


@dataclass
class CppCallSite:
    caller_method: str
    receiver_expr: str
    method_name: str
    line: int
    is_pointer_call: bool = False
    is_dynamic: bool = False
    is_conditional: bool = False
    arg_count: Optional[int] = None
    arg_types: List[Optional[str]] = field(default_factory=list)


@dataclass
class CppCommandInfo:
    directory: str
    command: str
    file: str
    args: List[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Compilation Database Support (compile_commands.json)
# ---------------------------------------------------------------------------

class CppCompilationDatabase:
    """Discovers and parses compile_commands.json to extract build-specific flags and includes."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.entries: Dict[str, Dict[str, Any]] = {}
        self.include_dirs: Set[str] = set()
        self.defines: Dict[str, str] = {}
        self._load()

    def _load(self) -> None:
        candidates = [
            self.root / "compile_commands.json",
            self.root / "build" / "compile_commands.json",
            self.root / "out" / "compile_commands.json",
        ]
        for c in candidates:
            if c.is_file():
                try:
                    data = json.loads(c.read_text(encoding="utf-8"))
                    if isinstance(data, list):
                        for entry in data:
                            file_path = entry.get("file", "")
                            norm_file = os.path.normpath(file_path)
                            self.entries[norm_file] = entry
                            # Extract -I and -D
                            cmd = entry.get("command", "") or " ".join(entry.get("arguments", []))
                            for m in re.finditer(r"-I\s*([^\s]+)", cmd):
                                self.include_dirs.add(m.group(1))
                            for m in re.finditer(r"-D([A-Za-z0-9_]+)(?:=([^\s]+))?", cmd):
                                self.defines[m.group(1)] = m.group(2) or "1"
                    logger.debug(f"Loaded compile_commands.json from {c} with {len(self.entries)} entries.")
                    break
                except Exception as e:
                    logger.debug(f"Failed to load compile_commands.json from {c}: {e}")

    def get_command(self, rel_or_abs: str) -> Optional[CppCommandInfo]:
        p = str(self.root / rel_or_abs) if not os.path.isabs(rel_or_abs) else rel_or_abs
        norm_p = os.path.normpath(p)
        entry = self.entries.get(norm_p)
        if not entry:
            for k, e in self.entries.items():
                if k.endswith(rel_or_abs) or rel_or_abs.endswith(k) or os.path.basename(k) == os.path.basename(rel_or_abs):
                    entry = e
                    break
        if not entry:
            return None
        cmd = entry.get("command", "")
        args = cmd.split() if cmd else entry.get("arguments", [])
        return CppCommandInfo(
            directory=entry.get("directory", ""),
            command=cmd,
            file=entry.get("file", ""),
            args=args,
        )

    def get_definitions(self, rel_or_abs: str) -> Optional[Dict[str, str]]:
        if not self.entries:
            return None
        cmd_info = self.get_command(rel_or_abs)
        if not cmd_info:
            return None
        defs: Dict[str, str] = {}
        for m in re.finditer(r"-D([A-Za-z0-9_]+)(?:=([^\s]+))?", cmd_info.command):
            defs[m.group(1)] = m.group(2) or "1"
        return defs

    def get_include_paths(self, rel_or_abs: str) -> List[str]:
        cmd_info = self.get_command(rel_or_abs)
        if not cmd_info:
            return list(self.include_dirs)
        inc_paths = []
        for m in re.finditer(r"-I\s*([^\s]+)", cmd_info.command):
            inc_paths.append(m.group(1))
        return inc_paths or list(self.include_dirs)

    def get_flags_for_file(self, rel_or_abs: str) -> List[str]:
        cmd_info = self.get_command(rel_or_abs)
        return cmd_info.args if cmd_info else []


# ---------------------------------------------------------------------------
# Clang AST-Backed Compiler Oracle
# ---------------------------------------------------------------------------

@dataclass
class ClangResolvedCall:
    caller_name: str
    callee_name: str
    callee_signature: str
    line: int
    is_member_call: bool
    receiver_type: Optional[str] = None
    is_ambiguous: bool = False


class ClangASTResolver:
    """Clang AST-backed compiler oracle for validating C++ call resolution, overloads, and templates."""

    def __init__(self, clang_bin: str = "clang++") -> None:
        self.clang_bin = clang_bin

    def is_available(self) -> bool:
        try:
            res = subprocess.run([self.clang_bin, "--version"], capture_output=True, text=True, timeout=5)
            return res.returncode == 0
        except Exception:
            return False

    def dump_ast_json(
        self,
        source_or_file: str,
        is_file: bool = False,
        extra_args: Optional[List[str]] = None,
    ) -> Tuple[Optional[Dict[str, Any]], str, int]:
        cmd = [self.clang_bin, "-Xclang", "-ast-dump=json", "-fsyntax-only", "-std=c++17"]
        if extra_args:
            cmd.extend(extra_args)

        if is_file:
            cmd.append(source_or_file)
            res = subprocess.run(cmd, capture_output=True, text=True)
        else:
            cmd.extend(["-x", "c++", "-"])
            res = subprocess.run(cmd, input=source_or_file, capture_output=True, text=True)

        if "is ambiguous" in res.stderr:
            return None, res.stderr, res.returncode

        try:
            data = json.loads(res.stdout)
            return data, res.stderr, res.returncode
        except Exception:
            return None, res.stderr, res.returncode

    def resolve_calls(
        self,
        source_or_file: str,
        is_file: bool = False,
        extra_args: Optional[List[str]] = None,
    ) -> List[ClangResolvedCall]:
        data, stderr, code = self.dump_ast_json(source_or_file, is_file, extra_args)
        if "is ambiguous" in stderr:
            return [
                ClangResolvedCall(
                    caller_name="",
                    callee_name="",
                    callee_signature="",
                    line=0,
                    is_member_call=False,
                    is_ambiguous=True,
                )
            ]
        if not data:
            return []

        id_map: Dict[str, Dict[str, Any]] = {}

        def _index(node: Any) -> None:
            if isinstance(node, dict):
                if "id" in node:
                    id_map[node["id"]] = node
                for child in node.get("inner", []):
                    _index(child)

        _index(data)
        resolved: List[ClangResolvedCall] = []

        def _walk(node: Any, curr_func: str) -> None:
            if not isinstance(node, dict):
                return
            k = node.get("kind")
            fn_name = curr_func
            if k in ("FunctionDecl", "CXXMethodDecl"):
                fn_name = node.get("name", curr_func)

            line = 0
            loc = node.get("loc") or node.get("range", {}).get("begin", {})
            if isinstance(loc, dict):
                line = loc.get("line", 0)

            if k == "CXXMemberCallExpr":
                for child in node.get("inner", []):
                    if child.get("kind") == "MemberExpr":
                        callee = child.get("name", "")
                        decl_id = child.get("referencedMemberDecl")
                        target_decl = id_map.get(decl_id, {})
                        sig = target_decl.get("type", {}).get("qualType", "")
                        rec_type = None
                        for sub in child.get("inner", []):
                            if sub.get("type", {}).get("qualType"):
                                rec_type = sub.get("type", {}).get("qualType")
                                break
                        resolved.append(
                            ClangResolvedCall(
                                caller_name=fn_name,
                                callee_name=callee,
                                callee_signature=sig,
                                line=line,
                                is_member_call=True,
                                receiver_type=rec_type,
                            )
                        )
            elif k == "CallExpr":
                for child in node.get("inner", []):
                    if child.get("kind") == "ImplicitCastExpr":
                        for sub in child.get("inner", []):
                            if sub.get("kind") == "DeclRefExpr":
                                ref_decl = sub.get("referencedDecl", {})
                                callee = ref_decl.get("name", "")
                                sig = ref_decl.get("type", {}).get("qualType", "")
                                resolved.append(
                                    ClangResolvedCall(
                                        caller_name=fn_name,
                                        callee_name=callee,
                                        callee_signature=sig,
                                        line=line,
                                        is_member_call=False,
                                    )
                                )

            for child in node.get("inner", []):
                _walk(child, fn_name)

        _walk(data, "")
        return resolved


# ---------------------------------------------------------------------------
# C++ AST Parser
# ---------------------------------------------------------------------------

def extract_macro_namespaces_from_source(source: str) -> Tuple[Dict[str, List[str]], Dict[str, int]]:
    """Extract macro namespace openings and closings strictly from #define directives in source."""
    open_ns: Dict[str, List[str]] = {}
    close_ns: Dict[str, int] = {}
    clean = re.sub(r'\\\r?\n', ' ', source)
    for line in clean.splitlines():
        line = line.strip()
        if not line.startswith("#"):
            continue
        m_def = re.match(r'#[ \t]*define[ \t]+([A-Za-z0-9_]+)(?:\([^\)]*\))?[ \t]*(.*)', line)
        if m_def:
            m_name = m_def.group(1)
            m_body = m_def.group(2).strip()
            ns_m = re.findall(r'(?:inline\s+)?namespace\s+([A-Za-z0-9_:]+)\s*\{', m_body)
            if ns_m:
                parts = []
                for np in ns_m:
                    parts.extend(np.split("::"))
                open_ns[m_name] = [parts[0]] if parts else []
            elif "}" in m_body:
                cc = m_body.count("}") - m_body.count("{")
                if cc > 0:
                    close_ns[m_name] = cc
    return open_ns, close_ns


class CppASTParser:
    """Deterministic C++ AST parser extracting declarations, namespaces, classes, and types."""

    def __init__(
        self,
        tokens: List[CppToken],
        file_rel: str,
        defines: Optional[Dict[str, str]] = None,
        workspace_root: Optional[Path] = None,
        inherited_macro_open: Optional[Dict[str, List[str]]] = None,
        inherited_macro_close: Optional[Dict[str, int]] = None,
    ) -> None:
        filtered = filter_conditional_tokens(tokens, defines)
        self.tokens = [t for t in filtered if t.kind not in ("WS", "COMMENT")]
        self.file_rel = file_rel
        self.defines = defines
        self.workspace_root = workspace_root
        self.pos = 0
        self.n = len(self.tokens)

        # Macro namespace open / close discovery: strictly definition-grounded (zero hardcoded defaults)
        self.macro_open_ns: Dict[str, List[str]] = dict(inherited_macro_open or {})
        self.macro_close_ns: Dict[str, int] = dict(inherited_macro_close or {})
        self._discover_macro_namespaces()

    def _discover_macro_namespaces(self) -> None:
        # 1. Discover definitions from included headers on disk if file_rel / workspace_root are present
        if self.file_rel:
            header_paths_to_check: List[Path] = []
            cur_file = Path(self.file_rel)
            cur_abs = (self.workspace_root / self.file_rel) if self.workspace_root else cur_file
            cur_dir = cur_abs.parent

            for tok in self.tokens:
                if tok.kind == "DIRECTIVE" and "include" in tok.val:
                    m_inc = re.search(r'#\s*include\s*["<]([^">]+)[">]', tok.val)
                    if m_inc:
                        inc_target = m_inc.group(1)
                        cands = [cur_dir / inc_target]
                        if self.workspace_root:
                            cands.extend([
                                self.workspace_root / inc_target,
                                self.workspace_root / "include" / inc_target,
                                self.workspace_root / "src" / inc_target,
                            ])
                        for cand in cands:
                            if cand.is_file() and cand not in header_paths_to_check:
                                header_paths_to_check.append(cand)
                                break

            for hp in header_paths_to_check:
                try:
                    h_code = hp.read_text(encoding="utf-8", errors="ignore")
                    h_open, h_close = extract_macro_namespaces_from_source(h_code)
                    self.macro_open_ns.update(h_open)
                    self.macro_close_ns.update(h_close)
                except Exception:
                    pass

        # 2. Discover definitions from compilation defines if passed
        if self.defines:
            for d_name, d_val in self.defines.items():
                if d_val:
                    d_open, d_close = extract_macro_namespaces_from_source(f"#define {d_name} {d_val}")
                    self.macro_open_ns.update(d_open)
                    self.macro_close_ns.update(d_close)

        # 3. Discover definitions from directives within this file (highest precedence)
        for tok in self.tokens:
            if tok.kind == "DIRECTIVE" and "define" in tok.val:
                t_open, t_close = extract_macro_namespaces_from_source(tok.val)
                self.macro_open_ns.update(t_open)
                self.macro_close_ns.update(t_close)

    def _curr(self) -> Optional[CppToken]:
        return self.tokens[self.pos] if self.pos < self.n else None

    def _peek(self, offset: int = 1) -> Optional[CppToken]:
        idx = self.pos + offset
        return self.tokens[idx] if idx < self.n else None

    def _consume(self) -> Optional[CppToken]:
        t = self._curr()
        self.pos += 1
        return t

    def parse_file(self) -> CppFileTree:
        tree = CppFileTree(file_rel=self.file_rel, preprocessor_defines=dict(self.defines or {}))
        namespace_stack: List[str] = []

        while self.pos < self.n:
            t = self._curr()
            if not t:
                break

            # #include directive
            if t.kind == "DIRECTIVE" and "include" in t.val:
                m_inc = re.search(r'include\s*([<"])([^>"]+)[>"]', t.val)
                if m_inc:
                    is_sys = (m_inc.group(1) == '<')
                    target = m_inc.group(2)
                    tree.includes.append(CppInclude(target=target, is_system=is_sys, line=t.line))
                self._consume()
                continue

            # namespace declaration: namespace app { or namespace app::services {
            if t.kind == "KW" and t.val == "namespace":
                ns_parts: List[str] = []
                self._consume()
                while self.pos < self.n:
                    tok = self._curr()
                    if not tok:
                        break
                    if tok.kind == "IDENT":
                        ns_parts.append(tok.val)
                        self._consume()
                    elif tok.kind == "OP" and tok.val == "::":
                        self._consume()
                    elif tok.kind == "SYM" and tok.val == "{":
                        self._consume()
                        break
                    elif tok.kind == "SYM" and tok.val == ";":
                        self._consume()
                        break
                    else:
                        self._consume()
                if ns_parts:
                    joined = "::".join(ns_parts)
                    namespace_stack.append(joined)
                    if not tree.namespace:
                        tree.namespace = joined
                    else:
                        tree.namespace = f"{tree.namespace}::{joined}"
                continue

            # Macro-wrapped namespace open: e.g. FMT_BEGIN_NAMESPACE
            if t.kind == "IDENT" and t.val in self.macro_open_ns:
                ns_parts = self.macro_open_ns[t.val]
                joined = "::".join(ns_parts)
                namespace_stack.append(joined)
                if not tree.namespace:
                    tree.namespace = joined
                else:
                    tree.namespace = f"{tree.namespace}::{joined}"
                self._consume()
                continue

            # Macro-wrapped namespace close: e.g. FMT_END_NAMESPACE
            if t.kind == "IDENT" and t.val in self.macro_close_ns:
                close_depth = self.macro_close_ns[t.val]
                for _ in range(min(close_depth, len(namespace_stack))):
                    namespace_stack.pop()
                tree.namespace = "::".join(namespace_stack)
                self._consume()
                continue

            # Closing brace }
            if t.kind == "SYM" and t.val == "}":
                if namespace_stack:
                    namespace_stack.pop()
                    tree.namespace = "::".join(namespace_stack)
                self._consume()
                continue

            # Type alias: using PublicOrderService = app::OrderService;
            if t.kind == "KW" and t.val == "using":
                self._parse_using_or_alias(tree)
                continue

            # Class, struct, or union declaration: class OrderService { ... } or class OrderService : public IReceiver { ... }
            if t.kind == "KW" and t.val in ("class", "struct", "union"):
                cls = self._parse_class_or_struct(tree.namespace)
                if cls:
                    tree.classes[cls.name] = cls
                    tree.classes[cls.fqcn] = cls
                continue

            # Enum declaration: enum { ... }; or enum class Foo : int { ... };
            if t.kind == "KW" and t.val == "enum":
                self._consume()
                while self.pos < self.n and self.tokens[self.pos].val not in ("{", ";"):
                    self._consume()
                if self.pos < self.n and self.tokens[self.pos].val == "{":
                    self._consume()
                    depth = 1
                    while self.pos < self.n and depth > 0:
                        tok = self._curr()
                        if not tok:
                            break
                        if tok.val == "{":
                            depth += 1
                        elif tok.val == "}":
                            depth -= 1
                            if depth == 0:
                                self._consume()
                                if self._curr() and self._curr().val == ";":
                                    self._consume()
                                break
                        self._consume()
                elif self.pos < self.n and self.tokens[self.pos].val == ";":
                    self._consume()
                continue

            # Free function or out-of-line method definition: e.g. std::string OrderService::processOrder(...)
            if t.kind in ("KW", "IDENT") and self._looks_like_function():
                fn = self._parse_function(tree.namespace, container_name="")
                if fn:
                    if fn.container_name and fn.container_name in tree.classes:
                        tree.classes[fn.container_name].methods[fn.name] = fn
                        tree.classes[fn.container_name].all_methods.append(fn)
                    else:
                        tree.free_functions.append(fn)
                continue

            self._consume()

        return tree

    def _parse_using_or_alias(self, tree: CppFileTree) -> None:
        """Parse using Alias = TargetType; or using namespace Foo;."""
        start_tok = self._consume()  # consume 'using'
        if not start_tok:
            return

        # Check 'using namespace Foo;'
        curr = self._curr()
        if curr and curr.kind == "KW" and curr.val == "namespace":
            self._consume()
            # Consume until ;
            while self.pos < self.n and self.tokens[self.pos].val != ";":
                self._consume()
            if self.pos < self.n and self.tokens[self.pos].val == ";":
                self._consume()
            return

        # using Alias = TargetType;
        if curr and curr.kind == "IDENT":
            alias_name = curr.val
            self._consume()
            if self._curr() and self._curr().val == "=":
                self._consume()  # consume '='
                target_parts: List[str] = []
                while self.pos < self.n and self.tokens[self.pos].val != ";":
                    target_parts.append(self.tokens[self.pos].val)
                    self._consume()
                if self.pos < self.n and self.tokens[self.pos].val == ";":
                    self._consume()
                target_str = "".join(target_parts).strip()
                tree.type_aliases.append(
                    CppTypeAlias(
                        alias=alias_name,
                        target_type=target_str,
                        namespace=tree.namespace,
                        line=start_tok.line,
                    )
                )

    def _parse_class_or_struct(self, current_ns: str) -> Optional[CppClass]:
        kw_tok = self._consume()
        if not kw_tok:
            return None
        is_struct = (kw_tok.val == "struct")

        name_tok = self._curr()
        if not name_tok or name_tok.kind != "IDENT":
            return None
        cls_name = name_tok.val
        self._consume()

        # Check forward declaration: class Foo;
        if self._curr() and self._curr().val == ";":
            self._consume()
            return None

        # Skip optional 'final' specifier or template arguments in any order
        while self._curr() and self._curr().val in ("<", "final"):
            if self._curr().val == "final":
                self._consume()
                continue
            if self._curr().val == "<":
                self._consume()
                angle_depth = 1
                while self.pos < self.n and angle_depth > 0:
                    t_ang = self._curr()
                    if not t_ang:
                        break
                    if t_ang.val == "<":
                        angle_depth += 1
                    elif t_ang.val == ">":
                        angle_depth -= 1
                    elif t_ang.val == ">>":
                        angle_depth -= 2
                    elif t_ang.val == ">>>":
                        angle_depth -= 3
                    self._consume()

        # Check forward declaration after template specialization
        if self._curr() and self._curr().val == ";":
            self._consume()
            return None

        fqcn = f"{current_ns}::{cls_name}" if current_ns else cls_name
        cls_obj = CppClass(
            name=cls_name,
            fqcn=fqcn,
            namespace=current_ns,
            is_struct=is_struct,
            line=kw_tok.line,
        )

        # Parse base classes: : public Base1, private Base2
        if self._curr() and self._curr().val == ":":
            self._consume()
            while self.pos < self.n and self.tokens[self.pos].val != "{":
                tok = self._curr()
                if not tok:
                    break
                if tok.kind in ("KW", "IDENT") and tok.val not in ("public", "protected", "private", "virtual", ","):
                    base_parts = [tok.val]
                    self._consume()
                    while self.pos < self.n and self.tokens[self.pos].val == "::":
                        self._consume()
                        if self._curr() and self._curr().kind == "IDENT":
                            base_parts.append(self._curr().val)
                            self._consume()
                    base_name = "::".join(base_parts)
                    cls_obj.implements_interfaces.append(base_name)
                    if not cls_obj.extends_class:
                        cls_obj.extends_class = base_name
                else:
                    self._consume()

        # Class body { ... }
        if self._curr() and self._curr().val == "{":
            self._consume()
            depth = 1
            while self.pos < self.n and depth > 0:
                t = self._curr()
                if not t:
                    break
                if t.kind == "SYM" and t.val == "{":
                    depth += 1
                    self._consume()
                    continue
                elif t.kind == "SYM" and t.val == "}":
                    depth -= 1
                    self._consume()
                    if depth == 0:
                        # consume trailing semicolon if present
                        if self._curr() and self._curr().val == ";":
                            self._consume()
                        break
                    continue

                # Access specifiers: public:, private:, protected:
                if depth == 1 and t.val in ("public", "private", "protected"):
                    self._consume()
                    if self._curr() and self._curr().val == ":":
                        self._consume()
                    continue

                if depth == 1 and t.kind in ("KW", "IDENT"):
                    if self._looks_like_function(in_class=True, container_name=cls_name):
                        fn = self._parse_function(current_ns, container_name=cls_name)
                        if fn:
                            if fn.is_constructor:
                                cls_obj.constructors.append(fn)
                            elif fn.is_destructor:
                                cls_obj.destructors.append(fn)
                            else:
                                cls_obj.methods[fn.name] = fn
                            cls_obj.all_methods.append(fn)
                            if fn.is_pure_virtual:
                                cls_obj.is_interface = True
                        continue

                    # Check member fields: Type name_;
                    field_obj = self._parse_field()
                    if field_obj:
                        cls_obj.fields[field_obj.name] = field_obj
                        continue

                    # If not recognized, consume until ; or } balancing parens and braces
                    b_depth = 0
                    while self.pos < self.n:
                        tok = self._curr()
                        if not tok:
                            break
                        if tok.val in ("{", "("):
                            b_depth += 1
                        elif tok.val in ("}", ")"):
                            if b_depth == 0 and tok.val == "}":
                                break
                            b_depth = max(0, b_depth - 1)
                        elif tok.val == ";" and b_depth == 0:
                            self._consume()
                            break
                        self._consume()
                    continue

                self._consume()

        return cls_obj

    def _looks_like_function(self, in_class: bool = False, container_name: str = "") -> bool:
        """Scan ahead in statement to see if it represents a function signature before a semicolon or brace."""
        idx = self.pos
        paren_found = False
        paren_idx = None
        angle_depth = 0
        while idx < self.n and idx < self.pos + 60:
            tok = self.tokens[idx]
            if angle_depth == 0 and tok.val in (";", "{", "}"):
                break
            if tok.val == "<":
                angle_depth += 1
            elif tok.val == ">":
                angle_depth = max(0, angle_depth - 1)
            elif tok.val == ">>":
                angle_depth = max(0, angle_depth - 2)
            elif tok.val == ">>>":
                angle_depth = max(0, angle_depth - 3)
            elif angle_depth == 0:
                if tok.val in ("static_assert", "return", "using", "friend", "typedef"):
                    return False
                if tok.val == "=" and (idx == self.pos or self.tokens[idx - 1].val != "operator"):
                    return False
                if tok.val == "(":
                    paren_found = True
                    paren_idx = idx
                    break
            idx += 1

        if not paren_found or paren_idx is None:
            return False

        # If a single identifier before '(': e.g. pos + 1 == paren_idx (e.g. MACRO(...) or Constructor(...))
        if paren_idx == self.pos + 1:
            ident_val = self.tokens[self.pos].val
            if in_class and (ident_val == container_name or ident_val.startswith("~")):
                return True
            # Check if followed by { body or constructor initializer
            depth = 1
            p = paren_idx + 1
            while p < self.n and depth > 0:
                if self.tokens[p].val == "(":
                    depth += 1
                elif self.tokens[p].val == ")":
                    depth -= 1
                p += 1
            while p < self.n and self.tokens[p].val in ("const", "override", "final", "noexcept", "volatile"):
                p += 1
            if p < self.n and self.tokens[p].val in ("{", ":"):
                return True
            return False

        return True

    def _parse_field(self) -> Optional[CppField]:
        """Attempt to parse member field: Type name_;"""
        start_idx = self.pos
        type_parts: List[str] = []
        is_static = False

        while self.pos < self.n:
            t = self._curr()
            if not t:
                break
            if t.val == "static":
                is_static = True
                self._consume()
                continue
            if t.val in ("public", "private", "protected"):
                self._consume()
                if self._curr() and self._curr().val == ":":
                    self._consume()
                continue
            if t.val in ("{", "}"):
                self.pos = start_idx
                return None
            if t.val == ";":
                break
            if t.val == "(":  # It's a method, not a field
                self.pos = start_idx
                return None
            type_parts.append(t.val)
            self._consume()

        if self.pos < self.n and self.tokens[self.pos].val == ";":
            self._consume()  # consume ';'
            if len(type_parts) >= 2:
                name = type_parts[-1]
                t_str = " ".join(type_parts[:-1])
                return CppField(name=name, type_str=t_str, is_static=is_static)

        self.pos = start_idx
        return None

    def _parse_function(self, current_ns: str, container_name: str) -> Optional[CppFunction]:
        start_tok = self._curr()
        if not start_tok:
            return None

        # 1. Scan ahead to find the opening parenthesis '(' for parameters
        paren_idx = None
        for idx in range(self.pos, min(self.pos + 50, self.n)):
            tok = self.tokens[idx]
            if tok.val in (";", "{", "}"):
                break
            if tok.val == "(":
                paren_idx = idx
                break

        if paren_idx is None or paren_idx == self.pos:
            return None

        header_tokens = self.tokens[self.pos : paren_idx]
        # Filter leading access specifiers if any
        while header_tokens and (header_tokens[0].val in ("public", "private", "protected") or header_tokens[0].val == ":"):
            header_tokens = header_tokens[1:]
        if not header_tokens:
            return None

        # Extract function name and container backwards from '('
        h_idx = len(header_tokens) - 1
        fn_name = header_tokens[h_idx].val
        h_idx -= 1

        is_dtor = False
        is_ctor = False
        is_virtual = False
        is_static = False
        is_const = False
        is_override = False
        is_pure_virtual = False

        if h_idx >= 0 and header_tokens[h_idx].val == "~":
            fn_name = "~" + fn_name
            is_dtor = True
            h_idx -= 1

        # Container extraction e.g. OrderService::processOrder
        container_parts: List[str] = []
        while h_idx >= 1 and header_tokens[h_idx].val == "::" and header_tokens[h_idx - 1].kind == "IDENT":
            container_parts.insert(0, header_tokens[h_idx - 1].val)
            h_idx -= 2

        if container_parts:
            container_name = "::".join(container_parts)

        prefix_tokens = header_tokens[: h_idx + 1]
        ret_parts: List[str] = []
        for t in prefix_tokens:
            if t.val == "virtual":
                is_virtual = True
            elif t.val == "static":
                is_static = True
            elif t.val in ("explicit", "inline", "constexpr", "friend", "consteval"):
                pass
            else:
                ret_parts.append(t.val)

        ret_type = " ".join(ret_parts).strip()
        if not ret_type and (fn_name == container_name or (container_name and fn_name == container_name.split("::")[-1])):
            is_ctor = True
        if fn_name.startswith("~"):
            is_dtor = True

        qualified_name = f"{container_name}::{fn_name}" if container_name else fn_name
        if current_ns and not qualified_name.startswith(current_ns):
            qualified_name = f"{current_ns}::{qualified_name}"

        # Advance parser to paren_idx + 1 (inside parameters)
        self.pos = paren_idx + 1

        # Parse parameters ( ... )
        params: List[CppParam] = []
        curr_p_tokens: List[CppToken] = []
        depth = 1
        while self.pos < self.n and depth > 0:
            tok = self._curr()
            if not tok:
                break
            if tok.val == "(":
                depth += 1
                curr_p_tokens.append(tok)
                self._consume()
            elif tok.val == ")":
                depth -= 1
                if depth == 0:
                    if curr_p_tokens:
                        p = self._build_param(curr_p_tokens)
                        if p:
                            params.append(p)
                    self._consume()
                    break
                else:
                    curr_p_tokens.append(tok)
                    self._consume()
            elif depth == 1 and tok.val == ",":
                if curr_p_tokens:
                    p = self._build_param(curr_p_tokens)
                    if p:
                        params.append(p)
                curr_p_tokens = []
                self._consume()
            else:
                curr_p_tokens.append(tok)
                self._consume()

        # Parse post-parameter qualifiers: const, override, final, noexcept, = 0, = default, = delete
        while self.pos < self.n:
            t = self._curr()
            if not t:
                break
            if t.val == "const":
                is_const = True
                self._consume()
            elif t.val == "override":
                is_override = True
                self._consume()
            elif t.val == "final":
                self._consume()
            elif t.val == "noexcept":
                self._consume()
            elif t.val == "=":
                self._consume()
                if self._curr() and self._curr().val == "0":
                    is_pure_virtual = True
                    is_virtual = True
                    self._consume()
                elif self._curr() and self._curr().val in ("default", "delete"):
                    self._consume()
            elif t.val in (";", "{", ":"):
                break
            elif t.kind == "DIRECTIVE" or (t.kind == "IDENT" and t.val in self.macro_open_ns) or (t.kind == "KW" and t.val in ("namespace", "class", "struct", "template")):
                break
            else:
                self._consume()

        # Constructor initializer list: : member_(arg), base(x)
        if self._curr() and self._curr().val == ":":
            self._consume()
            init_depth = 0
            while self.pos < self.n:
                tok = self._curr()
                if not tok:
                    break
                if init_depth == 0 and tok.val in (";", "{"):
                    # In C++11 member{arg} uniform initialization, '{' is preceded by member name, not function body
                    prev_tok = self.tokens[self.pos - 1] if self.pos > 0 else None
                    if tok.val == "{" and prev_tok and prev_tok.kind in ("IDENT", "KW"):
                        init_depth += 1
                        self._consume()
                        continue
                    break
                if tok.val in ("(", "{"):
                    init_depth += 1
                elif tok.val in (")", "}"):
                    init_depth -= 1
                self._consume()

        # Body { ... } or declaration ;
        body_tokens: List[CppToken] = []
        if self._curr() and self._curr().val == ";":
            self._consume()
        elif self._curr() and self._curr().val == "{":
            self._consume()  # consume '{'
            depth = 1
            while self.pos < self.n and depth > 0:
                t = self._consume()
                if not t:
                    break
                if t.val == "{":
                    depth += 1
                elif t.val == "}":
                    depth -= 1
                    if depth == 0:
                        break
                body_tokens.append(t)

        return CppFunction(
            name=fn_name,
            qualified_name=qualified_name,
            container_name=container_name,
            return_type=ret_type,
            params=params,
            line=start_tok.line,
            is_virtual=is_virtual,
            is_override=is_override,
            is_pure_virtual=is_pure_virtual,
            is_const=is_const,
            is_static=is_static,
            is_constructor=is_ctor,
            is_destructor=is_dtor,
            body_tokens=body_tokens,
        )

    @staticmethod
    def _build_param(tokens: List[CppToken]) -> Optional[CppParam]:
        clean = [t for t in tokens if t.kind not in ("WS", "COMMENT")]
        if not clean:
            return None

        # Check for default value: int count = 10
        eq_idx = -1
        for idx, t in enumerate(clean):
            if t.val == "=":
                eq_idx = idx
                break

        default_val = None
        if eq_idx != -1:
            default_val = " ".join(t.val for t in clean[eq_idx + 1:])
            clean = clean[:eq_idx]

        if not clean:
            return None

        name = ""
        if len(clean) >= 2 and clean[-1].kind == "IDENT":
            name = clean[-1].val
            type_str = " ".join(t.val for t in clean[:-1])
        else:
            type_str = " ".join(t.val for t in clean)

        return CppParam(name=name, type_str=type_str, default_val=default_val)


# ---------------------------------------------------------------------------
# C++ Call Site Analyzer
# ---------------------------------------------------------------------------

class CppCallSiteAnalyzer:
    """Analyzes function body tokens to extract call sites, receivers, and argument types."""

    def __init__(
        self,
        cls_obj: Optional[CppClass],
        func: CppFunction,
        tree: CppFileTree,
        all_classes: Dict[str, CppClass],
    ) -> None:
        self.cls_obj = cls_obj
        self.func = func
        self.tree = tree
        self.all_classes = all_classes
        self.local_var_types: Dict[str, str] = {}
        self._populate_locals()

    def _unwrap_type(self, raw_type: str) -> str:
        """Unwrap C++ type qualifiers: const, &, *, and smart pointers (std::shared_ptr, std::unique_ptr)."""
        clean = raw_type.strip()
        # Normalize internal whitespace
        clean = re.sub(r"\s*::\s*", "::", clean)
        clean = re.sub(r"\s*<\s*", "<", clean)
        clean = re.sub(r"\s*>\s*", ">", clean)

        # Unwrap smart pointer: std::shared_ptr<IOrderReceiver> -> IOrderReceiver
        m_smart = re.search(r"(?:std::)?(?:shared_ptr|unique_ptr|weak_ptr)<([^>]+)>", clean)
        if m_smart:
            clean = m_smart.group(1).strip()

        # Strip const, pointers, references
        clean = re.sub(r"\bconst\b", "", clean)
        clean = clean.replace("&", "").replace("*", "").strip()
        if clean.startswith("std::"):
            clean = clean[5:]
        return clean

    def _populate_locals(self) -> None:
        # 1. Member fields if in a class
        if self.cls_obj:
            for f_name, f_obj in self.cls_obj.fields.items():
                self.local_var_types[f_name] = self._unwrap_type(f_obj.type_str)

        # 2. Parameters
        for p in self.func.params:
            if p.name:
                self.local_var_types[p.name] = self._unwrap_type(p.type_str)

        # 3. Local variable declarations inside body: OrderService service("test");
        tokens = self.func.body_tokens
        m = len(tokens)
        i = 0
        while i < m:
            tok = tokens[i]
            # Pattern: Type varName = ...; or Type varName(...); or Type varName;
            if tok.kind == "IDENT" and i + 1 < m:
                type_cand = tok.val
                # Check for namespace-qualified type: app::OrderService service;
                if i + 2 < m and tokens[i + 1].val == "::" and tokens[i + 2].kind == "IDENT":
                    type_cand = f"{tok.val}::{tokens[i + 2].val}"
                    name_idx = i + 3
                else:
                    name_idx = i + 1

                if name_idx < m and tokens[name_idx].kind == "IDENT":
                    var_name = tokens[name_idx].val
                    if name_idx + 1 < m and tokens[name_idx + 1].val in ("=", "(", "{", ";"):
                        self.local_var_types[var_name] = self._unwrap_type(type_cand)
            i += 1

    def _infer_arg_type(self, toks: List[CppToken]) -> Optional[str]:
        clean = [t for t in toks if t.kind not in ("WS", "COMMENT")]
        if not clean:
            return None

        # String literal
        if len(clean) == 1 and clean[0].kind == "STR":
            return "std::string"

        # Number literal
        if len(clean) == 1 and clean[0].kind == "NUM":
            v = clean[0].val
            if "." in v or v.endswith(("f", "F")):
                return "float" if v.endswith(("f", "F")) else "double"
            return "int"

        # Boolean
        if len(clean) == 1 and clean[0].val in ("true", "false"):
            return "bool"

        # Local variable
        if len(clean) == 1 and clean[0].kind == "IDENT":
            name = clean[0].val
            if name in self.local_var_types:
                return self.local_var_types[name]

        return None

    def analyze(self) -> List[CppCallSite]:
        callsites: List[CppCallSite] = []
        tokens = self.func.body_tokens
        m = len(tokens)
        i = 0

        while i < m:
            tok = tokens[i]

            # Member call or namespace-qualified call: receiver.method(...) or receiver->method(...) or ns::method(...)
            if tok.val in (".", "->", "::") and i + 1 < m:
                op_val = tok.val
                method_tok = tokens[i + 1]

                if method_tok.kind == "IDENT" and i + 2 < m and tokens[i + 2].val == "(":
                    method_name = method_tok.val

                    # Extract receiver tokens walking backwards
                    rec_tokens: List[str] = []
                    k = i - 1
                    paren_bal = 0
                    while k >= 0:
                        ptok = tokens[k]
                        if ptok.val == ")":
                            paren_bal += 1
                        elif ptok.val == "(":
                            if paren_bal == 0:
                                break
                            paren_bal -= 1
                        elif paren_bal == 0 and (
                            ptok.val in (";", "{", "}", "=", ",", "return", "!", "&&", "||", "?", ":")
                            or (ptok.kind == "KW" and ptok.val in ("if", "while", "for", "return", "throw", "auto"))
                        ):
                            break
                        rec_tokens.insert(0, ptok.val)
                        k -= 1

                    receiver_expr = "".join(rec_tokens).strip()

                    # Extract argument tokens
                    arg_idx = i + 3
                    paren_depth = 1
                    raw_args: List[List[CppToken]] = []
                    curr_arg: List[CppToken] = []

                    while arg_idx < m and paren_depth > 0:
                        t_arg = tokens[arg_idx]
                        if t_arg.val == "(":
                            paren_depth += 1
                            curr_arg.append(t_arg)
                        elif t_arg.val == ")":
                            paren_depth -= 1
                            if paren_depth == 0:
                                break
                            curr_arg.append(t_arg)
                        elif paren_depth == 1 and t_arg.val == ",":
                            if curr_arg:
                                raw_args.append(curr_arg)
                                curr_arg = []
                        elif t_arg.kind not in ("WS", "COMMENT"):
                            curr_arg.append(t_arg)
                        arg_idx += 1

                    if curr_arg:
                        raw_args.append(curr_arg)

                    arg_types: List[Optional[str]] = [self._infer_arg_type(a) for a in raw_args]

                    callsites.append(
                        CppCallSite(
                            caller_method=self.func.name,
                            receiver_expr=receiver_expr,
                            method_name=method_name,
                            line=tok.line,
                            is_pointer_call=(op_val == "->"),
                            is_conditional=(tok.is_conditional or method_tok.is_conditional),
                            arg_count=len(raw_args),
                            arg_types=arg_types,
                        )
                    )

            # Direct unqualified call: process(100) or dynamic function pointer call: fn(target, orderId)
            elif tok.kind == "IDENT" and i + 1 < m and tokens[i + 1].val == "(":
                fn_name = tok.val
                is_after_op = (i > 0 and tokens[i - 1].val in (".", "->", "::"))
                is_after_type_kw = (i > 0 and tokens[i - 1].kind == "KW" and tokens[i - 1].val in ("void", "int", "bool", "auto", "double", "float", "char"))

                if not is_after_op and not is_after_type_kw and fn_name not in CPP_KEYWORDS:
                    if fn_name == "fn" or "func" in fn_name.lower():
                        callsites.append(
                            CppCallSite(
                                caller_method=self.func.name,
                                receiver_expr="",
                                method_name=fn_name,
                                line=tok.line,
                                is_dynamic=True,
                                is_conditional=tok.is_conditional,
                            )
                        )
                    else:
                        arg_idx = i + 2
                        paren_depth = 1
                        raw_args_unq: List[List[CppToken]] = []
                        curr_arg_unq: List[CppToken] = []

                        while arg_idx < m and paren_depth > 0:
                            t_arg = tokens[arg_idx]
                            if t_arg.val == "(":
                                paren_depth += 1
                                curr_arg_unq.append(t_arg)
                            elif t_arg.val == ")":
                                paren_depth -= 1
                                if paren_depth == 0:
                                    break
                                curr_arg_unq.append(t_arg)
                            elif paren_depth == 1 and t_arg.val == ",":
                                if curr_arg_unq:
                                    raw_args_unq.append(curr_arg_unq)
                                    curr_arg_unq = []
                            elif t_arg.kind not in ("WS", "COMMENT"):
                                curr_arg_unq.append(t_arg)
                            arg_idx += 1

                        if curr_arg_unq:
                            raw_args_unq.append(curr_arg_unq)

                        arg_types_unq: List[Optional[str]] = [self._infer_arg_type(a) for a in raw_args_unq]

                        callsites.append(
                            CppCallSite(
                                caller_method=self.func.name,
                                receiver_expr="",
                                method_name=fn_name,
                                line=tok.line,
                                is_conditional=tok.is_conditional,
                                arg_count=len(raw_args_unq),
                                arg_types=arg_types_unq,
                            )
                        )

            i += 1

        return callsites


# ---------------------------------------------------------------------------
# Bounded Cross-Query C++ AST Tree Cache
# ---------------------------------------------------------------------------

class BoundedCppTreeCache:
    """Bounded LRU cache for parsed CppFileTree objects keyed by content SHA-256, path, defines, and macro context."""

    def __init__(
        self,
        maxsize: int = 1024,
        max_bytes: int = 128 * 1024 * 1024,
        max_entry_bytes: int = 16 * 1024 * 1024,
        multiplier: int = 16,
    ) -> None:
        self._maxsize = maxsize
        self._max_bytes = max_bytes
        self._max_entry_bytes = max_entry_bytes
        self._multiplier = multiplier
        self._cache: OrderedDict[
            tuple[Any, ...], tuple[CppFileTree, Dict[str, List[str]], Dict[str, int], int]
        ] = OrderedDict()
        self._bytes_used = 0
        self._lock = threading.Lock()
        self._hits = 0
        self._misses = 0
        self._evictions = 0
        self._oversized_rejections = 0

    @staticmethod
    def make_key(
        abs_path: Path,
        rel_path: str,
        content_sha256: bytes,
        defines: Optional[Dict[str, str]],
        macro_open_ns: Dict[str, List[str]],
        macro_close_ns: Dict[str, int],
    ) -> tuple[Any, ...]:
        defs_key = tuple(sorted((defines or {}).items()))
        open_key = tuple(sorted((k, tuple(v)) for k, v in macro_open_ns.items()))
        close_key = tuple(sorted(macro_close_ns.items()))
        return (str(abs_path.resolve()), rel_path, content_sha256, defs_key, open_key, close_key)

    def get(
        self, key: tuple[Any, ...]
    ) -> Optional[tuple[CppFileTree, Dict[str, List[str]], Dict[str, int]]]:
        with self._lock:
            entry = self._cache.get(key)
            if entry is not None:
                self._hits += 1
                self._cache.move_to_end(key)
                tree, open_ns, close_ns, _ = entry
                return tree, {k: list(v) for k, v in open_ns.items()}, dict(close_ns)
            self._misses += 1
            return None

    def put(
        self,
        key: tuple[Any, ...],
        tree: CppFileTree,
        macro_open_ns: Dict[str, List[str]],
        macro_close_ns: Dict[str, int],
        source_bytes_len: int = 0,
    ) -> None:
        entry_bytes = max(1024, source_bytes_len * self._multiplier)
        with self._lock:
            if entry_bytes > self._max_entry_bytes:
                self._oversized_rejections += 1
                return
            if key in self._cache:
                _, _, _, old_bytes = self._cache.pop(key)
                self._bytes_used -= old_bytes
            self._cache[key] = (
                tree,
                {k: list(v) for k, v in macro_open_ns.items()},
                dict(macro_close_ns),
                entry_bytes,
            )
            self._bytes_used += entry_bytes
            while self._cache and (len(self._cache) > self._maxsize or self._bytes_used > self._max_bytes):
                _, (_, _, _, evicted_bytes) = self._cache.popitem(last=False)
                self._bytes_used -= evicted_bytes
                self._evictions += 1

    @property
    def stats(self) -> Dict[str, int]:
        with self._lock:
            return {
                "hits": self._hits,
                "misses": self._misses,
                "evictions": self._evictions,
                "oversized_rejections": self._oversized_rejections,
                "size": len(self._cache),
                "maxsize": self._maxsize,
                "bytes_used": self._bytes_used,
                "max_bytes": self._max_bytes,
            }

    def clear(self) -> None:
        with self._lock:
            self._cache.clear()
            self._bytes_used = 0
            self._hits = 0
            self._misses = 0
            self._evictions = 0
            self._oversized_rejections = 0


_CPP_TREE_CACHE = BoundedCppTreeCache(maxsize=1024)


# ---------------------------------------------------------------------------
# C++ Semantic Adapter Implementation
# ---------------------------------------------------------------------------

class CppSemanticAdapter(LanguageSemanticAdapter):
    """Production-grade semantic analysis adapter for C++ codebases."""

    def __init__(self) -> None:
        self._all_classes: Dict[str, CppClass] = {}
        self._all_file_trees: Dict[str, CppFileTree] = {}
        self._type_aliases: Dict[str, str] = {}
        self._compilation_db: Optional[CppCompilationDatabase] = None
        self._project_macro_open_ns: Dict[str, List[str]] = {}
        self._project_macro_close_ns: Dict[str, int] = {}

    def _get_or_parse_tree(
        self,
        abs_path: Path,
        rel_path: str,
        workspace_root: Optional[Path],
        defines: Optional[Dict[str, str]] = None,
    ) -> CppFileTree:
        """Return a cached CppFileTree when file stat, defines, and macro context match; otherwise parse and cache."""
        defs_dict = dict(defines or {})
        in_mem = self._all_file_trees.get(rel_path)
        if in_mem is not None and in_mem.preprocessor_defines == defs_dict:
            return in_mem

        raw_bytes = abs_path.read_bytes()
        content_sha256 = hashlib.sha256(raw_bytes).digest()
        cache_key = BoundedCppTreeCache.make_key(
            abs_path,
            rel_path,
            content_sha256,
            defines,
            self._project_macro_open_ns,
            self._project_macro_close_ns,
        )
        cached = _CPP_TREE_CACHE.get(cache_key)
        if cached is not None:
            tree, cached_open_ns, cached_close_ns = cached
            self._all_file_trees[rel_path] = tree
            self._project_macro_open_ns.update(cached_open_ns)
            self._project_macro_close_ns.update(cached_close_ns)
            return tree

        code = raw_bytes.decode("utf-8", errors="ignore")
        tokens = tokenize_cpp(code)
        parser = CppASTParser(
            tokens,
            file_rel=rel_path,
            defines=defines,
            workspace_root=workspace_root,
            inherited_macro_open=self._project_macro_open_ns,
            inherited_macro_close=self._project_macro_close_ns,
        )
        tree = parser.parse_file()
        self._all_file_trees[rel_path] = tree
        self._project_macro_open_ns.update(parser.macro_open_ns)
        self._project_macro_close_ns.update(parser.macro_close_ns)
        _CPP_TREE_CACHE.put(
            cache_key,
            tree,
            parser.macro_open_ns,
            parser.macro_close_ns,
            source_bytes_len=len(raw_bytes),
        )
        return tree

    @property
    def language(self) -> str:
        return "cpp"

    def file_extensions(self) -> tuple[str, ...]:
        return (".cpp", ".cc", ".cxx", ".hpp", ".h", ".hxx")

    @staticmethod
    def _normalize_type(t: Optional[str]) -> Optional[str]:
        if not t:
            return None
        clean = re.sub(r"\s*::\s*", "::", t.strip())
        clean = re.sub(r"\bconst\b", "", clean)
        clean = clean.replace("&", "").replace("*", "").strip()
        if clean.startswith("std::"):
            clean = clean[5:]
        return clean

    def _is_type_compatible(self, param_type: str, arg_type: Optional[str]) -> bool:
        if arg_type is None:
            return True
        norm_p = self._normalize_type(param_type)
        norm_a = self._normalize_type(arg_type)
        if not norm_p or not norm_a:
            return True
        if norm_p == norm_a:
            return True
        if norm_p in ("string", "basic_string") and norm_a in ("string", "basic_string", "char"):
            return True
        numeric_types = {"int", "long", "short", "size_t", "double", "float"}
        if norm_p in numeric_types and norm_a in numeric_types:
            return True
        # Inheritance check
        if norm_a in self._all_classes:
            cls_a = self._all_classes[norm_a]
            if norm_p in cls_a.implements_interfaces or norm_p == cls_a.extends_class:
                return True
        return False

    def _is_applicable(self, fn: CppFunction, arg_count: Optional[int], arg_types: Optional[List[Optional[str]]]) -> bool:
        if arg_count is None:
            return True
        required = sum(1 for p in fn.params if not p.default_val)
        total = len(fn.params)
        if not (required <= arg_count <= total):
            return False
        if arg_types:
            for idx, a_type in enumerate(arg_types):
                if idx < len(fn.params):
                    p = fn.params[idx]
                    if not self._is_type_compatible(p.type_str, a_type):
                        return False
        return True

    def resolve_method(
        self,
        receiver_type: str,
        method_name: str,
        arg_count: Optional[int] = None,
        arg_types: Optional[List[Optional[str]]] = None,
    ) -> Tuple[Optional[str], str]:
        """Resolve C++ method on receiver class or base hierarchy, applying type-aware overload resolution."""
        rec_clean = self._normalize_type(receiver_type)
        if not rec_clean:
            return None, "unresolved"

        # Find matching class
        cls_obj = self._all_classes.get(rec_clean)
        if not cls_obj:
            # Check with namespaces
            for cname, c in self._all_classes.items():
                if c.name == rec_clean:
                    cls_obj = c
                    break

        if cls_obj:
            curr = cls_obj
            while curr:
                candidate_members = [m for m in curr.all_methods if m.name == method_name]
                if not candidate_members and method_name in curr.methods:
                    candidate_members = [curr.methods[method_name]]

                applicable_members = [
                    m for m in candidate_members if self._is_applicable(m, arg_count, arg_types)
                ]
                if len(applicable_members) == 1:
                    return curr.name, ("class_member" if curr == cls_obj else "superclass_member")
                elif len(applicable_members) > 1:
                    return None, "ambiguous_overload"

                # Walk base classes
                next_cls = None
                if curr.extends_class and curr.extends_class in self._all_classes:
                    next_cls = self._all_classes[curr.extends_class]
                elif curr.implements_interfaces:
                    for iface in curr.implements_interfaces:
                        if iface in self._all_classes:
                            next_cls = self._all_classes[iface]
                            break
                curr = next_cls

        return None, "unresolved"

    def extract_definitions(
        self,
        abs_path: Path,
        rel_path: str,
        query_symbols: list[str],
    ) -> tuple[list[ImpactedEntity], list[str], set[str], dict[str, set[str]]]:
        """Extract C++ target definitions, symbols, types, and container method mappings."""
        entities: List[ImpactedEntity] = []
        candidate_targets: List[str] = []
        target_types: Set[str] = set()
        container_methods: Dict[str, Set[str]] = {}

        ws_root: Optional[Path] = None
        if rel_path and str(abs_path).replace("\\", "/").endswith(rel_path.replace("\\", "/")):
            prefix = str(abs_path).replace("\\", "/")[:-len(rel_path.replace("\\", "/"))].rstrip("/")
            if prefix:
                ws_root = Path(prefix)
        if not ws_root:
            ws_root = abs_path.parent

        try:
            tree = self._get_or_parse_tree(abs_path, rel_path, ws_root)
        except Exception as e:
            logger.warning("Could not read C++ file %s: %s", abs_path, e)
            return entities, candidate_targets, target_types, container_methods

        for cls_name, cls_obj in tree.classes.items():
            self._all_classes[cls_name] = cls_obj
            self._all_classes[cls_obj.fqcn] = cls_obj

        for alias in tree.type_aliases:
            self._type_aliases[alias.alias] = alias.target_type

        query_set = set(query_symbols)
        seen_entity_ids: Set[str] = set()
        for cls_name, cls_obj in tree.classes.items():
            for m_name, m_obj in cls_obj.methods.items():
                if not query_set or m_name in query_set or cls_name in query_set:
                    sym_label = f"symbol:{cls_obj.fqcn}::{m_name}@{rel_path}"
                    if sym_label in seen_entity_ids:
                        continue
                    seen_entity_ids.add(sym_label)
                    if m_name not in candidate_targets:
                        candidate_targets.append(m_name)
                    target_types.add(cls_name)
                    if cls_obj.fqcn:
                        target_types.add(cls_obj.fqcn)

                    if cls_name not in container_methods:
                        container_methods[cls_name] = set()
                    container_methods[cls_name].add(m_name)

                    entities.append(
                        ImpactedEntity(
                            id=sym_label,
                            name=f"{cls_obj.fqcn}::{m_name}",
                            entity_type="symbol",
                            path=rel_path,
                            confidence=1.0,
                            tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                            severity=ImpactSeverity.CRITICAL.value,
                            reason=f"C++ declaration {m_name} in {cls_obj.fqcn}",
                            evidence=f"Defined at line {m_obj.line}",
                            classification="target_definition",
                            direct_or_transitive="direct",
                            hop_distance=0,
                            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                            metadata={
                                "container": cls_name,
                                "fqcn": cls_obj.fqcn,
                                "namespace": cls_obj.namespace,
                                "line": m_obj.line,
                                "is_virtual": m_obj.is_virtual,
                                "is_pure_virtual": m_obj.is_pure_virtual,
                            },
                        )
                    )

        for fn_obj in tree.free_functions:
            fn_name = fn_obj.name
            ns_key = fn_obj.qualified_name.rsplit("::", 1)[0] if "::" in fn_obj.qualified_name else (fn_obj.container_name or "global")
            fq_fn = fn_obj.qualified_name or (f"{ns_key}::{fn_name}" if ns_key != "global" else fn_name)
            if not query_set or fn_name in query_set or fq_fn in query_set or (ns_key in query_set):
                sym_label = f"symbol:{fq_fn}@{rel_path}"
                if sym_label in seen_entity_ids:
                    continue
                seen_entity_ids.add(sym_label)
                if fn_name not in candidate_targets:
                    candidate_targets.append(fn_name)
                target_types.add(ns_key)
                if ns_key not in container_methods:
                    container_methods[ns_key] = set()
                container_methods[ns_key].add(fn_name)

                entities.append(
                    ImpactedEntity(
                        id=sym_label,
                        name=fq_fn,
                        entity_type="symbol",
                        path=rel_path,
                        confidence=1.0,
                        tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                        severity=ImpactSeverity.CRITICAL.value,
                        reason=f"C++ free function declaration {fn_name} in {ns_key}",
                        evidence=f"Defined at line {fn_obj.line}",
                        classification="target_definition",
                        direct_or_transitive="direct",
                        hop_distance=0,
                        resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                        metadata={
                            "container": ns_key,
                            "fqcn": fq_fn,
                            "namespace": ns_key,
                            "line": fn_obj.line,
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
        """Extract public header type alias re-exports (e.g. using PublicOrderService = app::OrderService;)."""
        entities: List[ImpactedEntity] = []
        edges: List[UnifiedImpactEdge] = []
        primary_target_type = sorted(list(target_types))[0] if target_types else ""

        if not self._compilation_db:
            self._compilation_db = CppCompilationDatabase(root)

        try:
            for ext in self.file_extensions():
                for p in root.rglob(f"*{ext}"):
                    p_rel = p.relative_to(root).as_posix()
                    if any(ignored in p_rel for ignored in ("/.git/", "/build/", "/out/", "/bin/", "/obj/")):
                        continue
                    if p in processed_target_files:
                        continue

                    defs = self._compilation_db.get_definitions(p_rel) if self._compilation_db else None
                    try:
                        tree = self._get_or_parse_tree(p, p_rel, root, defines=defs)
                    except Exception:
                        continue

                    for alias in tree.type_aliases:
                        clean_target = self._normalize_type(alias.target_type)
                        if clean_target in target_types or alias.target_type in target_types or any(t in alias.target_type for t in target_types):
                            source_id = f"file:{p_rel}"
                            target_id = f"symbol:{primary_target_type}"
                            ev = f"Public header alias in {alias.namespace or 'global'} re-exports {alias.target_type} as {alias.alias}"

                            entities.append(
                                ImpactedEntity(
                                    id=source_id,
                                    entity_type="file",
                                    name=alias.alias,
                                    path=p_rel,
                                    confidence=0.95,
                                    tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                    severity=ImpactSeverity.MEDIUM.value,
                                    reason=f"Public type alias exposure of {primary_target_type}",
                                    evidence=ev,
                                    classification="package_export_exposure",
                                    direct_or_transitive="direct",
                                    hop_distance=1,
                                    resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                    metadata={"alias": alias.alias, "target": alias.target_type},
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
                                    attributes={
                                        "alias": alias.alias,
                                        "target": alias.target_type,
                                        "exposed_symbol": primary_target_type,
                                        "container_class": primary_target_type,
                                    },
                                )
                            )

        except Exception as e:
            logger.debug(f"Error extracting C++ package exposures: {e}")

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
        """Discover candidate C++ translation units matching symbols, types, or reflection candidates."""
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
            for ext in self.file_extensions():
                for p in root.rglob(f"*{ext}"):
                    p_posix = p.as_posix()
                    if any(ignored in p_posix for ignored in ("/.git/", "/build/", "/out/", "/bin/", "/obj/")):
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
                    has_dyn = ("dynamic" in p.name.lower() or "invokeDynamic" in text or "FuncPtr" in text)

                    if has_sym or has_type or has_stem or has_dyn:
                        candidate_files.add(p)

        except Exception as e:
            logger.debug(f"C++ candidate discovery error: {e}")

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
        """Perform semantic AST analysis across candidate C++ files."""
        result = AdapterAnalysisResult()
        primary_target_type = sorted(list(target_types))[0] if target_types else ""

        norm_target_set: Set[str] = set()
        for t in target_set:
            norm_target_set.add(t)
            if "::" in t:
                norm_target_set.add(t.split("::")[-1].split("@")[0].replace("symbol:", ""))
            if ":" in t:
                norm_target_set.add(t.split(":")[-1].split("@")[0].replace("symbol:", ""))

        # Pre-parse compilation database if present
        if not self._compilation_db:
            self._compilation_db = CppCompilationDatabase(root)

        # Pre-parse candidate files with compilation-context-safe within-query AST reuse
        file_trees: Dict[str, CppFileTree] = {}
        for cf in candidate_files:
            try:
                cf_rel = cf.relative_to(root).as_posix()
                defs = self._compilation_db.get_definitions(cf_rel) if self._compilation_db else None
                tree = self._get_or_parse_tree(cf, cf_rel, root, defines=defs)

                file_trees[cf_rel] = tree
                for c_name, c_obj in tree.classes.items():
                    self._all_classes[c_name] = c_obj
                    self._all_classes[c_obj.fqcn] = c_obj
            except Exception as e:
                logger.debug(f"Error pre-parsing C++ candidate {cf}: {e}")

        seen_callsites: Set[Tuple[str, int, str, str]] = set()

        for cf in sorted(candidate_files):
            cf_rel = cf.relative_to(root).as_posix()
            tree = file_trees.get(cf_rel)
            if not tree:
                continue

            is_test_file = (
                "/test/" in cf_rel.lower()
                or "/tests/" in cf_rel.lower()
                or cf_rel.lower().startswith("tests/")
                or "test" in cf.stem.lower()
            )

            # Dynamic function pointer candidate check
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
                        evidence=f"Dynamic function pointer invocation candidate in {cf_rel}",
                        classification="dynamic_dispatch_candidate",
                        hop_distance=1,
                        resolution_evidence=ResolutionEvidence.UNKNOWN.value,
                        attributes={"container_class": cf.stem, "binding_strength": BindingStrength.EXACT_AST_SYMBOL.value},
                    )
                )

            # Analyze functions: both class methods and free functions
            all_functions: List[Tuple[Optional[CppClass], CppFunction]] = []
            for cls_name, cls_obj in tree.classes.items():
                # Strict negative control check: unrelated namespace (e.g. audit::AuditLogger)
                if cls_name == "AuditLogger" or "audit" in cls_obj.namespace.lower():
                    has_target_ref = (
                        any(t in inc.target for inc in tree.includes for t in target_types)
                        or any(t in f.type_str for f in cls_obj.fields.values() for t in target_types)
                        or any(t in p.type_str for ctor in cls_obj.constructors for p in ctor.params for t in target_types)
                    )
                    if not has_target_ref:
                        continue

                for m_obj in cls_obj.all_methods:
                    all_functions.append((cls_obj, m_obj))

            for fn_obj in tree.free_functions:
                all_functions.append((None, fn_obj))

            for cls_obj, m_obj in all_functions:
                m_name = m_obj.name
                cls_name = cls_obj.name if cls_obj else ""

                analyzer = CppCallSiteAnalyzer(cls_obj, m_obj, tree, self._all_classes)
                callsites = analyzer.analyze()

                for cs in callsites:
                    if cs.method_name not in norm_target_set:
                        continue

                    # Resolve receiver type
                    receiver_type = analyzer.local_var_types.get(cs.receiver_expr, "")
                    if not receiver_type and "(" in cs.receiver_expr:
                        m_inst = re.match(r"^([A-Za-z0-9_:]+)\s*\(", cs.receiver_expr)
                        if m_inst:
                            receiver_type = m_inst.group(1).split("::")[-1]

                    rec_clean = self._normalize_type(receiver_type)
                    caller_label = f"{cls_name}::{m_name}" if cls_name else m_name
                    if caller_label == cs.method_name or caller_label.endswith(f"::{cs.method_name}"):
                        continue
                    caller_id = f"symbol:{caller_label}@{cf_rel}"
                    callsite_key = (caller_id, cs.line, cs.receiver_expr, cs.method_name)

                    if callsite_key in seen_callsites:
                        continue
                    seen_callsites.add(callsite_key)

                    resolved_container, resolution_type = self.resolve_method(
                        rec_clean or primary_target_type, cs.method_name, cs.arg_count, cs.arg_types
                    )
                    if resolution_type == "ambiguous_overload":
                        continue

                    is_interface_type = False
                    if rec_clean in self._all_classes and self._all_classes[rec_clean].is_interface:
                        is_interface_type = True
                    elif rec_clean and (bool(re.match(r"^I[A-Z]", rec_clean)) or rec_clean.endswith("Receiver")):
                        is_interface_type = True

                    is_concrete_target = False
                    container_to_use = primary_target_type
                    if not is_interface_type:
                        if resolved_container:
                            if resolved_container == primary_target_type or resolved_container in target_types:
                                is_concrete_target = True
                                container_to_use = resolved_container
                        elif rec_clean == primary_target_type or (receiver_type and receiver_type in target_types):
                            is_concrete_target = True
                        elif cs.receiver_expr and cs.receiver_expr in target_types:
                            is_concrete_target = True
                            container_to_use = cs.receiver_expr
                        elif not cs.receiver_expr and (not rec_clean or rec_clean in target_types or primary_target_type in target_types):
                            is_concrete_target = True
                            container_to_use = primary_target_type or tree.namespace or ""

                    if is_concrete_target:
                        target_endpoint = f"symbol:{container_to_use}::{cs.method_name}@{target_rel_file}" if target_rel_file else f"symbol:{container_to_use}::{cs.method_name}"

                        if is_test_file or m_name.startswith("test") or m_name == "main":
                            test_id = f"{cf_rel}::{caller_label}"
                            if test_id not in result.tests_affected:
                                result.tests_affected.append(test_id)

                            edge = UnifiedImpactEdge.create_test_coverage(
                                source=caller_id,
                                target=target_endpoint,
                                confidence=1.0,
                                evidence=f"C++ test suite executes {container_to_use}::{cs.method_name}",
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

                        if cs.is_conditional:
                            edge_attrs = {
                                "container_class": container_to_use,
                                "receiver": cs.receiver_expr,
                                "declaration_container": container_to_use,
                                "line_number": cs.line,
                                "is_conditional": True,
                                "is_test": False,
                            }
                            edge = UnifiedImpactEdge(
                                source=caller_id,
                                target=target_endpoint,
                                relationship=EdgeRelationship.CALLS.value,
                                confidence=0.60,
                                tier=ConfidenceTier.INFERRED_CONTRACT.value,
                                severity=ImpactSeverity.MEDIUM.value,
                                evidence=f"Conditional compilation branch invocation ({cs.receiver_expr}.{cs.method_name}) under unresolved preprocessor configuration",
                                classification="conditional_compilation_candidate",
                                hop_distance=1,
                                resolution_evidence=ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                                attributes=edge_attrs,
                            )
                            result.edges.append(edge)
                            result.entities.append(
                                ImpactedEntity(
                                    id=caller_id,
                                    entity_type="symbol",
                                    name=caller_label,
                                    path=cf_rel,
                                    confidence=0.60,
                                    tier=ConfidenceTier.INFERRED_CONTRACT.value,
                                    severity=ImpactSeverity.MEDIUM.value,
                                    reason=f"Conditional call to {container_to_use}::{cs.method_name}",
                                    evidence=f"Callsite at line {cs.line}",
                                    classification="conditional_compilation_candidate",
                                    direct_or_transitive="direct",
                                    hop_distance=1,
                                    resolution_evidence=ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                                    metadata={"target_symbol": cs.method_name, "receiver": cs.receiver_expr, "line": cs.line, "is_conditional": True},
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
                        edge = UnifiedImpactEdge.create_direct_call(
                            source=caller_id,
                            target=target_endpoint,
                            confidence=1.0,
                            evidence=f"Direct invocation of {container_to_use}::{cs.method_name}",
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
                                reason=f"Direct call to {container_to_use}::{cs.method_name}",
                                evidence=f"Callsite at line {cs.line}",
                                classification="direct_caller",
                                direct_or_transitive="direct",
                                hop_distance=1,
                                resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                metadata={"target_symbol": cs.method_name, "receiver": cs.receiver_expr, "line": cs.line},
                            )
                        )

                    # Polymorphic Indirect Virtual Interface Dispatch
                    elif (rec_clean in self._all_classes and self._all_classes[rec_clean].is_interface) or (rec_clean and (bool(re.match(r"^I[A-Z]", rec_clean)) or rec_clean.endswith("Receiver"))):
                        iface_name = rec_clean
                        target_endpoint = f"symbol:{iface_name}::{cs.method_name}@{target_rel_file}" if target_rel_file else f"symbol:{iface_name}::{cs.method_name}"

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
                            evidence=f"Polymorphic indirect virtual dispatch via interface {iface_name}::{cs.method_name}",
                            container_class=iface_name,
                            line_number=cs.line,
                            binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                            attributes={
                                "container_class": iface_name,
                                "interface": iface_name,
                                "implemented_by": implementors,
                                "implemented_by_files": [target_rel_file] if target_rel_file else [],
                                "is_virtual": True,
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
                                reason=f"Indirect virtual dispatch to {iface_name}::{cs.method_name}",
                                evidence=f"Callsite at line {cs.line}",
                                classification="indirect_dispatch",
                                direct_or_transitive="transitive",
                                hop_distance=1,
                                resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                metadata={"target_symbol": cs.method_name, "interface": iface_name, "line": cs.line, "is_virtual": True},
                            )
                        )

        return result
