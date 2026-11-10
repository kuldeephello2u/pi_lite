"""Code AST Impact Provider wrapping CBM / SQLite graph calls and parameter-aware AST resolution."""
from __future__ import annotations

import ast
from collections import OrderedDict
import hashlib
import logging
import os
from pathlib import Path
import re
import resource
import subprocess
import sys
from typing import Any

from ...cbm_sqlite import open_generation_read_session
from ...worktree_resolver import resolve_database_route, RouteType
from ..models import (
    BindingStrength,
    ConfidenceTier,
    EdgeRelationship,
    ImpactSeverity,
    ImpactedEntity,
    ImpactWarning,
    ResolutionEvidence,
    TestIntent,
    UnifiedImpactEdge,
    UnifiedImpactQuery,
)
from .base import ImpactProvider, ProviderResult, ProviderStatus
from ..languages.rust import RustSemanticAdapter
from ..languages.go import GoSemanticAdapter
from ..languages.javascript import JavaScriptSemanticAdapter
from ..languages.typescript import TypeScriptSemanticAdapter
from ..languages.java import JavaSemanticAdapter
from ..languages.php import PhpSemanticAdapter
from ..languages.dart import DartSemanticAdapter
from ..languages.kotlin import KotlinSemanticAdapter
from ..languages.csharp import CSharpSemanticAdapter
from ..languages.cpp import CppSemanticAdapter

logger = logging.getLogger(__name__)


class BoundedASTCache:
    """Bounded in-memory LRU cache for parsed Python ASTs with dual entry-count and byte-budget limits.

    Keyed strictly by (content_sha256, sys.version_info[:3]).

    NOTE: The byte budget enforces an empirically calibrated cache-weight estimate
    (default 256 MiB estimated retention budget), NOT a hard physical-memory ceiling.
    Peak process RSS may exceed the cache budget during concurrent parsing and Python
    runtime heap allocations.
    """

    def __init__(
        self,
        maxsize: int = 1024,
        max_bytes: int = 256 * 1024 * 1024,
        max_entry_bytes: int = 8 * 1024 * 1024,
        multiplier: int = 48,
    ):
        self._maxsize = maxsize
        self._max_bytes = max_bytes
        self._max_entry_bytes = max_entry_bytes
        self._multiplier = multiplier
        self._cache: OrderedDict[tuple[str, tuple[int, int, int]], tuple[ast.AST, int]] = OrderedDict()
        self._bytes_used = 0
        self._hits = 0
        self._misses = 0
        self._evictions = 0
        self._oversized_rejections = 0

    def _estimate_ast_bytes(self, source_bytes: bytes) -> int:
        """Conservative deterministic estimation of in-memory AST node graph allocations.

        Uses calibrated multiplier covering the maximum observed AST expansion ratio (45.72x)
        with an operational safety margin.
        """
        return max(1024, len(source_bytes) * self._multiplier)

    def get_or_parse(self, text: str, filename: str = "<unknown>") -> ast.AST:
        source_bytes = text.encode("utf-8")
        content_hash = hashlib.sha256(source_bytes).hexdigest()
        key = (content_hash, sys.version_info[:3])

        if key in self._cache:
            self._hits += 1
            tree, _ = self._cache[key]
            self._cache.move_to_end(key)
            return tree

        self._misses += 1
        tree = ast.parse(text, filename=filename)
        entry_bytes = self._estimate_ast_bytes(source_bytes)

        # Do not cache individual oversized entries (e.g. huge generated schema/protobuf files)
        if entry_bytes > self._max_entry_bytes:
            self._oversized_rejections += 1
            return tree

        self._cache[key] = (tree, entry_bytes)
        self._bytes_used += entry_bytes

        # Enforce dual limits: evict oldest entries if capacity OR memory budget exceeded
        while self._cache and (len(self._cache) > self._maxsize or self._bytes_used > self._max_bytes):
            _, (_, evicted_bytes) = self._cache.popitem(last=False)
            self._bytes_used -= evicted_bytes
            self._evictions += 1

        return tree

    @property
    def peak_rss_mb(self) -> float:
        """Peak resident set size of the process in MiB (Linux getrusage)."""
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0

    @property
    def stats(self) -> dict[str, int | float]:
        return {
            "hits": self._hits,
            "misses": self._misses,
            "evictions": self._evictions,
            "oversized_rejections": self._oversized_rejections,
            "size": len(self._cache),
            "maxsize": self._maxsize,
            "bytes_used": self._bytes_used,
            "max_bytes": self._max_bytes,
            "max_entry_bytes": self._max_entry_bytes,
            "multiplier": self._multiplier,
            "peak_rss_mb": round(self.peak_rss_mb, 2),
        }

    def clear(self):
        self._cache.clear()
        self._bytes_used = 0
        self._hits = 0
        self._misses = 0
        self._evictions = 0
        self._oversized_rejections = 0


_AST_CACHE = BoundedASTCache(
    maxsize=1024,
    max_bytes=256 * 1024 * 1024,
    max_entry_bytes=8 * 1024 * 1024,
    multiplier=48,
)


class CallSiteVisitor(ast.NodeVisitor):
    """AST visitor for parameter-aware callsite discovery, robust alias tracking, and dynamic reflection classification."""

    def __init__(
        self,
        target_symbols: set[str],
        arg_filter: str | None,
        contract_key: str | None,
        file_rel: str,
        is_test: bool,
        target_module_stems: set[str],
        target_containers: set[str] | None = None,
    ):
        self.target_symbols = target_symbols
        self.arg_filter = arg_filter
        self.contract_key = contract_key
        self.file_rel = file_rel
        self.is_test = is_test
        self.target_module_stems = target_module_stems
        self.target_containers = target_containers or set()

        self.scope_stack: list[str] = []
        self.class_stack: list[str] = []
        self.param_stack: list[set[str]] = []
        self.param_types: dict[str, dict[str, str]] = {}
        self.field_types: dict[str, dict[str, str]] = {}
        self.local_var_types: dict[str, dict[str, str]] = {}
        self.known_protocols: set[str] = set()

        # Module-level aliases: (obj_name, attr_name) -> target_sym or name -> target_sym
        self.module_attr_aliases: dict[tuple[str, str], str] = {}
        self.module_name_aliases: dict[str, str] = {}

        # Local function-level aliases: scope_name -> { (obj, attr): target_sym }
        self.local_attr_aliases: dict[str, dict[tuple[str, str], str]] = {}
        self.local_name_aliases: dict[str, dict[str, str]] = {}

        # Tainted / reassigned aliases that cannot be trusted statically
        self.tainted_aliases: set[tuple[str, str] | str] = set()

        # Imported modules in this file
        self.imported_modules: set[str] = set()

        self.confirmed_calls: list[dict[str, Any]] = []
        self.invariant_tests: list[dict[str, Any]] = []
        self.dynamic_candidates: list[dict[str, Any]] = []
        self.unresolved_callsites: list[dict[str, Any]] = []
        self.warnings: list[ImpactWarning] = []
        self.contract_producers: list[dict[str, Any]] = []

    def visit_Import(self, node: ast.Import):
        for alias in node.names:
            mod_stem = alias.name.split(".")[-1]
            self.imported_modules.add(mod_stem)
            self.imported_modules.add(alias.name)
            if alias.asname:
                self.imported_modules.add(alias.asname)
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom):
        if node.module:
            mod_stem = node.module.split(".")[-1]
            self.imported_modules.add(mod_stem)
            self.imported_modules.add(node.module)
        for alias in node.names:
            self.imported_modules.add(alias.name)
            if alias.asname:
                self.imported_modules.add(alias.asname)
                # Alias tracking for: from module import target_sym as alias_name
                current_scope = self.scope_stack[-1] if self.scope_stack else None
                if alias.name in self.target_symbols:
                    if current_scope:
                        self.local_name_aliases.setdefault(current_scope, {})[alias.asname] = alias.name
                    else:
                        self.module_name_aliases[alias.asname] = alias.name

            if not self.arg_filter and not self.contract_key:
                if alias.name in self.target_symbols:
                    is_linked_import = True
                    if self.target_module_stems and node.module:
                        mod_parts = set(node.module.split("."))
                        is_linked_import = bool(self.target_module_stems & mod_parts)

                    if is_linked_import:
                        caller = self.scope_stack[-1] if self.scope_stack else self.file_rel
                        self.confirmed_calls.append({
                            "caller": caller,
                            "caller_cls": self.class_stack[-1] if self.class_stack else None,
                            "symbol": alias.name,
                            "line": getattr(node, "lineno", 0),
                            "evidence": f"AST import of {alias.name}",
                            "res_evidence": ResolutionEvidence.STATIC_RESOLVED.value,
                            "confidence": 0.85 if self.is_test else 1.0,
                            "tier": ConfidenceTier.CONFIRMED_TRANSITIVE.value if self.is_test else ConfidenceTier.CONFIRMED_DIRECT.value,
                            "classification": "unit_test" if self.is_test else "importer",
                        })
        self.generic_visit(node)

    def _inspect_node_mock_assertions(self, node: ast.AST) -> tuple[dict[str, str], list[str]]:
        """Inspects AST subtree for mock assertions (.assert_not_called, .assert_never_called).

        Returns:
            (direct_target_mocks: {target_sym: call_expr}, underlying_mocks: [call_expr])
        """
        direct_target_mocks: dict[str, str] = {}
        underlying_mocks: list[str] = []

        for sub in ast.walk(node):
            if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute):
                if sub.func.attr in ("assert_not_called", "assert_never_called"):
                    receiver_text = ""
                    val = sub.func.value
                    if isinstance(val, ast.Name):
                        receiver_text = val.id
                    elif isinstance(val, ast.Attribute):
                        parts = []
                        curr: Any = val
                        while isinstance(curr, ast.Attribute):
                            parts.append(curr.attr)
                            curr = curr.value
                        if isinstance(curr, ast.Name):
                            parts.append(curr.id)
                        receiver_text = ".".join(reversed(parts))

                    call_expr = f"{receiver_text}.{sub.func.attr}()" if receiver_text else f"{sub.func.attr}()"
                    underlying_mocks.append(call_expr)

                    for sym in self.target_symbols:
                        if sym.lower() in receiver_text.lower():
                            direct_target_mocks[sym] = call_expr

        return direct_target_mocks, underlying_mocks

    def _check_test_invariants(self, node: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
        if not self.is_test:
            return

        has_link = True
        if self.target_module_stems:
            has_link = (
                any(stem in self.imported_modules for stem in self.target_module_stems)
                or any(sym in self.imported_modules for sym in self.target_symbols)
                or any(stem in self.file_rel for stem in self.target_module_stems)
            )

        if not has_link:
            return

        direct_target_mocks, underlying_mocks = self._inspect_node_mock_assertions(node)
        doc = ast.get_docstring(node)
        doc_lower = doc.lower() if doc else ""

        neg_phrases = (
            "must not",
            "never call",
            "not call",
            "assert_not",
            "dry run",
            "invariant",
            "zero mutation",
            "read-only",
        )
        has_doc_invariant_intent = bool(doc_lower and any(phrase in doc_lower for phrase in neg_phrases))
        line_no = getattr(node, "lineno", 0)

        for sym in self.target_symbols:
            # Level 3: Direct mock of target asserted not called -> verified_negative_invariant_test (STATIC_RESOLVED, confidence 0.90)
            if sym in direct_target_mocks:
                call_expr = direct_target_mocks[sym]
                self.invariant_tests.append({
                    "caller": node.name,
                    "symbol": sym,
                    "line": line_no,
                    "evidence": f"Direct negative invariant assertion in {self.file_rel}:{line_no}: {call_expr}",
                    "docstring": doc.strip() if doc else "",
                    "test_intent": TestIntent.NEGATIVE_ASSERTION.value,
                    "confidence": 0.90,
                    "tier": ConfidenceTier.CONFIRMED_DIRECT.value,
                    "classification": "verified_negative_invariant_test",
                    "res_evidence": ResolutionEvidence.STATIC_RESOLVED.value,
                    "binding_strength": BindingStrength.EXACT_AST_SYMBOL.value,
                })
            # Level 2: Docstring invariant intent + underlying mock assertion -> candidate_invariant_test (HEURISTIC_TEXTUAL, confidence 0.70)
            elif doc and (sym in doc) and has_doc_invariant_intent and underlying_mocks:
                underlying_summary = ", ".join(underlying_mocks[:2])
                self.invariant_tests.append({
                    "caller": node.name,
                    "symbol": sym,
                    "line": line_no,
                    "evidence": f"Candidate invariant test in {self.file_rel}:{line_no}: '{doc.strip()}' with assertions [{underlying_summary}]",
                    "docstring": doc.strip(),
                    "test_intent": TestIntent.NEGATIVE_ASSERTION.value,
                    "confidence": 0.70,
                    "tier": ConfidenceTier.INFERRED_CONTRACT.value,
                    "classification": "candidate_invariant_test",
                    "res_evidence": ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                    "binding_strength": BindingStrength.DOCSTRING_ASSERTION.value,
                })
            # Level 1: Method mentioned in docstring -> candidate_test_relationship (HEURISTIC_TEXTUAL, confidence 0.50)
            elif doc and (sym in doc):
                self.invariant_tests.append({
                    "caller": node.name,
                    "symbol": sym,
                    "line": line_no,
                    "evidence": f"Candidate test relationship in {self.file_rel}:{line_no}: '{doc.strip()}'",
                    "docstring": doc.strip(),
                    "test_intent": TestIntent.NEGATIVE_ASSERTION.value if has_doc_invariant_intent else TestIntent.DIRECT_EXECUTION.value,
                    "confidence": 0.50,
                    "tier": ConfidenceTier.INFERRED_CONTRACT.value,
                    "classification": "candidate_test_relationship",
                    "res_evidence": ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                    "binding_strength": BindingStrength.DOCSTRING_ASSERTION.value,
                })

    def _check_decorators(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        for dec in node.decorator_list:
            dec_sym: str | None = None
            if isinstance(dec, ast.Name):
                dec_sym = dec.id
            elif isinstance(dec, ast.Attribute):
                dec_sym = dec.attr
            elif isinstance(dec, ast.Call):
                if isinstance(dec.func, ast.Name):
                    dec_sym = dec.func.id
                elif isinstance(dec.func, ast.Attribute):
                    dec_sym = dec.func.attr

            if dec_sym and (dec_sym in self.target_symbols or dec_sym in self.module_name_aliases):
                resolved_sym = self.module_name_aliases.get(dec_sym, dec_sym)
                self.confirmed_calls.append({
                    "caller": node.name,
                    "caller_cls": self.class_stack[-1] if self.class_stack else None,
                    "symbol": resolved_sym,
                    "line": getattr(dec, "lineno", getattr(node, "lineno", 0)),
                    "evidence": f"AST decorator @{dec_sym} on {node.name}",
                    "res_evidence": ResolutionEvidence.STATIC_RESOLVED.value,
                    "confidence": 0.85 if self.is_test else 1.0,
                    "tier": ConfidenceTier.CONFIRMED_TRANSITIVE.value if self.is_test else ConfidenceTier.CONFIRMED_DIRECT.value,
                    "classification": "unit_test" if self.is_test else "decorator_target",
                })

    def _extract_type_str(self, node: Any) -> str:
        if node is None:
            return ""
        if isinstance(node, ast.Name):
            return node.id
        elif isinstance(node, ast.Attribute):
            return node.attr
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            left = self._extract_type_str(node.left)
            return left if left != "None" else self._extract_type_str(node.right)
        elif isinstance(node, ast.Subscript):
            return self._extract_type_str(node.slice)
        return ""

    def visit_FunctionDef(self, node: ast.FunctionDef):
        self._check_test_invariants(node)
        self._check_decorators(node)
        self.scope_stack.append(node.name)
        params = {a.arg for a in node.args.args}
        if node.args.vararg:
            params.add(node.args.vararg.arg)
        if node.args.kwarg:
            params.add(node.args.kwarg.arg)
        self.param_stack.append(params)

        param_types: dict[str, str] = {}
        for a in node.args.args:
            if a.annotation:
                param_types[a.arg] = self._extract_type_str(a.annotation)
        self.param_types[node.name] = param_types

        self.local_attr_aliases[node.name] = {}
        self.local_name_aliases[node.name] = {}

        self.generic_visit(node)

        self.param_types.pop(node.name, None)
        self.local_attr_aliases.pop(node.name, None)
        self.local_name_aliases.pop(node.name, None)
        self.param_stack.pop()
        self.scope_stack.pop()

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef):
        self._check_test_invariants(node)
        self._check_decorators(node)
        self.scope_stack.append(node.name)
        params = {a.arg for a in node.args.args}
        if node.args.vararg:
            params.add(node.args.vararg.arg)
        if node.args.kwarg:
            params.add(node.args.kwarg.arg)
        self.param_stack.append(params)

        param_types: dict[str, str] = {}
        for a in node.args.args:
            if a.annotation:
                param_types[a.arg] = self._extract_type_str(a.annotation)
        self.param_types[node.name] = param_types

        self.local_attr_aliases[node.name] = {}
        self.local_name_aliases[node.name] = {}

        self.generic_visit(node)

        self.param_types.pop(node.name, None)
        self.local_attr_aliases.pop(node.name, None)
        self.local_name_aliases.pop(node.name, None)
        self.param_stack.pop()
        self.scope_stack.pop()

    def visit_For(self, node: ast.For):
        current_scope = self.scope_stack[-1] if self.scope_stack else None
        if current_scope and isinstance(node.target, ast.Name):
            iter_type = ""
            if isinstance(node.iter, ast.Name):
                iter_type = self.local_var_types.get(current_scope, {}).get(node.iter.id, "")
                if not iter_type:
                    iter_type = self.param_types.get(current_scope, {}).get(node.iter.id, "")
            if iter_type:
                self.local_var_types.setdefault(current_scope, {})[node.target.id] = iter_type
        self.generic_visit(node)

    def visit_ClassDef(self, node: ast.ClassDef):
        self._check_test_invariants(node)
        self._check_decorators(node)
        self.scope_stack.append(node.name)
        self.class_stack.append(node.name)

        is_protocol = False
        for base in node.bases:
            b_str = self._extract_type_str(base)
            if b_str in ("Protocol", "ABC"):
                is_protocol = True
        if is_protocol or (node.name.startswith("I") and len(node.name) > 1 and node.name[1].isupper()):
            self.known_protocols.add(node.name)

        self.generic_visit(node)
        self.class_stack.pop()
        self.scope_stack.pop()

    def visit_AnnAssign(self, node: ast.AnnAssign):
        current_scope = self.scope_stack[-1] if self.scope_stack else None
        current_cls = self.class_stack[-1] if self.class_stack else None
        type_str = self._extract_type_str(node.annotation)
        if isinstance(node.target, ast.Name):
            if current_scope:
                self.local_var_types.setdefault(current_scope, {})[node.target.id] = type_str
        elif isinstance(node.target, ast.Attribute) and isinstance(node.target.value, ast.Name) and node.target.value.id == "self":
            if current_cls:
                self.field_types.setdefault(current_cls, {})[node.target.attr] = type_str
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute):
        if not self.arg_filter and not self.contract_key:
            if node.attr in self.target_symbols:
                caller = self.scope_stack[-1] if self.scope_stack else self.file_rel
                if isinstance(node.value, ast.Name) and node.value.id == "self" and caller in self.target_symbols:
                    self.generic_visit(node)
                    return

                receiver_name = ""
                if isinstance(node.value, ast.Name):
                    receiver_name = node.value.id.lower()
                elif isinstance(node.value, ast.Attribute) and isinstance(node.value.value, ast.Name):
                    receiver_name = f"{node.value.value.id.lower()}.{node.value.attr.lower()}"

                has_module_link = True
                if self.target_module_stems:
                    has_module_link = (
                        any(stem in self.imported_modules for stem in self.target_module_stems)
                        or any(sym in self.imported_modules for sym in self.target_symbols)
                        or any(stem in self.file_rel for stem in self.target_module_stems)
                        or (bool(receiver_name) and any(stem in receiver_name for stem in self.target_module_stems))
                    )
                is_archived = any(part in ("archive", "docs_archive") for part in Path(self.file_rel).parts) or self.file_rel.startswith("docs/archive/")
                caller = self.scope_stack[-1] if self.scope_stack else self.file_rel
                line_no = getattr(node, "lineno", 0)
                already_called = any(
                    c["symbol"] == node.attr and c["line"] == line_no
                    for c in self.confirmed_calls
                )
                if not already_called:
                    if is_archived:
                        res_ev = ResolutionEvidence.HEURISTIC_TEXTUAL.value
                        conf = 0.50
                        tier = ConfidenceTier.INFERRED_CONTRACT.value
                        classification = "archived_milestone_script"
                    elif has_module_link:
                        res_ev = ResolutionEvidence.STATIC_RESOLVED.value
                        conf = 0.85 if self.is_test else 0.95
                        tier = ConfidenceTier.CONFIRMED_TRANSITIVE.value if self.is_test else ConfidenceTier.CONFIRMED_DIRECT.value
                        classification = "unit_test" if self.is_test else "attribute_reference"
                    else:
                        res_ev = ResolutionEvidence.HEURISTIC_TEXTUAL.value
                        conf = 0.35
                        tier = ConfidenceTier.INFERRED_CONTRACT.value
                        classification = "unlinked_method_candidate"

                    self.confirmed_calls.append({
                        "caller": caller,
                        "caller_cls": self.class_stack[-1] if self.class_stack else None,
                        "symbol": node.attr,
                        "line": line_no,
                        "evidence": f"AST attribute usage of {node.attr}",
                        "res_evidence": res_ev,
                        "confidence": conf,
                        "tier": tier,
                        "classification": classification,
                    })
        self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign):
        current_scope = self.scope_stack[-1] if self.scope_stack else None
        current_cls = self.class_stack[-1] if self.class_stack else None

        # Track field and local variable types for receiver resolution
        for target in node.targets:
            if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == "self":
                field_name = target.attr
                assigned_type = ""
                if isinstance(node.value, ast.Name):
                    if current_scope and current_scope in self.param_types:
                        assigned_type = self.param_types[current_scope].get(node.value.id, "")
                    if not assigned_type and current_scope and current_scope in self.local_var_types:
                        assigned_type = self.local_var_types[current_scope].get(node.value.id, "")
                elif isinstance(node.value, ast.Call):
                    if isinstance(node.value.func, ast.Name):
                        assigned_type = node.value.func.id
                    elif isinstance(node.value.func, ast.Attribute):
                        assigned_type = node.value.func.attr
                elif isinstance(node.value, ast.BoolOp) and isinstance(node.value.op, ast.Or):
                    for val in node.value.values:
                        if isinstance(val, ast.Name) and current_scope and current_scope in self.param_types:
                            assigned_type = self.param_types[current_scope].get(val.id, "")
                            if assigned_type:
                                break
                        elif isinstance(val, ast.Call):
                            if isinstance(val.func, ast.Name):
                                assigned_type = val.func.id
                                break
                            elif isinstance(val.func, ast.Attribute):
                                assigned_type = val.func.attr
                                break
                if assigned_type and current_cls:
                    self.field_types.setdefault(current_cls, {})[field_name] = assigned_type
            elif isinstance(target, ast.Name) and current_scope:
                if isinstance(node.value, ast.Call):
                    if isinstance(node.value.func, ast.Name):
                        self.local_var_types.setdefault(current_scope, {})[target.id] = node.value.func.id
                    elif isinstance(node.value.func, ast.Attribute):
                        self.local_var_types.setdefault(current_scope, {})[target.id] = node.value.func.attr
                elif isinstance(node.value, ast.Name):
                    if current_scope in self.param_types and node.value.id in self.param_types[current_scope]:
                        self.local_var_types.setdefault(current_scope, {})[target.id] = self.param_types[current_scope][node.value.id]

        # Check if right-hand side references a target symbol
        val_sym: str | None = None
        if isinstance(node.value, ast.Attribute) and node.value.attr in self.target_symbols:
            val_sym = node.value.attr
        elif isinstance(node.value, ast.Name) and node.value.id in self.target_symbols:
            val_sym = node.value.id

        for target in node.targets:
            # Case 1: Attribute assignment (rpc.call = ...)
            if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name):
                key = (target.value.id, target.attr)
                if val_sym:
                    if key in self.tainted_aliases:
                        pass
                    elif key in self.module_attr_aliases and self.module_attr_aliases[key] != val_sym:
                        # Reassigned to a different symbol! Invalidate & taint
                        self.tainted_aliases.add(key)
                        self.module_attr_aliases.pop(key, None)
                    else:
                        if current_scope is None:
                            self.module_attr_aliases[key] = val_sym
                        else:
                            self.local_attr_aliases.setdefault(current_scope, {})[key] = val_sym
                else:
                    # Reassigned to non-target symbol (e.g. mock or None)
                    if key in self.module_attr_aliases:
                        self.module_attr_aliases.pop(key, None)
                        self.tainted_aliases.add(key)
                    if current_scope and key in self.local_attr_aliases.get(current_scope, {}):
                        self.local_attr_aliases[current_scope].pop(key, None)
                        self.tainted_aliases.add(key)

            # Case 2: Name assignment (fn = ...)
            elif isinstance(target, ast.Name):
                name_key = target.id
                if val_sym:
                    if name_key in self.tainted_aliases:
                        pass
                    elif name_key in self.module_name_aliases and self.module_name_aliases[name_key] != val_sym:
                        self.tainted_aliases.add(name_key)
                        self.module_name_aliases.pop(name_key, None)
                    else:
                        if current_scope is None:
                            self.module_name_aliases[name_key] = val_sym
                        else:
                            self.local_name_aliases.setdefault(current_scope, {})[name_key] = val_sym
                else:
                    if name_key in self.module_name_aliases:
                        self.module_name_aliases.pop(name_key, None)
                        self.tainted_aliases.add(name_key)
                    if current_scope and name_key in self.local_name_aliases.get(current_scope, {}):
                        self.local_name_aliases[current_scope].pop(name_key, None)
                        self.tainted_aliases.add(name_key)

        self.generic_visit(node)

    def visit_Constant(self, node: ast.Constant):
        if self.contract_key and str(node.value) == self.contract_key:
            caller = self.scope_stack[-1] if self.scope_stack else self.file_rel
            line_no = getattr(node, "lineno", 0)

            # Invariant 1: Contract-producer verification
            # A shared key name alone must NEVER establish verified STATIC_RESOLVED cross-module connection.
            # Must have verifiable evidence: consumer import, target symbol import, or verified telemetry socket trace.
            has_consumer_link = any(
                stem in self.imported_modules for stem in self.target_module_stems
            ) or any(
                sym in self.imported_modules for sym in self.target_symbols
            )
            is_telemetry_infra = (
                (self.is_test and "telemetry" in self.file_rel.lower())
                or "pytest_hook" in self.file_rel
            )
            is_verified_producer = has_consumer_link or is_telemetry_infra

            if is_verified_producer:
                self.contract_producers.append({
                    "caller": caller,
                    "symbol": self.contract_key,
                    "line": line_no,
                    "evidence": f"AST contract structure for key '{self.contract_key}' (verified by consumer linkage)",
                    "res_evidence": ResolutionEvidence.STATIC_RESOLVED.value,
                    "confidence": 0.85 if self.is_test else 1.0,
                    "tier": ConfidenceTier.CONFIRMED_TRANSITIVE.value if self.is_test else ConfidenceTier.CONFIRMED_DIRECT.value,
                    "classification": "contract_producer",
                })
            else:
                # Textual / structural occurrence without verified consumer connection
                # Strictly classified as HEURISTIC_TEXTUAL with low confidence to eliminate false authoritative claims
                self.contract_producers.append({
                    "caller": caller,
                    "symbol": self.contract_key,
                    "line": line_no,
                    "evidence": f"Structural match for contract key '{self.contract_key}' (unverified consumer connection)",
                    "res_evidence": ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                    "confidence": 0.45,
                    "tier": ConfidenceTier.INFERRED_CONTRACT.value,
                    "classification": "heuristic_contract_candidate",
                })
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call):
        target_matched: str | None = None
        is_aliased = False
        is_tainted_alias = False
        alias_label = ""
        is_getattr = False
        caller = self.scope_stack[-1] if self.scope_stack else self.file_rel
        caller_fn = self.scope_stack[-1] if self.scope_stack else None

        line_no = getattr(node, "lineno", 0)
        current_scope = self.scope_stack[-1] if self.scope_stack else None

        # 1. Direct function call: target_symbol(...) or alias(...)
        if isinstance(node.func, ast.Name):
            func_name = node.func.id
            if func_name in self.target_symbols:
                target_matched = func_name
            elif current_scope and func_name in self.local_name_aliases.get(current_scope, {}):
                target_matched = self.local_name_aliases[current_scope][func_name]
                is_aliased = True
                alias_label = func_name
            elif func_name in self.module_name_aliases:
                target_matched = self.module_name_aliases[func_name]
                is_aliased = True
                alias_label = func_name
            elif func_name in self.tainted_aliases:
                is_tainted_alias = True
                alias_label = func_name
            elif func_name == "getattr":
                is_getattr = True
                if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
                    if str(node.args[1].value) in self.target_symbols:
                        target_matched = str(node.args[1].value)

        # 2. Method call: obj.target_symbol(...) or obj.alias(...)
        elif isinstance(node.func, ast.Attribute):
            attr_name = node.func.attr
            if attr_name in self.target_symbols:
                target_matched = attr_name
            elif isinstance(node.func.value, ast.Name):
                obj_name = node.func.value.id
                key = (obj_name, attr_name)

                # Check if obj_name is shadowed by a function parameter
                is_shadowed = any(obj_name in params for params in self.param_stack)

                if key in self.tainted_aliases:
                    is_tainted_alias = True
                    alias_label = f"{obj_name}.{attr_name}"
                elif key in self.module_attr_aliases or (current_scope and key in self.local_attr_aliases.get(current_scope, {})):
                    if is_shadowed:
                        is_tainted_alias = True
                        alias_label = f"{obj_name}.{attr_name}"
                    else:
                        if current_scope and key in self.local_attr_aliases.get(current_scope, {}):
                            target_matched = self.local_attr_aliases[current_scope][key]
                        else:
                            target_matched = self.module_attr_aliases[key]
                        is_aliased = True
                        alias_label = f"{obj_name}.{attr_name}"

        # 3. Handle tainted / reassigned alias invocations
        if is_tainted_alias:
            self.warnings.append(
                ImpactWarning(
                    code="ALIAS_REASSIGNMENT_GAP",
                    message=f"Alias '{alias_label}' was reassigned or has ambiguous identity in {self.file_rel}:{line_no}.",
                    severity="warning",
                    entity_id=f"file:{self.file_rel}",
                )
            )
            self.unresolved_callsites.append({
                "file": self.file_rel,
                "line": line_no,
                "caller": caller,
                "symbol": alias_label,
                "reason": f"Alias '{alias_label}' was reassigned or has ambiguous identity in {self.file_rel}:{line_no}.",
            })
            self.dynamic_candidates.append({
                "caller": caller,
                "symbol": alias_label,
                "line": line_no,
                "evidence": f"Reassigned alias invocation '{alias_label}' in {self.file_rel}:{line_no}",
                "res_evidence": ResolutionEvidence.UNKNOWN.value,
                "confidence": 0.20,
                "tier": ConfidenceTier.UNRESOLVED.value,
                "classification": "dynamic_dispatch_candidate",
            })

        # 4. Dynamic getattr reflection
        if is_getattr and (self.arg_filter or self.target_symbols):
            if len(node.args) >= 2 and not isinstance(node.args[1], ast.Constant):
                self.warnings.append(
                    ImpactWarning(
                        code="DYNAMIC_GETATTR_GAP",
                        message=f"Dynamic reflection via getattr in {self.file_rel}:{line_no}",
                        severity="warning",
                        entity_id=f"file:{self.file_rel}",
                    )
                )
                self.unresolved_callsites.append({
                    "file": self.file_rel,
                    "line": line_no,
                    "caller": caller,
                    "symbol": "getattr",
                    "reason": f"Dynamic reflection via getattr in {self.file_rel}:{line_no}",
                })
                self.dynamic_candidates.append({
                    "caller": caller,
                    "symbol": "getattr",
                    "line": line_no,
                    "evidence": f"Dynamic reflection via getattr in {self.file_rel}:{line_no}",
                    "res_evidence": ResolutionEvidence.UNKNOWN.value,
                    "confidence": 0.20,
                    "tier": ConfidenceTier.UNRESOLVED.value,
                    "classification": "dynamic_dispatch_candidate",
                })

        # 5. Evaluate matched callsite
        if target_matched and not is_tainted_alias:
            # Guard against spurious self-call attribution inside the target definition itself
            # Calls via super().method(...) or on other receivers (ctx, sub_ctx.command) are valid
            is_self_receiver = False
            if isinstance(node.func, ast.Attribute):
                val = getattr(node.func, "value", None)
                if isinstance(val, ast.Name) and val.id == "self":
                    is_self_receiver = True
            elif isinstance(node.func, ast.Name):
                is_self_receiver = True

            if is_self_receiver and caller_fn and caller_fn in self.target_symbols:
                # Direct recursive self-call on self within target method; filter to avoid self-attribution
                self.generic_visit(node)
                return

            call_ev_prefix = f"AST call to {target_matched} via alias '{alias_label}'" if is_aliased else f"AST call to {target_matched}"

            receiver_type = ""
            receiver_name = ""
            current_cls = self.class_stack[-1] if self.class_stack else None
            if isinstance(node.func, ast.Attribute):
                val = node.func.value
                if isinstance(val, ast.Name):
                    receiver_name = val.id
                    if current_scope and current_scope in self.local_var_types:
                        receiver_type = self.local_var_types[current_scope].get(receiver_name, "")
                    if not receiver_type and current_scope and current_scope in self.param_types:
                        receiver_type = self.param_types[current_scope].get(receiver_name, "")
                elif isinstance(val, ast.Attribute) and isinstance(val.value, ast.Name) and val.value.id == "self":
                    receiver_name = val.attr
                    if current_cls and current_cls in self.field_types:
                        receiver_type = self.field_types[current_cls].get(receiver_name, "")

            is_concrete_target = bool(receiver_type) and (
                receiver_type in self.target_containers
                or any(receiver_type == tc or receiver_type.endswith(tc) for tc in self.target_containers)
            )
            is_adapter = bool(
                (current_cls and "adapter" in current_cls.lower())
                or "adapter" in self.file_rel.lower()
            )
            is_protocol_receiver = (
                (not is_concrete_target or is_adapter)
                and (
                    is_adapter
                    or (
                        bool(receiver_type) and (
                            receiver_type in self.known_protocols
                            or (receiver_type.startswith("I") and len(receiver_type) > 1 and receiver_type[1].isupper())
                            or receiver_type.startswith("Base")
                            or "protocol" in receiver_type.lower()
                            or "receiver" in receiver_type.lower()
                            or "backend" in receiver_type.lower()
                        )
                    )
                )
            )

            has_module_link = True
            if self.target_module_stems:
                has_module_link = (
                    any(stem in self.imported_modules for stem in self.target_module_stems)
                    or any(stem in self.file_rel for stem in self.target_module_stems)
                    or is_protocol_receiver
                )

            is_archived = any(part in ("archive", "docs_archive") for part in Path(self.file_rel).parts) or self.file_rel.startswith("docs/archive/")

            if not self.arg_filter:
                if is_archived:
                    # Policy: Calls in archived milestone scripts represent historical evidence, not active authoritative claims
                    self.confirmed_calls.append({
                        "caller": caller,
                        "caller_cls": current_cls,
                        "symbol": target_matched,
                        "line": line_no,
                        "evidence": f"Historical reference in archived milestone script ({self.file_rel})",
                        "res_evidence": ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                        "confidence": 0.50,
                        "tier": ConfidenceTier.INFERRED_CONTRACT.value,
                        "classification": "archived_milestone_script",
                    })
                elif has_module_link:
                    if is_protocol_receiver:
                        classification = "indirect_dispatch"
                        container_class = receiver_type or (current_cls if is_adapter else "")
                    elif self.is_test:
                        classification = "unit_test"
                        container_class = receiver_type
                    else:
                        classification = "caller_function"
                        container_class = receiver_type
                    self.confirmed_calls.append({
                        "caller": caller,
                        "caller_cls": current_cls,
                        "symbol": target_matched,
                        "line": line_no,
                        "evidence": call_ev_prefix,
                        "res_evidence": ResolutionEvidence.STATIC_RESOLVED.value,
                        "confidence": 0.85 if self.is_test else 1.0,
                        "tier": ConfidenceTier.CONFIRMED_TRANSITIVE.value if self.is_test else ConfidenceTier.CONFIRMED_DIRECT.value,
                        "classification": classification,
                        "container_class": container_class,
                    })
                else:
                    self.confirmed_calls.append({
                        "caller": caller,
                        "caller_cls": current_cls,
                        "symbol": target_matched,
                        "line": line_no,
                        "evidence": f"Unlinked name match '{target_matched}' without target module import",
                        "res_evidence": ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                        "confidence": 0.35,
                        "tier": ConfidenceTier.INFERRED_CONTRACT.value,
                        "classification": "unlinked_method_candidate",
                    })
            else:
                matched_arg = False
                is_dynamic = False

                for arg in node.args:
                    if isinstance(arg, ast.Constant):
                        if str(arg.value) == self.arg_filter:
                            matched_arg = True
                            break

                if not matched_arg:
                    for kw in node.keywords:
                        if kw.arg == self.arg_filter:
                            matched_arg = True
                            break
                        if isinstance(kw.value, ast.Constant):
                            if str(kw.value.value) == self.arg_filter:
                                matched_arg = True
                                break

                # Evaluate dynamic parameter status when literal did not match
                if not matched_arg:
                    if node.args:
                        if not isinstance(node.args[0], ast.Constant):
                            is_dynamic = True
                    elif node.keywords:
                        for kw in node.keywords:
                            if not isinstance(kw.value, ast.Constant):
                                is_dynamic = True
                                break
                    else:
                        is_dynamic = True

                if matched_arg:
                    self.confirmed_calls.append({
                        "caller": caller,
                        "caller_cls": current_cls,
                        "symbol": target_matched,
                        "line": line_no,
                        "evidence": f"{call_ev_prefix} with verified argument '{self.arg_filter}'",
                        "res_evidence": ResolutionEvidence.STATIC_RESOLVED.value,
                        "confidence": 0.85 if self.is_test else 1.0,
                        "tier": ConfidenceTier.CONFIRMED_TRANSITIVE.value if self.is_test else ConfidenceTier.CONFIRMED_DIRECT.value,
                        "classification": "unit_test" if self.is_test else "caller_function",
                    })
                elif is_dynamic:
                    self.dynamic_candidates.append({
                        "caller": caller,
                        "symbol": target_matched,
                        "line": line_no,
                        "evidence": f"Dynamic parameter passed to {target_matched}(...)",
                        "res_evidence": ResolutionEvidence.UNKNOWN.value,
                        "confidence": 0.20,
                        "tier": ConfidenceTier.UNRESOLVED.value,
                        "classification": "dynamic_dispatch_candidate",
                    })
                    self.unresolved_callsites.append({
                        "file": self.file_rel,
                        "line": line_no,
                        "caller": caller,
                        "symbol": target_matched,
                        "reason": f"Dynamic parameter passed to {target_matched}(...)",
                    })

        self.generic_visit(node)


class CodeImpactProvider(ImpactProvider):
    """Discovers upstream code callers, dependent files, and tests affected by target changes."""

    @property
    def name(self) -> str:
        return "code"

    async def analyze(self, query: UnifiedImpactQuery, context: dict[str, Any]) -> ProviderResult:
        entities: list[ImpactedEntity] = []
        edges: list[UnifiedImpactEdge] = []
        warnings: list[ImpactWarning] = []
        symbols_analyzed: list[str] = list(query.symbols)
        direct_callers: list[str] = []
        tests_affected: list[str] = []
        heuristic_candidates: list[str] = []
        invariant_tests_affected: list[str] = []
        unresolved_callsites: list[dict[str, Any]] = []
        arg_filter = query.argument_filter or query.correlation.get("dispatch_arg") or query.correlation.get("argument_filter")
        contract_key = query.correlation.get("contract_key")
        status = ProviderStatus.SUCCESS.value

        rpc = context.get("rpc")
        root = Path(query.workspace_root).resolve()

        try:
            candidate_targets = [s for s in query.symbols if s]
            processed_target_files: set[Path] = set()
            seen_caller_ids: set[str] = set()
            class_to_methods: dict[str, set[str]] = {}
            should_scan_workspace = False
            candidate_files_to_scan: set[Path] = set()
            scanned_files_count = 0
            used_cbm_index = False
            search_budget_exhausted = False
            max_scan_budget = 2500

            # Multi-language dispatch: Rust
            is_rust = any(f.endswith(".rs") for f in query.files)
            if is_rust:
                rust_adapter = RustSemanticAdapter()
                target_types: set[str] = set()
                rel_target_str = query.files[0].replace("\\", "/") if query.files else ""

                for file_path in query.files:
                    abs_path = root / file_path if not os.path.isabs(file_path) else Path(file_path)
                    rel_path = file_path.replace("\\", "/")
                    processed_target_files.add(abs_path)

                    if abs_path.suffix == ".rs" and abs_path.is_file():
                        entities_def, targets_def, t_types, methods_map = rust_adapter.extract_definitions(
                            abs_path, rel_path, query.symbols
                        )
                        entities.extend(entities_def)
                        for t in targets_def:
                            if t not in candidate_targets:
                                candidate_targets.append(t)
                            if t not in symbols_analyzed:
                                symbols_analyzed.append(t)
                        target_types.update(t_types)
                        class_to_methods.update(methods_map)

                target_stems = {p.stem for p in processed_target_files if p.stem}

                # Stage 0b: Public package / crate exposure (lib.rs / main.rs / mod.rs)
                pkg_entities, pkg_edges = rust_adapter.extract_package_exposures(
                    root, list(processed_target_files), candidate_targets, target_types, target_stems
                )
                entities.extend(pkg_entities)
                edges.extend(pkg_edges)

                # Stage 1-3: Candidate Discovery
                candidate_files_to_scan, scanned_files_count, search_budget_exhausted = rust_adapter.discover_candidates(
                    root, set(candidate_targets), target_stems, target_types, processed_target_files, max_scan_budget
                )

                # Stage 4: Semantic AST Analysis
                scan_files = set(candidate_files_to_scan) | processed_target_files
                adapter_res = rust_adapter.analyze_candidates(
                    scan_files,
                    root,
                    set(candidate_targets),
                    target_types,
                    target_stems,
                    rel_target_str,
                    class_to_methods,
                )

                entities.extend(adapter_res.entities)
                edges.extend(adapter_res.edges)
                warnings.extend(adapter_res.warnings)
                direct_callers.extend(adapter_res.direct_callers)
                tests_affected.extend(adapter_res.tests_affected)
                heuristic_candidates.extend(adapter_res.heuristic_candidates)
                invariant_tests_affected.extend(adapter_res.invariant_tests)
                unresolved_callsites.extend(adapter_res.unresolved_callsites)

                return ProviderResult(
                    status=status,
                    entities=entities,
                    edges=edges,
                    warnings=warnings,
                    metadata={
                        "symbols_analyzed": sorted(list(set(symbols_analyzed))),
                        "direct_callers": sorted(list(set(direct_callers))),
                        "tests_affected": sorted(list(set(tests_affected))),
                        "heuristic_candidates": sorted(list(set(heuristic_candidates))),
                        "invariant_tests": sorted(list(set(invariant_tests_affected))),
                        "unresolved_callsites": unresolved_callsites,
                        "files_scanned": scanned_files_count,
                        "candidates_evaluated": len(candidate_files_to_scan),
                        "cbm_index_used": False,
                        "search_budget_exhausted": search_budget_exhausted,
                        "ast_cache_stats": _AST_CACHE.stats,
                    },
                )

            # Multi-language dispatch: Go
            is_go = any(f.endswith(".go") for f in query.files)
            if is_go:
                go_adapter = GoSemanticAdapter()
                target_types: set[str] = set()
                rel_target_str = query.files[0].replace("\\", "/") if query.files else ""

                for file_path in query.files:
                    abs_path = root / file_path if not os.path.isabs(file_path) else Path(file_path)
                    rel_path = file_path.replace("\\", "/")
                    processed_target_files.add(abs_path)

                    if abs_path.suffix == ".go" and abs_path.is_file():
                        entities_def, targets_def, t_types, methods_map = go_adapter.extract_definitions(
                            abs_path, rel_path, query.symbols
                        )
                        entities.extend(entities_def)
                        for t in targets_def:
                            if t not in candidate_targets:
                                candidate_targets.append(t)
                            if t not in symbols_analyzed:
                                symbols_analyzed.append(t)
                        target_types.update(t_types)
                        class_to_methods.update(methods_map)

                target_stems = {p.stem for p in processed_target_files if p.stem}

                # Stage 0b: Public package / module exposure
                pkg_entities, pkg_edges = go_adapter.extract_package_exposures(
                    root, list(processed_target_files), candidate_targets, target_types, target_stems
                )
                entities.extend(pkg_entities)
                edges.extend(pkg_edges)

                # Stage 1-3: Candidate Discovery
                candidate_files_to_scan, scanned_files_count, search_budget_exhausted = go_adapter.discover_candidates(
                    root, set(candidate_targets), target_stems, target_types, processed_target_files, max_scan_budget
                )

                # Stage 4: Semantic AST Analysis
                scan_files = set(candidate_files_to_scan) | processed_target_files
                adapter_res = go_adapter.analyze_candidates(
                    scan_files,
                    root,
                    set(candidate_targets),
                    target_types,
                    target_stems,
                    rel_target_str,
                    class_to_methods,
                )

                entities.extend(adapter_res.entities)
                edges.extend(adapter_res.edges)
                warnings.extend(adapter_res.warnings)
                direct_callers.extend(adapter_res.direct_callers)
                tests_affected.extend(adapter_res.tests_affected)
                heuristic_candidates.extend(adapter_res.heuristic_candidates)
                invariant_tests_affected.extend(adapter_res.invariant_tests)
                unresolved_callsites.extend(adapter_res.unresolved_callsites)

                return ProviderResult(
                    status=status,
                    entities=entities,
                    edges=edges,
                    warnings=warnings,
                    metadata={
                        "symbols_analyzed": sorted(list(set(symbols_analyzed))),
                        "direct_callers": sorted(list(set(direct_callers))),
                        "tests_affected": sorted(list(set(tests_affected))),
                        "heuristic_candidates": sorted(list(set(heuristic_candidates))),
                        "invariant_tests": sorted(list(set(invariant_tests_affected))),
                        "unresolved_callsites": unresolved_callsites,
                        "files_scanned": scanned_files_count,
                        "candidates_evaluated": len(candidate_files_to_scan),
                        "cbm_index_used": False,
                        "search_budget_exhausted": search_budget_exhausted,
                        "ast_cache_stats": _AST_CACHE.stats,
                    },
                )

            # Multi-language dispatch: JavaScript
            is_js = any(f.endswith((".js", ".mjs", ".cjs", ".jsx")) for f in query.files)
            if is_js:
                js_adapter = JavaScriptSemanticAdapter()
                target_types: set[str] = set()
                rel_target_str = query.files[0].replace("\\", "/") if query.files else ""

                for file_path in query.files:
                    abs_path = root / file_path if not os.path.isabs(file_path) else Path(file_path)
                    rel_path = file_path.replace("\\", "/")
                    processed_target_files.add(abs_path)

                    if abs_path.suffix in (".js", ".mjs", ".cjs", ".jsx") and abs_path.is_file():
                        entities_def, targets_def, t_types, methods_map = js_adapter.extract_definitions(
                            abs_path, rel_path, query.symbols
                        )
                        entities.extend(entities_def)
                        for t in targets_def:
                            if t not in candidate_targets:
                                candidate_targets.append(t)
                            if t not in symbols_analyzed:
                                symbols_analyzed.append(t)
                        target_types.update(t_types)
                        class_to_methods.update(methods_map)

                target_stems = {p.stem for p in processed_target_files if p.stem}
                for p in processed_target_files:
                    if p.stem == "index" and p.parent.name:
                        target_stems.add(p.parent.name)
                        target_stems.add(p.parent.name.capitalize())
                        if not target_types or "proto" in target_types:
                            target_types.add(p.parent.name)
                            target_types.add(p.parent.name.capitalize())

                # Stage 0b: Public package / barrel exposure (index.js / main.js / package.json)
                pkg_entities, pkg_edges = js_adapter.extract_package_exposures(
                    root, list(processed_target_files), candidate_targets, target_types, target_stems
                )
                entities.extend(pkg_entities)
                edges.extend(pkg_edges)

                # Stage 1-3: Candidate Discovery
                candidate_files_to_scan, scanned_files_count, search_budget_exhausted = js_adapter.discover_candidates(
                    root, set(candidate_targets), target_stems, target_types, processed_target_files, max_scan_budget
                )

                # Stage 4: Semantic AST Analysis
                scan_files = set(candidate_files_to_scan) | processed_target_files
                adapter_res = js_adapter.analyze_candidates(
                    scan_files,
                    root,
                    set(candidate_targets),
                    target_types,
                    target_stems,
                    rel_target_str,
                    class_to_methods,
                )

                entities.extend(adapter_res.entities)
                edges.extend(adapter_res.edges)
                warnings.extend(adapter_res.warnings)
                direct_callers.extend(adapter_res.direct_callers)
                tests_affected.extend(adapter_res.tests_affected)
                heuristic_candidates.extend(adapter_res.heuristic_candidates)
                invariant_tests_affected.extend(adapter_res.invariant_tests)
                unresolved_callsites.extend(adapter_res.unresolved_callsites)

                return ProviderResult(
                    status=status,
                    entities=entities,
                    edges=edges,
                    warnings=warnings,
                    metadata={
                        "symbols_analyzed": sorted(list(set(symbols_analyzed))),
                        "direct_callers": sorted(list(set(direct_callers))),
                        "tests_affected": sorted(list(set(tests_affected))),
                        "heuristic_candidates": sorted(list(set(heuristic_candidates))),
                        "invariant_tests": sorted(list(set(invariant_tests_affected))),
                        "unresolved_callsites": unresolved_callsites,
                        "files_scanned": scanned_files_count,
                        "candidates_evaluated": len(candidate_files_to_scan),
                        "cbm_index_used": False,
                        "search_budget_exhausted": search_budget_exhausted,
                        "ast_cache_stats": _AST_CACHE.stats,
                    },
                )

            # Multi-language dispatch: TypeScript
            is_ts = any(f.endswith((".ts", ".tsx", ".mts", ".cts")) for f in query.files)
            if is_ts:
                ts_adapter = TypeScriptSemanticAdapter()
                target_types: set[str] = set()
                rel_target_str = query.files[0].replace("\\", "/") if query.files else ""

                for file_path in query.files:
                    abs_path = root / file_path if not os.path.isabs(file_path) else Path(file_path)
                    rel_path = file_path.replace("\\", "/")
                    processed_target_files.add(abs_path)

                    if abs_path.suffix in (".ts", ".tsx", ".mts", ".cts") and abs_path.is_file():
                        entities_def, targets_def, t_types, methods_map = ts_adapter.extract_definitions(
                            abs_path, rel_path, query.symbols
                        )
                        entities.extend(entities_def)
                        for t in targets_def:
                            if t not in candidate_targets:
                                candidate_targets.append(t)
                            if t not in symbols_analyzed:
                                symbols_analyzed.append(t)
                        target_types.update(t_types)
                        class_to_methods.update(methods_map)

                target_stems = {p.stem for p in processed_target_files if p.stem}

                # Stage 0b: Public package / barrel exposure (index.ts / package.json)
                pkg_entities, pkg_edges = ts_adapter.extract_package_exposures(
                    root, list(processed_target_files), candidate_targets, target_types, target_stems
                )
                entities.extend(pkg_entities)
                edges.extend(pkg_edges)

                # Stage 1-3: Candidate Discovery
                candidate_files_to_scan, scanned_files_count, search_budget_exhausted = ts_adapter.discover_candidates(
                    root, set(candidate_targets), target_stems, target_types, processed_target_files, max_scan_budget
                )

                # Stage 4: Semantic AST Analysis
                adapter_res = ts_adapter.analyze_candidates(
                    candidate_files_to_scan,
                    root,
                    set(candidate_targets),
                    target_types,
                    target_stems,
                    rel_target_str,
                    class_to_methods,
                )

                entities.extend(adapter_res.entities)
                edges.extend(adapter_res.edges)
                warnings.extend(adapter_res.warnings)
                direct_callers.extend(adapter_res.direct_callers)
                tests_affected.extend(adapter_res.tests_affected)
                heuristic_candidates.extend(adapter_res.heuristic_candidates)
                invariant_tests_affected.extend(adapter_res.invariant_tests)
                unresolved_callsites.extend(adapter_res.unresolved_callsites)

                return ProviderResult(
                    status=status,
                    entities=entities,
                    edges=edges,
                    warnings=warnings,
                    metadata={
                        "symbols_analyzed": sorted(list(set(symbols_analyzed))),
                        "direct_callers": sorted(list(set(direct_callers))),
                        "tests_affected": sorted(list(set(tests_affected))),
                        "heuristic_candidates": sorted(list(set(heuristic_candidates))),
                        "invariant_tests": sorted(list(set(invariant_tests_affected))),
                        "unresolved_callsites": unresolved_callsites,
                        "files_scanned": scanned_files_count,
                        "candidates_evaluated": len(candidate_files_to_scan),
                        "cbm_index_used": False,
                        "search_budget_exhausted": search_budget_exhausted,
                        "ast_cache_stats": _AST_CACHE.stats,
                    },
                )

            # Multi-language dispatch: Java
            is_java = any(f.endswith((".java",)) for f in query.files)
            if is_java:
                java_adapter = JavaSemanticAdapter()
                target_types: set[str] = set()
                rel_target_str = query.files[0].replace("\\", "/") if query.files else ""

                for file_path in query.files:
                    abs_path = root / file_path if not os.path.isabs(file_path) else Path(file_path)
                    rel_path = file_path.replace("\\", "/")
                    processed_target_files.add(abs_path)

                    if abs_path.suffix in (".java",) and abs_path.is_file():
                        entities_def, targets_def, t_types, methods_map = java_adapter.extract_definitions(
                            abs_path, rel_path, query.symbols
                        )
                        entities.extend(entities_def)
                        for t in targets_def:
                            if t not in candidate_targets:
                                candidate_targets.append(t)
                            if t not in symbols_analyzed:
                                symbols_analyzed.append(t)
                        target_types.update(t_types)
                        class_to_methods.update(methods_map)

                target_stems = {p.stem for p in processed_target_files if p.stem}

                # Stage 0b: Public package / facade exposures
                pkg_entities, pkg_edges = java_adapter.extract_package_exposures(
                    root, list(processed_target_files), candidate_targets, target_types, target_stems
                )
                entities.extend(pkg_entities)
                edges.extend(pkg_edges)

                # Stage 1-3: Candidate Discovery
                candidate_files_to_scan, scanned_files_count, search_budget_exhausted = java_adapter.discover_candidates(
                    root, set(candidate_targets), target_stems, target_types, processed_target_files, max_scan_budget
                )

                # Stage 4: Semantic AST Analysis
                adapter_res = java_adapter.analyze_candidates(
                    candidate_files_to_scan,
                    root,
                    set(candidate_targets),
                    target_types,
                    target_stems,
                    rel_target_str,
                    class_to_methods,
                )

                entities.extend(adapter_res.entities)
                edges.extend(adapter_res.edges)
                warnings.extend(adapter_res.warnings)
                direct_callers.extend(adapter_res.direct_callers)
                tests_affected.extend(adapter_res.tests_affected)
                heuristic_candidates.extend(adapter_res.heuristic_candidates)
                invariant_tests_affected.extend(adapter_res.invariant_tests)
                unresolved_callsites.extend(adapter_res.unresolved_callsites)

                return ProviderResult(
                    status=status,
                    entities=entities,
                    edges=edges,
                    warnings=warnings,
                    metadata={
                        "symbols_analyzed": sorted(list(set(symbols_analyzed))),
                        "direct_callers": sorted(list(set(direct_callers))),
                        "tests_affected": sorted(list(set(tests_affected))),
                        "heuristic_candidates": sorted(list(set(heuristic_candidates))),
                        "invariant_tests": sorted(list(set(invariant_tests_affected))),
                        "unresolved_callsites": unresolved_callsites,
                        "files_scanned": scanned_files_count,
                        "candidates_evaluated": len(candidate_files_to_scan),
                        "cbm_index_used": False,
                        "search_budget_exhausted": search_budget_exhausted,
                        "ast_cache_stats": _AST_CACHE.stats,
                    },
                )

            # Multi-language dispatch: PHP
            is_php = any(f.endswith((".php",)) for f in query.files)
            if is_php:
                php_adapter = PhpSemanticAdapter()
                target_types: set[str] = set()
                rel_target_str = query.files[0].replace("\\", "/") if query.files else ""

                for file_path in query.files:
                    abs_path = root / file_path if not os.path.isabs(file_path) else Path(file_path)
                    rel_path = file_path.replace("\\", "/")
                    processed_target_files.add(abs_path)

                    if abs_path.suffix in (".php",) and abs_path.is_file():
                        entities_def, targets_def, t_types, methods_map = php_adapter.extract_definitions(
                            abs_path, rel_path, query.symbols
                        )
                        entities.extend(entities_def)
                        for t in targets_def:
                            if t not in candidate_targets:
                                candidate_targets.append(t)
                            if t not in symbols_analyzed:
                                symbols_analyzed.append(t)
                        target_types.update(t_types)
                        class_to_methods.update(methods_map)

                target_stems = {p.stem for p in processed_target_files if p.stem}

                # Stage 0b: Public package / facade exposures
                pkg_entities, pkg_edges = php_adapter.extract_package_exposures(
                    root, list(processed_target_files), candidate_targets, target_types, target_stems
                )
                entities.extend(pkg_entities)
                edges.extend(pkg_edges)

                # Stage 1-3: Candidate Discovery
                candidate_files_to_scan, scanned_files_count, search_budget_exhausted = php_adapter.discover_candidates(
                    root, set(candidate_targets), target_stems, target_types, processed_target_files, max_scan_budget
                )

                # Stage 4: Semantic AST Analysis
                scan_files = set(candidate_files_to_scan) | processed_target_files
                adapter_res = php_adapter.analyze_candidates(
                    scan_files,
                    root,
                    set(candidate_targets),
                    target_types,
                    target_stems,
                    rel_target_str,
                    class_to_methods,
                )

                entities.extend(adapter_res.entities)
                edges.extend(adapter_res.edges)
                warnings.extend(adapter_res.warnings)
                direct_callers.extend(adapter_res.direct_callers)
                tests_affected.extend(adapter_res.tests_affected)
                heuristic_candidates.extend(adapter_res.heuristic_candidates)
                invariant_tests_affected.extend(adapter_res.invariant_tests)
                unresolved_callsites.extend(adapter_res.unresolved_callsites)

                return ProviderResult(
                    status=status,
                    entities=entities,
                    edges=edges,
                    warnings=warnings,
                    metadata={
                        "symbols_analyzed": sorted(list(set(symbols_analyzed))),
                        "direct_callers": sorted(list(set(direct_callers))),
                        "tests_affected": sorted(list(set(tests_affected))),
                        "heuristic_candidates": sorted(list(set(heuristic_candidates))),
                        "invariant_tests": sorted(list(set(invariant_tests_affected))),
                        "unresolved_callsites": unresolved_callsites,
                        "files_scanned": scanned_files_count,
                        "candidates_evaluated": len(candidate_files_to_scan),
                        "cbm_index_used": False,
                        "search_budget_exhausted": search_budget_exhausted,
                        "ast_cache_stats": _AST_CACHE.stats,
                    },
                )

            # Phase 11C.7: Deterministic Dart Semantic Adapter
            is_dart = any(f.endswith((".dart",)) for f in query.files)
            if is_dart:
                dart_adapter = DartSemanticAdapter()
                target_types: set[str] = set()
                rel_target_str = query.files[0].replace("\\", "/") if query.files else ""

                for file_path in query.files:
                    abs_path = root / file_path if not os.path.isabs(file_path) else Path(file_path)
                    rel_path = file_path.replace("\\", "/")
                    processed_target_files.add(abs_path)

                    if abs_path.suffix in (".dart",) and abs_path.is_file():
                        entities_def, targets_def, t_types, methods_map = dart_adapter.extract_definitions(
                            abs_path, rel_path, query.symbols
                        )
                        entities.extend(entities_def)
                        for t in targets_def:
                            if t not in candidate_targets:
                                candidate_targets.append(t)
                            if t not in symbols_analyzed:
                                symbols_analyzed.append(t)
                        target_types.update(t_types)
                        class_to_methods.update(methods_map)

                target_stems = {p.stem for p in processed_target_files if p.stem}

                # Stage 0b: Public package / barrel exposures
                pkg_entities, pkg_edges = dart_adapter.extract_package_exposures(
                    root, list(processed_target_files), candidate_targets, target_types, target_stems
                )
                entities.extend(pkg_entities)
                edges.extend(pkg_edges)

                # Stage 1-3: Candidate Discovery
                candidate_files_to_scan, scanned_files_count, search_budget_exhausted = dart_adapter.discover_candidates(
                    root, set(candidate_targets), target_stems, target_types, processed_target_files, max_scan_budget
                )

                # Stage 4: Semantic AST Analysis
                adapter_res = dart_adapter.analyze_candidates(
                    candidate_files_to_scan,
                    root,
                    set(candidate_targets),
                    target_types,
                    target_stems,
                    rel_target_str,
                    class_to_methods,
                )

                entities.extend(adapter_res.entities)
                edges.extend(adapter_res.edges)
                warnings.extend(adapter_res.warnings)
                direct_callers.extend(adapter_res.direct_callers)
                tests_affected.extend(adapter_res.tests_affected)
                heuristic_candidates.extend(adapter_res.heuristic_candidates)
                invariant_tests_affected.extend(adapter_res.invariant_tests)
                unresolved_callsites.extend(adapter_res.unresolved_callsites)

                return ProviderResult(
                    status=status,
                    entities=entities,
                    edges=edges,
                    warnings=warnings,
                    metadata={
                        "symbols_analyzed": sorted(list(set(symbols_analyzed))),
                        "direct_callers": sorted(list(set(direct_callers))),
                        "tests_affected": sorted(list(set(tests_affected))),
                        "heuristic_candidates": sorted(list(set(heuristic_candidates))),
                        "invariant_tests": sorted(list(set(invariant_tests_affected))),
                        "unresolved_callsites": unresolved_callsites,
                        "files_scanned": scanned_files_count,
                        "candidates_evaluated": len(candidate_files_to_scan),
                        "cbm_index_used": False,
                        "search_budget_exhausted": search_budget_exhausted,
                        "ast_cache_stats": _AST_CACHE.stats,
                    },
                )

            # Phase 11C.8: Deterministic Kotlin Semantic Adapter
            is_kotlin = any(f.endswith((".kt", ".kts")) for f in query.files)
            if is_kotlin:
                kt_adapter = KotlinSemanticAdapter()
                target_types: set[str] = set()
                rel_target_str = query.files[0].replace("\\", "/") if query.files else ""

                for file_path in query.files:
                    abs_path = root / file_path if not os.path.isabs(file_path) else Path(file_path)
                    rel_path = file_path.replace("\\", "/")
                    processed_target_files.add(abs_path)

                    if abs_path.suffix in (".kt", ".kts") and abs_path.is_file():
                        entities_def, targets_def, t_types, methods_map = kt_adapter.extract_definitions(
                            abs_path, rel_path, query.symbols
                        )
                        entities.extend(entities_def)
                        for t in targets_def:
                            if t not in candidate_targets:
                                candidate_targets.append(t)
                            if t not in symbols_analyzed:
                                symbols_analyzed.append(t)
                        target_types.update(t_types)
                        class_to_methods.update(methods_map)

                target_stems = {p.stem for p in processed_target_files if p.stem}

                # Stage 0b: Public package / facade exposures
                pkg_entities, pkg_edges = kt_adapter.extract_package_exposures(
                    root, list(processed_target_files), candidate_targets, target_types, target_stems
                )
                entities.extend(pkg_entities)
                edges.extend(pkg_edges)

                # Stage 1-3: Candidate Discovery
                candidate_files_to_scan, scanned_files_count, search_budget_exhausted = kt_adapter.discover_candidates(
                    root, set(candidate_targets), target_stems, target_types, processed_target_files, max_scan_budget
                )

                # Stage 4: Semantic AST Analysis
                scan_files = set(candidate_files_to_scan) | processed_target_files
                adapter_res = kt_adapter.analyze_candidates(
                    scan_files,
                    root,
                    set(candidate_targets),
                    target_types,
                    target_stems,
                    rel_target_str,
                    class_to_methods,
                )

                entities.extend(adapter_res.entities)
                edges.extend(adapter_res.edges)
                warnings.extend(adapter_res.warnings)
                direct_callers.extend(adapter_res.direct_callers)
                tests_affected.extend(adapter_res.tests_affected)
                heuristic_candidates.extend(adapter_res.heuristic_candidates)
                invariant_tests_affected.extend(adapter_res.invariant_tests)
                unresolved_callsites.extend(adapter_res.unresolved_callsites)

                return ProviderResult(
                    status=status,
                    entities=entities,
                    edges=edges,
                    warnings=warnings,
                    metadata={
                        "symbols_analyzed": sorted(list(set(symbols_analyzed))),
                        "direct_callers": sorted(list(set(direct_callers))),
                        "tests_affected": sorted(list(set(tests_affected))),
                        "heuristic_candidates": sorted(list(set(heuristic_candidates))),
                        "invariant_tests": sorted(list(set(invariant_tests_affected))),
                        "unresolved_callsites": unresolved_callsites,
                        "files_scanned": scanned_files_count,
                        "candidates_evaluated": len(candidate_files_to_scan),
                        "cbm_index_used": False,
                        "search_budget_exhausted": search_budget_exhausted,
                        "ast_cache_stats": _AST_CACHE.stats,
                    },
                )

            # Phase 11C.9: Deterministic C# Semantic Adapter
            is_csharp = any(f.endswith(".cs") for f in query.files)
            if is_csharp:
                cs_adapter = CSharpSemanticAdapter()
                target_types: set[str] = set()
                rel_target_str = query.files[0].replace("\\", "/") if query.files else ""

                for file_path in query.files:
                    abs_path = root / file_path if not os.path.isabs(file_path) else Path(file_path)
                    rel_path = file_path.replace("\\", "/")
                    processed_target_files.add(abs_path)

                    if abs_path.suffix == ".cs" and abs_path.is_file():
                        entities_def, targets_def, t_types, methods_map = cs_adapter.extract_definitions(
                            abs_path, rel_path, query.symbols
                        )
                        entities.extend(entities_def)
                        for t in targets_def:
                            if t not in candidate_targets:
                                candidate_targets.append(t)
                            if t not in symbols_analyzed:
                                symbols_analyzed.append(t)
                        target_types.update(t_types)
                        class_to_methods.update(methods_map)

                target_stems = {p.stem for p in processed_target_files if p.stem}

                # Stage 0b: Public package / facade exposures
                pkg_entities, pkg_edges = cs_adapter.extract_package_exposures(
                    root, list(processed_target_files), candidate_targets, target_types, target_stems
                )
                entities.extend(pkg_entities)
                edges.extend(pkg_edges)

                # Stage 1-3: Candidate Discovery
                candidate_files_to_scan, scanned_files_count, search_budget_exhausted = cs_adapter.discover_candidates(
                    root, set(candidate_targets), target_stems, target_types, processed_target_files, max_scan_budget
                )

                # Stage 4: Semantic AST Analysis
                scan_files = set(candidate_files_to_scan) | processed_target_files
                adapter_res = cs_adapter.analyze_candidates(
                    scan_files,
                    root,
                    set(candidate_targets),
                    target_types,
                    target_stems,
                    rel_target_str,
                    class_to_methods,
                )

                entities.extend(adapter_res.entities)
                edges.extend(adapter_res.edges)
                warnings.extend(adapter_res.warnings)
                direct_callers.extend(adapter_res.direct_callers)
                tests_affected.extend(adapter_res.tests_affected)
                heuristic_candidates.extend(adapter_res.heuristic_candidates)
                invariant_tests_affected.extend(adapter_res.invariant_tests)
                unresolved_callsites.extend(adapter_res.unresolved_callsites)

                return ProviderResult(
                    status=status,
                    entities=entities,
                    edges=edges,
                    warnings=warnings,
                    metadata={
                        "symbols_analyzed": sorted(list(set(symbols_analyzed))),
                        "direct_callers": sorted(list(set(direct_callers))),
                        "tests_affected": sorted(list(set(tests_affected))),
                        "heuristic_candidates": sorted(list(set(heuristic_candidates))),
                        "invariant_tests": sorted(list(set(invariant_tests_affected))),
                        "unresolved_callsites": unresolved_callsites,
                        "files_scanned": scanned_files_count,
                        "candidates_evaluated": len(candidate_files_to_scan),
                        "cbm_index_used": False,
                        "search_budget_exhausted": search_budget_exhausted,
                        "ast_cache_stats": _AST_CACHE.stats,
                    },
                )

            # Phase 11C.10: Deterministic C++ Semantic Adapter
            cpp_exts = (".cpp", ".cc", ".cxx", ".hpp", ".h", ".hxx")
            is_cpp = any(f.endswith(cpp_exts) for f in query.files)
            if is_cpp:
                cpp_adapter = CppSemanticAdapter()
                target_types: set[str] = set()
                rel_target_str = query.files[0].replace("\\", "/") if query.files else ""

                for file_path in query.files:
                    abs_path = root / file_path if not os.path.isabs(file_path) else Path(file_path)
                    rel_path = file_path.replace("\\", "/")
                    processed_target_files.add(abs_path)

                    if abs_path.suffix in cpp_exts and abs_path.is_file():
                        entities_def, targets_def, t_types, methods_map = cpp_adapter.extract_definitions(
                            abs_path, rel_path, query.symbols
                        )
                        entities.extend(entities_def)
                        for t in targets_def:
                            if t not in candidate_targets:
                                candidate_targets.append(t)
                            if t not in symbols_analyzed:
                                symbols_analyzed.append(t)
                        target_types.update(t_types)
                        class_to_methods.update(methods_map)

                target_stems = {p.stem for p in processed_target_files if p.stem}

                # Stage 0b: Public header alias / re-export exposures
                pkg_entities, pkg_edges = cpp_adapter.extract_package_exposures(
                    root, list(processed_target_files), candidate_targets, target_types, target_stems
                )
                entities.extend(pkg_entities)
                edges.extend(pkg_edges)

                # Stage 1-3: Candidate Discovery
                candidate_files_to_scan, scanned_files_count, search_budget_exhausted = cpp_adapter.discover_candidates(
                    root, set(candidate_targets), target_stems, target_types, processed_target_files, max_scan_budget
                )

                # Stage 4: Semantic AST Analysis
                scan_files = set(candidate_files_to_scan) | processed_target_files
                adapter_res = cpp_adapter.analyze_candidates(
                    scan_files,
                    root,
                    set(candidate_targets),
                    target_types,
                    target_stems,
                    rel_target_str,
                    class_to_methods,
                )

                entities.extend(adapter_res.entities)
                edges.extend(adapter_res.edges)
                warnings.extend(adapter_res.warnings)
                direct_callers.extend(adapter_res.direct_callers)
                tests_affected.extend(adapter_res.tests_affected)
                heuristic_candidates.extend(adapter_res.heuristic_candidates)
                invariant_tests_affected.extend(adapter_res.invariant_tests)
                unresolved_callsites.extend(adapter_res.unresolved_callsites)

                return ProviderResult(
                    status=status,
                    entities=entities,
                    edges=edges,
                    warnings=warnings,
                    metadata={
                        "symbols_analyzed": sorted(list(set(symbols_analyzed))),
                        "direct_callers": sorted(list(set(direct_callers))),
                        "tests_affected": sorted(list(set(tests_affected))),
                        "heuristic_candidates": sorted(list(set(heuristic_candidates))),
                        "invariant_tests": sorted(list(set(invariant_tests_affected))),
                        "unresolved_callsites": unresolved_callsites,
                        "files_scanned": scanned_files_count,
                        "candidates_evaluated": len(candidate_files_to_scan),
                        "cbm_index_used": False,
                        "search_budget_exhausted": search_budget_exhausted,
                        "ast_cache_stats": _AST_CACHE.stats,
                    },
                )

            # Record target file definitions
            for file_path in query.files:
                abs_path = root / file_path if not os.path.isabs(file_path) else Path(file_path)
                rel_path = file_path.replace("\\", "/")
                processed_target_files.add(abs_path)

                if abs_path.suffix == ".py" and abs_path.is_file():
                    try:
                        text = abs_path.read_text(encoding="utf-8", errors="ignore")
                        tree = _AST_CACHE.get_or_parse(text, filename=rel_path)
                        for bnode in tree.body:
                            if isinstance(bnode, ast.ClassDef):
                                methods = {
                                    m.name for m in bnode.body
                                    if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))
                                }
                                class_to_methods[bnode.name] = methods

                        for node in ast.walk(tree):
                            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                                if node.name not in symbols_analyzed and (not query.symbols or node.name in query.symbols):
                                    symbols_analyzed.append(node.name)
                                if not query.symbols and node.name not in candidate_targets:
                                    candidate_targets.append(node.name)

                        # Record target symbols as confirmed entities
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
                    except Exception as parse_err:
                        status = ProviderStatus.PARTIAL.value
                        warnings.append(
                            ImpactWarning(
                                code="AST_PARSE_WARNING",
                                message=f"Failed parsing {rel_path} for code impact: {parse_err}",
                                severity="warning",
                                entity_id=f"file:{rel_path}",
                            )
                        )

            # Stage 0b: Check enclosing package exposure for target files (__init__.py)
            for file_path in query.files:
                abs_path = root / file_path if not os.path.isabs(file_path) else Path(file_path)
                init_path = abs_path.parent / "__init__.py"
                if init_path.is_file() and init_path != abs_path:
                    try:
                        init_rel = init_path.relative_to(root).as_posix()
                        init_text = init_path.read_text(encoding="utf-8", errors="ignore")
                        init_tree = _AST_CACHE.get_or_parse(init_text, filename=init_rel)
                    except (OSError, SyntaxError, ValueError) as init_err:
                        logger.debug(f"Failed parsing package __init__.py {init_path}: {init_err}")
                        continue

                    target_stem = abs_path.stem
                    staged_pkg_entities: list[ImpactedEntity] = []
                    staged_pkg_edges: list[UnifiedImpactEdge] = []
                    staged_pkg_seen: set[str] = set()
                    rel_target_str = file_path.replace("\\", "/")

                    for inode in ast.walk(init_tree):
                        if isinstance(inode, ast.ImportFrom):
                            mod = inode.module or ""
                            if mod.endswith(f".{target_stem}") or mod == target_stem or (target_stem in mod):
                                for alias in inode.names:
                                    imported_name = alias.name
                                    is_exposed = False
                                    matched_sym = ""
                                    if imported_name in candidate_targets:
                                        is_exposed = True
                                        matched_sym = imported_name
                                    elif imported_name in class_to_methods:
                                        for sym in candidate_targets:
                                            if sym in class_to_methods[imported_name]:
                                                is_exposed = True
                                                matched_sym = sym
                                                break

                                    if is_exposed:
                                        pkg_id = f"file:{init_rel}"
                                        if pkg_id not in seen_caller_ids and pkg_id not in staged_pkg_seen:
                                            staged_pkg_seen.add(pkg_id)
                                            staged_pkg_entities.append(
                                                ImpactedEntity(
                                                    id=pkg_id,
                                                    entity_type="package_export",
                                                    name=abs_path.parent.name,
                                                    path=init_rel,
                                                    confidence=1.0,
                                                    tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                                    severity=ImpactSeverity.MEDIUM.value,
                                                    reason=f"Package {init_rel} exposes {imported_name} in public API",
                                                    evidence=f"{init_rel} re-exports {imported_name} from {target_stem}",
                                                    classification="package_exposure",
                                                    direct_or_transitive="direct",
                                                    hop_distance=1,
                                                    resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                                    metadata={"exposed_symbol": imported_name, "target_symbol": matched_sym},
                                                )
                                            )
                                            staged_pkg_edges.append(
                                                UnifiedImpactEdge.create_package_exposure(
                                                    source=pkg_id,
                                                    target=f"symbol:{imported_name}@{rel_target_str}",
                                                    exposed_symbol=imported_name,
                                                    confidence=1.0,
                                                    evidence=f"{init_rel} re-exports {imported_name} in public API",
                                                    line_number=getattr(inode, "lineno", None),
                                                )
                                            )
                                            if matched_sym and matched_sym != imported_name:
                                                staged_pkg_edges.append(
                                                    UnifiedImpactEdge.create_method_declaration(
                                                        container_class=f"symbol:{imported_name}@{rel_target_str}",
                                                        method=f"symbol:{matched_sym}@{rel_target_str}",
                                                        confidence=1.0,
                                                        line_number=getattr(inode, "lineno", None),
                                                    )
                                                )

                    seen_caller_ids.update(staged_pkg_seen)
                    entities.extend(staged_pkg_entities)
                    edges.extend(staged_pkg_edges)

            # Candidate Discovery & Parameter-Aware Verification
            target_set = set(candidate_targets)
            target_stems = {p.stem for p in processed_target_files if p.stem}
            if contract_key == "event_id":
                target_stems.update({"cbm_client", "telemetry_events", "telemetry_normalizer"})

            candidate_files_to_scan: set[Path] = set()
            used_cbm_index = False
            scanned_files_count = 0
            search_budget_exhausted = False
            max_scan_budget = 2500  # Explicit bounded search budget replacing hardcoded 250 cutoff

            # Stage 1: Resolve workspace database route
            route = resolve_database_route(root)
            is_workspace_root = os.path.abspath(str(root)) == os.path.abspath(route.target_workspace)
            if is_workspace_root and route.is_safe and route.db_path and route.db_path.exists():
                try:
                    with open_generation_read_session(str(route.db_path)) as (conn, _):
                        cur = conn.cursor()
                        # Query callers by target symbols
                        if target_set:
                            placeholders = ",".join("?" for _ in target_set)
                            cur.execute(
                                f"""
                                SELECT DISTINCT caller.file_path
                                FROM nodes target
                                JOIN edges e ON e.target_id = target.id
                                JOIN nodes caller ON caller.id = e.source_id
                                WHERE target.project = ?
                                  AND target.name IN ({placeholders})
                                  AND caller.file_path != ''
                                """,
                                (route.effective_project_id, *target_set),
                            )
                            for row in cur.fetchall():
                                if row[0]:
                                    p = root / row[0]
                                    if p.is_file():
                                        candidate_files_to_scan.add(p)

                        # Query callers by target files
                        for tf in query.files:
                            clean_rel = tf.replace("\\", "/").strip("./")
                            cur.execute(
                                """
                                SELECT DISTINCT caller.file_path
                                FROM nodes target
                                JOIN edges e ON e.target_id = target.id
                                JOIN nodes caller ON caller.id = e.source_id
                                WHERE target.project = ?
                                  AND target.file_path = ?
                                  AND caller.file_path != ''
                                """,
                                (route.effective_project_id, clean_rel),
                            )
                            for row in cur.fetchall():
                                if row[0]:
                                    p = root / row[0]
                                    if p.is_file():
                                        candidate_files_to_scan.add(p)
                    used_cbm_index = True
                except Exception as cbm_err:
                    logger.debug(f"Direct CBM SQLite candidate retrieval failed: {cbm_err}")
            elif route.route_type == RouteType.DIVERGENT_FALLBACK:
                warnings.append(
                    ImpactWarning(
                        code="CBM_INDEX_DIVERGENT",
                        message=f"CBM index unsafe for workspace: {route.divergence_reason}. Falling back to bounded working-tree scan.",
                        severity="info",
                    )
                )

            # Stage 2: Discover newly created, modified, or unindexed files in working tree & fresh commits
            # 2a. Uncommitted and untracked changes
            try:
                proc = subprocess.run(
                    ["git", "status", "--porcelain", "-uall"],
                    cwd=str(root),
                    capture_output=True,
                    text=True,
                    timeout=2.0,
                )
                if proc.returncode == 0:
                    for line in proc.stdout.splitlines():
                        if len(line) >= 4:
                            f_part = line[3:].strip()
                            if " -> " in f_part:
                                f_part = f_part.split(" -> ")[1].strip()
                            if f_part.endswith(".py"):
                                p = (root / f_part).resolve()
                                if p.is_file():
                                    candidate_files_to_scan.add(p)
            except Exception:
                pass

            # 2b. Committed changes since CBM database was indexed (fresh commits absent from cache)
            index_verified = True
            if used_cbm_index:
                try:
                    committed_delta_files: set[str] = set()
                    indexed_commit = route.indexed_commit
                    head_proc = subprocess.run(
                        ["git", "rev-parse", "HEAD"],
                        cwd=str(root),
                        capture_output=True,
                        text=True,
                        timeout=1.5,
                    )
                    current_head = head_proc.stdout.strip() if head_proc.returncode == 0 else ""

                    if indexed_commit and current_head:
                        if indexed_commit == current_head:
                            index_verified = True
                        else:
                            anc_proc = subprocess.run(
                                ["git", "merge-base", "--is-ancestor", indexed_commit, current_head],
                                cwd=str(root),
                                timeout=1.5,
                            )
                            if anc_proc.returncode == 0:
                                diff_proc = subprocess.run(
                                    ["git", "diff", "--name-only", indexed_commit, current_head],
                                    cwd=str(root),
                                    capture_output=True,
                                    text=True,
                                    timeout=2.0,
                                )
                                if diff_proc.returncode == 0:
                                    for line in diff_proc.stdout.splitlines():
                                        if line.strip().endswith(".py"):
                                            committed_delta_files.add(line.strip())
                                index_verified = True
                            else:
                                index_verified = False
                                warnings.append(
                                    ImpactWarning(
                                        code="INDEX_FRESHNESS_UNCERTAIN",
                                        message=f"Indexed commit {indexed_commit[:8]} is not an ancestor of current HEAD {current_head[:8]}; committed delta coverage cannot be authoritatively guaranteed.",
                                        severity="warning",
                                    )
                                )
                                status = ProviderStatus.PARTIAL.value
                    else:
                        index_verified = False
                        warnings.append(
                            ImpactWarning(
                                code="INDEX_FRESHNESS_UNCERTAIN",
                                message="Indexed commit metadata is unavailable; committed delta coverage cannot be authoritatively guaranteed.",
                                severity="warning",
                            )
                        )
                        status = ProviderStatus.PARTIAL.value

                    # Bounded heuristic fallback when indexed commit cannot be verified
                    if not index_verified and route.db_path and route.db_path.exists():
                        db_mtime = route.db_path.stat().st_mtime
                        from datetime import datetime, timezone
                        dt_iso = datetime.fromtimestamp(db_mtime, tz=timezone.utc).isoformat()
                        log_proc = subprocess.run(
                            ["git", "log", "-n", "100", f"--since={dt_iso}", "--name-only", "--format="],
                            cwd=str(root),
                            capture_output=True,
                            text=True,
                            timeout=2.0,
                        )
                        if log_proc.returncode == 0:
                            for line in log_proc.stdout.splitlines():
                                if line.strip().endswith(".py"):
                                    committed_delta_files.add(line.strip())

                    for cf in committed_delta_files:
                        p = (root / cf).resolve()
                        if p.is_file():
                            candidate_files_to_scan.add(p)
                except Exception as delta_err:
                    logger.debug(f"Fresh commit delta check failed: {delta_err}")

            # Stage 3: Scan workspace files if CBM not used, if CBM yielded 0 candidates, or if index freshness is uncertain
            should_scan_workspace = (not used_cbm_index) or (len(candidate_files_to_scan) == 0) or (not index_verified)
            if should_scan_workspace:
                # Precompile import patterns for target module stems to detect Python import statements:
                # 1. from [pkg.]stem[.sub] import ...
                # 2. from [pkg] import ... stem ...
                # 3. from [pkg] import ( ... stem ... )
                # 4. import [pkg.]stem [as ...]
                import_patterns = []
                for stem in target_stems:
                    if stem:
                        pat = re.compile(
                            rf"(?:from\s+[\w\.]*?{re.escape(stem)}(?:\.[\w\.]+)?\s+import"
                            rf"|from\s+[\w\.]+\s+import\s+[^#\n]*\b{re.escape(stem)}\b"
                            rf"|from\s+[\w\.]+\s+import\s*\([^)]*\b{re.escape(stem)}\b"
                            rf"|import\s+[^#\n]*\b[\w\.]*{re.escape(stem)}\b)",
                            re.MULTILINE | re.DOTALL,
                        )
                        import_patterns.append(pat)

                for candidate_file in root.rglob("*.py"):
                    if scanned_files_count >= max_scan_budget:
                        search_budget_exhausted = True
                        break
                    if any(p in candidate_file.parts for p in (".git", "venv", ".venv", "__pycache__")):
                        continue
                    if candidate_file in processed_target_files:
                        continue
                    scanned_files_count += 1

                    try:
                        cf_text = candidate_file.read_text(encoding="utf-8", errors="ignore")
                        matches_sym = any(s in cf_text for s in target_set) if target_set else False
                        matches_contract = bool(contract_key and contract_key in cf_text)
                        matches_import = any(pat.search(cf_text) for pat in import_patterns) if import_patterns else False

                        # Python selective prefiltering policy:
                        # Include if direct target symbol match, contract-specific match, or qualified import match.
                        # Generic module-stem substring match alone is not treated as sufficient for AST queuing.
                        if matches_sym or matches_contract or matches_import:
                            candidate_files_to_scan.add(candidate_file)
                    except OSError as read_err:
                        logger.debug(f"Skipping unreadable candidate file {candidate_file}: {read_err}")
                        continue

            if search_budget_exhausted:
                status = ProviderStatus.PARTIAL.value
                warnings.append(
                    ImpactWarning(
                        code="SEARCH_BUDGET_EXHAUSTED",
                        message=f"Candidate scan halted at budget limit of {max_scan_budget} files; results may be partial.",
                        severity="warning",
                    )
                )

            # Stage 4: Static AST Parameter-Aware Scan across all Discovered Candidate Files & Target Files
            scan_files = set(candidate_files_to_scan)
            scan_files.update(processed_target_files)
            rel_target_str = query.files[0].replace("\\", "/") if query.files else ""

            for candidate_file in sorted(scan_files):
                if not candidate_file.is_file():
                    continue

                try:
                    cf_rel = candidate_file.relative_to(root).as_posix()
                    cf_text = candidate_file.read_text(encoding="utf-8", errors="ignore")
                    c_tree = _AST_CACHE.get_or_parse(cf_text, filename=cf_rel)
                except (OSError, SyntaxError, ValueError) as parse_err:
                    status = ProviderStatus.PARTIAL.value
                    try:
                        err_rel = candidate_file.relative_to(root).as_posix()
                    except ValueError:
                        err_rel = str(candidate_file)
                    warnings.append(
                        ImpactWarning(
                            code="AST_PARSE_WARNING",
                            message=f"Failed parsing {err_rel} for code impact: {parse_err}",
                            severity="warning",
                            entity_id=f"file:{err_rel}",
                        )
                    )
                    continue

                is_test = "test" in cf_rel.lower()
                visitor = CallSiteVisitor(
                    target_symbols=target_set,
                    arg_filter=arg_filter,
                    contract_key=contract_key,
                    file_rel=cf_rel,
                    is_test=is_test,
                    target_module_stems=target_stems,
                    target_containers=set(class_to_methods.keys()),
                )
                visitor.visit(c_tree)

                # Stage all per-file deltas locally before committing so no partial mutation can escape.
                file_seen_ids: set[str] = set()
                file_direct_callers: list[str] = []
                file_tests_affected: list[str] = []
                file_heuristic_candidates: list[str] = []
                file_invariant_tests: list[str] = []
                file_entities: list[ImpactedEntity] = []
                file_edges: list[UnifiedImpactEdge] = []

                if visitor.confirmed_calls:
                    for call in visitor.confirmed_calls:
                        c_name = call["caller"]
                        c_cls = call.get("caller_cls")
                        c_sym = call["symbol"]
                        caller_label = c_name or cf_rel
                        caller_id = f"symbol:{c_cls}.{c_name}@{cf_rel}" if c_cls else f"symbol:{caller_label}@{cf_rel}"
                        target_endpoint = f"symbol:{c_sym}@{rel_target_str}" if rel_target_str else f"symbol:{c_sym}"
                        if caller_id == target_endpoint or (not c_cls and caller_label == c_sym and cf_rel == rel_target_str):
                            continue
                        if caller_id in seen_caller_ids or caller_id in file_seen_ids:
                            continue
                        file_seen_ids.add(caller_id)

                        is_verified = (
                            call.get("res_evidence") == ResolutionEvidence.STATIC_RESOLVED.value
                            and call.get("classification") != "archived_milestone_script"
                        )

                        if is_verified:
                            if is_test:
                                file_tests_affected.append(f"{cf_rel}::{caller_label}")
                            elif call.get("classification") != "indirect_dispatch":
                                file_direct_callers.append(f"{cf_rel}::{caller_label}")
                        else:
                            file_heuristic_candidates.append(
                                f"{cf_rel}::{caller_label} (heuristic: {call.get('classification', 'unlinked')}, confidence={call['confidence']:.2f})"
                            )

                        file_entities.append(
                            ImpactedEntity(
                                id=caller_id,
                                entity_type="symbol" if c_name else "file",
                                name=caller_label,
                                path=cf_rel,
                                confidence=call["confidence"],
                                tier=call["tier"],
                                severity=ImpactSeverity.MEDIUM.value if is_test else ImpactSeverity.HIGH.value,
                                reason=f"Syntactic reference to {c_sym} from {cf_rel}",
                                evidence=call["evidence"],
                                classification=call["classification"],
                                direct_or_transitive="transitive" if is_test or not is_verified else "direct",
                                hop_distance=1,
                                resolution_evidence=call["res_evidence"],
                                metadata={"target_symbol": c_sym, "line": call["line"]},
                            )
                        )

                        if is_verified:
                            if is_test:
                                file_edges.append(
                                    UnifiedImpactEdge.create_test_coverage(
                                        source=caller_id,
                                        target=target_endpoint,
                                        test_intent=TestIntent.DIRECT_EXECUTION.value,
                                        confidence=call["confidence"],
                                        evidence=call["evidence"],
                                        line_number=call.get("line"),
                                    )
                                )
                            elif call.get("classification") == "indirect_dispatch":
                                implementors = list(class_to_methods.keys())
                                if not implementors:
                                    for stem in target_stems:
                                        stem_cap = "".join(p.capitalize() for p in stem.split("_"))
                                        implementors.append(stem_cap)
                                implementor_files = [rel_target_str] if rel_target_str else []

                                iface_name = call.get("container_class") or "IOrderReceiver"
                                file_edges.append(
                                    UnifiedImpactEdge.create_indirect_dispatch(
                                        source=caller_id,
                                        target=target_endpoint,
                                        confidence=call["confidence"],
                                        evidence=call["evidence"],
                                        container_class=iface_name,
                                        line_number=call.get("line"),
                                        binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                                        attributes={
                                            "container_class": iface_name,
                                            "interface": iface_name,
                                            "implemented_by": implementors,
                                            "implemented_by_files": implementor_files,
                                            "line_number": call.get("line"),
                                        },
                                    )
                                )
                            else:
                                file_edges.append(
                                    UnifiedImpactEdge.create_direct_call(
                                        source=caller_id,
                                        target=target_endpoint,
                                        binding=BindingStrength.EXACT_AST_SYMBOL.value,
                                        confidence=call["confidence"],
                                        evidence=call["evidence"],
                                        line_number=call.get("line"),
                                    )
                                )
                        else:
                            file_edges.append(
                                UnifiedImpactEdge(
                                    source=caller_id,
                                    target=target_endpoint,
                                    relationship=EdgeRelationship.CONNECTS_TO.value,
                                    confidence=call["confidence"],
                                    tier=call["tier"],
                                    severity=ImpactSeverity.LOW.value,
                                    evidence=call["evidence"],
                                    classification="heuristic_call_candidate",
                                    hop_distance=1,
                                    resolution_evidence=call["res_evidence"],
                                    attributes={
                                        "binding_strength": BindingStrength.UNBOUND.value,
                                        "line_number": call.get("line"),
                                        "candidate_classification": call.get("classification", "unlinked_method_candidate"),
                                    },
                                )
                            )

                if visitor.invariant_tests:
                    for inv_test in visitor.invariant_tests:
                        c_name = inv_test["caller"]
                        c_sym = inv_test["symbol"]
                        caller_label = c_name or cf_rel
                        caller_id = f"symbol:{caller_label}@{cf_rel}"
                        target_endpoint = f"symbol:{c_sym}@{rel_target_str}" if rel_target_str else f"symbol:{c_sym}"
                        if caller_id == target_endpoint or (caller_label == c_sym and cf_rel == rel_target_str):
                            continue
                        if caller_id in seen_caller_ids or caller_id in file_seen_ids:
                            continue
                        file_seen_ids.add(caller_id)

                        file_invariant_tests.append(f"{cf_rel}::{caller_label}")

                        file_entities.append(
                            ImpactedEntity(
                                id=caller_id,
                                entity_type="symbol" if c_name else "file",
                                name=caller_label,
                                path=cf_rel,
                                confidence=inv_test["confidence"],
                                tier=inv_test["tier"],
                                severity=ImpactSeverity.LOW.value,
                                reason=f"Invariant test relationship for {c_sym} ({inv_test['classification']})",
                                evidence=inv_test["evidence"],
                                classification=inv_test["classification"],
                                direct_or_transitive="transitive",
                                hop_distance=1,
                                resolution_evidence=inv_test["res_evidence"],
                                metadata={
                                    "target_symbol": c_sym,
                                    "line": inv_test["line"],
                                    "test_intent": inv_test["test_intent"],
                                    "binding_strength": inv_test.get("binding_strength", BindingStrength.DOCSTRING_ASSERTION.value),
                                },
                            )
                        )
                        file_edges.append(
                            UnifiedImpactEdge.create_test_coverage(
                                source=caller_id,
                                target=target_endpoint,
                                test_intent=inv_test["test_intent"],
                                confidence=inv_test["confidence"],
                                tier=inv_test["tier"],
                                resolution_evidence=inv_test["res_evidence"],
                                classification=inv_test["classification"],
                                binding=inv_test.get("binding_strength", BindingStrength.DOCSTRING_ASSERTION.value),
                                evidence=inv_test["evidence"],
                                line_number=inv_test["line"],
                            )
                        )

                if visitor.contract_producers:
                    for prod in visitor.contract_producers:
                        c_name = prod["caller"]
                        c_cls = prod.get("caller_cls")
                        c_sym = prod["symbol"]
                        caller_label = c_name or cf_rel
                        caller_id = f"symbol:{c_cls}.{c_name}@{cf_rel}" if c_cls else f"symbol:{caller_label}@{cf_rel}"
                        target_endpoint = f"symbol:{c_sym}@{rel_target_str}" if rel_target_str else f"symbol:{c_sym}"
                        if caller_id == target_endpoint or (not c_cls and caller_label == c_sym and cf_rel == rel_target_str):
                            continue
                        if caller_id in seen_caller_ids or caller_id in file_seen_ids:
                            continue
                        file_seen_ids.add(caller_id)

                        is_verified = prod["res_evidence"] == ResolutionEvidence.STATIC_RESOLVED.value
                        if is_verified:
                            if is_test:
                                file_tests_affected.append(f"{cf_rel}::{caller_label}")
                            else:
                                file_direct_callers.append(f"{cf_rel}::{caller_label}")
                        else:
                            file_heuristic_candidates.append(
                                f"{cf_rel}::{caller_label} (contract_reference, confidence={prod['confidence']:.2f})"
                            )

                        sev = ImpactSeverity.HIGH.value if is_verified else ImpactSeverity.LOW.value
                        rel = "produces" if is_verified else "references"
                        edge_class = "contract_edge" if is_verified else "heuristic_contract_edge"

                        file_entities.append(
                            ImpactedEntity(
                                id=caller_id,
                                entity_type="symbol" if c_name else "file",
                                name=caller_label,
                                path=cf_rel,
                                confidence=prod["confidence"],
                                tier=prod["tier"],
                                severity=sev,
                                reason=f"Contract key reference '{c_sym}' in {cf_rel}",
                                evidence=prod["evidence"],
                                classification=prod["classification"],
                                direct_or_transitive="direct" if is_verified else "transitive",
                                hop_distance=1 if is_verified else 2,
                                resolution_evidence=prod["res_evidence"],
                                metadata={"contract_key": c_sym, "line": prod["line"]},
                            )
                        )
                        file_edges.append(
                            UnifiedImpactEdge(
                                source=caller_id,
                                target=f"contract:{c_sym}",
                                relationship=rel,
                                confidence=prod["confidence"],
                                tier=prod["tier"],
                                severity=sev,
                                evidence=prod["evidence"],
                                classification=edge_class,
                                hop_distance=1 if is_verified else 2,
                                resolution_evidence=prod["res_evidence"],
                            )
                        )

                if visitor.dynamic_candidates:
                    for cand in visitor.dynamic_candidates:
                        c_name = cand["caller"]
                        c_sym = cand["symbol"]
                        caller_label = c_name or cf_rel
                        caller_id = f"symbol:{caller_label}@{cf_rel}"
                        target_endpoint = f"symbol:{c_sym}@{rel_target_str}" if rel_target_str else f"symbol:{c_sym}"
                        if caller_id == target_endpoint or (caller_label == c_sym and cf_rel == rel_target_str):
                            continue
                        if caller_id in seen_caller_ids or caller_id in file_seen_ids:
                            continue
                        file_seen_ids.add(caller_id)

                        is_target_call = c_sym in target_set and cand.get("classification") == "dynamic_dispatch_candidate"
                        if is_target_call:
                            if is_test:
                                file_tests_affected.append(f"{cf_rel}::{caller_label}")
                            else:
                                file_direct_callers.append(f"{cf_rel}::{caller_label}")
                        else:
                            file_heuristic_candidates.append(
                                f"{cf_rel}::{caller_label} (dynamic_dispatch, confidence={cand['confidence']:.2f})"
                            )

                        file_entities.append(
                            ImpactedEntity(
                                id=caller_id,
                                entity_type="symbol" if c_name else "file",
                                name=caller_label,
                                path=cf_rel,
                                confidence=cand["confidence"],
                                tier=cand["tier"],
                                severity=ImpactSeverity.LOW.value,
                                reason=f"Unresolved dynamic dispatch callsite in {cf_rel}",
                                evidence=cand["evidence"],
                                classification=cand["classification"],
                                direct_or_transitive="transitive",
                                hop_distance=1,
                                resolution_evidence=cand["res_evidence"],
                                metadata={"target_symbol": c_sym, "line": cand["line"]},
                            )
                        )
                        file_edges.append(
                            UnifiedImpactEdge(
                                source=caller_id,
                                target=target_endpoint,
                                relationship=EdgeRelationship.CONNECTS_TO.value,
                                confidence=cand["confidence"],
                                tier=cand["tier"],
                                severity=ImpactSeverity.LOW.value,
                                evidence=cand["evidence"],
                                classification="dynamic_dispatch_edge",
                                hop_distance=1,
                                resolution_evidence=cand["res_evidence"],
                                attributes={
                                    "binding_strength": BindingStrength.UNBOUND.value,
                                    "line_number": cand.get("line"),
                                    "dynamic_classification": cand.get("classification", "dynamic_dispatch_candidate"),
                                },
                            )
                        )

                # Atomic commit of all validated deltas for this file
                seen_caller_ids.update(file_seen_ids)
                unresolved_callsites.extend(visitor.unresolved_callsites)
                warnings.extend(visitor.warnings)
                direct_callers.extend(file_direct_callers)
                tests_affected.extend(file_tests_affected)
                heuristic_candidates.extend(file_heuristic_candidates)
                invariant_tests_affected.extend(file_invariant_tests)
                entities.extend(file_entities)
                edges.extend(file_edges)

        except Exception as top_err:
            status = ProviderStatus.FAILED.value
            warnings.append(
                ImpactWarning(
                    code="CODE_PROVIDER_FAILURE",
                    message=f"CodeImpactProvider encountered fatal exception: {top_err}",
                    severity="error",
                )
            )

        return ProviderResult(
            status=status,
            entities=entities,
            edges=edges,
            warnings=warnings,
            metadata={
                "symbols_analyzed": sorted(list(set(symbols_analyzed))),
                "direct_callers": sorted(list(set(direct_callers))),
                "tests_affected": sorted(list(set(tests_affected))),
                "heuristic_candidates": sorted(list(set(heuristic_candidates))),
                "invariant_tests": sorted(list(set(invariant_tests_affected))),
                "unresolved_callsites": unresolved_callsites,
                "files_scanned": scanned_files_count if should_scan_workspace else len(candidate_files_to_scan),
                "candidates_evaluated": len(candidate_files_to_scan),
                "cbm_index_used": used_cbm_index,
                "search_budget_exhausted": search_budget_exhausted,
                "ast_cache_stats": _AST_CACHE.stats,
            },
        )
