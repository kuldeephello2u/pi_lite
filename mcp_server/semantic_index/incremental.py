"""incremental.py: Correctness-first incremental semantic indexing & cold graph parity (Phase 12B.2).

Guarantees:
1. Reuse is permitted ONLY when file content, transitive semantic dependencies, overlays,
   generated inputs, and configuration fingerprints are demonstrably compatible.
2. Any ambiguity, missing base generation, unknown state, or integrity failure fails closed
   and falls back to a full cold generation rebuild.
3. Production impact-query routing in `UnifiedImpactEngine` remains untouched and disabled.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
import ast
from dataclasses import dataclass, field
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import time
from typing import Any, Callable, Mapping, Optional, Sequence

from ..impact.models import (
    ConfidenceTier,
    EdgeRelationship,
    ImpactSeverity,
    ResolutionEvidence,
    UnifiedImpactEdge,
)
from .dependencies import (
    SemanticDependencyKind,
    SourceDiffReport,
    compute_effective_file_hashes,
    compute_source_diff,
)
from .errors import (
    FingerprintUnavailableError,
    GenerationConflictError,
    GenerationIntegrityError,
    GenerationNotFoundError,
    SemanticIndexError,
    SnapshotStaleError,
    UnsupportedLanguageError,
)
from .fingerprint import (
    ConfigFingerprint,
    SourceSnapshot,
    canonical_workspace_id,
    capture_config_fingerprint,
    capture_source_snapshot,
    compute_generation_id,
)
from .invalidation import (
    ReverseDependencyClosurePlan,
    compute_reverse_invalidation_closure,
)
from .store import (
    IndexedDependencyRecord,
    IndexedFileRecord,
    IndexedSymbolRecord,
    SemanticIndexStore,
)

logger = logging.getLogger("pi_lite.semantic_index.incremental")


# ---------------------------------------------------------------------------
# Extractor & Build Result Contracts
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ExtractedFileArtifacts:
    """Complete semantic artifacts extracted for a single source or generated file."""

    file_record: IndexedFileRecord
    symbols: tuple[IndexedSymbolRecord, ...] = ()
    edges: tuple[UnifiedImpactEdge, ...] = ()
    dependencies: tuple[IndexedDependencyRecord, ...] = ()


@dataclass(frozen=True)
class IncrementalBuildResult:
    """Telemetry and outcome summary of an incremental or cold full build."""

    generation_id: str
    base_generation_id: Optional[str]
    mode: str  # "full" | "incremental" | "reused_active" | "fallback_full"
    reason: str
    files_total: int
    files_reused: int
    files_rebuilt: int
    dirty_files: tuple[str, ...]
    transitively_invalidated_files: tuple[str, ...]
    symbols_reused: int
    symbols_rebuilt: int
    edges_reused: int
    edges_rebuilt: int
    dependencies_reused: int
    dependencies_rebuilt: int
    total_ms: float
    publish_ms: float
    db_footprint_bytes: int


@dataclass(frozen=True)
class GraphParityReport:
    """Exact comparison result between two generation snapshots (e.g. incremental vs cold full)."""

    is_equivalent: bool
    gen_a_id: str
    gen_b_id: str
    file_diffs: tuple[str, ...] = ()
    symbol_diffs: tuple[str, ...] = ()
    edge_diffs: tuple[str, ...] = ()
    dependency_diffs: tuple[str, ...] = ()

    @property
    def all_diffs(self) -> tuple[str, ...]:
        return self.file_diffs + self.symbol_diffs + self.edge_diffs + self.dependency_diffs


class SemanticWorkspaceExtractor(ABC):
    """Pluggable workspace file discovery & single-file semantic extractor (Phase 12B.2)."""

    @abstractmethod
    def discover_workspace_files(
        self,
        workspace_root: Path,
        *,
        overlay_buffers: Optional[Mapping[str, str | bytes]] = None,
        generated_paths: Sequence[str] = (),
    ) -> list[str]:
        """Return deterministically sorted workspace-relative paths to index."""

    @abstractmethod
    def extract_file(
        self,
        workspace_root: Path,
        rel_path: str,
        *,
        all_files: Sequence[str],
        overlay_buffers: Optional[Mapping[str, str | bytes]] = None,
        config: Optional[ConfigFingerprint] = None,
        generated_paths: Sequence[str] = (),
    ) -> ExtractedFileArtifacts:
        """Extract symbols, edges, and semantic dependencies for `rel_path`."""


# ---------------------------------------------------------------------------
# Isolated Multi-Language AST / Parser Extractor for Phase 12B.2 Verification
# ---------------------------------------------------------------------------

SUPPORTED_EXTRACTOR_LANGUAGES: frozenset[str] = frozenset({
    "python",
    "javascript",
    "typescript",
    "cpp",
    "rust",
    "php",
    "kotlin",
    "dart",
})

_SUPPORTED_EXTS: dict[str, str] = {
    ".py": "python",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".tsx": "typescript",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
    ".h": "cpp",
    ".hpp": "cpp",
    ".rs": "rust",
    ".php": "php",
    ".kt": "kotlin",
    ".kts": "kotlin",
    ".dart": "dart",
}

UNSUPPORTED_KNOWN_EXTENSIONS: dict[str, str] = {
    ".java": "java",
    ".go": "go",
    ".cs": "csharp",
    ".rb": "ruby",
    ".scala": "scala",
    ".swift": "swift",
}


def _read_effective_text(
    root: Path,
    rel_path: str,
    overlay_buffers: Optional[Mapping[str, str | bytes]] = None,
) -> tuple[str, str]:
    norm = Path(rel_path).as_posix().lstrip("./")
    if overlay_buffers:
        for k, v in overlay_buffers.items():
            if Path(k).as_posix().lstrip("./") == norm:
                raw = v.encode("utf-8") if isinstance(v, str) else v
                return raw.decode("utf-8", errors="replace"), hashlib.sha256(raw).hexdigest()
    raw = (root / norm).read_bytes()
    return raw.decode("utf-8", errors="replace"), hashlib.sha256(raw).hexdigest()


class PolyglotSemanticWorkspaceExtractor(SemanticWorkspaceExtractor):
    """Isolated deterministic multi-language extractor for Phase 12B.2 verification.

    Explicitly supports 8 languages (`SUPPORTED_EXTRACTOR_LANGUAGES`) and fails closed with
    `UnsupportedLanguageError` on unsupported languages (11-language production adapter
    shadow parity is reserved for Phase 12B.3).
    """

    EXTRACTOR_IDENTITY = "NON_PRODUCTION_REDUCED_EXTRACTOR:polyglot_8lang"
    EXCLUDED_DIRS = {".git", ".pi_lite", "__pycache__", "node_modules", ".venv", "venv", "target", "dist", "build"}

    def discover_workspace_files(
        self,
        workspace_root: Path,
        *,
        overlay_buffers: Optional[Mapping[str, str | bytes]] = None,
        generated_paths: Sequence[str] = (),
    ) -> list[str]:
        root = Path(workspace_root).resolve()
        found: set[str] = set()
        for p in root.rglob("*"):
            rel_parts = p.relative_to(root).parts
            if any(part in self.EXCLUDED_DIRS for part in rel_parts):
                continue
            if p.is_file():
                if p.suffix in UNSUPPORTED_KNOWN_EXTENSIONS:
                    raise UnsupportedLanguageError(
                        f"Unsupported language {UNSUPPORTED_KNOWN_EXTENSIONS[p.suffix]!r} for file {p.relative_to(root).as_posix()} in reduced 12B.2 extractor"
                    )
                if p.suffix in _SUPPORTED_EXTS:
                    found.add(p.relative_to(root).as_posix())
        for gp in generated_paths:
            norm = Path(gp).as_posix().lstrip("./")
            suf = Path(norm).suffix
            if (root / norm).is_file():
                if suf in UNSUPPORTED_KNOWN_EXTENSIONS:
                    raise UnsupportedLanguageError(f"Unsupported generated language {UNSUPPORTED_KNOWN_EXTENSIONS[suf]!r}: {norm}")
                if suf in _SUPPORTED_EXTS:
                    found.add(norm)
        for ov in (overlay_buffers or {}).keys():
            norm = Path(ov).as_posix().lstrip("./")
            suf = Path(norm).suffix
            if suf in UNSUPPORTED_KNOWN_EXTENSIONS:
                raise UnsupportedLanguageError(f"Unsupported overlay language {UNSUPPORTED_KNOWN_EXTENSIONS[suf]!r}: {norm}")
            if suf in _SUPPORTED_EXTS:
                found.add(norm)
        return sorted(found)

    def extract_file(
        self,
        workspace_root: Path,
        rel_path: str,
        *,
        all_files: Sequence[str],
        overlay_buffers: Optional[Mapping[str, str | bytes]] = None,
        config: Optional[ConfigFingerprint] = None,
        generated_paths: Sequence[str] = (),
    ) -> ExtractedFileArtifacts:
        root = Path(workspace_root).resolve()
        norm = Path(rel_path).as_posix().lstrip("./")
        suffix = Path(norm).suffix
        if suffix not in _SUPPORTED_EXTS:
            lang_hint = UNSUPPORTED_KNOWN_EXTENSIONS.get(suffix, suffix or "unknown")
            raise UnsupportedLanguageError(
                f"Cannot extract unsupported language {lang_hint!r} for {norm}; failing closed"
            )
        lang = _SUPPORTED_EXTS[suffix]
        if lang not in SUPPORTED_EXTRACTOR_LANGUAGES:
            raise UnsupportedLanguageError(f"Language {lang!r} not in SUPPORTED_EXTRACTOR_LANGUAGES")
        is_test = "test" in norm.lower() or "spec" in norm.lower()
        text, sha = _read_effective_text(root, norm, overlay_buffers)
        file_set = set(all_files)
        gen_set = {Path(g).as_posix().lstrip("./") for g in generated_paths}

        file_rec = IndexedFileRecord(
            rel_path=norm,
            content_sha256=sha,
            language=lang,
            is_test=is_test,
            parse_status="OK",
        )
        symbols: list[IndexedSymbolRecord] = []
        edges: list[UnifiedImpactEdge] = []
        deps: list[IndexedDependencyRecord] = []

        if norm in gen_set:
            deps.append(
                IndexedDependencyRecord(
                    dependent_path=norm,
                    dependency_target=f"generated:{norm}",
                    dependency_kind=SemanticDependencyKind.GENERATED_SOURCE_DEPENDENCY.value,
                )
            )

        if lang == "python":
            self._extract_python(root, norm, text, file_set, overlay_buffers, symbols, edges, deps)
        elif lang in ("javascript", "typescript"):
            self._extract_js_ts(root, norm, text, file_set, overlay_buffers, symbols, edges, deps)
        elif lang == "cpp":
            self._extract_cpp(root, norm, text, file_set, overlay_buffers, config, symbols, edges, deps)
        elif lang == "rust":
            self._extract_rust(root, norm, text, file_set, overlay_buffers, config, symbols, edges, deps)
        elif lang == "php":
            self._extract_php(root, norm, text, file_set, overlay_buffers, symbols, edges, deps)
        elif lang == "kotlin":
            self._extract_kotlin(root, norm, text, file_set, overlay_buffers, symbols, edges, deps)
        elif lang == "dart":
            self._extract_dart(root, norm, text, file_set, overlay_buffers, symbols, edges, deps)

        # Deduplicate deterministically preserving sort order
        uniq_syms = {s.symbol_uid: s for s in symbols}
        uniq_deps = {(d.dependent_path, d.dependency_target, d.dependency_kind): d for d in deps}

        return ExtractedFileArtifacts(
            file_record=file_rec,
            symbols=tuple(sorted(uniq_syms.values(), key=lambda x: (x.line_start, x.symbol_uid))),
            edges=tuple(edges),
            dependencies=tuple(sorted(uniq_deps.values(), key=lambda x: (x.dependency_target, x.dependency_kind))),
        )

    # ---- Per-Language Extractors ----

    def _resolve_relative_candidates(self, cur_file: str, raw_spec: str, file_set: set[str], exts: tuple[str, ...]) -> Optional[str]:
        spec = raw_spec.strip().lstrip("./") if not raw_spec.startswith(".") else raw_spec
        if raw_spec.startswith("."):
            base = (Path(cur_file).parent / raw_spec).as_posix()
            norm = Path(base).as_posix()
            # Collapse .. segments cleanly via PurePosixPath
            parts: list[str] = []
            for p in Path(norm).parts:
                if p == "..":
                    if parts:
                        parts.pop()
                elif p != ".":
                    parts.append(p)
            candidate_base = "/".join(parts)
        else:
            if spec.endswith(exts) or "/" in spec:
                candidate_base = spec.lstrip("./")
            else:
                candidate_base = spec.replace(".", "/")

        for cand in (
            candidate_base,
            *(f"{candidate_base}{ext}" for ext in exts),
            *(f"{candidate_base}/index{ext}" for ext in exts),
            *(f"{candidate_base}/__init__{ext}" for ext in exts),
        ):
            if cand in file_set:
                return cand
        # Also suffix match for package-relative / include-relative paths (e.g. include/macros.hpp)
        for f in sorted(file_set):
            if f == candidate_base or f.endswith(f"/{candidate_base}"):
                return f
            for ext in exts:
                if f.endswith(f"/{candidate_base}{ext}") or f == f"{candidate_base}{ext}":
                    return f
        return None

    def _extract_python(
        self,
        root: Path,
        rel: str,
        text: str,
        file_set: set[str],
        overlays: Optional[Mapping[str, str | bytes]],
        symbols: list[IndexedSymbolRecord],
        edges: list[UnifiedImpactEdge],
        deps: list[IndexedDependencyRecord],
    ) -> None:
        try:
            tree = ast.parse(text, filename=rel)
        except SyntaxError:
            return

        imported_symbols: dict[str, str] = {}  # local_name -> target_uid
        base_classes: dict[str, list[str]] = {}

        # Walk top-level imports & class/def declarations
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                mod_name = node.module or ""
                if node.level > 0:
                    parent = Path(rel).parent
                    for _ in range(node.level - 1):
                        parent = parent.parent
                    prefix = parent.as_posix()
                    raw_mod = f"{prefix}/{mod_name.replace('.', '/')}" if mod_name else prefix
                    target_file = self._resolve_relative_candidates(rel, f"./{Path(raw_mod).as_posix()}" if not mod_name else raw_mod, file_set, (".py",))
                    if target_file is None:
                        # Direct relative resolution from node.level
                        cand_dir = Path(rel).parent
                        for _ in range(node.level - 1):
                            cand_dir = cand_dir.parent
                        stem = mod_name.replace(".", "/") if mod_name else "__init__"
                        for c in (f"{cand_dir.as_posix()}/{stem}.py", f"{cand_dir.as_posix()}/{stem}/__init__.py", f"{stem}.py"):
                            c_clean = c.lstrip("./")
                            if c_clean in file_set:
                                target_file = c_clean
                                break
                else:
                    target_file = self._resolve_relative_candidates(rel, mod_name, file_set, (".py",))
                if target_file:
                    deps.append(
                        IndexedDependencyRecord(
                            dependent_path=rel,
                            dependency_target=target_file,
                            dependency_kind=SemanticDependencyKind.MODULE_IMPORT.value,
                        )
                    )
                    # Verify which imported names still exist in target_file
                    t_text, _ = _read_effective_text(root, target_file, overlays)
                    t_defs = self._python_top_defs(t_text)
                    for alias in node.names:
                        local_n = alias.asname or alias.name
                        if alias.name in t_defs:
                            imported_symbols[local_n] = f"symbol:{alias.name}@{target_file}"
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    target_file = self._resolve_relative_candidates(rel, alias.name, file_set, (".py",))
                    if target_file:
                        deps.append(
                            IndexedDependencyRecord(
                                dependent_path=rel,
                                dependency_target=target_file,
                                dependency_kind=SemanticDependencyKind.MODULE_IMPORT.value,
                            )
                        )

        defined_names: set[str] = set()
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                uid = f"symbol:{node.name}@{rel}"
                defined_names.add(node.name)
                symbols.append(IndexedSymbolRecord(uid, rel, node.name, "function", line_start=node.lineno, is_exported=not node.name.startswith("_")))
            elif isinstance(node, ast.ClassDef):
                cls_uid = f"symbol:{node.name}@{rel}"
                defined_names.add(node.name)
                symbols.append(IndexedSymbolRecord(cls_uid, rel, node.name, "class", line_start=node.lineno, is_exported=True))
                for b in node.bases:
                    if isinstance(b, ast.Name) and b.id in imported_symbols:
                        tgt_uid = imported_symbols[b.id]
                        tgt_file = tgt_uid.split("@", 1)[-1]
                        deps.append(
                            IndexedDependencyRecord(
                                dependent_path=rel,
                                dependency_target=tgt_file,
                                dependency_kind=SemanticDependencyKind.TYPE_INHERITANCE.value,
                            )
                        )
                        edges.append(
                            UnifiedImpactEdge(
                                source=cls_uid,
                                target=tgt_uid,
                                relationship=EdgeRelationship.IMPLEMENTS.value,
                                confidence=1.0,
                                tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                severity=ImpactSeverity.HIGH.value,
                                evidence=f"Python class {node.name} inherits {b.id}",
                                classification="type_inheritance",
                                resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                attributes={"owner_file": rel, "line_number": node.lineno},
                            )
                        )
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        m_uid = f"symbol:{node.name}::{item.name}@{rel}"
                        symbols.append(IndexedSymbolRecord(m_uid, rel, item.name, "method", container=node.name, line_start=item.lineno, is_exported=True))

        # Walk function bodies for calls & ambiguous dynamic calls
        class _BodyVisitor(ast.NodeVisitor):
            def __init__(self) -> None:
                self.current_scope = f"file:{rel}"

            def visit_FunctionDef(self, fn: ast.FunctionDef) -> None:
                prev = self.current_scope
                self.current_scope = f"symbol:{fn.name}@{rel}"
                self.generic_visit(fn)
                self.current_scope = prev

            def visit_Call(self, call: ast.Call) -> None:
                if isinstance(call.func, ast.Name):
                    cname = call.func.id
                    if cname in ("eval", "exec", "__import__", "getattr"):
                        deps.append(
                            IndexedDependencyRecord(
                                dependent_path=rel,
                                dependency_target="*",
                                dependency_kind=SemanticDependencyKind.DYNAMIC_AMBIGUOUS_BOUNDARY.value,
                                is_conservative=True,
                                metadata={"dynamic_primitive": cname, "line": call.lineno},
                            )
                        )
                        edges.append(
                            UnifiedImpactEdge(
                                source=self.current_scope,
                                target=f"file:{rel}",
                                relationship=EdgeRelationship.CONNECTS_TO.value,
                                confidence=0.45,
                                tier=ConfidenceTier.INFERRED_CONTRACT.value,
                                severity=ImpactSeverity.LOW.value,
                                evidence=f"Ambiguous dynamic call {cname}(...)",
                                classification="dynamic_reflection_candidate",
                                resolution_evidence=ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                                attributes={"owner_file": rel, "line_number": call.lineno},
                            )
                        )
                    elif cname in imported_symbols:
                        edges.append(
                            UnifiedImpactEdge.create_direct_call(
                                source=self.current_scope,
                                target=imported_symbols[cname],
                                evidence=f"Python direct call to {cname}",
                                line_number=call.lineno,
                                attributes={"owner_file": rel},
                            )
                        )
                    elif cname in defined_names:
                        tgt_uid = f"symbol:{cname}@{rel}"
                        if tgt_uid != self.current_scope:
                            edges.append(
                                UnifiedImpactEdge.create_direct_call(
                                    source=self.current_scope,
                                    target=tgt_uid,
                                    evidence=f"Python same-file call to {cname}",
                                    line_number=call.lineno,
                                    attributes={"owner_file": rel},
                                )
                            )
                self.generic_visit(call)

        _BodyVisitor().visit(tree)

    @staticmethod
    def _python_top_defs(text: str) -> set[str]:
        try:
            t = ast.parse(text)
        except SyntaxError:
            return set()
        return {
            n.name
            for n in t.body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        }

    def _extract_js_ts(
        self,
        root: Path,
        rel: str,
        text: str,
        file_set: set[str],
        overlays: Optional[Mapping[str, str | bytes]],
        symbols: list[IndexedSymbolRecord],
        edges: list[UnifiedImpactEdge],
        deps: list[IndexedDependencyRecord],
    ) -> None:
        exts = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx")
        exported_or_local: set[str] = set()
        for m in re.finditer(r"(?:export\s+)?function\s+([A-Za-z_]\w*)\s*\(", text):
            name = m.group(1)
            line = text[:m.start()].count("\n") + 1
            exported_or_local.add(name)
            symbols.append(IndexedSymbolRecord(f"symbol:{name}@{rel}", rel, name, "function", line_start=line, is_exported=True))

        # Re-exports: export { a, b } from './mod' or export * from './mod'
        for m in re.finditer(r"export\s+(?:\{([^}]*)\}|\*)\s+from\s+['\"]([^'\"]+)['\"]", text):
            specs, raw_mod = m.group(1), m.group(2)
            line = text[:m.start()].count("\n") + 1
            tgt_file = self._resolve_relative_candidates(rel, raw_mod, file_set, exts)
            if tgt_file:
                deps.append(IndexedDependencyRecord(rel, tgt_file, SemanticDependencyKind.BARREL_REEXPORT.value))
                edges.append(
                    UnifiedImpactEdge(
                        source=f"file:{rel}",
                        target=f"file:{tgt_file}",
                        relationship=EdgeRelationship.EXPOSES_PACKAGE.value,
                        confidence=1.0,
                        tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                        severity=ImpactSeverity.HIGH.value,
                        evidence=f"Barrel re-export from {raw_mod}",
                        classification="package_exposure",
                        resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                        attributes={"owner_file": rel, "line_number": line},
                    )
                )

        # Imports: import { a } from './mod'
        imported_map: dict[str, str] = {}
        for m in re.finditer(r"import\s+\{([^}]+)\}\s+from\s+['\"]([^'\"]+)['\"]", text):
            names_raw, raw_mod = m.group(1), m.group(2)
            tgt_file = self._resolve_relative_candidates(rel, raw_mod, file_set, exts)
            if tgt_file:
                deps.append(IndexedDependencyRecord(rel, tgt_file, SemanticDependencyKind.MODULE_IMPORT.value))
                t_text, _ = _read_effective_text(root, tgt_file, overlays)
                for n in [p.strip().split(" as ")[-1].strip() for p in names_raw.split(",") if p.strip()]:
                    orig_n = n
                    if re.search(rf"\b(?:function|export\s+\{{[^}}]*\b)\s*{re.escape(orig_n)}\b", t_text):
                        imported_map[n] = f"symbol:{orig_n}@{tgt_file}"

        # Direct calls
        for m in re.finditer(r"\b([A-Za-z_]\w*)\s*\(", text):
            cname = m.group(1)
            if cname in imported_map:
                line = text[:m.start()].count("\n") + 1
                edges.append(
                    UnifiedImpactEdge.create_direct_call(
                        source=f"file:{rel}",
                        target=imported_map[cname],
                        evidence=f"JS/TS direct call {cname}()",
                        line_number=line,
                        attributes={"owner_file": rel},
                    )
                )

    def _extract_cpp(
        self,
        root: Path,
        rel: str,
        text: str,
        file_set: set[str],
        overlays: Optional[Mapping[str, str | bytes]],
        config: Optional[ConfigFingerprint],
        symbols: list[IndexedSymbolRecord],
        edges: list[UnifiedImpactEdge],
        deps: list[IndexedDependencyRecord],
    ) -> None:
        # Macros defined here
        for m in re.finditer(r"^\s*#\s*define\s+([A-Za-z_]\w*)", text, re.MULTILINE):
            mname = m.group(1)
            line = text[:m.start()].count("\n") + 1
            symbols.append(
                IndexedSymbolRecord(
                    f"symbol:macro:{mname}@{rel}",
                    rel,
                    mname,
                    "macro",
                    line_start=line,
                    is_exported=True,
                    metadata={"provides_targets": [f"macro:{mname}"]},
                )
            )
        # Functions defined here
        for m in re.finditer(r"\b(?:void|int|auto|bool|double|std::string)\s+([A-Za-z_]\w*)\s*\([^)]*\)\s*\{", text):
            fname = m.group(1)
            line = text[:m.start()].count("\n") + 1
            symbols.append(IndexedSymbolRecord(f"symbol:{fname}@{rel}", rel, fname, "function", line_start=line, is_exported=True))

        # #include "..."
        included_macros: dict[str, tuple[str, str]] = {}
        for m in re.finditer(r'^\s*#\s*include\s+"([^"]+)"', text, re.MULTILINE):
            inc = m.group(1)
            tgt = self._resolve_relative_candidates(rel, f"./{inc}", file_set, (".h", ".hpp")) or self._resolve_relative_candidates(rel, inc, file_set, (".h", ".hpp"))
            if tgt:
                deps.append(IndexedDependencyRecord(rel, tgt, SemanticDependencyKind.MACRO_PREPROCESSOR.value))
                t_text, _ = _read_effective_text(root, tgt, overlays)
                for mm in re.finditer(r"^\s*#\s*define\s+([A-Za-z_]\w*)(?:\([^)]*\))?\s+(.+)$", t_text, re.MULTILINE):
                    mname, mbody = mm.group(1), mm.group(2)
                    included_macros[mname] = (tgt, mbody)
                    deps.append(IndexedDependencyRecord(rel, f"macro:{mname}", SemanticDependencyKind.MACRO_PREPROCESSOR.value))

        macros = dict(config.compiler_macros) if config else {}
        is_cond = bool(re.search(r"#\s*ifdef\b", text))
        # Macro usages inside code
        for m in re.finditer(r"\b([A-Z][A-Z0-9_]{2,})\s*\(", text):
            mname = m.group(1)
            if mname in included_macros:
                hdr_file, _mbody = included_macros[mname]
                line = text[:m.start()].count("\n") + 1
                edges.append(
                    UnifiedImpactEdge(
                        source=f"file:{rel}",
                        target=f"symbol:macro:{mname}@{hdr_file}",
                        relationship=EdgeRelationship.CALLS.value,
                        confidence=0.90 if not is_cond else 0.80,
                        tier=ConfidenceTier.CONFIRMED_TRANSITIVE.value if not is_cond else ConfidenceTier.INFERRED_CONTRACT.value,
                        severity=ImpactSeverity.MEDIUM.value,
                        evidence=f"C++ macro expansion {mname} (cfg_macros={sorted(macros.keys())})",
                        classification="conditional_macro_expansion" if is_cond else "macro_expansion",
                        resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                        attributes={"owner_file": rel, "line_number": line, "is_conditional": is_cond},
                    )
                )

    def _extract_rust(
        self,
        root: Path,
        rel: str,
        text: str,
        file_set: set[str],
        overlays: Optional[Mapping[str, str | bytes]],
        config: Optional[ConfigFingerprint],
        symbols: list[IndexedSymbolRecord],
        edges: list[UnifiedImpactEdge],
        deps: list[IndexedDependencyRecord],
    ) -> None:
        features = set(config.feature_flags) if config else set()
        for m in re.finditer(r"(?:#\[cfg\(feature\s*=\s*\"([^\"]+)\"\)\]\s*)?(?:pub\s+)?fn\s+([a-zA-Z_]\w*)\s*\(", text):
            feat, fname = m.group(1), m.group(2)
            line = text[:m.start()].count("\n") + 1
            if feat:
                deps.append(IndexedDependencyRecord(rel, f"feature:{feat}", SemanticDependencyKind.CONFIGURATION_DEPENDENCY.value))
                if feat not in features:
                    continue
            symbols.append(IndexedSymbolRecord(f"symbol:{fname}@{rel}", rel, fname, "function", line_start=line, is_exported=True))

        # trait impl: impl Trait for Struct
        for m in re.finditer(r"impl\s+([A-Z]\w*)\s+for\s+([A-Z]\w*)", text):
            trait_n, _struct_n = m.group(1), m.group(2)
            deps.append(IndexedDependencyRecord(rel, f"trait:{trait_n}", SemanticDependencyKind.TRAIT_MIXIN_COMPOSITION.value))

        # mod foo; / use crate::foo::bar;
        imported: dict[str, str] = {}
        for m in re.finditer(r"use\s+crate::([a-zA-Z_]\w*)::([a-zA-Z_]\w*)\s*;", text):
            mod_n, sym_n = m.group(1), m.group(2)
            tgt = self._resolve_relative_candidates(rel, f"src/{mod_n}", file_set, (".rs",)) or self._resolve_relative_candidates(rel, mod_n, file_set, (".rs",))
            if tgt:
                deps.append(IndexedDependencyRecord(rel, tgt, SemanticDependencyKind.MODULE_IMPORT.value))
                t_text, _ = _read_effective_text(root, tgt, overlays)
                if re.search(rf"\bfn\s+{re.escape(sym_n)}\b", t_text):
                    imported[sym_n] = f"symbol:{sym_n}@{tgt}"

        for m in re.finditer(r"(?:#\[cfg\(feature\s*=\s*\"([^\"]+)\"\)\]\s*)?([a-zA-Z_]\w*)\s*\(", text):
            feat, cname = m.group(1), m.group(2)
            if cname in imported:
                line = text[:m.start()].count("\n") + 1
                is_cond = bool(feat)
                if feat and feat not in features:
                    continue
                edges.append(
                    UnifiedImpactEdge(
                        source=f"file:{rel}",
                        target=imported[cname],
                        relationship=EdgeRelationship.CALLS.value,
                        confidence=0.80 if is_cond else 1.0,
                        tier=ConfidenceTier.INFERRED_CONTRACT.value if is_cond else ConfidenceTier.CONFIRMED_DIRECT.value,
                        severity=ImpactSeverity.MEDIUM.value if is_cond else ImpactSeverity.HIGH.value,
                        evidence=f"Rust call {cname}()",
                        classification="conditional_compilation_candidate" if is_cond else "direct_call",
                        resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                        attributes={"owner_file": rel, "line_number": line, "is_conditional": is_cond},
                    )
                )

    def _extract_php(
        self,
        root: Path,
        rel: str,
        text: str,
        file_set: set[str],
        overlays: Optional[Mapping[str, str | bytes]],
        symbols: list[IndexedSymbolRecord],
        edges: list[UnifiedImpactEdge],
        deps: list[IndexedDependencyRecord],
    ) -> None:
        has_composer = False
        composer_text: Optional[str] = None
        if overlays and "composer.json" in overlays:
            has_composer = True
            raw_c = overlays["composer.json"]
            composer_text = raw_c.decode("utf-8", errors="replace") if isinstance(raw_c, bytes) else raw_c
        elif (root / "composer.json").is_file():
            has_composer = True
            try:
                composer_text = (root / "composer.json").read_text(encoding="utf-8")
            except OSError:
                composer_text = None

        if has_composer:
            deps.append(IndexedDependencyRecord(rel, "config_file:composer.json", SemanticDependencyKind.CONFIGURATION_DEPENDENCY.value))

        ns_m = re.search(r"namespace\s+([A-Za-z_\\][A-Za-z0-9_\\]*)\s*;", text)
        ns = ns_m.group(1) if ns_m else ""
        for m in re.finditer(r"class\s+([A-Za-z_]\w*)(?:\s+extends\s+([A-Za-z_]\w*))?", text):
            cls_n, sup_n = m.group(1), m.group(2)
            fq = f"{ns}\\{cls_n}" if ns else cls_n
            line = text[:m.start()].count("\n") + 1
            symbols.append(
                IndexedSymbolRecord(
                    f"symbol:{cls_n}@{rel}",
                    rel,
                    cls_n,
                    "class",
                    line_start=line,
                    is_exported=True,
                    metadata={"provides_targets": [f"php_ns:{fq}"]},
                )
            )
            if sup_n:
                deps.append(IndexedDependencyRecord(rel, f"type:{sup_n}", SemanticDependencyKind.TYPE_INHERITANCE.value))

        # PSR-4 resolution via composer.json (from captured immutable bytes when provided)
        psr4: dict[str, str] = {}
        if composer_text is not None:
            try:
                cdata = json.loads(composer_text)
                psr4 = cdata.get("autoload", {}).get("psr-4", {})
            except Exception:
                pass

        for m in re.finditer(r"use\s+([A-Za-z_\\][A-Za-z0-9_\\]*)\s*;", text):
            used_fq = m.group(1).lstrip("\\")
            tgt_file = None
            for prefix, base_dir in psr4.items():
                norm_pref = prefix.rstrip("\\") + "\\"
                if used_fq.startswith(norm_pref):
                    sub = used_fq[len(norm_pref):].replace("\\", "/")
                    cand = f"{base_dir.rstrip('/')}/{sub}.php"
                    if cand in file_set:
                        tgt_file = cand
                        break
            if tgt_file is None:
                cand_plain = used_fq.replace("\\", "/") + ".php"
                if cand_plain in file_set:
                    tgt_file = cand_plain
            if tgt_file:
                deps.append(IndexedDependencyRecord(rel, tgt_file, SemanticDependencyKind.MODULE_IMPORT.value))
                short_n = used_fq.rsplit("\\", 1)[-1]
                t_text, _ = _read_effective_text(root, tgt_file, overlays)
                if re.search(rf"class\s+{re.escape(short_n)}\b", t_text):
                    line = text[:m.start()].count("\n") + 1
                    edges.append(
                        UnifiedImpactEdge.create_direct_call(
                            source=f"file:{rel}",
                            target=f"symbol:{short_n}@{tgt_file}",
                            evidence=f"PHP autoload use {used_fq}",
                            line_number=line,
                            attributes={"owner_file": rel},
                        )
                    )

    def _extract_kotlin(
        self,
        root: Path,
        rel: str,
        text: str,
        file_set: set[str],
        overlays: Optional[Mapping[str, str | bytes]],
        symbols: list[IndexedSymbolRecord],
        edges: list[UnifiedImpactEdge],
        deps: list[IndexedDependencyRecord],
    ) -> None:
        pkg_m = re.search(r"^\s*package\s+([A-Za-z_][\w.]*)", text, re.MULTILINE)
        pkg = pkg_m.group(1) if pkg_m else ""
        # Extension functions: fun Type.extFn(...)
        for m in re.finditer(r"fun\s+(?:([A-Za-z_]\w*)\.)?([A-Za-z_]\w*)\s*\(", text):
            rec_t, fn_n = m.group(1), m.group(2)
            line = text[:m.start()].count("\n") + 1
            fq = f"{pkg}.{fn_n}" if pkg else fn_n
            symbols.append(
                IndexedSymbolRecord(
                    f"symbol:{fn_n}@{rel}",
                    rel,
                    fn_n,
                    "extension_function" if rec_t else "function",
                    container=rec_t,
                    line_start=line,
                    is_exported=True,
                    metadata={"provides_targets": [f"kt_import:{fq}"]},
                )
            )

        imported_exts: dict[str, tuple[str, str]] = {}
        for m in re.finditer(r"^\s*import\s+([A-Za-z_][\w.]*)", text, re.MULTILINE):
            uri = m.group(1)
            fn_short = uri.rsplit(".", 1)[-1]
            # Find workspace file declaring this extension function
            for cand in sorted(file_set):
                if cand == rel or not cand.endswith((".kt", ".kts")):
                    continue
                c_text, _ = _read_effective_text(root, cand, overlays)
                if re.search(rf"fun\s+(?:[A-Za-z_]\w*\.)?{re.escape(fn_short)}\s*\(", c_text):
                    deps.append(IndexedDependencyRecord(rel, cand, SemanticDependencyKind.MODULE_IMPORT.value))
                    deps.append(IndexedDependencyRecord(rel, f"kt_import:{uri}", SemanticDependencyKind.MODULE_IMPORT.value))
                    imported_exts[fn_short] = (cand, uri)
                    break

        for m in re.finditer(r"\.([A-Za-z_]\w*)\s*\(", text):
            mname = m.group(1)
            if mname in imported_exts:
                tgt_file, _uri = imported_exts[mname]
                line = text[:m.start()].count("\n") + 1
                edges.append(
                    UnifiedImpactEdge.create_direct_call(
                        source=f"file:{rel}",
                        target=f"symbol:{mname}@{tgt_file}",
                        evidence=f"Kotlin extension call .{mname}()",
                        line_number=line,
                        attributes={"owner_file": rel},
                    )
                )

    def _extract_dart(
        self,
        root: Path,
        rel: str,
        text: str,
        file_set: set[str],
        overlays: Optional[Mapping[str, str | bytes]],
        symbols: list[IndexedSymbolRecord],
        edges: list[UnifiedImpactEdge],
        deps: list[IndexedDependencyRecord],
    ) -> None:
        for m in re.finditer(r"class\s+([A-Za-z_]\w*)", text):
            cname = m.group(1)
            line = text[:m.start()].count("\n") + 1
            symbols.append(IndexedSymbolRecord(f"symbol:{cname}@{rel}", rel, cname, "class", line_start=line, is_exported=True))

        for m in re.finditer(r"^\s*export\s+['\"]([^'\"]+)['\"]", text, re.MULTILINE):
            spec = m.group(1)
            line = text[:m.start()].count("\n") + 1
            tgt = self._resolve_relative_candidates(rel, f"./{spec}" if not spec.startswith(".") else spec, file_set, (".dart",))
            if tgt:
                deps.append(IndexedDependencyRecord(rel, tgt, SemanticDependencyKind.BARREL_REEXPORT.value))
                edges.append(
                    UnifiedImpactEdge(
                        source=f"file:{rel}",
                        target=f"file:{tgt}",
                        relationship=EdgeRelationship.EXPOSES_PACKAGE.value,
                        confidence=1.0,
                        tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                        severity=ImpactSeverity.HIGH.value,
                        evidence=f"Dart barrel export '{spec}'",
                        classification="package_exposure",
                        resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                        attributes={"owner_file": rel, "line_number": line},
                    )
                )

        imported_dart: list[str] = []
        for m in re.finditer(r"^\s*import\s+['\"]([^'\"]+)['\"]", text, re.MULTILINE):
            spec = m.group(1)
            tgt = self._resolve_relative_candidates(rel, f"./{spec}" if not spec.startswith(".") else spec, file_set, (".dart",))
            if tgt:
                deps.append(IndexedDependencyRecord(rel, tgt, SemanticDependencyKind.MODULE_IMPORT.value))
                imported_dart.append(tgt)

        for tgt in imported_dart:
            t_text, _ = _read_effective_text(root, tgt, overlays)
            for cm in re.finditer(r"class\s+([A-Za-z_]\w*)", t_text):
                cname = cm.group(1)
                if re.search(rf"\b{re.escape(cname)}\s*\(", text):
                    line = text.find(cname)
                    line_no = text[:line].count("\n") + 1 if line >= 0 else 1
                    edges.append(
                        UnifiedImpactEdge.create_direct_call(
                            source=f"file:{rel}",
                            target=f"symbol:{cname}@{tgt}",
                            evidence=f"Dart instantiation {cname}()",
                            line_number=line_no,
                            attributes={"owner_file": rel},
                        )
                    )


# ---------------------------------------------------------------------------
# Incremental Index Builder
# ---------------------------------------------------------------------------


def _persist_config_metadata(store: SemanticIndexStore, cfg_hash: str, cfg: ConfigFingerprint) -> None:
    cfg_dir = store.store_dir / "configs"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    p = cfg_dir / f"{cfg_hash}.json"
    if not p.exists():
        payload = {
            "engine_version": cfg.engine_version,
            "adapter_versions": list(cfg.adapter_versions),
            "build_flags": list(cfg.build_flags),
            "feature_flags": list(cfg.feature_flags),
            "compiler_macros": list(cfg.compiler_macros),
            "manifest_config_hashes": list(cfg.manifest_config_hashes),
            "extra": list(cfg.extra),
        }
        tmp_p = cfg_dir / f".{cfg_hash}.json.tmp.{os.getpid()}"
        tmp_p.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
        os.replace(tmp_p, p)


def load_and_verify_config_metadata(
    store: SemanticIndexStore,
    cfg_hash: str,
) -> tuple[Optional[ConfigFingerprint], str]:
    """Load persisted configuration metadata and cryptographically verify digest == `cfg_hash`."""
    p = store.store_dir / "configs" / f"{cfg_hash}.json"
    if not p.is_file():
        return None, "MISSING"
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(d, dict):
            return None, "INVALID_SCHEMA"
        cfg = ConfigFingerprint(
            engine_version=str(d["engine_version"]),
            adapter_versions=tuple((str(k), str(v)) for k, v in d["adapter_versions"]),
            build_flags=tuple(str(x) for x in d["build_flags"]),
            feature_flags=tuple(str(x) for x in d["feature_flags"]),
            compiler_macros=tuple((str(k), str(v)) for k, v in d["compiler_macros"]),
            manifest_config_hashes=tuple((str(k), str(v)) for k, v in d["manifest_config_hashes"]),
            extra=tuple((str(k), str(v)) for k, v in d["extra"]),
            is_valid=True,
        )
        if cfg.digest() != cfg_hash:
            return None, "HASH_MISMATCH"
        return cfg, "OK"
    except Exception:
        return None, "CORRUPT_JSON"


def _load_config_metadata(store: SemanticIndexStore, cfg_hash: str) -> Optional[ConfigFingerprint]:
    cfg, _status = load_and_verify_config_metadata(store, cfg_hash)
    return cfg


def _normalize_overlay_copy(overlay_buffers: Optional[Mapping[str, str | bytes]]) -> dict[str, bytes]:
    copied: dict[str, bytes] = {}
    for k, v in (overlay_buffers or {}).items():
        norm_k = Path(k).as_posix().lstrip("./")
        copied[norm_k] = v.encode("utf-8") if isinstance(v, str) else bytes(v)
    return copied


def _capture_immutable_buffers(
    root: Path,
    all_files: Sequence[str],
    frozen_overlays: Mapping[str, bytes],
) -> tuple[dict[str, bytes], dict[str, str]]:
    captured: dict[str, bytes] = dict(frozen_overlays)
    hashes: dict[str, str] = {}
    for rel in all_files:
        norm = Path(rel).as_posix().lstrip("./")
        if norm in captured:
            raw = captured[norm]
        else:
            abs_p = root / norm
            try:
                raw = abs_p.read_bytes()
            except OSError as e:
                raise FingerprintUnavailableError(f"Cannot capture source bytes for {norm}: {e}") from e
            captured[norm] = raw
        hashes[norm] = hashlib.sha256(raw).hexdigest()

    # Capture auxiliary workspace manifest config files used by extractors (e.g. composer.json)
    comp_p = root / "composer.json"
    if "composer.json" not in captured and comp_p.is_file():
        try:
            captured["composer.json"] = comp_p.read_bytes()
        except OSError as e:
            raise FingerprintUnavailableError(f"Cannot capture composer.json: {e}") from e

    return captured, hashes


def _verify_live_snapshot_consistency(
    *,
    root: Path,
    extractor: SemanticWorkspaceExtractor,
    all_files: Sequence[str],
    captured_hashes: Mapping[str, str],
    snap_hash: str,
    cfg: ConfigFingerprint,
    cfg_hash: str,
    cfg_explicit: bool,
    live_overlay_buffers: Optional[Mapping[str, str | bytes]],
    generated_paths: Sequence[str],
    allow_non_git_walk: bool,
) -> None:
    live_snap = capture_source_snapshot(
        root,
        overlay_buffers=live_overlay_buffers,
        generated_paths=generated_paths,
        allow_non_git_walk=allow_non_git_walk,
    )
    if not live_snap.is_valid or live_snap.digest() != snap_hash:
        raise SnapshotStaleError("Source snapshot changed during build before publication")

    live_files = extractor.discover_workspace_files(
        root, overlay_buffers=live_overlay_buffers, generated_paths=generated_paths
    )
    if live_files != list(all_files):
        raise SnapshotStaleError("Workspace file set changed during build before publication")

    live_hashes, err = compute_effective_file_hashes(root, all_files, overlay_buffers=live_overlay_buffers)
    if err is not None or live_hashes != dict(captured_hashes):
        raise SnapshotStaleError("Source file or overlay bytes changed during build before publication")

    live_disk_cfg = capture_config_fingerprint(root)
    if not live_disk_cfg.is_valid:
        raise SnapshotStaleError(f"Configuration became unreadable during build: {live_disk_cfg.invalid_reason}")
    if cfg_explicit:
        if live_disk_cfg.manifest_config_hashes != cfg.manifest_config_hashes or cfg.digest() != cfg_hash:
            raise SnapshotStaleError("Configuration or project manifest changed during build before publication")
    else:
        if live_disk_cfg.digest() != cfg_hash:
            raise SnapshotStaleError("Workspace configuration fingerprint changed during build before publication")


def _edge_owner_file(edge: UnifiedImpactEdge, symbol_to_file: Mapping[str, str]) -> Optional[str]:
    if "owner_file" in edge.attributes:
        return str(edge.attributes["owner_file"])
    if edge.source in symbol_to_file:
        return symbol_to_file[edge.source]
    if edge.source.startswith("file:"):
        return edge.source[len("file:"):]
    if edge.source.startswith("symbol:") and "@" in edge.source:
        return edge.source.rsplit("@", 1)[-1]
    return None


class IncrementalIndexBuilder:
    """Correctness-first incremental builder over Phase 12B.1 SemanticIndexStore."""

    def __init__(
        self,
        store: SemanticIndexStore,
        extractor: Optional[SemanticWorkspaceExtractor] = None,
    ) -> None:
        self.store = store
        self.extractor = extractor or PolyglotSemanticWorkspaceExtractor()

    def _extractor_build_reason(self) -> str:
        return str(getattr(self.extractor, "EXTRACTOR_IDENTITY", "CUSTOM_EXTRACTOR"))

    def build_full_generation(
        self,
        workspace_root: Path | str,
        *,
        overlay_buffers: Optional[Mapping[str, str | bytes]] = None,
        generated_paths: Sequence[str] = (),
        config: Optional[ConfigFingerprint] = None,
        allow_non_git_walk: bool = False,
        expected_active_generation_id: Optional[str] = None,
        use_explicit_expected_active: bool = False,
        mode_label: str = "full",
        reason: str = "FULL_COLD_REBUILD",
        max_snapshot_retries: int = 0,
        on_stage_hook: Optional[Callable[[str], None]] = None,
    ) -> IncrementalBuildResult:
        last_err: Optional[SnapshotStaleError] = None
        for attempt in range(max(0, int(max_snapshot_retries)) + 1):
            try:
                return self._build_full_once(
                    workspace_root,
                    overlay_buffers=overlay_buffers,
                    generated_paths=generated_paths,
                    config=config,
                    allow_non_git_walk=allow_non_git_walk,
                    expected_active_generation_id=expected_active_generation_id,
                    use_explicit_expected_active=use_explicit_expected_active,
                    mode_label=mode_label,
                    reason=reason,
                    on_stage_hook=on_stage_hook if attempt == 0 else None,
                )
            except SnapshotStaleError as exc:
                last_err = exc
                if attempt >= max(0, int(max_snapshot_retries)):
                    raise
        assert last_err is not None
        raise last_err

    def _build_full_once(
        self,
        workspace_root: Path | str,
        *,
        overlay_buffers: Optional[Mapping[str, str | bytes]] = None,
        generated_paths: Sequence[str] = (),
        config: Optional[ConfigFingerprint] = None,
        allow_non_git_walk: bool = False,
        expected_active_generation_id: Optional[str] = None,
        use_explicit_expected_active: bool = False,
        mode_label: str = "full",
        reason: str = "FULL_COLD_REBUILD",
        on_stage_hook: Optional[Callable[[str], None]] = None,
    ) -> IncrementalBuildResult:
        t0 = time.perf_counter()
        root = Path(workspace_root).resolve()
        ws_id = canonical_workspace_id(root)

        frozen_overlays = _normalize_overlay_copy(overlay_buffers)
        all_files = self.extractor.discover_workspace_files(
            root, overlay_buffers=frozen_overlays, generated_paths=generated_paths
        )
        captured_buffers, captured_hashes = _capture_immutable_buffers(root, all_files, frozen_overlays)

        snap = capture_source_snapshot(
            root,
            overlay_buffers=frozen_overlays,
            generated_paths=generated_paths,
            allow_non_git_walk=allow_non_git_walk,
        )
        cfg = config or capture_config_fingerprint(root)
        gen_id = compute_generation_id(ws_id, snap, cfg)
        cfg_hash = cfg.digest()
        snap_hash = snap.digest()

        self.store.initialize()
        _persist_config_metadata(self.store, cfg_hash, cfg)

        if on_stage_hook is not None:
            on_stage_hook("after_snapshot")
        if on_stage_hook is not None:
            on_stage_hook("before_extract")

        # Extract strictly from immutable captured_buffers
        extracted: list[ExtractedFileArtifacts] = []
        for rel in all_files:
            extracted.append(
                self.extractor.extract_file(
                    root,
                    rel,
                    all_files=all_files,
                    overlay_buffers=captured_buffers,
                    config=cfg,
                    generated_paths=generated_paths,
                )
            )

        if on_stage_hook is not None:
            on_stage_hook("after_extract")

        session_kwargs: dict[str, Any] = {
            "generation_id": gen_id,
            "workspace_id": ws_id,
            "source_snapshot_hash": snap_hash,
            "config_fingerprint": cfg_hash,
            "is_ephemeral": snap.is_ephemeral,
            "replace_retired": True,
            "build_reason": self._extractor_build_reason(),
        }
        if use_explicit_expected_active:
            session_kwargs["expected_active_generation_id"] = expected_active_generation_id

        sym_count = 0
        edge_count = 0
        dep_count = 0
        with self.store.open_build_session(**session_kwargs) as session:
            for item in extracted:
                session.stage_file(item.file_record)
            for item in extracted:
                for s in item.symbols:
                    session.stage_symbol(s)
                    sym_count += 1
            for item in extracted:
                for e in item.edges:
                    session.stage_edge(e)
                    edge_count += 1
            for item in extracted:
                for d in item.dependencies:
                    session.stage_dependency(d)
                    dep_count += 1
            t_pub0 = time.perf_counter()
            session.validate()
            if on_stage_hook is not None:
                on_stage_hook("before_publish")
            _verify_live_snapshot_consistency(
                root=root,
                extractor=self.extractor,
                all_files=all_files,
                captured_hashes=captured_hashes,
                snap_hash=snap_hash,
                cfg=cfg,
                cfg_hash=cfg_hash,
                cfg_explicit=(config is not None),
                live_overlay_buffers=overlay_buffers,
                generated_paths=generated_paths,
                allow_non_git_walk=allow_non_git_walk,
            )
            session.publish()
            pub_ms = (time.perf_counter() - t_pub0) * 1000.0

        return IncrementalBuildResult(
            generation_id=gen_id,
            base_generation_id=None,
            mode=mode_label,
            reason=reason,
            files_total=len(all_files),
            files_reused=0,
            files_rebuilt=len(all_files),
            dirty_files=tuple(all_files),
            transitively_invalidated_files=(),
            symbols_reused=0,
            symbols_rebuilt=sym_count,
            edges_reused=0,
            edges_rebuilt=edge_count,
            dependencies_reused=0,
            dependencies_rebuilt=dep_count,
            total_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            publish_ms=round(pub_ms, 3),
            db_footprint_bytes=self.store.db_footprint_bytes(),
        )

    def build_incremental_generation(
        self,
        workspace_root: Path | str,
        *,
        overlay_buffers: Optional[Mapping[str, str | bytes]] = None,
        generated_paths: Sequence[str] = (),
        config: Optional[ConfigFingerprint] = None,
        allow_non_git_walk: bool = False,
        cold_fallback_on_error: bool = True,
        fault_inject_stage: Optional[str] = None,
        max_snapshot_retries: int = 0,
        on_stage_hook: Optional[Callable[[str], None]] = None,
    ) -> IncrementalBuildResult:
        """Build a new immutable coherent generation by selectively carrying forward valid records."""
        last_err: Optional[SnapshotStaleError] = None
        for attempt in range(max(0, int(max_snapshot_retries)) + 1):
            try:
                return self._build_incremental_once(
                    workspace_root,
                    overlay_buffers=overlay_buffers,
                    generated_paths=generated_paths,
                    config=config,
                    allow_non_git_walk=allow_non_git_walk,
                    cold_fallback_on_error=cold_fallback_on_error,
                    fault_inject_stage=fault_inject_stage if attempt == 0 else None,
                    on_stage_hook=on_stage_hook if attempt == 0 else None,
                )
            except SnapshotStaleError as exc:
                last_err = exc
                if attempt >= max(0, int(max_snapshot_retries)):
                    raise
        assert last_err is not None
        raise last_err

    def _build_incremental_once(
        self,
        workspace_root: Path | str,
        *,
        overlay_buffers: Optional[Mapping[str, str | bytes]] = None,
        generated_paths: Sequence[str] = (),
        config: Optional[ConfigFingerprint] = None,
        allow_non_git_walk: bool = False,
        cold_fallback_on_error: bool = True,
        fault_inject_stage: Optional[str] = None,
        on_stage_hook: Optional[Callable[[str], None]] = None,
    ) -> IncrementalBuildResult:
        t0 = time.perf_counter()
        root = Path(workspace_root).resolve()
        ws_id = canonical_workspace_id(root)

        frozen_overlays = _normalize_overlay_copy(overlay_buffers)
        all_files = self.extractor.discover_workspace_files(
            root, overlay_buffers=frozen_overlays, generated_paths=generated_paths
        )
        captured_buffers, captured_hashes = _capture_immutable_buffers(root, all_files, frozen_overlays)

        snap = capture_source_snapshot(
            root,
            overlay_buffers=frozen_overlays,
            generated_paths=generated_paths,
            allow_non_git_walk=allow_non_git_walk,
        )
        cfg = config or capture_config_fingerprint(root)
        # Fail closed if unknown/invalid snapshot or config
        snap_hash = snap.digest()
        cfg_hash = cfg.digest()
        target_gen_id = compute_generation_id(ws_id, snap, cfg)

        self.store.initialize()

        if on_stage_hook is not None:
            on_stage_hook("after_snapshot")

        # Check for existing active generation cleanly via pinned read
        try:
            with self.store.open_pinned_read_session(ws_id) as base_reader:
                base_gen = base_reader.generation
                if base_gen.generation_id == target_gen_id:
                    _verify_live_snapshot_consistency(
                        root=root,
                        extractor=self.extractor,
                        all_files=all_files,
                        captured_hashes=captured_hashes,
                        snap_hash=snap_hash,
                        cfg=cfg,
                        cfg_hash=cfg_hash,
                        cfg_explicit=(config is not None),
                        live_overlay_buffers=overlay_buffers,
                        generated_paths=generated_paths,
                        allow_non_git_walk=allow_non_git_walk,
                    )
                    return IncrementalBuildResult(
                        generation_id=base_gen.generation_id,
                        base_generation_id=base_gen.generation_id,
                        mode="reused_active",
                        reason="IDENTICAL_GENERATION_ACTIVE",
                        files_total=base_gen.file_count,
                        files_reused=base_gen.file_count,
                        files_rebuilt=0,
                        dirty_files=(),
                        transitively_invalidated_files=(),
                        symbols_reused=base_gen.symbol_count,
                        symbols_rebuilt=0,
                        edges_reused=base_gen.edge_count,
                        edges_rebuilt=0,
                        dependencies_reused=base_gen.dependency_count,
                        dependencies_rebuilt=0,
                        total_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                        publish_ms=0.0,
                        db_footprint_bytes=self.store.db_footprint_bytes(),
                    )
                base_files = base_reader.get_files()
                base_symbols = base_reader.get_symbols()
                base_edge_records = base_reader.get_edge_records()
                base_deps = base_reader.get_dependencies()
        except GenerationNotFoundError:
            return self.build_full_generation(
                root,
                overlay_buffers=overlay_buffers,
                generated_paths=generated_paths,
                config=cfg,
                allow_non_git_walk=allow_non_git_walk,
                mode_label="fallback_full",
                reason="NO_BASE_ACTIVE_GENERATION",
            )

        base_file_map = {f.rel_path: f for f in base_files}
        base_hashes = {f.rel_path: f.content_sha256 for f in base_files}
        base_cfg, cfg_status = load_and_verify_config_metadata(self.store, base_gen.config_fingerprint)
        if cfg_status in ("HASH_MISMATCH", "CORRUPT_JSON", "INVALID_SCHEMA"):
            logger.warning("Corrupted/tampered config metadata for %s (%s); failing closed to full rebuild", base_gen.config_fingerprint, cfg_status)

        diff = compute_source_diff(
            base_file_hashes=base_hashes,
            current_file_hashes=captured_hashes,
            current_snapshot=snap,
            base_config_fingerprint_hash=base_gen.config_fingerprint,
            current_config=cfg,
            base_config=base_cfg,
            generated_paths=generated_paths,
        )

        closure = compute_reverse_invalidation_closure(
            diff=diff,
            base_files=list(base_file_map.keys()),
            current_files=all_files,
            base_symbols=base_symbols,
            base_dependencies=base_deps,
            base_edges=[e for _, e, _ in base_edge_records],
        )

        if closure.requires_full_rebuild:
            return self.build_full_generation(
                root,
                overlay_buffers=overlay_buffers,
                generated_paths=generated_paths,
                config=cfg,
                allow_non_git_walk=allow_non_git_walk,
                expected_active_generation_id=base_gen.generation_id,
                use_explicit_expected_active=True,
                mode_label="fallback_full",
                reason=closure.reason,
                on_stage_hook=on_stage_hook,
            )

        reusable_set = set(closure.reusable_files)
        rebuild_files = closure.rebuild_files

        # Partition carried-forward rows strictly by reusable_set
        reused_files = [base_file_map[p] for p in sorted(reusable_set)]
        reused_symbols = [s for s in base_symbols if s.rel_path in reusable_set]
        reused_deps = [d for d in base_deps if d.dependent_path in reusable_set]

        symbol_to_file = {s.symbol_uid: s.rel_path for s in base_symbols}
        reused_edges: list[tuple[str, UnifiedImpactEdge, dict[str, Any]]] = []
        for eid, edge, prov in base_edge_records:
            owner = _edge_owner_file(edge, symbol_to_file)
            if owner in reusable_set:
                reused_edges.append((eid, edge, prov))

        if on_stage_hook is not None:
            on_stage_hook("before_extract")

        # Rebuild invalidated / newly added subset strictly from immutable captured_buffers
        rebuilt_artifacts: list[ExtractedFileArtifacts] = []
        try:
            if fault_inject_stage == "during_rebuild":
                raise RuntimeError("Injected fault during incremental rebuild phase")
            for rel in rebuild_files:
                rebuilt_artifacts.append(
                    self.extractor.extract_file(
                        root,
                        rel,
                        all_files=all_files,
                        overlay_buffers=captured_buffers,
                        config=cfg,
                        generated_paths=generated_paths,
                    )
                )
        except Exception as exc:
            if not cold_fallback_on_error:
                raise
            logger.warning("Incremental rebuild failed (%s); falling back to cold full rebuild", exc)
            return self.build_full_generation(
                root,
                overlay_buffers=overlay_buffers,
                generated_paths=generated_paths,
                config=cfg,
                allow_non_git_walk=allow_non_git_walk,
                expected_active_generation_id=base_gen.generation_id,
                use_explicit_expected_active=True,
                mode_label="fallback_full",
                reason=f"INCREMENTAL_EXTRACT_FALLBACK:{exc}",
            )

        if on_stage_hook is not None:
            on_stage_hook("after_extract")

        _persist_config_metadata(self.store, cfg_hash, cfg)

        rebuilt_sym_count = 0
        rebuilt_edge_count = 0
        rebuilt_dep_count = 0

        try:
            with self.store.open_build_session(
                generation_id=target_gen_id,
                workspace_id=ws_id,
                source_snapshot_hash=snap_hash,
                config_fingerprint=cfg_hash,
                is_ephemeral=snap.is_ephemeral,
                expected_active_generation_id=base_gen.generation_id,
                replace_retired=True,
                build_reason=self._extractor_build_reason(),
            ) as session:
                for f in reused_files:
                    session.stage_file(f)
                for item in rebuilt_artifacts:
                    session.stage_file(item.file_record)

                if on_stage_hook is not None:
                    on_stage_hook("during_carry_forward")
                if fault_inject_stage == "during_carry_forward":
                    raise RuntimeError("Injected fault during selective carry-forward")

                for s in reused_symbols:
                    session.stage_symbol(s)
                for item in rebuilt_artifacts:
                    for s in item.symbols:
                        session.stage_symbol(s)
                        rebuilt_sym_count += 1

                for eid, e, prov in reused_edges:
                    session.stage_edge(e, provenance=prov)
                for item in rebuilt_artifacts:
                    for e in item.edges:
                        session.stage_edge(e)
                        rebuilt_edge_count += 1

                for d in reused_deps:
                    session.stage_dependency(d)
                for item in rebuilt_artifacts:
                    for d in item.dependencies:
                        session.stage_dependency(d)
                        rebuilt_dep_count += 1

                t_pub0 = time.perf_counter()
                session.validate()
                if on_stage_hook is not None:
                    on_stage_hook("before_publish")
                if fault_inject_stage == "before_publish":
                    raise RuntimeError("Injected fault before atomic publication")

                # Revalidate snapshot & config against live workspace right before commit
                _verify_live_snapshot_consistency(
                    root=root,
                    extractor=self.extractor,
                    all_files=all_files,
                    captured_hashes=captured_hashes,
                    snap_hash=snap_hash,
                    cfg=cfg,
                    cfg_hash=cfg_hash,
                    cfg_explicit=(config is not None),
                    live_overlay_buffers=overlay_buffers,
                    generated_paths=generated_paths,
                    allow_non_git_walk=allow_non_git_walk,
                )
                session.publish()
                pub_ms = (time.perf_counter() - t_pub0) * 1000.0
        except (GenerationIntegrityError,) as exc:
            if not cold_fallback_on_error:
                raise
            logger.warning("Incremental validation failed (%s); executing cold full rebuild", exc)
            return self.build_full_generation(
                root,
                overlay_buffers=overlay_buffers,
                generated_paths=generated_paths,
                config=cfg,
                allow_non_git_walk=allow_non_git_walk,
                expected_active_generation_id=base_gen.generation_id,
                use_explicit_expected_active=True,
                mode_label="fallback_full",
                reason=f"INCREMENTAL_VALIDATION_FALLBACK:{exc}",
            )

        return IncrementalBuildResult(
            generation_id=target_gen_id,
            base_generation_id=base_gen.generation_id,
            mode="incremental",
            reason=closure.reason,
            files_total=len(all_files),
            files_reused=len(reused_files),
            files_rebuilt=len(rebuild_files),
            dirty_files=closure.dirty_files,
            transitively_invalidated_files=closure.transitively_invalidated_files,
            symbols_reused=len(reused_symbols),
            symbols_rebuilt=rebuilt_sym_count,
            edges_reused=len(reused_edges),
            edges_rebuilt=rebuilt_edge_count,
            dependencies_reused=len(reused_deps),
            dependencies_rebuilt=rebuilt_dep_count,
            total_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            publish_ms=round(pub_ms, 3),
            db_footprint_bytes=self.store.db_footprint_bytes(),
        )


def verify_generation_graph_parity(
    store: SemanticIndexStore,
    workspace_id: str,
    gen_a_id: str,
    gen_b_id: str,
) -> GraphParityReport:
    """Compare all files, symbols, edges (including tier/confidence/conditional/attrs) & deps between two generations."""
    with store.open_pinned_read_session(workspace_id, pinned_generation_id=gen_a_id) as ra:
        fa = {(f.rel_path, f.content_sha256, f.language, f.is_test, f.parse_status) for f in ra.get_files()}
        sa = {
            (s.symbol_uid, s.rel_path, s.name, s.container, s.kind, s.line_start, s.is_exported, json.dumps(s.metadata, sort_keys=True))
            for s in ra.get_symbols()
        }
        ea = {
            (
                e.source,
                e.target,
                e.relationship,
                e.classification,
                e.tier,
                e.severity,
                round(e.confidence, 6),
                e.evidence,
                e.hop_distance,
                e.resolution_evidence,
                e.is_conditional,
                json.dumps(e.attributes, sort_keys=True),
            )
            for e in ra.get_edges()
        }
        da = {
            (d.dependent_path, d.dependency_target, d.dependency_kind, d.is_conservative, json.dumps(d.metadata, sort_keys=True))
            for d in ra.get_dependencies()
        }

    with store.open_pinned_read_session(workspace_id, pinned_generation_id=gen_b_id) as rb:
        fb = {(f.rel_path, f.content_sha256, f.language, f.is_test, f.parse_status) for f in rb.get_files()}
        sb = {
            (s.symbol_uid, s.rel_path, s.name, s.container, s.kind, s.line_start, s.is_exported, json.dumps(s.metadata, sort_keys=True))
            for s in rb.get_symbols()
        }
        eb = {
            (
                e.source,
                e.target,
                e.relationship,
                e.classification,
                e.tier,
                e.severity,
                round(e.confidence, 6),
                e.evidence,
                e.hop_distance,
                e.resolution_evidence,
                e.is_conditional,
                json.dumps(e.attributes, sort_keys=True),
            )
            for e in rb.get_edges()
        }
        db = {
            (d.dependent_path, d.dependency_target, d.dependency_kind, d.is_conservative, json.dumps(d.metadata, sort_keys=True))
            for d in rb.get_dependencies()
        }

    f_diffs = tuple(sorted([f"A_ONLY:{x}" for x in (fa - fb)] + [f"B_ONLY:{x}" for x in (fb - fa)]))
    s_diffs = tuple(sorted([f"A_ONLY:{x}" for x in (sa - sb)] + [f"B_ONLY:{x}" for x in (sb - sa)]))
    e_diffs = tuple(sorted([f"A_ONLY:{x}" for x in (ea - eb)] + [f"B_ONLY:{x}" for x in (eb - ea)]))
    d_diffs = tuple(sorted([f"A_ONLY:{x}" for x in (da - db)] + [f"B_ONLY:{x}" for x in (db - da)]))

    is_eq = not (f_diffs or s_diffs or e_diffs or d_diffs)
    return GraphParityReport(
        is_equivalent=is_eq,
        gen_a_id=gen_a_id,
        gen_b_id=gen_b_id,
        file_diffs=f_diffs,
        symbol_diffs=s_diffs,
        edge_diffs=e_diffs,
        dependency_diffs=d_diffs,
    )
