"""shadow.py: Phase 12B.3 Production-Adapter Shadow Indexing & Differential Parity.

Guarantees:
1. Executes real production `UnifiedImpactEngine` + `CodeImpactProvider` across all 11
   supported production languages without duplicating adapter/parser logic.
2. Persists generation-safe shadow snapshots strictly inside `SemanticIndexStore` tables
   (`file_records`, `symbol_declarations`, `call_edges`, `semantic_dependencies`,
   `shadow_query_snapshots`), completely isolated from CBM SQLite tables and disconnected
   from production impact read routing.
3. Enforces fail-closed snapshot consistency, adapter failure rejection, config verification,
   and non-weakening field-by-field differential parity checks.
"""
from __future__ import annotations

import ast
import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import resource
from tempfile import TemporaryDirectory
import threading
import time
from typing import Any, Callable, Mapping, Optional, Sequence
import uuid

from ..impact.engine import SEVERITY_RANKS, UnifiedImpactEngine
from ..impact.models import (
    ConfidenceTier,
    EdgeRelationship,
    ImpactedEntity,
    ImpactSeverity,
    ResolutionEvidence,
    UnifiedImpactEdge,
    UnifiedImpactQuery,
    UnifiedImpactReport,
)
from ..impact.providers.base import ImpactProvider, ProviderResult, ProviderStatus
from ..impact.providers.code import CodeImpactProvider
from .dependencies import (
    SemanticDependencyKind,
    compute_effective_file_hashes,
    compute_source_diff,
)
from .errors import (
    FingerprintUnavailableError,
    GenerationConflictError,
    GenerationIntegrityError,
    GenerationNotFoundError,
    SchemaMismatchError,
    SemanticIndexError,
    SnapshotStaleError,
    UnsupportedLanguageError,
)
from .quarantine import RecoveryReport
from .fingerprint import (
    ConfigFingerprint,
    SourceSnapshot,
    canonical_workspace_id,
    capture_config_fingerprint,
    capture_source_snapshot,
    compute_generation_id,
)
from .incremental import (
    _capture_immutable_buffers,
    _edge_owner_file,
    _normalize_overlay_copy,
    _verify_live_snapshot_consistency,
    load_and_verify_config_metadata,
)
from .invalidation import compute_reverse_invalidation_closure
from .store import (
    IndexCompletenessLevel,
    IndexCoverageRecord,
    IndexedDependencyRecord,
    IndexedFileRecord,
    IndexedSymbolRecord,
    PinnedGenerationReader,
    SemanticIndexStore,
    ShadowQuerySnapshotRecord,
)

logger = logging.getLogger("pi_lite.semantic_index.shadow")

PRODUCTION_SHADOW_EXTENSIONS: dict[str, str] = {
    ".py": "python",
    ".pyw": "python",
    ".rs": "rust",
    ".go": "go",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".tsx": "typescript",
    ".java": "java",
    ".php": "php",
    ".dart": "dart",
    ".kt": "kotlin",
    ".kts": "kotlin",
    ".cs": "csharp",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
    ".c": "cpp",
    ".h": "cpp",
    ".hpp": "cpp",
    ".hh": "cpp",
    ".hxx": "cpp",
}

PRODUCTION_LANGUAGES: frozenset[str] = frozenset(PRODUCTION_SHADOW_EXTENSIONS.values())

UNSUPPORTED_EXPLICIT_TARGET_EXTENSIONS: dict[str, str] = {
    ".rb": "ruby",
    ".scala": "scala",
    ".swift": "swift",
    ".lua": "lua",
    ".hs": "haskell",
    ".ex": "elixir",
}

SHADOW_EXCLUDED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".pi_lite",
        "__pycache__",
        "node_modules",
        ".venv",
        "venv",
        "target",
        ".gradle",
        ".dart_tool",
        "obj",
        ".idea",
        ".vscode",
    }
)

_AUXILIARY_MANIFEST_FILES: tuple[str, ...] = (
    "pyproject.toml",
    "setup.py",
    "package.json",
    "tsconfig.json",
    "jsconfig.json",
    "Cargo.toml",
    "go.mod",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "composer.json",
    "pubspec.yaml",
    "CMakeLists.txt",
)

_IMPORT_RE_BY_LANG: dict[str, tuple[tuple[re.Pattern[str], str], ...]] = {
    "python": (
        (re.compile(r"^\s*from\s+([A-Za-z0-9_\.]+)\s+import\s+", re.M), SemanticDependencyKind.MODULE_IMPORT.value),
        (re.compile(r"^\s*import\s+([A-Za-z0-9_\.]+)", re.M), SemanticDependencyKind.MODULE_IMPORT.value),
    ),
    "javascript": (
        (re.compile(r"""^\s*export\s+\{[^}]*\}\s+from\s+['"]([^'"]+)['"]""", re.M), SemanticDependencyKind.BARREL_REEXPORT.value),
        (re.compile(r"""^\s*export\s+\*\s+from\s+['"]([^'"]+)['"]""", re.M), SemanticDependencyKind.BARREL_REEXPORT.value),
        (re.compile(r"""^\s*import\s+.*?\s+from\s+['"]([^'"]+)['"]""", re.M), SemanticDependencyKind.MODULE_IMPORT.value),
        (re.compile(r"""require\(\s*['"]([^'"]+)['"]\s*\)"""), SemanticDependencyKind.MODULE_IMPORT.value),
    ),
    "typescript": (
        (re.compile(r"""^\s*export\s+\{[^}]*\}\s+from\s+['"]([^'"]+)['"]""", re.M), SemanticDependencyKind.BARREL_REEXPORT.value),
        (re.compile(r"""^\s*export\s+\*\s+from\s+['"]([^'"]+)['"]""", re.M), SemanticDependencyKind.BARREL_REEXPORT.value),
        (re.compile(r"""^\s*import\s+.*?\s+from\s+['"]([^'"]+)['"]""", re.M), SemanticDependencyKind.MODULE_IMPORT.value),
        (re.compile(r"""require\(\s*['"]([^'"]+)['"]\s*\)"""), SemanticDependencyKind.MODULE_IMPORT.value),
    ),
    "rust": (
        (re.compile(r"^\s*pub\s+use\s+([A-Za-z0-9_:]+)", re.M), SemanticDependencyKind.BARREL_REEXPORT.value),
        (re.compile(r"^\s*(?:mod|use)\s+([A-Za-z0-9_:]+)", re.M), SemanticDependencyKind.MODULE_IMPORT.value),
    ),
    "go": (
        (re.compile(r'^\s*"([^"]+)"', re.M), SemanticDependencyKind.MODULE_IMPORT.value),
    ),
    "java": (
        (re.compile(r"^\s*import\s+(?:static\s+)?([A-Za-z0-9_\.]+)\s*;", re.M), SemanticDependencyKind.MODULE_IMPORT.value),
    ),
    "kotlin": (
        (re.compile(r"^\s*import\s+([A-Za-z0-9_\.]+)", re.M), SemanticDependencyKind.MODULE_IMPORT.value),
    ),
    "php": (
        (re.compile(r"""^\s*(?:require|require_once|include|include_once)\s*\(?\s*['"]([^'"]+)['"]""", re.M), SemanticDependencyKind.MODULE_IMPORT.value),
        (re.compile(r"^\s*use\s+([A-Za-z0-9_\\]+)", re.M), SemanticDependencyKind.MODULE_IMPORT.value),
    ),
    "dart": (
        (re.compile(r"""^\s*export\s+['"]([^'"]+)['"]""", re.M), SemanticDependencyKind.BARREL_REEXPORT.value),
        (re.compile(r"""^\s*(?:import|part)\s+['"]([^'"]+)['"]""", re.M), SemanticDependencyKind.MODULE_IMPORT.value),
    ),
    "csharp": (
        (re.compile(r"^\s*using\s+([A-Za-z0-9_\.]+)\s*;", re.M), SemanticDependencyKind.MODULE_IMPORT.value),
    ),
    "cpp": (
        (re.compile(r'^\s*#\s*include\s+"([^"]+)"', re.M), SemanticDependencyKind.MACRO_PREPROCESSOR.value),
    ),
}


def _norm_rel_path(p: str) -> str:
    return Path(p.replace("\\", "/")).as_posix().lstrip("/")


def _is_test_path(rel_path: str) -> bool:
    norm = rel_path.lower()
    parts = set(norm.split("/"))
    stem = Path(norm).name
    return (
        "test" in parts
        or "tests" in parts
        or "__tests__" in parts
        or stem.startswith("test_")
        or "_test." in stem
        or ".test." in stem
        or ".spec." in stem
        or "tests." in stem
    )


def _extract_line_start(metadata: Mapping[str, Any]) -> int:
    for k in ("line", "line_start", "start_line", "lineno", "line_number"):
        val = metadata.get(k)
        if isinstance(val, int) and val > 0:
            return val
    return 1


def _peak_rss_mb() -> float:
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2)


def _run_async(coro: Any) -> Any:
    """Run an async coroutine safely even when invoked inside an active event loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


# ---------------------------------------------------------------------------
# Contracts & Result Models
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ShadowQuerySpec:
    """Normalized production impact query targeted for shadow indexing and parity verification."""

    files: tuple[str, ...]
    symbols: tuple[str, ...] = ()
    argument_filter: Optional[str] = None
    max_depth: int = 3
    max_entities: int = 250
    max_edges: int = 500

    def __post_init__(self) -> None:
        norm_files = tuple(sorted(_norm_rel_path(f) for f in self.files if f))
        norm_symbols = tuple(sorted(str(s) for s in self.symbols if s))
        object.__setattr__(self, "files", norm_files)
        object.__setattr__(self, "symbols", norm_symbols)

    def canonical_key(self) -> str:
        payload = {
            "files": list(self.files),
            "symbols": list(self.symbols),
            "argument_filter": self.argument_filter,
            "max_depth": self.max_depth,
            "max_entities": self.max_entities,
            "max_edges": self.max_edges,
        }
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:16]
        label = ",".join(self.files)
        syms = ",".join(self.symbols)
        return f"q:{digest}:{label}:{syms}"


@dataclass(frozen=True)
class ProductionShadowBuildResult:
    """Telemetry and outcome summary for a production-adapter shadow index build."""

    generation_id: str
    base_generation_id: Optional[str]
    mode: str  # "full" | "incremental" | "reused_active" | "fallback_full"
    reason: str
    queries_indexed: tuple[str, ...]
    files_total: int
    files_reused: int
    files_rebuilt: int
    dirty_files: tuple[str, ...]
    transitively_invalidated_files: tuple[str, ...]
    symbols_reused: int
    symbols_rebuilt: int
    edges_reused: int
    edges_rebuilt: int
    queries_reused: int
    queries_rebuilt: int
    total_ms: float
    publish_ms: float
    db_footprint_bytes: int
    peak_rss_mb: float
    source_snapshot_hash: str = ""
    config_fingerprint: str = ""
    production_scan_count: int = 0
    queried_targets_log: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = ()
    pre_fanout_discovery_scans: int = 0
    adapter_execution_ms: float = 0.0


@dataclass(frozen=True)
class ShadowParityReport:
    """Non-weakening differential parity report: cold production vs shadow index."""

    is_parity_pass: bool
    generation_id: str
    source_snapshot_hash: str
    config_fingerprint: str
    query_key: str
    missing_files: tuple[str, ...] = ()
    extra_files: tuple[str, ...] = ()
    file_mismatches: tuple[str, ...] = ()
    missing_symbols: tuple[str, ...] = ()
    extra_symbols: tuple[str, ...] = ()
    symbol_mismatches: tuple[str, ...] = ()
    missing_edges: tuple[str, ...] = ()
    extra_edges: tuple[str, ...] = ()
    edge_mismatches: tuple[str, ...] = ()
    impacted_code_diffs: tuple[str, ...] = ()
    unresolved_callsite_diffs: tuple[str, ...] = ()
    warning_diffs: tuple[str, ...] = ()
    report_metadata_diffs: tuple[str, ...] = ()
    cold_ms: float = 0.0
    indexed_read_ms: float = 0.0
    parity_compare_ms: float = 0.0
    summary: str = ""


# ---------------------------------------------------------------------------
# Workspace Discovery, Overlay Projection & Adapter Execution
# ---------------------------------------------------------------------------


class _ShadowFileDiscoverer:
    """Fast workspace discoverer across all 11 production languages for snapshot checks."""

    def discover_workspace_files(
        self,
        workspace_root: Path,
        *,
        overlay_buffers: Optional[Mapping[str, str | bytes]] = None,
        generated_paths: Sequence[str] = (),
    ) -> list[str]:
        root = Path(workspace_root).resolve()
        found: set[str] = set()
        if root.is_dir():
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = sorted(
                    d for d in dirnames if d not in SHADOW_EXCLUDED_DIRS and not d.startswith(".pytest_cache")
                )
                rel_dir = Path(dirpath).relative_to(root)
                for fname in filenames:
                    suf = Path(fname).suffix.lower()
                    if suf in PRODUCTION_SHADOW_EXTENSIONS:
                        full_p = Path(dirpath) / fname
                        if not full_p.is_file() or full_p.is_symlink():
                            continue
                        rel_p = (rel_dir / fname).as_posix() if rel_dir.parts else fname
                        found.add(_norm_rel_path(rel_p))
        for gp in generated_paths:
            norm = _norm_rel_path(gp)
            if Path(norm).suffix.lower() in PRODUCTION_SHADOW_EXTENSIONS and (root / norm).is_file():
                found.add(norm)
        for ov in (overlay_buffers or {}).keys():
            norm = _norm_rel_path(ov)
            if Path(norm).suffix.lower() in PRODUCTION_SHADOW_EXTENSIONS:
                found.add(norm)
        return sorted(found)


class _RecordingCodeProvider(ImpactProvider):
    """Transparent thin wrapper capturing `ProviderResult` while invoking unmodified `CodeImpactProvider`."""

    def __init__(self, inner: Optional[ImpactProvider] = None) -> None:
        self._inner: ImpactProvider = inner or CodeImpactProvider()
        self.last_result: Optional[ProviderResult] = None

    @property
    def name(self) -> str:
        return self._inner.name

    async def analyze(self, query: UnifiedImpactQuery, context: dict[str, Any]) -> ProviderResult:
        res = await self._inner.analyze(query, context)
        self.last_result = res
        return res


def _validate_target_queries(queries: Sequence[ShadowQuerySpec]) -> None:
    if not queries:
        raise SemanticIndexError("ProductionShadowBridge requires at least one ShadowQuerySpec")
    for q in queries:
        if not q.files and not q.symbols:
            raise SemanticIndexError("ShadowQuerySpec must specify at least one file or symbol")
        for f in q.files:
            suf = Path(f).suffix.lower()
            if suf in UNSUPPORTED_EXPLICIT_TARGET_EXTENSIONS:
                raise UnsupportedLanguageError(
                    f"Unsupported target language {UNSUPPORTED_EXPLICIT_TARGET_EXTENSIONS[suf]!r} for {f}"
                )


def _persist_config_metadata(store: SemanticIndexStore, cfg: ConfigFingerprint, cfg_hash: str) -> None:
    cfg_dir = store.store_dir / "configs"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    cfg_file = cfg_dir / f"{cfg_hash}.json"
    if not cfg_file.exists():
        payload = {
            "engine_version": cfg.engine_version,
            "adapter_versions": [list(x) for x in cfg.adapter_versions],
            "build_flags": list(cfg.build_flags),
            "feature_flags": list(cfg.feature_flags),
            "compiler_macros": [list(x) for x in cfg.compiler_macros],
            "manifest_config_hashes": [list(x) for x in cfg.manifest_config_hashes],
            "extra": [list(x) for x in cfg.extra],
        }
        tmp = cfg_dir / f".{cfg_hash}.json.tmp.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}"
        tmp.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(tmp, cfg_file)


def _materialize_overlay_workspace(
    root: Path,
    captured_buffers: Mapping[str, bytes],
    tmp_root: Path,
) -> Path:
    """Create a read-consistent isolated workspace projection applying unsaved overlays cleanly."""
    for rel, raw_bytes in captured_buffers.items():
        dst = tmp_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(raw_bytes)
    # Mirror top-level / direct manifest config files so production adapters see project configuration
    for fname in _AUXILIARY_MANIFEST_FILES:
        src = root / fname
        if src.is_file() and not (tmp_root / fname).exists():
            dst = tmp_root / fname
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(src.read_bytes())
    return tmp_root


_DECL_SKIP_KEYWORDS: frozenset[str] = frozenset(
    {
        "if",
        "else",
        "for",
        "while",
        "switch",
        "case",
        "return",
        "catch",
        "try",
        "new",
        "sizeof",
        "typeof",
        "await",
        "async",
        "throw",
        "assert",
        "class",
        "struct",
        "enum",
        "union",
        "typename",
        "template",
        "namespace",
        "using",
        "typedef",
        "const",
        "constexpr",
        "static",
        "inline",
        "virtual",
        "override",
        "final",
        "public",
        "private",
        "protected",
        "void",
        "bool",
        "int",
        "char",
        "float",
        "double",
        "auto",
        "export",
        "import",
        "default",
        "extends",
        "implements",
        "interface",
        "type",
        "let",
        "var",
        "function",
        "null",
        "true",
        "false",
        "this",
        "super",
    }
)


_VALID_SYMBOL_IDENT_RE = re.compile(r"^(?:~?[A-Za-z_$][A-Za-z0-9_$]*(?:(?:::|\.)~?[A-Za-z_$][A-Za-z0-9_$]*)*|__construct|__destruct|__unserialize|__serialize|operator[^\s]*)$")


def _extract_file_symbol_candidates(text: str, ext: str) -> list[str]:
    """Extract general syntactic declaration symbol names for per-file relational indexing."""
    found: list[str] = []
    seen: set[str] = set()

    def _push(name: str) -> None:
        clean = name.strip()
        if not clean or len(clean) < 2 or clean in _DECL_SKIP_KEYWORDS or clean in seen:
            return
        seen.add(clean)
        found.append(clean)

    ext_l = ext.lower()
    if ext_l in (".py", ".pyi"):
        try:
            tree = ast.parse(text)
        except SyntaxError:
            tree = None
        if tree is not None:
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    _push(node.name)
                elif isinstance(node, ast.ClassDef):
                    _push(node.name)
                    for child in node.body:
                        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            _push(child.name)
            return found

    patterns_by_group: dict[str, tuple[re.Pattern[str], ...]] = {
        ".rs": (
            re.compile(r"\bfn\s+([A-Za-z_][A-Za-z0-9_]*)\s*[<\(]"),
            re.compile(r"\b(?:struct|enum|trait|mod|type)\s+([A-Za-z_][A-Za-z0-9_]*)"),
        ),
        ".go": (
            re.compile(r"\bfunc\s+(?:\([^)]+\)\s*)?([A-Za-z_][A-Za-z0-9_]*)\s*[\[\(]"),
            re.compile(r"\btype\s+([A-Za-z_][A-Za-z0-9_]*)\s+(?:struct|interface)\b"),
        ),
        ".kt": (
            re.compile(r"\bfun\s+(?:<[^>]+>\s+)?(?:[A-Za-z_][A-Za-z0-9_<>,\s?]*\.)?([A-Za-z_][A-Za-z0-9_]*)\s*\("),
            re.compile(r"\b(?:class|interface|object)\s+([A-Za-z_][A-Za-z0-9_]*)"),
        ),
        ".kts": (
            re.compile(r"\bfun\s+(?:<[^>]+>\s+)?(?:[A-Za-z_][A-Za-z0-9_<>,\s?]*\.)?([A-Za-z_][A-Za-z0-9_]*)\s*\("),
            re.compile(r"\b(?:class|interface|object)\s+([A-Za-z_][A-Za-z0-9_]*)"),
        ),
        ".dart": (
            re.compile(r"\b(?:factory\s+)?[A-Za-z_][A-Za-z0-9_]*\.([A-Za-z_][A-Za-z0-9_]*)\s*\("),
            re.compile(r"\b(?:class|mixin|enum|extension)\s+([A-Za-z_][A-Za-z0-9_]*)"),
            re.compile(r"^\s*(?:@override\s+)?(?:static\s+)?(?:Future|Stream|void|bool|int|double|num|String|dynamic|var|[A-Z][A-Za-z0-9_<>?]*)\s+(?:get\s+|set\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*[\(\{=]", re.M),
        ),
        ".java": (
            re.compile(r"\b(?:class|interface|enum|record)\s+([A-Za-z_][A-Za-z0-9_]*)"),
            re.compile(r"^\s*(?:public|private|protected|static|final|synchronized|abstract|default|\s)+\s*(?:<[^>]+>\s+)?[A-Za-z_][A-Za-z0-9_<>\[\].,\s]*\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(", re.M),
        ),
        ".cs": (
            re.compile(r"\b(?:class|interface|struct|enum|record)\s+([A-Za-z_][A-Za-z0-9_]*)"),
            re.compile(r"^\s*(?:public|private|protected|internal|static|virtual|override|async|sealed|extern|\s)+\s*[A-Za-z_][A-Za-z0-9_<>\[\]?.,\s]*\s+([A-Za-z_][A-Za-z0-9_]*)\s*(?:<[^>]+>)?\s*\(", re.M),
        ),
        ".php": (
            re.compile(r"\bfunction\s+([A-Za-z_][A-Za-z0-9_]*)\s*\("),
            re.compile(r"\b(?:class|interface|trait|enum)\s+([A-Za-z_][A-Za-z0-9_]*)"),
        ),
    }
    js_ts_pats = (
        re.compile(r"^(?:export\s+(?:default\s+)?)?(?:async\s+)?function\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*[<\(]", re.M),
        re.compile(r"^(?:export\s+(?:default\s+)?)?(?:abstract\s+)?(?:class|interface|type|enum)\s+([A-Za-z_$][A-Za-z0-9_$]*)", re.M),
        re.compile(r"^(?:export\s+)(?:const|let|var)\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*=", re.M),
        re.compile(r"^\s{2,4}(?:public|private|protected|static|async|get|set)\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*\([^;{}]*\)\s*(?::\s*[^{]+)?\{", re.M),
    )
    cpp_pats = (
        re.compile(r"^\s{0,2}(?:class|struct|enum\s+class|enum|namespace)\s+([A-Za-z_][A-Za-z0-9_]*)\b", re.M),
        re.compile(r"^(?:[A-Za-z_:][A-Za-z0-9_:<>~*&,\s]*)\s+([A-Za-z_~][A-Za-z0-9_]*)\s*\([^;{}]*\)\s*(?:const|noexcept)?\s*\{", re.M),
    )
    pats = patterns_by_group.get(ext_l)
    if pats is None and ext_l in (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"):
        pats = js_ts_pats
    elif pats is None and ext_l in (".c", ".cc", ".cpp", ".cxx", ".h", ".hpp", ".hh", ".hxx"):
        pats = cpp_pats
    if pats:
        for pat in pats:
            for m in pat.finditer(text):
                _push(m.group(1))
    return found


def _merge_unedged_heuristic_dependencies(
    deps: list[IndexedDependencyRecord],
    per_query_outputs: Sequence[tuple[ShadowQuerySpec, ProviderResult, UnifiedImpactReport, list[ImpactedEntity]]],
    file_set: set[str],
) -> list[IndexedDependencyRecord]:
    """Record conservative DYNAMIC_AMBIGUOUS_BOUNDARY entries for unedged heuristic callsites."""
    by_key: dict[tuple[str, str, str], IndexedDependencyRecord] = {
        (d.dependent_path, d.dependency_target, d.dependency_kind): d for d in deps
    }
    kind = SemanticDependencyKind.DYNAMIC_AMBIGUOUS_BOUNDARY.value
    for q_spec, _prov, report, _ents in per_query_outputs:
        heur_list = list(report.impacted_code.get("heuristic_candidates", ()))
        if not heur_list:
            continue
        edged_srcs: set[str] = set()
        for ed in report.graph_edges:
            src = str(ed.get("source", ""))
            if src.startswith("symbol:") and "@" in src:
                lbl, sp = src[len("symbol:") :].rsplit("@", 1)
                edged_srcs.add(f"{sp}::{lbl}")
                if "." in lbl:
                    edged_srcs.add(f"{sp}::{lbl.rsplit('.', 1)[-1]}")
                if "::" in lbl:
                    edged_srcs.add(f"{sp}::{lbl.rsplit('::', 1)[-1]}")
        for tf in q_spec.files:
            ntf = _norm_rel_path(tf)
            if ntf not in file_set:
                continue
            for h_str in heur_list:
                h_prefix = str(h_str).split(" (", 1)[0]
                if h_prefix in edged_srcs or "::" not in h_prefix:
                    continue
                src_path = _norm_rel_path(h_prefix.split("::", 1)[0])
                if src_path not in file_set:
                    continue
                k = (src_path, ntf, kind)
                sym_tags = list(q_spec.symbols) if q_spec.symbols else ["*"]
                rec_entry = {"entry": str(h_str), "target_file": ntf, "target_symbols": sym_tags}
                existing = by_key.get(k)
                if existing is None:
                    by_key[k] = IndexedDependencyRecord(
                        dependent_path=src_path,
                        dependency_target=ntf,
                        dependency_kind=kind,
                        is_conservative=True,
                        metadata={"unedged_heuristics": [rec_entry]},
                    )
                else:
                    meta = dict(existing.metadata or {})
                    entries = list(meta.get("unedged_heuristics") or [])
                    if rec_entry not in entries:
                        entries.append(rec_entry)
                    meta["unedged_heuristics"] = entries
                    by_key[k] = IndexedDependencyRecord(
                        dependent_path=existing.dependent_path,
                        dependency_target=existing.dependency_target,
                        dependency_kind=existing.dependency_kind,
                        is_conservative=True,
                        metadata=meta,
                    )
    return list(by_key.values())


def _execute_production_query(
    analysis_root: Path,
    query_spec: ShadowQuerySpec,
    *,
    code_provider: Optional[ImpactProvider] = None,
) -> tuple[ProviderResult, UnifiedImpactReport, list[ImpactedEntity]]:
    """Run the unmodified production `UnifiedImpactEngine` + `CodeImpactProvider`."""
    rec = _RecordingCodeProvider(code_provider)
    engine = UnifiedImpactEngine(providers=[rec])
    uq = UnifiedImpactQuery(
        files=list(query_spec.files),
        symbols=list(query_spec.symbols),
        workspace_root=str(analysis_root),
        max_depth=query_spec.max_depth,
        max_entities=query_spec.max_entities,
        max_edges=query_spec.max_edges,
        include_code=True,
        include_db=False,
        include_topology=False,
        include_docs=False,
        argument_filter=query_spec.argument_filter,
    )
    report: UnifiedImpactReport = _run_async(engine.analyze(uq))
    if rec.last_result is None:
        raise GenerationIntegrityError("Production CodeImpactProvider produced no result")

    reconciled_map: dict[str, ImpactedEntity] = {}
    for ent in rec.last_result.entities:
        if ent.id not in reconciled_map:
            reconciled_map[ent.id] = ent
        else:
            reconciled_map[ent.id] = engine._reconcile_entities(reconciled_map[ent.id], ent)
    reconciled_entities = sorted(reconciled_map.values(), key=lambda e: e.id)
    if report.truncated and len(reconciled_entities) > query_spec.max_entities:
        reconciled_entities.sort(
            key=lambda e: (
                0 if e.hop_distance == 0 else 1 if e.hop_distance == 1 else 2,
                -SEVERITY_RANKS.get(e.severity, 1),
                -e.confidence,
                e.hop_distance,
                e.id,
            )
        )
        reconciled_entities = reconciled_entities[: query_spec.max_entities]
        reconciled_entities.sort(key=lambda e: e.id)
    return rec.last_result, report, reconciled_entities


def _assert_provider_healthy(
    prov_res: ProviderResult,
    report: UnifiedImpactReport,
    *,
    fail_on_truncation: bool = False,
) -> None:
    if prov_res.status == ProviderStatus.FAILED.value or "code" in report.providers_failed:
        msgs = "; ".join(w.get("message", "") for w in report.warnings if w.get("severity") == "error")
        raise GenerationIntegrityError(f"Production adapter failed during shadow indexing: {msgs or prov_res.status}")
    for w in report.warnings:
        if w.get("code") == "CODE_PROVIDER_FAILURE":
            raise GenerationIntegrityError(f"Production adapter error: {w.get('message', '')}")
    if fail_on_truncation and report.truncated:
        raise GenerationIntegrityError("Production query exceeded resource budget during strict shadow indexing")


def _extract_polyglot_dependencies(
    all_files: Sequence[str],
    captured_buffers: Mapping[str, bytes],
    edges: Sequence[UnifiedImpactEdge],
    generated_paths: Sequence[str],
    symbol_to_file: Mapping[str, str],
) -> list[IndexedDependencyRecord]:
    """Extract semantic dependencies across all 11 production languages for sound invalidation."""
    deps_seen: dict[tuple[str, str, str], IndexedDependencyRecord] = {}
    file_set = set(all_files)
    gen_set = {_norm_rel_path(gp) for gp in generated_paths}

    by_stem: dict[str, list[str]] = {}
    for rel in all_files:
        by_stem.setdefault(Path(rel).stem, []).append(rel)

    def _add_dep(src: str, tgt: str, kind: str, conservative: bool = False, meta: Optional[dict[str, Any]] = None) -> None:
        if src not in file_set or src == tgt:
            return
        k = (src, tgt, kind)
        if k not in deps_seen:
            deps_seen[k] = IndexedDependencyRecord(
                dependent_path=src,
                dependency_target=tgt,
                dependency_kind=kind,
                is_conservative=conservative,
                metadata=dict(meta or {}),
            )

    # 1. Derive dependencies directly from production edges
    for e in edges:
        src_file = _edge_owner_file(e, symbol_to_file)
        tgt_file: Optional[str] = None
        if e.target in symbol_to_file:
            tgt_file = symbol_to_file[e.target]
        elif e.target.startswith("file:"):
            tgt_file = _norm_rel_path(e.target[len("file:") :])
        elif e.target.startswith("symbol:") and "@" in e.target:
            tgt_file = _norm_rel_path(e.target.rsplit("@", 1)[-1])

        if src_file and tgt_file and src_file != tgt_file and tgt_file in file_set:
            if e.relationship in (EdgeRelationship.IMPLEMENTS.value, EdgeRelationship.REFERENCES_TYPE.value):
                kind = SemanticDependencyKind.TYPE_INHERITANCE.value
            elif e.relationship in (EdgeRelationship.EXPOSES.value, EdgeRelationship.EXPOSES_PACKAGE.value):
                kind = SemanticDependencyKind.BARREL_REEXPORT.value
            elif e.is_conditional or e.resolution_evidence == ResolutionEvidence.UNKNOWN.value:
                kind = SemanticDependencyKind.DYNAMIC_AMBIGUOUS_BOUNDARY.value
            else:
                kind = SemanticDependencyKind.MODULE_IMPORT.value
            _add_dep(
                src_file,
                tgt_file,
                kind,
                conservative=(kind == SemanticDependencyKind.DYNAMIC_AMBIGUOUS_BOUNDARY.value),
                meta={"edge_rel": e.relationship},
            )
        elif src_file and (e.is_conditional or e.resolution_evidence == ResolutionEvidence.UNKNOWN.value):
            _add_dep(
                src_file,
                f"ambiguous:{e.target}",
                SemanticDependencyKind.DYNAMIC_AMBIGUOUS_BOUNDARY.value,
                conservative=True,
                meta={"classification": e.classification},
            )

    # 2. Scan language imports, re-exports, includes, and generated-source links across workspace files
    for rel in all_files:
        lang = PRODUCTION_SHADOW_EXTENSIONS.get(Path(rel).suffix.lower(), "unknown")
        raw = captured_buffers.get(rel, b"")
        text = raw.decode("utf-8", errors="replace")
        if rel in gen_set or "@generated" in text[:400].lower() or "do not edit" in text[:400].lower():
            # Mark any importer/header relationship or self-generated boundary
            _add_dep(
                rel,
                f"generated:{rel}",
                SemanticDependencyKind.GENERATED_SOURCE_DEPENDENCY.value,
                meta={"language": lang},
            )
        patterns = _IMPORT_RE_BY_LANG.get(lang, ())
        for pat, dep_kind in patterns:
            for m in pat.finditer(text):
                spec = m.group(1).strip()
                resolved = _resolve_import_target(rel, lang, spec, file_set, by_stem)
                for tgt in resolved:
                    _add_dep(rel, tgt, dep_kind, meta={"spec": spec})

    return [deps_seen[k] for k in sorted(deps_seen.keys())]


def _resolve_import_target(
    importer_rel: str,
    lang: str,
    spec: str,
    file_set: set[str],
    by_stem: Mapping[str, list[str]],
) -> list[str]:
    if not spec:
        return []
    rel_dir = Path(importer_rel).parent
    if spec.startswith(".") or "/" in spec:
        norm = spec.replace("\\", "/")
        cand_base = Path(os.path.normpath((rel_dir / norm).as_posix())).as_posix()
        cands = [cand_base] if Path(cand_base).suffix else []
        for ext, ext_lang in PRODUCTION_SHADOW_EXTENSIONS.items():
            if ext_lang == lang or (lang == "typescript" and ext_lang in ("typescript", "javascript")):
                cands.append(f"{cand_base}{ext}")
                cands.append(f"{cand_base}/index{ext}")
                cands.append(f"{cand_base}/__init__{ext}")
        dotted = spec.lstrip(".").replace(".", "/")
        if dotted:
            for ext, ext_lang in PRODUCTION_SHADOW_EXTENSIONS.items():
                if ext_lang == lang:
                    cands.append((rel_dir / f"{dotted}{ext}").as_posix())
                    cands.append(f"{dotted}{ext}")
                    cands.append(f"{dotted}/__init__{ext}")
                    cands.append(f"{dotted}/mod{ext}")
        hits = sorted({_norm_rel_path(c) for c in cands if _norm_rel_path(c) in file_set and _norm_rel_path(c) != importer_rel})
        if hits:
            return hits

    # Module/namespace/crate token match by path suffix or stem
    tokens = [t for t in re.split(r"[./:\\]+", spec) if t and t not in ("crate", "self", "super", "*")]
    if not tokens:
        return []
    last = tokens[-1]
    stem_hits = [c for c in by_stem.get(last, ()) if c != importer_rel]
    if len(tokens) >= 2 and len(stem_hits) > 1:
        suffix_path = "/".join(tokens[-2:])
        narrowed = [c for c in stem_hits if suffix_path in c]
        if narrowed:
            return sorted(narrowed)
    if lang == "rust" and "crate" in spec and len(tokens) >= 1:
        return sorted(c for c in by_stem.get(tokens[0], ()) if c != importer_rel)
    if len(stem_hits) <= 3:
        return sorted(stem_hits)
    return []


def _edge_dict_to_model(d: Mapping[str, Any]) -> UnifiedImpactEdge:
    attrs = dict(d.get("attributes") or {})
    return UnifiedImpactEdge(
        source=str(d["source"]),
        target=str(d["target"]),
        relationship=str(d["relationship"]),
        confidence=float(d.get("confidence", 1.0)),
        tier=str(d.get("tier", ConfidenceTier.CONFIRMED_DIRECT.value)),
        severity=str(d.get("severity", ImpactSeverity.MEDIUM.value)),
        evidence=str(d.get("evidence", "")),
        classification=str(d.get("classification", "")),
        hop_distance=int(d.get("hop_distance", 1)),
        resolution_evidence=str(d.get("resolution_evidence", ResolutionEvidence.STATIC_RESOLVED.value)),
        attributes=attrs,
    )


def _normalize_edge_dict_for_compare(d: Mapping[str, Any]) -> dict[str, Any]:
    attrs = dict(d.get("attributes") or {})
    is_cond = bool(d.get("is_conditional", False))
    # store.stage_edge persists `is_conditional: True` inside attributes when edge.is_conditional is True.
    if is_cond:
        attrs.pop("is_conditional", None)
    return {
        "source": str(d.get("source", "")),
        "target": str(d.get("target", "")),
        "relationship": str(d.get("relationship", "")),
        "confidence": round(float(d.get("confidence", 1.0)), 6),
        "tier": str(d.get("tier", "")),
        "severity": str(d.get("severity", "")),
        "evidence": str(d.get("evidence", "")),
        "classification": str(d.get("classification", "")),
        "hop_distance": int(d.get("hop_distance", 1)),
        "resolution_evidence": str(d.get("resolution_evidence", "")),
        "is_conditional": is_cond,
        "attributes": attrs,
    }


def _query_affected_by_change(
    q_spec: ShadowQuerySpec,
    base_snapshot: Optional[ShadowQuerySnapshotRecord],
    base_edges: Sequence[UnifiedImpactEdge],
    dirty_and_invalidated: set[str],
    all_dirty_files: set[str],
    added_files: set[str],
    removed_files: set[str],
    captured_buffers: Mapping[str, bytes],
) -> bool:
    """Conservatively determine whether a cached shadow query snapshot MUST re-run production adapters."""
    if base_snapshot is None:
        return True
    if any(f in dirty_and_invalidated for f in q_spec.files):
        return True

    scope_files: set[str] = set(q_spec.files)
    for ent in base_snapshot.entities:
        p = _norm_rel_path(str(ent.get("path", "")))
        if p:
            scope_files.add(p)
    edge_ids = set(base_snapshot.metadata.get("edge_ids", []))
    for e in base_edges:
        for ep in (e.source, e.target):
            if ep.startswith("file:"):
                scope_files.add(_norm_rel_path(ep[len("file:") :]))
            elif "@" in ep:
                scope_files.add(_norm_rel_path(ep.rsplit("@", 1)[-1]))
    for item in base_snapshot.unresolved_callsites:
        if isinstance(item, Mapping) and item.get("file"):
            scope_files.add(_norm_rel_path(str(item["file"])))

    if scope_files & (dirty_and_invalidated | added_files | removed_files):
        return True

    # Conservative identifier-boundary lexical check for newly added/edited files not previously importing q.files
    _GENERIC_STEMS = {"__init__", "index", "mod", "lib", "main"}
    tokens: set[str] = {t for t in q_spec.symbols if len(t) >= 2}
    tokens.update(t for t in base_snapshot.impacted_code.get("symbols_analyzed", []) if len(t) >= 2)
    for f in q_spec.files:
        p = Path(f)
        if p.stem and p.stem not in _GENERIC_STEMS and len(p.stem) >= 3:
            tokens.add(p.stem)
        if p.parent.name and p.parent.name not in ("src", "lib", "pkg", "cmd", "app", "test", "tests") and len(p.parent.name) >= 3:
            tokens.add(p.parent.name)

    candidate_changed = all_dirty_files | added_files | dirty_and_invalidated
    if not q_spec.symbols and candidate_changed:
        target_langs = {PRODUCTION_SHADOW_EXTENSIONS.get(Path(f).suffix.lower()) for f in q_spec.files}
        for ch in candidate_changed:
            if PRODUCTION_SHADOW_EXTENSIONS.get(Path(ch).suffix.lower()) in target_langs:
                return True
    if not tokens:
        return False
    tok_pat = re.compile(r"\b(?:" + "|".join(re.escape(t) for t in sorted(tokens)) + r")\b")
    for ch in candidate_changed:
        raw = captured_buffers.get(ch)
        if raw is None:
            continue
        text = raw.decode("utf-8", errors="replace")
        if tok_pat.search(text):
            return True
    return False


# ---------------------------------------------------------------------------
# ProductionShadowBridge
# ---------------------------------------------------------------------------


class ProductionShadowBridge:
    """Isolated shadow indexer driving the unmodified 11-language production adapter stack."""

    def __init__(
        self,
        store: SemanticIndexStore,
        *,
        provider_factory: Optional[Callable[[], ImpactProvider]] = None,
        auto_quarantine_legacy_schema: bool = True,
    ) -> None:
        self.store = store
        self._discoverer = _ShadowFileDiscoverer()
        self._provider_factory = provider_factory
        self.auto_quarantine_legacy_schema = auto_quarantine_legacy_schema

    def _ensure_store_initialized(self) -> Optional[RecoveryReport]:
        try:
            return self.store.initialize()
        except SchemaMismatchError:
            if not self.auto_quarantine_legacy_schema:
                raise
            return self.store.initialize(quarantine_and_reset_on_corruption=True)

    def _make_provider(self) -> ImpactProvider:
        if self._provider_factory is not None:
            return self._provider_factory()
        return CodeImpactProvider()

    def build_full(
        self,
        workspace_root: Path | str,
        queries: Sequence[ShadowQuerySpec],
        *,
        overlay_buffers: Optional[Mapping[str, str | bytes]] = None,
        generated_paths: Sequence[str] = (),
        config: Optional[ConfigFingerprint] = None,
        allow_non_git_walk: bool = False,
        fail_on_truncation: bool = False,
        expected_active_generation_id: Optional[str] = None,
        use_explicit_expected_active: bool = False,
        mode_label: str = "full",
        reason: str = "PRODUCTION_SHADOW_FULL_BUILD",
        on_stage_hook: Optional[Callable[[str], None]] = None,
        fault_inject_stage: Optional[str] = None,
        replace_retired: bool = True,
        store_snapshots: bool = True,
        explicit_covered_files: Sequence[str] = (),
        coverage_certificate_meta: Optional[Mapping[str, Any]] = None,
        extra_scan_count: int = 0,
        extra_queried_targets: Sequence[tuple[tuple[str, ...], tuple[str, ...]]] = (),
    ) -> ProductionShadowBuildResult:
        """Execute cold production adapters across all queries and publish atomically."""
        t0 = time.perf_counter()
        _validate_target_queries(queries)
        root = Path(workspace_root).resolve()
        ws_id = canonical_workspace_id(root)
        frozen_overlays = _normalize_overlay_copy(overlay_buffers)

        all_files = self._discoverer.discover_workspace_files(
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
        snap_hash = snap.digest()
        cfg_hash = cfg.digest()
        gen_id = compute_generation_id(ws_id, snap, cfg)

        init_recovery = self._ensure_store_initialized()
        if init_recovery is not None and init_recovery.fallback_to_cold and reason == "PRODUCTION_SHADOW_FULL_BUILD":
            reason = "SCHEMA_VERSION_MISMATCH_COLD_REBUILD"
        _persist_config_metadata(self.store, cfg, cfg_hash)

        if fault_inject_stage == "before_analyze":
            raise RuntimeError("Injected fault before production adapter execution")

        # Execute production adapters cleanly (isolated overlay workspace only when overlays non-empty)
        t_exec0 = time.perf_counter()
        per_query_outputs: list[tuple[ShadowQuerySpec, ProviderResult, UnifiedImpactReport, list[ImpactedEntity]]] = []
        if frozen_overlays:
            with TemporaryDirectory(prefix="pi_shadow_overlay_") as tmp_dir:
                analysis_root = _materialize_overlay_workspace(root, captured_buffers, Path(tmp_dir))
                for q in queries:
                    prov_res, report, rec_ents = _execute_production_query(
                        analysis_root, q, code_provider=self._make_provider()
                    )
                    _assert_provider_healthy(prov_res, report, fail_on_truncation=fail_on_truncation)
                    per_query_outputs.append((q, prov_res, report, rec_ents))
        else:
            for q in queries:
                prov_res, report, rec_ents = _execute_production_query(
                    root, q, code_provider=self._make_provider()
                )
                _assert_provider_healthy(prov_res, report, fail_on_truncation=fail_on_truncation)
                per_query_outputs.append((q, prov_res, report, rec_ents))
        adapter_exec_ms = (time.perf_counter() - t_exec0) * 1000.0

        # Assemble unique generation records cleanly
        file_records = self._build_file_records(all_files, captured_hashes)
        file_set = {f.rel_path for f in file_records}
        staged_symbols, staged_edges_list, edge_models_by_query, snapshot_inputs = self._collect_generation_artifacts(
            file_set=file_set,
            per_query_outputs=per_query_outputs,
        )
        symbol_to_file = {s.symbol_uid: s.rel_path for s in staged_symbols.values()}
        deps = _extract_polyglot_dependencies(
            all_files=all_files,
            captured_buffers=captured_buffers,
            edges=[item[0] for item in staged_edges_list],
            generated_paths=generated_paths,
            symbol_to_file=symbol_to_file,
        )
        deps = _merge_unedged_heuristic_dependencies(deps, per_query_outputs, file_set)

        session_kwargs: dict[str, Any] = {
            "generation_id": gen_id,
            "workspace_id": ws_id,
            "source_snapshot_hash": snap_hash,
            "config_fingerprint": cfg_hash,
            "strict_referential_integrity": True,
            "replace_retired": replace_retired,
            "build_reason": reason,
        }
        if use_explicit_expected_active:
            session_kwargs["expected_active_generation_id"] = expected_active_generation_id

        with self.store.open_build_session(**session_kwargs) as session:
            for fr in file_records:
                session.stage_file(fr)
            for sym in sorted(staged_symbols.values(), key=lambda x: x.symbol_uid):
                session.stage_symbol(sym)
            edge_id_by_key: dict[tuple[str, str, str], str] = {}
            for edge_model, prov in staged_edges_list:
                eid = session.stage_edge(edge_model, provenance=prov)
                edge_id_by_key[(edge_model.source, edge_model.target, edge_model.relationship)] = eid
            for d in deps:
                session.stage_dependency(d)
            if store_snapshots:
                for q_spec, prov_res, report, rec_ents in per_query_outputs:
                    q_key = q_spec.canonical_key()
                    q_eids = [edge_id_by_key[k] for k in edge_models_by_query[q_key]]
                    snap_rec = self._to_snapshot_record(q_spec, prov_res, report, rec_ents, q_eids)
                    session.stage_shadow_query(snap_rec)
            cov_rec = self._compute_coverage_record(
                file_records=file_records,
                queries=queries,
                per_query_outputs=per_query_outputs,
                explicit_covered_files=explicit_covered_files,
                coverage_certificate_meta=coverage_certificate_meta,
            )
            session.stage_coverage(cov_rec)

            t_pub0 = time.perf_counter()
            session.validate()
            if on_stage_hook is not None:
                on_stage_hook("before_publish")
            if fault_inject_stage == "before_publish":
                raise RuntimeError("Injected fault before atomic shadow publication")
            _verify_live_snapshot_consistency(
                root=root,
                extractor=self._discoverer,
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

        all_queried_log = tuple(extra_queried_targets) + tuple((q.files, q.symbols) for q in queries)
        return ProductionShadowBuildResult(
            generation_id=gen_id,
            base_generation_id=None,
            mode=mode_label,
            reason=reason,
            queries_indexed=tuple(q.canonical_key() for q in queries),
            files_total=len(file_records),
            files_reused=0,
            files_rebuilt=len(file_records),
            dirty_files=tuple(all_files),
            transitively_invalidated_files=(),
            symbols_reused=0,
            symbols_rebuilt=len(staged_symbols),
            edges_reused=0,
            edges_rebuilt=len(staged_edges_list),
            queries_reused=0,
            queries_rebuilt=len(queries),
            total_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            publish_ms=round(pub_ms, 3),
            db_footprint_bytes=self.store.db_footprint_bytes(),
            peak_rss_mb=_peak_rss_mb(),
            source_snapshot_hash=snap_hash,
            config_fingerprint=cfg_hash,
            production_scan_count=len(queries) + int(extra_scan_count),
            queried_targets_log=all_queried_log,
            pre_fanout_discovery_scans=int(extra_scan_count),
            adapter_execution_ms=round(adapter_exec_ms, 3),
        )

    def build_incremental(
        self,
        workspace_root: Path | str,
        queries: Sequence[ShadowQuerySpec],
        *,
        overlay_buffers: Optional[Mapping[str, str | bytes]] = None,
        generated_paths: Sequence[str] = (),
        config: Optional[ConfigFingerprint] = None,
        allow_non_git_walk: bool = False,
        fail_on_truncation: bool = False,
        cold_fallback_on_error: bool = True,
        fault_inject_stage: Optional[str] = None,
        max_snapshot_retries: int = 0,
        on_stage_hook: Optional[Callable[[str], None]] = None,
    ) -> ProductionShadowBuildResult:
        """Incrementally update shadow index reusing valid unchanged records/queries, or fail closed to full rebuild."""
        last_err: Optional[SnapshotStaleError] = None
        for attempt in range(max(0, int(max_snapshot_retries)) + 1):
            try:
                return self._build_incremental_once(
                    workspace_root,
                    queries,
                    overlay_buffers=overlay_buffers,
                    generated_paths=generated_paths,
                    config=config,
                    allow_non_git_walk=allow_non_git_walk,
                    fail_on_truncation=fail_on_truncation,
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
        queries: Sequence[ShadowQuerySpec],
        *,
        overlay_buffers: Optional[Mapping[str, str | bytes]] = None,
        generated_paths: Sequence[str] = (),
        config: Optional[ConfigFingerprint] = None,
        allow_non_git_walk: bool = False,
        fail_on_truncation: bool = False,
        cold_fallback_on_error: bool = True,
        fault_inject_stage: Optional[str] = None,
        on_stage_hook: Optional[Callable[[str], None]] = None,
    ) -> ProductionShadowBuildResult:
        t0 = time.perf_counter()
        _validate_target_queries(queries)
        root = Path(workspace_root).resolve()
        ws_id = canonical_workspace_id(root)
        frozen_overlays = _normalize_overlay_copy(overlay_buffers)

        all_files = self._discoverer.discover_workspace_files(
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
        snap_hash = snap.digest()
        cfg_hash = cfg.digest()
        target_gen_id = compute_generation_id(ws_id, snap, cfg)

        init_recovery = self._ensure_store_initialized()
        _persist_config_metadata(self.store, cfg, cfg_hash)
        if init_recovery is not None and init_recovery.fallback_to_cold:
            if not cold_fallback_on_error:
                raise SchemaMismatchError("Legacy/incompatible schema requires cold rebuild")
            return self.build_full(
                root,
                queries,
                overlay_buffers=frozen_overlays,
                generated_paths=generated_paths,
                config=cfg,
                allow_non_git_walk=allow_non_git_walk,
                fail_on_truncation=fail_on_truncation,
                mode_label="fallback_full",
                reason="SCHEMA_VERSION_MISMATCH_COLD_REBUILD",
                on_stage_hook=on_stage_hook,
            )

        try:
            with self.store.open_pinned_read_session(ws_id) as reader:
                base_gen = reader.generation
                base_files = reader.get_files()
                base_coverage = reader.get_coverage()
                base_symbols = reader.get_symbols()
                base_edge_records = reader.get_edge_records()
                base_deps = reader.get_dependencies()
                base_queries = {sq.query_key: sq for sq in reader.get_shadow_queries()}
        except (GenerationNotFoundError, GenerationIntegrityError) as exc:
            if not cold_fallback_on_error:
                raise
            return self.build_full(
                root,
                queries,
                overlay_buffers=frozen_overlays,
                generated_paths=generated_paths,
                config=cfg,
                allow_non_git_walk=allow_non_git_walk,
                fail_on_truncation=fail_on_truncation,
                mode_label="fallback_full",
                reason=f"NO_VALID_BASE_GENERATION:{exc}",
                on_stage_hook=on_stage_hook,
            )

        requested_keys = [q.canonical_key() for q in queries]
        if (
            base_gen.generation_id == target_gen_id
            and base_gen.source_snapshot_hash == snap_hash
            and base_gen.config_fingerprint == cfg_hash
            and all(k in base_queries for k in requested_keys)
        ):
            return ProductionShadowBuildResult(
                generation_id=base_gen.generation_id,
                base_generation_id=base_gen.generation_id,
                mode="reused_active",
                reason="ACTIVE_GENERATION_MATCHES_SNAPSHOT",
                queries_indexed=tuple(requested_keys),
                files_total=len(base_files),
                files_reused=len(base_files),
                files_rebuilt=0,
                dirty_files=(),
                transitively_invalidated_files=(),
                symbols_reused=len(base_symbols),
                symbols_rebuilt=0,
                edges_reused=len(base_edge_records),
                edges_rebuilt=0,
                queries_reused=len(queries),
                queries_rebuilt=0,
                total_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                publish_ms=0.0,
                db_footprint_bytes=self.store.db_footprint_bytes(),
                peak_rss_mb=_peak_rss_mb(),
                source_snapshot_hash=snap_hash,
                config_fingerprint=cfg_hash,
            )

        base_cfg, base_cfg_status = load_and_verify_config_metadata(self.store, base_gen.config_fingerprint)
        cfg_changed = base_gen.config_fingerprint != cfg_hash
        if base_cfg is None or base_cfg_status != "OK" or cfg_changed:
            if not cold_fallback_on_error:
                raise GenerationIntegrityError(
                    f"Config change or unverified base config ({base_cfg_status}) requires full shadow rebuild"
                )
            return self.build_full(
                root,
                queries,
                overlay_buffers=frozen_overlays,
                generated_paths=generated_paths,
                config=cfg,
                allow_non_git_walk=allow_non_git_walk,
                fail_on_truncation=fail_on_truncation,
                expected_active_generation_id=base_gen.generation_id,
                use_explicit_expected_active=True,
                mode_label="fallback_full",
                reason="CONFIG_FINGERPRINT_CHANGED" if cfg_changed else f"BASE_CONFIG_{base_cfg_status}",
                on_stage_hook=on_stage_hook,
            )

        base_hashes = {f.rel_path: f.content_sha256 for f in base_files}
        diff_report = compute_source_diff(
            base_file_hashes=base_hashes,
            current_file_hashes=captured_hashes,
            current_snapshot=snap,
            base_config_fingerprint_hash=base_gen.config_fingerprint,
            current_config=cfg,
            base_config=base_cfg,
            generated_paths=generated_paths,
        )
        closure = compute_reverse_invalidation_closure(
            diff=diff_report,
            base_files=[f.rel_path for f in base_files],
            current_files=all_files,
            base_symbols=base_symbols,
            base_dependencies=base_deps,
            base_edges=[e for _, e, _ in base_edge_records],
        )
        if closure.requires_full_rebuild:
            if not cold_fallback_on_error:
                raise GenerationIntegrityError(f"Full rebuild required: {closure.reason}")
            return self.build_full(
                root,
                queries,
                overlay_buffers=frozen_overlays,
                generated_paths=generated_paths,
                config=cfg,
                allow_non_git_walk=allow_non_git_walk,
                fail_on_truncation=fail_on_truncation,
                expected_active_generation_id=base_gen.generation_id,
                use_explicit_expected_active=True,
                mode_label="fallback_full",
                reason=closure.reason,
                on_stage_hook=on_stage_hook,
            )

        dirty_set = set(closure.rebuild_files) | set(closure.dirty_files) | set(closure.transitively_invalidated_files)
        all_dirty = set(diff_report.all_dirty_files)
        added_set = set(diff_report.added_files)
        removed_set = set(diff_report.deleted_files)
        base_edges_by_id = {eid: edge for eid, edge, _ in base_edge_records}
        base_edges_by_eid_prov = {eid: prov for eid, _, prov in base_edge_records}

        # Partition queries into clean-reusable vs dirty requiring production adapter re-execution
        clean_queries: list[ShadowQuerySpec] = []
        dirty_queries: list[ShadowQuerySpec] = []
        for q in queries:
            q_key = q.canonical_key()
            b_snap = base_queries.get(q_key)
            q_edges = (
                [base_edges_by_id[eid] for eid in b_snap.metadata.get("edge_ids", []) if eid in base_edges_by_id]
                if b_snap is not None
                else []
            )
            if _query_affected_by_change(
                q, b_snap, q_edges, dirty_set, all_dirty, added_set, removed_set, captured_buffers
            ):
                dirty_queries.append(q)
            else:
                clean_queries.append(q)

        # Re-execute only dirty queries through unmodified production adapters
        per_query_rebuilt: list[tuple[ShadowQuerySpec, ProviderResult, UnifiedImpactReport, list[ImpactedEntity]]] = []
        if dirty_queries:
            if frozen_overlays:
                with TemporaryDirectory(prefix="pi_shadow_inc_") as tmp_dir:
                    analysis_root = _materialize_overlay_workspace(root, captured_buffers, Path(tmp_dir))
                    for q in dirty_queries:
                        prov_res, report, rec_ents = _execute_production_query(
                            analysis_root, q, code_provider=self._make_provider()
                        )
                        _assert_provider_healthy(prov_res, report, fail_on_truncation=fail_on_truncation)
                        per_query_rebuilt.append((q, prov_res, report, rec_ents))
            else:
                for q in dirty_queries:
                    prov_res, report, rec_ents = _execute_production_query(
                        root, q, code_provider=self._make_provider()
                    )
                    _assert_provider_healthy(prov_res, report, fail_on_truncation=fail_on_truncation)
                    per_query_rebuilt.append((q, prov_res, report, rec_ents))

        # Assemble combined file records: reuse unchanged file records, rebuild dirty/new ones
        reused_file_map = {
            f.rel_path: f
            for f in base_files
            if f.rel_path in captured_hashes and f.rel_path not in dirty_set and f.content_sha256 == captured_hashes[f.rel_path]
        }
        all_file_set = set(all_files)
        rebuilt_files = [
            fr for fr in self._build_file_records(sorted(all_file_set - set(reused_file_map.keys())), captured_hashes)
        ]
        all_file_records = sorted([*reused_file_map.values(), *rebuilt_files], key=lambda f: f.rel_path)
        valid_files = {f.rel_path for f in all_file_records}

        # Collect symbols & edges from rebuilt queries plus carried-forward clean queries
        rebuilt_syms, rebuilt_edges_list, rebuilt_edge_keys_by_q, _ = self._collect_generation_artifacts(
            file_set=valid_files,
            per_query_outputs=per_query_rebuilt,
        )

        # Carry forward clean non-dirty symbols from base generation unless overwritten by rebuilt symbols
        base_sym_by_uid = {s.symbol_uid: s for s in base_symbols}
        carried_syms: dict[str, IndexedSymbolRecord] = {}
        for s in base_symbols:
            if s.symbol_uid not in rebuilt_syms and s.rel_path in reused_file_map and not s.metadata.get("synthetic_endpoint"):
                carried_syms[s.symbol_uid] = s

        # Ensure every clean query's referenced symbols and edges are preserved cleanly
        clean_snapshots: list[ShadowQuerySnapshotRecord] = []
        carried_edge_map: dict[tuple[str, str, str], tuple[UnifiedImpactEdge, dict[str, Any]]] = {}
        rebuilt_edge_map = {
            (e.source, e.target, e.relationship): (e, prov) for e, prov in rebuilt_edges_list
        }
        clean_edge_keys_by_q: dict[str, list[tuple[str, str, str]]] = {}
        for q in clean_queries:
            q_key = q.canonical_key()
            b_snap = base_queries[q_key]
            clean_snapshots.append(b_snap)
            # Re-retain entity symbols belonging to this clean query
            for ent_dict in b_snap.entities:
                uid = str(ent_dict.get("id", ""))
                if uid and uid not in rebuilt_syms and uid not in carried_syms and uid in base_sym_by_uid:
                    bs = base_sym_by_uid[uid]
                    if bs.rel_path in valid_files:
                        carried_syms[uid] = bs
            q_edge_keys: list[tuple[str, str, str]] = []
            for eid in b_snap.metadata.get("edge_ids", []):
                edge_m = base_edges_by_id.get(eid)
                if edge_m is None:
                    raise GenerationIntegrityError(f"Missing base edge {eid} referenced by clean snapshot {q_key}")
                ek = (edge_m.source, edge_m.target, edge_m.relationship)
                q_edge_keys.append(ek)
                if ek not in rebuilt_edge_map and ek not in carried_edge_map:
                    carried_edge_map[ek] = (edge_m, dict(base_edges_by_eid_prov.get(eid, {})))
                # Ensure synthetic endpoints for carried edges remain staged
                for ep in (edge_m.source, edge_m.target):
                    if ep not in rebuilt_syms and ep not in carried_syms and ep in base_sym_by_uid:
                        bs = base_sym_by_uid[ep]
                        if bs.rel_path in valid_files:
                            carried_syms[ep] = bs
            clean_edge_keys_by_q[q_key] = q_edge_keys

        # Extract dependencies for dirty/rebuilt files; carry forward unchanged file dependencies
        reused_deps = [d for d in base_deps if d.dependent_path in reused_file_map]
        rebuilt_file_paths = sorted(valid_files - set(reused_file_map.keys()))
        all_stage_edges = [*(item[0] for item in carried_edge_map.values()), *(item[0] for item in rebuilt_edges_list)]
        symbol_to_file = {
            **{uid: s.rel_path for uid, s in carried_syms.items()},
            **{uid: s.rel_path for uid, s in rebuilt_syms.items()},
        }
        fresh_deps_all = _extract_polyglot_dependencies(
            all_files=all_file_set_sorted(valid_files),
            captured_buffers=captured_buffers,
            edges=all_stage_edges,
            generated_paths=generated_paths,
            symbol_to_file=symbol_to_file,
        )
        rebuilt_deps = [d for d in fresh_deps_all if d.dependent_path not in reused_file_map]
        all_deps = sorted(
            [*reused_deps, *rebuilt_deps],
            key=lambda d: (d.dependent_path, d.dependency_target, d.dependency_kind),
        )

        # Deduplicate dependencies safely in case carried-forward and rebuilt overlap cleanly
        dedup_deps: dict[tuple[str, str, str], IndexedDependencyRecord] = {}
        for d in all_deps:
            dedup_deps[(d.dependent_path, d.dependency_target, d.dependency_kind)] = d

        if fault_inject_stage == "after_build_before_stage":
            raise RuntimeError("Injected fault before staging incremental shadow generation")

        try:
            with self.store.open_build_session(
                generation_id=target_gen_id,
                workspace_id=ws_id,
                source_snapshot_hash=snap_hash,
                config_fingerprint=cfg_hash,
                expected_active_generation_id=base_gen.generation_id,
                strict_referential_integrity=True,
                replace_retired=True,
                build_reason=f"INCREMENTAL_SHADOW:{closure.reason}",
            ) as session:
                for fr in all_file_records:
                    session.stage_file(fr)
                all_syms = {**carried_syms, **rebuilt_syms}
                for sym in sorted(all_syms.values(), key=lambda x: x.symbol_uid):
                    session.stage_symbol(sym)

                edge_id_by_key: dict[tuple[str, str, str], str] = {}
                for ek in sorted(carried_edge_map.keys()):
                    edge_m, prov = carried_edge_map[ek]
                    edge_id_by_key[ek] = session.stage_edge(edge_m, provenance=prov)
                for edge_m, prov in rebuilt_edges_list:
                    ek = (edge_m.source, edge_m.target, edge_m.relationship)
                    if ek not in edge_id_by_key:
                        edge_id_by_key[ek] = session.stage_edge(edge_m, provenance=prov)

                for d in dedup_deps.values():
                    session.stage_dependency(d)

                # Stage updated ShadowQuerySnapshotRecords preserving exact SQLite call_edge IDs
                for b_snap in clean_snapshots:
                    updated_eids = [edge_id_by_key[ek] for ek in clean_edge_keys_by_q[b_snap.query_key]]
                    updated_meta = dict(b_snap.metadata)
                    updated_meta["edge_ids"] = updated_eids
                    session.stage_shadow_query(
                        ShadowQuerySnapshotRecord(
                            query_key=b_snap.query_key,
                            target_files=b_snap.target_files,
                            target_symbols=b_snap.target_symbols,
                            provider_status=b_snap.provider_status,
                            answerability=b_snap.answerability,
                            is_partial=b_snap.is_partial,
                            truncated=b_snap.truncated,
                            risk_score=b_snap.risk_score,
                            risk_level=b_snap.risk_level,
                            entities=b_snap.entities,
                            impacted_code=b_snap.impacted_code,
                            unresolved_callsites=b_snap.unresolved_callsites,
                            warnings=b_snap.warnings,
                            resolution_distribution=b_snap.resolution_distribution,
                            metadata=updated_meta,
                        )
                    )
                for q_spec, prov_res, report, rec_ents in per_query_rebuilt:
                    q_key = q_spec.canonical_key()
                    q_eids = [edge_id_by_key[k] for k in rebuilt_edge_keys_by_q[q_key]]
                    session.stage_shadow_query(
                        self._to_snapshot_record(q_spec, prov_res, report, rec_ents, q_eids)
                    )

                clean_cov_files = (
                    [f for f in base_coverage.covered_files if f in reused_file_map]
                    if base_coverage is not None
                    else []
                )
                cov_rec = self._compute_coverage_record(
                    file_records=all_file_records,
                    queries=queries,
                    per_query_outputs=per_query_rebuilt,
                    explicit_covered_files=clean_cov_files,
                )
                session.stage_coverage(cov_rec)

                t_pub0 = time.perf_counter()
                session.validate()
                if on_stage_hook is not None:
                    on_stage_hook("before_publish")
                if fault_inject_stage == "before_publish":
                    raise RuntimeError("Injected fault before atomic incremental publication")

                _verify_live_snapshot_consistency(
                    root=root,
                    extractor=self._discoverer,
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
        except GenerationIntegrityError as exc:
            if not cold_fallback_on_error:
                raise
            logger.warning("Incremental shadow validation failed (%s); falling back to full rebuild", exc)
            return self.build_full(
                root,
                queries,
                overlay_buffers=frozen_overlays,
                generated_paths=generated_paths,
                config=cfg,
                allow_non_git_walk=allow_non_git_walk,
                fail_on_truncation=fail_on_truncation,
                expected_active_generation_id=base_gen.generation_id,
                use_explicit_expected_active=True,
                mode_label="fallback_full",
                reason=f"INCREMENTAL_VALIDATION_FALLBACK:{exc}",
                on_stage_hook=on_stage_hook,
            )

        return ProductionShadowBuildResult(
            generation_id=target_gen_id,
            base_generation_id=base_gen.generation_id,
            mode="incremental",
            reason=closure.reason,
            queries_indexed=tuple(requested_keys),
            files_total=len(all_file_records),
            files_reused=len(reused_file_map),
            files_rebuilt=len(rebuilt_files),
            dirty_files=closure.dirty_files,
            transitively_invalidated_files=closure.transitively_invalidated_files,
            symbols_reused=len(carried_syms),
            symbols_rebuilt=len(rebuilt_syms),
            edges_reused=len(carried_edge_map),
            edges_rebuilt=len(rebuilt_edges_list),
            queries_reused=len(clean_queries),
            queries_rebuilt=len(dirty_queries),
            total_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            publish_ms=round(pub_ms, 3),
            db_footprint_bytes=self.store.db_footprint_bytes(),
            peak_rss_mb=_peak_rss_mb(),
            source_snapshot_hash=snap_hash,
            config_fingerprint=cfg_hash,
            production_scan_count=len(dirty_queries),
            queried_targets_log=tuple((q.files, q.symbols) for q in dirty_queries),
        )

    @staticmethod
    def _build_file_records(
        files: Sequence[str],
        captured_hashes: Mapping[str, str],
    ) -> list[IndexedFileRecord]:
        records: list[IndexedFileRecord] = []
        for rel in sorted(files):
            lang = PRODUCTION_SHADOW_EXTENSIONS.get(Path(rel).suffix.lower(), "unknown")
            records.append(
                IndexedFileRecord(
                    rel_path=rel,
                    content_sha256=captured_hashes[rel],
                    language=lang,
                    is_test=_is_test_path(rel),
                    parse_status="OK",
                )
            )
        return records

    @staticmethod
    def _collect_generation_artifacts(
        *,
        file_set: set[str],
        per_query_outputs: Sequence[tuple[ShadowQuerySpec, ProviderResult, UnifiedImpactReport, list[ImpactedEntity]]],
    ) -> tuple[
        dict[str, IndexedSymbolRecord],
        list[tuple[UnifiedImpactEdge, dict[str, Any]]],
        dict[str, list[tuple[str, str, str]]],
        dict[str, ShadowQuerySnapshotRecord],
    ]:
        staged_symbols: dict[str, IndexedSymbolRecord] = {}
        staged_symbol_ranks: dict[str, int] = {}
        edges_by_key: dict[tuple[str, str, str], tuple[UnifiedImpactEdge, set[str], dict[str, Any]]] = {}
        edge_keys_by_query: dict[str, list[tuple[str, str, str]]] = {}

        for q_spec, _prov_res, report, rec_ents in per_query_outputs:
            q_key = q_spec.canonical_key()
            primary_file = next((f for f in q_spec.files if f in file_set), None)
            if primary_file is None:
                primary_file = next((_norm_rel_path(e.path) for e in rec_ents if e.path and _norm_rel_path(e.path) in file_set), None)

            rec_ent_by_id: dict[str, ImpactedEntity] = {e.id: e for e in rec_ents}
            req_syms = set(q_spec.symbols)
            ic_direct = set(report.impacted_code.get("direct_callers", ()))
            ic_tests = set(report.impacted_code.get("tests_affected", ()))
            ic_inv = set(report.impacted_code.get("invariant_tests", ()))
            ic_heur_by_key: dict[str, str] = {}
            for _h in report.impacted_code.get("heuristic_candidates", ()):
                _h_key = str(_h).split(" (", 1)[0]
                ic_heur_by_key[_h_key] = str(_h)

            for ent in rec_ents:
                norm_path = _norm_rel_path(ent.path) if ent.path else ""
                if norm_path in file_set:
                    bare_ent_name = ent.name.split("::")[-1].split(".")[-1]
                    is_target = ent.hop_distance == 0 or ent.classification in (
                        "target_definition",
                        "direct_definition",
                        "direct_target",
                    )
                    if is_target and len(req_syms) == 1 and (ent.name in req_syms or bare_ent_name in req_syms):
                        rank = 3
                    elif is_target:
                        rank = 2
                    else:
                        rank = 1
                    if rank > staged_symbol_ranks.get(ent.id, -1):
                        staged_symbol_ranks[ent.id] = rank
                        staged_symbols[ent.id] = IndexedSymbolRecord(
                            symbol_uid=ent.id,
                            rel_path=norm_path,
                            name=ent.name,
                            kind=ent.entity_type,
                            container=ent.metadata.get("container") or ent.metadata.get("class_name"),
                            line_start=_extract_line_start(ent.metadata),
                            is_exported=bool(ent.metadata.get("is_exported", False)),
                            metadata={
                                "classification": ent.classification,
                                "confidence": ent.confidence,
                                "tier": ent.tier,
                                "severity": ent.severity,
                                "resolution_evidence": ent.resolution_evidence,
                                "reason": ent.reason,
                                "evidence": ent.evidence,
                                "direct_or_transitive": ent.direct_or_transitive,
                                "hop_distance": ent.hop_distance,
                                "entity_metadata": ent.metadata,
                            },
                        )

            q_keys: list[tuple[str, str, str]] = []
            for edge_dict in report.graph_edges:
                edge_model = _edge_dict_to_model(edge_dict)
                ek = (edge_model.source, edge_model.target, edge_model.relationship)
                q_keys.append(ek)
                src_ent = rec_ent_by_id.get(edge_model.source)
                caller_bucket = "none"
                caller_display_label: Optional[str] = None
                if edge_model.source.startswith("symbol:") and "@" in edge_model.source:
                    _raw_s = edge_model.source[len("symbol:") :]
                    _s_lbl, _s_path = _raw_s.rsplit("@", 1)
                    _cands = [f"{_s_path}::{_s_lbl}"]
                    if "." in _s_lbl:
                        _cands.append(f"{_s_path}::{_s_lbl.rsplit('.', 1)[-1]}")
                    if "::" in _s_lbl:
                        _cands.append(f"{_s_path}::{_s_lbl.rsplit('::', 1)[-1]}")
                    for _cand in _cands:
                        if _cand in ic_inv:
                            caller_bucket = "invariant_tests"
                            caller_display_label = _cand.split("::", 1)[1]
                            break
                        if _cand in ic_tests:
                            caller_bucket = "tests_affected"
                            caller_display_label = _cand.split("::", 1)[1]
                            break
                        if _cand in ic_direct:
                            caller_bucket = "direct_caller"
                            caller_display_label = _cand.split("::", 1)[1]
                            break
                        if _cand in ic_heur_by_key:
                            caller_bucket = "heuristic_candidate"
                            caller_display_label = _cand.split("::", 1)[1]
                            break
                owner_file = _edge_owner_file(edge_model, {k: v.rel_path for k, v in staged_symbols.items()})
                src_anchor = owner_file if owner_file in file_set else primary_file
                tgt_anchor = primary_file if primary_file in file_set else owner_file
                has_synthetic_target = not ("@" in edge_model.target or edge_model.target.startswith("file:"))
                src_info: dict[str, Any]
                if src_ent is not None:
                    src_info = {
                        "emits_source_entity": True,
                        "any_sym_query": bool(q_spec.symbols),
                        "caller_bucket": caller_bucket,
                        "caller_label": caller_display_label,
                        "source_entity": {
                            "entity_type": src_ent.entity_type,
                            "name": src_ent.name,
                            "path": src_ent.path,
                            "confidence": src_ent.confidence,
                            "tier": src_ent.tier,
                            "severity": src_ent.severity,
                            "reason": src_ent.reason,
                            "evidence": src_ent.evidence,
                            "classification": src_ent.classification,
                            "direct_or_transitive": src_ent.direct_or_transitive,
                            "hop_distance": src_ent.hop_distance,
                            "resolution_evidence": src_ent.resolution_evidence,
                            "metadata": src_ent.metadata,
                        },
                    }
                else:
                    src_info = {
                        "emits_source_entity": False,
                        "any_sym_query": bool(q_spec.symbols),
                        "caller_bucket": caller_bucket,
                        "caller_label": caller_display_label,
                    }
                if has_synthetic_target and tgt_anchor is not None:
                    t_syms_list = sorted(q_spec.symbols) if q_spec.symbols else []
                    src_info["target_owners"] = {tgt_anchor: t_syms_list}
                if ek not in edges_by_key:
                    edges_by_key[ek] = (edge_model, {q_key}, src_info)
                else:
                    prev_model, prev_qset, prev_info = edges_by_key[ek]
                    prev_qset.add(q_key)
                    # Merge per-file synthetic target owners without clobbering across distinct target files
                    merged_owners: dict[str, list[str]] = {
                        k: list(v) for k, v in (prev_info.get("target_owners") or {}).items()
                    }
                    for fk, syms_v in (src_info.get("target_owners") or {}).items():
                        cur_set = set(merged_owners.get(fk) or ()) | set(syms_v)
                        merged_owners[fk] = sorted(cur_set)
                    if src_info.get("any_sym_query") and not prev_info.get("any_sym_query"):
                        merged_info = dict(src_info)
                        if merged_owners:
                            merged_info["target_owners"] = merged_owners
                        edges_by_key[ek] = (edge_model, prev_qset, merged_info)
                    else:
                        if src_info.get("any_sym_query"):
                            prev_info["any_sym_query"] = True
                        if src_info.get("emits_source_entity") and not prev_info.get("emits_source_entity"):
                            prev_info.update(
                                {k: v for k, v in src_info.items() if k != "target_owners"}
                            )
                        elif src_info.get("caller_bucket") != "none" and prev_info.get("caller_bucket") == "none":
                            prev_info["caller_bucket"] = src_info["caller_bucket"]
                            prev_info["caller_label"] = src_info.get("caller_label")
                        if merged_owners:
                            prev_info["target_owners"] = merged_owners

                # Anchor non-file/contract/unresolved endpoints AND edge-target-only declarations cleanly
                for is_target_ep, ep in ((False, edge_model.source), (True, edge_model.target)):
                    if ep in staged_symbols:
                        continue
                    if ep.startswith("file:"):
                        continue
                    if ep.startswith("symbol:") and "@" in ep:
                        if is_target_ep:
                            ep_raw = ep[len("symbol:") :]
                            ep_lbl, ep_path = ep_raw.rsplit("@", 1)
                            norm_ep_path = _norm_rel_path(ep_path)
                            if norm_ep_path in file_set:
                                staged_symbol_ranks[ep] = 0
                                staged_symbols[ep] = IndexedSymbolRecord(
                                    symbol_uid=ep,
                                    rel_path=norm_ep_path,
                                    name=ep_lbl,
                                    kind="symbol",
                                    line_start=1,
                                    is_exported=False,
                                    metadata={
                                        "classification": "target_definition",
                                        "hop_distance": 0,
                                        "emits_target_entity": False,
                                    },
                                )
                        continue
                    anchor_file = tgt_anchor if is_target_ep else src_anchor
                    if anchor_file is not None:
                        ep_name = ep.split(":", 1)[-1]
                        staged_symbol_ranks[ep] = 0
                        staged_symbols[ep] = IndexedSymbolRecord(
                            symbol_uid=ep,
                            rel_path=anchor_file,
                            name=ep_name,
                            kind="synthetic_endpoint",
                            line_start=1,
                            is_exported=False,
                            metadata={"synthetic_endpoint": True},
                        )

            edge_keys_by_query[q_key] = q_keys

        ordered_edges: list[tuple[UnifiedImpactEdge, dict[str, Any]]] = []
        for ek in sorted(edges_by_key.keys()):
            edge_model, qset, src_info = edges_by_key[ek]
            whole_only = not bool(src_info.pop("any_sym_query", True))
            prov = {
                "query_keys": sorted(qset),
                "tier": edge_model.tier,
                "resolution_evidence": edge_model.resolution_evidence,
                "whole_file_only": whole_only,
                **src_info,
            }
            ordered_edges.append((edge_model, prov))

        return staged_symbols, ordered_edges, edge_keys_by_query, {}

    @staticmethod
    def _compute_coverage_record(
        *,
        file_records: Sequence[IndexedFileRecord],
        queries: Sequence[ShadowQuerySpec],
        per_query_outputs: Sequence[tuple[ShadowQuerySpec, ProviderResult, UnifiedImpactReport, list[ImpactedEntity]]],
        explicit_covered_files: Sequence[str] = (),
        coverage_certificate_meta: Optional[Mapping[str, Any]] = None,
    ) -> IndexCoverageRecord:
        cert_extra = dict(coverage_certificate_meta or {})
        fanout_truncated = {_norm_rel_path(f) for f in (cert_extra.get("fanout_truncated_files") or ())}
        analyzed_by_file: dict[str, set[str]] = {}
        whole_file_queried: set[str] = set()
        for q in queries:
            if q.argument_filter is not None:
                continue
            if not q.symbols:
                for f in q.files:
                    whole_file_queried.add(_norm_rel_path(f))
            else:
                for f in q.files:
                    analyzed_by_file.setdefault(_norm_rel_path(f), set()).update(q.symbols)

        explicit_set = {_norm_rel_path(f) for f in explicit_covered_files}
        # FILE_SCOPED requires verified full-symbol fanout; truncated or non-fanned files stay QUERY_SCOPED only
        clean_covered_files = {
            f
            for f in explicit_set
            if f not in fanout_truncated
        }
        all_source_files = {f.rel_path for f in file_records}
        is_trunc = any(rep.truncated for _, _, rep, _ in per_query_outputs)
        has_partial = any(
            (prov.status != ProviderStatus.SUCCESS.value) or bool(rep.providers_failed)
            for _, prov, rep, _ in per_query_outputs
        )
        if all_source_files and all_source_files <= clean_covered_files and not is_trunc and not has_partial and not fanout_truncated:
            level = IndexCompletenessLevel.REPOSITORY_COMPLETE.value
        elif clean_covered_files:
            level = IndexCompletenessLevel.FILE_SCOPED.value
        else:
            level = IndexCompletenessLevel.QUERY_SCOPED.value

        dyn_files: set[str] = set()
        for q_spec, _prov_res, rep, _ents in per_query_outputs:
            edge_srcs = {str(ed.get("source", "")) for ed in rep.graph_edges}
            has_unedged_caller = any(
                ent.hop_distance > 0 and ent.id not in edge_srcs
                for ent in _ents
            )
            has_gap = bool(rep.unresolved_callsites) or rep.answerability != "COMPLETE" or has_unedged_caller
            if has_gap and q_spec.symbols:
                for tf in q_spec.files:
                    ntf = _norm_rel_path(tf)
                    for sym in q_spec.symbols:
                        dyn_files.add(f"{ntf}::{sym}")
            elif has_gap:
                for tf in q_spec.files:
                    dyn_files.add(_norm_rel_path(tf))
            for item in rep.unresolved_callsites:
                if isinstance(item, Mapping) and item.get("file"):
                    dyn_files.add(_norm_rel_path(str(item["file"])))

        covered_targets = tuple((q.files, q.symbols, q.argument_filter) for q in queries)
        langs = tuple(sorted({f.language for f in file_records if f.language != "unknown"}))
        # Build explicit certificate metadata only when `coverage_certificate_meta` was requested (or fanout ran)
        meta_payload: dict[str, Any] = {}
        if coverage_certificate_meta is not None or explicit_set:
            zero_ref_map = {
                _norm_rel_path(k): sorted(set(v))
                for k, v in (cert_extra.get("zero_external_ref_symbols_by_file") or {}).items()
            }
            analyzed_serialized = {
                k: sorted(v) for k, v in sorted(analyzed_by_file.items())
            }
            meta_payload = {
                "coverage_certificate_version": "12b4a1.v1",
                "analyzed_symbols_by_file": analyzed_serialized,
                "zero_external_ref_symbols_by_file": zero_ref_map,
                "whole_file_queried_files": sorted(whole_file_queried),
                "fanout_truncated_files": sorted(fanout_truncated),
                "discovered_candidates_count_by_file": dict(cert_extra.get("discovered_candidates_count_by_file") or {}),
                "scanned_workspace_files_count": len(file_records),
                "excluded_dirs_configured": sorted(SHADOW_EXCLUDED_DIRS),
                "external_callers_enumerated": bool(
                    clean_covered_files and not has_partial and not is_trunc and not fanout_truncated
                ),
                "supports_unqueried_targets": False,
                "precomputed_target_fanout_used": bool(analyzed_serialized),
                "complete_relationship_kinds": [
                    EdgeRelationship.CALLS.value,
                    EdgeRelationship.CALLS_DIRECT.value,
                    EdgeRelationship.COVERS_TEST.value,
                    EdgeRelationship.DISPATCHES_INDIRECT.value,
                    EdgeRelationship.EXPOSES_PACKAGE.value,
                    EdgeRelationship.DECLARES_METHOD.value,
                    EdgeRelationship.CONNECTS_TO.value,
                    EdgeRelationship.IMPLEMENTS.value,
                    EdgeRelationship.REFERENCES_TYPE.value,
                ],
                "incomplete_provider_layers": [
                    "impacted_services",
                    "impacted_routes",
                    "impacted_databases",
                    "impacted_docs",
                ],
            }
        return IndexCoverageRecord(
            completeness_level=level,
            covered_files=tuple(sorted(clean_covered_files)),
            covered_targets=covered_targets,
            languages_covered=langs,
            is_truncated=is_trunc,
            has_partial_provider=has_partial,
            dynamic_gap_files=tuple(sorted(dyn_files)),
            metadata=meta_payload,
        )

    def build_file_scoped(
        self,
        workspace_root: Path | str,
        target_files: Sequence[str],
        *,
        include_per_symbol_fanout: bool = True,
        store_snapshots: bool = False,
        overlay_buffers: Optional[Mapping[str, str | bytes]] = None,
        generated_paths: Sequence[str] = (),
        config: Optional[ConfigFingerprint] = None,
        allow_non_git_walk: bool = False,
        max_symbols_per_file: int = 300,
        indexing_max_entities: int = 5000,
        indexing_max_edges: int = 5000,
    ) -> ProductionShadowBuildResult:
        """Build a FILE_SCOPED relational generation covering whole-file & per-symbol edges cleanly."""
        root = Path(workspace_root).resolve()
        norm_targets = sorted({_norm_rel_path(f) for f in target_files if f})
        if not norm_targets:
            raise SemanticIndexError("build_file_scoped requires at least one target file")

        frozen_overlays = _normalize_overlay_copy(overlay_buffers)
        queries: list[ShadowQuerySpec] = []
        seen_specs: set[tuple[tuple[str, ...], tuple[str, ...]]] = set()
        extra_scans = 0
        extra_queried_targets: list[tuple[tuple[str, ...], tuple[str, ...]]] = []
        fanout_truncated_files: set[str] = set()
        zero_ref_by_file: dict[str, list[str]] = {}
        discovered_counts: dict[str, int] = {}

        def _add_spec(fs: tuple[str, ...], syms: tuple[str, ...]) -> None:
            k = (fs, syms)
            if k not in seen_specs:
                seen_specs.add(k)
                queries.append(
                    ShadowQuerySpec(
                        files=fs,
                        symbols=syms,
                        max_entities=indexing_max_entities,
                        max_edges=indexing_max_edges,
                    )
                )

        for tf in norm_targets:
            _add_spec((tf,), ())

        if not include_per_symbol_fanout:
            fanout_truncated_files.update(norm_targets)
        else:
            for tf in norm_targets:
                whole_q = ShadowQuerySpec(
                    files=(tf,),
                    symbols=(),
                    max_entities=indexing_max_entities,
                    max_edges=indexing_max_edges,
                )
                extra_scans += 1
                extra_queried_targets.append((whole_q.files, whole_q.symbols))
                if frozen_overlays:
                    all_files = self._discoverer.discover_workspace_files(
                        root, overlay_buffers=frozen_overlays, generated_paths=generated_paths
                    )
                    bufs, _ = _capture_immutable_buffers(root, all_files, frozen_overlays)
                    with TemporaryDirectory(prefix="pi_shadow_fanout_") as tmp_dir:
                        aroot = _materialize_overlay_workspace(root, bufs, Path(tmp_dir))
                        _, rep, rec_ents = _execute_production_query(aroot, whole_q, code_provider=self._make_provider())
                else:
                    _, rep, rec_ents = _execute_production_query(root, whole_q, code_provider=self._make_provider())
                discovered_syms: list[str] = [
                    s
                    for s in rep.impacted_code.get("symbols_analyzed", [])
                    if _VALID_SYMBOL_IDENT_RE.match(s) and s not in _DECL_SKIP_KEYWORDS
                ]
                for ent in rec_ents:
                    if _norm_rel_path(ent.path) == tf and ent.classification == "target_definition" and ent.name:
                        bare = ent.name.split("::")[-1].split(".")[-1]
                        if bare and _VALID_SYMBOL_IDENT_RE.match(bare) and bare not in _DECL_SKIP_KEYWORDS and bare not in discovered_syms:
                            discovered_syms.append(bare)
                # Batch-verify syntactic declaration candidates before single-symbol fanout
                src_bytes: Optional[bytes] = None
                if frozen_overlays and tf in frozen_overlays:
                    src_bytes = frozen_overlays[tf]
                elif (root / tf).is_file():
                    try:
                        src_bytes = (root / tf).read_bytes()
                    except OSError:
                        src_bytes = None
                extra_verified: list[str] = []
                extra_cands_truncated = False
                if src_bytes is not None:
                    extra_cands = [
                        c
                        for c in _extract_file_symbol_candidates(
                            src_bytes.decode("utf-8", errors="ignore"),
                            Path(tf).suffix,
                        )
                        if c not in discovered_syms and _VALID_SYMBOL_IDENT_RE.match(c)
                    ]
                    if len(extra_cands) > 150:
                        extra_cands_truncated = True
                    if extra_cands:
                        batch_q = ShadowQuerySpec(
                            files=(tf,),
                            symbols=tuple(extra_cands[:150]),
                            max_entities=indexing_max_entities,
                            max_edges=indexing_max_edges,
                        )
                        extra_scans += 1
                        extra_queried_targets.append((batch_q.files, batch_q.symbols))
                        if frozen_overlays:
                            with TemporaryDirectory(prefix="pi_shadow_batch_") as tmp_dir2:
                                aroot2 = _materialize_overlay_workspace(root, bufs, Path(tmp_dir2))
                                _, brep, bents = _execute_production_query(aroot2, batch_q, code_provider=self._make_provider())
                        else:
                            _, brep, bents = _execute_production_query(root, batch_q, code_provider=self._make_provider())
                        batch_analyzed = set(brep.impacted_code.get("symbols_analyzed", []))
                        for ent in bents:
                            if _norm_rel_path(ent.path) == tf and ent.classification in (
                                "target_definition",
                                "direct_definition",
                                "direct_target",
                            ):
                                bare = ent.name.split("::")[-1].split(".")[-1]
                                if bare:
                                    batch_analyzed.add(bare)
                        extra_verified = [c for c in extra_cands[:150] if c in batch_analyzed]

                all_cands = discovered_syms + extra_verified
                discovered_counts[tf] = len(all_cands)
                # When a file has many symbols (>30), skip redundant single-symbol scans for symbols with
                # zero occurrences in all other workspace files and no edges in `rep`
                zero_ref_for_tf: list[str] = []
                if len(all_cands) > 30:
                    all_ws_files = self._discoverer.discover_workspace_files(
                        root, overlay_buffers=frozen_overlays, generated_paths=generated_paths
                    )
                    other_texts: list[str] = []
                    for wf in all_ws_files:
                        if wf == tf:
                            continue
                        if frozen_overlays and wf in frozen_overlays:
                            other_texts.append(frozen_overlays[wf].decode("utf-8", errors="ignore"))
                        elif (root / wf).is_file():
                            try:
                                other_texts.append((root / wf).read_text(encoding="utf-8", errors="ignore"))
                            except OSError:
                                pass
                    other_blob = "\n".join(other_texts)
                    self_text = src_bytes.decode("utf-8", errors="ignore") if src_bytes else ""
                    edge_tgt_syms = {
                        str(ed.get("target", "")).split("@")[0].split(":")[-1]
                        for ed in rep.graph_edges
                    }
                    # Filter with word-boundary matching in other files or >= 2 word occurrences in tf
                    filtered_cands: list[str] = []
                    for sym in all_cands:
                        if sym in edge_tgt_syms:
                            filtered_cands.append(sym)
                            continue
                        pat = re.compile(rf"\b{re.escape(sym)}\b")
                        if pat.search(other_blob) or len(pat.findall(self_text)) >= 2:
                            filtered_cands.append(sym)
                        else:
                            zero_ref_for_tf.append(sym)
                    all_cands = filtered_cands
                if zero_ref_for_tf:
                    zero_ref_by_file[tf] = sorted(zero_ref_for_tf)
                if extra_cands_truncated or len(all_cands) > max_symbols_per_file:
                    fanout_truncated_files.add(tf)
                for sym in all_cands[:max_symbols_per_file]:
                    _add_spec((tf,), (sym,))

        cert_meta = {
            "fanout_truncated_files": sorted(fanout_truncated_files),
            "zero_external_ref_symbols_by_file": zero_ref_by_file,
            "discovered_candidates_count_by_file": discovered_counts,
        }
        return self.build_full(
            root,
            queries,
            overlay_buffers=frozen_overlays,
            generated_paths=generated_paths,
            config=config,
            allow_non_git_walk=allow_non_git_walk,
            store_snapshots=store_snapshots,
            explicit_covered_files=norm_targets,
            reason="PRODUCTION_FILE_SCOPED_RELATIONAL_BUILD",
            coverage_certificate_meta=cert_meta,
            extra_scan_count=extra_scans,
            extra_queried_targets=extra_queried_targets,
        )

    def build_repository_complete(
        self,
        workspace_root: Path | str,
        *,
        include_per_symbol_fanout: bool = True,
        store_snapshots: bool = False,
        overlay_buffers: Optional[Mapping[str, str | bytes]] = None,
        generated_paths: Sequence[str] = (),
        config: Optional[ConfigFingerprint] = None,
        allow_non_git_walk: bool = False,
        max_files_limit: Optional[int] = None,
        max_symbols_per_file: int = 200,
    ) -> ProductionShadowBuildResult:
        """Build a REPOSITORY_COMPLETE relational generation across every workspace source file."""
        root = Path(workspace_root).resolve()
        frozen_overlays = _normalize_overlay_copy(overlay_buffers)
        all_files = self._discoverer.discover_workspace_files(
            root, overlay_buffers=frozen_overlays, generated_paths=generated_paths
        )
        if not all_files:
            raise SemanticIndexError("No supported workspace files discovered for REPOSITORY_COMPLETE build")
        if max_files_limit is not None and len(all_files) > max_files_limit:
            raise GenerationIntegrityError(
                f"Workspace has {len(all_files)} files exceeding max_files_limit={max_files_limit}; "
                "refusing incomplete REPOSITORY_COMPLETE claim"
            )
        return self.build_file_scoped(
            root,
            all_files,
            include_per_symbol_fanout=include_per_symbol_fanout,
            store_snapshots=store_snapshots,
            overlay_buffers=frozen_overlays,
            generated_paths=generated_paths,
            config=config,
            allow_non_git_walk=allow_non_git_walk,
            max_symbols_per_file=max_symbols_per_file,
        )

    @staticmethod
    def _to_snapshot_record(
        q_spec: ShadowQuerySpec,
        prov_res: ProviderResult,
        report: UnifiedImpactReport,
        rec_ents: Sequence[ImpactedEntity],
        edge_ids: Sequence[str],
    ) -> ShadowQuerySnapshotRecord:
        return ShadowQuerySnapshotRecord(
            query_key=q_spec.canonical_key(),
            target_files=tuple(report.target_files),
            target_symbols=tuple(report.target_symbols),
            provider_status=prov_res.status,
            answerability=report.answerability,
            is_partial=report.is_partial,
            truncated=report.truncated,
            risk_score=float(report.risk_score),
            risk_level=report.risk_level,
            entities=tuple(e.to_dict() for e in rec_ents),
            impacted_code=dict(report.impacted_code),
            unresolved_callsites=tuple(report.unresolved_callsites),
            warnings=tuple(report.warnings),
            resolution_distribution=dict(report.resolution_distribution),
            metadata={
                "edge_ids": list(edge_ids),
                "impacted_services": list(report.impacted_services),
                "impacted_routes": list(report.impacted_routes),
                "impacted_databases": list(report.impacted_databases),
                "impacted_docs": list(report.impacted_docs),
            },
        )


def all_file_set_sorted(paths: set[str]) -> list[str]:
    return sorted(paths)


# ---------------------------------------------------------------------------
# Independent Differential Parity Comparator
# ---------------------------------------------------------------------------


class ShadowParityComparator:
    """Independent parity verifier comparing cold production analysis vs pinned shadow index reads."""

    def __init__(self, store: SemanticIndexStore) -> None:
        self.store = store
        self._discoverer = _ShadowFileDiscoverer()

    def compare_query(
        self,
        workspace_root: Path | str,
        query: ShadowQuerySpec,
        *,
        generation_id: Optional[str] = None,
        overlay_buffers: Optional[Mapping[str, str | bytes]] = None,
        generated_paths: Sequence[str] = (),
        config: Optional[ConfigFingerprint] = None,
        allow_non_git_walk: bool = False,
        fail_on_snapshot_mismatch: bool = True,
    ) -> ShadowParityReport:
        """Independently run cold `UnifiedImpactEngine` + `CodeImpactProvider` and compare 1:1 against SQLite."""
        root = Path(workspace_root).resolve()
        ws_id = canonical_workspace_id(root)
        frozen_overlays = _normalize_overlay_copy(overlay_buffers)

        all_files = self._discoverer.discover_workspace_files(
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
        snap_hash = snap.digest()
        cfg_hash = cfg.digest()

        # 1. Independent cold execution
        t_cold0 = time.perf_counter()
        if frozen_overlays:
            with TemporaryDirectory(prefix="pi_shadow_cold_") as tmp_dir:
                analysis_root = _materialize_overlay_workspace(root, captured_buffers, Path(tmp_dir))
                cold_prov, cold_report, cold_entities = _execute_production_query(analysis_root, query)
        else:
            cold_prov, cold_report, cold_entities = _execute_production_query(root, query)
        cold_ms = (time.perf_counter() - t_cold0) * 1000.0

        # 2. Pinned SQLite read session
        t_read0 = time.perf_counter()
        with self.store.open_pinned_read_session(
            ws_id,
            expected_source_snapshot_hash=snap_hash if fail_on_snapshot_mismatch else None,
            expected_config_fingerprint=cfg_hash if fail_on_snapshot_mismatch else None,
            pinned_generation_id=generation_id,
        ) as reader:
            gen_info = reader.generation
            idx_files = {f.rel_path: f for f in reader.get_files()}
            idx_symbols = {s.symbol_uid: s for s in reader.get_symbols()}
            raw_edge_records = reader.get_edge_records()
            idx_edge_records = {eid: edge for eid, edge, _ in raw_edge_records}
            idx_edge_provs = {eid: prov for eid, _, prov in raw_edge_records}
            idx_snap = reader.get_shadow_query(query.canonical_key())
        indexed_read_ms = (time.perf_counter() - t_read0) * 1000.0

        # 3. Strict non-weakening field-by-field comparison
        t_cmp0 = time.perf_counter()
        missing_files: list[str] = []
        extra_files: list[str] = []
        file_mismatches: list[str] = []

        expected_file_set = set(all_files)
        idx_file_set = set(idx_files.keys())
        for mf in sorted(expected_file_set - idx_file_set):
            missing_files.append(mf)
        for ef in sorted(idx_file_set - expected_file_set):
            extra_files.append(ef)
        for fpath in sorted(expected_file_set & idx_file_set):
            irec = idx_files[fpath]
            exp_hash = captured_hashes[fpath]
            exp_lang = PRODUCTION_SHADOW_EXTENSIONS.get(Path(fpath).suffix.lower(), "unknown")
            if irec.content_sha256 != exp_hash:
                file_mismatches.append(f"{fpath}:sha256 indexed={irec.content_sha256} cold={exp_hash}")
            if irec.language != exp_lang:
                file_mismatches.append(f"{fpath}:language indexed={irec.language} cold={exp_lang}")
            if irec.is_test != _is_test_path(fpath):
                file_mismatches.append(f"{fpath}:is_test indexed={irec.is_test} cold={_is_test_path(fpath)}")

        missing_symbols: list[str] = []
        extra_symbols: list[str] = []
        symbol_mismatches: list[str] = []
        missing_edges: list[str] = []
        extra_edges: list[str] = []
        edge_mismatches: list[str] = []
        impacted_code_diffs: list[str] = []
        unresolved_diffs: list[str] = []
        warning_diffs: list[str] = []
        report_meta_diffs: list[str] = []

        if idx_snap is None:
            report_meta_diffs.append(f"MISSING_SHADOW_QUERY_SNAPSHOT:{query.canonical_key()}")
        else:
            # Symbols / entities comparison
            cold_ent_map = {e.id: e.to_dict() for e in cold_entities}
            idx_ent_map = {str(e["id"]): dict(e) for e in idx_snap.entities}
            for sid in sorted(set(cold_ent_map.keys()) - set(idx_ent_map.keys())):
                missing_symbols.append(sid)
            for sid in sorted(set(idx_ent_map.keys()) - set(cold_ent_map.keys())):
                extra_symbols.append(sid)
            for sid in sorted(set(cold_ent_map.keys()) & set(idx_ent_map.keys())):
                c_e = cold_ent_map[sid]
                i_e = idx_ent_map[sid]
                c_norm = {**c_e, "confidence": round(float(c_e.get("confidence", 1.0)), 6)}
                i_norm = {**i_e, "confidence": round(float(i_e.get("confidence", 1.0)), 6)}
                if json.dumps(c_norm, sort_keys=True) != json.dumps(i_norm, sort_keys=True):
                    symbol_mismatches.append(
                        f"{sid}: cold={json.dumps(c_norm, sort_keys=True)} indexed={json.dumps(i_norm, sort_keys=True)}"
                    )
                # Cross-check relational symbol_declarations row independently against cold_entities
                epath = _norm_rel_path(str(c_e.get("path", "")))
                if epath in expected_file_set:
                    s_row = idx_symbols.get(sid)
                    if s_row is None:
                        missing_symbols.append(f"symbol_declarations:{sid}")
                    else:
                        c_meta = c_e.get("metadata") or {}
                        exp_line = _extract_line_start(c_meta)
                        exp_container = c_meta.get("container") or c_meta.get("class_name")
                        rel_sym_indexed = {
                            "rel_path": s_row.rel_path,
                            "name": s_row.name,
                            "kind": s_row.kind,
                            "container": s_row.container,
                            "line_start": s_row.line_start,
                            "confidence": round(float(s_row.metadata.get("confidence", 1.0)), 6),
                            "tier": s_row.metadata.get("tier"),
                            "severity": s_row.metadata.get("severity"),
                            "resolution_evidence": s_row.metadata.get("resolution_evidence"),
                            "classification": s_row.metadata.get("classification"),
                            "hop_distance": s_row.metadata.get("hop_distance"),
                            "evidence": s_row.metadata.get("evidence"),
                            "direct_or_transitive": s_row.metadata.get("direct_or_transitive"),
                            "reason": s_row.metadata.get("reason"),
                            "entity_metadata": s_row.metadata.get("entity_metadata", {}),
                        }
                        rel_sym_cold = {
                            "rel_path": epath,
                            "name": c_e.get("name"),
                            "kind": c_e.get("entity_type"),
                            "container": exp_container,
                            "line_start": exp_line,
                            "confidence": round(float(c_e.get("confidence", 1.0)), 6),
                            "tier": c_e.get("tier"),
                            "severity": c_e.get("severity"),
                            "resolution_evidence": c_e.get("resolution_evidence"),
                            "classification": c_e.get("classification"),
                            "hop_distance": c_e.get("hop_distance"),
                            "evidence": c_e.get("evidence"),
                            "direct_or_transitive": c_e.get("direct_or_transitive"),
                            "reason": c_e.get("reason"),
                            "entity_metadata": c_meta,
                        }
                        if json.dumps(rel_sym_indexed, sort_keys=True) != json.dumps(rel_sym_cold, sort_keys=True):
                            symbol_mismatches.append(
                                f"symbol_declarations:{sid}: indexed={json.dumps(rel_sym_indexed, sort_keys=True)} "
                                f"cold={json.dumps(rel_sym_cold, sort_keys=True)}"
                            )

            # Reconstruct edges directly from SQLite `call_edges` rows referenced by `idx_snap.metadata["edge_ids"]`
            # AND cross-verify against query provenance tags in `call_edges.provenance_json`
            cold_edges_map = {
                (d["source"], d["target"], d["relationship"]): _normalize_edge_dict_for_compare(d)
                for d in cold_report.graph_edges
            }
            q_key = query.canonical_key()
            snapshot_eids = list(idx_snap.metadata.get("edge_ids", []))
            snapshot_eid_set = set(snapshot_eids)
            idx_edges_map: dict[tuple[str, str, str], dict[str, Any]] = {}
            for eid in snapshot_eids:
                em = idx_edge_records.get(eid)
                if em is None:
                    missing_edges.append(f"call_edges_row_missing:{eid}")
                    continue
                ek = (em.source, em.target, em.relationship)
                idx_edges_map[ek] = _normalize_edge_dict_for_compare(em.to_dict())

            for eid, prov in idx_edge_provs.items():
                if q_key in prov.get("query_keys", []) and eid not in snapshot_eid_set:
                    em = idx_edge_records[eid]
                    extra_edges.append(f"call_edges_unreferenced_by_snapshot:{em.source}->{em.target}[{em.relationship}]")

            for ek in sorted(set(cold_edges_map.keys()) - set(idx_edges_map.keys())):
                missing_edges.append(f"{ek[0]}->{ek[1]}[{ek[2]}]")
            for ek in sorted(set(idx_edges_map.keys()) - set(cold_edges_map.keys())):
                extra_edges.append(f"{ek[0]}->{ek[1]}[{ek[2]}]")
            for ek in sorted(set(cold_edges_map.keys()) & set(idx_edges_map.keys())):
                ce = cold_edges_map[ek]
                ie = idx_edges_map[ek]
                if json.dumps(ce, sort_keys=True) != json.dumps(ie, sort_keys=True):
                    edge_mismatches.append(
                        f"{ek[0]}->{ek[1]}[{ek[2]}]: cold={json.dumps(ce, sort_keys=True)} indexed={json.dumps(ie, sort_keys=True)}"
                    )

            # Impacted code buckets parity
            for bucket in ("symbols_analyzed", "direct_callers", "tests_affected", "heuristic_candidates", "invariant_tests"):
                c_val = list(cold_report.impacted_code.get(bucket, []))
                i_val = list(idx_snap.impacted_code.get(bucket, []))
                if c_val != i_val:
                    impacted_code_diffs.append(f"{bucket}: cold={c_val} indexed={i_val}")

            # Unresolved callsites parity
            c_unres = json.dumps(cold_report.unresolved_callsites, sort_keys=True)
            i_unres = json.dumps(list(idx_snap.unresolved_callsites), sort_keys=True)
            if c_unres != i_unres:
                unresolved_diffs.append(f"cold={c_unres} indexed={i_unres}")

            # Warnings parity
            c_warn = json.dumps(cold_report.warnings, sort_keys=True)
            i_warn = json.dumps(list(idx_snap.warnings), sort_keys=True)
            if c_warn != i_warn:
                warning_diffs.append(f"cold={c_warn} indexed={i_warn}")

            # Report-level fields & non-code layer lists parity
            checks = (
                ("provider_status", cold_prov.status, idx_snap.provider_status),
                ("answerability", cold_report.answerability, idx_snap.answerability),
                ("is_partial", cold_report.is_partial, idx_snap.is_partial),
                ("truncated", cold_report.truncated, idx_snap.truncated),
                ("risk_score", round(float(cold_report.risk_score), 6), round(float(idx_snap.risk_score), 6)),
                ("risk_level", cold_report.risk_level, idx_snap.risk_level),
                ("target_files", sorted(cold_report.target_files), sorted(idx_snap.target_files)),
                ("target_symbols", sorted(cold_report.target_symbols), sorted(idx_snap.target_symbols)),
                ("resolution_distribution", cold_report.resolution_distribution, idx_snap.resolution_distribution),
                ("impacted_services", cold_report.impacted_services, idx_snap.metadata.get("impacted_services", [])),
                ("impacted_routes", cold_report.impacted_routes, idx_snap.metadata.get("impacted_routes", [])),
                ("impacted_databases", cold_report.impacted_databases, idx_snap.metadata.get("impacted_databases", [])),
                ("impacted_docs", cold_report.impacted_docs, idx_snap.metadata.get("impacted_docs", [])),
            )
            for label, c_val, i_val in checks:
                if json.dumps(c_val, sort_keys=True) != json.dumps(i_val, sort_keys=True):
                    report_meta_diffs.append(
                        f"{label}: cold={json.dumps(c_val, sort_keys=True)} indexed={json.dumps(i_val, sort_keys=True)}"
                    )

        parity_compare_ms = (time.perf_counter() - t_cmp0) * 1000.0
        is_pass = not any(
            (
                missing_files,
                extra_files,
                file_mismatches,
                missing_symbols,
                extra_symbols,
                symbol_mismatches,
                missing_edges,
                extra_edges,
                edge_mismatches,
                impacted_code_diffs,
                unresolved_diffs,
                warning_diffs,
                report_meta_diffs,
            )
        )
        summary = (
            f"PARITY PASS ({gen_info.generation_id})"
            if is_pass
            else (
                f"PARITY FAIL ({gen_info.generation_id}): "
                f"files=({len(missing_files)}/{len(extra_files)}/{len(file_mismatches)}) "
                f"symbols=({len(missing_symbols)}/{len(extra_symbols)}/{len(symbol_mismatches)}) "
                f"edges=({len(missing_edges)}/{len(extra_edges)}/{len(edge_mismatches)}) "
                f"code={len(impacted_code_diffs)} unres={len(unresolved_diffs)} "
                f"warn={len(warning_diffs)} meta={len(report_meta_diffs)}"
            )
        )
        return ShadowParityReport(
            is_parity_pass=is_pass,
            generation_id=gen_info.generation_id,
            source_snapshot_hash=gen_info.source_snapshot_hash,
            config_fingerprint=gen_info.config_fingerprint,
            query_key=query.canonical_key(),
            missing_files=tuple(missing_files),
            extra_files=tuple(extra_files),
            file_mismatches=tuple(file_mismatches),
            missing_symbols=tuple(missing_symbols),
            extra_symbols=tuple(extra_symbols),
            symbol_mismatches=tuple(symbol_mismatches),
            missing_edges=tuple(missing_edges),
            extra_edges=tuple(extra_edges),
            edge_mismatches=tuple(edge_mismatches),
            impacted_code_diffs=tuple(impacted_code_diffs),
            unresolved_callsite_diffs=tuple(unresolved_diffs),
            warning_diffs=tuple(warning_diffs),
            report_metadata_diffs=tuple(report_meta_diffs),
            cold_ms=round(cold_ms, 3),
            indexed_read_ms=round(indexed_read_ms, 3),
            parity_compare_ms=round(parity_compare_ms, 3),
            summary=summary,
        )
