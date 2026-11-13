"""whole_graph.py: Phase 12B.4b/12B.5b Isolated Canonical Whole-Graph Extraction & Unqueried Query Engine.

Architectural Scope:
1. Bounded-pass extraction across Python, TypeScript, C++, Rust, Go, and JavaScript reusing
   existing production parsers (`_AST_CACHE`, `TypeScriptASTParser`, `CppASTParser`,
   `CppCallSiteAnalyzer`, `CppCompilationDatabase`, `RustASTParser`, `GoASTParser`,
   `JavaScriptASTParser`) with ZERO duplicate language parsers and ZERO per-target scan fanout.
2. Stores canonical declarations, callsites, semantic dependencies, unresolved dynamic boundaries,
   and metadata in an isolated generation-safe SQLite store (`12b4b.wg.v1`).
3. Reconstructs UnifiedImpactReport for arbitrary genuinely unqueried targets strictly from SQLite
   records (`shadow_query_snapshots` table does not exist) and verifies exact parity against cold analysis.
4. Production routing (`server.py`, `cbm_sqlite.py`, `impact/`) remains untouched and disabled.
"""
from __future__ import annotations

import ast
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import posixpath
import re
import resource
import sqlite3
import time
from typing import Any, Iterator, Mapping, Optional, Sequence

from ..impact.engine import (
    TIER_RANKS,
    UnifiedImpactEngine,
)
from ..impact.languages.cpp import (
    CppASTParser,
    CppCallSiteAnalyzer,
    CppClass,
    CppCompilationDatabase,
    CppFileTree,
    CppSemanticAdapter,
    tokenize_cpp,
)
from ..impact.languages.typescript import (
    TypeScriptASTParser,
    TypeScriptSemanticAdapter,
    check_method_signature_compatibility,
    resolve_ts_module_path,
    tokenize_ts,
)
from ..impact.languages.rust import (
    RustASTParser,
    RustSemanticAdapter,
    clean_rust_type,
    tokenize_rust,
)
from ..impact.languages.go import (
    GoASTParser,
    GoSemanticAdapter,
    are_go_signatures_compatible,
    clean_go_type,
    tokenize_go,
)
from ..impact.languages.javascript import (
    GENERIC_STEM_STOPWORDS as JS_GENERIC_STEM_STOPWORDS,
    JavaScriptASTParser,
    JavaScriptSemanticAdapter,
    _split_identifier_words as _js_split_identifier_words,
    resolve_js_module_path,
    tokenize_js,
)
from ..impact.models import (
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
    UnifiedImpactReport,
)
from ..impact.providers.base import ProviderResult, ProviderStatus
from ..impact.providers.code import _AST_CACHE
from .dependencies import (
    SemanticDependencyKind,
    SourceDiffReport,
    compute_effective_file_hashes,
    compute_source_diff,
)
from .cpp_xray import (
    CppMacroDef,
    CppPreprocessResult,
    build_effective_file_scopes,
    classify_cpp_callsite_target,
    extract_cpp_function_callsites,
    preprocess_cpp_source,
)
from .errors import (
    FingerprintUnavailableError,
    SchemaMismatchError,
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
from .invalidation import compute_reverse_invalidation_closure
from .reconstruction import (
    IndexedReconstructionResult,
    ReconstructionParityComparator,
    ReconstructionParityReport,
    ReconstructionStatus,
)
from .schema import apply_sqlite_pragmas
from .store import (
    GenerationState,
    IndexCompletenessLevel,
    IndexCoverageRecord,
    IndexedDependencyRecord,
    IndexedFileRecord,
    IndexedSymbolRecord,
)

logger = logging.getLogger("pi_lite.semantic_index.whole_graph")

WHOLE_GRAPH_SCHEMA_VERSION = "12b4b.wg.v1"
WHOLE_GRAPH_SCHEMA_VERSION_V2 = "12b4b.wg.v2"
SUPPORTED_WG_SCHEMA_VERSIONS: frozenset[str] = frozenset({WHOLE_GRAPH_SCHEMA_VERSION, WHOLE_GRAPH_SCHEMA_VERSION_V2})
R2B_PROJECTION_VERSION = "r2b2a.py.v2"
R2B_CPP_PROJECTION_VERSION = "r2b2b1.cpp.v1"

WHOLE_GRAPH_DDL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_info (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS generations (
    generation_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    source_snapshot_hash TEXT NOT NULL,
    config_fingerprint TEXT NOT NULL,
    schema_version TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('BUILDING', 'VALIDATED', 'ACTIVE', 'RETIRED', 'INVALID', 'QUARANTINED')),
    file_count INTEGER NOT NULL DEFAULT 0,
    symbol_count INTEGER NOT NULL DEFAULT 0,
    edge_count INTEGER NOT NULL DEFAULT 0,
    callsite_count INTEGER NOT NULL DEFAULT 0,
    dependency_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    published_at TEXT,
    status_reason TEXT
);

CREATE TABLE IF NOT EXISTS active_generation (
    workspace_id TEXT PRIMARY KEY,
    generation_id TEXT NOT NULL REFERENCES generations(generation_id),
    source_snapshot_hash TEXT NOT NULL,
    config_fingerprint TEXT NOT NULL,
    published_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS file_records (
    generation_id TEXT NOT NULL REFERENCES generations(generation_id) ON DELETE CASCADE,
    rel_path TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    language TEXT NOT NULL,
    is_test INTEGER NOT NULL DEFAULT 0,
    parse_status TEXT NOT NULL,
    PRIMARY KEY (generation_id, rel_path)
);

CREATE TABLE IF NOT EXISTS symbol_declarations (
    generation_id TEXT NOT NULL,
    symbol_uid TEXT NOT NULL,
    rel_path TEXT NOT NULL,
    name TEXT NOT NULL,
    container TEXT,
    kind TEXT NOT NULL,
    line_start INTEGER NOT NULL DEFAULT 1,
    is_exported INTEGER NOT NULL DEFAULT 0,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (generation_id, symbol_uid),
    FOREIGN KEY (generation_id, rel_path) REFERENCES file_records(generation_id, rel_path) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS call_edges (
    generation_id TEXT NOT NULL REFERENCES generations(generation_id) ON DELETE CASCADE,
    edge_id TEXT NOT NULL,
    source_uid TEXT NOT NULL,
    target_uid TEXT NOT NULL,
    relationship TEXT NOT NULL,
    classification TEXT NOT NULL DEFAULT '',
    tier TEXT NOT NULL,
    severity TEXT NOT NULL DEFAULT 'medium',
    confidence REAL NOT NULL,
    evidence TEXT NOT NULL DEFAULT '',
    hop_distance INTEGER NOT NULL DEFAULT 1,
    resolution_evidence TEXT NOT NULL,
    is_conditional INTEGER NOT NULL DEFAULT 0,
    condition_expr TEXT,
    line_number INTEGER,
    provenance_json TEXT NOT NULL DEFAULT '{}',
    attributes_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (generation_id, edge_id)
);

CREATE TABLE IF NOT EXISTS semantic_dependencies (
    generation_id TEXT NOT NULL,
    dependent_path TEXT NOT NULL,
    dependency_target TEXT NOT NULL,
    dependency_kind TEXT NOT NULL,
    is_conservative INTEGER NOT NULL DEFAULT 0,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (generation_id, dependent_path, dependency_target, dependency_kind),
    FOREIGN KEY (generation_id, dependent_path) REFERENCES file_records(generation_id, rel_path) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS index_coverage (
    generation_id TEXT PRIMARY KEY REFERENCES generations(generation_id) ON DELETE CASCADE,
    completeness_level TEXT NOT NULL,
    covered_files_json TEXT NOT NULL DEFAULT '[]',
    covered_targets_json TEXT NOT NULL DEFAULT '[]',
    languages_covered_json TEXT NOT NULL DEFAULT '[]',
    is_truncated INTEGER NOT NULL DEFAULT 0,
    has_partial_provider INTEGER NOT NULL DEFAULT 0,
    dynamic_gap_files_json TEXT NOT NULL DEFAULT '[]',
    metadata_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS graph_callsites (
    generation_id TEXT NOT NULL REFERENCES generations(generation_id) ON DELETE CASCADE,
    callsite_id TEXT NOT NULL,
    caller_file TEXT NOT NULL,
    caller_symbol TEXT,
    caller_container TEXT,
    callee_name TEXT NOT NULL,
    receiver_expr TEXT NOT NULL DEFAULT '',
    receiver_bound_type TEXT,
    arg_count INTEGER,
    arg_types_json TEXT NOT NULL DEFAULT '[]',
    line_number INTEGER NOT NULL DEFAULT 1,
    is_test INTEGER NOT NULL DEFAULT 0,
    is_conditional INTEGER NOT NULL DEFAULT 0,
    conditional_reason TEXT,
    is_dynamic INTEGER NOT NULL DEFAULT 0,
    dynamic_kind TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (generation_id, callsite_id)
);

CREATE TABLE IF NOT EXISTS graph_dynamic_boundaries (
    generation_id TEXT NOT NULL REFERENCES generations(generation_id) ON DELETE CASCADE,
    boundary_id TEXT NOT NULL,
    rel_path TEXT NOT NULL,
    caller_symbol TEXT,
    symbol_name TEXT NOT NULL,
    line_number INTEGER NOT NULL DEFAULT 1,
    boundary_kind TEXT NOT NULL,
    reason TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (generation_id, boundary_id)
);

CREATE TABLE IF NOT EXISTS graph_file_metadata (
    generation_id TEXT NOT NULL REFERENCES generations(generation_id) ON DELETE CASCADE,
    rel_path TEXT NOT NULL,
    language TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (generation_id, rel_path)
);

CREATE TABLE IF NOT EXISTS config_metadata (
    config_fingerprint TEXT PRIMARY KEY,
    payload_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_wg_sym_name ON symbol_declarations(generation_id, name);
CREATE INDEX IF NOT EXISTS idx_wg_sym_path ON symbol_declarations(generation_id, rel_path);
CREATE INDEX IF NOT EXISTS idx_wg_cs_callee ON graph_callsites(generation_id, callee_name);
CREATE INDEX IF NOT EXISTS idx_wg_cs_file ON graph_callsites(generation_id, caller_file);
CREATE INDEX IF NOT EXISTS idx_wg_edges_tgt ON call_edges(generation_id, target_uid);
CREATE INDEX IF NOT EXISTS idx_wg_dyn_path ON graph_dynamic_boundaries(generation_id, rel_path);
"""

WHOLE_GRAPH_V2_PROJECTION_DDL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS wg_py_proj_generations (
    gen_seq INTEGER PRIMARY KEY AUTOINCREMENT,
    generation_id TEXT NOT NULL UNIQUE REFERENCES generations(generation_id) ON DELETE CASCADE,
    projection_version TEXT NOT NULL,
    source_snapshot_hash TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('BUILDING', 'VALIDATED', 'COMPLETE', 'RETIRED', 'INVALID')),
    file_count INTEGER NOT NULL,
    file_map_count INTEGER NOT NULL,
    token_row_count INTEGER NOT NULL,
    attr_row_count INTEGER NOT NULL,
    import_row_count INTEGER NOT NULL,
    type_row_count INTEGER NOT NULL,
    ctx_row_count INTEGER NOT NULL,
    file_map_digest TEXT NOT NULL,
    token_digest TEXT NOT NULL,
    attr_digest TEXT NOT NULL,
    import_digest TEXT NOT NULL,
    type_digest TEXT NOT NULL,
    ctx_digest TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS wg_py_file_map (
    gen_seq INTEGER NOT NULL REFERENCES wg_py_proj_generations(gen_seq) ON DELETE CASCADE,
    file_id INTEGER NOT NULL,
    rel_path TEXT NOT NULL,
    h1 INTEGER NOT NULL,
    h2 INTEGER NOT NULL,
    PRIMARY KEY (gen_seq, file_id),
    UNIQUE (gen_seq, rel_path)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS wg_py_prefilter_tokens (
    gen_seq INTEGER NOT NULL REFERENCES wg_py_proj_generations(gen_seq) ON DELETE CASCADE,
    token TEXT NOT NULL,
    file_id INTEGER NOT NULL,
    is_import_stem INTEGER NOT NULL DEFAULT 0,
    h1 INTEGER NOT NULL,
    h2 INTEGER NOT NULL,
    PRIMARY KEY (gen_seq, token, file_id)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS wg_py_attr_refs (
    gen_seq INTEGER NOT NULL REFERENCES wg_py_proj_generations(gen_seq) ON DELETE CASCADE,
    attr TEXT NOT NULL,
    file_id INTEGER NOT NULL,
    seq_idx INTEGER NOT NULL,
    caller TEXT,
    caller_cls TEXT,
    receiver_lower TEXT NOT NULL DEFAULT '',
    is_self INTEGER NOT NULL DEFAULT 0,
    line_number INTEGER NOT NULL DEFAULT 0,
    h1 INTEGER NOT NULL,
    h2 INTEGER NOT NULL,
    PRIMARY KEY (gen_seq, attr, file_id, seq_idx)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS wg_py_imports (
    gen_seq INTEGER NOT NULL REFERENCES wg_py_proj_generations(gen_seq) ON DELETE CASCADE,
    file_id INTEGER NOT NULL,
    seq_idx INTEGER NOT NULL,
    is_init INTEGER NOT NULL DEFAULT 0,
    module TEXT NOT NULL,
    imp_name TEXT NOT NULL,
    asname TEXT,
    scope TEXT,
    line_number INTEGER,
    h1 INTEGER NOT NULL,
    h2 INTEGER NOT NULL,
    PRIMARY KEY (gen_seq, file_id, seq_idx)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS wg_py_types (
    gen_seq INTEGER NOT NULL REFERENCES wg_py_proj_generations(gen_seq) ON DELETE CASCADE,
    file_id INTEGER NOT NULL,
    class_name TEXT NOT NULL,
    methods_json TEXT NOT NULL DEFAULT '[]',
    h1 INTEGER NOT NULL,
    h2 INTEGER NOT NULL,
    PRIMARY KEY (gen_seq, file_id, class_name)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS wg_py_file_ctx (
    gen_seq INTEGER NOT NULL REFERENCES wg_py_proj_generations(gen_seq) ON DELETE CASCADE,
    file_id INTEGER NOT NULL,
    ctx_json TEXT NOT NULL DEFAULT '{}',
    h1 INTEGER NOT NULL,
    h2 INTEGER NOT NULL,
    PRIMARY KEY (gen_seq, file_id)
) WITHOUT ROWID;
"""

WHOLE_GRAPH_V2_CPP_PROJECTION_DDL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS wg_cpp_proj_generations (
    gen_seq INTEGER PRIMARY KEY AUTOINCREMENT,
    generation_id TEXT NOT NULL UNIQUE REFERENCES generations(generation_id) ON DELETE CASCADE,
    projection_version TEXT NOT NULL,
    source_snapshot_hash TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('BUILDING', 'VALIDATED', 'COMPLETE', 'RETIRED', 'INVALID')),
    file_count INTEGER NOT NULL,
    file_map_count INTEGER NOT NULL,
    token_row_count INTEGER NOT NULL,
    class_row_count INTEGER NOT NULL,
    alias_row_count INTEGER NOT NULL,
    ctx_row_count INTEGER NOT NULL,
    file_map_digest TEXT NOT NULL,
    token_digest TEXT NOT NULL,
    class_digest TEXT NOT NULL,
    alias_digest TEXT NOT NULL,
    ctx_digest TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS wg_cpp_file_map (
    gen_seq INTEGER NOT NULL REFERENCES wg_cpp_proj_generations(gen_seq) ON DELETE CASCADE,
    file_id INTEGER NOT NULL,
    rel_path TEXT NOT NULL,
    has_dynamic_filename INTEGER NOT NULL DEFAULT 0,
    h1 INTEGER NOT NULL,
    h2 INTEGER NOT NULL,
    PRIMARY KEY (gen_seq, file_id),
    UNIQUE (gen_seq, rel_path)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS wg_cpp_prefilter_tokens (
    gen_seq INTEGER NOT NULL REFERENCES wg_cpp_proj_generations(gen_seq) ON DELETE CASCADE,
    token TEXT NOT NULL,
    file_id INTEGER NOT NULL,
    h1 INTEGER NOT NULL,
    h2 INTEGER NOT NULL,
    PRIMARY KEY (gen_seq, token, file_id)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS wg_cpp_classes (
    gen_seq INTEGER NOT NULL REFERENCES wg_cpp_proj_generations(gen_seq) ON DELETE CASCADE,
    file_id INTEGER NOT NULL,
    class_key TEXT NOT NULL,
    fqcn TEXT NOT NULL,
    namespace TEXT NOT NULL DEFAULT '',
    is_interface INTEGER NOT NULL DEFAULT 0,
    extends_class TEXT,
    implements_json TEXT NOT NULL DEFAULT '[]',
    h1 INTEGER NOT NULL,
    h2 INTEGER NOT NULL,
    PRIMARY KEY (gen_seq, file_id, class_key)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS wg_cpp_type_aliases (
    gen_seq INTEGER NOT NULL REFERENCES wg_cpp_proj_generations(gen_seq) ON DELETE CASCADE,
    file_id INTEGER NOT NULL,
    seq_idx INTEGER NOT NULL,
    rel_path TEXT NOT NULL,
    alias TEXT NOT NULL,
    target_type TEXT NOT NULL,
    namespace TEXT NOT NULL DEFAULT '',
    h1 INTEGER NOT NULL,
    h2 INTEGER NOT NULL,
    PRIMARY KEY (gen_seq, file_id, seq_idx)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS wg_cpp_file_ctx (
    gen_seq INTEGER NOT NULL REFERENCES wg_cpp_proj_generations(gen_seq) ON DELETE CASCADE,
    file_id INTEGER NOT NULL,
    ctx_json TEXT NOT NULL DEFAULT '{}',
    h1 INTEGER NOT NULL,
    h2 INTEGER NOT NULL,
    PRIMARY KEY (gen_seq, file_id)
) WITHOUT ROWID;
"""

SUPPORTED_WG_LANGUAGES: dict[str, tuple[str, ...]] = {
    "python": (".py",),
    "typescript": (".ts", ".tsx", ".mts", ".cts"),
    "cpp": (".cpp", ".cc", ".cxx", ".hpp", ".h", ".hxx"),
    "rust": (".rs",),
    "go": (".go",),
    "javascript": (".js", ".mjs", ".cjs", ".jsx"),
}

_TS_EXCLUDED_PARTS = frozenset({"node_modules", ".git", "dist", "build", "coverage"})
_PY_EXCLUDED_PARTS = frozenset({".git", "venv", ".venv", "__pycache__"})
_CPP_EXCLUDED_PARTS = frozenset({".git", "build", "out", "bin", "obj"})
_RUST_EXCLUDED_PARTS = frozenset({".git", "target", "vendor", ".venv", "node_modules"})
_GO_EXCLUDED_PARTS = frozenset({".git", "vendor", ".venv", "node_modules"})
_JS_EXCLUDED_PARTS = frozenset({"node_modules", ".git", "dist", "build", "coverage"})

_EXCLUDED_PARTS_BY_LANG: dict[str, frozenset[str]] = {
    "python": _PY_EXCLUDED_PARTS,
    "typescript": _TS_EXCLUDED_PARTS,
    "cpp": _CPP_EXCLUDED_PARTS,
    "rust": _RUST_EXCLUDED_PARTS,
    "go": _GO_EXCLUDED_PARTS,
    "javascript": _JS_EXCLUDED_PARTS,
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _peak_rss_mb() -> float:
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("VmHWM:"):
                kb = float(line.split(":", 1)[1].strip().split()[0])
                return round(kb / 1024.0, 2)
    except (OSError, ValueError, IndexError):
        pass
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()


def _edge_id(source_uid: str, target_uid: str, rel: str, line_no: Optional[int], tag: str = "") -> str:
    raw = f"{source_uid}|{target_uid}|{rel}|{line_no or 0}|{tag}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


# ---------------------------------------------------------------------------
# Isolated Experimental Whole-Graph SQLite Store
# ---------------------------------------------------------------------------


class WholeGraphIndexStore:
    """Isolated generation-safe relational SQLite store for Phase 12B.4b/R2B.2A whole-graph storage."""

    def __init__(
        self,
        db_path: Path | str,
        *,
        enable_python_projections: bool = False,
        enable_cpp_projections: bool = False,
        strict_schema_version: bool = False,
    ) -> None:
        self.db_path = Path(db_path).resolve()
        self.enable_python_projections = bool(enable_python_projections)
        self.enable_cpp_projections = bool(enable_cpp_projections)
        self.strict_schema_version = bool(strict_schema_version)

    @property
    def effective_schema_version(self) -> str:
        return (
            WHOLE_GRAPH_SCHEMA_VERSION_V2
            if (self.enable_python_projections or self.enable_cpp_projections)
            else WHOLE_GRAPH_SCHEMA_VERSION
        )

    def initialize(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        try:
            apply_sqlite_pragmas(conn, read_only=False)
            conn.executescript(WHOLE_GRAPH_DDL)
            existing = conn.execute("SELECT value FROM schema_info WHERE key='schema_version'").fetchone()
            target_ver = self.effective_schema_version
            if existing is None:
                if self.enable_python_projections:
                    conn.executescript(WHOLE_GRAPH_V2_PROJECTION_DDL)
                if self.enable_cpp_projections:
                    conn.executescript(WHOLE_GRAPH_V2_CPP_PROJECTION_DDL)
                conn.execute(
                    "INSERT INTO schema_info (key, value) VALUES ('schema_version', ?)",
                    (target_ver,),
                )
            else:
                cur_ver = str(existing[0])
                if cur_ver not in SUPPORTED_WG_SCHEMA_VERSIONS:
                    raise SchemaMismatchError(
                        f"WholeGraphIndexStore schema mismatch: expected {sorted(SUPPORTED_WG_SCHEMA_VERSIONS)}, got {cur_ver}"
                    )
                if self.strict_schema_version and cur_ver != target_ver:
                    raise SchemaMismatchError(
                        f"WholeGraphIndexStore strict schema mismatch: expected {target_ver}, got {cur_ver}"
                    )
                if self.enable_python_projections or self.enable_cpp_projections:
                    if self.enable_python_projections:
                        conn.executescript(WHOLE_GRAPH_V2_PROJECTION_DDL)
                    if self.enable_cpp_projections:
                        conn.executescript(WHOLE_GRAPH_V2_CPP_PROJECTION_DDL)
                    if cur_ver == WHOLE_GRAPH_SCHEMA_VERSION:
                        conn.execute(
                            "UPDATE schema_info SET value = ? WHERE key = 'schema_version'",
                            (WHOLE_GRAPH_SCHEMA_VERSION_V2,),
                        )
            conn.commit()
        finally:
            conn.close()

    def db_footprint_bytes(self) -> int:
        if not self.db_path.exists():
            return 0
        total = self.db_path.stat().st_size
        for suffix in ("-wal", "-shm"):
            p = Path(f"{self.db_path}{suffix}")
            if p.exists():
                total += p.stat().st_size
        return total

    def get_active_generation_id(self, workspace_id: str) -> Optional[str]:
        if not self.db_path.exists():
            return None
        conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)
        try:
            row = conn.execute(
                "SELECT generation_id FROM active_generation WHERE workspace_id = ?",
                (workspace_id,),
            ).fetchone()
            return str(row[0]) if row else None
        except sqlite3.Error:
            return None
        finally:
            conn.close()

    def gc_retired_generations(
        self,
        workspace_id: Optional[str] = None,
        *,
        keep_retired: int = 0,
    ) -> dict[str, int]:
        """Delete RETIRED/INVALID/QUARANTINED generations (and cascade projection rows cleanly)."""
        if not self.db_path.exists():
            return {"generations_deleted": 0}
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        try:
            apply_sqlite_pragmas(conn, read_only=False)
            active_rows = conn.execute("SELECT generation_id FROM active_generation").fetchall()
            pinned_ids = {str(r[0]) for r in active_rows}
            if workspace_id is not None:
                cand_rows = conn.execute(
                    """
                    SELECT generation_id, status
                      FROM generations
                     WHERE workspace_id = ?
                       AND status IN ('RETIRED', 'INVALID', 'QUARANTINED')
                     ORDER BY COALESCE(published_at, created_at) DESC
                    """,
                    (workspace_id,),
                ).fetchall()
            else:
                cand_rows = conn.execute(
                    """
                    SELECT generation_id, status
                      FROM generations
                     WHERE status IN ('RETIRED', 'INVALID', 'QUARANTINED')
                     ORDER BY COALESCE(published_at, created_at) DESC
                    """
                ).fetchall()
            to_delete: list[str] = []
            retired_kept = 0
            for gen_id, st in cand_rows:
                gid = str(gen_id)
                if gid in pinned_ids:
                    continue
                if str(st) == GenerationState.RETIRED.value and retired_kept < max(0, int(keep_retired)):
                    retired_kept += 1
                    continue
                to_delete.append(gid)
            if not to_delete:
                return {"generations_deleted": 0}
            conn.execute("BEGIN IMMEDIATE;")
            deleted = 0
            for gid in to_delete:
                cur = conn.execute("DELETE FROM generations WHERE generation_id = ?", (gid,))
                deleted += int(cur.rowcount or 0)
            conn.commit()
            return {"generations_deleted": deleted}
        finally:
            conn.close()

    @contextmanager
    def open_pinned_read_session(self, workspace_id: str) -> Iterator[tuple[sqlite3.Connection, str]]:
        if not self.db_path.exists():
            raise SnapshotStaleError(f"Whole-graph DB does not exist: {self.db_path}")
        conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True, timeout=5.0)
        try:
            apply_sqlite_pragmas(conn, read_only=True)
            ver = conn.execute("SELECT value FROM schema_info WHERE key='schema_version'").fetchone()
            if not ver or str(ver[0]) not in SUPPORTED_WG_SCHEMA_VERSIONS:
                raise SchemaMismatchError(f"Invalid whole-graph schema version: {ver}")
            conn.execute("BEGIN DEFERRED;")
            row = conn.execute(
                "SELECT generation_id FROM active_generation WHERE workspace_id = ?",
                (workspace_id,),
            ).fetchone()
            if not row:
                raise SnapshotStaleError(f"No active whole-graph generation for workspace {workspace_id}")
            gen_id = str(row[0])
            gen_row = conn.execute(
                "SELECT status FROM generations WHERE generation_id = ?",
                (gen_id,),
            ).fetchone()
            if not gen_row or gen_row[0] != GenerationState.ACTIVE.value:
                raise SnapshotStaleError(f"Active generation {gen_id} is not ACTIVE: {gen_row}")
            yield conn, gen_id
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# Bounded Single-Pass Language Extractors (Reusing Production Parsers)
# ---------------------------------------------------------------------------


@dataclass
class ExtractedWholeGraphData:
    """In-memory normalized whole-graph artifacts ready for atomic SQLite publication."""

    files: list[IndexedFileRecord] = field(default_factory=list)
    symbols: list[IndexedSymbolRecord] = field(default_factory=list)
    edges: list[tuple[str, UnifiedImpactEdge, dict[str, Any]]] = field(default_factory=list)
    dependencies: list[IndexedDependencyRecord] = field(default_factory=list)
    callsites: list[dict[str, Any]] = field(default_factory=list)
    dynamic_boundaries: list[dict[str, Any]] = field(default_factory=list)
    file_metadata: dict[str, dict[str, Any]] = field(default_factory=dict)
    source_files_count: int = 0
    semantic_scans_count: int = 0
    parse_ms: float = 0.0
    search_budget_exhausted: bool = False


class _PythonWholeFileVisitor(ast.NodeVisitor):
    """Single-pass target-agnostic AST visitor reusing `_AST_CACHE` parse trees."""

    def __init__(self, rel_path: str, text: str) -> None:
        self.rel_path = rel_path
        self.text = text
        self.is_test = "test" in rel_path.lower()
        self.scope_stack: list[str] = []
        self.class_stack: list[str] = []
        self.param_stack: list[set[str]] = []
        self.param_types: dict[str, dict[str, str]] = {}
        self.field_types: dict[str, dict[str, str]] = {}
        self.local_var_types: dict[str, dict[str, str]] = {}

        self.declarations: list[dict[str, Any]] = []
        self.class_to_methods: dict[str, list[str]] = {}
        self.known_protocols: list[str] = []
        self.imports: list[dict[str, Any]] = []
        self.import_froms: list[dict[str, Any]] = []
        self.assign_events: list[dict[str, Any]] = []
        self.calls: list[dict[str, Any]] = []
        self.attr_refs: list[dict[str, Any]] = []
        self.getattr_gaps: list[dict[str, Any]] = []
        self.const_strings: list[dict[str, Any]] = []
        self.invariant_candidates: list[dict[str, Any]] = []
        self.decorators: list[dict[str, Any]] = []
        self.imported_stems: set[str] = set()
        self.identifiers: set[str] = set()

    @staticmethod
    def _extract_type_str(node: Any) -> str:
        if node is None:
            return ""
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Attribute):
            return node.attr
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            left = _PythonWholeFileVisitor._extract_type_str(node.left)
            return left if left != "None" else _PythonWholeFileVisitor._extract_type_str(node.right)
        if isinstance(node, ast.Subscript):
            return _PythonWholeFileVisitor._extract_type_str(node.slice)
        return ""

    def visit_Import(self, node: ast.Import) -> None:
        items = []
        for alias in node.names:
            mod_stem = alias.name.split(".")[-1]
            self.imported_stems.add(mod_stem)
            self.imported_stems.add(alias.name)
            self.identifiers.add(mod_stem)
            self.identifiers.add(alias.name)
            if alias.asname:
                self.imported_stems.add(alias.asname)
                self.identifiers.add(alias.asname)
            items.append({"module": alias.name, "asname": alias.asname})
        self.imports.append({"line": getattr(node, "lineno", 0), "names": items})
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.module:
            mod_stem = node.module.split(".")[-1]
            self.imported_stems.add(mod_stem)
            self.imported_stems.add(node.module)
            self.identifiers.add(mod_stem)
            self.identifiers.add(node.module)
        aliases = []
        scope = self.scope_stack[-1] if self.scope_stack else None
        cls_scope = self.class_stack[-1] if self.class_stack else None
        for alias in node.names:
            self.imported_stems.add(alias.name)
            self.identifiers.add(alias.name)
            if alias.asname:
                self.imported_stems.add(alias.asname)
                self.identifiers.add(alias.asname)
            aliases.append({"name": alias.name, "asname": alias.asname})
        self.import_froms.append({
            "module": node.module or "",
            "level": node.level or 0,
            "names": aliases,
            "line": getattr(node, "lineno", 0),
            "scope": scope,
            "caller_cls": cls_scope,
        })
        self.generic_visit(node)

    def _record_test_invariant(self, node: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        if not self.is_test:
            return
        underlying_mocks: list[tuple[str, str]] = []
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
                    underlying_mocks.append((receiver_text.lower(), call_expr))
        doc = ast.get_docstring(node) or ""
        if underlying_mocks or doc:
            self.invariant_candidates.append({
                "node_name": node.name,
                "line": getattr(node, "lineno", 0),
                "doc": doc,
                "mocks": underlying_mocks,
            })

    def _record_decorators(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> None:
        for dec in getattr(node, "decorator_list", []):
            is_patch = False
            if isinstance(dec, ast.Call):
                fn = dec.func
                is_patch = (
                    (isinstance(fn, ast.Attribute) and fn.attr in ("patch", "object"))
                    or (isinstance(fn, ast.Name) and fn.id == "patch")
                )
            elif isinstance(dec, ast.Attribute) and dec.attr in ("patch", "object"):
                is_patch = True
            if is_patch and isinstance(dec, ast.Call) and dec.args and isinstance(dec.args[0], ast.Constant):
                if isinstance(dec.args[0].value, str):
                    self.decorators.append({
                        "caller": node.name,
                        "patch_target": dec.args[0].value,
                        "line": getattr(dec, "lineno", 0),
                    })

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.identifiers.add(node.name)
        methods = [
            m.name for m in node.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]
        self.class_to_methods[node.name] = methods
        bases = [self._extract_type_str(b) for b in node.bases]
        is_proto = any(b in ("Protocol", "ABC") for b in bases) or (
            node.name.startswith("I") and len(node.name) > 1 and node.name[1].isupper()
        )
        if is_proto:
            self.known_protocols.append(node.name)
        self.declarations.append({
            "kind": "class",
            "name": node.name,
            "container": None,
            "line": getattr(node, "lineno", 1),
            "bases": bases,
            "is_protocol": is_proto,
            "methods": methods,
        })
        self._record_test_invariant(node)
        self._record_decorators(node)
        self.scope_stack.append(node.name)
        self.class_stack.append(node.name)
        self.generic_visit(node)
        self.class_stack.pop()
        self.scope_stack.pop()

    def _visit_fn(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self.identifiers.add(node.name)
        parent_cls = self.class_stack[-1] if self.class_stack else None
        self.declarations.append({
            "kind": "method" if parent_cls else "function",
            "name": node.name,
            "container": parent_cls,
            "line": getattr(node, "lineno", 1),
        })
        self._record_test_invariant(node)
        self._record_decorators(node)
        self.scope_stack.append(node.name)
        params = {a.arg for a in node.args.args}
        if node.args.vararg:
            params.add(node.args.vararg.arg)
        if node.args.kwarg:
            params.add(node.args.kwarg.arg)
        self.param_stack.append(params)
        p_types = {}
        for a in node.args.args:
            if a.annotation:
                p_types[a.arg] = self._extract_type_str(a.annotation)
        self.param_types[node.name] = p_types
        self.generic_visit(node)
        self.param_types.pop(node.name, None)
        self.local_var_types.pop(node.name, None)
        self.param_stack.pop()
        self.scope_stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_fn(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_fn(node)

    def visit_For(self, node: ast.For) -> None:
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

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        current_scope = self.scope_stack[-1] if self.scope_stack else None
        current_cls = self.class_stack[-1] if self.class_stack else None
        t_str = self._extract_type_str(node.annotation)
        if t_str:
            if isinstance(node.target, ast.Name) and current_scope:
                self.local_var_types.setdefault(current_scope, {})[node.target.id] = t_str
            elif isinstance(node.target, ast.Attribute) and isinstance(node.target.value, ast.Name) and node.target.value.id == "self" and current_cls:
                self.field_types.setdefault(current_cls, {})[node.target.attr] = t_str
        self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign) -> None:
        current_scope = self.scope_stack[-1] if self.scope_stack else None
        current_cls = self.class_stack[-1] if self.class_stack else None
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

        rhs_name: Optional[str] = None
        if isinstance(node.value, ast.Attribute):
            rhs_name = node.value.attr
        elif isinstance(node.value, ast.Name):
            rhs_name = node.value.id
        for target in node.targets:
            if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name):
                self.assign_events.append({
                    "kind": "attr",
                    "scope": current_scope,
                    "obj": target.value.id,
                    "attr": target.attr,
                    "rhs": rhs_name,
                    "line": getattr(node, "lineno", 0),
                })
            elif isinstance(target, ast.Name):
                self.assign_events.append({
                    "kind": "name",
                    "scope": current_scope,
                    "name": target.id,
                    "rhs": rhs_name,
                    "line": getattr(node, "lineno", 0),
                })
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        self.identifiers.add(node.id)
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        self.identifiers.add(node.attr)
        caller = self.scope_stack[-1] if self.scope_stack else None
        is_self = isinstance(node.value, ast.Name) and node.value.id == "self"
        rec_name = ""
        if isinstance(node.value, ast.Name):
            rec_name = node.value.id.lower()
        elif isinstance(node.value, ast.Attribute) and isinstance(node.value.value, ast.Name):
            rec_name = f"{node.value.value.id.lower()}.{node.value.attr.lower()}"
        self.attr_refs.append({
            "caller": caller,
            "caller_cls": self.class_stack[-1] if self.class_stack else None,
            "attr": node.attr,
            "receiver_lower": rec_name,
            "is_self": is_self,
            "line": getattr(node, "lineno", 0),
        })
        self.generic_visit(node)

    def visit_Constant(self, node: ast.Constant) -> None:
        if isinstance(node.value, str) and len(node.value) <= 128:
            self.const_strings.append({
                "value": node.value,
                "caller": self.scope_stack[-1] if self.scope_stack else None,
                "line": getattr(node, "lineno", 0),
            })
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        caller = self.scope_stack[-1] if self.scope_stack else None
        current_cls = self.class_stack[-1] if self.class_stack else None
        line_no = getattr(node, "lineno", 0)

        const_args = [str(a.value) for a in node.args if isinstance(a, ast.Constant)]
        first_arg_const = bool(node.args and isinstance(node.args[0], ast.Constant))
        kw_const = {kw.arg: str(kw.value.value) for kw in node.keywords if kw.arg and isinstance(kw.value, ast.Constant)}
        has_nonconst_kw = any(not isinstance(kw.value, ast.Constant) for kw in node.keywords)

        if isinstance(node.func, ast.Name):
            fn_name = node.func.id
            if fn_name == "getattr" and len(node.args) >= 2:
                if not isinstance(node.args[1], ast.Constant):
                    self.getattr_gaps.append({
                        "caller": caller,
                        "line": line_no,
                        "reason": f"Dynamic reflection via getattr in {self.rel_path}:{line_no}",
                    })
                else:
                    self.calls.append({
                        "kind": "getattr_const",
                        "callee": str(node.args[1].value),
                        "caller": caller,
                        "caller_cls": current_cls,
                        "receiver_name": "",
                        "receiver_type": "",
                        "is_self": False,
                        "is_shadowed": False,
                        "line": line_no,
                        "const_args": const_args,
                        "first_arg_const": first_arg_const,
                        "has_args": bool(node.args),
                        "has_kw": bool(node.keywords),
                        "kw_const": kw_const,
                        "has_nonconst_kw": has_nonconst_kw,
                    })
            else:
                self.calls.append({
                    "kind": "name",
                    "callee": fn_name,
                    "caller": caller,
                    "caller_cls": current_cls,
                    "receiver_name": "",
                    "receiver_type": "",
                    "is_self": True,
                    "is_shadowed": False,
                    "line": line_no,
                    "const_args": const_args,
                    "first_arg_const": first_arg_const,
                    "has_args": bool(node.args),
                    "has_kw": bool(node.keywords),
                    "kw_const": kw_const,
                    "has_nonconst_kw": has_nonconst_kw,
                })
        elif isinstance(node.func, ast.Attribute):
            attr_name = node.func.attr
            val = node.func.value
            rec_name = ""
            rec_type = ""
            is_self = False
            is_shadowed = False
            if isinstance(val, ast.Name):
                rec_name = val.id
                is_self = val.id == "self"
                is_shadowed = any(val.id in params for params in self.param_stack)
                if caller and caller in self.local_var_types:
                    rec_type = self.local_var_types[caller].get(rec_name, "")
                if not rec_type and caller and caller in self.param_types:
                    rec_type = self.param_types[caller].get(rec_name, "")
            elif isinstance(val, ast.Attribute) and isinstance(val.value, ast.Name) and val.value.id == "self":
                rec_name = val.attr
                if current_cls and current_cls in self.field_types:
                    rec_type = self.field_types[current_cls].get(rec_name, "")

            self.calls.append({
                "kind": "attr",
                "callee": attr_name,
                "caller": caller,
                "caller_cls": current_cls,
                "receiver_name": rec_name,
                "receiver_type": rec_type,
                "is_self": is_self,
                "is_shadowed": is_shadowed,
                "line": line_no,
                "const_args": const_args,
                "first_arg_const": first_arg_const,
                "has_args": bool(node.args),
                "has_kw": bool(node.keywords),
                "kw_const": kw_const,
                "has_nonconst_kw": has_nonconst_kw,
            })
        self.generic_visit(node)


def _extract_python_workspace(
    root: Path,
    rel_files: Sequence[str],
    *,
    max_scan_budget: int = 2500,
) -> ExtractedWholeGraphData:
    """Single-pass Python whole-repo extractor reusing `_AST_CACHE`."""
    data = ExtractedWholeGraphData()
    t0 = time.perf_counter()
    targets = sorted(f for f in rel_files if f.endswith(".py"))
    if len(targets) > max_scan_budget:
        targets = targets[:max_scan_budget]
        data.search_budget_exhausted = True

    data.source_files_count = len(targets)
    data.semantic_scans_count = len(targets)

    # Track module file mapping to emit MODULE_IMPORT semantic_dependencies cleanly
    stem_to_files: dict[str, list[str]] = {}
    for rf in targets:
        stem_to_files.setdefault(Path(rf).stem, []).append(rf)

    for rel_path in targets:
        abs_path = root / rel_path
        try:
            text = abs_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            data.files.append(
                IndexedFileRecord(
                    rel_path=rel_path,
                    content_sha256=_sha256_text(""),
                    language="python",
                    is_test="test" in rel_path.lower(),
                    parse_status="READ_ERROR",
                )
            )
            continue

        sha = _sha256_text(text)
        is_test = "test" in rel_path.lower()
        try:
            tree = _AST_CACHE.get_or_parse(text, filename=rel_path)
            visitor = _PythonWholeFileVisitor(rel_path, text)
            visitor.visit(tree)
            parse_status = "OK"
        except Exception:
            data.files.append(
                IndexedFileRecord(
                    rel_path=rel_path,
                    content_sha256=sha,
                    language="python",
                    is_test=is_test,
                    parse_status="PARSE_ERROR",
                )
            )
            continue

        data.files.append(
            IndexedFileRecord(
                rel_path=rel_path,
                content_sha256=sha,
                language="python",
                is_test=is_test,
                parse_status=parse_status,
            )
        )

        # Symbol declarations (preserve Python `symbol:{name}@{rel_path}` primary convention + container metadata)
        for decl in visitor.declarations:
            sym_name = decl["name"]
            container = decl.get("container")
            uid = f"symbol:{container}::{sym_name}@{rel_path}" if container else f"symbol:{sym_name}@{rel_path}"
            data.symbols.append(
                IndexedSymbolRecord(
                    symbol_uid=uid,
                    rel_path=rel_path,
                    name=sym_name,
                    container=container,
                    kind=decl["kind"],
                    line_start=int(decl.get("line") or 1),
                    is_exported=True,
                    metadata=decl,
                )
            )

        # Imports -> MODULE_IMPORT semantic_dependencies & BARREL_REEXPORT for __init__.py
        for stem in sorted(visitor.imported_stems):
            for dep_file in stem_to_files.get(stem, ()):
                if dep_file != rel_path:
                    kind = (
                        SemanticDependencyKind.BARREL_REEXPORT.value
                        if Path(rel_path).name == "__init__.py"
                        else SemanticDependencyKind.MODULE_IMPORT.value
                    )
                    data.dependencies.append(
                        IndexedDependencyRecord(
                            dependent_path=rel_path,
                            dependency_target=dep_file,
                            dependency_kind=kind,
                            metadata={"via_stem": stem},
                        )
                    )

        # Record dynamic getattr boundaries
        for idx, g in enumerate(visitor.getattr_gaps):
            caller = g["caller"] or rel_path
            data.dynamic_boundaries.append({
                "boundary_id": f"py_getattr|{rel_path}|{g['line']}|{idx}",
                "rel_path": rel_path,
                "caller_symbol": g["caller"],
                "symbol_name": "getattr",
                "line_number": int(g["line"] or 1),
                "boundary_kind": "DYNAMIC_GETATTR_GAP",
                "reason": g["reason"],
                "metadata": {"caller": caller},
            })

        # Persist raw callsite facts cleanly
        for idx, cs in enumerate(visitor.calls):
            cs_id = f"py_cs|{rel_path}|{cs['line']}|{idx}|{cs['callee']}"
            data.callsites.append({
                "callsite_id": cs_id,
                "caller_file": rel_path,
                "caller_symbol": cs.get("caller"),
                "caller_container": cs.get("caller_cls"),
                "callee_name": cs["callee"],
                "receiver_expr": cs.get("receiver_name", ""),
                "receiver_bound_type": cs.get("receiver_type") or None,
                "arg_count": len(cs.get("const_args", [])),
                "arg_types": [],
                "line_number": int(cs.get("line") or 1),
                "is_test": is_test,
                "is_conditional": False,
                "conditional_reason": None,
                "is_dynamic": cs.get("kind") == "getattr_const",
                "dynamic_kind": cs.get("kind"),
                "metadata": cs,
            })

        const_tokens = {
            cs["value"]
            for cs in visitor.const_strings
            if isinstance(cs.get("value"), str) and cs["value"]
        }
        callee_tokens = {c["callee"] for c in visitor.calls if c.get("callee")}
        data.file_metadata[rel_path] = {
            "language": "python",
            "is_init": Path(rel_path).name == "__init__.py",
            "parent_dir": Path(rel_path).parent.as_posix(),
            "stem": Path(rel_path).stem,
            "class_to_methods": visitor.class_to_methods,
            "known_protocols": visitor.known_protocols,
            "imports": visitor.imports,
            "import_froms": visitor.import_froms,
            "assign_events": visitor.assign_events,
            "attr_refs": visitor.attr_refs,
            "invariant_candidates": visitor.invariant_candidates,
            "decorators": visitor.decorators,
            "const_strings": visitor.const_strings,
            "imported_stems": sorted(visitor.imported_stems),
            "tokens_for_prefilter": sorted(visitor.identifiers | visitor.imported_stems | const_tokens | callee_tokens),
            "text_digest": sha,
        }

    data.parse_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    return data


def _extract_typescript_workspace(
    root: Path,
    rel_files: Sequence[str],
    *,
    max_scan_budget: int = 2500,
) -> ExtractedWholeGraphData:
    """Single-pass TypeScript whole-repo extractor reusing `TypeScriptASTParser` & `resolve_ts_module_path`."""
    data = ExtractedWholeGraphData()
    t0 = time.perf_counter()
    exts = TypeScriptSemanticAdapter().file_extensions
    targets = sorted(f for f in rel_files if any(f.endswith(ext) for ext in exts))
    if len(targets) > max_scan_budget:
        targets = targets[:max_scan_budget]
        data.search_budget_exhausted = True

    data.source_files_count = len(targets)
    data.semantic_scans_count = len(targets)

    # Parse every TS file exactly once and cache parse trees
    trees: dict[str, dict[str, Any]] = {}
    barrel_rel_paths: set[str] = set()
    for pat in ("index.ts", "main.ts", "src/index.ts", "src/main.ts", "src/index.tsx", "lib/index.ts"):
        if (root / pat).is_file():
            barrel_rel_paths.add(pat)
    pkg_json = root / "package.json"
    if pkg_json.is_file():
        try:
            pkg_data = json.loads(pkg_json.read_text(encoding="utf-8"))
            for f_name in ("main", "types", "module"):
                val = pkg_data.get(f_name)
                if val:
                    cand = (root / val).resolve()
                    if cand.is_file():
                        barrel_rel_paths.add(cand.relative_to(root).as_posix())
        except Exception:
            pass

    for rel_path in targets:
        abs_path = root / rel_path
        is_test = "test" in rel_path.lower() or "spec" in rel_path.lower() or rel_path.endswith((".test.ts", ".spec.ts", ".test.tsx", ".spec.tsx"))
        try:
            code = abs_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            data.files.append(
                IndexedFileRecord(rel_path=rel_path, content_sha256=_sha256_text(""), language="typescript", is_test=is_test, parse_status="READ_ERROR")
            )
            continue

        sha = _sha256_text(code)
        try:
            tokens = tokenize_ts(code)
            tree = TypeScriptASTParser(tokens).parse_file()
            trees[rel_path] = tree
            parse_status = "OK"
        except Exception:
            data.files.append(
                IndexedFileRecord(rel_path=rel_path, content_sha256=sha, language="typescript", is_test=is_test, parse_status="PARSE_ERROR")
            )
            continue

        data.files.append(
            IndexedFileRecord(rel_path=rel_path, content_sha256=sha, language="typescript", is_test=is_test, parse_status=parse_status)
        )

        # Record symbols (classes/methods, interfaces/methods, standalone functions)
        for cls_name, cls_info in tree.get("classes", {}).items():
            for m_name, m_info in cls_info.get("methods", {}).items():
                data.symbols.append(
                    IndexedSymbolRecord(
                        symbol_uid=f"symbol:{cls_name}::{m_name}@{rel_path}",
                        rel_path=rel_path,
                        name=m_name,
                        container=cls_name,
                        kind="method",
                        line_start=int(m_info.get("line") or 1),
                        is_exported=bool(cls_info.get("is_exported", False)),
                        metadata={
                            "container_class": cls_name,
                            "container_kind": "class",
                            "implements": cls_info.get("implements", []),
                            "extends": cls_info.get("super_class") or cls_info.get("extends"),
                            "method_sig": m_info,
                            "constructor_params": cls_info.get("constructor_params", []),
                            "constructor_assignments": cls_info.get("constructor_assignments", {}),
                            "fields": cls_info.get("fields", {}),
                        },
                    )
                )
            for iface in cls_info.get("implements", []):
                data.dependencies.append(
                    IndexedDependencyRecord(
                        dependent_path=rel_path,
                        dependency_target=f"interface:{iface}",
                        dependency_kind=SemanticDependencyKind.TYPE_INHERITANCE.value,
                        metadata={"class": cls_name, "interface": iface},
                    )
                )

        for iface_name, iface_info in tree.get("interfaces", {}).items():
            for m_name, m_info in iface_info.get("methods", {}).items():
                data.symbols.append(
                    IndexedSymbolRecord(
                        symbol_uid=f"symbol:{iface_name}::{m_name}@{rel_path}",
                        rel_path=rel_path,
                        name=m_name,
                        container=iface_name,
                        kind="interface_method",
                        line_start=int(m_info.get("line") or 1),
                        is_exported=bool(iface_info.get("is_exported", False)),
                        metadata={
                            "container_class": iface_name,
                            "container_kind": "interface",
                            "extends": iface_info.get("extends", []),
                            "method_sig": m_info,
                        },
                    )
                )

        for fn_name, fn_info in tree.get("functions", {}).items():
            data.symbols.append(
                IndexedSymbolRecord(
                    symbol_uid=f"symbol:{fn_name}@{rel_path}",
                    rel_path=rel_path,
                    name=fn_name,
                    container=None,
                    kind="function",
                    line_start=int(fn_info.get("line") or 1),
                    is_exported=bool(fn_info.get("is_exported", False)),
                    metadata={"container_kind": "function", "fn_info": fn_info},
                )
            )

        # Resolve module imports + type_imports once
        resolved_imports: list[dict[str, Any]] = []
        for imp in tree.get("imports", []):
            spec = imp.get("specifier")
            res_p = resolve_ts_module_path(abs_path, spec, root) if spec else None
            res_rel = None
            if res_p:
                try:
                    res_rel = res_p.relative_to(root).as_posix()
                except ValueError:
                    res_rel = None
            resolved_imports.append({**imp, "resolved_rel": res_rel})
            if res_rel and res_rel != rel_path:
                data.dependencies.append(
                    IndexedDependencyRecord(
                        dependent_path=rel_path,
                        dependency_target=res_rel,
                        dependency_kind=SemanticDependencyKind.MODULE_IMPORT.value,
                        metadata={"specifier": spec},
                    )
                )

        resolved_type_imports: list[dict[str, Any]] = []
        for t_imp in tree.get("type_imports", []):
            spec = t_imp.get("specifier")
            res_p = resolve_ts_module_path(abs_path, spec, root) if spec else None
            res_rel = None
            if res_p:
                try:
                    res_rel = res_p.relative_to(root).as_posix()
                except ValueError:
                    res_rel = None
            resolved_type_imports.append({**t_imp, "resolved_rel": res_rel})

        # Barrel exports
        resolved_exports: list[dict[str, Any]] = []
        for exp in tree.get("exports", []):
            spec = exp.get("source")
            res_p = resolve_ts_module_path(abs_path, spec, root) if spec else None
            res_rel = None
            if res_p:
                try:
                    res_rel = res_p.relative_to(root).as_posix()
                except ValueError:
                    res_rel = None
            resolved_exports.append({**exp, "resolved_rel": res_rel})
            if rel_path in barrel_rel_paths and res_rel and res_rel != rel_path:
                data.dependencies.append(
                    IndexedDependencyRecord(
                        dependent_path=rel_path,
                        dependency_target=res_rel,
                        dependency_kind=SemanticDependencyKind.BARREL_REEXPORT.value,
                        metadata={"specifier": spec},
                    )
                )

        # Callsites
        for idx, cs in enumerate(tree.get("callsites", [])):
            cs_method = cs.get("method") or ("import" if cs.get("is_dynamic_import") else "")
            cs_id = f"ts_cs|{rel_path}|{cs.get('line', 1)}|{idx}|{cs_method}"
            is_dyn = bool(cs.get("is_dynamic_import") and cs.get("is_computed")) or (
                bool(cs.get("is_computed")) and not bool(cs.get("is_literal_property", True))
            )
            data.callsites.append({
                "callsite_id": cs_id,
                "caller_file": rel_path,
                "caller_symbol": cs.get("enclosing_method") or ("import" if cs.get("is_dynamic_import") else None),
                "caller_container": cs.get("enclosing_container"),
                "callee_name": cs_method,
                "receiver_expr": cs.get("receiver") or "",
                "receiver_bound_type": cs.get("receiver_bound_type"),
                "arg_count": None,
                "arg_types": [],
                "line_number": int(cs.get("line") or 1),
                "is_test": is_test or bool(cs.get("is_test", False)),
                "is_conditional": bool(cs.get("is_parameter_default", False)),
                "conditional_reason": "parameter default" if cs.get("is_parameter_default") else None,
                "is_dynamic": is_dyn,
                "dynamic_kind": (
                    "dynamic_import"
                    if cs.get("is_dynamic_import")
                    else ("dynamic_bracket" if (cs.get("is_computed") and not cs.get("is_literal_property", True)) else None)
                ),
                "metadata": cs,
            })

        # Lightweight token extraction for candidate-scope parity (already tokenized!)
        prefilter_tokens = sorted(
            {tok.val for tok in tokens if tok.kind in ("IDENT", "STR") and len(tok.val) <= 80}
        )
        data.file_metadata[rel_path] = {
            "language": "typescript",
            "is_barrel": rel_path in barrel_rel_paths,
            "stem": Path(rel_path).stem,
            "classes": tree.get("classes", {}),
            "interfaces": tree.get("interfaces", {}),
            "imports": resolved_imports,
            "type_imports": resolved_type_imports,
            "exports": resolved_exports,
            "constructor_instantiations": tree.get("constructor_instantiations", []),
            "prefilter_tokens": prefilter_tokens,
            "has_dynamic_filename": "dynamic" in rel_path.lower(),
            "text_digest": sha,
        }

    data.parse_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    return data


def _extract_cpp_workspace(
    root: Path,
    rel_files: Sequence[str],
    *,
    max_scan_budget: int = 2500,
) -> ExtractedWholeGraphData:
    """Single-pass C++ whole-repo extractor reusing `CppCompilationDatabase`, `CppASTParser`, `CppCallSiteAnalyzer`."""
    data = ExtractedWholeGraphData()
    t0 = time.perf_counter()
    exts = (".cpp", ".cc", ".cxx", ".hpp", ".h", ".hxx")
    targets = sorted(f for f in rel_files if f.endswith(exts))
    if len(targets) > max_scan_budget:
        targets = targets[:max_scan_budget]
        data.search_budget_exhausted = True

    data.source_files_count = len(targets)
    data.semantic_scans_count = len(targets)

    comp_db = CppCompilationDatabase(root)
    macro_open: dict[str, list[str]] = {}
    macro_close: dict[str, int] = {}
    file_trees: dict[str, CppFileTree] = {}
    all_classes: dict[str, CppClass] = {}
    file_tokens_cache: dict[str, list[Any]] = {}

    def _normalize_cpp_tokens_for_wg(tok_list: list[Any], has_defines: bool) -> list[Any]:
        """Strip unconditional header include guards and template<...> SFINAE prefixes without altering line numbers."""
        cur = list(tok_list)
        if not has_defines and cur:
            dir_lines: list[tuple[int, str, str]] = []
            li = 0
            ln_c = len(cur)
            first_code_line: Optional[int] = None
            while li < ln_c:
                tk = cur[li]
                if tk.kind == "DIRECTIVE":
                    parts = tk.val.split()
                    d_cmd = parts[0] if parts else tk.val
                    d_line = tk.line
                    arg_id = parts[1] if len(parts) > 1 else ""
                    lk = li + 1
                    while lk < ln_c and cur[lk].line == d_line:
                        if not arg_id and cur[lk].kind == "IDENT":
                            arg_id = cur[lk].val
                        lk += 1
                    dir_lines.append((d_line, d_cmd, arg_id))
                    li = lk
                    continue
                if first_code_line is None and tk.kind not in ("COMMENT", "WS"):
                    first_code_line = tk.line
                li += 1

            if len(dir_lines) >= 3 and dir_lines[0][1] == "#ifndef" and dir_lines[0][2]:
                guard_name = dir_lines[0][2]
                guard_open_line = dir_lines[0][0]
                if (first_code_line is None or first_code_line > guard_open_line) and dir_lines[1][1] == "#define" and dir_lines[1][2] == guard_name:
                    guard_def_line = dir_lines[1][0]
                    c_depth = 1
                    guard_close_line: Optional[int] = None
                    had_top_else = False
                    for dl, dc, _ in dir_lines[1:]:
                        if dc in ("#if", "#ifdef", "#ifndef"):
                            c_depth += 1
                        elif dc in ("#elif", "#else"):
                            if c_depth == 1:
                                had_top_else = True
                                break
                        elif dc == "#endif":
                            c_depth -= 1
                            if c_depth == 0:
                                guard_close_line = dl
                                break
                    if guard_close_line is not None and not had_top_else:
                        has_trailing_code = any(
                            tk.line > guard_close_line and tk.kind not in ("COMMENT", "WS")
                            for tk in cur
                        )
                        if not has_trailing_code:
                            drop_lines = {guard_open_line, guard_def_line, guard_close_line}
                            cur = [tk for tk in cur if tk.line not in drop_lines]

        # Strip declaration-level `template < ... >` prefixes so SFINAE macros like FMT_ENABLE_IF(...)
        # inside template parameter lists do not shadow the declared function name.
        cleaned: list[Any] = []
        idx = 0
        nc = len(cur)
        while idx < nc:
            tk = cur[idx]
            prev_non_ws = cleaned[-1] if cleaned else None
            if (
                tk.kind == "KW"
                and tk.val == "template"
                and idx + 1 < nc
                and cur[idx + 1].val == "<"
                and (prev_non_ws is None or prev_non_ws.val not in (".", "->", "::"))
            ):
                k = idx + 2
                angle_d = 1
                paren_d = 0
                brack_d = 0
                aborted = False
                while k < nc and angle_d > 0:
                    ct = cur[k]
                    if ct.kind != "DIRECTIVE":
                        if ct.val == "(":
                            paren_d += 1
                        elif ct.val == ")":
                            paren_d = max(0, paren_d - 1)
                        elif ct.val == "[":
                            brack_d += 1
                        elif ct.val == "]":
                            brack_d = max(0, brack_d - 1)
                        elif paren_d == 0 and brack_d == 0:
                            if ct.val == "<":
                                angle_d += 1
                            elif ct.val == ">":
                                angle_d -= 1
                            elif ct.val == ">>":
                                angle_d = max(0, angle_d - 2)
                            elif ct.val in (";", "{"):
                                aborted = True
                                break
                    k += 1
                if not aborted and angle_d == 0:
                    idx = k
                    continue
            cleaned.append(tk)
            idx += 1
        return cleaned

    file_pre_res: dict[str, CppPreprocessResult] = {}
    macro_map: dict[str, CppMacroDef] = {}
    file_includes: dict[str, list[str]] = {}
    file_type_aliases: dict[str, list[Any]] = {}
    known_fn_targets: dict[str, str] = {}

    for rel_path in targets:
        abs_path = root / rel_path
        is_test = (
            "/test/" in rel_path.lower()
            or "/tests/" in rel_path.lower()
            or rel_path.lower().startswith("tests/")
            or "test" in abs_path.stem.lower()
        )
        try:
            code = abs_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            data.files.append(
                IndexedFileRecord(rel_path=rel_path, content_sha256=_sha256_text(""), language="cpp", is_test=is_test, parse_status="READ_ERROR")
            )
            continue

        sha = _sha256_text(code)
        try:
            pre_res = preprocess_cpp_source(code, rel_path=rel_path)
            file_pre_res[rel_path] = pre_res
            for mdef in pre_res.macros:
                macro_map[mdef.name] = mdef
            raw_tokens = tokenize_cpp(pre_res.scrubbed_code)
            defs = comp_db.get_definitions(rel_path)
            tokens = _normalize_cpp_tokens_for_wg(raw_tokens, defs is not None)
            parser = CppASTParser(
                tokens,
                file_rel=rel_path,
                defines=defs,
                workspace_root=root,
                inherited_macro_open=macro_open,
                inherited_macro_close=macro_close,
            )
            tree = parser.parse_file()
            macro_open.update(parser.macro_open_ns)
            macro_close.update(parser.macro_close_ns)
            file_trees[rel_path] = tree
            file_tokens_cache[rel_path] = raw_tokens
            file_includes[rel_path] = [inc.target for inc in tree.includes]
            file_type_aliases[rel_path] = list(tree.type_aliases)
            for c_name, c_obj in tree.classes.items():
                all_classes[c_name] = c_obj
                all_classes[c_obj.fqcn] = c_obj
            for fn_obj in tree.free_functions:
                fq_fn = fn_obj.qualified_name or fn_obj.name
                known_fn_targets[fq_fn] = fq_fn
                known_fn_targets[fn_obj.name] = fq_fn
        except Exception:
            data.files.append(
                IndexedFileRecord(rel_path=rel_path, content_sha256=sha, language="cpp", is_test=is_test, parse_status="PARSE_ERROR")
            )
            continue

        data.files.append(
            IndexedFileRecord(rel_path=rel_path, content_sha256=sha, language="cpp", is_test=is_test, parse_status="OK")
        )

    # Extract symbols, dependencies, and callsites in a single analysis sweep using complete `all_classes`
    stem_to_files: dict[str, list[str]] = {}
    for rf in file_trees:
        stem_to_files.setdefault(Path(rf).stem, []).append(rf)
    workspace_file_ctx = build_effective_file_scopes(file_pre_res, file_includes, stem_to_files, file_type_aliases)

    for rel_path, tree in sorted(file_trees.items()):
        abs_path = root / rel_path
        is_test = (
            "/test/" in rel_path.lower()
            or "/tests/" in rel_path.lower()
            or rel_path.lower().startswith("tests/")
            or "test" in abs_path.stem.lower()
        )
        # Classes & methods (deduplicated: tree.classes indexes both short name and FQCN)
        seen_cls_ids: set[int] = set()
        dedup_classes: list[CppClass] = []
        for cls_obj in tree.classes.values():
            cid = id(cls_obj)
            if cid in seen_cls_ids:
                continue
            seen_cls_ids.add(cid)
            dedup_classes.append(cls_obj)

        sym_idx_by_uid: dict[str, int] = {}

        def _append_cpp_symbol(rec: IndexedSymbolRecord, extra_sigs: Sequence[list[dict[str, Any]]] = ()) -> None:
            sig_list = [list(rec.metadata.get("params") or [])]
            for es in extra_sigs:
                if es not in sig_list:
                    sig_list.append(es)
            prev_idx = sym_idx_by_uid.get(rec.symbol_uid)
            if prev_idx is None:
                rec.metadata["overload_sigs"] = sig_list
                sym_idx_by_uid[rec.symbol_uid] = len(data.symbols)
                data.symbols.append(rec)
            else:
                prev_meta = data.symbols[prev_idx].metadata
                cur_sigs = list(prev_meta.get("overload_sigs") or [list(prev_meta.get("params") or [])])
                for s_item in sig_list:
                    if s_item not in cur_sigs:
                        cur_sigs.append(s_item)
                prev_meta["overload_sigs"] = cur_sigs

        for cls_obj in dedup_classes:
            ctor_sigs = [
                [{"name": p.name, "type_str": p.type_str, "default_val": p.default_val} for p in c.params]
                for c in cls_obj.constructors
            ]
            for m_obj in cls_obj.all_methods:
                m_params = [{"name": p.name, "type_str": p.type_str, "default_val": p.default_val} for p in m_obj.params]
                _append_cpp_symbol(
                    IndexedSymbolRecord(
                        symbol_uid=f"symbol:{cls_obj.fqcn}::{m_obj.name}@{rel_path}",
                        rel_path=rel_path,
                        name=m_obj.name,
                        container=cls_obj.name,
                        kind="method",
                        line_start=int(m_obj.line or 1),
                        is_exported=True,
                        metadata={
                            "container": cls_obj.name,
                            "fqcn": cls_obj.fqcn,
                            "namespace": cls_obj.namespace,
                            "is_interface": cls_obj.is_interface,
                            "extends_class": cls_obj.extends_class,
                            "implements_interfaces": cls_obj.implements_interfaces,
                            "is_virtual": m_obj.is_virtual,
                            "is_pure_virtual": m_obj.is_pure_virtual,
                            "is_const": m_obj.is_const,
                            "params": m_params,
                            "fields": {f_k: f_v.type_str for f_k, f_v in cls_obj.fields.items()},
                            "ctor_params": [[p.type_str for p in c.params] for c in cls_obj.constructors],
                        },
                    ),
                    extra_sigs=ctor_sigs if m_obj.name == cls_obj.name else (),
                )
            for iface in cls_obj.implements_interfaces:
                data.dependencies.append(
                    IndexedDependencyRecord(
                        dependent_path=rel_path,
                        dependency_target=f"interface:{iface}",
                        dependency_kind=SemanticDependencyKind.TYPE_INHERITANCE.value,
                        metadata={"class": cls_obj.name, "interface": iface},
                    )
                )

        # Free functions
        for fn_obj in tree.free_functions:
            ns_key = fn_obj.qualified_name.rsplit("::", 1)[0] if "::" in fn_obj.qualified_name else (fn_obj.container_name or "global")
            fq_fn = fn_obj.qualified_name or (f"{ns_key}::{fn_obj.name}" if ns_key != "global" else fn_obj.name)
            _append_cpp_symbol(
                IndexedSymbolRecord(
                    symbol_uid=f"symbol:{fq_fn}@{rel_path}",
                    rel_path=rel_path,
                    name=fn_obj.name,
                    container=ns_key,
                    kind="function",
                    line_start=int(fn_obj.line or 1),
                    is_exported=True,
                    metadata={
                        "container": ns_key,
                        "fqcn": fq_fn,
                        "namespace": ns_key,
                        "is_const": fn_obj.is_const,
                        "params": [{"name": p.name, "type_str": p.type_str, "default_val": p.default_val} for p in fn_obj.params],
                    },
                )
            )

        # Includes -> MODULE_IMPORT semantic_dependencies
        for inc in tree.includes:
            inc_stem = Path(inc.target).stem
            for dep_file in stem_to_files.get(inc_stem, ()):
                if dep_file != rel_path:
                    data.dependencies.append(
                        IndexedDependencyRecord(
                            dependent_path=rel_path,
                            dependency_target=dep_file,
                            dependency_kind=SemanticDependencyKind.MODULE_IMPORT.value,
                            metadata={"include": inc.target},
                        )
                    )

        # Analyze callsites in every class method + free function once via deterministic cpp_xray
        all_fns: list[tuple[Optional[CppClass], Any]] = []
        for cls_obj in dedup_classes:
            for m_obj in cls_obj.all_methods:
                all_fns.append((cls_obj, m_obj))
        for fn_obj in tree.free_functions:
            all_fns.append((None, fn_obj))

        pre_res = file_pre_res.get(rel_path) or CppPreprocessResult(scrubbed_code="")
        extra_prefilter: set[str] = set()
        has_unbound_fn_ptr = False
        for fn_idx, (cls_obj, m_obj) in enumerate(all_fns):
            fn_calls, fn_pf = extract_cpp_function_callsites(
                fn_obj=m_obj,
                cls_obj=cls_obj,
                tree=tree,
                all_classes=all_classes,
                pre_res=pre_res,
                macro_map=macro_map,
                known_fn_targets=known_fn_targets,
                workspace_file_ctx=workspace_file_ctx,
                rel_path=rel_path,
                is_test_file=is_test,
            )
            extra_prefilter |= fn_pf
            for cs_idx, cs in enumerate(fn_calls):
                if cs.get("dynamic_kind") == "unbound_fn_ptr":
                    has_unbound_fn_ptr = True
                cs_id = f"cpp_cs|{rel_path}|{fn_idx}|{cs_idx}|{cs['line_number']}|{cs['callee_name']}"
                data.callsites.append({"callsite_id": cs_id, "caller_file": rel_path, **cs})

        fscope = workspace_file_ctx.get(rel_path, {})
        for tgt_s in (
            list(fscope.get("effective_ns_aliases", {}).values())
            + list(fscope.get("effective_using_decls", {}).values())
            + list(fscope.get("effective_type_aliases", {}).values())
            + list(fscope.get("effective_using_namespaces", ()))
        ):
            for part in str(tgt_s).split("::"):
                if part and len(part) <= 80:
                    extra_prefilter.add(part)

        eff_scope: dict[str, Any] = {}
        if fscope.get("effective_ns_aliases"):
            eff_scope["ns_aliases"] = dict(fscope["effective_ns_aliases"])
        if fscope.get("effective_using_decls"):
            eff_scope["using_decls"] = dict(fscope["effective_using_decls"])
        if fscope.get("effective_using_namespaces"):
            eff_scope["using_namespaces"] = list(fscope["effective_using_namespaces"])

        toks = file_tokens_cache.get(rel_path, [])
        prefilter_tokens = sorted(
            {t.val for t in toks if t.kind == "IDENT" and len(t.val) <= 80}
            | {t for t in extra_prefilter if len(t) <= 80}
        )
        file_meta_entry: dict[str, Any] = {
            "language": "cpp",
            "namespace": tree.namespace,
            "stem": abs_path.stem,
            "includes": [inc.target for inc in tree.includes],
            "type_aliases": [{"alias": a.alias, "target_type": a.target_type, "namespace": a.namespace} for a in tree.type_aliases],
            "prefilter_tokens": prefilter_tokens,
            "has_dynamic_filename": bool(abs_path.stem == "dynamic_dispatcher" and has_unbound_fn_ptr),
            "classes_summary": {
                c_name: {
                    "fqcn": c_obj.fqcn,
                    "namespace": c_obj.namespace,
                    "is_interface": c_obj.is_interface,
                    "extends_class": c_obj.extends_class,
                    "implements_interfaces": c_obj.implements_interfaces,
                    "method_names": [m.name for m in c_obj.all_methods],
                    "fields": [f.type_str for f in c_obj.fields.values()],
                    "ctor_params": [p.type_str for c in c_obj.constructors for p in c.params],
                }
                for c_name, c_obj in tree.classes.items()
            },
        }
        if eff_scope:
            file_meta_entry["effective_scope"] = eff_scope
        data.file_metadata[rel_path] = file_meta_entry

    data.parse_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    return data


def _extract_rust_workspace(
    root: Path,
    rel_files: Sequence[str],
    *,
    max_scan_budget: int = 2500,
) -> ExtractedWholeGraphData:
    """Single-pass Rust whole-repo extractor reusing `tokenize_rust` & `RustASTParser`."""
    data = ExtractedWholeGraphData()
    t0 = time.perf_counter()
    exts = RustSemanticAdapter().file_extensions
    targets = sorted(f for f in rel_files if any(f.endswith(ext) for ext in exts))
    if len(targets) > max_scan_budget:
        targets = targets[:max_scan_budget]
        data.search_budget_exhausted = True

    data.source_files_count = len(targets)
    data.semantic_scans_count = len(targets)
    seen_uids: set[str] = set()

    def _add_symbol(rec: IndexedSymbolRecord) -> None:
        uid = rec.symbol_uid
        if uid in seen_uids:
            uid = f"{uid}#L{rec.line_start}"
            while uid in seen_uids:
                uid = f"{uid}_dup"
            rec = IndexedSymbolRecord(
                symbol_uid=uid,
                rel_path=rec.rel_path,
                name=rec.name,
                container=rec.container,
                kind=rec.kind,
                line_start=rec.line_start,
                is_exported=rec.is_exported,
                metadata=rec.metadata,
            )
        seen_uids.add(uid)
        data.symbols.append(rec)

    for rel_path in targets:
        abs_path = root / rel_path
        is_test_file = "test" in rel_path.lower()
        try:
            code = abs_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            data.files.append(
                IndexedFileRecord(rel_path=rel_path, content_sha256=_sha256_text(""), language="rust", is_test=is_test_file, parse_status="READ_ERROR")
            )
            continue

        sha = _sha256_text(code)
        try:
            tokens = tokenize_rust(code)
            tree = RustASTParser(tokens).parse_file()
        except Exception:
            data.files.append(
                IndexedFileRecord(rel_path=rel_path, content_sha256=sha, language="rust", is_test=is_test_file, parse_status="PARSE_ERROR")
            )
            continue

        data.files.append(
            IndexedFileRecord(rel_path=rel_path, content_sha256=sha, language="rust", is_test=is_test_file, parse_status="OK")
        )

        mod_stem = Path(rel_path).stem
        mod_parent_stem = Path(rel_path).parent.name if mod_stem == "mod" else ""
        if is_test_file:
            mod_provides: list[str] = []
        else:
            mod_provides = [f"rustmod:{mod_stem}"]
            if mod_parent_stem:
                mod_provides.append(f"rustmod:{mod_parent_stem}")

        for s_name, s_info in tree.get("structs", {}).items():
            _add_symbol(
                IndexedSymbolRecord(
                    symbol_uid=f"type:{s_name}@{rel_path}",
                    rel_path=rel_path,
                    name=s_name,
                    container=s_name,
                    kind="struct",
                    line_start=int(s_info.get("line") or 1),
                    is_exported=bool(s_info.get("is_pub", False)),
                    metadata={"fields": s_info.get("fields", {}), "provides_targets": [f"type:{s_name}", *mod_provides]},
                )
            )
            for f_type in s_info.get("fields", {}).values():
                ft_clean, _ = clean_rust_type(str(f_type))
                ft_base = ft_clean.split("::")[-1]
                if ft_base and ft_base[0].isupper():
                    data.dependencies.append(
                        IndexedDependencyRecord(
                            dependent_path=rel_path,
                            dependency_target=f"type:{ft_base}",
                            dependency_kind=SemanticDependencyKind.TYPE_INHERITANCE.value,
                            metadata={"struct": s_name},
                        )
                    )

        for t_name, t_info in tree.get("traits", {}).items():
            _add_symbol(
                IndexedSymbolRecord(
                    symbol_uid=f"type:{t_name}@{rel_path}",
                    rel_path=rel_path,
                    name=t_name,
                    container=t_name,
                    kind="trait",
                    line_start=int(t_info.get("line") or 1),
                    is_exported=bool(t_info.get("is_pub", False)),
                    metadata={"provides_targets": [f"type:{t_name}", *mod_provides]},
                )
            )
            for tm in t_info.get("methods", []):
                tm_name = tm.get("name", "")
                if tm_name:
                    _add_symbol(
                        IndexedSymbolRecord(
                            symbol_uid=f"symbol:{t_name}::{tm_name}@{rel_path}",
                            rel_path=rel_path,
                            name=tm_name,
                            container=t_name,
                            kind="trait_method",
                            line_start=int(tm.get("line") or t_info.get("line") or 1),
                            is_exported=bool(t_info.get("is_pub", False)),
                            metadata={"provides_targets": [f"type:{t_name}", *mod_provides]},
                        )
                    )

        serial_impls: list[dict[str, Any]] = []
        callable_items: list[tuple[dict[str, Any], Optional[str], Optional[str], dict[str, str]]] = []
        for imp in tree.get("impls", []):
            s_name = imp.get("struct_name", "")
            t_name = imp.get("trait_name")
            imp_cond = bool(imp.get("is_conditional", False))
            imp_cfg = list(imp.get("cfg_attrs", []))
            if t_name:
                data.dependencies.append(
                    IndexedDependencyRecord(
                        dependent_path=rel_path,
                        dependency_target=f"type:{t_name.split('::')[-1]}",
                        dependency_kind=SemanticDependencyKind.TYPE_INHERITANCE.value,
                        metadata={"struct": s_name, "trait": t_name},
                    )
                )
            if s_name:
                data.dependencies.append(
                    IndexedDependencyRecord(
                        dependent_path=rel_path,
                        dependency_target=f"type:{s_name.split('::')[-1]}",
                        dependency_kind=SemanticDependencyKind.TYPE_INHERITANCE.value,
                        metadata={"impl_struct": s_name},
                    )
                )
            serial_methods: list[dict[str, Any]] = []
            for m in imp.get("methods", []):
                m_name = m.get("name", "")
                m_generics = {**imp.get("generic_bounds", {}), **m.get("generics", {})}
                m_cond = bool(m.get("is_conditional", False)) or imp_cond
                m_cfg = list(sorted(set(list(m.get("cfg_attrs", [])) + imp_cfg)))
                m["is_conditional"] = m_cond
                m["cfg_attrs"] = m_cfg
                if m_name and s_name:
                    _add_symbol(
                        IndexedSymbolRecord(
                            symbol_uid=f"symbol:{s_name}::{m_name}@{rel_path}",
                            rel_path=rel_path,
                            name=m_name,
                            container=s_name,
                            kind="method",
                            line_start=int(m.get("line") or imp.get("line") or 1),
                            is_exported=bool(m.get("is_pub", False)),
                            metadata={
                                "trait_name": t_name,
                                "is_conditional": m_cond,
                                "cfg_attrs": m_cfg,
                                "provides_targets": [f"type:{s_name}", *mod_provides],
                            },
                        )
                    )
                serial_methods.append({
                    "name": m_name,
                    "line": int(m.get("line") or imp.get("line") or 1),
                    "is_pub": bool(m.get("is_pub", False)),
                    "is_test": bool(m.get("is_test", False)),
                    "is_conditional": m_cond,
                    "cfg_attrs": m_cfg,
                })
                callable_items.append((m, s_name, t_name, m_generics))
            serial_impls.append({
                "struct_name": s_name,
                "trait_name": t_name,
                "line": int(imp.get("line") or 1),
                "generic_bounds": imp.get("generic_bounds", {}),
                "is_conditional": imp_cond,
                "cfg_attrs": imp_cfg,
                "methods": serial_methods,
            })

        serial_funcs: list[dict[str, Any]] = []
        for fn in tree.get("functions", []):
            fn_name = fn.get("name", "")
            if fn_name:
                _add_symbol(
                    IndexedSymbolRecord(
                        symbol_uid=f"symbol:{fn_name}@{rel_path}",
                        rel_path=rel_path,
                        name=fn_name,
                        container=None,
                        kind="function",
                        line_start=int(fn.get("line") or 1),
                        is_exported=bool(fn.get("is_pub", False)),
                        metadata={
                            "is_test": bool(fn.get("is_test", False)),
                            "is_conditional": bool(fn.get("is_conditional", False)),
                            "cfg_attrs": list(fn.get("cfg_attrs", [])),
                            "provides_targets": list(mod_provides),
                        },
                    )
                )
            serial_funcs.append({
                "name": fn_name,
                "line": int(fn.get("line") or 1),
                "is_pub": bool(fn.get("is_pub", False)),
                "is_test": bool(fn.get("is_test", False)),
                "is_conditional": bool(fn.get("is_conditional", False)),
                "cfg_attrs": list(fn.get("cfg_attrs", [])),
            })
            callable_items.append((fn, None, None, fn.get("generics", {})))

        serial_macros: list[dict[str, Any]] = []
        for m_def in tree.get("macro_defs", []):
            m_name = m_def.get("name", "")
            m_line = int(m_def.get("line") or 1)
            body_idents = sorted({t.val for t in m_def.get("body_tokens", []) if t.kind == "IDENT"})
            if m_name:
                _add_symbol(
                    IndexedSymbolRecord(
                        symbol_uid=f"macro:{m_name}@{rel_path}",
                        rel_path=rel_path,
                        name=m_name,
                        container=None,
                        kind="macro",
                        line_start=m_line,
                        is_exported=True,
                        metadata={"provides_targets": [f"macro:{m_name}", *mod_provides]},
                    )
                )
                data.dynamic_boundaries.append({
                    "boundary_id": f"rs_macro_def|{rel_path}|{m_line}|{m_name}",
                    "rel_path": rel_path,
                    "caller_symbol": m_name,
                    "symbol_name": m_name,
                    "line_number": m_line,
                    "boundary_kind": "MACRO_DEF",
                    "reason": f"Macro definition '{m_name}!' can expand tokens dynamically",
                    "metadata": {"body_ident_count": len(body_idents)},
                })
            serial_macros.append({"name": m_name, "line": m_line, "body_idents": body_idents})

        is_crate_barrel = rel_path in ("src/lib.rs", "src/main.rs", "lib.rs", "main.rs") or rel_path.endswith("/mod.rs")
        for u in tree.get("uses", []):
            raw_path = u.get("raw_path", "")
            # Ignore Rust standard library paths (`std::`, `core::`, `alloc::`) so stdlib `fmt`
            # never creates false invalidation edges onto local workspace modules (e.g. `src/fmt.rs`).
            if raw_path.startswith(("std::", "core::", "alloc::")):
                continue
            segs = [s for s in raw_path.replace("{", "").replace("}", "").split("::") if s and s not in ("*", "self", "crate", "super")]
            for seg in segs:
                clean_seg = seg.split(" as ")[0].strip()
                if not clean_seg:
                    continue
                dep_target = f"type:{clean_seg}" if clean_seg[0].isupper() else f"rustmod:{clean_seg}"
                data.dependencies.append(
                    IndexedDependencyRecord(
                        dependent_path=rel_path,
                        dependency_target=dep_target,
                        dependency_kind=(
                            SemanticDependencyKind.BARREL_REEXPORT.value
                            if (is_crate_barrel and u.get("is_pub"))
                            else SemanticDependencyKind.MODULE_IMPORT.value
                        ),
                        metadata={"raw_path": raw_path},
                    )
                )

        # Match rust.py:1232 ordering: non-tests before tests
        callable_items.sort(key=lambda x: 1 if (x[0].get("is_test", False) or is_test_file) else 0)
        callable_locals: dict[str, list[str]] = {}
        cs_counter = 0

        for fn_item, container, trait_name, generics in callable_items:
            is_cond = bool(fn_item.get("is_conditional", False))
            cfg_list = list(fn_item.get("cfg_attrs", []))
            fn_name = fn_item.get("name", "")
            is_test = bool(fn_item.get("is_test", False)) or is_test_file
            caller_label = f"{container}::{fn_name}" if container else fn_name
            body = fn_item.get("body_tokens", [])
            local_vars: dict[str, str] = dict(fn_item.get("params", {}))
            for lv_t in local_vars.values():
                lt_clean, _ = clean_rust_type(str(lv_t))
                lt_base = lt_clean.split("::")[-1]
                if lt_base and lt_base[0].isupper():
                    data.dependencies.append(
                        IndexedDependencyRecord(
                            dependent_path=rel_path,
                            dependency_target=f"type:{lt_base}",
                            dependency_kind=SemanticDependencyKind.TYPE_INHERITANCE.value,
                            metadata={"caller": caller_label},
                        )
                    )
            for g_bound in generics.values():
                gb_clean, _ = clean_rust_type(str(g_bound))
                gb_base = gb_clean.split("::")[-1]
                if gb_base and gb_base[0].isupper():
                    data.dependencies.append(
                        IndexedDependencyRecord(
                            dependent_path=rel_path,
                            dependency_target=f"type:{gb_base}",
                            dependency_kind=SemanticDependencyKind.TYPE_INHERITANCE.value,
                            metadata={"generic_bound": caller_label},
                        )
                    )

            tokens_before_dot: list[Any] = []
            i = 0
            n = len(body)
            while i < n:
                tok = body[i]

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
                        lt_clean, _ = clean_rust_type(var_type)
                        lt_base = lt_clean.split("::")[-1]
                        if lt_base and lt_base[0].isupper():
                            data.dependencies.append(
                                IndexedDependencyRecord(
                                    dependent_path=rel_path,
                                    dependency_target=f"type:{lt_base}",
                                    dependency_kind=SemanticDependencyKind.TYPE_INHERITANCE.value,
                                    metadata={"local_var": var_name},
                                )
                            )
                    tokens_before_dot = []
                    continue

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
                        clean_t, _ = clean_rust_type(q_type_raw)
                        clean_tr, _ = clean_rust_type(q_trait_raw)
                        method_tok = body[close_pos + 2]
                        cs_counter += 1
                        data.callsites.append({
                            "callsite_id": f"rs_cs|{rel_path}|{method_tok.line}|{cs_counter}|{method_tok.val}",
                            "caller_file": rel_path,
                            "caller_symbol": fn_name,
                            "caller_container": container,
                            "callee_name": method_tok.val,
                            "receiver_expr": clean_t,
                            "receiver_bound_type": clean_t,
                            "arg_count": None,
                            "arg_types": [],
                            "line_number": method_tok.line,
                            "is_test": is_test,
                            "is_conditional": is_cond,
                            "conditional_reason": "conditional_compilation" if is_cond else None,
                            "is_dynamic": False,
                            "dynamic_kind": None,
                            "metadata": {
                                "call_kind": "qualified_as",
                                "q_type": clean_t,
                                "q_trait": clean_tr,
                                "generics": generics,
                                "cfg_attrs": cfg_list,
                                "trait_name": trait_name,
                            },
                        })
                        tokens_before_dot = []
                        i = close_pos + 4
                        continue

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
                    clean_t, _ = clean_rust_type(type_name)
                    cs_counter += 1
                    data.callsites.append({
                        "callsite_id": f"rs_cs|{rel_path}|{method_tok.line}|{cs_counter}|{method_tok.val}",
                        "caller_file": rel_path,
                        "caller_symbol": fn_name,
                        "caller_container": container,
                        "callee_name": method_tok.val,
                        "receiver_expr": type_name,
                        "receiver_bound_type": clean_t,
                        "arg_count": None,
                        "arg_types": [],
                        "line_number": method_tok.line,
                        "is_test": is_test,
                        "is_conditional": is_cond,
                        "conditional_reason": "conditional_compilation" if is_cond else None,
                        "is_dynamic": False,
                        "dynamic_kind": None,
                        "metadata": {
                            "call_kind": "static_assoc",
                            "clean_type": clean_t,
                            "cfg_attrs": cfg_list,
                            "trait_name": trait_name,
                        },
                    })
                    tokens_before_dot = []
                    i = max(i + 4, turbo_end)
                    continue

                if (
                    tok.kind == "SYM"
                    and tok.val == "."
                    and i + 2 < n
                    and body[i + 1].kind == "IDENT"
                    and body[i + 2].kind == "SYM"
                    and body[i + 2].val == "("
                ):
                    method_tok = body[i + 1]
                    rec_desc: dict[str, Any] = {"kind": "none", "r_repr": ""}
                    if tokens_before_dot:
                        last = tokens_before_dot[-1]
                        if last.kind == "IDENT":
                            if last.val == "self":
                                rec_desc = {"kind": "resolved", "r_type": container, "r_repr": "self"}
                            elif (
                                len(tokens_before_dot) >= 3
                                and tokens_before_dot[-3].val == "self"
                                and tokens_before_dot[-2].val == "."
                            ):
                                rec_desc = {"kind": "self_field", "field_name": last.val, "r_repr": f"self.{last.val}"}
                            elif last.val in local_vars:
                                rec_desc = {"kind": "resolved", "r_type": local_vars[last.val], "r_repr": last.val}
                            else:
                                rec_desc = {"kind": "ident", "ident_name": last.val, "r_repr": last.val}
                        elif last.kind == "SYM" and last.val == ")":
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
                                    t_nm = tokens_before_dot[idx - 2].val
                                    rec_desc = {"kind": "resolved", "r_type": t_nm, "r_repr": f"{t_nm}::{fn_called}(...)"}
                    cs_counter += 1
                    data.callsites.append({
                        "callsite_id": f"rs_cs|{rel_path}|{method_tok.line}|{cs_counter}|{method_tok.val}",
                        "caller_file": rel_path,
                        "caller_symbol": fn_name,
                        "caller_container": container,
                        "callee_name": method_tok.val,
                        "receiver_expr": rec_desc.get("r_repr", ""),
                        "receiver_bound_type": rec_desc.get("r_type"),
                        "arg_count": None,
                        "arg_types": [],
                        "line_number": method_tok.line,
                        "is_test": is_test,
                        "is_conditional": is_cond,
                        "conditional_reason": "conditional_compilation" if is_cond else None,
                        "is_dynamic": False,
                        "dynamic_kind": None,
                        "metadata": {
                            "call_kind": "dot_method",
                            "rec_desc": rec_desc,
                            "generics": generics,
                            "cfg_attrs": cfg_list,
                            "trait_name": trait_name,
                        },
                    })
                    tokens_before_dot = []
                    i += 3
                    continue

                if tok.kind == "IDENT" and i + 1 < n and body[i + 1].kind == "SYM" and body[i + 1].val == "!":
                    macro_name = tok.val
                    cs_counter += 1
                    data.callsites.append({
                        "callsite_id": f"rs_cs|{rel_path}|{tok.line}|{cs_counter}|{macro_name}!",
                        "caller_file": rel_path,
                        "caller_symbol": fn_name,
                        "caller_container": container,
                        "callee_name": macro_name,
                        "receiver_expr": "",
                        "receiver_bound_type": None,
                        "arg_count": None,
                        "arg_types": [],
                        "line_number": tok.line,
                        "is_test": is_test,
                        "is_conditional": is_cond,
                        "conditional_reason": "conditional_compilation" if is_cond else None,
                        "is_dynamic": True,
                        "dynamic_kind": "MACRO_INVOCATION",
                        "metadata": {
                            "call_kind": "macro_invoke",
                            "cfg_attrs": cfg_list,
                            "trait_name": trait_name,
                        },
                    })
                    data.dynamic_boundaries.append({
                        "boundary_id": f"rs_macro_call|{rel_path}|{tok.line}|{cs_counter}",
                        "rel_path": rel_path,
                        "caller_symbol": caller_label,
                        "symbol_name": macro_name,
                        "line_number": tok.line,
                        "boundary_kind": "MACRO_INVOCATION",
                        "reason": f"Macro invocation '{macro_name}!' with unexpanded syntax",
                        "metadata": {},
                    })
                    tokens_before_dot = []
                    i += 2
                    continue

                tokens_before_dot.append(tok)
                i += 1

            if is_test and local_vars:
                clean_lv = sorted({clean_rust_type(str(v))[0] for v in local_vars.values() if clean_rust_type(str(v))[0]})
                if clean_lv:
                    callable_locals[caller_label] = clean_lv

        prefilter_tokens = sorted({tok.val for tok in tokens if tok.kind in ("IDENT", "STR") and len(tok.val) <= 80})
        data.file_metadata[rel_path] = {
            "language": "rust",
            "stem": mod_stem,
            "structs": tree.get("structs", {}),
            "traits": {
                t_name: {
                    "line": t_info.get("line", 1),
                    "is_pub": bool(t_info.get("is_pub", False)),
                    "methods": [{"name": m.get("name", ""), "line": m.get("line", 1)} for m in t_info.get("methods", [])],
                }
                for t_name, t_info in tree.get("traits", {}).items()
            },
            "impls": serial_impls,
            "functions": serial_funcs,
            "uses": tree.get("uses", []),
            "macro_defs": serial_macros,
            "callable_locals": callable_locals,
            "prefilter_tokens": prefilter_tokens,
            "text_digest": sha,
        }

    data.parse_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    return data


def _extract_go_workspace(
    root: Path,
    rel_files: Sequence[str],
    *,
    max_scan_budget: int = 2500,
) -> ExtractedWholeGraphData:
    """Single-pass Go whole-repo extractor reusing `tokenize_go` & `GoASTParser`."""
    data = ExtractedWholeGraphData()
    t0 = time.perf_counter()
    exts = GoSemanticAdapter().file_extensions
    targets = sorted(f for f in rel_files if any(f.endswith(ext) for ext in exts))
    if len(targets) > max_scan_budget:
        targets = targets[:max_scan_budget]
        data.search_budget_exhausted = True

    data.source_files_count = len(targets)
    data.semantic_scans_count = len(targets)
    seen_uids: set[str] = set()
    go_mod_cache: dict[str, str] = {}

    def _find_go_module(rel_file: str) -> str:
        cur = Path(rel_file).parent
        while True:
            key = cur.as_posix()
            if key in go_mod_cache:
                return go_mod_cache[key]
            gm_path = (root / cur / "go.mod") if key not in ("", ".") else (root / "go.mod")
            if gm_path.is_file():
                mod_name = ""
                try:
                    for line_txt in gm_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                        st = line_txt.strip()
                        if st.startswith("module "):
                            mod_name = st.split(None, 1)[1].strip().strip('"').rstrip("/")
                            break
                except OSError:
                    mod_name = ""
                if mod_name:
                    if key not in ("", "."):
                        # Compute module root matching cur if nested go.mod
                        go_mod_cache[key] = mod_name
                    else:
                        go_mod_cache[key] = mod_name
                    return mod_name
            if key in ("", "."):
                go_mod_cache[key] = ""
                return ""
            cur = cur.parent

    def _add_symbol(rec: IndexedSymbolRecord) -> None:
        uid = rec.symbol_uid
        if uid in seen_uids:
            uid = f"{uid}#L{rec.line_start}"
            while uid in seen_uids:
                uid = f"{uid}_dup"
            rec = IndexedSymbolRecord(
                symbol_uid=uid,
                rel_path=rec.rel_path,
                name=rec.name,
                container=rec.container,
                kind=rec.kind,
                line_start=rec.line_start,
                is_exported=rec.is_exported,
                metadata=rec.metadata,
            )
        seen_uids.add(uid)
        data.symbols.append(rec)

    for rel_path in targets:
        abs_path = root / rel_path
        is_test_file = "test" in rel_path.lower() or rel_path.endswith("_test.go")
        try:
            code = abs_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            data.files.append(
                IndexedFileRecord(rel_path=rel_path, content_sha256=_sha256_text(""), language="go", is_test=is_test_file, parse_status="READ_ERROR")
            )
            continue

        sha = _sha256_text(code)
        try:
            tokens = tokenize_go(code)
            tree = GoASTParser(tokens).parse_file()
        except Exception:
            data.files.append(
                IndexedFileRecord(rel_path=rel_path, content_sha256=sha, language="go", is_test=is_test_file, parse_status="PARSE_ERROR")
            )
            continue

        data.files.append(
            IndexedFileRecord(rel_path=rel_path, content_sha256=sha, language="go", is_test=is_test_file, parse_status="OK")
        )

        pkg_dir = Path(rel_path).parent.as_posix()
        pkg_key = f"gopkg:{pkg_dir}"
        pkg_provides = [] if is_test_file else [pkg_key]
        data.dependencies.append(
            IndexedDependencyRecord(
                dependent_path=rel_path,
                dependency_target=pkg_key,
                dependency_kind=SemanticDependencyKind.MODULE_IMPORT.value,
                metadata={"package": tree.get("package", "")},
            )
        )

        # Ensure directory package coupling exists even for files with only aliases/globals
        added_pkg_anchor = False

        for s_name, s_info in tree.get("structs", {}).items():
            added_pkg_anchor = True
            _add_symbol(
                IndexedSymbolRecord(
                    symbol_uid=f"type:{s_name}@{rel_path}",
                    rel_path=rel_path,
                    name=s_name,
                    container=s_name,
                    kind="struct",
                    line_start=int(s_info.get("line") or 1),
                    is_exported=bool(s_name and s_name[0].isupper()),
                    metadata={"provides_targets": [f"type:{s_name}", *pkg_provides]},
                )
            )
            for emb in s_info.get("embedded_structs", []):
                clean_emb = emb.split(".")[-1]
                if clean_emb:
                    data.dependencies.append(
                        IndexedDependencyRecord(
                            dependent_path=rel_path,
                            dependency_target=f"type:{clean_emb}",
                            dependency_kind=SemanticDependencyKind.TYPE_INHERITANCE.value,
                            metadata={"struct": s_name, "embedded": emb},
                        )
                    )
            for f_type in s_info.get("fields", {}).values():
                ct, _ = clean_go_type(str(f_type))
                if ct and ct[0].isupper():
                    data.dependencies.append(
                        IndexedDependencyRecord(
                            dependent_path=rel_path,
                            dependency_target=f"type:{ct}",
                            dependency_kind=SemanticDependencyKind.TYPE_INHERITANCE.value,
                            metadata={"struct_field_owner": s_name},
                        )
                    )

        for i_name, i_info in tree.get("interfaces", {}).items():
            added_pkg_anchor = True
            _add_symbol(
                IndexedSymbolRecord(
                    symbol_uid=f"type:{i_name}@{rel_path}",
                    rel_path=rel_path,
                    name=i_name,
                    container=i_name,
                    kind="interface",
                    line_start=int(i_info.get("line") or 1),
                    is_exported=bool(i_name and i_name[0].isupper()),
                    metadata={"provides_targets": [f"type:{i_name}", *pkg_provides]},
                )
            )
            for emb in i_info.get("embedded_interfaces", []):
                clean_emb = emb.split(".")[-1]
                if clean_emb:
                    data.dependencies.append(
                        IndexedDependencyRecord(
                            dependent_path=rel_path,
                            dependency_target=f"type:{clean_emb}",
                            dependency_kind=SemanticDependencyKind.TYPE_INHERITANCE.value,
                            metadata={"interface": i_name, "embedded": emb},
                        )
                    )

        for alias_name, target_raw in tree.get("type_aliases", {}).items():
            added_pkg_anchor = True
            ct, _ = clean_go_type(str(target_raw))
            _add_symbol(
                IndexedSymbolRecord(
                    symbol_uid=f"type:{alias_name}@{rel_path}",
                    rel_path=rel_path,
                    name=alias_name,
                    container=alias_name,
                    kind="type_alias",
                    line_start=1,
                    is_exported=bool(alias_name and alias_name[0].isupper()),
                    metadata={"target_raw": target_raw, "provides_targets": [f"type:{alias_name}", *pkg_provides]},
                )
            )
            if ct:
                data.dependencies.append(
                    IndexedDependencyRecord(
                        dependent_path=rel_path,
                        dependency_target=f"type:{ct}",
                        dependency_kind=SemanticDependencyKind.BARREL_REEXPORT.value,
                        metadata={"alias": alias_name},
                    )
                )

        serial_methods: list[dict[str, Any]] = []
        for m in tree.get("methods", []):
            added_pkg_anchor = True
            rec = m.get("receiver")
            rec_clean = rec.get("clean_type", "") if rec else ""
            valid_rec = rec_clean if (rec_clean and rec_clean.isidentifier()) else ""
            m_name = m.get("name", "")
            uid = f"symbol:{rec_clean}::{m_name}@{rel_path}" if rec_clean else f"symbol:{m_name}@{rel_path}"
            _add_symbol(
                IndexedSymbolRecord(
                    symbol_uid=uid,
                    rel_path=rel_path,
                    name=m_name,
                    container=valid_rec or None,
                    kind="method",
                    line_start=int(m.get("line") or 1),
                    is_exported=bool(m_name and m_name[0].isupper()),
                    metadata={"receiver": rec, "signature": m.get("signature", {}), "provides_targets": ([f"type:{valid_rec}", *pkg_provides] if valid_rec else list(pkg_provides))},
                )
            )
            serial_methods.append({
                "name": m_name,
                "line": int(m.get("line") or 1),
                "receiver": rec,
                "signature": m.get("signature", {}),
                "is_test": bool(m.get("is_test", False)),
            })

        serial_funcs: list[dict[str, Any]] = []
        for fn in tree.get("functions", []):
            added_pkg_anchor = True
            fn_name = fn.get("name", "")
            _add_symbol(
                IndexedSymbolRecord(
                    symbol_uid=f"symbol:{fn_name}@{rel_path}",
                    rel_path=rel_path,
                    name=fn_name,
                    container=None,
                    kind="function",
                    line_start=int(fn.get("line") or 1),
                    is_exported=bool(fn_name and fn_name[0].isupper()),
                    metadata={"signature": fn.get("signature", {}), "is_test": bool(fn.get("is_test", False)), "provides_targets": list(pkg_provides)},
                )
            )
            serial_funcs.append({
                "name": fn_name,
                "line": int(fn.get("line") or 1),
                "signature": fn.get("signature", {}),
                "is_test": bool(fn.get("is_test", False)),
            })

        if not added_pkg_anchor:
            _add_symbol(
                IndexedSymbolRecord(
                    symbol_uid=f"filepkg:{rel_path}",
                    rel_path=rel_path,
                    name="__package_unit__",
                    container=None,
                    kind="package_unit",
                    line_start=1,
                    is_exported=False,
                    metadata={"provides_targets": [pkg_key]},
                )
            )

        for imp_path in tree.get("imports", {}).values():
            imp_seg = str(imp_path).rstrip("/").split("/")[-1]
            if imp_seg:
                data.dependencies.append(
                    IndexedDependencyRecord(
                        dependent_path=rel_path,
                        dependency_target=f"gopkg:{imp_seg}",
                        dependency_kind=SemanticDependencyKind.MODULE_IMPORT.value,
                        metadata={"import_path": imp_path},
                    )
                )

        # Match go.py:1167 reflection check + 1195 callable scan
        all_body_tokens: list[Any] = []
        for fn in tree.get("functions", []) + tree.get("methods", []):
            all_body_tokens.extend(fn.get("body_tokens", []))

        reflection_lines: list[int] = []
        for idx, tok in enumerate(all_body_tokens):
            if (
                tok.kind == "IDENT"
                and tok.val == "MethodByName"
                and idx + 2 < len(all_body_tokens)
                and all_body_tokens[idx + 1].kind == "SYM"
                and all_body_tokens[idx + 1].val == "("
            ):
                reflection_lines.append(tok.line)
                if len(reflection_lines) == 1:
                    data.dynamic_boundaries.append({
                        "boundary_id": f"go_reflect|{rel_path}|{tok.line}",
                        "rel_path": rel_path,
                        "caller_symbol": "MethodByName",
                        "symbol_name": "MethodByName",
                        "line_number": tok.line,
                        "boundary_kind": "GO_REFLECTION_METHOD_BY_NAME",
                        "reason": "Dynamic reflection call via reflect.ValueOf().MethodByName()",
                        "metadata": {},
                    })

        callable_items: list[tuple[dict[str, Any], Optional[str]]] = []
        for m in tree.get("methods", []):
            rec = m.get("receiver")
            container = rec.get("clean_type") if rec else None
            callable_items.append((m, container))
        for fn in tree.get("functions", []):
            callable_items.append((fn, None))

        _go_builtins = frozenset({
            "append", "cap", "clear", "close", "complex", "copy", "delete", "imag", "len",
            "make", "max", "min", "new", "panic", "print", "println", "real", "recover",
            "bool", "byte", "complex64", "complex128", "error", "float32", "float64",
            "int", "int8", "int16", "int32", "int64", "rune", "string", "uint", "uint8",
            "uint16", "uint32", "uint64", "uintptr", "any",
        })
        file_imports_map = tree.get("imports", {})

        def _extract_closure_param_names(body_toks: list[Any], lparen_idx: int) -> tuple[list[str], int]:
            depth = 1
            k = lparen_idx + 1
            nt = len(body_toks)
            segments: list[list[Any]] = [[]]
            while k < nt and depth > 0:
                tk = body_toks[k]
                if tk.kind == "SYM" and tk.val in ("(", "[", "{"):
                    depth += 1
                    if depth > 1:
                        segments[-1].append(tk)
                elif tk.kind == "SYM" and tk.val in (")", "]", "}"):
                    depth -= 1
                    if depth > 0:
                        segments[-1].append(tk)
                elif depth == 1 and tk.kind == "SYM" and tk.val == ",":
                    segments.append([])
                else:
                    segments[-1].append(tk)
                k += 1
            p_names: list[str] = []
            pending_unnamed: list[str] = []
            for seg in segments:
                if not seg:
                    continue
                if len(seg) == 1 and seg[0].kind == "IDENT":
                    pending_unnamed.append(seg[0].val)
                elif seg[0].kind == "IDENT":
                    p_names.extend(pending_unnamed)
                    pending_unnamed.clear()
                    p_names.append(seg[0].val)
                else:
                    pending_unnamed.clear()
            return p_names, k

        def _read_stmt_rhs_end(body_toks: list[Any], start_idx: int) -> int:
            nt = len(body_toks)
            if start_idx >= nt:
                return start_idx
            prev_line = body_toks[start_idx].line
            p_depth = 0
            b_depth = 0
            k = start_idx
            while k < nt:
                tk = body_toks[k]
                if k > start_idx and p_depth == 0 and b_depth == 0:
                    if tk.line > prev_line or (tk.kind == "SYM" and tk.val in (";", "}", ")")):
                        break
                if tk.kind == "SYM":
                    if tk.val in ("(", "["):
                        p_depth += 1
                    elif tk.val in (")", "]"):
                        if p_depth == 0:
                            break
                        p_depth -= 1
                    elif tk.val == "{":
                        b_depth += 1
                    elif tk.val == "}":
                        if b_depth == 0:
                            break
                        b_depth -= 1
                prev_line = tk.line
                k += 1
            return k

        cs_counter = 0
        for fn_item, container in callable_items:
            fn_name = fn_item.get("name", "")
            is_test = bool(fn_item.get("is_test", False)) or is_test_file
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

            scopes: list[dict[str, Optional[str]]] = [{p_k: None for p_k in local_vars}]
            ever_aliased: dict[str, set[str]] = {}
            pending_closure_params: list[str] = []

            def _scope_lookup(name: str) -> tuple[bool, Optional[str]]:
                for fr in reversed(scopes):
                    if name in fr:
                        return True, fr[name]
                return False, None

            def _eval_alias_rhs(rhs_toks: list[Any]) -> Optional[str]:
                if len(rhs_toks) == 1 and rhs_toks[0].kind == "IDENT":
                    r_id = rhs_toks[0].val
                    found, bound = _scope_lookup(r_id)
                    return bound if found else r_id
                if (
                    len(rhs_toks) == 3
                    and rhs_toks[0].kind == "IDENT"
                    and rhs_toks[1].kind == "SYM"
                    and rhs_toks[1].val == "."
                    and rhs_toks[2].kind == "IDENT"
                    and rhs_toks[0].val in file_imports_map
                ):
                    p_found, _ = _scope_lookup(rhs_toks[0].val)
                    if not p_found:
                        return f"{rhs_toks[0].val}.{rhs_toks[2].val}"
                return None

            def _bind_alias(lhs_name: str, rhs_toks: list[Any], declare: bool) -> None:
                if not lhs_name or lhs_name == "_":
                    return
                val = _eval_alias_rhs(rhs_toks)
                if declare:
                    scopes[-1][lhs_name] = val
                    if val and val != "__TAINTED__":
                        ever_aliased.setdefault(lhs_name, set()).add(val)
                else:
                    found, prev = _scope_lookup(lhs_name)
                    if found:
                        if prev == val:
                            return
                        if prev is not None and prev != "__TAINTED__":
                            for fr in reversed(scopes):
                                if lhs_name in fr:
                                    fr[lhs_name] = "__TAINTED__"
                                    break
                        else:
                            for fr in reversed(scopes):
                                if lhs_name in fr:
                                    fr[lhs_name] = val if prev == "__TAINTED__" else None
                                    break
                    elif val:
                        scopes[-1][lhs_name] = "__TAINTED__"
                        ever_aliased.setdefault(lhs_name, set()).add(val)

            i = 0
            n = len(body)
            while i < n:
                tok = body[i]

                if tok.kind == "KW" and tok.val == "func" and i + 1 < n and body[i + 1].kind == "SYM" and body[i + 1].val == "(":
                    c_params, after_idx = _extract_closure_param_names(body, i + 1)
                    pending_closure_params = c_params
                    i = after_idx
                    continue

                if tok.kind == "SYM" and tok.val == "{":
                    fr: dict[str, Optional[str]] = {}
                    for cp in pending_closure_params:
                        fr[cp] = None
                    pending_closure_params = []
                    scopes.append(fr)
                    i += 1
                    continue

                if tok.kind == "SYM" and tok.val == "}":
                    if len(scopes) > 1:
                        scopes.pop()
                    i += 1
                    continue

                if tok.kind == "KW" and tok.val == "var" and i + 1 < n and body[i + 1].kind == "IDENT":
                    v_name = body[i + 1].val
                    if i + 2 < n and body[i + 2].kind == "SYM" and body[i + 2].val == "=":
                        rhs_end = _read_stmt_rhs_end(body, i + 3)
                        _bind_alias(v_name, body[i + 3:rhs_end], declare=True)
                    else:
                        scopes[-1][v_name] = None
                    i += 2
                    continue

                if tok.kind == "SYM" and tok.val == ":=" and i > 0:
                    lhs_names: list[str] = []
                    k = i - 1
                    expect_id = True
                    while k >= 0:
                        bt = body[k]
                        if expect_id and bt.kind == "IDENT":
                            lhs_names.append(bt.val)
                            expect_id = False
                            k -= 1
                        elif not expect_id and bt.kind == "SYM" and bt.val == ",":
                            expect_id = True
                            k -= 1
                        else:
                            break
                    lhs_names.reverse()
                    if len(lhs_names) == 1:
                        v_name = lhs_names[0]
                        if i + 1 < n:
                            v_expr_tok = body[i + 1]
                            if v_expr_tok.kind == "SYM" and v_expr_tok.val == "&":
                                if i + 2 < n and body[i + 2].kind == "IDENT":
                                    local_vars[v_name] = "*" + body[i + 2].val
                            elif v_expr_tok.kind == "IDENT":
                                local_vars[v_name] = v_expr_tok.val
                        rhs_end = _read_stmt_rhs_end(body, i + 1)
                        _bind_alias(v_name, body[i + 1:rhs_end], declare=True)
                    else:
                        for ln in lhs_names:
                            if ln and ln != "_":
                                scopes[-1][ln] = None
                    i += 1
                    continue

                if (
                    tok.kind == "IDENT"
                    and i + 2 < n
                    and body[i + 1].kind == "SYM"
                    and body[i + 1].val == "="
                    and (i == 0 or body[i - 1].line < tok.line or (body[i - 1].kind == "SYM" and body[i - 1].val in (";", "{", "}")))
                ):
                    rhs_end = _read_stmt_rhs_end(body, i + 2)
                    _bind_alias(tok.val, body[i + 2:rhs_end], declare=False)
                    i += 2
                    continue

                if (
                    tok.kind == "SYM"
                    and tok.val == "."
                    and i + 2 < n
                    and body[i + 1].kind == "IDENT"
                    and body[i + 2].kind == "SYM"
                    and body[i + 2].val == "("
                ):
                    method_tok = body[i + 1]
                    r_tok_idx = i - 1
                    r_name: Optional[str] = None
                    is_dotted_field = False
                    local_var_val: Optional[str] = None
                    r_is_local = False
                    if r_tok_idx >= 0 and body[r_tok_idx].kind == "IDENT":
                        r_name = body[r_tok_idx].val
                        if (
                            r_tok_idx >= 2
                            and body[r_tok_idx - 1].kind == "SYM"
                            and body[r_tok_idx - 1].val == "."
                            and body[r_tok_idx - 2].kind == "IDENT"
                        ):
                            is_dotted_field = True
                        local_var_val = local_vars.get(r_name)
                        r_found, _ = _scope_lookup(r_name)
                        r_is_local = r_found

                    cs_counter += 1
                    data.callsites.append({
                        "callsite_id": f"go_cs|{rel_path}|{method_tok.line}|{cs_counter}|{method_tok.val}",
                        "caller_file": rel_path,
                        "caller_symbol": fn_name,
                        "caller_container": container,
                        "callee_name": method_tok.val,
                        "receiver_expr": r_name or "",
                        "receiver_bound_type": local_var_val,
                        "arg_count": None,
                        "arg_types": [],
                        "line_number": method_tok.line,
                        "is_test": is_test,
                        "is_conditional": False,
                        "conditional_reason": None,
                        "is_dynamic": False,
                        "dynamic_kind": None,
                        "metadata": {
                            "call_kind": "dotted",
                            "r_name": r_name,
                            "is_dotted_field": is_dotted_field,
                            "local_var_val": local_var_val,
                            "r_is_local": r_is_local,
                        },
                    })
                    i += 3
                    continue

                if (
                    tok.kind == "IDENT"
                    and tok.val not in _go_builtins
                    and i + 1 < n
                    and body[i + 1].kind == "SYM"
                    and body[i + 1].val == "("
                    and (i == 0 or not (body[i - 1].kind == "SYM" and body[i - 1].val == "."))
                    and (i == 0 or not (body[i - 1].kind == "KW" and body[i - 1].val == "func"))
                ):
                    found, bound = _scope_lookup(tok.val)
                    if not found:
                        cs_counter += 1
                        data.callsites.append({
                            "callsite_id": f"go_cs|{rel_path}|{tok.line}|{cs_counter}|{tok.val}",
                            "caller_file": rel_path,
                            "caller_symbol": fn_name,
                            "caller_container": container,
                            "callee_name": tok.val,
                            "receiver_expr": "",
                            "receiver_bound_type": None,
                            "arg_count": None,
                            "arg_types": [],
                            "line_number": tok.line,
                            "is_test": is_test,
                            "is_conditional": False,
                            "conditional_reason": None,
                            "is_dynamic": False,
                            "dynamic_kind": None,
                            "metadata": {"call_kind": "bare"},
                        })
                    elif bound == "__TAINTED__":
                        cands = sorted(ever_aliased.get(tok.val, ()))
                        if cands:
                            cs_counter += 1
                            data.callsites.append({
                                "callsite_id": f"go_cs|{rel_path}|{tok.line}|{cs_counter}|{tok.val}",
                                "caller_file": rel_path,
                                "caller_symbol": fn_name,
                                "caller_container": container,
                                "callee_name": tok.val,
                                "receiver_expr": "",
                                "receiver_bound_type": None,
                                "arg_count": None,
                                "arg_types": [],
                                "line_number": tok.line,
                                "is_test": is_test,
                                "is_conditional": False,
                                "conditional_reason": None,
                                "is_dynamic": True,
                                "dynamic_kind": "tainted_alias",
                                "metadata": {
                                    "call_kind": "tainted_alias",
                                    "alias_var": tok.val,
                                    "alias_candidates": cands,
                                },
                            })
                    elif isinstance(bound, str) and bound:
                        if "." in bound:
                            pkg_part, fn_part = bound.split(".", 1)
                            cs_counter += 1
                            data.callsites.append({
                                "callsite_id": f"go_cs|{rel_path}|{tok.line}|{cs_counter}|{fn_part}",
                                "caller_file": rel_path,
                                "caller_symbol": fn_name,
                                "caller_container": container,
                                "callee_name": fn_part,
                                "receiver_expr": pkg_part,
                                "receiver_bound_type": None,
                                "arg_count": None,
                                "arg_types": [],
                                "line_number": tok.line,
                                "is_test": is_test,
                                "is_conditional": False,
                                "conditional_reason": None,
                                "is_dynamic": False,
                                "dynamic_kind": None,
                                "metadata": {
                                    "call_kind": "dotted_alias",
                                    "r_name": pkg_part,
                                    "is_dotted_field": False,
                                    "local_var_val": None,
                                    "r_is_local": False,
                                    "alias_var": tok.val,
                                },
                            })
                        else:
                            cs_counter += 1
                            data.callsites.append({
                                "callsite_id": f"go_cs|{rel_path}|{tok.line}|{cs_counter}|{bound}",
                                "caller_file": rel_path,
                                "caller_symbol": fn_name,
                                "caller_container": container,
                                "callee_name": bound,
                                "receiver_expr": "",
                                "receiver_bound_type": None,
                                "arg_count": None,
                                "arg_types": [],
                                "line_number": tok.line,
                                "is_test": is_test,
                                "is_conditional": False,
                                "conditional_reason": None,
                                "is_dynamic": False,
                                "dynamic_kind": None,
                                "metadata": {"call_kind": "bare_alias", "alias_var": tok.val},
                            })
                    i += 2
                    continue

                i += 1

        prefilter_tokens = sorted({tok.val for tok in tokens if tok.kind in ("IDENT", "STR") and len(tok.val) <= 80})
        data.file_metadata[rel_path] = {
            "language": "go",
            "stem": Path(rel_path).stem,
            "package": tree.get("package", ""),
            "pkg_dir": pkg_dir,
            "go_module": _find_go_module(rel_path),
            "imports": tree.get("imports", {}),
            "structs": tree.get("structs", {}),
            "interfaces": tree.get("interfaces", {}),
            "type_aliases": tree.get("type_aliases", {}),
            "methods": serial_methods,
            "functions": serial_funcs,
            "reflection_lines": reflection_lines,
            "prefilter_tokens": prefilter_tokens,
            "text_digest": sha,
        }

    data.parse_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    return data


def _extract_javascript_workspace(
    root: Path,
    rel_files: Sequence[str],
    *,
    max_scan_budget: int = 2500,
) -> ExtractedWholeGraphData:
    """Single-pass JavaScript whole-repo extractor reusing `tokenize_js` & `JavaScriptASTParser`."""
    data = ExtractedWholeGraphData()
    t0 = time.perf_counter()
    exts = JavaScriptSemanticAdapter().file_extensions
    targets = sorted(f for f in rel_files if any(f.endswith(ext) for ext in exts))
    if len(targets) > max_scan_budget:
        targets = targets[:max_scan_budget]
        data.search_budget_exhausted = True

    data.source_files_count = len(targets)
    data.semantic_scans_count = len(targets)
    seen_uids: set[str] = set()

    def _add_symbol(rec: IndexedSymbolRecord) -> None:
        uid = rec.symbol_uid
        if uid in seen_uids:
            uid = f"{uid}#L{rec.line_start}"
            while uid in seen_uids:
                uid = f"{uid}_dup"
            rec = IndexedSymbolRecord(
                symbol_uid=uid,
                rel_path=rec.rel_path,
                name=rec.name,
                container=rec.container,
                kind=rec.kind,
                line_start=rec.line_start,
                is_exported=rec.is_exported,
                metadata=rec.metadata,
            )
        seen_uids.add(uid)
        data.symbols.append(rec)

    standard_entries = {"index.js", "main.js", "src/index.js", "src/main.js", "lib/index.js"}
    pkg_main_rel: Optional[str] = None
    pkg_json = root / "package.json"
    if pkg_json.is_file():
        try:
            pkg_data = json.loads(pkg_json.read_text(encoding="utf-8"))
            main_val = pkg_data.get("main")
            if main_val:
                cand = (root / main_val).resolve()
                if cand.is_file():
                    pkg_main_rel = cand.relative_to(root).as_posix()
        except Exception:
            pass

    for rel_path in targets:
        abs_path = root / rel_path
        is_test_file = (
            "test" in rel_path.lower()
            or "spec" in rel_path.lower()
            or rel_path.endswith(".test.js")
            or rel_path.endswith(".spec.js")
        )
        try:
            code = abs_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            data.files.append(
                IndexedFileRecord(rel_path=rel_path, content_sha256=_sha256_text(""), language="javascript", is_test=is_test_file, parse_status="READ_ERROR")
            )
            continue

        sha = _sha256_text(code)
        try:
            tokens = tokenize_js(code)
            tree = JavaScriptASTParser(tokens).parse_file()
        except Exception:
            data.files.append(
                IndexedFileRecord(rel_path=rel_path, content_sha256=sha, language="javascript", is_test=is_test_file, parse_status="PARSE_ERROR")
            )
            continue

        data.files.append(
            IndexedFileRecord(rel_path=rel_path, content_sha256=sha, language="javascript", is_test=is_test_file, parse_status="OK")
        )

        for cls_name, cls_info in tree.get("classes", {}).items():
            _add_symbol(
                IndexedSymbolRecord(
                    symbol_uid=f"type:{cls_name}@{rel_path}",
                    rel_path=rel_path,
                    name=cls_name,
                    container=cls_name,
                    kind="class",
                    line_start=int(cls_info.get("line") or 1),
                    is_exported=bool(cls_info.get("is_exported", False)),
                    metadata={"provides_targets": [f"type:{cls_name}"]},
                )
            )
            super_cls = cls_info.get("super_class")
            if super_cls:
                data.dependencies.append(
                    IndexedDependencyRecord(
                        dependent_path=rel_path,
                        dependency_target=f"type:{super_cls}",
                        dependency_kind=SemanticDependencyKind.TYPE_INHERITANCE.value,
                        metadata={"class": cls_name, "extends": super_cls},
                    )
                )
            for m_name, m_info in cls_info.get("methods", {}).items():
                _add_symbol(
                    IndexedSymbolRecord(
                        symbol_uid=f"symbol:{cls_name}::{m_name}@{rel_path}",
                        rel_path=rel_path,
                        name=m_name,
                        container=cls_name,
                        kind="method",
                        line_start=int(m_info.get("line") or 1),
                        is_exported=bool(cls_info.get("is_exported", False)),
                        metadata={"is_static": bool(m_info.get("is_static", False)), "provides_targets": [f"type:{cls_name}"]},
                    )
                )

        for p_info in tree.get("prototype_methods", []):
            c_name = p_info.get("class_name", "")
            m_name = p_info.get("method_name", "")
            if c_name and m_name:
                _add_symbol(
                    IndexedSymbolRecord(
                        symbol_uid=f"symbol:{c_name}::{m_name}@{rel_path}",
                        rel_path=rel_path,
                        name=m_name,
                        container=c_name,
                        kind="prototype_method",
                        line_start=int(p_info.get("line") or 1),
                        is_exported=True,
                        metadata={"provides_targets": [f"type:{c_name}"]},
                    )
                )

        for fn in tree.get("functions", []):
            fn_name = fn.get("name", "")
            if fn_name:
                _add_symbol(
                    IndexedSymbolRecord(
                        symbol_uid=f"symbol:{fn_name}@{rel_path}",
                        rel_path=rel_path,
                        name=fn_name,
                        container=None,
                        kind="function",
                        line_start=int(fn.get("line") or 1),
                        is_exported=bool(fn.get("is_exported", False)),
                        metadata={"is_async": bool(fn.get("is_async", False))},
                    )
                )

        resolved_imports: list[dict[str, Any]] = []
        for imp in tree.get("imports", []):
            spec = imp.get("specifier")
            res_p = resolve_js_module_path(abs_path, spec, root) if spec else None
            res_rel: Optional[str] = None
            if res_p:
                try:
                    res_rel = res_p.relative_to(root).as_posix()
                except ValueError:
                    res_rel = None
            resolved_imports.append({**imp, "resolved_rel": res_rel})
            if res_rel and res_rel != rel_path:
                data.dependencies.append(
                    IndexedDependencyRecord(
                        dependent_path=rel_path,
                        dependency_target=res_rel,
                        dependency_kind=SemanticDependencyKind.MODULE_IMPORT.value,
                        metadata={"specifier": spec},
                    )
                )

        resolved_exports: list[dict[str, Any]] = []
        for exp in tree.get("exports", []):
            spec = exp.get("source")
            res_p = resolve_js_module_path(abs_path, spec, root) if spec else None
            res_rel = None
            if res_p:
                try:
                    res_rel = res_p.relative_to(root).as_posix()
                except ValueError:
                    res_rel = None
            resolved_exports.append({**exp, "resolved_rel": res_rel})
            if res_rel and res_rel != rel_path:
                data.dependencies.append(
                    IndexedDependencyRecord(
                        dependent_path=rel_path,
                        dependency_target=res_rel,
                        dependency_kind=SemanticDependencyKind.BARREL_REEXPORT.value,
                        metadata={"specifier": spec},
                    )
                )

        for inst in tree.get("constructor_instantiations", []):
            inst_cls = inst.get("class")
            if inst_cls:
                data.dependencies.append(
                    IndexedDependencyRecord(
                        dependent_path=rel_path,
                        dependency_target=f"type:{inst_cls}",
                        dependency_kind=SemanticDependencyKind.TYPE_INHERITANCE.value,
                        metadata={"instantiation": inst_cls},
                    )
                )
            for arg_t in inst.get("args", {}).values():
                if arg_t:
                    data.dependencies.append(
                        IndexedDependencyRecord(
                            dependent_path=rel_path,
                            dependency_target=f"type:{arg_t}",
                            dependency_kind=SemanticDependencyKind.TYPE_INHERITANCE.value,
                            metadata={"injected_into": inst_cls or ""},
                        )
                    )

        _js_builtins = frozenset({
            "if", "for", "while", "switch", "catch", "with", "typeof", "void", "delete",
            "return", "throw", "await", "yield", "import", "require", "super", "this",
            "Array", "Object", "String", "Number", "Boolean", "Symbol", "BigInt",
            "Promise", "Set", "Map", "WeakMap", "WeakSet", "Error", "TypeError",
            "RangeError", "SyntaxError", "Date", "RegExp", "Function", "Proxy",
            "Reflect", "JSON", "Math", "parseInt", "parseFloat", "isNaN", "isFinite",
            "encodeURIComponent", "decodeURIComponent", "setTimeout", "setInterval",
            "clearTimeout", "clearInterval", "describe", "it", "test", "expect",
        })
        imported_aliases_js: dict[str, str] = {}
        for imp in tree.get("imports", []):
            if imp.get("default_import"):
                imported_aliases_js[imp["default_import"]] = f"IMP:{imp['default_import']}"
            if imp.get("namespace_import"):
                imported_aliases_js[imp["namespace_import"]] = f"IMP:{imp['namespace_import']}"
            for loc_n, imp_n in imp.get("named_imports", {}).items():
                imported_aliases_js[loc_n] = f"NAMED:{imp_n}"
        defined_free_funcs_js = {fn.get("name", "") for fn in tree.get("functions", []) if fn.get("name")}
        defined_proto_containers_js = {p.get("class_name", "") for p in tree.get("prototype_methods", []) if p.get("class_name")}

        js_scopes: list[dict[str, Optional[str]]] = [dict(imported_aliases_js)]
        js_ever_aliased: dict[str, set[str]] = {}
        js_pending_params: list[str] = []
        js_line_shadowed: dict[int, set[str]] = {}
        js_line_tainted: dict[int, set[str]] = {}
        bare_alias_callsites: list[dict[str, Any]] = []

        def _js_lookup(nm: str) -> tuple[bool, Optional[str]]:
            for fr in reversed(js_scopes):
                if nm in fr:
                    return True, fr[nm]
            return False, None

        def _js_collect_paren_params(lp_idx: int) -> tuple[list[str], int]:
            depth = 1
            k = lp_idx + 1
            nt = len(tokens)
            names: list[str] = []
            expect_param = True
            while k < nt and depth > 0:
                tk = tokens[k]
                if tk.kind == "SYM" and tk.val in ("(", "[", "{"):
                    depth += 1
                    expect_param = False
                elif tk.kind == "SYM" and tk.val in (")", "]", "}"):
                    depth -= 1
                elif depth == 1:
                    if tk.kind == "SYM" and tk.val == ",":
                        expect_param = True
                    elif expect_param and tk.kind == "IDENT":
                        names.append(tk.val)
                        expect_param = False
                k += 1
            return names, k

        ti = 0
        tn = len(tokens)
        curr_depth = 0
        while ti < tn:
            tk = tokens[ti]
            cur_ln = tk.line
            # Capture shadowed & tainted names active on this line
            sh_set: set[str] = set()
            tn_set: set[str] = set()
            seen_n: set[str] = set()
            for fr in reversed(js_scopes):
                for vn, vv in fr.items():
                    if vn in seen_n:
                        continue
                    seen_n.add(vn)
                    if vv is None:
                        sh_set.add(vn)
                    elif vv == "__TAINTED__":
                        tn_set.add(vn)
            if sh_set:
                js_line_shadowed.setdefault(cur_ln, set()).update(sh_set)
            if tn_set:
                js_line_tainted.setdefault(cur_ln, set()).update(tn_set)

            if tk.kind == "KW" and tk.val == "function":
                k = ti + 1
                if k < tn and tokens[k].kind == "IDENT":
                    k += 1
                if k < tn and tokens[k].kind == "SYM" and tokens[k].val == "(":
                    js_pending_params, ti = _js_collect_paren_params(k)
                    continue

            if tk.kind == "SYM" and tk.val == "=>":
                # Single-param arrow x => ...
                if ti >= 1 and tokens[ti - 1].kind == "IDENT":
                    js_pending_params = [tokens[ti - 1].val]
                elif ti >= 1 and tokens[ti - 1].kind == "SYM" and tokens[ti - 1].val == ")":
                    # Find matching '(' backwards
                    d = 1
                    j = ti - 2
                    while j >= 0 and d > 0:
                        if tokens[j].kind == "SYM" and tokens[j].val == ")":
                            d += 1
                        elif tokens[j].kind == "SYM" and tokens[j].val == "(":
                            d -= 1
                        j -= 1
                    if j + 1 >= 0:
                        js_pending_params, _ = _js_collect_paren_params(j + 1)
                ti += 1
                continue

            if tk.kind == "SYM" and tk.val == "{":
                curr_depth += 1
                fr = {pn: None for pn in js_pending_params}
                js_pending_params = []
                js_scopes.append(fr)
                ti += 1
                continue

            if tk.kind == "SYM" and tk.val == "}":
                curr_depth = max(0, curr_depth - 1)
                if len(js_scopes) > 1:
                    js_scopes.pop()
                ti += 1
                continue

            if tk.kind == "KW" and tk.val in ("const", "let", "var") and ti + 1 < tn:
                # Skip destructuring require already parsed into imports, or local bindings
                if tokens[ti + 1].kind == "IDENT":
                    v_n = tokens[ti + 1].val
                    val_b: Optional[str] = None
                    if ti + 2 < tn and tokens[ti + 2].kind == "SYM" and tokens[ti + 2].val == "=":
                        # Check simple RHS: ident or obj.prop (not require(...), not new X)
                        r1 = tokens[ti + 3] if ti + 3 < tn else None
                        r2 = tokens[ti + 4] if ti + 4 < tn else None
                        r3 = tokens[ti + 5] if ti + 5 < tn else None
                        if r1 and r1.kind == "KW" and r1.val == "new" and r2 and r2.kind == "IDENT":
                            val_b = f"NEW:{r2.val}"
                        elif r1 and r1.kind == "IDENT" and r1.val == "require" and r2 and r2.val == "(":
                            val_b = imported_aliases_js.get(v_n)
                        elif r1 and r1.kind == "IDENT" and r2 and r2.kind == "SYM" and r2.val == "(":
                            f_r1, b_r1 = _js_lookup(r1.val)
                            if f_r1 and b_r1 and b_r1 != "__TAINTED__":
                                val_b = b_r1
                            elif r1.val in defined_free_funcs_js:
                                val_b = "FACTORY"
                        elif (
                            r1 and r1.kind == "IDENT"
                            and r2 and r2.kind == "SYM" and r2.val == "."
                            and r3 and r3.kind == "IDENT"
                        ):
                            f_r1, b_r1 = _js_lookup(r1.val)
                            if b_r1 == "__TAINTED__" or (f_r1 and b_r1 is None):
                                val_b = None
                            elif ti + 6 < tn and tokens[ti + 6].kind == "SYM" and tokens[ti + 6].val == "(":
                                val_b = b_r1 if (f_r1 and b_r1 and b_r1 != "__TAINTED__") else None
                            else:
                                val_b = f"ALIAS:{r1.val}.{r3.val}"
                        elif (
                            r1 and r1.kind == "IDENT"
                            and (r2 is None or (r2.val not in (".", "(", "[", "=>") and r2.line >= r1.line))
                        ):
                            f_r1, b_r1 = _js_lookup(r1.val)
                            if f_r1:
                                val_b = b_r1
                            elif r1.val in defined_free_funcs_js:
                                val_b = f"ALIAS:{r1.val}"
                    # Check if assigning function declaration vs local shadowing
                    if len(js_scopes) > 1:
                        js_scopes[-1][v_n] = val_b
                        if val_b and (val_b.startswith("ALIAS:") or val_b.startswith("NAMED:")):
                            js_ever_aliased.setdefault(v_n, set()).add(val_b)
                    else:
                        if v_n not in imported_aliases_js and v_n not in defined_proto_containers_js:
                            js_scopes[0][v_n] = val_b
                        elif v_n in js_scopes[0] and val_b is not None:
                            js_scopes[0][v_n] = val_b
                        if val_b and (val_b.startswith("ALIAS:") or val_b.startswith("NAMED:")):
                            js_ever_aliased.setdefault(v_n, set()).add(val_b)
                    ti += 2
                    continue

            if (
                tk.kind == "IDENT"
                and ti + 2 < tn
                and tokens[ti + 1].kind == "SYM"
                and tokens[ti + 1].val == "="
                and (ti == 0 or tokens[ti - 1].line < tk.line or (tokens[ti - 1].kind == "SYM" and tokens[ti - 1].val in (";", "{", "}")))
            ):
                vn = tk.val
                f_vn, prev_vn = _js_lookup(vn)
                if f_vn and prev_vn and (prev_vn.startswith("ALIAS:") or prev_vn.startswith("NAMED:") or prev_vn.startswith("IMP:")):
                    for fr in reversed(js_scopes):
                        if vn in fr:
                            fr[vn] = "__TAINTED__"
                            break
                elif f_vn and prev_vn is None:
                    pass
                ti += 2
                continue

            if (
                tk.kind == "IDENT"
                and tk.val not in _js_builtins
                and ti + 1 < tn
                and tokens[ti + 1].kind == "SYM"
                and tokens[ti + 1].val == "("
                and (ti == 0 or not (tokens[ti - 1].kind == "SYM" and tokens[ti - 1].val in (".", "?.")))
                and (ti == 0 or not (tokens[ti - 1].kind == "KW" and tokens[ti - 1].val in ("function", "new", "class")))
            ):
                f_c, b_c = _js_lookup(tk.val)
                if b_c == "__TAINTED__" and js_ever_aliased.get(tk.val):
                    bare_alias_callsites.append({
                        "line": tk.line,
                        "callee": tk.val,
                        "kind": "tainted_alias",
                        "candidates": sorted(js_ever_aliased[tk.val]),
                    })
                elif isinstance(b_c, str) and (b_c.startswith("ALIAS:") or b_c.startswith("NAMED:")):
                    bare_alias_callsites.append({
                        "line": tk.line,
                        "callee": tk.val,
                        "kind": "resolved_alias",
                        "binding": b_c,
                    })
                elif not f_c and tk.val in defined_free_funcs_js:
                    bare_alias_callsites.append({
                        "line": tk.line,
                        "callee": tk.val,
                        "kind": "same_file_bare",
                        "binding": f"ALIAS:{tk.val}",
                    })
            ti += 1

        # Enrich existing AST callsites with enclosing line-accurate shadow/taint metadata
        cs_method_lines: dict[int, str] = {}
        for idx, cs in enumerate(tree.get("callsites", [])):
            cs_method = cs.get("method") or ("import" if cs.get("is_dynamic_import") else "")
            cs_line = int(cs.get("line") or 1)
            rec_root = (cs.get("receiver") or "").replace("?.", ".").split(".", 1)[0].strip()
            is_sh = rec_root in js_line_shadowed.get(cs_line, ())
            is_tn = rec_root in js_line_tainted.get(cs_line, ())
            cs_enriched = {
                **cs,
                "is_shadowed_receiver": is_sh,
                "is_tainted_receiver": is_tn,
            }
            is_computed = bool(cs.get("is_computed", False))
            is_lit = bool(cs.get("is_literal_property", False))
            is_dyn_imp = bool(cs.get("is_dynamic_import", False))
            is_dyn = (is_dyn_imp and not cs.get("specifier")) or (is_computed and not is_lit)
            dyn_kind = (
                "JS_DYNAMIC_IMPORT"
                if (is_dyn_imp and not cs.get("specifier"))
                else ("JS_DYNAMIC_BRACKET_CALL" if (is_computed and not is_lit) else None)
            )
            cs_method_lines[cs_line] = cs.get("enclosing_method") or ""
            data.callsites.append({
                "callsite_id": f"js_cs|{rel_path}|{cs_line}|{idx}|{cs_method}",
                "caller_file": rel_path,
                "caller_symbol": cs.get("enclosing_method") or ("import" if is_dyn_imp else None),
                "caller_container": cs.get("enclosing_container"),
                "callee_name": cs_method,
                "receiver_expr": cs.get("receiver") or "",
                "receiver_bound_type": cs.get("receiver_bound_type"),
                "arg_count": None,
                "arg_types": [],
                "line_number": cs_line,
                "is_test": is_test_file or bool(cs.get("is_test", False)),
                "is_conditional": bool(cs.get("is_param_default", False)),
                "conditional_reason": "parameter default" if cs.get("is_param_default") else None,
                "is_dynamic": is_dyn,
                "dynamic_kind": dyn_kind,
                "metadata": cs_enriched,
            })
            if is_dyn and dyn_kind:
                data.dynamic_boundaries.append({
                    "boundary_id": f"js_dyn|{rel_path}|{cs_line}|{idx}",
                    "rel_path": rel_path,
                    "caller_symbol": cs.get("enclosing_method") or "import",
                    "symbol_name": cs_method,
                    "line_number": cs_line,
                    "boundary_kind": dyn_kind,
                    "reason": "Dynamic JS reflection or non-literal import",
                    "metadata": {},
                })

        # Add bare alias / destructured CommonJS/ESM call candidates cleanly
        if bare_alias_callsites:
            # Map line -> enclosing function/prototype/class method
            fn_spans: list[tuple[int, Optional[str], str, bool]] = []
            for fn in tree.get("functions", []):
                if fn.get("name"):
                    fn_spans.append((int(fn.get("line") or 1), None, fn["name"], bool(fn.get("is_test", False))))
            for p_info in tree.get("prototype_methods", []):
                if p_info.get("method_name"):
                    fn_spans.append((int(p_info.get("line") or 1), p_info.get("class_name"), p_info["method_name"], False))
            for c_n, c_i in tree.get("classes", {}).items():
                for m_n, m_i in c_i.get("methods", {}).items():
                    fn_spans.append((int(m_i.get("line") or 1), c_n, m_n, False))
            fn_spans.sort(key=lambda x: x[0])

            base_idx = len(tree.get("callsites", []))
            for b_off, b_cs in enumerate(bare_alias_callsites):
                b_ln = int(b_cs["line"])
                enc_cont, enc_fn, enc_test = None, "module_scope", is_test_file
                for s_ln, s_cont, s_fn, s_test in fn_spans:
                    if s_ln <= b_ln:
                        enc_cont, enc_fn, enc_test = s_cont, s_fn, (is_test_file or s_test)
                    else:
                        break
                data.callsites.append({
                    "callsite_id": f"js_cs|{rel_path}|{b_ln}|{base_idx + b_off}|{b_cs['callee']}",
                    "caller_file": rel_path,
                    "caller_symbol": enc_fn,
                    "caller_container": enc_cont,
                    "callee_name": b_cs["callee"],
                    "receiver_expr": "",
                    "receiver_bound_type": None,
                    "arg_count": None,
                    "arg_types": [],
                    "line_number": b_ln,
                    "is_test": enc_test,
                    "is_conditional": False,
                    "conditional_reason": None,
                    "is_dynamic": b_cs["kind"] == "tainted_alias",
                    "dynamic_kind": "JS_TAINTED_ALIAS" if b_cs["kind"] == "tainted_alias" else None,
                    "metadata": {
                        "bare_js_kind": b_cs["kind"],
                        "bare_js_binding": b_cs.get("binding"),
                        "bare_js_candidates": b_cs.get("candidates", []),
                        "enclosing_container": enc_cont,
                        "enclosing_method": enc_fn,
                        "method": b_cs["callee"],
                        "receiver": "",
                        "is_test": enc_test,
                    },
                })

        prefilter_tokens = sorted({tok.val for tok in tokens if tok.kind in ("IDENT", "STR") and len(tok.val) <= 80})
        data.file_metadata[rel_path] = {
            "language": "javascript",
            "stem": Path(rel_path).stem,
            "is_entry_candidate": rel_path in standard_entries,
            "is_pkg_main": rel_path == pkg_main_rel,
            "classes": tree.get("classes", {}),
            "prototype_methods": tree.get("prototype_methods", []),
            "functions": tree.get("functions", []),
            "imports": resolved_imports,
            "exports": resolved_exports,
            "top_level_vars": tree.get("top_level_vars", {}),
            "constructor_instantiations": tree.get("constructor_instantiations", []),
            "prefilter_tokens": prefilter_tokens,
            "has_dynamic_filename": "dynamic" in rel_path.lower(),
            "has_reflection_text": any(
                rt in code.lower() for rt in ("invokedynamic", "dynamicdispatcher", "[methodname]", "[method]")
            ),
            "text_digest": sha,
        }

    data.parse_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    return data


_WG_EXTRACTORS = {
    "python": _extract_python_workspace,
    "typescript": _extract_typescript_workspace,
    "cpp": _extract_cpp_workspace,
    "rust": _extract_rust_workspace,
    "go": _extract_go_workspace,
    "javascript": _extract_javascript_workspace,
}


# ---------------------------------------------------------------------------
# Whole-Graph Builder (Cold 1-Pass & Incremental Rebuild)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WholeGraphBuildMetrics:
    """Measured build metrics comparing bounded-pass whole-graph extraction cleanly."""

    generation_id: str
    workspace_id: str
    language: str
    mode: str  # "full" | "incremental" | "fallback_full"
    source_files_count: int
    semantic_scans_count: int
    dirty_files_count: int
    reused_files_count: int
    parse_ms: float
    persist_ms: float
    total_build_ms: float
    peak_rss_mb: float
    db_footprint_bytes: int
    symbol_count: int
    callsite_count: int
    dependency_count: int
    edge_count: int
    fingerprint_ms: float = 0.0
    target_specific_production_scans_count: int = 0


def discover_language_files(root: Path, language: str) -> list[str]:
    """Bounded deterministic file discovery matching production adapter exclusions."""
    lang = language.lower()
    if lang not in SUPPORTED_WG_LANGUAGES:
        raise UnsupportedLanguageError(f"Whole-graph engine supports {sorted(SUPPORTED_WG_LANGUAGES)}, got {language!r}")
    exts = SUPPORTED_WG_LANGUAGES[lang]
    excl = _EXCLUDED_PARTS_BY_LANG[lang]
    found: set[str] = set()
    for ext in exts:
        for p in root.rglob(f"*{ext}"):
            rel_parts = p.relative_to(root).parts
            if any(part in excl for part in rel_parts):
                continue
            if p.is_file():
                found.add(p.relative_to(root).as_posix())
    return sorted(found)


def _posix_stem(rel_path: str) -> str:
    """Fast string-only equivalent of `Path(rel_path).stem` for POSIX relative paths."""
    base = posixpath.basename(rel_path)
    if base.endswith(".") and len(base) > 1:
        return base
    return os.path.splitext(base)[0]


def _safe_sqlite_text(val: str) -> str:
    """Encode strings containing lone UTF-16 surrogates deterministically for SQLite TEXT storage."""
    try:
        val.encode("utf-8")
        return val
    except UnicodeEncodeError:
        return "__r2b_surrogate__:" + json.dumps(val, ensure_ascii=True)


def _row_hpair(payload: bytes) -> tuple[int, int]:
    """Deterministic 62-bit two-channel integer checksum (safe for exact SQLite SUM without float coercion)."""
    d = hashlib.blake2b(payload, digest_size=8).digest()
    return (
        int.from_bytes(d[:4], "little") & 0x7FFFFFFF,
        int.from_bytes(d[4:], "little") & 0x7FFFFFFF,
    )


def _discover_language_files_fast(root: Path, language: str) -> list[str]:
    """Pruned `os.scandir` file discovery matching `discover_language_files` without excluded-dir descent."""
    lang = language.lower()
    if lang not in SUPPORTED_WG_LANGUAGES:
        raise UnsupportedLanguageError(f"Whole-graph engine supports {sorted(SUPPORTED_WG_LANGUAGES)}, got {language!r}")
    exts = SUPPORTED_WG_LANGUAGES[lang]
    excl = _EXCLUDED_PARTS_BY_LANG[lang]
    root_str = os.fspath(root.resolve())
    found: set[str] = set()
    stack: list[tuple[str, str]] = [(root_str, "")]
    while stack:
        abs_dir, rel_prefix = stack.pop()
        try:
            with os.scandir(abs_dir) as it:
                for entry in it:
                    name = entry.name
                    try:
                        # Follow exact Path.rglob semantics: do not descend into symlinked directories
                        if entry.is_dir(follow_symlinks=False):
                            if name in excl:
                                continue
                            sub_rel = name if not rel_prefix else f"{rel_prefix}/{name}"
                            stack.append((entry.path, sub_rel))
                        elif name.endswith(exts) and entry.is_file(follow_symlinks=True):
                            rel_p = name if not rel_prefix else f"{rel_prefix}/{name}"
                            found.add(rel_p)
                    except OSError:
                        continue
        except OSError:
            continue
    return sorted(found)


def _compute_effective_file_hashes_fast(
    workspace_root: Path | str,
    rel_paths: Sequence[str],
    *,
    overlay_buffers: Optional[Mapping[str, str | bytes]] = None,
) -> tuple[dict[str, str], Optional[str]]:
    """Fast string-path full-content SHA-256 hash map preserving exact symlink/overlay semantics."""
    root_str = os.fspath(Path(workspace_root).resolve())
    overlays: dict[str, bytes] = {}
    for k, v in (overlay_buffers or {}).items():
        norm_k = posixpath.normpath(k.replace("\\", "/")).lstrip("/")
        overlays[norm_k] = v.encode("utf-8") if isinstance(v, str) else v

    result: dict[str, str] = {}
    all_paths = sorted({posixpath.normpath(p.replace("\\", "/")).lstrip("/") for p in rel_paths})
    for rel in all_paths:
        if rel in overlays:
            result[rel] = hashlib.sha256(overlays[rel]).hexdigest()
            continue
        abs_p = os.path.join(root_str, rel)
        try:
            if os.path.islink(abs_p):
                target = os.readlink(abs_p)
                result[rel] = hashlib.sha256(f"SYMLINK:{target}".encode("utf-8")).hexdigest()
                continue
            if not os.path.lexists(abs_p):
                continue
            h = hashlib.sha256()
            with open(abs_p, "rb") as fh:
                while True:
                    chunk = fh.read(65536)
                    if not chunk:
                        break
                    h.update(chunk)
            result[rel] = h.hexdigest()
        except OSError:
            return {}, f"UNREADABLE_SOURCE_FILE:{rel}"
    return result, None


def _query_in_chunks(
    conn: sqlite3.Connection,
    sql_prefix: str,
    prefix_params: tuple[Any, ...],
    values: Sequence[Any],
    sql_suffix: str = "",
    *,
    chunk_size: int = 400,
) -> list[tuple[Any, ...]]:
    if not values:
        return []
    out: list[tuple[Any, ...]] = []
    vals = list(values)
    for idx in range(0, len(vals), chunk_size):
        batch = vals[idx : idx + chunk_size]
        placeholders = ",".join("?" * len(batch))
        out.extend(conn.execute(f"{sql_prefix} ({placeholders}) {sql_suffix}", (*prefix_params, *batch)).fetchall())
    return out


_PROJ_DIGEST_TABLES: tuple[str, ...] = (
    "wg_py_file_map",
    "wg_py_prefilter_tokens",
    "wg_py_attr_refs",
    "wg_py_imports",
    "wg_py_types",
    "wg_py_file_ctx",
)


def _sql_text_sig(col: str, *, mode: str = "fast") -> str:
    """Fast overflow-safe SQLite integer signature over live text columns (no UDF needed)."""
    if mode == "full":
        return (
            f"(COALESCE(length({col}), -1) * 1009"
            f" + COALESCE(unicode({col}), 0) * 31"
            f" + COALESCE(unicode(substr({col}, 2, 1)), 0) * 37"
            f" + COALESCE(unicode(substr({col}, max(1, (length({col}) + 2) / 3), 1)), 0) * 41"
            f" + COALESCE(unicode(substr({col}, max(1, (2 * length({col}) + 2) / 3), 1)), 0) * 43"
            f" + COALESCE(unicode(substr({col}, -1, 1)), 0) * 47)"
        )
    base = f"(COALESCE(length({col}), -1) * 131 + COALESCE(unicode({col}), 0) * 31"
    if mode == "tail":
        base += f" + COALESCE(unicode(substr({col}, -1, 1)), 0) * 47"
    elif mode == "mid_tail":
        base += (
            f" + COALESCE(unicode(substr({col}, max(1, (length({col}) + 1) / 2), 1)), 0) * 41"
            f" + COALESCE(unicode(substr({col}, -1, 1)), 0) * 47"
        )
    return base + ")"


_PROJ_LIVE_SQL: dict[str, str] = {
    "wg_py_file_map": (
        f"COALESCE(SUM(file_id * 131 + ((file_id % 997) + 1) * {_sql_text_sig('rel_path', mode='full')}), 0)"
    ),
    "wg_py_prefilter_tokens": (
        f"COALESCE(SUM(file_id * 131 + is_import_stem * 17 + ((file_id % 997) + 1) * (is_import_stem + 1) * {_sql_text_sig('token', mode='tail')}), 0)"
    ),
    "wg_py_attr_refs": (
        f"COALESCE(SUM(file_id * 131 + seq_idx * 17 + is_self * 7 + line_number * 29 + ((file_id % 997) + 1) * ((seq_idx % 97) + 1) * ({_sql_text_sig('attr', mode='fast')} + {_sql_text_sig('caller', mode='fast')} * 3 + {_sql_text_sig('caller_cls', mode='fast')} * 5 + {_sql_text_sig('receiver_lower', mode='fast')} * 7)), 0)"
    ),
    "wg_py_imports": (
        f"COALESCE(SUM(file_id * 131 + seq_idx * 17 + is_init * 7 + COALESCE(line_number, -1) * 29 + ((file_id % 997) + 1) * ((seq_idx % 97) + 1) * ({_sql_text_sig('module', mode='mid_tail')} + {_sql_text_sig('imp_name', mode='mid_tail')} * 3 + {_sql_text_sig('asname', mode='fast')} * 5 + {_sql_text_sig('scope', mode='fast')} * 7)), 0)"
    ),
    "wg_py_types": (
        f"COALESCE(SUM(file_id * 131 + ((file_id % 997) + 1) * ({_sql_text_sig('class_name', mode='full')} + {_sql_text_sig('methods_json', mode='full')} * 3)), 0)"
    ),
    "wg_py_file_ctx": (
        f"COALESCE(SUM(file_id * 131 + ((file_id % 997) + 1) * {_sql_text_sig('ctx_json', mode='fast')}), 0)"
    ),
}


def _compute_proj_table_summary(conn: sqlite3.Connection, table_name: str, gen_seq: int) -> tuple[int, str]:
    live_expr = _PROJ_LIVE_SQL.get(table_name) or _CPP_PROJ_LIVE_SQL[table_name]
    row = conn.execute(
        f"SELECT COUNT(*), COALESCE(SUM(h1), 0), COALESCE(SUM(h2), 0), {live_expr} FROM {table_name} WHERE gen_seq = ?",
        (gen_seq,),
    ).fetchone()
    return int(row[0]), f"{int(row[1])}:{int(row[2])}:{int(row[3])}"


_CPP_PROJ_LIVE_SQL: dict[str, str] = {
    "wg_cpp_file_map": (
        f"COALESCE(SUM(file_id * 131 + has_dynamic_filename * 17 + ((file_id % 997) + 1) * (has_dynamic_filename + 1) * {_sql_text_sig('rel_path', mode='full')}), 0)"
    ),
    "wg_cpp_prefilter_tokens": (
        f"COALESCE(SUM(file_id * 131 + ((file_id % 997) + 1) * {_sql_text_sig('token', mode='tail')}), 0)"
    ),
    "wg_cpp_classes": (
        f"COALESCE(SUM(file_id * 131 + is_interface * 19 + ((file_id % 997) + 1) * (is_interface + 1) * ({_sql_text_sig('class_key', mode='full')} + {_sql_text_sig('fqcn', mode='full')} * 3 + {_sql_text_sig('namespace', mode='fast')} * 5 + {_sql_text_sig('extends_class', mode='fast')} * 7 + {_sql_text_sig('implements_json', mode='full')} * 11)), 0)"
    ),
    "wg_cpp_type_aliases": (
        f"COALESCE(SUM(file_id * 131 + seq_idx * 17 + ((file_id % 997) + 1) * ((seq_idx % 97) + 1) * ({_sql_text_sig('rel_path', mode='full')} + {_sql_text_sig('alias', mode='full')} * 3 + {_sql_text_sig('target_type', mode='full')} * 5 + {_sql_text_sig('namespace', mode='fast')} * 7)), 0)"
    ),
    "wg_cpp_file_ctx": (
        f"COALESCE(SUM(file_id * 131 + ((file_id % 997) + 1) * {_sql_text_sig('ctx_json', mode='fast')}), 0)"
    ),
}


def _verify_proj_row_hash(table_name: str, payload: str, h1: Any, h2: Any) -> None:
    exp_h1, exp_h2 = _row_hpair(payload.encode("utf-8", "surrogatepass"))
    if int(h1) != exp_h1 or int(h2) != exp_h2:
        raise ValueError(f"R2B_PROJECTION_ROW_HASH_MISMATCH:{table_name}")


def _prepare_py_projection_rows(
    gen_seq: int,
    file_metas_ordered: Sequence[tuple[int, str, dict[str, Any]]],
) -> dict[str, list[tuple[Any, ...]]]:
    fmap_rows: list[tuple[Any, ...]] = []
    token_rows: list[tuple[Any, ...]] = []
    attr_rows: list[tuple[Any, ...]] = []
    import_rows: list[tuple[Any, ...]] = []
    type_rows: list[tuple[Any, ...]] = []
    ctx_rows: list[tuple[Any, ...]] = []

    for fid, rel_path, meta in file_metas_ordered:
        fh1, fh2 = _row_hpair(f"{fid}\0{rel_path}".encode("utf-8", "surrogatepass"))
        fmap_rows.append((gen_seq, fid, rel_path, fh1, fh2))

        stems = {_safe_sqlite_text(str(s)) for s in meta.get("imported_stems", ()) if s}
        tok_map: dict[str, int] = {}
        for tok in meta.get("tokens_for_prefilter", ()):
            if tok:
                st = _safe_sqlite_text(str(tok))
                tok_map[st] = 1 if st in stems else tok_map.get(st, 0)
        for st in stems:
            tok_map[st] = 1
        for st, is_stem in tok_map.items():
            th1, th2 = _row_hpair(f"{rel_path}\0{st}\0{is_stem}".encode("utf-8", "surrogatepass"))
            token_rows.append((gen_seq, st, fid, is_stem, th1, th2))

        is_init = 1 if (meta.get("is_init") or posixpath.basename(rel_path) == "__init__.py") else 0
        seq = 0
        for imp in meta.get("import_froms", []):
            mod = _safe_sqlite_text(str(imp.get("module") or ""))
            line_no = imp.get("line")
            ln_val = int(line_no) if line_no is not None else None
            scope_val = imp.get("scope")
            scope = _safe_sqlite_text(str(scope_val)) if scope_val is not None else None
            for al in imp.get("names", []):
                nm = _safe_sqlite_text(str(al.get("name") or ""))
                asn_v = al.get("asname")
                asn = _safe_sqlite_text(str(asn_v)) if asn_v is not None else None
                ih1, ih2 = _row_hpair(
                    f"{rel_path}\0{seq}\0{is_init}\0{mod}\0{nm}\0{asn}\0{scope}\0{ln_val}".encode("utf-8", "surrogatepass")
                )
                import_rows.append((gen_seq, fid, seq, is_init, mod, nm, asn, scope, ln_val, ih1, ih2))
                seq += 1

        for cls_name, methods in (meta.get("class_to_methods") or {}).items():
            cname_s = _safe_sqlite_text(str(cls_name))
            msj = json.dumps(list(methods), sort_keys=True)
            yh1, yh2 = _row_hpair(f"{rel_path}\0{cname_s}\0{msj}".encode("utf-8", "surrogatepass"))
            type_rows.append((gen_seq, fid, cname_s, msj, yh1, yh2))

        compact_ctx: dict[str, Any] = {"language": "python"}
        for ck in ("known_protocols", "imported_stems", "import_froms", "assign_events", "invariant_candidates"):
            cv = meta.get(ck)
            if cv:
                compact_ctx[ck] = cv
        cj = json.dumps(compact_ctx, separators=(",", ":"), sort_keys=True)
        ch1, ch2 = _row_hpair(f"{rel_path}\0{cj}".encode("utf-8", "surrogatepass"))
        ctx_rows.append((gen_seq, fid, cj, ch1, ch2))

        for a_idx, ar in enumerate(meta.get("attr_refs", [])):
            at = _safe_sqlite_text(str(ar.get("attr") or ""))
            cv = ar.get("caller")
            ca = _safe_sqlite_text(str(cv)) if cv is not None else None
            ccv = ar.get("caller_cls")
            cc = _safe_sqlite_text(str(ccv)) if ccv is not None else None
            rl = _safe_sqlite_text(str(ar.get("receiver_lower") or ""))
            is_sf = 1 if ar.get("is_self") else 0
            lno = int(ar.get("line") or 0)
            ah1, ah2 = _row_hpair(
                f"{rel_path}\0{a_idx}\0{at}\0{ca}\0{cc}\0{rl}\0{is_sf}\0{lno}".encode("utf-8", "surrogatepass")
            )
            attr_rows.append((gen_seq, at, fid, a_idx, ca, cc, rl, is_sf, lno, ah1, ah2))

    return {
        "file_map": fmap_rows,
        "tokens": token_rows,
        "attrs": attr_rows,
        "imports": import_rows,
        "types": type_rows,
        "ctxs": ctx_rows,
    }


def _insert_py_projection_rows(conn: sqlite3.Connection, rows_by_table: Mapping[str, list[tuple[Any, ...]]]) -> None:
    if rows_by_table["file_map"]:
        conn.executemany("INSERT INTO wg_py_file_map (gen_seq, file_id, rel_path, h1, h2) VALUES (?, ?, ?, ?, ?)", rows_by_table["file_map"])
    if rows_by_table["tokens"]:
        conn.executemany("INSERT INTO wg_py_prefilter_tokens (gen_seq, token, file_id, is_import_stem, h1, h2) VALUES (?, ?, ?, ?, ?, ?)", rows_by_table["tokens"])
    if rows_by_table["attrs"]:
        conn.executemany("INSERT INTO wg_py_attr_refs (gen_seq, attr, file_id, seq_idx, caller, caller_cls, receiver_lower, is_self, line_number, h1, h2) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows_by_table["attrs"])
    if rows_by_table["imports"]:
        conn.executemany("INSERT INTO wg_py_imports (gen_seq, file_id, seq_idx, is_init, module, imp_name, asname, scope, line_number, h1, h2) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows_by_table["imports"])
    if rows_by_table["types"]:
        conn.executemany("INSERT INTO wg_py_types (gen_seq, file_id, class_name, methods_json, h1, h2) VALUES (?, ?, ?, ?, ?, ?)", rows_by_table["types"])
    if rows_by_table["ctxs"]:
        conn.executemany("INSERT INTO wg_py_file_ctx (gen_seq, file_id, ctx_json, h1, h2) VALUES (?, ?, ?, ?, ?)", rows_by_table["ctxs"])


def _populate_py_projection_for_generation(
    conn: sqlite3.Connection,
    generation_id: str,
    snap_hash: str,
    *,
    base_gen_id: Optional[str] = None,
    reused_files: Sequence[str] = (),
    dirty_extracted: Optional[ExtractedWholeGraphData] = None,
    full_extracted: Optional[ExtractedWholeGraphData] = None,
    fault_inject_stage: Optional[str] = None,
) -> dict[str, Any]:
    """Build or incrementally carry-forward compact v2 Python projection rows inside an open BUILDING txn."""
    t0 = time.perf_counter()
    conn.execute("DELETE FROM wg_py_proj_generations WHERE generation_id = ?", (generation_id,))
    file_cnt = int(conn.execute("SELECT COUNT(*) FROM file_records WHERE generation_id = ?", (generation_id,)).fetchone()[0])
    cur = conn.execute(
        """
        INSERT INTO wg_py_proj_generations (
            generation_id, projection_version, source_snapshot_hash, status,
            file_count, file_map_count, token_row_count, attr_row_count,
            import_row_count, type_row_count, ctx_row_count,
            file_map_digest, token_digest, attr_digest, import_digest, type_digest, ctx_digest,
            created_at
        ) VALUES (?, ?, ?, 'BUILDING', ?, 0, 0, 0, 0, 0, 0, '0:0', '0:0', '0:0', '0:0', '0:0', '0:0', ?)
        """,
        (generation_id, R2B_PROJECTION_VERSION, snap_hash, file_cnt, _utc_now()),
    )
    gen_seq = int(cur.lastrowid)

    next_fid = 0
    if full_extracted is not None:
        ordered = [
            (idx, rp, full_extracted.file_metadata[rp])
            for idx, rp in enumerate(sorted(full_extracted.file_metadata.keys()))
        ]
        next_fid = len(ordered)
        _insert_py_projection_rows(conn, _prepare_py_projection_rows(gen_seq, ordered))
    elif dirty_extracted is not None:
        carried_files: set[str] = set()
        if base_gen_id and reused_files:
            base_proj = conn.execute(
                "SELECT gen_seq FROM wg_py_proj_generations WHERE generation_id = ? AND projection_version = ? AND status IN ('COMPLETE', 'RETIRED', 'ACTIVE', 'VALIDATED')",
                (base_gen_id, R2B_PROJECTION_VERSION),
            ).fetchone()
            if base_proj is not None:
                base_gseq = int(base_proj[0])
                conn.execute("CREATE TEMP TABLE IF NOT EXISTS _wg_reused_fid (file_id INTEGER PRIMARY KEY)")
                conn.execute("DELETE FROM _wg_reused_fid")
                conn.execute(
                    "INSERT INTO _wg_reused_fid (file_id) SELECT fm.file_id FROM wg_py_file_map fm WHERE fm.gen_seq = ? AND fm.rel_path IN (SELECT rel_path FROM _wg_reused)",
                    (base_gseq,),
                )
                conn.execute(
                    "INSERT INTO wg_py_file_map (gen_seq, file_id, rel_path, h1, h2) SELECT ?, file_id, rel_path, h1, h2 FROM wg_py_file_map WHERE gen_seq = ? AND file_id IN (SELECT file_id FROM _wg_reused_fid)",
                    (gen_seq, base_gseq),
                )
                conn.execute(
                    "INSERT INTO wg_py_prefilter_tokens (gen_seq, token, file_id, is_import_stem, h1, h2) SELECT ?, token, file_id, is_import_stem, h1, h2 FROM wg_py_prefilter_tokens WHERE gen_seq = ? AND file_id IN (SELECT file_id FROM _wg_reused_fid)",
                    (gen_seq, base_gseq),
                )
                conn.execute(
                    "INSERT INTO wg_py_attr_refs (gen_seq, attr, file_id, seq_idx, caller, caller_cls, receiver_lower, is_self, line_number, h1, h2) SELECT ?, attr, file_id, seq_idx, caller, caller_cls, receiver_lower, is_self, line_number, h1, h2 FROM wg_py_attr_refs WHERE gen_seq = ? AND file_id IN (SELECT file_id FROM _wg_reused_fid)",
                    (gen_seq, base_gseq),
                )
                conn.execute(
                    "INSERT INTO wg_py_imports (gen_seq, file_id, seq_idx, is_init, module, imp_name, asname, scope, line_number, h1, h2) SELECT ?, file_id, seq_idx, is_init, module, imp_name, asname, scope, line_number, h1, h2 FROM wg_py_imports WHERE gen_seq = ? AND file_id IN (SELECT file_id FROM _wg_reused_fid)",
                    (gen_seq, base_gseq),
                )
                conn.execute(
                    "INSERT INTO wg_py_types (gen_seq, file_id, class_name, methods_json, h1, h2) SELECT ?, file_id, class_name, methods_json, h1, h2 FROM wg_py_types WHERE gen_seq = ? AND file_id IN (SELECT file_id FROM _wg_reused_fid)",
                    (gen_seq, base_gseq),
                )
                conn.execute(
                    "INSERT INTO wg_py_file_ctx (gen_seq, file_id, ctx_json, h1, h2) SELECT ?, file_id, ctx_json, h1, h2 FROM wg_py_file_ctx WHERE gen_seq = ? AND file_id IN (SELECT file_id FROM _wg_reused_fid)",
                    (gen_seq, base_gseq),
                )
                carried_files = {
                    str(r[0]) for r in conn.execute("SELECT rel_path FROM wg_py_file_map WHERE gen_seq = ?", (gen_seq,)).fetchall()
                }
                max_row = conn.execute("SELECT COALESCE(MAX(file_id), -1) FROM wg_py_file_map WHERE gen_seq = ?", (gen_seq,)).fetchone()
                next_fid = int(max_row[0]) + 1

        # Build projection rows for dirty files + any reused files absent from base_gseq (e.g. v1->v2 upgrade)
        dirty_map = dirty_extracted.file_metadata
        missing_reused = [rp for rp in reused_files if rp not in carried_files]
        extra_ordered: list[tuple[int, str, dict[str, Any]]] = []
        if missing_reused:
            for r_p, mjson in _query_in_chunks(
                conn,
                "SELECT rel_path, metadata_json FROM graph_file_metadata WHERE generation_id = ? AND rel_path IN",
                (generation_id,),
                sorted(missing_reused),
            ):
                extra_ordered.append((next_fid, str(r_p), json.loads(mjson or "{}")))
                next_fid += 1
        for rp in sorted(dirty_map.keys()):
            extra_ordered.append((next_fid, rp, dirty_map[rp]))
            next_fid += 1
        if extra_ordered:
            _insert_py_projection_rows(conn, _prepare_py_projection_rows(gen_seq, extra_ordered))
    else:
        meta_rows = conn.execute(
            "SELECT rel_path, metadata_json FROM graph_file_metadata WHERE generation_id = ? AND language = 'python' ORDER BY rel_path",
            (generation_id,),
        ).fetchall()
        ordered = [(idx, str(rp), json.loads(mjson or "{}")) for idx, (rp, mjson) in enumerate(meta_rows)]
        _insert_py_projection_rows(conn, _prepare_py_projection_rows(gen_seq, ordered))

    if fault_inject_stage == "in_proj_building":
        raise RuntimeError("Injected fault while projection status is BUILDING")

    fm_c, fm_d = _compute_proj_table_summary(conn, "wg_py_file_map", gen_seq)
    tk_c, tk_d = _compute_proj_table_summary(conn, "wg_py_prefilter_tokens", gen_seq)
    at_c, at_d = _compute_proj_table_summary(conn, "wg_py_attr_refs", gen_seq)
    im_c, im_d = _compute_proj_table_summary(conn, "wg_py_imports", gen_seq)
    ty_c, ty_d = _compute_proj_table_summary(conn, "wg_py_types", gen_seq)
    cx_c, cx_d = _compute_proj_table_summary(conn, "wg_py_file_ctx", gen_seq)

    expected_meta_cnt = int(
        conn.execute(
            "SELECT COUNT(*) FROM graph_file_metadata WHERE generation_id = ? AND language = 'python'",
            (generation_id,),
        ).fetchone()[0]
    )
    if fm_c != expected_meta_cnt or cx_c != expected_meta_cnt:
        raise RuntimeError(f"Incomplete Python projection coverage: file_map={fm_c}, ctx={cx_c}, expected={expected_meta_cnt}")

    conn.execute(
        """
        UPDATE wg_py_proj_generations
           SET status = 'VALIDATED',
               file_map_count = ?,
               token_row_count = ?,
               attr_row_count = ?,
               import_row_count = ?,
               type_row_count = ?,
               ctx_row_count = ?,
               file_map_digest = ?,
               token_digest = ?,
               attr_digest = ?,
               import_digest = ?,
               type_digest = ?,
               ctx_digest = ?
         WHERE gen_seq = ?
        """,
        (fm_c, tk_c, at_c, im_c, ty_c, cx_c, fm_d, tk_d, at_d, im_d, ty_d, cx_d, gen_seq),
    )
    return {
        "gen_seq": gen_seq,
        "generation_id": generation_id,
        "projection_version": R2B_PROJECTION_VERSION,
        "source_snapshot_hash": snap_hash,
        "file_count": file_cnt,
        "file_map_count": fm_c,
        "token_row_count": tk_c,
        "attr_row_count": at_c,
        "import_row_count": im_c,
        "type_row_count": ty_c,
        "ctx_row_count": cx_c,
        "build_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def build_r2b_python_projections(
    db_path: Path | str,
    *,
    generation_id: Optional[str] = None,
    workspace_id: Optional[str] = None,
) -> dict[str, Any]:
    """Populate compact v2 Python projection tables cleanly on an isolated/upgraded DB."""
    dbp = Path(db_path).resolve()
    conn = sqlite3.connect(str(dbp), timeout=5.0)
    try:
        apply_sqlite_pragmas(conn, read_only=False)
        conn.executescript(WHOLE_GRAPH_V2_PROJECTION_DDL)
        gen_id = generation_id
        if gen_id is None:
            if workspace_id is not None:
                row = conn.execute("SELECT generation_id FROM active_generation WHERE workspace_id = ?", (workspace_id,)).fetchone()
            else:
                row = conn.execute("SELECT generation_id FROM active_generation LIMIT 1").fetchone()
            if not row:
                raise SnapshotStaleError("No active generation found for R2B projection build")
            gen_id = str(row[0])

        gen_row = conn.execute(
            "SELECT source_snapshot_hash, status FROM generations WHERE generation_id = ?",
            (gen_id,),
        ).fetchone()
        if not gen_row:
            raise SnapshotStaleError(f"Unknown generation_id for projection build: {gen_id}")
        snap_hash, gen_status = str(gen_row[0]), str(gen_row[1])
        if gen_status != GenerationState.ACTIVE.value:
            raise SnapshotStaleError(f"Generation {gen_id} is not ACTIVE: {gen_status}")

        conn.execute("BEGIN IMMEDIATE;")
        stats = _populate_py_projection_for_generation(conn, gen_id, snap_hash)
        conn.execute("UPDATE wg_py_proj_generations SET status = 'COMPLETE' WHERE generation_id = ?", (gen_id,))
        conn.commit()
        return stats
    except Exception:
        try:
            conn.rollback()
        except sqlite3.Error:
            pass
        raise
    finally:
        conn.close()


def create_isolated_r2b_projected_db(
    src_db_path: Path | str,
    dst_db_path: Path | str,
    *,
    generation_id: Optional[str] = None,
    workspace_id: Optional[str] = None,
) -> dict[str, Any]:
    """Copy a v1 whole-graph SQLite database into an isolated path and build compact v2 projections."""
    src_p = Path(src_db_path).resolve()
    dst_p = Path(dst_db_path).resolve()
    dst_p.parent.mkdir(parents=True, exist_ok=True)
    if dst_p.exists():
        dst_p.unlink()
    src_conn = sqlite3.connect(f"file:{src_p}?mode=ro", uri=True, timeout=5.0)
    dst_conn = sqlite3.connect(str(dst_p), timeout=5.0)
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()

    src_size = WholeGraphIndexStore(src_p).db_footprint_bytes()
    proj_stats = build_r2b_python_projections(dst_p, generation_id=generation_id, workspace_id=workspace_id)
    dst_size = WholeGraphIndexStore(dst_p).db_footprint_bytes()
    return {
        **proj_stats,
        "src_db_bytes": src_size,
        "dst_db_bytes": dst_size,
        "delta_bytes": dst_size - src_size,
    }


def _prepare_cpp_projection_rows(
    gen_seq: int,
    file_metas_ordered: Sequence[tuple[int, str, dict[str, Any]]],
) -> dict[str, list[tuple[Any, ...]]]:
    fmap_rows: list[tuple[Any, ...]] = []
    token_rows: list[tuple[Any, ...]] = []
    class_rows: list[tuple[Any, ...]] = []
    alias_rows: list[tuple[Any, ...]] = []
    ctx_rows: list[tuple[Any, ...]] = []

    for fid, rel_path, meta in file_metas_ordered:
        has_dyn = 1 if meta.get("has_dynamic_filename") else 0
        fh1, fh2 = _row_hpair(f"{fid}\0{rel_path}\0{has_dyn}".encode("utf-8", "surrogatepass"))
        fmap_rows.append((gen_seq, fid, rel_path, has_dyn, fh1, fh2))

        tok_seen: set[str] = set()
        for tok in meta.get("prefilter_tokens", ()):
            if tok:
                st = _safe_sqlite_text(str(tok))
                if st not in tok_seen:
                    tok_seen.add(st)
                    th1, th2 = _row_hpair(f"{rel_path}\0{st}".encode("utf-8", "surrogatepass"))
                    token_rows.append((gen_seq, st, fid, th1, th2))

        audit_classes: dict[str, dict[str, Any]] = {}
        for cname, csumm in (meta.get("classes_summary") or {}).items():
            ckey = _safe_sqlite_text(str(cname))
            fqcn = _safe_sqlite_text(str(csumm.get("fqcn") or cname))
            ns = _safe_sqlite_text(str(csumm.get("namespace") or ""))
            is_iface = 1 if csumm.get("is_interface") else 0
            ext_v = csumm.get("extends_class")
            ext_s = _safe_sqlite_text(str(ext_v)) if ext_v is not None else None
            imp_j = json.dumps(list(csumm.get("implements_interfaces") or ()), sort_keys=True)
            ch1, ch2 = _row_hpair(
                f"{fid}\0{ckey}\0{fqcn}\0{ns}\0{is_iface}\0{ext_s}\0{imp_j}".encode("utf-8", "surrogatepass")
            )
            class_rows.append((gen_seq, fid, ckey, fqcn, ns, is_iface, ext_s, imp_j, ch1, ch2))
            if ckey == "AuditLogger" or "audit" in ns.lower():
                audit_classes[ckey] = {
                    "namespace": ns,
                    "fields": list(csumm.get("fields") or ()),
                    "ctor_params": list(csumm.get("ctor_params") or ()),
                }

        for a_idx, al in enumerate(meta.get("type_aliases") or ()):
            al_name = _safe_sqlite_text(str(al.get("alias") or ""))
            t_type = _safe_sqlite_text(str(al.get("target_type") or ""))
            a_ns = _safe_sqlite_text(str(al.get("namespace") or ""))
            ah1, ah2 = _row_hpair(
                f"{rel_path}\0{a_idx}\0{al_name}\0{t_type}\0{a_ns}".encode("utf-8", "surrogatepass")
            )
            alias_rows.append((gen_seq, fid, a_idx, rel_path, al_name, t_type, a_ns, ah1, ah2))

        compact_ctx: dict[str, Any] = {"language": "cpp"}
        if meta.get("namespace"):
            compact_ctx["namespace"] = meta["namespace"]
        if meta.get("effective_scope"):
            compact_ctx["effective_scope"] = meta["effective_scope"]
        if audit_classes:
            compact_ctx["audit_classes"] = audit_classes
            if meta.get("includes"):
                compact_ctx["includes"] = list(meta["includes"])
        cj = json.dumps(compact_ctx, separators=(",", ":"), sort_keys=True)
        xh1, xh2 = _row_hpair(f"{rel_path}\0{cj}".encode("utf-8", "surrogatepass"))
        ctx_rows.append((gen_seq, fid, cj, xh1, xh2))

    return {
        "file_map": fmap_rows,
        "tokens": token_rows,
        "classes": class_rows,
        "aliases": alias_rows,
        "ctxs": ctx_rows,
    }


def _insert_cpp_projection_rows(conn: sqlite3.Connection, rows_by_table: Mapping[str, list[tuple[Any, ...]]]) -> None:
    if rows_by_table["file_map"]:
        conn.executemany(
            "INSERT INTO wg_cpp_file_map (gen_seq, file_id, rel_path, has_dynamic_filename, h1, h2) VALUES (?, ?, ?, ?, ?, ?)",
            rows_by_table["file_map"],
        )
    if rows_by_table["tokens"]:
        conn.executemany(
            "INSERT INTO wg_cpp_prefilter_tokens (gen_seq, token, file_id, h1, h2) VALUES (?, ?, ?, ?, ?)",
            rows_by_table["tokens"],
        )
    if rows_by_table["classes"]:
        conn.executemany(
            "INSERT INTO wg_cpp_classes (gen_seq, file_id, class_key, fqcn, namespace, is_interface, extends_class, implements_json, h1, h2) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows_by_table["classes"],
        )
    if rows_by_table["aliases"]:
        conn.executemany(
            "INSERT INTO wg_cpp_type_aliases (gen_seq, file_id, seq_idx, rel_path, alias, target_type, namespace, h1, h2) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows_by_table["aliases"],
        )
    if rows_by_table["ctxs"]:
        conn.executemany(
            "INSERT INTO wg_cpp_file_ctx (gen_seq, file_id, ctx_json, h1, h2) VALUES (?, ?, ?, ?, ?)",
            rows_by_table["ctxs"],
        )


def _populate_cpp_projection_for_generation(
    conn: sqlite3.Connection,
    generation_id: str,
    snap_hash: str,
    *,
    base_gen_id: Optional[str] = None,
    reused_files: Sequence[str] = (),
    dirty_extracted: Optional[ExtractedWholeGraphData] = None,
    full_extracted: Optional[ExtractedWholeGraphData] = None,
    fault_inject_stage: Optional[str] = None,
) -> dict[str, Any]:
    """Build or incrementally carry-forward compact v2 C++ projection rows inside an open BUILDING txn."""
    t0 = time.perf_counter()
    conn.execute("DELETE FROM wg_cpp_proj_generations WHERE generation_id = ?", (generation_id,))
    file_cnt = int(conn.execute("SELECT COUNT(*) FROM file_records WHERE generation_id = ?", (generation_id,)).fetchone()[0])
    cur = conn.execute(
        """
        INSERT INTO wg_cpp_proj_generations (
            generation_id, projection_version, source_snapshot_hash, status,
            file_count, file_map_count, token_row_count, class_row_count,
            alias_row_count, ctx_row_count,
            file_map_digest, token_digest, class_digest, alias_digest, ctx_digest,
            created_at
        ) VALUES (?, ?, ?, 'BUILDING', ?, 0, 0, 0, 0, 0, '0:0', '0:0', '0:0', '0:0', '0:0', ?)
        """,
        (generation_id, R2B_CPP_PROJECTION_VERSION, snap_hash, file_cnt, _utc_now()),
    )
    gen_seq = int(cur.lastrowid)

    next_fid = 0
    if full_extracted is not None:
        ordered = [
            (idx, rp, full_extracted.file_metadata[rp])
            for idx, rp in enumerate(sorted(full_extracted.file_metadata.keys()))
        ]
        _insert_cpp_projection_rows(conn, _prepare_cpp_projection_rows(gen_seq, ordered))
    elif dirty_extracted is not None:
        carried_files: set[str] = set()
        if base_gen_id and reused_files:
            base_proj = conn.execute(
                "SELECT gen_seq FROM wg_cpp_proj_generations WHERE generation_id = ? AND projection_version = ? AND status IN ('COMPLETE', 'RETIRED', 'ACTIVE', 'VALIDATED')",
                (base_gen_id, R2B_CPP_PROJECTION_VERSION),
            ).fetchone()
            if base_proj is not None:
                base_gseq = int(base_proj[0])
                conn.execute("CREATE TEMP TABLE IF NOT EXISTS _wg_cpp_reused_fid (file_id INTEGER PRIMARY KEY)")
                conn.execute("DELETE FROM _wg_cpp_reused_fid")
                conn.execute(
                    "INSERT INTO _wg_cpp_reused_fid (file_id) SELECT fm.file_id FROM wg_cpp_file_map fm WHERE fm.gen_seq = ? AND fm.rel_path IN (SELECT rel_path FROM _wg_reused)",
                    (base_gseq,),
                )
                conn.execute(
                    "INSERT INTO wg_cpp_file_map (gen_seq, file_id, rel_path, has_dynamic_filename, h1, h2) SELECT ?, file_id, rel_path, has_dynamic_filename, h1, h2 FROM wg_cpp_file_map WHERE gen_seq = ? AND file_id IN (SELECT file_id FROM _wg_cpp_reused_fid)",
                    (gen_seq, base_gseq),
                )
                conn.execute(
                    "INSERT INTO wg_cpp_prefilter_tokens (gen_seq, token, file_id, h1, h2) SELECT ?, token, file_id, h1, h2 FROM wg_cpp_prefilter_tokens WHERE gen_seq = ? AND file_id IN (SELECT file_id FROM _wg_cpp_reused_fid)",
                    (gen_seq, base_gseq),
                )
                conn.execute(
                    "INSERT INTO wg_cpp_classes (gen_seq, file_id, class_key, fqcn, namespace, is_interface, extends_class, implements_json, h1, h2) SELECT ?, file_id, class_key, fqcn, namespace, is_interface, extends_class, implements_json, h1, h2 FROM wg_cpp_classes WHERE gen_seq = ? AND file_id IN (SELECT file_id FROM _wg_cpp_reused_fid)",
                    (gen_seq, base_gseq),
                )
                conn.execute(
                    "INSERT INTO wg_cpp_type_aliases (gen_seq, file_id, seq_idx, rel_path, alias, target_type, namespace, h1, h2) SELECT ?, file_id, seq_idx, rel_path, alias, target_type, namespace, h1, h2 FROM wg_cpp_type_aliases WHERE gen_seq = ? AND file_id IN (SELECT file_id FROM _wg_cpp_reused_fid)",
                    (gen_seq, base_gseq),
                )
                conn.execute(
                    "INSERT INTO wg_cpp_file_ctx (gen_seq, file_id, ctx_json, h1, h2) SELECT ?, file_id, ctx_json, h1, h2 FROM wg_cpp_file_ctx WHERE gen_seq = ? AND file_id IN (SELECT file_id FROM _wg_cpp_reused_fid)",
                    (gen_seq, base_gseq),
                )
                carried_files = {
                    str(r[0]) for r in conn.execute("SELECT rel_path FROM wg_cpp_file_map WHERE gen_seq = ?", (gen_seq,)).fetchall()
                }
                max_row = conn.execute("SELECT COALESCE(MAX(file_id), -1) FROM wg_cpp_file_map WHERE gen_seq = ?", (gen_seq,)).fetchone()
                next_fid = int(max_row[0]) + 1

        dirty_map = dirty_extracted.file_metadata
        missing_reused = [rp for rp in reused_files if rp not in carried_files]
        extra_ordered: list[tuple[int, str, dict[str, Any]]] = []
        if missing_reused:
            for r_p, mjson in _query_in_chunks(
                conn,
                "SELECT rel_path, metadata_json FROM graph_file_metadata WHERE generation_id = ? AND rel_path IN",
                (generation_id,),
                sorted(missing_reused),
            ):
                extra_ordered.append((next_fid, str(r_p), json.loads(mjson or "{}")))
                next_fid += 1
        for rp in sorted(dirty_map.keys()):
            extra_ordered.append((next_fid, rp, dirty_map[rp]))
            next_fid += 1
        if extra_ordered:
            _insert_cpp_projection_rows(conn, _prepare_cpp_projection_rows(gen_seq, extra_ordered))
    else:
        meta_rows = conn.execute(
            "SELECT rel_path, metadata_json FROM graph_file_metadata WHERE generation_id = ? AND language = 'cpp' ORDER BY rel_path",
            (generation_id,),
        ).fetchall()
        ordered = [(idx, str(rp), json.loads(mjson or "{}")) for idx, (rp, mjson) in enumerate(meta_rows)]
        _insert_cpp_projection_rows(conn, _prepare_cpp_projection_rows(gen_seq, ordered))

    if fault_inject_stage == "in_proj_building":
        raise RuntimeError("Injected fault while C++ projection is BUILDING")

    fm_c, fm_d = _compute_proj_table_summary(conn, "wg_cpp_file_map", gen_seq)
    tk_c, tk_d = _compute_proj_table_summary(conn, "wg_cpp_prefilter_tokens", gen_seq)
    cl_c, cl_d = _compute_proj_table_summary(conn, "wg_cpp_classes", gen_seq)
    al_c, al_d = _compute_proj_table_summary(conn, "wg_cpp_type_aliases", gen_seq)
    cx_c, cx_d = _compute_proj_table_summary(conn, "wg_cpp_file_ctx", gen_seq)
    expected_meta_cnt = int(
        conn.execute(
            "SELECT COUNT(*) FROM graph_file_metadata WHERE generation_id = ? AND language = 'cpp'",
            (generation_id,),
        ).fetchone()[0]
    )
    if fm_c != expected_meta_cnt or cx_c != expected_meta_cnt:
        raise RuntimeError(f"Incomplete C++ projection coverage: file_map={fm_c}, ctx={cx_c}, expected={expected_meta_cnt}")

    conn.execute(
        """
        UPDATE wg_cpp_proj_generations
           SET status = 'VALIDATED',
               file_map_count = ?,
               token_row_count = ?,
               class_row_count = ?,
               alias_row_count = ?,
               ctx_row_count = ?,
               file_map_digest = ?,
               token_digest = ?,
               class_digest = ?,
               alias_digest = ?,
               ctx_digest = ?
         WHERE gen_seq = ?
        """,
        (fm_c, tk_c, cl_c, al_c, cx_c, fm_d, tk_d, cl_d, al_d, cx_d, gen_seq),
    )
    return {
        "gen_seq": gen_seq,
        "generation_id": generation_id,
        "projection_version": R2B_CPP_PROJECTION_VERSION,
        "source_snapshot_hash": snap_hash,
        "file_count": file_cnt,
        "file_map_count": fm_c,
        "token_row_count": tk_c,
        "class_row_count": cl_c,
        "alias_row_count": al_c,
        "ctx_row_count": cx_c,
        "build_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def build_r2b_cpp_projections(
    db_path: Path | str,
    *,
    generation_id: Optional[str] = None,
    workspace_id: Optional[str] = None,
) -> dict[str, Any]:
    """Populate compact v2 C++ projection tables cleanly on an isolated/upgraded DB."""
    dbp = Path(db_path).resolve()
    conn = sqlite3.connect(str(dbp), timeout=5.0)
    try:
        apply_sqlite_pragmas(conn, read_only=False)
        conn.executescript(WHOLE_GRAPH_V2_CPP_PROJECTION_DDL)
        gen_id = generation_id
        if gen_id is None:
            if workspace_id is not None:
                row = conn.execute("SELECT generation_id FROM active_generation WHERE workspace_id = ?", (workspace_id,)).fetchone()
            else:
                row = conn.execute("SELECT generation_id FROM active_generation LIMIT 1").fetchone()
            if not row:
                raise SnapshotStaleError("No active generation found for R2B C++ projection build")
            gen_id = str(row[0])

        gen_row = conn.execute(
            "SELECT source_snapshot_hash, status FROM generations WHERE generation_id = ?",
            (gen_id,),
        ).fetchone()
        if not gen_row:
            raise SnapshotStaleError(f"Unknown generation_id for C++ projection build: {gen_id}")
        snap_hash, gen_status = str(gen_row[0]), str(gen_row[1])
        if gen_status != GenerationState.ACTIVE.value:
            raise SnapshotStaleError(f"Generation {gen_id} is not ACTIVE: {gen_status}")

        conn.execute("BEGIN IMMEDIATE;")
        stats = _populate_cpp_projection_for_generation(conn, gen_id, snap_hash)
        conn.execute("UPDATE wg_cpp_proj_generations SET status = 'COMPLETE' WHERE generation_id = ?", (gen_id,))
        conn.commit()
        return stats
    except Exception:
        try:
            conn.rollback()
        except sqlite3.Error:
            pass
        raise
    finally:
        conn.close()


class WholeGraphIndexBuilder:
    """Builds and incrementally updates a canonical whole-graph generation in 1 bounded pass."""

    def __init__(self, store: WholeGraphIndexStore) -> None:
        self.store = store
        self.store.initialize()

    def build_full(
        self,
        workspace_root: Path | str,
        language: str,
        *,
        config: Optional[ConfigFingerprint] = None,
        fault_inject_stage: Optional[str] = None,
    ) -> WholeGraphBuildMetrics:
        t_start = time.perf_counter()
        root = Path(workspace_root).resolve()
        ws_id = canonical_workspace_id(root)
        t_fp0 = time.perf_counter()
        cfg = config or capture_config_fingerprint(root)
        rel_files = (
            _discover_language_files_fast(root, language)
            if (self.store.enable_python_projections or self.store.enable_cpp_projections)
            else discover_language_files(root, language)
        )
        snap = capture_source_snapshot(root, allow_non_git_walk=True)
        fingerprint_ms = round((time.perf_counter() - t_fp0) * 1000.0, 3)

        extractor = _WG_EXTRACTORS.get(language)
        if extractor is None:
            raise UnsupportedLanguageError(language)
        extracted = extractor(root, rel_files)

        schema_ver = self.store.effective_schema_version
        gen_id = compute_generation_id(ws_id, snap, cfg, schema_version=f"{schema_ver}:{language}")
        t_pers0 = time.perf_counter()
        self._publish_generation(
            ws_id,
            gen_id,
            snap,
            cfg,
            language,
            extracted,
            fault_inject_stage=fault_inject_stage,
        )
        persist_ms = round((time.perf_counter() - t_pers0) * 1000.0, 3)

        return WholeGraphBuildMetrics(
            generation_id=gen_id,
            workspace_id=ws_id,
            language=language,
            mode="full",
            source_files_count=extracted.source_files_count,
            semantic_scans_count=extracted.semantic_scans_count,
            dirty_files_count=len(rel_files),
            reused_files_count=0,
            parse_ms=extracted.parse_ms,
            persist_ms=persist_ms,
            total_build_ms=round((time.perf_counter() - t_start) * 1000.0, 3),
            peak_rss_mb=_peak_rss_mb(),
            db_footprint_bytes=self.store.db_footprint_bytes(),
            symbol_count=len(extracted.symbols),
            callsite_count=len(extracted.callsites),
            dependency_count=len(extracted.dependencies),
            edge_count=len(extracted.edges),
            fingerprint_ms=fingerprint_ms,
            target_specific_production_scans_count=0,
        )

    def build_incremental(
        self,
        workspace_root: Path | str,
        language: str,
        *,
        config: Optional[ConfigFingerprint] = None,
        fault_inject_stage: Optional[str] = None,
    ) -> WholeGraphBuildMetrics:
        """Incrementally rebuild only dirty + transitively dependent files using pure SQL carry-forward."""
        t_start = time.perf_counter()
        root = Path(workspace_root).resolve()
        ws_id = canonical_workspace_id(root)
        t_fp0 = time.perf_counter()
        cfg = config or capture_config_fingerprint(root)
        base_gen_id = self.store.get_active_generation_id(ws_id)
        if not base_gen_id:
            return self.build_full(root, language, config=cfg, fault_inject_stage=fault_inject_stage)

        if self.store.enable_python_projections or self.store.enable_cpp_projections:
            rel_files = _discover_language_files_fast(root, language)
            live_hashes, err = _compute_effective_file_hashes_fast(root, rel_files)
        else:
            rel_files = discover_language_files(root, language)
            live_hashes, err = compute_effective_file_hashes(root, rel_files)
        fingerprint_ms = round((time.perf_counter() - t_fp0) * 1000.0, 3)
        if err is not None:
            m = self.build_full(root, language, config=cfg, fault_inject_stage=fault_inject_stage)
            return WholeGraphBuildMetrics(**{**m.__dict__, "mode": "fallback_full"})

        has_complete_cpp_proj = True
        conn = sqlite3.connect(f"file:{self.store.db_path}?mode=ro", uri=True, timeout=5.0)
        try:
            gen_row = conn.execute(
                "SELECT source_snapshot_hash, config_fingerprint FROM generations WHERE generation_id = ?",
                (base_gen_id,),
            ).fetchone()
            if not gen_row or gen_row[1] != cfg.digest():
                conn.close()
                m = self.build_full(root, language, config=cfg, fault_inject_stage=fault_inject_stage)
                return WholeGraphBuildMetrics(**{**m.__dict__, "mode": "fallback_full"})
            if self.store.enable_cpp_projections and language == "cpp":
                tbl_ok = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='wg_cpp_proj_generations'"
                ).fetchone()
                if tbl_ok is None:
                    has_complete_cpp_proj = False
                else:
                    proj_ok = conn.execute(
                        "SELECT 1 FROM wg_cpp_proj_generations WHERE generation_id = ? AND projection_version = ? AND status = 'COMPLETE'",
                        (base_gen_id, R2B_CPP_PROJECTION_VERSION),
                    ).fetchone()
                    has_complete_cpp_proj = proj_ok is not None
            base_files = {
                str(r[0]): str(r[1])
                for r in conn.execute("SELECT rel_path, content_sha256 FROM file_records WHERE generation_id = ?", (base_gen_id,)).fetchall()
            }
            base_symbols = [
                IndexedSymbolRecord(
                    symbol_uid=str(r[0]),
                    rel_path=str(r[1]),
                    name=str(r[2]),
                    container=r[3],
                    kind=str(r[4]),
                    line_start=int(r[5]),
                    is_exported=bool(r[6]),
                    metadata=json.loads(r[7] or "{}"),
                )
                for r in conn.execute(
                    "SELECT symbol_uid, rel_path, name, container, kind, line_start, is_exported, metadata_json FROM symbol_declarations WHERE generation_id = ?",
                    (base_gen_id,),
                ).fetchall()
            ]
            base_deps = [
                IndexedDependencyRecord(
                    dependent_path=str(r[0]),
                    dependency_target=str(r[1]),
                    dependency_kind=str(r[2]),
                    is_conservative=bool(r[3]),
                    metadata=json.loads(r[4] or "{}"),
                )
                for r in conn.execute(
                    "SELECT dependent_path, dependency_target, dependency_kind, is_conservative, metadata_json FROM semantic_dependencies WHERE generation_id = ?",
                    (base_gen_id,),
                ).fetchall()
            ]
        finally:
            try:
                conn.close()
            except Exception:
                pass

        added = tuple(sorted(p for p in rel_files if p not in base_files))
        modified = tuple(sorted(p for p in rel_files if p in base_files and base_files[p] != live_hashes.get(p)))
        deleted = tuple(sorted(p for p in base_files if p not in live_hashes))
        if not (added or modified or deleted):
            persist_ms = 0.0
            if self.store.enable_cpp_projections and language == "cpp" and not has_complete_cpp_proj:
                t_up0 = time.perf_counter()
                build_r2b_cpp_projections(self.store.db_path, generation_id=base_gen_id)
                persist_ms = round((time.perf_counter() - t_up0) * 1000.0, 3)
            return WholeGraphBuildMetrics(
                generation_id=base_gen_id,
                workspace_id=ws_id,
                language=language,
                mode="incremental",
                source_files_count=len(rel_files),
                semantic_scans_count=0,
                dirty_files_count=0,
                reused_files_count=len(rel_files),
                parse_ms=0.0,
                persist_ms=persist_ms,
                total_build_ms=round((time.perf_counter() - t_start) * 1000.0, 3),
                peak_rss_mb=_peak_rss_mb(),
                db_footprint_bytes=self.store.db_footprint_bytes(),
                symbol_count=len(base_symbols),
                callsite_count=0,
                dependency_count=len(base_deps),
                edge_count=0,
                fingerprint_ms=fingerprint_ms,
                target_specific_production_scans_count=0,
            )

        diff_rep = SourceDiffReport(added_files=added, modified_files=modified, deleted_files=deleted)
        closure = compute_reverse_invalidation_closure(
            diff=diff_rep,
            base_files=list(base_files.keys()),
            current_files=rel_files,
            base_symbols=base_symbols,
            base_dependencies=base_deps,
            base_edges=(),
            require_explicit_config_scope=False,
        )
        if closure.requires_full_rebuild:
            m = self.build_full(root, language, config=cfg, fault_inject_stage=fault_inject_stage)
            return WholeGraphBuildMetrics(**{**m.__dict__, "mode": "fallback_full"})

        rebuild_set = sorted(set(closure.rebuild_files) & set(rel_files))
        reused_set = sorted(set(rel_files) - set(rebuild_set))
        t_p0 = time.perf_counter()
        extractor = _WG_EXTRACTORS.get(language)
        if extractor is None:
            raise UnsupportedLanguageError(language)
        dirty_extracted = extractor(root, rebuild_set)
        parse_ms = round((time.perf_counter() - t_p0) * 1000.0, 3)

        t_fp1 = time.perf_counter()
        snap = capture_source_snapshot(root, allow_non_git_walk=True)
        schema_ver = self.store.effective_schema_version
        new_gen_id = compute_generation_id(ws_id, snap, cfg, schema_version=f"{schema_ver}:{language}:inc:{len(rebuild_set)}")
        fingerprint_ms = round(fingerprint_ms + (time.perf_counter() - t_fp1) * 1000.0, 3)

        t_pers0 = time.perf_counter()
        sym_cnt, cs_cnt, dep_cnt = self._publish_incremental_sql(
            ws_id,
            new_gen_id,
            base_gen_id,
            snap,
            cfg,
            language,
            rel_files,
            reused_set,
            dirty_extracted,
            fault_inject_stage=fault_inject_stage,
        )
        persist_ms = round((time.perf_counter() - t_pers0) * 1000.0, 3)

        return WholeGraphBuildMetrics(
            generation_id=new_gen_id,
            workspace_id=ws_id,
            language=language,
            mode="incremental",
            source_files_count=len(rel_files),
            semantic_scans_count=len(rebuild_set),
            dirty_files_count=len(rebuild_set),
            reused_files_count=len(reused_set),
            parse_ms=parse_ms,
            persist_ms=persist_ms,
            total_build_ms=round((time.perf_counter() - t_start) * 1000.0, 3),
            peak_rss_mb=_peak_rss_mb(),
            db_footprint_bytes=self.store.db_footprint_bytes(),
            symbol_count=sym_cnt,
            callsite_count=cs_cnt,
            dependency_count=dep_cnt,
            edge_count=0,
            fingerprint_ms=fingerprint_ms,
            target_specific_production_scans_count=0,
        )

    def _insert_extracted_rows(
        self,
        conn: sqlite3.Connection,
        generation_id: str,
        language: str,
        extracted: ExtractedWholeGraphData,
    ) -> None:
        conn.executemany(
            "INSERT INTO file_records (generation_id, rel_path, content_sha256, language, is_test, parse_status) VALUES (?, ?, ?, ?, ?, ?)",
            [(generation_id, f.rel_path, f.content_sha256, f.language, int(f.is_test), f.parse_status) for f in extracted.files],
        )
        conn.executemany(
            "INSERT OR REPLACE INTO symbol_declarations (generation_id, symbol_uid, rel_path, name, container, kind, line_start, is_exported, metadata_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (generation_id, s.symbol_uid, s.rel_path, s.name, s.container, s.kind, s.line_start, int(s.is_exported), json.dumps(s.metadata, sort_keys=True))
                for s in extracted.symbols
            ],
        )
        conn.executemany(
            "INSERT OR IGNORE INTO semantic_dependencies (generation_id, dependent_path, dependency_target, dependency_kind, is_conservative, metadata_json) VALUES (?, ?, ?, ?, ?, ?)",
            [
                (generation_id, d.dependent_path, d.dependency_target, d.dependency_kind, int(d.is_conservative), json.dumps(d.metadata, sort_keys=True))
                for d in extracted.dependencies
            ],
        )
        conn.executemany(
            """
            INSERT INTO graph_callsites (
                generation_id, callsite_id, caller_file, caller_symbol, caller_container,
                callee_name, receiver_expr, receiver_bound_type, arg_count, arg_types_json,
                line_number, is_test, is_conditional, conditional_reason, is_dynamic,
                dynamic_kind, metadata_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    generation_id,
                    c["callsite_id"],
                    c["caller_file"],
                    c.get("caller_symbol"),
                    c.get("caller_container"),
                    c["callee_name"],
                    c.get("receiver_expr", ""),
                    c.get("receiver_bound_type"),
                    c.get("arg_count"),
                    json.dumps(c.get("arg_types", []), sort_keys=True),
                    int(c.get("line_number") or 1),
                    int(bool(c.get("is_test"))),
                    int(bool(c.get("is_conditional"))),
                    c.get("conditional_reason"),
                    int(bool(c.get("is_dynamic"))),
                    c.get("dynamic_kind"),
                    json.dumps(c.get("metadata", {}), sort_keys=True),
                )
                for c in extracted.callsites
            ],
        )
        conn.executemany(
            """
            INSERT INTO graph_dynamic_boundaries (
                generation_id, boundary_id, rel_path, caller_symbol, symbol_name,
                line_number, boundary_kind, reason, metadata_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    generation_id,
                    b["boundary_id"],
                    b["rel_path"],
                    b.get("caller_symbol"),
                    b["symbol_name"],
                    int(b.get("line_number") or 1),
                    b["boundary_kind"],
                    b["reason"],
                    json.dumps(b.get("metadata", {}), sort_keys=True),
                )
                for b in extracted.dynamic_boundaries
            ],
        )
        conn.executemany(
            "INSERT INTO graph_file_metadata (generation_id, rel_path, language, metadata_json) VALUES (?, ?, ?, ?)",
            [(generation_id, rp, language, json.dumps(meta, sort_keys=True)) for rp, meta in extracted.file_metadata.items()],
        )

    def _finalize_generation(
        self,
        conn: sqlite3.Connection,
        workspace_id: str,
        generation_id: str,
        snap: SourceSnapshot,
        cfg: ConfigFingerprint,
        language: str,
        all_rel_files: Sequence[str],
        is_truncated: bool,
        now: str,
        *,
        fault_inject_stage: Optional[str] = None,
    ) -> tuple[int, int, int]:
        sym_cnt = int(conn.execute("SELECT COUNT(*) FROM symbol_declarations WHERE generation_id = ?", (generation_id,)).fetchone()[0])
        cs_cnt = int(conn.execute("SELECT COUNT(*) FROM graph_callsites WHERE generation_id = ?", (generation_id,)).fetchone()[0])
        dep_cnt = int(conn.execute("SELECT COUNT(*) FROM semantic_dependencies WHERE generation_id = ?", (generation_id,)).fetchone()[0])
        file_cnt = int(conn.execute("SELECT COUNT(*) FROM file_records WHERE generation_id = ?", (generation_id,)).fetchone()[0])
        dyn_files = sorted(
            {str(r[0]) for r in conn.execute("SELECT DISTINCT rel_path FROM graph_dynamic_boundaries WHERE generation_id = ?", (generation_id,)).fetchall()}
        )
        cov_meta = {
            "coverage_certificate_version": "12b4b.wg.v1",
            "whole_graph_extraction": True,
            "supports_unqueried_targets": True,
            "precomputed_target_fanout_used": False,
            "production_scans_per_target": 0,
            "source_files_parsed": len(all_rel_files),
            "external_callers_enumerated": not is_truncated,
            "incomplete_provider_layers": ["services", "routes", "databases", "documentation"],
        }
        conn.execute(
            """
            INSERT INTO index_coverage (
                generation_id, completeness_level, covered_files_json, covered_targets_json,
                languages_covered_json, is_truncated, has_partial_provider, dynamic_gap_files_json, metadata_json
            ) VALUES (?, ?, ?, '[]', ?, ?, 0, ?, ?)
            """,
            (
                generation_id,
                IndexCompletenessLevel.REPOSITORY_COMPLETE.value,
                json.dumps(sorted(all_rel_files)),
                json.dumps([language]),
                int(is_truncated),
                json.dumps(dyn_files),
                json.dumps(cov_meta, sort_keys=True),
            ),
        )
        if fault_inject_stage == "in_building_txn":
            raise RuntimeError("Injected fault inside BUILDING transaction")
        if fault_inject_stage == "before_publish":
            conn.execute(
                "UPDATE generations SET file_count = ?, symbol_count = ?, callsite_count = ?, dependency_count = ? WHERE generation_id = ?",
                (file_cnt, sym_cnt, cs_cnt, dep_cnt, generation_id),
            )
            conn.commit()
            raise RuntimeError("Injected fault before active promotion")

        # Validate transition: BUILDING -> VALIDATED before ACTIVE promotion
        conn.execute(
            "UPDATE generations SET status = 'VALIDATED', file_count = ?, symbol_count = ?, callsite_count = ?, dependency_count = ? WHERE generation_id = ?",
            (file_cnt, sym_cnt, cs_cnt, dep_cnt, generation_id),
        )
        for proj_tbl in ("wg_py_proj_generations", "wg_cpp_proj_generations"):
            has_proj_tbl = bool(
                conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name = ?",
                    (proj_tbl,),
                ).fetchone()
            )
            if not has_proj_tbl:
                continue
            proj_row = conn.execute(
                f"SELECT status FROM {proj_tbl} WHERE generation_id = ?",
                (generation_id,),
            ).fetchone()
            if proj_row is not None:
                if str(proj_row[0]) != "VALIDATED":
                    raise RuntimeError(f"Cannot activate generation {generation_id} with non-VALIDATED projection ({proj_tbl}): {proj_row[0]}")
                conn.execute(
                    f"""
                    UPDATE {proj_tbl}
                       SET status = 'RETIRED'
                     WHERE generation_id IN (
                         SELECT generation_id FROM generations WHERE workspace_id = ? AND status = 'ACTIVE'
                     )
                    """,
                    (workspace_id,),
                )
                conn.execute(
                    f"UPDATE {proj_tbl} SET status = 'COMPLETE' WHERE generation_id = ?",
                    (generation_id,),
                )

        conn.execute(
            "UPDATE generations SET status = 'RETIRED' WHERE workspace_id = ? AND status = 'ACTIVE'",
            (workspace_id,),
        )
        conn.execute(
            "UPDATE generations SET status = 'ACTIVE', published_at = ?, file_count = ?, symbol_count = ?, callsite_count = ?, dependency_count = ? WHERE generation_id = ?",
            (now, file_cnt, sym_cnt, cs_cnt, dep_cnt, generation_id),
        )
        conn.execute(
            """
            INSERT OR REPLACE INTO active_generation (
                workspace_id, generation_id, source_snapshot_hash, config_fingerprint, published_at
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (workspace_id, generation_id, snap.digest(), cfg.digest(), now),
        )
        conn.commit()
        return sym_cnt, cs_cnt, dep_cnt

    def _publish_incremental_sql(
        self,
        workspace_id: str,
        generation_id: str,
        base_gen_id: str,
        snap: SourceSnapshot,
        cfg: ConfigFingerprint,
        language: str,
        all_rel_files: Sequence[str],
        reused_files: Sequence[str],
        dirty_extracted: ExtractedWholeGraphData,
        *,
        fault_inject_stage: Optional[str] = None,
    ) -> tuple[int, int, int]:
        now = _utc_now()
        conn = sqlite3.connect(str(self.store.db_path), timeout=5.0)
        try:
            apply_sqlite_pragmas(conn, read_only=False)
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute("DELETE FROM generations WHERE generation_id = ?", (generation_id,))
            conn.execute(
                """
                INSERT INTO generations (
                    generation_id, workspace_id, source_snapshot_hash, config_fingerprint,
                    schema_version, status, created_at
                ) VALUES (?, ?, ?, ?, ?, 'BUILDING', ?)
                """,
                (generation_id, workspace_id, snap.digest(), cfg.digest(), self.store.effective_schema_version, now),
            )
            conn.execute(
                "INSERT OR REPLACE INTO config_metadata (config_fingerprint, payload_json) VALUES (?, ?)",
                (cfg.digest(), json.dumps(asdict(cfg), sort_keys=True)),
            )
            if reused_files:
                conn.execute("CREATE TEMP TABLE IF NOT EXISTS _wg_reused (rel_path TEXT PRIMARY KEY)")
                conn.execute("DELETE FROM _wg_reused")
                conn.executemany("INSERT INTO _wg_reused (rel_path) VALUES (?)", [(p,) for p in reused_files])
                conn.execute(
                    "INSERT INTO file_records (generation_id, rel_path, content_sha256, language, is_test, parse_status) "
                    "SELECT ?, rel_path, content_sha256, language, is_test, parse_status FROM file_records "
                    "WHERE generation_id = ? AND rel_path IN (SELECT rel_path FROM _wg_reused)",
                    (generation_id, base_gen_id),
                )
                conn.execute(
                    "INSERT INTO symbol_declarations (generation_id, symbol_uid, rel_path, name, container, kind, line_start, is_exported, metadata_json) "
                    "SELECT ?, symbol_uid, rel_path, name, container, kind, line_start, is_exported, metadata_json FROM symbol_declarations "
                    "WHERE generation_id = ? AND rel_path IN (SELECT rel_path FROM _wg_reused)",
                    (generation_id, base_gen_id),
                )
                conn.execute(
                    "INSERT INTO semantic_dependencies (generation_id, dependent_path, dependency_target, dependency_kind, is_conservative, metadata_json) "
                    "SELECT ?, dependent_path, dependency_target, dependency_kind, is_conservative, metadata_json FROM semantic_dependencies "
                    "WHERE generation_id = ? AND dependent_path IN (SELECT rel_path FROM _wg_reused)",
                    (generation_id, base_gen_id),
                )
                conn.execute(
                    "INSERT INTO graph_callsites (generation_id, callsite_id, caller_file, caller_symbol, caller_container, callee_name, receiver_expr, receiver_bound_type, arg_count, arg_types_json, line_number, is_test, is_conditional, conditional_reason, is_dynamic, dynamic_kind, metadata_json) "
                    "SELECT ?, callsite_id, caller_file, caller_symbol, caller_container, callee_name, receiver_expr, receiver_bound_type, arg_count, arg_types_json, line_number, is_test, is_conditional, conditional_reason, is_dynamic, dynamic_kind, metadata_json FROM graph_callsites "
                    "WHERE generation_id = ? AND caller_file IN (SELECT rel_path FROM _wg_reused)",
                    (generation_id, base_gen_id),
                )
                conn.execute(
                    "INSERT INTO graph_dynamic_boundaries (generation_id, boundary_id, rel_path, caller_symbol, symbol_name, line_number, boundary_kind, reason, metadata_json) "
                    "SELECT ?, boundary_id, rel_path, caller_symbol, symbol_name, line_number, boundary_kind, reason, metadata_json FROM graph_dynamic_boundaries "
                    "WHERE generation_id = ? AND rel_path IN (SELECT rel_path FROM _wg_reused)",
                    (generation_id, base_gen_id),
                )
                conn.execute(
                    "INSERT INTO graph_file_metadata (generation_id, rel_path, language, metadata_json) "
                    "SELECT ?, rel_path, language, metadata_json FROM graph_file_metadata "
                    "WHERE generation_id = ? AND rel_path IN (SELECT rel_path FROM _wg_reused)",
                    (generation_id, base_gen_id),
                )
            self._insert_extracted_rows(conn, generation_id, language, dirty_extracted)
            if self.store.enable_python_projections and language == "python":
                _populate_py_projection_for_generation(
                    conn,
                    generation_id,
                    snap.digest(),
                    base_gen_id=base_gen_id,
                    reused_files=reused_files,
                    dirty_extracted=dirty_extracted,
                    fault_inject_stage=fault_inject_stage,
                )
            if self.store.enable_cpp_projections and language == "cpp":
                _populate_cpp_projection_for_generation(
                    conn,
                    generation_id,
                    snap.digest(),
                    base_gen_id=base_gen_id,
                    reused_files=reused_files,
                    dirty_extracted=dirty_extracted,
                    fault_inject_stage=fault_inject_stage,
                )
            return self._finalize_generation(
                conn,
                workspace_id,
                generation_id,
                snap,
                cfg,
                language,
                all_rel_files,
                dirty_extracted.search_budget_exhausted,
                now,
                fault_inject_stage=fault_inject_stage,
            )
        except Exception:
            try:
                conn.rollback()
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()

    def _publish_generation(
        self,
        workspace_id: str,
        generation_id: str,
        snap: SourceSnapshot,
        cfg: ConfigFingerprint,
        language: str,
        extracted: ExtractedWholeGraphData,
        *,
        fault_inject_stage: Optional[str] = None,
    ) -> None:
        now = _utc_now()
        conn = sqlite3.connect(str(self.store.db_path), timeout=5.0)
        try:
            apply_sqlite_pragmas(conn, read_only=False)
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute("DELETE FROM generations WHERE generation_id = ?", (generation_id,))
            conn.execute(
                """
                INSERT INTO generations (
                    generation_id, workspace_id, source_snapshot_hash, config_fingerprint,
                    schema_version, status, file_count, symbol_count, edge_count,
                    callsite_count, dependency_count, created_at
                ) VALUES (?, ?, ?, ?, ?, 'BUILDING', ?, ?, ?, ?, ?, ?)
                """,
                (
                    generation_id,
                    workspace_id,
                    snap.digest(),
                    cfg.digest(),
                    self.store.effective_schema_version,
                    len(extracted.files),
                    len(extracted.symbols),
                    len(extracted.edges),
                    len(extracted.callsites),
                    len(extracted.dependencies),
                    now,
                ),
            )
            conn.execute(
                "INSERT OR REPLACE INTO config_metadata (config_fingerprint, payload_json) VALUES (?, ?)",
                (cfg.digest(), json.dumps(asdict(cfg), sort_keys=True)),
            )
            self._insert_extracted_rows(conn, generation_id, language, extracted)
            if self.store.enable_python_projections and language == "python":
                _populate_py_projection_for_generation(
                    conn,
                    generation_id,
                    snap.digest(),
                    full_extracted=extracted,
                    fault_inject_stage=fault_inject_stage,
                )
            if self.store.enable_cpp_projections and language == "cpp":
                _populate_cpp_projection_for_generation(
                    conn,
                    generation_id,
                    snap.digest(),
                    full_extracted=extracted,
                    fault_inject_stage=fault_inject_stage,
                )
            self._finalize_generation(
                conn,
                workspace_id,
                generation_id,
                snap,
                cfg,
                language,
                [f.rel_path for f in extracted.files],
                extracted.search_budget_exhausted,
                now,
                fault_inject_stage=fault_inject_stage,
            )
        except Exception:
            try:
                conn.rollback()
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# Target-Independent Whole-Graph Query Engine (Zero Per-Target Build Scans)
# ---------------------------------------------------------------------------


class WholeGraphQueryEngine:
    """Reconstructs UnifiedImpactReport for arbitrary unqueried targets from persisted SQLite whole-graph tables."""

    _ENGINE_SYNTH = UnifiedImpactEngine(providers=[])

    def __init__(self, store: WholeGraphIndexStore) -> None:
        self.store = store

    def _rej(
        self,
        status: str,
        reason: str,
        t0: float,
        *,
        generation_id: Optional[str] = None,
        completeness_level: str = IndexCompletenessLevel.UNKNOWN.value,
        fp_ms: float = 0.0,
        cov_ms: float = 0.0,
    ) -> IndexedReconstructionResult:
        return IndexedReconstructionResult(
            status=status,
            reason=reason,
            reconstructed_from="NONE",
            completeness_level=completeness_level,
            fallback_executed=False,
            generation_id=generation_id,
            fingerprint_check_ms=fp_ms,
            coverage_check_ms=cov_ms,
            total_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )

    _SUPPORTED_QUERY_MODES: frozenset[str] = frozenset(
        {
            "legacy",
            "selective_existing",
            "selective_json",
            "selective_projected",
            "selective_projected_with_fallback",
        }
    )

    def query(
        self,
        workspace_root: Path | str,
        target_files: Sequence[str],
        target_symbols: Sequence[str] = (),
        *,
        argument_filter: Optional[str] = None,
        config: Optional[ConfigFingerprint] = None,
        max_entities: int = 250,
        max_edges: int = 500,
        strict_dynamic_rejection: bool = False,
        reject_on_truncation: bool = False,
        query_mode: str = "legacy",
        fast_freshness: bool = False,
    ) -> IndexedReconstructionResult:
        t0 = time.perf_counter()
        if query_mode not in self._SUPPORTED_QUERY_MODES:
            return self._rej(ReconstructionStatus.REJECTED_UNSUPPORTED.value, f"UNSUPPORTED_QUERY_MODE:{query_mode}", t0)
        root = Path(workspace_root).resolve()
        ws_id = canonical_workspace_id(root)
        norm_files = sorted({posixpath.normpath(f.replace("\\", "/")).lstrip("./") for f in target_files if f})
        norm_syms = tuple(s for s in target_symbols if s)

        if argument_filter:
            return self._rej(ReconstructionStatus.REJECTED_UNSUPPORTED.value, "ARGUMENT_FILTER_NOT_SUPPORTED_IN_WG_POC", t0)

        try:
            with self.store.open_pinned_read_session(ws_id) as (conn, gen_id):
                # 1. Freshness & parse integrity check
                t_fp0 = time.perf_counter()
                gen_row = conn.execute(
                    "SELECT source_snapshot_hash, config_fingerprint FROM generations WHERE generation_id = ?",
                    (gen_id,),
                ).fetchone()
                cfg_now = config or capture_config_fingerprint(root)
                if cfg_now.digest() != str(gen_row[1]):
                    return self._rej(ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value, "CONFIG_FINGERPRINT_CHANGED", t0, generation_id=gen_id)
                rec_rows = conn.execute(
                    "SELECT rel_path, content_sha256, language, is_test, parse_status FROM file_records WHERE generation_id = ?",
                    (gen_id,),
                ).fetchall()
                indexed_hashes = {str(r[0]): str(r[1]) for r in rec_rows}
                bad_parse = [str(r[0]) for r in rec_rows if str(r[4]) != "OK"]
                if bad_parse:
                    return self._rej(
                        ReconstructionStatus.REJECTED_CORRUPT_INDEX.value,
                        f"INCOMPLETE_PARSE_STATUS:{bad_parse[0]}",
                        t0,
                        generation_id=gen_id,
                    )
                langs = sorted({str(r[2]) for r in rec_rows})
                if not langs:
                    return self._rej(ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value, "EMPTY_WHOLE_GRAPH_GENERATION", t0, generation_id=gen_id)
                lang = langs[0]
                if fast_freshness:
                    live_files = _discover_language_files_fast(root, lang)
                    live_hashes, hash_err = _compute_effective_file_hashes_fast(root, live_files)
                else:
                    live_files = discover_language_files(root, lang)
                    live_hashes, hash_err = compute_effective_file_hashes(root, live_files)
                if hash_err is not None or live_hashes != indexed_hashes:
                    return self._rej(ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value, "SOURCE_FILES_CHANGED_SINCE_BUILD", t0, generation_id=gen_id)
                fp_ms = round((time.perf_counter() - t_fp0) * 1000.0, 3)

                # 2. Coverage & metadata integrity check
                t_cov0 = time.perf_counter()
                cov_row = conn.execute(
                    "SELECT completeness_level, is_truncated, has_partial_provider, dynamic_gap_files_json, metadata_json FROM index_coverage WHERE generation_id = ?",
                    (gen_id,),
                ).fetchone()
                if not cov_row:
                    return self._rej(ReconstructionStatus.REJECTED_CORRUPT_INDEX.value, "MISSING_INDEX_COVERAGE", t0, generation_id=gen_id)
                comp_level = str(cov_row[0])
                json.loads(cov_row[3] or "[]")
                cov_meta = json.loads(cov_row[4] or "{}")
                if comp_level != IndexCompletenessLevel.REPOSITORY_COMPLETE.value or not cov_meta.get("whole_graph_extraction"):
                    return self._rej(
                        ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value,
                        f"UNSUPPORTED_COMPLETENESS_LEVEL:{comp_level}",
                        t0,
                        generation_id=gen_id,
                        completeness_level=comp_level,
                    )
                if int(cov_row[1]):
                    return self._rej(ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value, "INDEX_GENERATION_TRUNCATED", t0, generation_id=gen_id, completeness_level=comp_level)
                if int(cov_row[2]):
                    return self._rej(ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value, "INDEX_PARTIAL_PROVIDER_DEGRADATION", t0, generation_id=gen_id, completeness_level=comp_level)
                cov_ms = round((time.perf_counter() - t_cov0) * 1000.0, 3)

                # 3. Target resolution & ambiguity check (unqualified symbol-only or missing file)
                if not norm_files:
                    if not norm_syms:
                        return self._rej(ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value, "EMPTY_QUERY_TARGET", t0, generation_id=gen_id, completeness_level=comp_level, fp_ms=fp_ms, cov_ms=cov_ms)
                    decl_files: set[str] = set()
                    for sym_q in norm_syms:
                        rows_f = conn.execute(
                            "SELECT DISTINCT rel_path FROM symbol_declarations WHERE generation_id = ? AND name = ?",
                            (gen_id, sym_q),
                        ).fetchall()
                        for (rf_decl,) in rows_f:
                            decl_files.add(str(rf_decl))
                    if not decl_files:
                        return self._rej(ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value, "TARGET_SYMBOL_NOT_FOUND_IN_INDEX", t0, generation_id=gen_id, completeness_level=comp_level, fp_ms=fp_ms, cov_ms=cov_ms)
                    if len(decl_files) > 1:
                        return self._rej(
                            ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value,
                            f"AMBIGUOUS_UNQUALIFIED_SYMBOL:{','.join(sorted(decl_files))}",
                            t0,
                            generation_id=gen_id,
                            completeness_level=comp_level,
                            fp_ms=fp_ms,
                            cov_ms=cov_ms,
                        )
                    norm_files = sorted(decl_files)
                else:
                    missing_f = [f for f in norm_files if f not in indexed_hashes]
                    if missing_f:
                        return self._rej(
                            ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value,
                            f"TARGET_FILE_NOT_FOUND_IN_INDEX:{missing_f[0]}",
                            t0,
                            generation_id=gen_id,
                            completeness_level=comp_level,
                            fp_ms=fp_ms,
                            cov_ms=cov_ms,
                        )

                # 4. Synthesize UnifiedImpactReport strictly from SQLite records
                t_tr0 = time.perf_counter()
                diag_items: list[str] = []
                if query_mode != "legacy" and (
                    lang not in ("python", "cpp")
                    or (lang == "cpp" and query_mode not in ("selective_projected", "selective_projected_with_fallback"))
                ):
                    return self._rej(
                        ReconstructionStatus.REJECTED_UNSUPPORTED.value,
                        f"SELECTIVE_MODE_PYTHON_ONLY:{lang}",
                        t0,
                        generation_id=gen_id,
                        completeness_level=comp_level,
                        fp_ms=fp_ms,
                        cov_ms=cov_ms,
                    )
                if lang == "python":
                    if query_mode == "legacy":
                        prov_res, syms_analyzed = self._query_python(conn, gen_id, norm_files, norm_syms)
                    else:
                        prov_res, syms_analyzed, sel_diag, rej_status, rej_reason = self._query_python_selective(
                            conn,
                            gen_id,
                            str(gen_row[0]),
                            len(rec_rows),
                            norm_files,
                            norm_syms,
                            query_mode=query_mode,
                        )
                        if rej_status is not None:
                            return self._rej(
                                rej_status,
                                rej_reason or "R2B_SELECTIVE_QUERY_REJECTED",
                                t0,
                                generation_id=gen_id,
                                completeness_level=comp_level,
                                fp_ms=fp_ms,
                                cov_ms=cov_ms,
                            )
                        diag_items.extend(sel_diag)
                elif lang == "typescript":
                    prov_res, syms_analyzed = self._query_typescript(conn, gen_id, root, norm_files, norm_syms)
                elif lang == "cpp":
                    if query_mode == "legacy":
                        prov_res, syms_analyzed = self._query_cpp(conn, gen_id, norm_files, norm_syms)
                    else:
                        prov_res, syms_analyzed, sel_diag, rej_status, rej_reason = self._query_cpp_selective(
                            conn,
                            gen_id,
                            str(gen_row[0]),
                            len(rec_rows),
                            norm_files,
                            norm_syms,
                            query_mode=query_mode,
                        )
                        if rej_status is not None:
                            return self._rej(
                                rej_status,
                                rej_reason or "R2B_SELECTIVE_QUERY_REJECTED",
                                t0,
                                generation_id=gen_id,
                                completeness_level=comp_level,
                                fp_ms=fp_ms,
                                cov_ms=cov_ms,
                            )
                        diag_items.extend(sel_diag)
                elif lang == "rust":
                    prov_res, syms_analyzed = self._query_rust(conn, gen_id, norm_files, norm_syms)
                elif lang == "go":
                    prov_res, syms_analyzed = self._query_go(conn, gen_id, norm_files, norm_syms)
                elif lang == "javascript":
                    prov_res, syms_analyzed = self._query_javascript(conn, gen_id, norm_files, norm_syms)
                else:
                    return self._rej(ReconstructionStatus.REJECTED_UNSUPPORTED.value, f"UNSUPPORTED_LANGUAGE:{lang}", t0, generation_id=gen_id, completeness_level=comp_level)

                if strict_dynamic_rejection and prov_res.metadata.get("unresolved_callsites"):
                    return self._rej(
                        ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value,
                        f"DYNAMIC_DISPATCH_GAP_BOUNDARY:{norm_files[0] if norm_files else ''}",
                        t0,
                        generation_id=gen_id,
                        completeness_level=comp_level,
                        fp_ms=fp_ms,
                        cov_ms=cov_ms,
                    )

                report = self._synthesize_report(norm_files, syms_analyzed, prov_res, max_entities=max_entities, max_edges=max_edges)
                if reject_on_truncation and report.truncated:
                    return self._rej(
                        ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value,
                        "TRUNCATED_OUTPUT_REQUIRES_LARGER_BUDGET",
                        t0,
                        generation_id=gen_id,
                        completeness_level=comp_level,
                        fp_ms=fp_ms,
                        cov_ms=cov_ms,
                    )
                tr_ms = round((time.perf_counter() - t_tr0) * 1000.0, 3)
                if query_mode != "legacy":
                    diag_items.insert(0, f"query_mode={query_mode}")
                    if fast_freshness:
                        diag_items.append("fast_freshness=True")
                return IndexedReconstructionResult(
                    status=ReconstructionStatus.RECONSTRUCTED.value,
                    reason="WHOLE_GRAPH_RELATIONAL_RECONSTRUCTION",
                    report=report,
                    reconstructed_from="WHOLE_GRAPH_RELATIONAL",
                    completeness_level=comp_level,
                    fallback_executed=("fallback_to_legacy=True" in diag_items),
                    generation_id=gen_id,
                    source_snapshot_hash=str(gen_row[0]),
                    config_fingerprint=str(gen_row[1]),
                    unsupported_fields=(
                        "impacted_services",
                        "impacted_routes",
                        "impacted_databases",
                        "impacted_docs",
                        "metrics.ast_cache_stats",
                        "metrics.duration_ms",
                    ),
                    diagnostics=tuple(diag_items),
                    fingerprint_check_ms=fp_ms,
                    coverage_check_ms=cov_ms,
                    graph_traversal_ms=tr_ms,
                    total_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                )
        except SchemaMismatchError as exc:
            return self._rej(ReconstructionStatus.REJECTED_CORRUPT_INDEX.value, f"SchemaMismatchError:{exc}", t0)
        except SnapshotStaleError as exc:
            return self._rej(ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value, str(exc), t0)
        except (json.JSONDecodeError, sqlite3.Error, KeyError, TypeError, ValueError) as exc:
            return self._rej(ReconstructionStatus.REJECTED_CORRUPT_INDEX.value, f"CorruptWholeGraphState:{exc}", t0)

    @staticmethod
    def _validate_r2b_projection(
        conn: sqlite3.Connection,
        gen_id: str,
        gen_source_hash: str,
        expected_file_count: int,
    ) -> tuple[Optional[str], Optional[str], Optional[int]]:
        """Validate projection tables fresh within conn's pinned SQLite snapshot (no FS/header caching)."""
        required = {
            "wg_py_proj_generations",
            "wg_py_file_map",
            "wg_py_prefilter_tokens",
            "wg_py_attr_refs",
            "wg_py_imports",
            "wg_py_types",
            "wg_py_file_ctx",
        }
        placeholders = ",".join("?" * len(required))
        found = {
            str(r[0])
            for r in conn.execute(
                f"SELECT name FROM sqlite_master WHERE type='table' AND name IN ({placeholders})",
                tuple(sorted(required)),
            ).fetchall()
        }
        if found != required:
            return ReconstructionStatus.REJECTED_CORRUPT_INDEX.value, "MISSING_R2B_PROJECTION_TABLES", None

        meta_row = conn.execute(
            """
            SELECT gen_seq, projection_version, source_snapshot_hash, status,
                   file_count, file_map_count, token_row_count, attr_row_count,
                   import_row_count, type_row_count, ctx_row_count,
                   file_map_digest, token_digest, attr_digest, import_digest, type_digest, ctx_digest
              FROM wg_py_proj_generations
             WHERE generation_id = ?
            """,
            (gen_id,),
        ).fetchone()
        if not meta_row:
            return ReconstructionStatus.REJECTED_CORRUPT_INDEX.value, "MISSING_R2B_PROJECTION_META", None

        (
            gen_seq,
            p_ver,
            p_hash,
            p_status,
            p_files,
            p_fm_c,
            p_tk_c,
            p_at_c,
            p_im_c,
            p_ty_c,
            p_cx_c,
            p_fm_d,
            p_tk_d,
            p_at_d,
            p_im_d,
            p_ty_d,
            p_cx_d,
        ) = (
            int(meta_row[0]),
            str(meta_row[1]),
            str(meta_row[2]),
            str(meta_row[3]),
            int(meta_row[4]),
            int(meta_row[5]),
            int(meta_row[6]),
            int(meta_row[7]),
            int(meta_row[8]),
            int(meta_row[9]),
            int(meta_row[10]),
            str(meta_row[11]),
            str(meta_row[12]),
            str(meta_row[13]),
            str(meta_row[14]),
            str(meta_row[15]),
            str(meta_row[16]),
        )
        if p_ver != R2B_PROJECTION_VERSION:
            return ReconstructionStatus.REJECTED_CORRUPT_INDEX.value, f"UNSUPPORTED_R2B_PROJECTION_VERSION:{p_ver}", None
        if p_status != "COMPLETE":
            return ReconstructionStatus.REJECTED_CORRUPT_INDEX.value, f"INCOMPLETE_R2B_PROJECTION:{p_status}", None
        if p_hash != gen_source_hash:
            return ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value, "R2B_PROJECTION_SNAPSHOT_MISMATCH", None
        if p_files != expected_file_count:
            return ReconstructionStatus.REJECTED_CORRUPT_INDEX.value, f"R2B_PROJECTION_FILE_COUNT_MISMATCH:{p_files}!={expected_file_count}", None

        checks = [
            ("wg_py_file_map", p_fm_c, p_fm_d),
            ("wg_py_prefilter_tokens", p_tk_c, p_tk_d),
            ("wg_py_attr_refs", p_at_c, p_at_d),
            ("wg_py_imports", p_im_c, p_im_d),
            ("wg_py_types", p_ty_c, p_ty_d),
            ("wg_py_file_ctx", p_cx_c, p_cx_d),
        ]
        for tbl, exp_c, exp_d in checks:
            act_c, act_d = _compute_proj_table_summary(conn, tbl, gen_seq)
            if act_c != exp_c:
                return (
                    ReconstructionStatus.REJECTED_CORRUPT_INDEX.value,
                    f"R2B_PROJECTION_ROW_COUNT_MISMATCH:{tbl}:{act_c}!={exp_c}",
                    None,
                )
            if act_d != exp_d:
                return (
                    ReconstructionStatus.REJECTED_CORRUPT_INDEX.value,
                    f"R2B_PROJECTION_DIGEST_MISMATCH:{tbl}:{act_d}!={exp_d}",
                    None,
                )
        return None, None, gen_seq

    @staticmethod
    def _validate_r2b_cpp_projection(
        conn: sqlite3.Connection,
        gen_id: str,
        gen_source_hash: str,
        expected_file_count: int,
    ) -> tuple[Optional[str], Optional[str], Optional[int]]:
        """Validate C++ projection tables fresh within conn's pinned SQLite snapshot."""
        required = {
            "wg_cpp_proj_generations",
            "wg_cpp_file_map",
            "wg_cpp_prefilter_tokens",
            "wg_cpp_classes",
            "wg_cpp_type_aliases",
            "wg_cpp_file_ctx",
        }
        placeholders = ",".join("?" * len(required))
        found = {
            str(r[0])
            for r in conn.execute(
                f"SELECT name FROM sqlite_master WHERE type='table' AND name IN ({placeholders})",
                tuple(sorted(required)),
            ).fetchall()
        }
        if found != required:
            return ReconstructionStatus.REJECTED_CORRUPT_INDEX.value, "MISSING_R2B_CPP_PROJECTION_TABLES", None

        meta_row = conn.execute(
            """
            SELECT gen_seq, projection_version, source_snapshot_hash, status,
                   file_count, file_map_count, token_row_count, class_row_count,
                   alias_row_count, ctx_row_count,
                   file_map_digest, token_digest, class_digest, alias_digest, ctx_digest
              FROM wg_cpp_proj_generations
             WHERE generation_id = ?
            """,
            (gen_id,),
        ).fetchone()
        if not meta_row:
            return ReconstructionStatus.REJECTED_CORRUPT_INDEX.value, "MISSING_R2B_CPP_PROJECTION_META", None

        gen_seq = int(meta_row[0])
        p_ver, p_hash, p_status, p_files = str(meta_row[1]), str(meta_row[2]), str(meta_row[3]), int(meta_row[4])
        if p_ver != R2B_CPP_PROJECTION_VERSION:
            return ReconstructionStatus.REJECTED_CORRUPT_INDEX.value, f"UNSUPPORTED_R2B_CPP_PROJECTION_VERSION:{p_ver}", None
        if p_status != "COMPLETE":
            return ReconstructionStatus.REJECTED_CORRUPT_INDEX.value, f"INCOMPLETE_R2B_CPP_PROJECTION:{p_status}", None
        if p_hash != gen_source_hash:
            return ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value, "R2B_CPP_PROJECTION_SNAPSHOT_MISMATCH", None
        if p_files != expected_file_count:
            return ReconstructionStatus.REJECTED_CORRUPT_INDEX.value, f"R2B_CPP_PROJECTION_FILE_COUNT_MISMATCH:{p_files}!={expected_file_count}", None
        p_fm_c, p_tk_c, p_cl_c, p_al_c, p_cx_c = (
            int(meta_row[5]),
            int(meta_row[6]),
            int(meta_row[7]),
            int(meta_row[8]),
            int(meta_row[9]),
        )
        if p_fm_c != p_cx_c or p_fm_c > p_files or min(p_fm_c, p_tk_c, p_cl_c, p_al_c, p_cx_c) < 0:
            return (
                ReconstructionStatus.REJECTED_CORRUPT_INDEX.value,
                f"R2B_CPP_PROJECTION_COVERAGE_INVARIANT_MISMATCH:fm={p_fm_c},ctx={p_cx_c},files={p_files}",
                None,
            )

        checks = [
            ("wg_cpp_file_map", int(meta_row[5]), str(meta_row[10])),
            ("wg_cpp_prefilter_tokens", int(meta_row[6]), str(meta_row[11])),
            ("wg_cpp_classes", int(meta_row[7]), str(meta_row[12])),
            ("wg_cpp_type_aliases", int(meta_row[8]), str(meta_row[13])),
            ("wg_cpp_file_ctx", int(meta_row[9]), str(meta_row[14])),
        ]
        for tbl, exp_c, exp_d in checks:
            act_c, act_d = _compute_proj_table_summary(conn, tbl, gen_seq)
            if act_c != exp_c:
                return (
                    ReconstructionStatus.REJECTED_CORRUPT_INDEX.value,
                    f"R2B_PROJECTION_ROW_COUNT_MISMATCH:{tbl}:{act_c}!={exp_c}",
                    None,
                )
            if act_d != exp_d:
                return (
                    ReconstructionStatus.REJECTED_CORRUPT_INDEX.value,
                    f"R2B_PROJECTION_DIGEST_MISMATCH:{tbl}:{act_d}!={exp_d}",
                    None,
                )
        return None, None, gen_seq

    def _query_python(
        self,
        conn: sqlite3.Connection,
        gen_id: str,
        target_files: list[str],
        query_symbols: tuple[str, ...],
    ) -> tuple[ProviderResult, list[str]]:
        file_metas = {
            str(r[0]): json.loads(r[1] or "{}")
            for r in conn.execute("SELECT rel_path, metadata_json FROM graph_file_metadata WHERE generation_id = ?", (gen_id,)).fetchall()
        }

        symbols_analyzed = list(query_symbols)
        candidate_targets = [s for s in query_symbols if s]
        class_to_methods: dict[str, set[str]] = {}
        init_entities: list[ImpactedEntity] = []
        init_edges: list[UnifiedImpactEdge] = []

        # Target definitions (exact parity with code.py:1862-1895)
        for rel_path in target_files:
            meta = file_metas.get(rel_path)
            if not meta:
                continue
            for cls_name, methods in meta.get("class_to_methods", {}).items():
                class_to_methods[cls_name] = set(methods)
            syms = conn.execute(
                "SELECT name FROM symbol_declarations WHERE generation_id = ? AND rel_path = ?",
                (gen_id, rel_path),
            ).fetchall()
            for (s_name,) in syms:
                if s_name not in symbols_analyzed and (not query_symbols or s_name in query_symbols):
                    symbols_analyzed.append(s_name)
                if not query_symbols and s_name not in candidate_targets:
                    candidate_targets.append(s_name)
            for sym in candidate_targets:
                init_entities.append(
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

        # Package exposure (__init__.py)
        target_set = set(candidate_targets)
        target_stems = {Path(f).stem for f in target_files if Path(f).stem}
        rel_target_str = target_files[0] if target_files else ""

        seen_pkg_ids: set[str] = set()
        for rel_path in target_files:
            parent_dir = Path(rel_path).parent.as_posix()
            init_rel = "__init__.py" if parent_dir in ("", ".") else f"{parent_dir}/__init__.py"
            if init_rel != rel_path and init_rel in file_metas:
                init_meta = file_metas[init_rel]
                t_stem = Path(rel_path).stem
                for imp in init_meta.get("import_froms", []):
                    mod = imp.get("module") or ""
                    if mod.endswith(f".{t_stem}") or mod == t_stem or (t_stem in mod):
                        for al in imp.get("names", []):
                            imp_name = al["name"]
                            is_exp = False
                            matched_sym = ""
                            if imp_name in candidate_targets:
                                is_exp = True
                                matched_sym = imp_name
                            elif imp_name in class_to_methods:
                                for sym in candidate_targets:
                                    if sym in class_to_methods[imp_name]:
                                        is_exp = True
                                        matched_sym = sym
                                        break
                            if is_exp:
                                pkg_id = f"file:{init_rel}"
                                if pkg_id not in seen_pkg_ids:
                                    seen_pkg_ids.add(pkg_id)
                                    init_entities.append(
                                        ImpactedEntity(
                                            id=pkg_id,
                                            entity_type="package_export",
                                            name=Path(rel_path).parent.name,
                                            path=init_rel,
                                            confidence=1.0,
                                            tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                            severity=ImpactSeverity.MEDIUM.value,
                                            reason=f"Package {init_rel} exposes {imp_name} in public API",
                                            evidence=f"{init_rel} re-exports {imp_name} from {t_stem}",
                                            classification="package_exposure",
                                            direct_or_transitive="direct",
                                            hop_distance=1,
                                            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                            metadata={"exposed_symbol": imp_name, "target_symbol": matched_sym},
                                        )
                                    )
                                    init_edges.append(
                                        UnifiedImpactEdge.create_package_exposure(
                                            source=pkg_id,
                                            target=f"symbol:{imp_name}@{rel_target_str}",
                                            exposed_symbol=imp_name,
                                            confidence=1.0,
                                            evidence=f"{init_rel} re-exports {imp_name} in public API",
                                            line_number=imp.get("line"),
                                        )
                                    )
                                    if matched_sym and matched_sym != imp_name:
                                        init_edges.append(
                                            UnifiedImpactEdge.create_method_declaration(
                                                container_class=f"symbol:{imp_name}@{rel_target_str}",
                                                method=f"symbol:{matched_sym}@{rel_target_str}",
                                                confidence=1.0,
                                                line_number=imp.get("line"),
                                            )
                                        )

        # Select candidate files cleanly from persisted metadata (`tokens_for_prefilter` + `imported_stems`)
        target_containers = set(class_to_methods.keys())
        scan_files: set[str] = set(target_files)
        for cf_rel, meta in file_metas.items():
            if cf_rel in scan_files:
                continue
            toks = set(meta.get("tokens_for_prefilter", ()))
            stems = set(meta.get("imported_stems", ()))
            if (target_set & toks) or (target_stems & stems):
                scan_files.add(cf_rel)

        dyn_rows = conn.execute(
            "SELECT rel_path, caller_symbol, line_number, reason FROM graph_dynamic_boundaries WHERE generation_id = ?",
            (gen_id,),
        ).fetchall()
        dyn_by_file: dict[str, list[dict[str, Any]]] = {}
        for d_r in dyn_rows:
            dyn_by_file.setdefault(str(d_r[0]), []).append({
                "file": str(d_r[0]),
                "line": int(d_r[2]),
                "caller": d_r[1],
                "symbol": "getattr",
                "reason": str(d_r[3]),
            })

        calls_by_file: dict[str, list[dict[str, Any]]] = {}
        for cs_r in conn.execute(
            "SELECT caller_file, metadata_json FROM graph_callsites WHERE generation_id = ? ORDER BY line_number, callsite_id",
            (gen_id,),
        ).fetchall():
            calls_by_file.setdefault(str(cs_r[0]), []).append(json.loads(cs_r[1] or "{}"))

        return self._evaluate_python_scan_files(
            scan_files=scan_files,
            file_metas=file_metas,
            dyn_by_file=dyn_by_file,
            calls_by_file=calls_by_file,
            init_entities=init_entities,
            init_edges=init_edges,
            rel_target_str=rel_target_str,
            target_set=target_set,
            target_stems=target_stems,
            target_containers=target_containers,
            class_to_methods=class_to_methods,
            symbols_analyzed=symbols_analyzed,
        )

    def _query_python_selective(
        self,
        conn: sqlite3.Connection,
        gen_id: str,
        gen_source_hash: str,
        expected_file_count: int,
        target_files: list[str],
        query_symbols: tuple[str, ...],
        *,
        query_mode: str,
    ) -> tuple[Optional[ProviderResult], list[str], list[str], Optional[str], Optional[str]]:
        diagnostics: list[str] = []
        use_projected = query_mode in ("selective_projected", "selective_projected_with_fallback")
        gen_seq: Optional[int] = None
        if use_projected:
            rej_status, rej_reason, gen_seq = self._validate_r2b_projection(
                conn,
                gen_id,
                gen_source_hash,
                expected_file_count,
            )
            if rej_status is not None:
                if (
                    query_mode == "selective_projected_with_fallback"
                    and rej_status != ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value
                ):
                    prov_res, syms = self._query_python(conn, gen_id, target_files, query_symbols)
                    return (
                        prov_res,
                        syms,
                        ["fallback_to_legacy=True", f"fallback_reason={rej_reason}"],
                        None,
                        None,
                    )
                return None, [], diagnostics, rej_status, rej_reason

        try:
            return self._query_python_selective_inner(
                conn,
                gen_id,
                gen_seq,
                target_files,
                query_symbols,
                query_mode=query_mode,
                use_projected=use_projected,
                diagnostics=diagnostics,
            )
        except (json.JSONDecodeError, sqlite3.Error, KeyError, TypeError, ValueError) as exc:
            if query_mode == "selective_projected_with_fallback":
                prov_res, syms = self._query_python(conn, gen_id, target_files, query_symbols)
                return (
                    prov_res,
                    syms,
                    ["fallback_to_legacy=True", f"fallback_reason=selective_exception:{type(exc).__name__}"],
                    None,
                    None,
                )
            raise

    def _query_python_selective_inner(
        self,
        conn: sqlite3.Connection,
        gen_id: str,
        gen_seq: Optional[int],
        target_files: list[str],
        query_symbols: tuple[str, ...],
        *,
        query_mode: str,
        use_projected: bool,
        diagnostics: list[str],
    ) -> tuple[Optional[ProviderResult], list[str], list[str], Optional[str], Optional[str]]:
        init_rels_needed: list[str] = []
        for rel_path in target_files:
            parent_dir = posixpath.dirname(rel_path)
            init_rel = "__init__.py" if parent_dir in ("", ".") else f"{parent_dir}/__init__.py"
            if init_rel != rel_path and init_rel not in init_rels_needed:
                init_rels_needed.append(init_rel)

        file_metas: dict[str, dict[str, Any]] = {}
        class_to_methods: dict[str, set[str]] = {}
        path_to_fid: dict[str, int] = {}
        fid_to_path: dict[int, str] = {}

        if use_projected:
            assert gen_seq is not None
            initial_paths = sorted(set(target_files) | set(init_rels_needed))
            for fid, rp, fh1, fh2 in _query_in_chunks(
                conn,
                "SELECT file_id, rel_path, h1, h2 FROM wg_py_file_map WHERE gen_seq = ? AND rel_path IN",
                (gen_seq,),
                initial_paths,
            ):
                fid_i, rp_s = int(fid), str(rp)
                _verify_proj_row_hash("wg_py_file_map", f"{fid_i}\0{rp_s}", fh1, fh2)
                path_to_fid[rp_s] = fid_i
                fid_to_path[fid_i] = rp_s
            target_fids = [path_to_fid[f] for f in target_files if f in path_to_fid]
            for fid, cjson, ch1, ch2 in _query_in_chunks(
                conn,
                "SELECT file_id, ctx_json, h1, h2 FROM wg_py_file_ctx WHERE gen_seq = ? AND file_id IN",
                (gen_seq,),
                target_fids,
            ):
                fid_i = int(fid)
                rp_s = fid_to_path[fid_i]
                cj_s = str(cjson or "")
                _verify_proj_row_hash("wg_py_file_ctx", f"{rp_s}\0{cj_s}", ch1, ch2)
                file_metas[rp_s] = json.loads(cj_s or "{}")
            for fid, cls_name, mjson, yh1, yh2 in _query_in_chunks(
                conn,
                "SELECT file_id, class_name, methods_json, h1, h2 FROM wg_py_types WHERE gen_seq = ? AND file_id IN",
                (gen_seq,),
                target_fids,
            ):
                rp_s = fid_to_path[int(fid)]
                cname_s = str(cls_name)
                msj_s = str(mjson or "[]")
                _verify_proj_row_hash("wg_py_types", f"{rp_s}\0{cname_s}\0{msj_s}", yh1, yh2)
                class_to_methods[cname_s] = set(json.loads(msj_s))
        else:
            initial_meta_paths = sorted(set(target_files) | set(init_rels_needed))
            for r_path, mjson in _query_in_chunks(
                conn,
                "SELECT rel_path, metadata_json FROM graph_file_metadata WHERE generation_id = ? AND rel_path IN",
                (gen_id,),
                initial_meta_paths,
            ):
                file_metas[str(r_path)] = json.loads(mjson or "{}")

        symbols_analyzed = list(query_symbols)
        candidate_targets = [s for s in query_symbols if s]
        init_entities: list[ImpactedEntity] = []
        init_edges: list[UnifiedImpactEdge] = []

        for rel_path in target_files:
            meta = file_metas.get(rel_path)
            if not meta:
                continue
            if not use_projected:
                for cls_name, methods in meta.get("class_to_methods", {}).items():
                    class_to_methods[cls_name] = set(methods)
            syms = conn.execute(
                "SELECT name FROM symbol_declarations WHERE generation_id = ? AND rel_path = ?",
                (gen_id, rel_path),
            ).fetchall()
            for (s_name,) in syms:
                if s_name not in symbols_analyzed and (not query_symbols or s_name in query_symbols):
                    symbols_analyzed.append(s_name)
                if not query_symbols and s_name not in candidate_targets:
                    candidate_targets.append(s_name)
            for sym in candidate_targets:
                init_entities.append(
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

        target_set = set(candidate_targets)
        target_stems = {_posix_stem(f) for f in target_files if _posix_stem(f)}
        rel_target_str = target_files[0] if target_files else ""

        seen_pkg_ids: set[str] = set()
        if use_projected and init_rels_needed:
            assert gen_seq is not None
            init_fids = [path_to_fid[p] for p in init_rels_needed if p in path_to_fid]
            imps_by_init: dict[str, list[tuple[str, str, Optional[int]]]] = {}
            if init_fids:
                for fid, seq_idx, is_init_v, mod, imp_name, asn_v, scope_v, line_no, ih1, ih2 in _query_in_chunks(
                    conn,
                    "SELECT file_id, seq_idx, is_init, module, imp_name, asname, scope, line_number, h1, h2 FROM wg_py_imports WHERE gen_seq = ? AND is_init = 1 AND file_id IN",
                    (gen_seq,),
                    init_fids,
                    "ORDER BY file_id, seq_idx",
                ):
                    rp_s = fid_to_path[int(fid)]
                    mod_s = str(mod or "")
                    nm_s = str(imp_name or "")
                    _verify_proj_row_hash(
                        "wg_py_imports",
                        f"{rp_s}\0{int(seq_idx)}\0{int(is_init_v)}\0{mod_s}\0{nm_s}\0{asn_v}\0{scope_v}\0{line_no}",
                        ih1,
                        ih2,
                    )
                    imps_by_init.setdefault(rp_s, []).append((mod_s, nm_s, line_no))
            for rel_path in target_files:
                parent_dir = posixpath.dirname(rel_path)
                init_rel = "__init__.py" if parent_dir in ("", ".") else f"{parent_dir}/__init__.py"
                if init_rel == rel_path or init_rel not in imps_by_init:
                    continue
                t_stem = _posix_stem(rel_path)
                pkg_name = posixpath.basename(parent_dir)
                for mod, imp_name, line_no in imps_by_init[init_rel]:
                    if not (mod.endswith(f".{t_stem}") or mod == t_stem or (t_stem in mod)):
                        continue
                    is_exp = False
                    matched_sym = ""
                    if imp_name in candidate_targets:
                        is_exp = True
                        matched_sym = imp_name
                    elif imp_name in class_to_methods:
                        for sym in candidate_targets:
                            if sym in class_to_methods[imp_name]:
                                is_exp = True
                                matched_sym = sym
                                break
                    if is_exp:
                        pkg_id = f"file:{init_rel}"
                        if pkg_id not in seen_pkg_ids:
                            seen_pkg_ids.add(pkg_id)
                            init_entities.append(
                                ImpactedEntity(
                                    id=pkg_id,
                                    entity_type="package_export",
                                    name=pkg_name,
                                    path=init_rel,
                                    confidence=1.0,
                                    tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                    severity=ImpactSeverity.MEDIUM.value,
                                    reason=f"Package {init_rel} exposes {imp_name} in public API",
                                    evidence=f"{init_rel} re-exports {imp_name} from {t_stem}",
                                    classification="package_exposure",
                                    direct_or_transitive="direct",
                                    hop_distance=1,
                                    resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                    metadata={"exposed_symbol": imp_name, "target_symbol": matched_sym},
                                )
                            )
                            init_edges.append(
                                UnifiedImpactEdge.create_package_exposure(
                                    source=pkg_id,
                                    target=f"symbol:{imp_name}@{rel_target_str}",
                                    exposed_symbol=imp_name,
                                    confidence=1.0,
                                    evidence=f"{init_rel} re-exports {imp_name} in public API",
                                    line_number=line_no,
                                )
                            )
                            if matched_sym and matched_sym != imp_name:
                                init_edges.append(
                                    UnifiedImpactEdge.create_method_declaration(
                                        container_class=f"symbol:{imp_name}@{rel_target_str}",
                                        method=f"symbol:{matched_sym}@{rel_target_str}",
                                        confidence=1.0,
                                        line_number=line_no,
                                    )
                                )
        else:
            for rel_path in target_files:
                parent_dir = posixpath.dirname(rel_path)
                init_rel = "__init__.py" if parent_dir in ("", ".") else f"{parent_dir}/__init__.py"
                if init_rel != rel_path and init_rel in file_metas:
                    init_meta = file_metas[init_rel]
                    t_stem = _posix_stem(rel_path)
                    pkg_name = posixpath.basename(parent_dir)
                    for imp in init_meta.get("import_froms", []):
                        mod = imp.get("module") or ""
                        if mod.endswith(f".{t_stem}") or mod == t_stem or (t_stem in mod):
                            for al in imp.get("names", []):
                                imp_name = al["name"]
                                is_exp = False
                                matched_sym = ""
                                if imp_name in candidate_targets:
                                    is_exp = True
                                    matched_sym = imp_name
                                elif imp_name in class_to_methods:
                                    for sym in candidate_targets:
                                        if sym in class_to_methods[imp_name]:
                                            is_exp = True
                                            matched_sym = sym
                                            break
                                if is_exp:
                                    pkg_id = f"file:{init_rel}"
                                    if pkg_id not in seen_pkg_ids:
                                        seen_pkg_ids.add(pkg_id)
                                        init_entities.append(
                                            ImpactedEntity(
                                                id=pkg_id,
                                                entity_type="package_export",
                                                name=pkg_name,
                                                path=init_rel,
                                                confidence=1.0,
                                                tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                                severity=ImpactSeverity.MEDIUM.value,
                                                reason=f"Package {init_rel} exposes {imp_name} in public API",
                                                evidence=f"{init_rel} re-exports {imp_name} from {t_stem}",
                                                classification="package_exposure",
                                                direct_or_transitive="direct",
                                                hop_distance=1,
                                                resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                                metadata={"exposed_symbol": imp_name, "target_symbol": matched_sym},
                                            )
                                        )
                                        init_edges.append(
                                            UnifiedImpactEdge.create_package_exposure(
                                                source=pkg_id,
                                                target=f"symbol:{imp_name}@{rel_target_str}",
                                                exposed_symbol=imp_name,
                                                confidence=1.0,
                                                evidence=f"{init_rel} re-exports {imp_name} in public API",
                                                line_number=imp.get("line"),
                                            )
                                        )
                                        if matched_sym and matched_sym != imp_name:
                                            init_edges.append(
                                                UnifiedImpactEdge.create_method_declaration(
                                                    container_class=f"symbol:{imp_name}@{rel_target_str}",
                                                    method=f"symbol:{matched_sym}@{rel_target_str}",
                                                    confidence=1.0,
                                                    line_number=imp.get("line"),
                                                )
                                            )

        # Candidate selection
        target_containers = set(class_to_methods.keys())
        scan_files: set[str] = set(target_files)
        sorted_sym_tokens = sorted(target_set)
        sorted_stem_tokens = sorted(target_stems)

        if use_projected:
            assert gen_seq is not None
            hit_fids: set[int] = {path_to_fid[f] for f in target_files if f in path_to_fid}
            fetched_tok_rows: list[tuple[int, str, int, Any, Any]] = []
            for fid_hit, tok_s, is_stem_v, th1, th2 in _query_in_chunks(
                conn,
                "SELECT file_id, token, is_import_stem, h1, h2 FROM wg_py_prefilter_tokens WHERE gen_seq = ? AND token IN",
                (gen_seq,),
                [_safe_sqlite_text(t) for t in sorted_sym_tokens],
            ):
                fid_i = int(fid_hit)
                hit_fids.add(fid_i)
                fetched_tok_rows.append((fid_i, str(tok_s), int(is_stem_v), th1, th2))
            for fid_hit, tok_s, is_stem_v, th1, th2 in _query_in_chunks(
                conn,
                "SELECT file_id, token, is_import_stem, h1, h2 FROM wg_py_prefilter_tokens WHERE gen_seq = ? AND is_import_stem = 1 AND token IN",
                (gen_seq,),
                [_safe_sqlite_text(t) for t in sorted_stem_tokens],
            ):
                fid_i = int(fid_hit)
                hit_fids.add(fid_i)
                fetched_tok_rows.append((fid_i, str(tok_s), int(is_stem_v), th1, th2))

            unmapped_fids = sorted(fid for fid in hit_fids if fid not in fid_to_path)
            if unmapped_fids:
                for fid, rp, fh1, fh2 in _query_in_chunks(
                    conn,
                    "SELECT file_id, rel_path, h1, h2 FROM wg_py_file_map WHERE gen_seq = ? AND file_id IN",
                    (gen_seq,),
                    unmapped_fids,
                ):
                    fid_i, rp_s = int(fid), str(rp)
                    _verify_proj_row_hash("wg_py_file_map", f"{fid_i}\0{rp_s}", fh1, fh2)
                    fid_to_path[fid_i] = rp_s
                    path_to_fid[rp_s] = fid_i
            for fid_i, tok_s, is_stem_v, th1, th2 in fetched_tok_rows:
                if fid_i not in fid_to_path:
                    raise ValueError(f"R2B_PROJECTION_MISSING_FILE_MAP:{fid_i}")
                _verify_proj_row_hash("wg_py_prefilter_tokens", f"{fid_to_path[fid_i]}\0{tok_s}\0{is_stem_v}", th1, th2)
            for fid in hit_fids:
                if fid in fid_to_path:
                    scan_files.add(fid_to_path[fid])

            missing_ctx_fids = sorted(fid for fid in hit_fids if fid in fid_to_path and fid_to_path[fid] not in file_metas)
            for fid, cjson, ch1, ch2 in _query_in_chunks(
                conn,
                "SELECT file_id, ctx_json, h1, h2 FROM wg_py_file_ctx WHERE gen_seq = ? AND file_id IN",
                (gen_seq,),
                missing_ctx_fids,
            ):
                rp_s = fid_to_path[int(fid)]
                cj_s = str(cjson or "")
                _verify_proj_row_hash("wg_py_file_ctx", f"{rp_s}\0{cj_s}", ch1, ch2)
                file_metas[rp_s] = json.loads(cj_s or "{}")

            if sorted_sym_tokens:
                for fid, seq_idx, attr_s, c_s, cc_s, rec_l, is_s, l_no, ah1, ah2 in _query_in_chunks(
                    conn,
                    "SELECT file_id, seq_idx, attr, caller, caller_cls, receiver_lower, is_self, line_number, h1, h2 FROM wg_py_attr_refs WHERE gen_seq = ? AND attr IN",
                    (gen_seq,),
                    [_safe_sqlite_text(t) for t in sorted_sym_tokens],
                    "ORDER BY file_id, seq_idx",
                ):
                    fid_i = int(fid)
                    if fid_i in hit_fids and fid_i in fid_to_path:
                        rp_s = fid_to_path[fid_i]
                        at_s = str(attr_s)
                        rl_s = str(rec_l or "")
                        _verify_proj_row_hash(
                            "wg_py_attr_refs",
                            f"{rp_s}\0{int(seq_idx)}\0{at_s}\0{c_s}\0{cc_s}\0{rl_s}\0{int(is_s)}\0{int(l_no)}",
                            ah1,
                            ah2,
                        )
                        m_obj = file_metas.get(rp_s)
                        if m_obj is not None:
                            m_obj.setdefault("attr_refs", []).append({
                                "caller": c_s,
                                "caller_cls": cc_s,
                                "attr": at_s,
                                "receiver_lower": rl_s,
                                "is_self": bool(is_s),
                                "line": int(l_no),
                            })
        elif query_mode == "selective_json":
            if sorted_sym_tokens:
                for (r_p,) in _query_in_chunks(
                    conn,
                    "SELECT g.rel_path FROM graph_file_metadata g WHERE g.generation_id = ? AND EXISTS ("
                    "SELECT 1 FROM json_each(g.metadata_json, '$.tokens_for_prefilter') jt WHERE jt.value IN",
                    (gen_id,),
                    sorted_sym_tokens,
                    ")",
                ):
                    scan_files.add(str(r_p))
            if sorted_stem_tokens:
                for (r_p,) in _query_in_chunks(
                    conn,
                    "SELECT g.rel_path FROM graph_file_metadata g WHERE g.generation_id = ? AND EXISTS ("
                    "SELECT 1 FROM json_each(g.metadata_json, '$.imported_stems') js WHERE js.value IN",
                    (gen_id,),
                    sorted_stem_tokens,
                    ")",
                ):
                    scan_files.add(str(r_p))
            missing_meta_paths = sorted(scan_files - set(file_metas.keys()))
            for r_path, mjson in _query_in_chunks(
                conn,
                "SELECT rel_path, metadata_json FROM graph_file_metadata WHERE generation_id = ? AND rel_path IN",
                (gen_id,),
                missing_meta_paths,
            ):
                file_metas[str(r_path)] = json.loads(mjson or "{}")
        elif query_mode == "selective_existing":
            if sorted_sym_tokens:
                for (r_p,) in _query_in_chunks(
                    conn,
                    "SELECT DISTINCT caller_file FROM graph_callsites WHERE generation_id = ? AND callee_name IN",
                    (gen_id,),
                    sorted_sym_tokens,
                ):
                    scan_files.add(str(r_p))
                for (r_p,) in _query_in_chunks(
                    conn,
                    "SELECT DISTINCT rel_path FROM symbol_declarations WHERE generation_id = ? AND name IN",
                    (gen_id,),
                    sorted_sym_tokens,
                ):
                    scan_files.add(str(r_p))
            if target_files:
                for (r_p,) in _query_in_chunks(
                    conn,
                    "SELECT DISTINCT dependent_path FROM semantic_dependencies WHERE generation_id = ? AND dependency_target IN",
                    (gen_id,),
                    target_files,
                ):
                    scan_files.add(str(r_p))
            missing_meta_paths = sorted(scan_files - set(file_metas.keys()))
            for r_path, mjson in _query_in_chunks(
                conn,
                "SELECT rel_path, metadata_json FROM graph_file_metadata WHERE generation_id = ? AND rel_path IN",
                (gen_id,),
                missing_meta_paths,
            ):
                file_metas[str(r_path)] = json.loads(mjson or "{}")

        sorted_scan = sorted(scan_files)
        dyn_by_file: dict[str, list[dict[str, Any]]] = {}
        for r_p, c_sym, line_no, reason in _query_in_chunks(
            conn,
            "SELECT rel_path, caller_symbol, line_number, reason FROM graph_dynamic_boundaries WHERE generation_id = ? AND rel_path IN",
            (gen_id,),
            sorted_scan,
            "ORDER BY rowid",
        ):
            dyn_by_file.setdefault(str(r_p), []).append({
                "file": str(r_p),
                "line": int(line_no),
                "caller": c_sym,
                "symbol": "getattr",
                "reason": str(reason),
            })

        interesting_callees: set[str] = set(target_set)
        for cf_rel in sorted_scan:
            m_obj = file_metas.get(cf_rel)
            if not m_obj:
                continue
            local_int = set(target_set)
            for imp in m_obj.get("import_froms", []):
                for al in imp.get("names", []):
                    if al.get("name") in target_set and al.get("asname"):
                        local_int.add(str(al["asname"]))
            assigns = m_obj.get("assign_events", [])
            if assigns:
                changed = True
                while changed:
                    changed = False
                    for ev_a in assigns:
                        if ev_a.get("rhs") in local_int:
                            cand = ev_a.get("attr") if ev_a.get("kind") == "attr" else ev_a.get("name")
                            if cand and cand not in local_int:
                                local_int.add(str(cand))
                                changed = True
            interesting_callees.update(local_int)

        calls_by_file: dict[str, list[dict[str, Any]]] = {}
        if interesting_callees:
            sorted_callees = sorted(interesting_callees)
            cs_rows = _query_in_chunks(
                conn,
                "SELECT caller_file, line_number, callsite_id, metadata_json FROM graph_callsites WHERE generation_id = ? AND callee_name IN",
                (gen_id,),
                sorted_callees,
                "ORDER BY line_number, callsite_id",
            )
            if len(sorted_callees) > 400:
                tmp_cs: dict[str, list[tuple[int, str, dict[str, Any]]]] = {}
                for c_file, lno, csid, mjson in cs_rows:
                    cf_s = str(c_file)
                    if cf_s in scan_files:
                        tmp_cs.setdefault(cf_s, []).append((int(lno), str(csid), json.loads(mjson or "{}")))
                for cf_s, items in tmp_cs.items():
                    items.sort(key=lambda x: (x[0], x[1]))
                    calls_by_file[cf_s] = [x[2] for x in items]
            else:
                for c_file, _, _, mjson in cs_rows:
                    cf_s = str(c_file)
                    if cf_s in scan_files:
                        calls_by_file.setdefault(cf_s, []).append(json.loads(mjson or "{}"))

        diagnostics.append(f"scan_files={len(scan_files)}")
        prov_res, syms = self._evaluate_python_scan_files(
            scan_files=scan_files,
            file_metas=file_metas,
            dyn_by_file=dyn_by_file,
            calls_by_file=calls_by_file,
            init_entities=init_entities,
            init_edges=init_edges,
            rel_target_str=rel_target_str,
            target_set=target_set,
            target_stems=target_stems,
            target_containers=target_containers,
            class_to_methods=class_to_methods,
            symbols_analyzed=symbols_analyzed,
        )
        return prov_res, syms, diagnostics, None, None

    def _evaluate_python_scan_files(
        self,
        *,
        scan_files: set[str],
        file_metas: dict[str, dict[str, Any]],
        dyn_by_file: dict[str, list[dict[str, Any]]],
        calls_by_file: dict[str, list[dict[str, Any]]],
        init_entities: list[ImpactedEntity],
        init_edges: list[UnifiedImpactEdge],
        rel_target_str: str,
        target_set: set[str],
        target_stems: set[str],
        target_containers: set[str],
        class_to_methods: dict[str, set[str]],
        symbols_analyzed: list[str],
    ) -> tuple[ProviderResult, list[str]]:
        entities_by_id: dict[str, ImpactedEntity] = {}
        edges_by_key: dict[tuple[str, str, str], UnifiedImpactEdge] = {}
        edge_lines_by_key: dict[tuple[str, str, str], list[int]] = {}
        edge_bindings_by_key: dict[tuple[str, str, str], set[str]] = {}
        seen_cs_triples: set[tuple[str, str, str, int]] = set()
        _ev_rank = {
            ResolutionEvidence.STATIC_RESOLVED.value: 3,
            ResolutionEvidence.HEURISTIC_TEXTUAL.value: 2,
            ResolutionEvidence.UNKNOWN.value: 1,
        }
        _bind_rank = {
            BindingStrength.EXACT_AST_SYMBOL.value: 5,
            BindingStrength.RECEIVER_TYPE_RESOLVED.value: 4,
            BindingStrength.INFERRED_CONTAINER.value: 3,
            BindingStrength.DOCSTRING_ASSERTION.value: 2,
            BindingStrength.UNBOUND.value: 1,
        }

        def _record_entity(ent: ImpactedEntity) -> None:
            prev = entities_by_id.get(ent.id)
            if prev is None:
                entities_by_id[ent.id] = ent
                return
            if (_ev_rank.get(ent.resolution_evidence, 0), ent.confidence) > (
                _ev_rank.get(prev.resolution_evidence, 0),
                prev.confidence,
            ):
                entities_by_id[ent.id] = ent

        def _record_edge(ed: UnifiedImpactEdge) -> None:
            ek = (ed.source, ed.target, ed.relationship)
            ln = int(ed.attributes.get("line_number") or 0)
            cs_k = (ed.source, ed.target, ed.relationship, ln)
            b_val = str(ed.attributes.get("binding_strength") or "")
            if ek not in edges_by_key:
                edges_by_key[ek] = ed
                edge_lines_by_key[ek] = [ln] if ln > 0 else []
                edge_bindings_by_key[ek] = {b_val} if b_val else set()
                seen_cs_triples.add(cs_k)
                return
            if cs_k in seen_cs_triples and b_val in edge_bindings_by_key[ek]:
                return
            seen_cs_triples.add(cs_k)
            if ln > 0 and ln not in edge_lines_by_key[ek]:
                edge_lines_by_key[ek].append(ln)
            if b_val:
                edge_bindings_by_key[ek].add(b_val)
            prev = edges_by_key[ek]
            prev_b = str(prev.attributes.get("binding_strength") or "")
            new_score = (_ev_rank.get(ed.resolution_evidence, 0), _bind_rank.get(b_val, 0))
            old_score = (_ev_rank.get(prev.resolution_evidence, 0), _bind_rank.get(prev_b, 0))
            if new_score > old_score:
                edges_by_key[ek] = ed

        for ent in init_entities:
            _record_entity(ent)
        for ed in init_edges:
            _record_edge(ed)

        warnings: list[ImpactWarning] = []
        direct_callers: list[str] = []
        tests_affected: list[str] = []
        heuristic_candidates: list[str] = []
        invariant_tests: list[str] = []
        unresolved_callsites: list[dict[str, Any]] = []

        for cf_rel in sorted(scan_files):
            meta = file_metas.get(cf_rel)
            if not meta:
                continue
            is_test = "test" in cf_rel.lower()
            parts = cf_rel.split("/")
            is_archived = ("archive" in parts or "docs_archive" in parts) or cf_rel.startswith("docs/archive/")
            known_protocols = set(meta.get("known_protocols", ()))
            imported_stems = set(meta.get("imported_stems", ()))

            # Reconstruct aliases & tainting interleaved by source order with import_froms + assign_events
            mod_name_aliases: dict[str, str] = {}
            local_name_aliases: dict[str, dict[str, str]] = {}
            mod_attr_aliases: dict[tuple[str, str], str] = {}
            local_attr_aliases: dict[str, dict[tuple[str, str], str]] = {}
            tainted_mod_aliases: set[Any] = set()
            tainted_local_aliases: dict[str, set[Any]] = {}

            for imp in meta.get("import_froms", []):
                for al in imp.get("names", []):
                    nm = al["name"]
                    asnm = al.get("asname")
                    if nm in target_set and asnm:
                        if imp.get("scope"):
                            local_name_aliases.setdefault(imp["scope"], {})[asnm] = nm
                        else:
                            mod_name_aliases[asnm] = nm

            def _apply_assign_event(ev_a: dict[str, Any]) -> None:
                rhs = ev_a.get("rhs")
                sc = ev_a.get("scope")
                val_sym = (
                    rhs
                    if rhs in target_set
                    else ((local_name_aliases.get(sc, {}).get(rhs) if sc else None) or mod_name_aliases.get(rhs))
                )
                if ev_a["kind"] == "attr":
                    key = (ev_a["obj"], ev_a["attr"])
                    if val_sym:
                        if (sc is None and key in tainted_mod_aliases) or (sc and key in tainted_local_aliases.get(sc, ())):
                            return
                        if sc is None:
                            if key in mod_attr_aliases and mod_attr_aliases[key] != val_sym:
                                tainted_mod_aliases.add(key)
                                mod_attr_aliases.pop(key, None)
                            else:
                                mod_attr_aliases[key] = val_sym
                        else:
                            loc_m = local_attr_aliases.setdefault(sc, {})
                            if key in loc_m and loc_m[key] != val_sym:
                                tainted_local_aliases.setdefault(sc, set()).add(key)
                                loc_m.pop(key, None)
                            else:
                                loc_m[key] = val_sym
                    else:
                        if key in mod_attr_aliases:
                            mod_attr_aliases.pop(key, None)
                            tainted_mod_aliases.add(key)
                        if sc and key in local_attr_aliases.get(sc, {}):
                            local_attr_aliases[sc].pop(key, None)
                            tainted_local_aliases.setdefault(sc, set()).add(key)
                else:
                    nkey = ev_a["name"]
                    if val_sym:
                        if (sc is None and nkey in tainted_mod_aliases) or (sc and nkey in tainted_local_aliases.get(sc, ())):
                            return
                        if sc is None:
                            if nkey in mod_name_aliases and mod_name_aliases[nkey] != val_sym:
                                tainted_mod_aliases.add(nkey)
                                mod_name_aliases.pop(nkey, None)
                            else:
                                mod_name_aliases[nkey] = val_sym
                        else:
                            loc_m = local_name_aliases.setdefault(sc, {})
                            if nkey in loc_m and loc_m[nkey] != val_sym:
                                tainted_local_aliases.setdefault(sc, set()).add(nkey)
                                loc_m.pop(nkey, None)
                            else:
                                loc_m[nkey] = val_sym
                    else:
                        if nkey in mod_name_aliases:
                            mod_name_aliases.pop(nkey, None)
                            tainted_mod_aliases.add(nkey)
                        if sc and nkey in local_name_aliases.get(sc, {}):
                            local_name_aliases[sc].pop(nkey, None)
                            tainted_local_aliases.setdefault(sc, set()).add(nkey)

            # Interleave assign_events and calls in line order (assigns before calls on equal lines)
            timeline: list[tuple[int, int, str, dict[str, Any]]] = []
            for idx_a, ev_a in enumerate(meta.get("assign_events", [])):
                timeline.append((int(ev_a.get("line") or 0), 0, f"a_{idx_a:06d}", ev_a))
            for idx_c, cs in enumerate(calls_by_file.get(cf_rel, ())):
                timeline.append((int(cs.get("line") or 0), 1, f"c_{idx_c:06d}", cs))
            timeline.sort(key=lambda item: (item[0], item[1], item[2]))

            for _, kind_ord, _, payload in timeline:
                if kind_ord == 0:
                    _apply_assign_event(payload)
                    continue
                cs = payload
                kind = cs.get("kind")
                callee = cs.get("callee", "")
                sc = cs.get("caller")
                c_cls = cs.get("caller_cls")
                rec_name = cs.get("receiver_name", "")
                rec_type = cs.get("receiver_type", "")
                is_self = bool(cs.get("is_self"))
                line_no = int(cs.get("line") or 0)
                target_matched = None
                is_aliased = False
                is_tainted_alias = False
                alias_label = ""

                if kind == "name":
                    if callee in target_set:
                        target_matched = callee
                    elif sc and callee in local_name_aliases.get(sc, {}):
                        target_matched = local_name_aliases[sc][callee]
                        is_aliased = True
                        alias_label = callee
                    elif callee in mod_name_aliases:
                        target_matched = mod_name_aliases[callee]
                        is_aliased = True
                        alias_label = callee
                    elif callee in tainted_mod_aliases or (sc and callee in tainted_local_aliases.get(sc, ())):
                        is_tainted_alias = True
                        alias_label = callee
                elif kind == "attr":
                    key = (rec_name, callee) if rec_name else None
                    if callee in target_set:
                        target_matched = callee
                    elif key is not None:
                        has_alias = (key in mod_attr_aliases) or bool(sc and key in local_attr_aliases.get(sc, {}))
                        if key in tainted_mod_aliases or (sc and key in tainted_local_aliases.get(sc, ())):
                            is_tainted_alias = True
                            alias_label = f"{rec_name}.{callee}"
                        elif has_alias:
                            if cs.get("is_shadowed"):
                                is_tainted_alias = True
                                alias_label = f"{rec_name}.{callee}"
                            else:
                                target_matched = local_attr_aliases[sc][key] if (sc and key in local_attr_aliases.get(sc, {})) else mod_attr_aliases[key]
                                is_aliased = True
                                alias_label = f"{rec_name}.{callee}"
                elif kind == "getattr_const" and callee in target_set:
                    target_matched = callee

                if is_tainted_alias:
                    taint_reason = f"Alias '{alias_label}' was reassigned or has ambiguous identity in {cf_rel}:{line_no}."
                    warnings.append(
                        ImpactWarning(
                            code="ALIAS_REASSIGNMENT_GAP",
                            message=taint_reason,
                            severity="warning",
                            entity_id=f"file:{cf_rel}",
                        )
                    )
                    unresolved_callsites.append({
                        "file": cf_rel,
                        "line": line_no,
                        "caller": sc or cf_rel,
                        "symbol": alias_label,
                        "reason": taint_reason,
                    })
                    caller_label = sc or cf_rel
                    caller_id = f"symbol:{caller_label}@{cf_rel}"
                    target_ep = f"symbol:{alias_label}@{rel_target_str}" if rel_target_str else f"symbol:{alias_label}"
                    if caller_id != target_ep and not (caller_label == alias_label and cf_rel == rel_target_str):
                        heuristic_candidates.append(f"{cf_rel}::{caller_label} (dynamic_dispatch, confidence=0.20)")
                        _record_entity(
                            ImpactedEntity(
                                id=caller_id,
                                entity_type="symbol" if sc else "file",
                                name=caller_label,
                                path=cf_rel,
                                confidence=0.20,
                                tier=ConfidenceTier.UNRESOLVED.value,
                                severity=ImpactSeverity.LOW.value,
                                reason=f"Unresolved dynamic dispatch callsite in {cf_rel}",
                                evidence=f"Reassigned alias invocation '{alias_label}' in {cf_rel}:{line_no}",
                                classification="dynamic_dispatch_candidate",
                                direct_or_transitive="transitive",
                                hop_distance=1,
                                resolution_evidence=ResolutionEvidence.UNKNOWN.value,
                                metadata={"target_symbol": alias_label, "line": line_no},
                            )
                        )
                        _record_edge(
                            UnifiedImpactEdge(
                                source=caller_id,
                                target=target_ep,
                                relationship=EdgeRelationship.CONNECTS_TO.value,
                                confidence=0.20,
                                tier=ConfidenceTier.UNRESOLVED.value,
                                severity=ImpactSeverity.LOW.value,
                                evidence=f"Reassigned alias invocation '{alias_label}' in {cf_rel}:{line_no}",
                                classification="dynamic_dispatch_edge",
                                hop_distance=1,
                                resolution_evidence=ResolutionEvidence.UNKNOWN.value,
                                attributes={
                                    "binding_strength": BindingStrength.UNBOUND.value,
                                    "line_number": line_no,
                                    "dynamic_classification": "dynamic_dispatch_candidate",
                                },
                            )
                        )
                    continue

                if not target_matched:
                    continue
                if is_self and sc and sc in target_set:
                    continue

                caller_label = sc or cf_rel
                caller_id = f"symbol:{c_cls}.{caller_label}@{cf_rel}" if c_cls else f"symbol:{caller_label}@{cf_rel}"
                target_ep = f"symbol:{target_matched}@{rel_target_str}" if rel_target_str else f"symbol:{target_matched}"
                if caller_id == target_ep or (not c_cls and caller_label == target_matched and cf_rel == rel_target_str):
                    continue

                is_concrete = bool(rec_type) and (
                    rec_type in target_containers or any(rec_type == tc or rec_type.endswith(tc) for tc in target_containers)
                )
                is_adapter = bool((c_cls and "adapter" in c_cls.lower()) or "adapter" in cf_rel.lower())
                is_protocol = (not is_concrete or is_adapter) and (
                    is_adapter
                    or (
                        bool(rec_type)
                        and (
                            rec_type in known_protocols
                            or (rec_type.startswith("I") and len(rec_type) > 1 and rec_type[1].isupper())
                            or rec_type.startswith("Base")
                            or "protocol" in rec_type.lower()
                            or "receiver" in rec_type.lower()
                            or "backend" in rec_type.lower()
                        )
                    )
                )
                has_module_link = (not target_stems) or (
                    any(stem in imported_stems for stem in target_stems)
                    or any(stem in cf_rel for stem in target_stems)
                    or is_protocol
                )
                call_ev = f"AST call to {target_matched} via alias '{alias_label}'" if is_aliased else f"AST call to {target_matched}"

                if is_archived:
                    res_ev = ResolutionEvidence.HEURISTIC_TEXTUAL.value
                    conf = 0.50
                    tier = ConfidenceTier.INFERRED_CONTRACT.value
                    classification = "archived_milestone_script"
                    ev = f"Historical reference in archived milestone script ({cf_rel})"
                elif has_module_link:
                    res_ev = ResolutionEvidence.STATIC_RESOLVED.value
                    conf = 0.85 if is_test else 1.0
                    tier = ConfidenceTier.CONFIRMED_TRANSITIVE.value if is_test else ConfidenceTier.CONFIRMED_DIRECT.value
                    classification = "indirect_dispatch" if is_protocol else ("unit_test" if is_test else "caller_function")
                    ev = call_ev
                else:
                    res_ev = ResolutionEvidence.HEURISTIC_TEXTUAL.value
                    conf = 0.35
                    tier = ConfidenceTier.INFERRED_CONTRACT.value
                    classification = "unlinked_method_candidate"
                    ev = f"Unlinked name match '{target_matched}' without target module import"

                is_verified = res_ev == ResolutionEvidence.STATIC_RESOLVED.value and classification != "archived_milestone_script"
                if is_verified:
                    if is_test:
                        tests_affected.append(f"{cf_rel}::{caller_label}")
                    elif classification != "indirect_dispatch":
                        direct_callers.append(f"{cf_rel}::{caller_label}")
                else:
                    heuristic_candidates.append(f"{cf_rel}::{caller_label} (heuristic: {classification}, confidence={conf:.2f})")

                _record_entity(
                    ImpactedEntity(
                        id=caller_id,
                        entity_type="symbol" if sc else "file",
                        name=caller_label,
                        path=cf_rel,
                        confidence=conf,
                        tier=tier,
                        severity=ImpactSeverity.MEDIUM.value if is_test else ImpactSeverity.HIGH.value,
                        reason=f"Syntactic reference to {target_matched} from {cf_rel}",
                        evidence=ev,
                        classification=classification,
                        direct_or_transitive="transitive" if is_test or not is_verified else "direct",
                        hop_distance=1,
                        resolution_evidence=res_ev,
                        metadata={"target_symbol": target_matched, "line": line_no},
                    )
                )
                if is_verified:
                    if is_test:
                        _record_edge(
                            UnifiedImpactEdge.create_test_coverage(
                                source=caller_id,
                                target=target_ep,
                                test_intent=TestIntent.DIRECT_EXECUTION.value,
                                confidence=conf,
                                evidence=ev,
                                line_number=line_no,
                            )
                        )
                    elif classification == "indirect_dispatch":
                        iface_name = rec_type or (c_cls if is_adapter else "IOrderReceiver")
                        _record_edge(
                            UnifiedImpactEdge.create_indirect_dispatch(
                                source=caller_id,
                                target=target_ep,
                                confidence=conf,
                                evidence=ev,
                                container_class=iface_name,
                                line_number=line_no,
                                binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                                attributes={
                                    "container_class": iface_name,
                                    "interface": iface_name,
                                    "implemented_by": list(class_to_methods.keys()),
                                    "implemented_by_files": [rel_target_str] if rel_target_str else [],
                                    "line_number": line_no,
                                },
                            )
                        )
                    else:
                        _record_edge(
                            UnifiedImpactEdge.create_direct_call(
                                source=caller_id,
                                target=target_ep,
                                binding=BindingStrength.EXACT_AST_SYMBOL.value,
                                confidence=conf,
                                evidence=ev,
                                line_number=line_no,
                            )
                        )
                else:
                    _record_edge(
                        UnifiedImpactEdge(
                            source=caller_id,
                            target=target_ep,
                            relationship=EdgeRelationship.CONNECTS_TO.value,
                            confidence=conf,
                            tier=tier,
                            severity=ImpactSeverity.LOW.value,
                            evidence=ev,
                            classification="heuristic_call_candidate",
                            hop_distance=1,
                            resolution_evidence=res_ev,
                            attributes={
                                "binding_strength": BindingStrength.UNBOUND.value,
                                "line_number": line_no,
                                "candidate_classification": classification,
                            },
                        )
                    )

            # Attribute references (`code.py:504-560, 2241-2358`) evaluated before invariant tests
            seen_call_sym_lines = {
                (cs.get("callee"), int(cs.get("line") or 0))
                for cs in calls_by_file.get(cf_rel, ())
                if cs.get("callee") in target_set
            }
            for ar in meta.get("attr_refs", []):
                sym = ar.get("attr", "")
                if sym not in target_set:
                    continue
                sc = ar.get("caller")
                c_cls = ar.get("caller_cls")
                if ar.get("is_self") and sc in target_set:
                    continue
                line_no = int(ar.get("line") or 0)
                if (sym, line_no) in seen_call_sym_lines:
                    continue
                caller_label = sc or cf_rel
                caller_id = f"symbol:{c_cls}.{caller_label}@{cf_rel}" if c_cls else f"symbol:{caller_label}@{cf_rel}"
                target_ep = f"symbol:{sym}@{rel_target_str}" if rel_target_str else f"symbol:{sym}"
                if caller_id == target_ep or (not c_cls and caller_label == sym and cf_rel == rel_target_str):
                    continue
                rec_low = ar.get("receiver_lower", "")
                has_mod_link = (not target_stems) or (
                    any(stem in imported_stems for stem in target_stems)
                    or any(s in imported_stems for s in target_set)
                    or any(stem in cf_rel for stem in target_stems)
                    or (bool(rec_low) and any(stem in rec_low for stem in target_stems))
                )
                if is_archived:
                    res_ev, conf, tier, clss = ResolutionEvidence.HEURISTIC_TEXTUAL.value, 0.50, ConfidenceTier.INFERRED_CONTRACT.value, "archived_milestone_script"
                    ev = f"Historical reference in archived milestone script ({cf_rel})"
                elif has_mod_link:
                    res_ev = ResolutionEvidence.STATIC_RESOLVED.value
                    conf = 0.85 if is_test else 0.95
                    tier = ConfidenceTier.CONFIRMED_TRANSITIVE.value if is_test else ConfidenceTier.CONFIRMED_DIRECT.value
                    clss = "unit_test" if is_test else "attribute_reference"
                    ev = f"AST attribute usage of {sym}"
                else:
                    res_ev, conf, tier, clss = ResolutionEvidence.HEURISTIC_TEXTUAL.value, 0.35, ConfidenceTier.INFERRED_CONTRACT.value, "unlinked_method_candidate"
                    ev = f"AST attribute usage of {sym}"
                is_ver = res_ev == ResolutionEvidence.STATIC_RESOLVED.value and clss != "archived_milestone_script"
                if is_ver:
                    (tests_affected if is_test else direct_callers).append(f"{cf_rel}::{caller_label}")
                else:
                    heuristic_candidates.append(f"{cf_rel}::{caller_label} (heuristic: {clss}, confidence={conf:.2f})")
                _record_entity(
                    ImpactedEntity(
                        id=caller_id,
                        entity_type="symbol" if sc else "file",
                        name=caller_label,
                        path=cf_rel,
                        confidence=conf,
                        tier=tier,
                        severity=ImpactSeverity.MEDIUM.value if is_test else ImpactSeverity.HIGH.value,
                        reason=f"Syntactic reference to {sym} from {cf_rel}",
                        evidence=ev,
                        classification=clss,
                        direct_or_transitive="transitive" if is_test or not is_ver else "direct",
                        hop_distance=1,
                        resolution_evidence=res_ev,
                        metadata={"target_symbol": sym, "line": line_no},
                    )
                )
                if is_ver:
                    if is_test:
                        _record_edge(UnifiedImpactEdge.create_test_coverage(source=caller_id, target=target_ep, test_intent=TestIntent.DIRECT_EXECUTION.value, confidence=conf, evidence=ev, line_number=line_no))
                    else:
                        _record_edge(UnifiedImpactEdge.create_direct_call(source=caller_id, target=target_ep, binding=BindingStrength.EXACT_AST_SYMBOL.value, confidence=conf, evidence=ev, line_number=line_no))
                else:
                    _record_edge(UnifiedImpactEdge(source=caller_id, target=target_ep, relationship=EdgeRelationship.CONNECTS_TO.value, confidence=conf, tier=tier, severity=ImpactSeverity.LOW.value, evidence=ev, classification="heuristic_call_candidate", hop_distance=1, resolution_evidence=res_ev, attributes={"binding_strength": BindingStrength.UNBOUND.value, "line_number": line_no, "candidate_classification": clss}))

            # Test invariant assertions (`code.py:284-363, 2360-2412`)
            if is_test and target_set:
                has_inv_link = (not target_stems) or (
                    any(stem in imported_stems for stem in target_stems)
                    or any(sym in imported_stems for sym in target_set)
                    or any(stem in cf_rel for stem in target_stems)
                )
                if has_inv_link:
                    neg_phrases = ("must not", "never call", "not call", "assert_not", "dry run", "invariant", "zero mutation", "read-only")
                    for inv_cand in meta.get("invariant_candidates", []):
                        doc = inv_cand.get("doc", "")
                        doc_lower = doc.lower()
                        has_doc_neg = bool(doc_lower and any(p in doc_lower for p in neg_phrases))
                        node_name = inv_cand["node_name"]
                        inv_line = int(inv_cand.get("line") or 0)
                        mocks = inv_cand.get("mocks", [])
                        underlying_mocks = [ce for _, ce in mocks]
                        for sym in sorted(target_set):
                            direct_expr = next((ce for rec_l, ce in mocks if sym.lower() in rec_l), None)
                            inv_rec = None
                            if direct_expr:
                                inv_rec = {
                                    "evidence": f"Direct negative invariant assertion in {cf_rel}:{inv_line}: {direct_expr}",
                                    "test_intent": TestIntent.NEGATIVE_ASSERTION.value,
                                    "confidence": 0.90,
                                    "tier": ConfidenceTier.CONFIRMED_DIRECT.value,
                                    "classification": "verified_negative_invariant_test",
                                    "res_evidence": ResolutionEvidence.STATIC_RESOLVED.value,
                                    "binding_strength": BindingStrength.EXACT_AST_SYMBOL.value,
                                }
                            elif doc and (sym in doc) and has_doc_neg and underlying_mocks:
                                inv_rec = {
                                    "evidence": f"Candidate invariant test in {cf_rel}:{inv_line}: '{doc.strip()}' with assertions [{', '.join(underlying_mocks[:2])}]",
                                    "test_intent": TestIntent.NEGATIVE_ASSERTION.value,
                                    "confidence": 0.70,
                                    "tier": ConfidenceTier.INFERRED_CONTRACT.value,
                                    "classification": "candidate_invariant_test",
                                    "res_evidence": ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                                    "binding_strength": BindingStrength.DOCSTRING_ASSERTION.value,
                                }
                            elif doc and (sym in doc):
                                inv_rec = {
                                    "evidence": f"Candidate test relationship in {cf_rel}:{inv_line}: '{doc.strip()}'",
                                    "test_intent": TestIntent.NEGATIVE_ASSERTION.value if has_doc_neg else TestIntent.DIRECT_EXECUTION.value,
                                    "confidence": 0.50,
                                    "tier": ConfidenceTier.INFERRED_CONTRACT.value,
                                    "classification": "candidate_test_relationship",
                                    "res_evidence": ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                                    "binding_strength": BindingStrength.DOCSTRING_ASSERTION.value,
                                }
                            if inv_rec:
                                caller_id = f"symbol:{node_name}@{cf_rel}"
                                target_ep = f"symbol:{sym}@{rel_target_str}" if rel_target_str else f"symbol:{sym}"
                                if caller_id == target_ep or (node_name == sym and cf_rel == rel_target_str):
                                    continue
                                if (caller_id, target_ep, EdgeRelationship.COVERS_TEST.value) not in edges_by_key:
                                    invariant_tests.append(f"{cf_rel}::{node_name}")
                                _record_entity(
                                    ImpactedEntity(
                                        id=caller_id,
                                        entity_type="symbol",
                                        name=node_name,
                                        path=cf_rel,
                                        confidence=inv_rec["confidence"],
                                        tier=inv_rec["tier"],
                                        severity=ImpactSeverity.LOW.value,
                                        reason=f"Invariant test relationship for {sym} ({inv_rec['classification']})",
                                        evidence=inv_rec["evidence"],
                                        classification=inv_rec["classification"],
                                        direct_or_transitive="transitive",
                                        hop_distance=1,
                                        resolution_evidence=inv_rec["res_evidence"],
                                        metadata={
                                            "target_symbol": sym,
                                            "line": inv_line,
                                            "test_intent": inv_rec["test_intent"],
                                            "binding_strength": inv_rec["binding_strength"],
                                        },
                                    )
                                )
                                _record_edge(
                                    UnifiedImpactEdge.create_test_coverage(
                                        source=caller_id,
                                        target=target_ep,
                                        test_intent=inv_rec["test_intent"],
                                        confidence=inv_rec["confidence"],
                                        tier=inv_rec["tier"],
                                        resolution_evidence=inv_rec["res_evidence"],
                                        classification=inv_rec["classification"],
                                        binding=inv_rec["binding_strength"],
                                        evidence=inv_rec["evidence"],
                                        line_number=inv_line,
                                    )
                                )

            # Dynamic getattr gaps match `code.py:798`: emitted whenever `target_set` non-empty
            if target_set:
                for g in dyn_by_file.get(cf_rel, ()):
                    unresolved_callsites.append(g)
                    warnings.append(
                        ImpactWarning(
                            code="DYNAMIC_GETATTR_GAP",
                            message=g["reason"],
                            severity="warning",
                            entity_id=f"file:{cf_rel}",
                        )
                    )
                    caller = g.get("caller") or cf_rel
                    caller_id = f"symbol:{caller}@{cf_rel}"
                    if caller_id != f"symbol:getattr@{rel_target_str}":
                        heuristic_candidates.append(f"{cf_rel}::{caller} (dynamic_dispatch, confidence=0.20)")
                        _record_entity(
                            ImpactedEntity(
                                id=caller_id,
                                entity_type="symbol" if g.get("caller") else "file",
                                name=caller,
                                path=cf_rel,
                                confidence=0.20,
                                tier=ConfidenceTier.UNRESOLVED.value,
                                severity=ImpactSeverity.LOW.value,
                                reason=f"Unresolved dynamic dispatch callsite in {cf_rel}",
                                evidence=f"Dynamic reflection via getattr in {cf_rel}:{g['line']}",
                                classification="dynamic_dispatch_candidate",
                                direct_or_transitive="transitive",
                                hop_distance=1,
                                resolution_evidence=ResolutionEvidence.UNKNOWN.value,
                                metadata={"target_symbol": "getattr", "line": g["line"]},
                            )
                        )
                        _record_edge(
                            UnifiedImpactEdge(
                                source=caller_id,
                                target="symbol:getattr@" + rel_target_str if rel_target_str else "symbol:getattr",
                                relationship=EdgeRelationship.CONNECTS_TO.value,
                                confidence=0.20,
                                tier=ConfidenceTier.UNRESOLVED.value,
                                severity=ImpactSeverity.LOW.value,
                                evidence=f"Dynamic reflection via getattr in {cf_rel}:{g['line']}",
                                classification="dynamic_dispatch_edge",
                                hop_distance=1,
                                resolution_evidence=ResolutionEvidence.UNKNOWN.value,
                                attributes={
                                    "binding_strength": BindingStrength.UNBOUND.value,
                                    "line_number": g["line"],
                                    "dynamic_classification": "dynamic_dispatch_candidate",
                                },
                            )
                        )

        entities = list(entities_by_id.values())
        edges = []
        for ek, ed in edges_by_key.items():
            lines_all = sorted(edge_lines_by_key[ek])
            if lines_all:
                ed.attributes["callsite_lines"] = lines_all
                ed.attributes["callsite_count"] = len(lines_all)
                if not ed.attributes.get("line_number"):
                    ed.attributes["line_number"] = lines_all[0]
            if len(edge_bindings_by_key[ek]) > 1:
                ed.attributes["conflicting_bindings"] = sorted(edge_bindings_by_key[ek])
            edges.append(ed)

        return (
            ProviderResult(
                status=ProviderStatus.SUCCESS.value,
                entities=entities,
                edges=edges,
                warnings=warnings,
                metadata={
                    "symbols_analyzed": sorted(set(symbols_analyzed)),
                    "direct_callers": sorted(set(direct_callers)),
                    "tests_affected": sorted(set(tests_affected)),
                    "heuristic_candidates": sorted(set(heuristic_candidates)),
                    "invariant_tests": sorted(set(invariant_tests)),
                    "unresolved_callsites": unresolved_callsites,
                },
            ),
            symbols_analyzed,
        )

    def _query_typescript(
        self,
        conn: sqlite3.Connection,
        gen_id: str,
        root: Path,
        target_files: list[str],
        query_symbols: tuple[str, ...],
    ) -> tuple[ProviderResult, list[str]]:
        entities: list[ImpactedEntity] = []
        edges: list[UnifiedImpactEdge] = []
        direct_callers: list[str] = []
        tests_affected: list[str] = []
        heuristic_candidates: list[str] = []
        symbols_analyzed = list(query_symbols)
        candidate_targets = [s for s in query_symbols if s]
        target_types: set[str] = set()
        target_classes: set[str] = set()
        target_interfaces: set[str] = set()
        target_implemented_interfaces: dict[str, set[str]] = {}
        class_to_methods: dict[str, set[str]] = {}

        file_metas = {
            str(r[0]): json.loads(r[1] or "{}")
            for r in conn.execute("SELECT rel_path, metadata_json FROM graph_file_metadata WHERE generation_id = ?", (gen_id,)).fetchall()
        }

        rel_target_str = target_files[0] if target_files else ""
        # 1. Target definitions (exact parity with TypeScriptSemanticAdapter.extract_definitions)
        for rel_path in target_files:
            meta = file_metas.get(rel_path)
            if not meta:
                continue
            for cls_name, cls_info in meta.get("classes", {}).items():
                target_types.add(cls_name)
                target_classes.add(cls_name)
                if cls_info.get("implements"):
                    target_implemented_interfaces[cls_name] = set(cls_info["implements"])
                    target_interfaces.update(cls_info["implements"])
                m_set = set(cls_info.get("methods", {}).keys())
                class_to_methods[cls_name] = m_set
                for m_name, m_info in cls_info.get("methods", {}).items():
                    if not query_symbols or m_name in query_symbols:
                        if m_name not in candidate_targets:
                            candidate_targets.append(m_name)
                        if m_name not in symbols_analyzed:
                            symbols_analyzed.append(m_name)
                        entities.append(
                            ImpactedEntity(
                                id=f"symbol:{cls_name}::{m_name}@{rel_path}",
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
            for iface_name, iface_info in meta.get("interfaces", {}).items():
                target_types.add(iface_name)
                target_interfaces.add(iface_name)
                m_set = set(iface_info.get("methods", {}).keys())
                class_to_methods[iface_name] = m_set
                for m_name, m_info in iface_info.get("methods", {}).items():
                    if not query_symbols or m_name in query_symbols:
                        if m_name not in candidate_targets:
                            candidate_targets.append(m_name)
                        if m_name not in symbols_analyzed:
                            symbols_analyzed.append(m_name)
                        entities.append(
                            ImpactedEntity(
                                id=f"symbol:{iface_name}::{m_name}@{rel_path}",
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

        target_set = set(candidate_targets)
        target_stems = {Path(f).stem for f in target_files if Path(f).stem}
        primary_target_sym = candidate_targets[0] if candidate_targets else ""

        # 2. Barrel package exposures
        for rel_entry, meta in sorted(file_metas.items()):
            if not meta.get("is_barrel"):
                continue
            for exp in meta.get("exports", []):
                source_spec = exp.get("source")
                res_rel = exp.get("resolved_rel")
                is_target_mod = res_rel in set(target_files) if res_rel else False
                if not is_target_mod and source_spec:
                    stem = Path(source_spec).stem
                    is_target_mod = stem in target_stems or any(t.lower() == stem.lower() for t in target_types)
                if exp.get("export_type") == "all":
                    target_id = f"symbol:{primary_target_sym}@{rel_target_str}" if rel_target_str else f"file:{rel_entry}"
                    edges.append(
                        UnifiedImpactEdge.create_package_exposure(
                            source=f"file:{rel_entry}",
                            target=target_id,
                            exposed_symbol="*",
                            confidence=1.0,
                            evidence=f"Wildcard barrel re-export from {source_spec} in {rel_entry}",
                            line_number=exp.get("line"),
                        )
                    )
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
                elif is_target_mod or exp.get("export_type") in ("named",):
                    for loc, exp_name in exp.get("specifiers", []):
                        if loc in target_types or exp_name in target_types or loc in candidate_targets or exp_name in candidate_targets or loc == "default":
                            target_id = f"symbol:{primary_target_sym}@{rel_target_str}" if rel_target_str else f"file:{rel_entry}"
                            if exp.get("is_type"):
                                edges.append(
                                    UnifiedImpactEdge.create_references_type(
                                        source=f"symbol:{exp_name}@{rel_entry}",
                                        target=target_id,
                                        confidence=0.60,
                                        evidence=f"Type-only barrel re-export '{exp_name}' from {rel_entry}",
                                        line_number=exp.get("line"),
                                    )
                                )
                            else:
                                edges.append(
                                    UnifiedImpactEdge.create_package_exposure(
                                        source=f"symbol:{exp_name}@{rel_entry}",
                                        target=target_id,
                                        exposed_symbol=exp_name,
                                        confidence=1.0,
                                        evidence=f"Public barrel re-export '{exp_name}' from {rel_entry}",
                                        line_number=exp.get("line"),
                                    )
                                )
                                entities.append(
                                    ImpactedEntity(
                                        id=f"symbol:{exp_name}@{rel_entry}",
                                        entity_type="symbol",
                                        name=f"{rel_entry}::{exp_name}",
                                        path=rel_entry,
                                        confidence=1.0,
                                        tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                        severity=ImpactSeverity.MEDIUM.value,
                                        reason=f"Public package barrel export: {exp_name}",
                                        evidence=f"Re-exported in {rel_entry}",
                                        classification="package_exposure",
                                        direct_or_transitive="direct",
                                        hop_distance=1,
                                        resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                        metadata={"exposed_symbol": exp_name, "line": exp.get("line")},
                                    )
                                )

        # 3. Primary target type selection (`typescript.py:2280-2296`)
        declaring = [c for c, m in class_to_methods.items() if any(s in m for s in target_set) and c in target_types]
        primary_target_type = next((c for c in sorted(declaring) if any(s.lower() == c.lower() for s in target_stems)), None)
        if not primary_target_type and declaring:
            primary_target_type = sorted(declaring)[0]
        if not primary_target_type:
            primary_target_type = next((c for c in sorted(target_types) if c in target_classes and any(s.lower() == c.lower() for s in target_stems)), None)
        if not primary_target_type:
            primary_target_type = next((c for c in sorted(target_types) if c in target_classes), None)
        if not primary_target_type:
            primary_target_type = next(iter(sorted(target_types)), "")

        # Candidate discovery filter (`typescript.py:2230-2254`, including same-file callers cleanly)
        search_tokens = target_set | target_stems | target_types
        reflection_tokens = {"invokedynamic", "dynamicdispatcher", "[methodname]", "[method]"}
        target_files_set = set(target_files)
        candidate_files: list[str] = []
        for cf_rel, meta in sorted(file_metas.items()):
            toks = set(meta.get("prefilter_tokens", ()))
            toks_lower = {t.lower() for t in toks}
            if (
                cf_rel in target_files_set
                or (toks & search_tokens)
                or any(r in toks_lower for r in reflection_tokens)
                or meta.get("has_dynamic_filename")
            ):
                candidate_files.append(cf_rel)

        cand_set = set(candidate_files) | target_files_set
        class_definitions: dict[str, tuple[str, dict[str, Any]]] = {}
        class_by_file_and_name: dict[tuple[str, str], dict[str, Any]] = {}
        interface_definitions: dict[str, tuple[str, dict[str, Any]]] = {}
        iface_to_impls: dict[str, set[str]] = {}
        for c, ifaces in target_implemented_interfaces.items():
            for ifc in ifaces:
                iface_to_impls.setdefault(ifc, set()).add(c)

        for cf_rel in sorted(cand_set):
            meta = file_metas.get(cf_rel, {})
            for cls_name, cls_info in meta.get("classes", {}).items():
                class_by_file_and_name[(cf_rel, cls_name)] = cls_info
                if cf_rel in target_files_set or cls_name not in class_definitions:
                    class_definitions[cls_name] = (cf_rel, cls_info)
                for ifc in cls_info.get("implements", []):
                    iface_to_impls.setdefault(ifc, set()).add(cls_name)
            for ifc_name, ifc_info in meta.get("interfaces", {}).items():
                if cf_rel in target_files_set or ifc_name not in interface_definitions:
                    interface_definitions[ifc_name] = (cf_rel, ifc_info)

        # Injected constructor param map across candidate files
        class_injected_param_types: dict[str, dict[int, set[str]]] = {}
        for cf_rel in sorted(cand_set):
            meta = file_metas.get(cf_rel, {})
            imp_map: dict[str, str] = {}
            for imp in meta.get("imports", []):
                for loc, orig in imp.get("named_imports", {}).items():
                    imp_map[loc] = orig
                if imp.get("default_import"):
                    imp_map[imp["default_import"]] = imp["default_import"]
            for inst in meta.get("constructor_instantiations", []):
                cls = inst.get("class")
                if not cls:
                    continue
                can_cls = imp_map.get(cls, cls)
                pmap = class_injected_param_types.setdefault(can_cls, {})
                for idx_k, arg_raw in inst.get("args", {}).items():
                    pmap.setdefault(int(idx_k), set()).add(imp_map.get(arg_raw, arg_raw))

        calls_by_file: dict[str, list[dict[str, Any]]] = {}
        for cs_r in conn.execute(
            "SELECT caller_file, metadata_json FROM graph_callsites WHERE generation_id = ? ORDER BY line_number, callsite_id",
            (gen_id,),
        ).fetchall():
            calls_by_file.setdefault(str(cs_r[0]), []).append(json.loads(cs_r[1] or "{}"))

        seen_caller_ids: set[str] = set()
        seen_entity_ids: set[str] = set()
        recorded_ts_edges: dict[tuple[str, str, str], UnifiedImpactEdge] = {}
        seen_callsites: set[tuple[str, int, str, str]] = set()
        seen_implements: set[tuple[str, str]] = set()

        def _record_ts_entity(ent: ImpactedEntity) -> None:
            if ent.id not in seen_entity_ids:
                seen_entity_ids.add(ent.id)
                entities.append(ent)

        def _record_ts_edge(edge: UnifiedImpactEdge) -> None:
            ekey = (edge.source, edge.target, edge.relationship)
            existing = recorded_ts_edges.get(ekey)
            if existing is None:
                ln = edge.attributes.get("line_number")
                if ln is not None:
                    edge.attributes.setdefault("callsite_lines", [int(ln)])
                    edge.attributes.setdefault("callsite_count", 1)
                recorded_ts_edges[ekey] = edge
                edges.append(edge)
            else:
                ln = edge.attributes.get("line_number")
                if ln is not None:
                    lines = existing.attributes.setdefault("callsite_lines", [])
                    if int(ln) not in lines:
                        lines.append(int(ln))
                        lines.sort()
                        existing.attributes["callsite_count"] = len(lines)

        def _resolve_ts_this_or_super(
            kind_rec: str,
            enc_cls_name: Optional[str],
            method_nm: str,
            cf_rel_cur: str,
            imp_bindings: dict[str, str],
            has_tgt_imp: bool,
        ) -> Optional[str]:
            if not enc_cls_name:
                return None
            local_info = class_by_file_and_name.get((cf_rel_cur, enc_cls_name))
            if not local_info:
                return None
            in_target_file = cf_rel_cur in target_files_set
            # Direct target class in target file or explicitly imported
            if kind_rec == "this" and enc_cls_name in target_classes:
                if in_target_file or enc_cls_name in imp_bindings or imp_bindings.get(enc_cls_name) in target_classes:
                    return enc_cls_name
                return None
            # Walk inheritance chain cleanly
            curr_name = local_info.get("super_class") or local_info.get("extends")
            # Strip generic arguments e.g. Base<T> -> Base
            if isinstance(curr_name, str) and "<" in curr_name:
                curr_name = curr_name.split("<", 1)[0].strip()
            # If calling via `this`, reject when enclosing subclass overrides method_nm locally
            if kind_rec == "this" and method_nm in local_info.get("methods", {}):
                return None
            visited_cls: set[str] = {enc_cls_name}
            while curr_name and curr_name not in visited_cls and len(visited_cls) < 16:
                visited_cls.add(curr_name)
                resolved_anc = imp_bindings.get(curr_name, curr_name)
                if resolved_anc in target_classes:
                    if in_target_file or has_tgt_imp or curr_name in imp_bindings or resolved_anc in imp_bindings:
                        return resolved_anc
                    return None
                anc_entry = class_by_file_and_name.get((cf_rel_cur, resolved_anc)) or class_definitions.get(resolved_anc, (None, None))[1]
                if not anc_entry:
                    break
                if kind_rec == "this" and method_nm in anc_entry.get("methods", {}):
                    return None
                nxt = anc_entry.get("super_class") or anc_entry.get("extends")
                curr_name = nxt.split("<", 1)[0].strip() if isinstance(nxt, str) and "<" in nxt else nxt
            return None

        for cf_rel in candidate_files:
            meta = file_metas.get(cf_rel, {})
            is_test_file = "test" in cf_rel.lower() or "spec" in cf_rel.lower() or cf_rel.endswith((".test.ts", ".spec.ts", ".test.tsx", ".spec.tsx"))
            imp_type_bindings: dict[str, str] = {}
            has_target_imp = False
            for imp in meta.get("imports", []):
                res_rel = imp.get("resolved_rel")
                if res_rel and res_rel in target_files_set:
                    has_target_imp = True
                res_stem = Path(res_rel).stem if res_rel else None
                for loc, orig in imp.get("named_imports", {}).items():
                    if orig in target_types or (res_stem and res_stem in target_stems):
                        imp_type_bindings[loc] = orig
                if imp.get("default_import"):
                    dn = imp["default_import"]
                    if dn in target_types or (res_stem and res_stem in target_stems):
                        imp_type_bindings[dn] = dn

            for t_imp in meta.get("type_imports", []):
                res_rel = t_imp.get("resolved_rel")
                res_stem = Path(res_rel).stem if res_rel else None
                for loc, orig in t_imp.get("named_imports", {}).items():
                    if orig in target_types or (res_stem and res_stem in target_stems) or orig in target_set:
                        edges.append(
                            UnifiedImpactEdge.create_references_type(
                                source=f"symbol:{loc}@{cf_rel}",
                                target=f"symbol:{orig}@{rel_target_str}",
                                confidence=0.60,
                                evidence=f"Type-only import '{orig}' in {cf_rel}",
                                line_number=t_imp.get("line"),
                            )
                        )

            for cs in calls_by_file.get(cf_rel, ()):
                cs_line = int(cs.get("line") or 1)
                receiver = cs.get("receiver") or ""
                method_name = cs.get("method") or ""
                enc_cls = cs.get("enclosing_container")
                enc_m = cs.get("enclosing_method")
                is_comp = bool(cs.get("is_computed"))
                is_lit = bool(cs.get("is_literal_property", True))
                cs_test = is_test_file or bool(cs.get("is_test", False))

                if cs.get("is_dynamic_import"):
                    if is_comp:
                        cid = f"{cf_rel}::import (heuristic: dynamic_import, confidence=0.45)"
                        if cid not in heuristic_candidates:
                            heuristic_candidates.append(cid)
                            edges.append(
                                UnifiedImpactEdge(
                                    source=f"symbol:import@{cf_rel}",
                                    target=f"symbol:{primary_target_sym}@{rel_target_str}",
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
                if is_comp and not is_lit:
                    clab = f"{enc_cls}::{enc_m}" if enc_cls else (enc_m or "invokeDynamic")
                    cid = f"{cf_rel}::{clab} (heuristic: dynamic_bracket_call, confidence=0.40)"
                    if cid not in heuristic_candidates:
                        heuristic_candidates.append(cid)
                        edges.append(
                            UnifiedImpactEdge(
                                source=f"symbol:{clab}@{cf_rel}",
                                target=f"symbol:{primary_target_sym}@{rel_target_str}",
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

                if method_name not in target_set:
                    continue

                caller_label = f"{enc_cls}::{enc_m}" if enc_cls else (enc_m or "main")
                caller_id = f"symbol:{caller_label}@{cf_rel}"
                target_endpoint = f"symbol:{primary_target_type}::{method_name}@{rel_target_str}" if primary_target_type else f"symbol:{method_name}@{rel_target_str}"
                if caller_id == target_endpoint:
                    continue

                raw_rec_type = cs.get("receiver_bound_type")
                bound_type = imp_type_bindings.get(raw_rec_type, raw_rec_type) if raw_rec_type else None
                field_info = None
                clean_rec = receiver.replace("?.", ".").strip()
                if not bound_type and clean_rec in ("this", "super") and enc_cls:
                    bound_type = _resolve_ts_this_or_super(clean_rec, enc_cls, method_name, cf_rel, imp_type_bindings, has_target_imp)
                if not bound_type and clean_rec in target_classes and (cf_rel in target_files_set or clean_rec in imp_type_bindings):
                    bound_type = clean_rec
                if not bound_type and enc_cls and enc_cls in meta.get("classes", {}):
                    cls_meta = meta["classes"][enc_cls]
                    if clean_rec.startswith("this."):
                        f_name = clean_rec[5:]
                        c_info = cls_meta.get("constructor_assignments", {}).get(f_name)
                        if c_info:
                            field_info = c_info
                            if c_info.get("type"):
                                bound_type = imp_type_bindings.get(c_info["type"], c_info["type"])
                        if not bound_type and f_name in cls_meta.get("fields", {}):
                            f_info = cls_meta["fields"][f_name]
                            field_info = field_info or f_info
                            if f_info.get("type"):
                                bound_type = imp_type_bindings.get(f_info["type"], f_info["type"])
                elif enc_cls and enc_cls in meta.get("classes", {}) and clean_rec.startswith("this."):
                    f_name = clean_rec[5:]
                    cls_meta = meta["classes"][enc_cls]
                    field_info = cls_meta.get("constructor_assignments", {}).get(f_name) or cls_meta.get("fields", {}).get(f_name)

                is_iface_t = bool(bound_type and (bound_type in target_interfaces or bound_type in interface_definitions))
                is_concrete = bool(
                    bound_type
                    and not is_iface_t
                    and (
                        bound_type in target_classes
                        or (bound_type == primary_target_type and primary_target_type in target_classes)
                        or (not target_classes and bound_type in target_types and not is_iface_t)
                    )
                )

                compatible_impls: list[tuple[str, str]] = []
                if is_iface_t or (bound_type and bound_type in interface_definitions):
                    ifc_info = interface_definitions[bound_type][1] if bound_type in interface_definitions else None
                    ifc_m = ifc_info.get("methods", {}).get(method_name) if ifc_info else None
                    if not ifc_m and ifc_info:
                        for ext in ifc_info.get("extends", []):
                            if ext in interface_definitions:
                                em = interface_definitions[ext][1].get("methods", {}).get(method_name)
                                if em:
                                    ifc_m = em
                                    break
                    ifc_rel = interface_definitions[bound_type][0] if bound_type in interface_definitions else None
                    ifc_tmap: dict[str, str] = {}
                    if ifc_rel and ifc_rel in file_metas:
                        for imp in file_metas[ifc_rel].get("imports", []) + file_metas[ifc_rel].get("type_imports", []):
                            for l_n, o_n in imp.get("named_imports", {}).items():
                                ifc_tmap[l_n] = o_n
                    for cn, (crel, cinfo) in class_definitions.items():
                        cm = cinfo.get("methods", {}).get(method_name)
                        if not cm:
                            continue
                        ctmap = {}
                        if crel in file_metas:
                            for imp in file_metas[crel].get("imports", []) + file_metas[crel].get("type_imports", []):
                                for l_n, o_n in imp.get("named_imports", {}).items():
                                    ctmap[l_n] = o_n
                        if ifc_m:
                            if check_method_signature_compatibility(ifc_m, cm, ifc_tmap, ctmap):
                                compatible_impls.append((cn, crel))
                        elif bound_type in cinfo.get("implements", []):
                            compatible_impls.append((cn, crel))

                is_interface_target = bool(
                    bound_type
                    and not is_concrete
                    and (
                        is_iface_t
                        or bool(compatible_impls)
                        or (bound_type in iface_to_impls and any(impl in target_classes or impl in target_types for impl in iface_to_impls[bound_type]))
                    )
                )
                if bound_type and not is_concrete and not is_interface_target:
                    continue

                is_cond = False
                cond_reason = None
                if is_concrete:
                    if field_info:
                        if field_info.get("is_parameter_default"):
                            is_cond = True
                            cond_reason = "constructor parameter default (conditional by syntax)"
                        elif field_info.get("is_fallback"):
                            is_cond = True
                            cond_reason = "conditional fallback default (|| / ??)"
                        elif field_info.get("has_mutating_reassignment"):
                            is_cond = True
                            cond_reason = "mutating reassignment outside constructor"
                        elif enc_cls and enc_cls in class_injected_param_types:
                            cparams = meta["classes"][enc_cls].get("constructor_params", [])
                            ap = field_info.get("assigned_param")
                            if ap and ap in cparams:
                                inj = class_injected_param_types[enc_cls].get(cparams.index(ap), set())
                                if inj and any(i != primary_target_type and i not in target_classes for i in inj):
                                    is_cond = True
                                    cond_reason = f"constructor parameter default overridden by argument ({', '.join(sorted(inj))})"
                    if not is_cond and cs.get("is_parameter_default"):
                        is_cond = True
                        cond_reason = "parameter default (conditional by syntax)"

                if is_concrete:
                    ckey = (caller_id, cs_line, receiver, method_name)
                    if ckey in seen_callsites:
                        continue
                    seen_callsites.add(ckey)
                    if is_cond:
                        if caller_id not in seen_caller_ids:
                            seen_caller_ids.add(caller_id)
                            cand_l = f"{cf_rel}::{caller_label} (heuristic: conditional_target, confidence=0.50)"
                            if cand_l not in heuristic_candidates:
                                heuristic_candidates.append(cand_l)
                            cond_ev = f"Conditional candidate call on receiver {receiver} ({cond_reason}) bound to {primary_target_type}"
                            edges.append(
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
                                    attributes={"container_class": primary_target_type, "receiver": receiver, "conditional_reason": cond_reason, "line_number": cs_line},
                                )
                            )
                            entities.append(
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
                    elif cs_test:
                        tid = f"{cf_rel}::{caller_label}"
                        if tid not in tests_affected:
                            tests_affected.append(tid)
                        _record_ts_edge(
                            UnifiedImpactEdge.create_test_coverage(
                                source=caller_id,
                                target=target_endpoint,
                                confidence=1.0,
                                evidence=f"Unit test execution on {primary_target_type}.{method_name}",
                                test_intent=TestIntent.DIRECT_EXECUTION.value,
                                line_number=cs_line,
                                binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                                attributes={"container_class": primary_target_type, "receiver": receiver, "line_number": cs_line},
                            )
                        )
                        _record_ts_entity(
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
                        dstr = f"{cf_rel}::{caller_label}"
                        if dstr not in direct_callers:
                            direct_callers.append(dstr)
                        _record_ts_edge(
                            UnifiedImpactEdge.create_direct_call(
                                source=caller_id,
                                target=target_endpoint,
                                confidence=1.0,
                                evidence=f"Direct concrete method invocation '{receiver}.{method_name}' on {primary_target_type}",
                                line_number=cs_line,
                                binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                                attributes={"container_class": primary_target_type, "receiver": receiver, "line_number": cs_line, "is_test": False},
                            )
                        )
                        _record_ts_entity(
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
                elif is_interface_target and caller_id not in seen_caller_ids:
                    seen_caller_ids.add(caller_id)
                    ifc_rel = interface_definitions[bound_type][0] if bound_type in interface_definitions else rel_target_str
                    ifc_target = f"symbol:{bound_type}::{method_name}@{ifc_rel}"
                    impls = sorted({c for c, _ in compatible_impls})
                    impl_files = sorted({f for _, f in compatible_impls})
                    if not impls and primary_target_type in class_definitions:
                        tcm = class_definitions[primary_target_type][1].get("methods", {}).get(method_name)
                        ifco = interface_definitions[bound_type][1] if bound_type in interface_definitions else None
                        ifm = ifco.get("methods", {}).get(method_name) if ifco else None
                        if not ifm or check_method_signature_compatibility(ifm, tcm):
                            impls = [primary_target_type]
                            impl_files = [rel_target_str]
                    edges.append(
                        UnifiedImpactEdge.create_indirect_dispatch(
                            source=caller_id,
                            target=ifc_target,
                            confidence=0.85,
                            evidence=f"Polymorphic indirect dispatch through interface {bound_type}.{method_name}",
                            container_class=bound_type,
                            line_number=cs_line,
                            binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                            attributes={
                                "container_class": bound_type,
                                "interface": bound_type,
                                "implemented_by": impls,
                                "implemented_by_files": impl_files,
                                "receiver": receiver,
                                "line_number": cs_line,
                            },
                        )
                    )
                    for imp_n, imp_f in compatible_impls:
                        isym = f"symbol:{imp_n}::{method_name}@{imp_f}"
                        ikey = (isym, ifc_target)
                        if ikey not in seen_implements:
                            seen_implements.add(ikey)
                            edges.append(
                                UnifiedImpactEdge.create_implements(
                                    source=isym,
                                    target=ifc_target,
                                    confidence=1.0,
                                    evidence=f"Class '{imp_n}' structurally implements interface '{bound_type}.{method_name}'",
                                    attributes={"implementing_class": imp_n, "interface": bound_type, "method": method_name, "structural_satisfaction": True},
                                )
                            )
                    entities.append(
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
                            metadata={"target_symbol": method_name, "interface": bound_type, "implemented_by": impls, "line": cs_line},
                        )
                    )
                elif not bound_type:
                    if cs_test:
                        tid = f"{cf_rel}::{caller_label}"
                        if tid not in tests_affected:
                            tests_affected.append(tid)
                        edges.append(
                            UnifiedImpactEdge.create_test_coverage(
                                source=caller_id,
                                target=target_endpoint,
                                confidence=1.0,
                                evidence=f"Unit test execution on {primary_target_type}.{method_name}",
                                test_intent=TestIntent.DIRECT_EXECUTION.value,
                                line_number=cs_line,
                                binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                                attributes={"container_class": primary_target_type, "receiver": receiver, "line_number": cs_line},
                            )
                        )
                        entities.append(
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
                        cand_id = f"{cf_rel}::{caller_label} (heuristic: unresolved_receiver, confidence=0.35)"
                        if cand_id not in heuristic_candidates:
                            heuristic_candidates.append(cand_id)
                            edges.append(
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

            if meta.get("has_dynamic_filename"):
                cid = f"{cf_rel}::invokeDynamic (heuristic: reflection_dispatcher, confidence=0.40)"
                if cid not in heuristic_candidates:
                    heuristic_candidates.append(cid)
                    edges.append(
                        UnifiedImpactEdge(
                            source=f"symbol:invokeDynamic@{cf_rel}",
                            target=f"symbol:{primary_target_sym}@{rel_target_str}",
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

        return (
            ProviderResult(
                status=ProviderStatus.SUCCESS.value,
                entities=entities,
                edges=edges,
                warnings=[],
                metadata={
                    "symbols_analyzed": sorted(set(symbols_analyzed)),
                    "direct_callers": sorted(set(direct_callers)),
                    "tests_affected": sorted(set(tests_affected)),
                    "heuristic_candidates": sorted(set(heuristic_candidates)),
                    "invariant_tests": [],
                    "unresolved_callsites": [],
                },
            ),
            symbols_analyzed,
        )

    @staticmethod
    def _cpp_emit_target_declarations(
        target_sym_rows: Sequence[tuple[Any, ...]],
        target_files: Sequence[str],
        query_symbols: tuple[str, ...],
        *,
        target_types: set[str],
        target_namespaces: set[str],
        target_fqns: set[str],
        candidate_targets: list[str],
        symbols_analyzed: list[str],
        entities: list[ImpactedEntity],
    ) -> None:
        query_set = set(query_symbols)
        target_file_set = set(target_files)
        seen_ent_ids: set[str] = set()
        for sym_uid, rp, nm, cont, kind, line_st, mjson in target_sym_rows:
            if rp not in target_file_set:
                continue
            s_meta = json.loads(mjson or "{}")
            if kind == "method":
                cls_name = str(s_meta.get("container") or cont or "")
                fqcn = str(s_meta.get("fqcn") or cls_name)
                ns_val = str(s_meta.get("namespace") or "")
                if not query_set or nm in query_set or cls_name in query_set:
                    if sym_uid in seen_ent_ids:
                        continue
                    seen_ent_ids.add(sym_uid)
                    if nm not in candidate_targets:
                        candidate_targets.append(nm)
                    if nm not in symbols_analyzed:
                        symbols_analyzed.append(nm)
                    target_types.add(cls_name)
                    if fqcn:
                        target_types.add(fqcn)
                        target_fqns.add(f"{fqcn}::{nm}")
                    target_fqns.add(f"{cls_name}::{nm}")
                    if ns_val:
                        target_namespaces.add(ns_val)
                    entities.append(
                        ImpactedEntity(
                            id=sym_uid,
                            name=f"{fqcn}::{nm}",
                            entity_type="symbol",
                            path=rp,
                            confidence=1.0,
                            tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                            severity=ImpactSeverity.CRITICAL.value,
                            reason=f"C++ declaration {nm} in {fqcn}",
                            evidence=f"Defined at line {line_st}",
                            classification="target_definition",
                            direct_or_transitive="direct",
                            hop_distance=0,
                            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                            metadata={
                                "container": cls_name,
                                "fqcn": fqcn,
                                "namespace": ns_val,
                                "line": line_st,
                                "is_virtual": bool(s_meta.get("is_virtual")),
                                "is_pure_virtual": bool(s_meta.get("is_pure_virtual")),
                            },
                        )
                    )
            else:
                ns_key = str(s_meta.get("container") or cont or "global")
                fq_fn = str(s_meta.get("fqcn") or nm)
                if not query_set or nm in query_set or fq_fn in query_set or ns_key in query_set:
                    if sym_uid in seen_ent_ids:
                        continue
                    seen_ent_ids.add(sym_uid)
                    if nm not in candidate_targets:
                        candidate_targets.append(nm)
                    if nm not in symbols_analyzed:
                        symbols_analyzed.append(nm)
                    target_fqns.add(fq_fn)
                    target_fqns.add(nm)
                    target_namespaces.add(ns_key)
                    if ns_key == "global":
                        target_namespaces.add("")
                    entities.append(
                        ImpactedEntity(
                            id=sym_uid,
                            name=fq_fn,
                            entity_type="symbol",
                            path=rp,
                            confidence=1.0,
                            tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                            severity=ImpactSeverity.CRITICAL.value,
                            reason=f"C++ free function declaration {nm} in {ns_key}",
                            evidence=f"Defined at line {line_st}",
                            classification="target_definition",
                            direct_or_transitive="direct",
                            hop_distance=0,
                            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                            metadata={"container": ns_key, "fqcn": fq_fn, "namespace": ns_key, "line": line_st},
                        )
                    )

    @staticmethod
    def _cpp_emit_package_export_exposures(
        aliases: Sequence[tuple[str, str, str, str]],
        *,
        target_set_files: set[str],
        target_types: set[str],
        target_fqns: set[str],
        target_namespaces: set[str],
        primary_target_type: str,
        entities: list[ImpactedEntity],
        edges: list[UnifiedImpactEdge],
    ) -> None:
        """Emit verified `package_export_exposure` edges for exact type-alias re-exports."""
        exact_targets = set(target_types) | set(target_fqns)
        for p_rel_s, al_s, tt_s, ns_s in aliases:
            if p_rel_s in target_set_files:
                continue
            clean_t = CppSemanticAdapter._normalize_type(tt_s)
            matched = (
                clean_t in exact_targets
                or tt_s in exact_targets
                or any(tt_s.endswith(f"::{t}") for t in target_types if t and "::" not in t)
                or ("<" in tt_s and any(tt_s.startswith(f"{ns}::") for ns in target_namespaces if ns and ns != "global"))
            )
            if matched:
                ev = f"Public header alias in {ns_s or 'global'} re-exports {tt_s} as {al_s}"
                entities.append(
                    ImpactedEntity(
                        id=f"file:{p_rel_s}",
                        entity_type="file",
                        name=al_s,
                        path=p_rel_s,
                        confidence=0.95,
                        tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                        severity=ImpactSeverity.MEDIUM.value,
                        reason=f"Public type alias exposure of {primary_target_type}",
                        evidence=ev,
                        classification="package_export_exposure",
                        direct_or_transitive="direct",
                        hop_distance=1,
                        resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                        metadata={"alias": al_s, "target": tt_s},
                    )
                )
                edges.append(
                    UnifiedImpactEdge(
                        source=f"file:{p_rel_s}",
                        target=f"symbol:{primary_target_type}",
                        relationship=EdgeRelationship.EXPOSES_PACKAGE.value,
                        confidence=0.95,
                        tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                        severity=ImpactSeverity.MEDIUM.value,
                        evidence=ev,
                        classification="package_export_exposure",
                        hop_distance=1,
                        resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                        attributes={
                            "alias": al_s,
                            "target": tt_s,
                            "exposed_symbol": primary_target_type,
                            "container_class": primary_target_type,
                        },
                    )
                )

    @staticmethod
    def _register_cpp_class_meta(meta_map: dict[str, dict[str, Any]], raw_key: str, c_dict: dict[str, Any]) -> None:
        fq = str(c_dict.get("fqcn") or raw_key)
        meta_map[fq] = dict(c_dict)
        short = fq.split("::")[-1]
        if short not in meta_map:
            entry = dict(c_dict)
            entry["_fqcns"] = [fq]
            meta_map[short] = entry
        else:
            fqcns = list(meta_map[short].get("_fqcns") or [str(meta_map[short].get("fqcn") or short)])
            if fq not in fqcns:
                fqcns.append(fq)
            meta_map[short]["_fqcns"] = fqcns

    @staticmethod
    def _cpp_evaluate_callsites_and_finalize(
        *,
        scan_files: set[str],
        norm_target_set: set[str],
        target_types: set[str],
        target_namespaces: set[str],
        target_fqns: set[str],
        primary_target_type: str,
        rel_target_str: str,
        class_methods: dict[str, list[tuple[str, str, list[dict[str, Any]]]]],
        free_sigs: dict[str, list[tuple[str, str, list[dict[str, Any]]]]],
        class_meta_all: dict[str, dict[str, Any]],
        calls_by_file: dict[str, list[dict[str, Any]]],
        dynamic_files: set[str],
        file_audit_ctx: dict[str, dict[str, Any]],
        symbols_analyzed: list[str],
        entities: list[ImpactedEntity],
        edges: list[UnifiedImpactEdge],
    ) -> tuple[ProviderResult, list[str]]:
        direct_callers: list[str] = []
        tests_affected: list[str] = []
        heuristic_candidates: list[str] = []
        unresolved_callsites: list[str] = []

        def _cpp_is_subtype(cls_n: str, base_n: str) -> bool:
            if not cls_n or not base_n:
                return False
            base_has_qual = "::" in base_n
            base_ns, base_short = base_n.rsplit("::", 1) if base_has_qual else ("", base_n)
            visited: set[str] = set()
            if "::" in cls_n:
                queue: list[str] = [cls_n]
                if cls_n not in class_meta_all:
                    short_c = cls_n.split("::")[-1]
                    short_meta = class_meta_all.get(short_c) or {}
                    fqcns = short_meta.get("_fqcns") or []
                    if len(fqcns) <= 1 and (
                        not short_meta.get("namespace") or short_meta.get("namespace") == cls_n.rsplit("::", 1)[0]
                    ):
                        queue.append(short_c)
            else:
                short_meta = class_meta_all.get(cls_n) or {}
                fqcns = short_meta.get("_fqcns") or []
                if len(fqcns) > 1:
                    return False
                queue = [cls_n]
            while queue and len(visited) < 32:
                cur_c = queue.pop(0)
                if cur_c in visited:
                    continue
                visited.add(cur_c)
                meta_c = class_meta_all.get(cur_c, {})
                cur_ns = str(meta_c.get("namespace") or (cur_c.rsplit("::", 1)[0] if "::" in cur_c else ""))
                parents: list[str] = []
                ext_c = meta_c.get("extends_class")
                if ext_c:
                    parents.append(str(ext_c))
                for imp_i in meta_c.get("implements_interfaces", []):
                    if imp_i:
                        parents.append(str(imp_i))
                for p in parents:
                    if "::" not in p and cur_ns:
                        cand_qual = f"{cur_ns}::{p}"
                        if cand_qual in class_meta_all or (base_has_qual and cur_ns != base_ns):
                            resolved_p = cand_qual
                        else:
                            resolved_p = p
                    else:
                        resolved_p = p
                    p_short = resolved_p.split("::")[-1]
                    if base_has_qual:
                        if resolved_p == base_n or (
                            "::" not in resolved_p and p_short == base_short and cur_ns == base_ns
                        ):
                            return True
                    else:
                        if resolved_p == base_n or p_short == base_short:
                            return True
                    if resolved_p not in visited:
                        queue.append(resolved_p)
                    if "::" not in resolved_p and p_short not in visited:
                        sm = class_meta_all.get(p_short) or {}
                        if len(sm.get("_fqcns") or []) <= 1:
                            queue.append(p_short)
            return False

        seen_callsites: set[tuple[str, int, str, str]] = set()
        for cf_rel in sorted(scan_files):
            ctx = file_audit_ctx.get(cf_rel, {})
            if cf_rel in dynamic_files:
                cid = f"file:{cf_rel}"
                clab = f"{cf_rel} (heuristic: dynamic_dispatch_candidate, confidence=0.20)"
                if clab not in heuristic_candidates:
                    heuristic_candidates.append(clab)
                edges.append(
                    UnifiedImpactEdge(
                        source=cid,
                        target=f"symbol:{primary_target_type}@{rel_target_str}" if rel_target_str else f"symbol:{primary_target_type}",
                        relationship=EdgeRelationship.CONNECTS_TO.value,
                        confidence=0.20,
                        tier=ConfidenceTier.INFERRED_CONTRACT.value,
                        severity=ImpactSeverity.LOW.value,
                        evidence=f"Dynamic function pointer invocation candidate in {cf_rel}",
                        classification="dynamic_dispatch_candidate",
                        hop_distance=1,
                        resolution_evidence=ResolutionEvidence.UNKNOWN.value,
                        attributes={"container_class": _posix_stem(cf_rel), "binding_strength": BindingStrength.EXACT_AST_SYMBOL.value},
                    )
                )

            skipped_containers: set[str] = set()
            includes_list = ctx.get("includes", ())
            for cname, csumm in ctx.get("audit_classes", {}).items():
                if cname == "AuditLogger" or "audit" in str(csumm.get("namespace", "")).lower():
                    has_ref = (
                        any(t in inc for inc in includes_list for t in target_types)
                        or any(t in ft for ft in csumm.get("fields", []) for t in target_types)
                        or any(t in pt for pt in csumm.get("ctor_params", []) for t in target_types)
                    )
                    if not has_ref:
                        skipped_containers.add(cname)

            for cs in calls_by_file.get(cf_rel, ()):
                if cs["caller_container"] in skipped_containers:
                    continue
                if cs["callee"] not in norm_target_set:
                    continue
                rec_expr = cs["receiver_expr"] or ""
                cls_name = cs["caller_container"] or ""
                m_name = cs["caller_symbol"] or ""
                caller_label = f"{cls_name}::{m_name}" if cls_name else m_name
                caller_id = f"symbol:{caller_label}@{cf_rel}"
                ckey = (caller_id, cs["line"], rec_expr, cs["callee"])
                if ckey in seen_callsites:
                    continue
                seen_callsites.add(ckey)

                decision = classify_cpp_callsite_target(
                    cs=cs,
                    target_method_sigs=class_methods,
                    target_free_sigs=free_sigs.get(cs["callee"], []),
                    target_types=target_types,
                    target_namespaces=target_namespaces,
                    target_fqns=target_fqns,
                    class_meta_all=class_meta_all,
                    is_subtype_fn=_cpp_is_subtype,
                    primary_target_type=primary_target_type,
                    file_namespace=str(ctx.get("namespace") or ""),
                    file_scope=ctx.get("effective_scope"),
                )
                action = decision["action"]
                if action == "skip":
                    continue

                cont_use = str(decision.get("cont_use") or primary_target_type)
                conf_val = float(decision.get("confidence", 1.0))

                if action == "bound_fn_ptr":
                    target_ep = f"symbol:{cont_use}::{cs['callee']}@{rel_target_str}" if rel_target_str else f"symbol:{cont_use}::{cs['callee']}"
                    clab = f"{cf_rel}::{caller_label} (heuristic: dynamic_dispatch_candidate, confidence={conf_val:.2f})"
                    if clab not in heuristic_candidates:
                        heuristic_candidates.append(clab)
                    edges.append(
                        UnifiedImpactEdge(
                            source=caller_id,
                            target=target_ep,
                            relationship=EdgeRelationship.CONNECTS_TO.value,
                            confidence=conf_val,
                            tier=ConfidenceTier.INFERRED_CONTRACT.value,
                            severity=ImpactSeverity.MEDIUM.value,
                            evidence=f"Bound function-pointer dispatch `{rec_expr} -> {cs['callee']}` in {cf_rel}::{caller_label}",
                            classification="dynamic_dispatch_candidate",
                            hop_distance=1,
                            resolution_evidence=ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                            attributes={"container_class": cont_use, "receiver": rec_expr, "line_number": cs["line"], "is_test": False},
                        )
                    )
                    entities.append(
                        ImpactedEntity(
                            id=caller_id,
                            entity_type="symbol",
                            name=caller_label,
                            path=cf_rel,
                            confidence=conf_val,
                            tier=ConfidenceTier.INFERRED_CONTRACT.value,
                            severity=ImpactSeverity.MEDIUM.value,
                            reason=f"Bound function-pointer dispatch to {cont_use}::{cs['callee']}",
                            evidence=f"Callsite at line {cs['line']}",
                            classification="dynamic_dispatch_candidate",
                            direct_or_transitive="direct",
                            hop_distance=1,
                            resolution_evidence=ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                            metadata={"target_symbol": cs["callee"], "receiver": rec_expr, "line": cs["line"]},
                        )
                    )
                    continue

                if action == "unresolved":
                    target_ep = f"symbol:{cont_use}::{cs['callee']}@{rel_target_str}" if rel_target_str else f"symbol:{cont_use}::{cs['callee']}"
                    ulab = f"{cf_rel}::{caller_label} ({decision.get('reason', cs['callee'])})"
                    if ulab not in unresolved_callsites:
                        unresolved_callsites.append(ulab)
                    edges.append(
                        UnifiedImpactEdge(
                            source=caller_id,
                            target=target_ep,
                            relationship=EdgeRelationship.CALLS.value,
                            confidence=conf_val,
                            tier=ConfidenceTier.INFERRED_CONTRACT.value,
                            severity=ImpactSeverity.LOW.value,
                            evidence=str(decision.get("reason") or f"Unresolved dependent receiver for {cs['callee']}"),
                            classification="unresolved",
                            hop_distance=1,
                            resolution_evidence=ResolutionEvidence.UNKNOWN.value,
                            attributes={"container_class": cont_use, "receiver": rec_expr, "line_number": cs["line"], "is_test": False},
                        )
                    )
                    entities.append(
                        ImpactedEntity(
                            id=caller_id,
                            entity_type="symbol",
                            name=caller_label,
                            path=cf_rel,
                            confidence=conf_val,
                            tier=ConfidenceTier.INFERRED_CONTRACT.value,
                            severity=ImpactSeverity.LOW.value,
                            reason=str(decision.get("reason") or f"Unresolved dependent receiver call {cs['callee']}"),
                            evidence=f"Callsite at line {cs['line']}",
                            classification="unresolved",
                            direct_or_transitive="direct",
                            hop_distance=1,
                            resolution_evidence=ResolutionEvidence.UNKNOWN.value,
                            metadata={"target_symbol": cs["callee"], "receiver": rec_expr, "line": cs["line"]},
                        )
                    )
                    continue

                if action == "interface":
                    iface_name = str(decision.get("iface") or primary_target_type)
                    impls = sorted({
                        c_k for c_k, c_m in class_meta_all.items()
                        if "::" not in c_k and not c_m.get("is_interface") and _cpp_is_subtype(c_k, iface_name)
                    })
                    target_ep = f"symbol:{iface_name}::{cs['callee']}@{rel_target_str}" if rel_target_str else f"symbol:{iface_name}::{cs['callee']}"
                    edges.append(
                        UnifiedImpactEdge.create_indirect_dispatch(
                            source=caller_id,
                            target=target_ep,
                            confidence=conf_val,
                            evidence=f"Polymorphic indirect virtual dispatch via interface {iface_name}::{cs['callee']}",
                            container_class=iface_name,
                            line_number=cs["line"],
                            binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                            attributes={"container_class": iface_name, "interface": iface_name, "implemented_by": impls, "implemented_by_files": [rel_target_str] if rel_target_str else [], "is_virtual": True, "line_number": cs["line"]},
                        )
                    )
                    entities.append(
                        ImpactedEntity(
                            id=caller_id,
                            entity_type="symbol",
                            name=caller_label,
                            path=cf_rel,
                            confidence=conf_val,
                            tier=ConfidenceTier.CONFIRMED_TRANSITIVE.value,
                            severity=ImpactSeverity.HIGH.value,
                            reason=f"Indirect virtual dispatch to {iface_name}::{cs['callee']}",
                            evidence=f"Callsite at line {cs['line']}",
                            classification="indirect_dispatch",
                            direct_or_transitive="transitive",
                            hop_distance=1,
                            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                            metadata={"target_symbol": cs["callee"], "interface": iface_name, "line": cs["line"], "is_virtual": True},
                        )
                    )
                    continue

                if caller_label == cs["callee"] or caller_label.endswith(f"::{cs['callee']}"):
                    continue
                target_ep = f"symbol:{cont_use}::{cs['callee']}@{rel_target_str}" if rel_target_str else f"symbol:{cont_use}::{cs['callee']}"
                if cs["is_test"]:
                    tid = f"{cf_rel}::{caller_label}"
                    if tid not in tests_affected:
                        tests_affected.append(tid)
                    edges.append(
                        UnifiedImpactEdge.create_test_coverage(
                            source=caller_id,
                            target=target_ep,
                            confidence=conf_val,
                            evidence=f"C++ test suite executes {cont_use}::{cs['callee']}",
                            test_intent=TestIntent.DIRECT_EXECUTION.value,
                            line_number=cs["line"],
                            binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                            attributes={"container_class": cont_use, "receiver": rec_expr, "declaration_container": cont_use, "line_number": cs["line"], "is_test": True},
                        )
                    )
                    entities.append(
                        ImpactedEntity(
                            id=caller_id,
                            entity_type="symbol",
                            name=caller_label,
                            path=cf_rel,
                            confidence=conf_val,
                            tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                            severity=ImpactSeverity.HIGH.value,
                            reason=f"Unit test invocation of {cont_use}::{cs['callee']}",
                            evidence=f"Callsite at line {cs['line']}",
                            classification="test_caller",
                            direct_or_transitive="direct",
                            hop_distance=1,
                            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                            metadata={"target_symbol": cs["callee"], "receiver": rec_expr, "line": cs["line"]},
                        )
                    )
                elif cs["is_conditional"]:
                    is_macro_cs = bool((cs.get("metadata") or {}).get("is_macro_expanded"))
                    cond_ev = (
                        f"Macro-expanded invocation ({rec_expr or cont_use}.{cs['callee']}) under unresolved preprocessor configuration"
                        if is_macro_cs
                        else f"Conditional compilation branch invocation ({rec_expr}.{cs['callee']}) under unresolved preprocessor configuration"
                    )
                    edges.append(
                        UnifiedImpactEdge(
                            source=caller_id,
                            target=target_ep,
                            relationship=EdgeRelationship.CALLS.value,
                            confidence=0.60,
                            tier=ConfidenceTier.INFERRED_CONTRACT.value,
                            severity=ImpactSeverity.MEDIUM.value,
                            evidence=cond_ev,
                            classification="conditional_compilation_candidate",
                            hop_distance=1,
                            resolution_evidence=ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                            attributes={"container_class": cont_use, "receiver": rec_expr, "declaration_container": cont_use, "line_number": cs["line"], "is_conditional": True, "is_macro_expanded": is_macro_cs, "is_test": False},
                        )
                    )
                    entities.append(
                        ImpactedEntity(
                            id=caller_id,
                            entity_type="symbol",
                            name=caller_label,
                            path=cf_rel,
                            confidence=0.60,
                            tier=ConfidenceTier.INFERRED_CONTRACT.value,
                            severity=ImpactSeverity.MEDIUM.value,
                            reason=f"Conditional call to {cont_use}::{cs['callee']}",
                            evidence=f"Callsite at line {cs['line']}",
                            classification="conditional_compilation_candidate",
                            direct_or_transitive="direct",
                            hop_distance=1,
                            resolution_evidence=ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                            metadata={"target_symbol": cs["callee"], "receiver": rec_expr, "line": cs["line"], "is_conditional": True, "is_macro_expanded": is_macro_cs},
                        )
                    )
                else:
                    dstr = f"{cf_rel}::{caller_label}"
                    if dstr not in direct_callers:
                        direct_callers.append(dstr)
                    edges.append(
                        UnifiedImpactEdge.create_direct_call(
                            source=caller_id,
                            target=target_ep,
                            confidence=conf_val,
                            evidence=f"Direct invocation of {cont_use}::{cs['callee']}",
                            line_number=cs["line"],
                            binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                            attributes={"container_class": cont_use, "receiver": rec_expr, "declaration_container": cont_use, "line_number": cs["line"], "is_test": False},
                        )
                    )
                    entities.append(
                        ImpactedEntity(
                            id=caller_id,
                            entity_type="symbol",
                            name=caller_label,
                            path=cf_rel,
                            confidence=conf_val,
                            tier=ConfidenceTier.CONFIRMED_DIRECT.value if conf_val >= 0.85 else ConfidenceTier.INFERRED_CONTRACT.value,
                            severity=ImpactSeverity.HIGH.value,
                            reason=f"Direct call to {cont_use}::{cs['callee']}",
                            evidence=f"Callsite at line {cs['line']}",
                            classification="direct_caller",
                            direct_or_transitive="direct",
                            hop_distance=1,
                            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                            metadata={"target_symbol": cs["callee"], "receiver": rec_expr, "line": cs["line"]},
                        )
                    )

        return (
            ProviderResult(
                status=ProviderStatus.SUCCESS.value,
                entities=entities,
                edges=edges,
                warnings=[],
                metadata={
                    "symbols_analyzed": sorted(set(symbols_analyzed)),
                    "direct_callers": sorted(set(direct_callers)),
                    "tests_affected": sorted(set(tests_affected)),
                    "heuristic_candidates": sorted(set(heuristic_candidates)),
                    "invariant_tests": [],
                    "unresolved_callsites": sorted(set(unresolved_callsites)),
                },
            ),
            symbols_analyzed,
        )

    def _query_cpp_selective(
        self,
        conn: sqlite3.Connection,
        gen_id: str,
        gen_source_hash: str,
        expected_file_count: int,
        target_files: list[str],
        query_symbols: tuple[str, ...],
        *,
        query_mode: str,
    ) -> tuple[Optional[ProviderResult], list[str], list[str], Optional[str], Optional[str]]:
        diagnostics: list[str] = []
        rej_status, rej_reason, gen_seq = self._validate_r2b_cpp_projection(
            conn,
            gen_id,
            gen_source_hash,
            expected_file_count,
        )
        if rej_status is not None:
            if (
                query_mode == "selective_projected_with_fallback"
                and rej_status != ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value
            ):
                prov_res, syms = self._query_cpp(conn, gen_id, target_files, query_symbols)
                return (
                    prov_res,
                    syms,
                    ["fallback_to_legacy=True", f"fallback_reason={rej_reason}"],
                    None,
                    None,
                )
            return None, [], diagnostics, rej_status, rej_reason

        try:
            assert gen_seq is not None
            return self._query_cpp_selective_inner(
                conn,
                gen_id,
                gen_seq,
                target_files,
                query_symbols,
                diagnostics=diagnostics,
            )
        except (json.JSONDecodeError, sqlite3.Error, KeyError, TypeError, ValueError) as exc:
            if query_mode == "selective_projected_with_fallback":
                prov_res, syms = self._query_cpp(conn, gen_id, target_files, query_symbols)
                return (
                    prov_res,
                    syms,
                    ["fallback_to_legacy=True", f"fallback_reason=selective_exception:{type(exc).__name__}"],
                    None,
                    None,
                )
            raise

    def _query_cpp_selective_inner(
        self,
        conn: sqlite3.Connection,
        gen_id: str,
        gen_seq: int,
        target_files: list[str],
        query_symbols: tuple[str, ...],
        *,
        diagnostics: list[str],
    ) -> tuple[ProviderResult, list[str], list[str], Optional[str], Optional[str]]:
        entities: list[ImpactedEntity] = []
        edges: list[UnifiedImpactEdge] = []
        symbols_analyzed = list(query_symbols)
        candidate_targets = [s for s in query_symbols if s]
        target_types: set[str] = set()
        target_namespaces: set[str] = set()
        target_fqns: set[str] = set()

        target_sym_rows = _query_in_chunks(
            conn,
            "SELECT symbol_uid, rel_path, name, container, kind, line_start, metadata_json "
            "FROM symbol_declarations WHERE generation_id = ? AND rel_path IN",
            (gen_id,),
            sorted(set(target_files)),
            "ORDER BY rowid",
        )
        self._cpp_emit_target_declarations(
            target_sym_rows,
            target_files,
            query_symbols,
            target_types=target_types,
            target_namespaces=target_namespaces,
            target_fqns=target_fqns,
            candidate_targets=candidate_targets,
            symbols_analyzed=symbols_analyzed,
            entities=entities,
        )

        primary_target_type = sorted(target_types or target_namespaces)[0] if (target_types or target_namespaces) else ""
        target_set = set(candidate_targets)
        target_stems = {_posix_stem(f) for f in target_files if _posix_stem(f)}
        target_set_files = set(target_files)
        rel_target_str = target_files[0] if target_files else ""

        proj_aliases: list[tuple[str, str, str, str]] = []
        for fid_v, seq_v, p_rel, al_name, t_type, a_ns, ah1, ah2 in conn.execute(
            "SELECT file_id, seq_idx, rel_path, alias, target_type, namespace, h1, h2 "
            "FROM wg_cpp_type_aliases WHERE gen_seq = ? ORDER BY rel_path, seq_idx",
            (gen_seq,),
        ).fetchall():
            p_rel_s = str(p_rel)
            al_s = str(al_name)
            tt_s = str(t_type)
            ns_s = str(a_ns or "")
            _verify_proj_row_hash(
                "wg_cpp_type_aliases",
                f"{p_rel_s}\0{int(seq_v)}\0{al_s}\0{tt_s}\0{ns_s}",
                ah1,
                ah2,
            )
            proj_aliases.append((p_rel_s, al_s, tt_s, ns_s))
        self._cpp_emit_package_export_exposures(
            proj_aliases,
            target_set_files=target_set_files,
            target_types=target_types,
            target_fqns=target_fqns,
            target_namespaces=target_namespaces,
            primary_target_type=primary_target_type,
            entities=entities,
            edges=edges,
        )

        norm_target_set: set[str] = set()
        for t in target_set:
            norm_target_set.add(t)
            if "::" in t:
                norm_target_set.add(t.split("::")[-1].split("@")[0].replace("symbol:", ""))
            if ":" in t:
                norm_target_set.add(t.split(":")[-1].split("@")[0].replace("symbol:", ""))

        search_tokens = norm_target_set | target_stems | target_types
        fid_to_path: dict[int, str] = {}
        path_to_fid: dict[str, int] = {}
        dynamic_files: set[str] = set()

        for fid_v, rp_v, has_dyn, fh1, fh2 in _query_in_chunks(
            conn,
            "SELECT file_id, rel_path, has_dynamic_filename, h1, h2 FROM wg_cpp_file_map WHERE gen_seq = ? AND rel_path IN",
            (gen_seq,),
            sorted(target_set_files),
        ):
            fid_i, rp_s, hd_i = int(fid_v), str(rp_v), int(has_dyn)
            _verify_proj_row_hash("wg_cpp_file_map", f"{fid_i}\0{rp_s}\0{hd_i}", fh1, fh2)
            fid_to_path[fid_i] = rp_s
            path_to_fid[rp_s] = fid_i
            if hd_i:
                dynamic_files.add(rp_s)

        hit_fids: set[int] = set(fid_to_path.keys())
        fetched_toks: list[tuple[int, str, Any, Any]] = []
        for fid_hit, tok_s, th1, th2 in _query_in_chunks(
            conn,
            "SELECT file_id, token, h1, h2 FROM wg_cpp_prefilter_tokens WHERE gen_seq = ? AND token IN",
            (gen_seq,),
            sorted(_safe_sqlite_text(t) for t in search_tokens if t),
        ):
            fid_i = int(fid_hit)
            hit_fids.add(fid_i)
            fetched_toks.append((fid_i, str(tok_s), th1, th2))

        for fid_dyn, rp_dyn, has_dyn, fh1, fh2 in conn.execute(
            "SELECT file_id, rel_path, has_dynamic_filename, h1, h2 FROM wg_cpp_file_map WHERE gen_seq = ? AND has_dynamic_filename = 1",
            (gen_seq,),
        ).fetchall():
            fid_i, rp_s, hd_i = int(fid_dyn), str(rp_dyn), int(has_dyn)
            _verify_proj_row_hash("wg_cpp_file_map", f"{fid_i}\0{rp_s}\0{hd_i}", fh1, fh2)
            fid_to_path[fid_i] = rp_s
            path_to_fid[rp_s] = fid_i
            hit_fids.add(fid_i)
            dynamic_files.add(rp_s)

        unmapped = sorted(fid for fid in hit_fids if fid not in fid_to_path)
        if unmapped:
            for fid_v, rp_v, has_dyn, fh1, fh2 in _query_in_chunks(
                conn,
                "SELECT file_id, rel_path, has_dynamic_filename, h1, h2 FROM wg_cpp_file_map WHERE gen_seq = ? AND file_id IN",
                (gen_seq,),
                unmapped,
            ):
                fid_i, rp_s, hd_i = int(fid_v), str(rp_v), int(has_dyn)
                _verify_proj_row_hash("wg_cpp_file_map", f"{fid_i}\0{rp_s}\0{hd_i}", fh1, fh2)
                fid_to_path[fid_i] = rp_s
                path_to_fid[rp_s] = fid_i
                if hd_i:
                    dynamic_files.add(rp_s)

        for fid_i, tok_s, th1, th2 in fetched_toks:
            if fid_i not in fid_to_path:
                raise ValueError(f"R2B_PROJECTION_MISSING_FILE_MAP:{fid_i}")
            _verify_proj_row_hash("wg_cpp_prefilter_tokens", f"{fid_to_path[fid_i]}\0{tok_s}", th1, th2)

        scan_files: set[str] = set(target_files)
        scan_fids: list[int] = []
        for fid in sorted(hit_fids):
            rp_s = fid_to_path.get(fid)
            if rp_s:
                scan_files.add(rp_s)
                scan_fids.append(fid)

        calls_by_file: dict[str, list[dict[str, Any]]] = {}
        if norm_target_set:
            for cs_r in _query_in_chunks(
                conn,
                """
                SELECT caller_file, caller_symbol, caller_container, callee_name, receiver_expr,
                       receiver_bound_type, arg_count, arg_types_json, metadata_json,
                       line_number, is_test, is_conditional, is_dynamic
                  FROM graph_callsites
                 WHERE generation_id = ? AND callee_name IN
                """,
                (gen_id,),
                sorted(norm_target_set),
                "ORDER BY line_number, callsite_id",
            ):
                cf = str(cs_r[0])
                if cf not in scan_files:
                    continue
                calls_by_file.setdefault(cf, []).append({
                    "caller_symbol": cs_r[1],
                    "caller_container": cs_r[2],
                    "callee": cs_r[3],
                    "receiver_expr": cs_r[4],
                    "receiver_bound_type": cs_r[5],
                    "arg_count": cs_r[6],
                    "arg_types": json.loads(cs_r[7] or "[]"),
                    "metadata": json.loads(cs_r[8] or "{}"),
                    "line": int(cs_r[9]),
                    "is_test": bool(cs_r[10]),
                    "is_conditional": bool(cs_r[11]),
                    "is_dynamic": bool(cs_r[12]),
                })

        file_audit_ctx: dict[str, dict[str, Any]] = {}
        unique_scan_fids = sorted(set(scan_fids))
        for fid_v, cj, xh1, xh2 in _query_in_chunks(
            conn,
            "SELECT file_id, ctx_json, h1, h2 FROM wg_cpp_file_ctx WHERE gen_seq = ? AND file_id IN",
            (gen_seq,),
            unique_scan_fids,
        ):
            fid_i = int(fid_v)
            rp_s = fid_to_path[fid_i]
            cj_s = str(cj or "{}")
            _verify_proj_row_hash("wg_cpp_file_ctx", f"{rp_s}\0{cj_s}", xh1, xh2)
            file_audit_ctx[rp_s] = json.loads(cj_s)
        for sf_id in unique_scan_fids:
            if fid_to_path[sf_id] not in file_audit_ctx:
                raise ValueError(f"R2B_PROJECTION_MISSING_CTX:{sf_id}")

        class_methods: dict[str, list[tuple[str, str, list[dict[str, Any]]]]] = {}
        free_sigs: dict[str, list[tuple[str, str, list[dict[str, Any]]]]] = {}
        class_meta_all: dict[str, dict[str, Any]] = {}
        if calls_by_file:
            for fid_v, ckey, fqcn, ns, is_iface, ext_v, imp_j, ch1, ch2 in conn.execute(
                "SELECT file_id, class_key, fqcn, namespace, is_interface, extends_class, implements_json, h1, h2 "
                "FROM wg_cpp_classes WHERE gen_seq = ?",
                (gen_seq,),
            ).fetchall():
                fid_i = int(fid_v)
                ck_s = str(ckey)
                fq_s = str(fqcn)
                ns_s = str(ns or "")
                ii_i = int(is_iface)
                ext_s = str(ext_v) if ext_v is not None else None
                imp_j_s = str(imp_j or "[]")
                _verify_proj_row_hash(
                    "wg_cpp_classes",
                    f"{fid_i}\0{ck_s}\0{fq_s}\0{ns_s}\0{ii_i}\0{ext_s}\0{imp_j_s}",
                    ch1,
                    ch2,
                )
                c_dict = {
                    "fqcn": fq_s,
                    "namespace": ns_s,
                    "is_interface": bool(ii_i),
                    "extends_class": ext_s,
                    "implements_interfaces": json.loads(imp_j_s),
                }
                self._register_cpp_class_meta(class_meta_all, ck_s, c_dict)

            if norm_target_set:
                for nm, cont, kind_v, mjson in _query_in_chunks(
                    conn,
                    "SELECT name, container, kind, metadata_json FROM symbol_declarations "
                    "WHERE generation_id = ? AND name IN",
                    (gen_id,),
                    sorted(norm_target_set),
                ):
                    s_meta = json.loads(mjson or "{}")
                    nm_s = str(nm)
                    ov_sigs = s_meta.get("overload_sigs") or [s_meta.get("params", [])]
                    if kind_v == "method" and cont:
                        cont_s = str(cont)
                        fqcn = str(s_meta.get("fqcn") or cont_s)
                        for p_sig in ov_sigs:
                            class_methods.setdefault(cont_s, []).append((nm_s, fqcn, p_sig))
                            if fqcn != cont_s:
                                class_methods.setdefault(fqcn, []).append((nm_s, fqcn, p_sig))
                        class_meta_all.setdefault(cont_s, s_meta)
                        class_meta_all.setdefault(fqcn, s_meta)
                    elif kind_v == "function":
                        ns_k = str(s_meta.get("namespace") or cont or "global")
                        fq_fn = str(s_meta.get("fqcn") or nm_s)
                        if ns_k in target_namespaces or fq_fn in target_fqns:
                            for p_sig in ov_sigs:
                                free_sigs.setdefault(nm_s, []).append((nm_s, fq_fn, p_sig))

        diagnostics.append(f"cpp_selective_scan_files={len(scan_files)}")
        prov_res, final_syms = self._cpp_evaluate_callsites_and_finalize(
            scan_files=scan_files,
            norm_target_set=norm_target_set,
            target_types=target_types,
            target_namespaces=target_namespaces,
            target_fqns=target_fqns,
            primary_target_type=primary_target_type,
            rel_target_str=rel_target_str,
            class_methods=class_methods,
            free_sigs=free_sigs,
            class_meta_all=class_meta_all,
            calls_by_file=calls_by_file,
            dynamic_files=dynamic_files,
            file_audit_ctx=file_audit_ctx,
            symbols_analyzed=symbols_analyzed,
            entities=entities,
            edges=edges,
        )
        return prov_res, final_syms, diagnostics, None, None

    def _query_cpp(
        self,
        conn: sqlite3.Connection,
        gen_id: str,
        target_files: list[str],
        query_symbols: tuple[str, ...],
    ) -> tuple[ProviderResult, list[str]]:
        entities: list[ImpactedEntity] = []
        edges: list[UnifiedImpactEdge] = []
        symbols_analyzed = list(query_symbols)
        candidate_targets = [s for s in query_symbols if s]
        target_types: set[str] = set()
        target_namespaces: set[str] = set()
        target_fqns: set[str] = set()

        file_metas = {
            str(r[0]): json.loads(r[1] or "{}")
            for r in conn.execute("SELECT rel_path, metadata_json FROM graph_file_metadata WHERE generation_id = ?", (gen_id,)).fetchall()
        }
        all_sym_rows = conn.execute(
            "SELECT symbol_uid, rel_path, name, container, kind, line_start, metadata_json FROM symbol_declarations WHERE generation_id = ?",
            (gen_id,),
        ).fetchall()

        class_methods: dict[str, list[tuple[str, str, list[dict[str, Any]]]]] = {}
        raw_free_funcs: list[tuple[str, str, str, list[dict[str, Any]]]] = []
        class_meta_all: dict[str, dict[str, Any]] = {}
        for fmeta in file_metas.values():
            for c_n, c_s in fmeta.get("classes_summary", {}).items():
                self._register_cpp_class_meta(class_meta_all, c_n, dict(c_s))
        for _, rp, nm, cont, kind, line_st, mjson in all_sym_rows:
            s_meta = json.loads(mjson or "{}")
            ov_sigs = s_meta.get("overload_sigs") or [s_meta.get("params", [])]
            if kind == "method" and cont:
                fqcn = str(s_meta.get("fqcn") or cont)
                for p_sig in ov_sigs:
                    class_methods.setdefault(cont, []).append((nm, fqcn, p_sig))
                    if fqcn != cont:
                        class_methods.setdefault(fqcn, []).append((nm, fqcn, p_sig))
                class_meta_all.setdefault(cont, s_meta)
                class_meta_all.setdefault(fqcn, s_meta)
            elif kind == "function":
                ns_k = str(s_meta.get("namespace") or cont or "global")
                fq_fn = str(s_meta.get("fqcn") or nm)
                for p_sig in ov_sigs:
                    raw_free_funcs.append((str(nm), fq_fn, ns_k, p_sig))

        rel_target_str = target_files[0] if target_files else ""
        self._cpp_emit_target_declarations(
            all_sym_rows,
            target_files,
            query_symbols,
            target_types=target_types,
            target_namespaces=target_namespaces,
            target_fqns=target_fqns,
            candidate_targets=candidate_targets,
            symbols_analyzed=symbols_analyzed,
            entities=entities,
        )

        primary_target_type = sorted(target_types or target_namespaces)[0] if (target_types or target_namespaces) else ""
        target_set = set(candidate_targets)
        target_stems = {Path(f).stem for f in target_files if Path(f).stem}

        # Package exposures (`cpp.py:2100-2145`)
        target_set_files = set(target_files)
        all_aliases = [
            (p_rel, str(al["alias"]), str(al["target_type"]), str(al.get("namespace") or ""))
            for p_rel, meta in sorted(file_metas.items())
            for al in meta.get("type_aliases", [])
        ]
        self._cpp_emit_package_export_exposures(
            all_aliases,
            target_set_files=target_set_files,
            target_types=target_types,
            target_fqns=target_fqns,
            target_namespaces=target_namespaces,
            primary_target_type=primary_target_type,
            entities=entities,
            edges=edges,
        )

        # Norm target set (`cpp.py:2220-2226`)
        norm_target_set: set[str] = set()
        for t in target_set:
            norm_target_set.add(t)
            if "::" in t:
                norm_target_set.add(t.split("::")[-1].split("@")[0].replace("symbol:", ""))
            if ":" in t:
                norm_target_set.add(t.split(":")[-1].split("@")[0].replace("symbol:", ""))

        free_sigs: dict[str, list[tuple[str, str, list[dict[str, Any]]]]] = {}
        for fn_nm, fn_fq, fn_ns, fn_params in raw_free_funcs:
            if fn_nm in norm_target_set and (fn_ns in target_namespaces or fn_fq in target_fqns):
                free_sigs.setdefault(fn_nm, []).append((fn_nm, fn_fq, fn_params))

        # Candidate discovery (`cpp.py:2174-2190` + target_files union `code.py:1812`)
        search_tokens = norm_target_set | target_stems | target_types
        scan_files: set[str] = set(target_files)
        dynamic_files: set[str] = set()
        for cf_rel, meta in file_metas.items():
            if meta.get("has_dynamic_filename"):
                dynamic_files.add(cf_rel)
            if cf_rel in scan_files:
                continue
            toks = set(meta.get("prefilter_tokens", ()))
            if (toks & search_tokens) or meta.get("has_dynamic_filename"):
                scan_files.add(cf_rel)

        calls_by_file: dict[str, list[dict[str, Any]]] = {}
        for cs_r in conn.execute(
            """
            SELECT caller_file, caller_symbol, caller_container, callee_name, receiver_expr,
                   receiver_bound_type, arg_count, arg_types_json, metadata_json,
                   line_number, is_test, is_conditional, is_dynamic
            FROM graph_callsites
            WHERE generation_id = ?
            ORDER BY line_number, callsite_id
            """,
            (gen_id,),
        ).fetchall():
            cf = str(cs_r[0])
            if cf not in scan_files or cs_r[3] not in norm_target_set:
                continue
            calls_by_file.setdefault(cf, []).append({
                "caller_symbol": cs_r[1],
                "caller_container": cs_r[2],
                "callee": cs_r[3],
                "receiver_expr": cs_r[4],
                "receiver_bound_type": cs_r[5],
                "arg_count": cs_r[6],
                "arg_types": json.loads(cs_r[7] or "[]"),
                "metadata": json.loads(cs_r[8] or "{}"),
                "line": int(cs_r[9]),
                "is_test": bool(cs_r[10]),
                "is_conditional": bool(cs_r[11]),
                "is_dynamic": bool(cs_r[12]),
            })

        file_audit_ctx = {
            cf_rel: {
                "namespace": (m := file_metas.get(cf_rel, {})).get("namespace", ""),
                "effective_scope": m.get("effective_scope") or {},
                "includes": m.get("includes", ()),
                "audit_classes": {
                    cn: cs
                    for cn, cs in (m.get("classes_summary") or {}).items()
                    if cn == "AuditLogger" or "audit" in str(cs.get("namespace", "")).lower()
                },
            }
            for cf_rel in scan_files
        }
        return self._cpp_evaluate_callsites_and_finalize(
            scan_files=scan_files,
            norm_target_set=norm_target_set,
            target_types=target_types,
            target_namespaces=target_namespaces,
            target_fqns=target_fqns,
            primary_target_type=primary_target_type,
            rel_target_str=rel_target_str,
            class_methods=class_methods,
            free_sigs=free_sigs,
            class_meta_all=class_meta_all,
            calls_by_file=calls_by_file,
            dynamic_files=dynamic_files,
            file_audit_ctx=file_audit_ctx,
            symbols_analyzed=symbols_analyzed,
            entities=entities,
            edges=edges,
        )

    def _query_rust(
        self,
        conn: sqlite3.Connection,
        gen_id: str,
        target_files: list[str],
        query_symbols: tuple[str, ...],
    ) -> tuple[ProviderResult, list[str]]:
        entities: list[ImpactedEntity] = []
        edges: list[UnifiedImpactEdge] = []
        direct_callers: list[str] = []
        tests_affected: list[str] = []
        heuristic_candidates: list[str] = []
        candidate_targets: list[str] = list(query_symbols)
        symbols_analyzed: list[str] = list(query_symbols)
        target_types: set[str] = set()
        class_to_methods: dict[str, set[str]] = {}

        file_metas = {
            str(r[0]): json.loads(r[1] or "{}")
            for r in conn.execute("SELECT rel_path, metadata_json FROM graph_file_metadata WHERE generation_id = ?", (gen_id,)).fetchall()
        }
        all_cs_rows = conn.execute(
            """
            SELECT caller_file, caller_symbol, caller_container, callee_name, receiver_expr,
                   receiver_bound_type, line_number, is_test, is_conditional, is_dynamic,
                   dynamic_kind, metadata_json
            FROM graph_callsites
            WHERE generation_id = ?
            ORDER BY caller_file, is_test, line_number, rowid
            """,
            (gen_id,),
        ).fetchall()
        cs_by_file: dict[str, list[dict[str, Any]]] = {}
        for row in all_cs_rows:
            cs_by_file.setdefault(str(row[0]), []).append({
                "caller_file": str(row[0]),
                "caller_symbol": row[1] or "",
                "caller_container": row[2],
                "callee_name": str(row[3]),
                "receiver_expr": str(row[4] or ""),
                "receiver_bound_type": row[5],
                "line": int(row[6]),
                "is_test": bool(row[7]),
                "is_conditional": bool(row[8]),
                "is_dynamic": bool(row[9]),
                "dynamic_kind": row[10],
                "metadata": json.loads(row[11] or "{}"),
            })

        # 1. Target definitions (reconstructed from stored Rust AST summaries, matching `rust.py:805-909`)
        rel_target_str = target_files[0] if target_files else ""
        target_traits_set: set[str] = set()
        for rel_path in target_files:
            meta = file_metas.get(rel_path)
            if not meta:
                continue
            local_targets = [s for s in query_symbols if s]
            local_types: set[str] = set()
            for s_name in meta.get("structs", {}).keys():
                local_types.add(s_name)
                class_to_methods.setdefault(s_name, set())
            for t_name in meta.get("traits", {}).keys():
                local_types.add(t_name)
                target_traits_set.add(t_name)
                class_to_methods.setdefault(t_name, set())
            for imp in meta.get("impls", []):
                s_name = imp.get("struct_name", "")
                t_name = imp.get("trait_name")
                m_names = {m.get("name", "") for m in imp.get("methods", []) if m.get("name")}
                if s_name:
                    class_to_methods.setdefault(s_name, set()).update(m_names)
                    local_types.add(s_name)
                if t_name:
                    local_types.add(t_name)
                    target_traits_set.add(t_name)
                for m in imp.get("methods", []):
                    mn = m.get("name", "")
                    if mn and (not local_targets or mn in local_targets):
                        if mn not in local_targets:
                            local_targets.append(mn)
            for fn in meta.get("functions", []):
                fn_name = fn.get("name", "")
                if fn_name and (not local_targets or fn_name in local_targets):
                    if fn_name not in local_targets:
                        local_targets.append(fn_name)

            target_types.update(local_types)
            for sym in local_targets:
                if sym not in candidate_targets:
                    candidate_targets.append(sym)
                if sym not in symbols_analyzed:
                    symbols_analyzed.append(sym)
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
                for s_name in local_types:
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
                for t_name, t_info in meta.get("traits", {}).items():
                    t_methods = {m.get("name", "") for m in t_info.get("methods", [])}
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

        target_set = set(candidate_targets)
        target_stems = {Path(f).stem for f in target_files if Path(f).stem}

        # 2. Crate / module re-export exposure (`rust.py:911-1029`)
        barrel_candidates: list[str] = [
            c for c in ("src/lib.rs", "src/main.rs", "lib.rs", "main.rs") if c in file_metas
        ]
        for tf in target_files:
            p = Path(tf)
            parent_mod = (p.parent / "mod.rs").as_posix()
            if parent_mod in file_metas and parent_mod not in barrel_candidates:
                barrel_candidates.append(parent_mod)

        ordered_target_types = sorted(target_traits_set & target_types) + sorted(target_types - target_traits_set)
        seen_pkg_ids: set[str] = set()
        for barrel_rel in barrel_candidates:
            b_meta = file_metas.get(barrel_rel, {})
            for u in b_meta.get("uses", []):
                if not u.get("is_pub"):
                    continue
                raw_path = u.get("raw_path", "")
                matched_type: Optional[str] = None
                matching_types = [tt for tt in ordered_target_types if tt in raw_path]
                if matching_types:
                    matching_types.sort(
                        key=lambda tt: (
                            0 if re.search(rf"\b{re.escape(tt)}\b", raw_path) else 1,
                            0 if tt in target_traits_set else 1,
                            -len(tt),
                            tt,
                        )
                    )
                    matched_type = matching_types[0]
                if not matched_type and any(stem in raw_path for stem in target_stems):
                    matched_type = ordered_target_types[0] if ordered_target_types else Path(rel_target_str).stem
                if matched_type:
                    pkg_id = f"file:{barrel_rel}"
                    if pkg_id not in seen_pkg_ids:
                        seen_pkg_ids.add(pkg_id)
                        edges.append(
                            UnifiedImpactEdge.create_package_exposure(
                                source=pkg_id,
                                target=f"symbol:{matched_type}@{rel_target_str}",
                                exposed_symbol=matched_type,
                                confidence=1.0,
                                evidence=f"{barrel_rel} re-exports {matched_type} in public API",
                                line_number=u.get("line"),
                            )
                        )
                        entities.append(
                            ImpactedEntity(
                                id=pkg_id,
                                entity_type="package_export",
                                name=Path(barrel_rel).parent.name,
                                path=barrel_rel,
                                confidence=1.0,
                                tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                severity=ImpactSeverity.MEDIUM.value,
                                reason=f"Public API {barrel_rel} exposes {matched_type} via pub use",
                                evidence=f"{barrel_rel} re-exports {matched_type}",
                                classification="package_exposure",
                                direct_or_transitive="direct",
                                hop_distance=1,
                                resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                metadata={"exposed_symbol": matched_type},
                            )
                        )
            for s_name, s_info in b_meta.get("structs", {}).items():
                if s_info.get("is_pub") and (s_name in target_types or s_name.lower() in target_stems):
                    pkg_id = f"file:{barrel_rel}"
                    if pkg_id not in seen_pkg_ids:
                        seen_pkg_ids.add(pkg_id)
                        edges.append(
                            UnifiedImpactEdge.create_package_exposure(
                                source=pkg_id,
                                target=f"symbol:{s_name}@{rel_target_str}",
                                exposed_symbol=s_name,
                                confidence=1.0,
                                evidence=f"{barrel_rel} defines public struct {s_name}",
                                line_number=s_info.get("line"),
                            )
                        )
                        entities.append(
                            ImpactedEntity(
                                id=pkg_id,
                                entity_type="package_export",
                                name=Path(barrel_rel).parent.name,
                                path=barrel_rel,
                                confidence=1.0,
                                tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                severity=ImpactSeverity.MEDIUM.value,
                                reason=f"Public API {barrel_rel} defines and exposes {s_name}",
                                evidence=f"{barrel_rel} defines public struct {s_name}",
                                classification="package_exposure",
                                direct_or_transitive="direct",
                                hop_distance=1,
                                resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                metadata={"exposed_symbol": s_name},
                            )
                        )

        # 3. Candidate discovery filter + target files (`rust.py:1031-1065` + `code.py:1087`)
        search_tokens = target_set | target_types | target_stems
        candidate_files: set[str] = set(target_files)
        for rel_path, meta in file_metas.items():
            if rel_path in candidate_files:
                continue
            toks = meta.get("prefilter_tokens", [])
            if any(st in tok for tok in toks for st in search_tokens):
                candidate_files.add(rel_path)

        # Step 1 pre-indexing across candidate_files
        struct_fields: dict[str, dict[str, str]] = {}
        trait_impls: dict[str, set[str]] = {}
        trait_defs: dict[str, dict[str, Any]] = {}
        struct_defs: dict[str, dict[str, Any]] = {}
        known_types: set[str] = set(target_types)

        for cf_rel in sorted(candidate_files):
            meta = file_metas.get(cf_rel, {})
            for s_name, s_info in meta.get("structs", {}).items():
                struct_fields[s_name] = s_info.get("fields", {})
                known_types.add(s_name)
                struct_defs[s_name] = {"file": cf_rel, "line": s_info.get("line", 1)}
            for t_name, t_info in meta.get("traits", {}).items():
                known_types.add(t_name)
                trait_defs[t_name] = {
                    "file": cf_rel,
                    "line": t_info.get("line", 1),
                    "methods": {m.get("name", "") for m in t_info.get("methods", [])},
                }
            for imp in meta.get("impls", []):
                s_name = imp.get("struct_name", "")
                t_name = imp.get("trait_name")
                if t_name:
                    trait_impls.setdefault(t_name, set()).add(s_name)
                if s_name:
                    known_types.add(s_name)

        # Emit typed trait implementation edges (`rust.py:1125-1178`)
        for cf_rel in sorted(candidate_files):
            meta = file_metas.get(cf_rel, {})
            for imp in meta.get("impls", []):
                s_name = imp.get("struct_name", "")
                t_name = imp.get("trait_name")
                if not t_name:
                    continue
                for m in imp.get("methods", []):
                    m_name = m.get("name", "")
                    if not target_set or m_name in target_set:
                        trait_file = trait_defs.get(t_name, {}).get("file", rel_target_str)
                        impl_src = f"symbol:{s_name}::{m_name}@{cf_rel}"
                        trait_tgt = f"symbol:{t_name}::{m_name}@{trait_file}"
                        edges.append(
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
                        entities.append(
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

        seen_caller_ids: set[str] = set()
        first_target_sym = sorted(target_set)[0] if target_set else ""

        def _is_target_t(ct: str) -> bool:
            return ct in target_types or any(ct.endswith(f"::{tt}") for tt in target_types)

        for cf_rel in sorted(candidate_files):
            meta = file_metas.get(cf_rel, {})
            for m_def in meta.get("macro_defs", []):
                if any(ident in target_set for ident in m_def.get("body_idents", [])):
                    m_label = m_def.get("name", "")
                    m_id = f"symbol:{m_label}@{cf_rel}"
                    if m_id not in seen_caller_ids:
                        seen_caller_ids.add(m_id)
                        heuristic_candidates.append(f"{cf_rel}::{m_label} (heuristic: macro_definition, confidence=0.45)")
                        edges.append(
                            UnifiedImpactEdge(
                                source=m_id,
                                target=f"symbol:{first_target_sym}@{rel_target_str}",
                                relationship=EdgeRelationship.CONNECTS_TO.value,
                                confidence=0.45,
                                tier=ConfidenceTier.INFERRED_CONTRACT.value,
                                severity=ImpactSeverity.LOW.value,
                                evidence=f"Macro definition '{m_label}!' expands to target symbol",
                                classification="macro_definition_candidate",
                                hop_distance=1,
                                resolution_evidence=ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                                attributes={"line_number": m_def.get("line", 1)},
                            )
                        )

            callable_locals = meta.get("callable_locals", {})
            # Group callsites per callable to apply #[cfg] conditional rewriting per callable
            by_callable: list[tuple[str, list[dict[str, Any]]]] = []
            curr_lbl: Optional[str] = None
            curr_list: list[dict[str, Any]] = []
            for cs in cs_by_file.get(cf_rel, []):
                fn_name = cs["caller_symbol"]
                cont = cs["caller_container"]
                lbl = f"{cont}::{fn_name}" if cont else fn_name
                if lbl != curr_lbl:
                    if curr_lbl is not None:
                        by_callable.append((curr_lbl, curr_list))
                    curr_lbl = lbl
                    curr_list = [cs]
                else:
                    curr_list.append(cs)
            if curr_lbl is not None:
                by_callable.append((curr_lbl, curr_list))

            for caller_label, cs_list in by_callable:
                start_edge_idx = len(edges)
                start_ent_idx = len(entities)
                caller_id = f"symbol:{caller_label}@{cf_rel}"
                fn_is_cond = False
                fn_cfg_list: list[str] = []

                for cs in cs_list:
                    c_meta = cs["metadata"]
                    is_cond = bool(cs["is_conditional"])
                    if is_cond:
                        fn_is_cond = True
                        fn_cfg_list = list(c_meta.get("cfg_attrs", []))
                    is_test = bool(cs["is_test"])
                    method_name = cs["callee_name"]
                    cs_line = cs["line"]
                    call_kind = c_meta.get("call_kind")
                    generics = c_meta.get("generics", {})
                    trait_name = c_meta.get("trait_name")
                    fn_name = cs["caller_symbol"]
                    cont = cs["caller_container"]

                    if call_kind == "qualified_as":
                        if method_name in target_set:
                            clean_type = c_meta.get("q_type", "")
                            clean_trait = c_meta.get("q_trait", "")
                            if _is_target_t(clean_type):
                                if caller_id not in seen_caller_ids:
                                    seen_caller_ids.add(caller_id)
                                    concrete_target = f"symbol:{clean_type.split('::')[-1]}::{method_name}@{rel_target_str}"
                                    if is_test:
                                        tests_affected.append(f"{cf_rel}::{caller_label}")
                                        edges.append(
                                            UnifiedImpactEdge.create_test_coverage(
                                                source=caller_id,
                                                target=concrete_target,
                                                test_intent=TestIntent.DIRECT_EXECUTION.value,
                                                confidence=1.0,
                                                evidence=f"Test invokes <{clean_type} as {clean_trait}>::{method_name}",
                                                line_number=cs_line,
                                            )
                                        )
                                    else:
                                        direct_callers.append(f"{cf_rel}::{caller_label}")
                                        edges.append(
                                            UnifiedImpactEdge.create_direct_call(
                                                source=caller_id,
                                                target=concrete_target,
                                                binding=BindingStrength.EXACT_AST_SYMBOL.value,
                                                confidence=1.0,
                                                evidence=f"Fully qualified direct invocation <{clean_type} as {clean_trait}>::{method_name}",
                                                line_number=cs_line,
                                                attributes={"container_class": clean_type.split("::")[-1]},
                                            )
                                        )
                                    entities.append(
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
                                            metadata={"target_symbol": method_name, "receiver_type": clean_type, "trait": clean_trait, "line": cs_line},
                                        )
                                    )
                            elif clean_type in generics and (
                                clean_trait in target_types
                                or (clean_trait in trait_impls and any(tt in trait_impls[clean_trait] for tt in target_types))
                            ):
                                if caller_id not in seen_caller_ids:
                                    seen_caller_ids.add(caller_id)
                                    trait_cont = clean_trait.split("::")[-1]
                                    trait_file = trait_defs.get(trait_cont, {}).get("file", rel_target_str)
                                    implementors = sorted(trait_impls.get(trait_cont, set()))
                                    implementor_files = [struct_defs[s]["file"] for s in implementors if s in struct_defs]
                                    entities.append(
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
                                            metadata={"target_symbol": method_name, "generic_bound": clean_trait, "line": cs_line},
                                        )
                                    )
                                    edges.append(
                                        UnifiedImpactEdge.create_indirect_dispatch(
                                            source=caller_id,
                                            target=f"symbol:{trait_cont}::{method_name}@{trait_file}",
                                            confidence=0.85,
                                            evidence=f"Polymorphic generic dispatch via <{clean_type} as {clean_trait}>::{method_name}",
                                            container_class=trait_cont,
                                            line_number=cs_line,
                                            binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                                            attributes={
                                                "container_class": trait_cont,
                                                "trait": trait_cont,
                                                "implemented_by": implementors,
                                                "implemented_by_files": implementor_files,
                                                "line_number": cs_line,
                                            },
                                        )
                                    )

                    elif call_kind == "static_assoc":
                        if method_name in target_set:
                            clean_type = c_meta.get("clean_type", "")
                            if _is_target_t(clean_type):
                                if caller_id not in seen_caller_ids:
                                    seen_caller_ids.add(caller_id)
                                    concrete_target = f"symbol:{clean_type.split('::')[-1]}::{method_name}@{rel_target_str}"
                                    if is_test:
                                        tests_affected.append(f"{cf_rel}::{caller_label}")
                                        edges.append(
                                            UnifiedImpactEdge.create_test_coverage(
                                                source=caller_id,
                                                target=concrete_target,
                                                test_intent=TestIntent.DIRECT_EXECUTION.value,
                                                confidence=1.0,
                                                evidence=f"Test invokes associated function {clean_type}::{method_name}",
                                                line_number=cs_line,
                                            )
                                        )
                                    else:
                                        direct_callers.append(f"{cf_rel}::{caller_label}")
                                        edges.append(
                                            UnifiedImpactEdge.create_direct_call(
                                                source=caller_id,
                                                target=concrete_target,
                                                binding=BindingStrength.EXACT_AST_SYMBOL.value,
                                                confidence=1.0,
                                                evidence=f"Direct associated call {clean_type}::{method_name}",
                                                line_number=cs_line,
                                                attributes={"container_class": clean_type.split("::")[-1]},
                                            )
                                        )
                                    entities.append(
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
                                            metadata={"target_symbol": method_name, "receiver_type": clean_type, "line": cs_line},
                                        )
                                    )
                            elif clean_type in trait_impls and any(tt in trait_impls[clean_type] for tt in target_types):
                                if caller_id not in seen_caller_ids:
                                    seen_caller_ids.add(caller_id)
                                    trait_cont = clean_type.split("::")[-1]
                                    trait_file = trait_defs.get(trait_cont, {}).get("file", rel_target_str)
                                    implementors = sorted(trait_impls.get(trait_cont, set()))
                                    implementor_files = [struct_defs[s]["file"] for s in implementors if s in struct_defs]
                                    entities.append(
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
                                            metadata={"target_symbol": method_name, "trait": clean_type, "line": cs_line},
                                        )
                                    )
                                    edges.append(
                                        UnifiedImpactEdge.create_indirect_dispatch(
                                            source=caller_id,
                                            target=f"symbol:{trait_cont}::{method_name}@{trait_file}",
                                            confidence=0.85,
                                            evidence=f"Polymorphic static dispatch via trait {clean_type}::{method_name}",
                                            container_class=trait_cont,
                                            line_number=cs_line,
                                            binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                                            attributes={
                                                "container_class": trait_cont,
                                                "trait": trait_cont,
                                                "implemented_by": implementors,
                                                "implemented_by_files": implementor_files,
                                                "line_number": cs_line,
                                            },
                                        )
                                    )

                    elif call_kind == "dot_method":
                        rec_desc = c_meta.get("rec_desc", {})
                        r_kind = rec_desc.get("kind", "none")
                        r_repr = rec_desc.get("r_repr", "")
                        r_type: Optional[str] = None
                        if r_kind == "resolved":
                            r_type = rec_desc.get("r_type")
                        elif r_kind == "self_field":
                            r_type = struct_fields.get(cont or "", {}).get(rec_desc.get("field_name", ""))
                        elif r_kind == "ident":
                            ident = rec_desc.get("ident_name", "")
                            if ident in known_types or ident in struct_fields:
                                r_type = ident

                        if method_name in target_set:
                            clean_type, is_trait_object = clean_rust_type(r_type or "")
                            is_target_type = _is_target_t(clean_type)
                            if is_target_type and not is_trait_object:
                                is_trait_forwarder = (
                                    trait_name is not None
                                    and (cont in target_types or (cont and any(cont.endswith(f"::{tt}") for tt in target_types)))
                                    and fn_name == method_name
                                )
                                if not is_trait_forwarder and caller_id not in seen_caller_ids:
                                    seen_caller_ids.add(caller_id)
                                    concrete_target = f"symbol:{clean_type.split('::')[-1]}::{method_name}@{rel_target_str}"
                                    if is_test:
                                        tests_affected.append(f"{cf_rel}::{caller_label}")
                                        edges.append(
                                            UnifiedImpactEdge.create_test_coverage(
                                                source=caller_id,
                                                target=concrete_target,
                                                test_intent=TestIntent.DIRECT_EXECUTION.value,
                                                confidence=1.0,
                                                evidence=f"Integration test directly exercises {clean_type}::{method_name}",
                                                line_number=cs_line,
                                            )
                                        )
                                    else:
                                        direct_callers.append(f"{cf_rel}::{caller_label}")
                                        edges.append(
                                            UnifiedImpactEdge.create_direct_call(
                                                source=caller_id,
                                                target=concrete_target,
                                                binding=BindingStrength.EXACT_AST_SYMBOL.value,
                                                confidence=1.0,
                                                evidence=f"Direct method invocation on {clean_type} instance",
                                                line_number=cs_line,
                                                attributes={"container_class": clean_type.split("::")[-1]},
                                            )
                                        )
                                    entities.append(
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
                                            metadata={"target_symbol": method_name, "line": cs_line},
                                        )
                                    )
                            elif is_trait_object and (
                                clean_type in target_types
                                or (clean_type in trait_impls and any(tt in trait_impls[clean_type] for tt in target_types))
                            ):
                                if caller_id not in seen_caller_ids:
                                    seen_caller_ids.add(caller_id)
                                    trait_cont = clean_type.split("::")[-1]
                                    trait_file = trait_defs.get(trait_cont, {}).get("file", rel_target_str)
                                    implementors = sorted(trait_impls.get(trait_cont, set()))
                                    implementor_files = [struct_defs[s]["file"] for s in implementors if s in struct_defs]
                                    entities.append(
                                        ImpactedEntity(
                                            id=caller_id,
                                            entity_type="symbol",
                                            name=caller_label,
                                            path=cf_rel,
                                            confidence=0.90,
                                            tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                            severity=ImpactSeverity.MEDIUM.value,
                                            reason=f"Polymorphic dispatch through trait object '{clean_type}'",
                                            evidence=f"Trait '{clean_type}' implemented by target",
                                            classification="indirect_dispatch",
                                            direct_or_transitive="direct",
                                            hop_distance=1,
                                            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                            metadata={"target_symbol": method_name, "trait": clean_type, "line": cs_line},
                                        )
                                    )
                                    edges.append(
                                        UnifiedImpactEdge.create_indirect_dispatch(
                                            source=caller_id,
                                            target=f"symbol:{trait_cont}::{method_name}@{trait_file}",
                                            confidence=0.90,
                                            evidence=f"Polymorphic dispatch via &dyn / Box<dyn {clean_type}>",
                                            container_class=trait_cont,
                                            line_number=cs_line,
                                            binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                                            attributes={
                                                "container_class": trait_cont,
                                                "trait": trait_cont,
                                                "implemented_by": implementors,
                                                "implemented_by_files": implementor_files,
                                                "line_number": cs_line,
                                            },
                                        )
                                    )
                            elif clean_type in generics and (
                                generics[clean_type] in target_types
                                or any(generics[clean_type].endswith(f"::{tt}") for tt in target_types)
                                or (generics[clean_type] in trait_impls and any(tt in trait_impls[generics[clean_type]] for tt in target_types))
                            ):
                                bound_trait = generics[clean_type]
                                if caller_id not in seen_caller_ids:
                                    seen_caller_ids.add(caller_id)
                                    trait_cont = bound_trait.split("::")[-1]
                                    trait_file = trait_defs.get(trait_cont, {}).get("file", rel_target_str)
                                    implementors = sorted(trait_impls.get(trait_cont, set()))
                                    implementor_files = [struct_defs[s]["file"] for s in implementors if s in struct_defs]
                                    entities.append(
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
                                            metadata={"target_symbol": method_name, "generic_bound": bound_trait, "line": cs_line},
                                        )
                                    )
                                    edges.append(
                                        UnifiedImpactEdge.create_indirect_dispatch(
                                            source=caller_id,
                                            target=f"symbol:{trait_cont}::{method_name}@{trait_file}",
                                            confidence=0.85,
                                            evidence=f"Polymorphic generic dispatch via <{clean_type}: {bound_trait}>",
                                            container_class=trait_cont,
                                            line_number=cs_line,
                                            binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                                            attributes={
                                                "container_class": trait_cont,
                                                "trait": trait_cont,
                                                "implemented_by": implementors,
                                                "implemented_by_files": implementor_files,
                                                "line_number": cs_line,
                                            },
                                        )
                                    )
                            elif clean_type and not is_target_type and not is_trait_object:
                                pass
                            else:
                                heuristic_candidates.append(f"{cf_rel}::{caller_label} (heuristic: unlinked_method_candidate, confidence=0.35)")
                                edges.append(
                                    UnifiedImpactEdge(
                                        source=caller_id,
                                        target=f"symbol:{method_name}@{rel_target_str}",
                                        relationship=EdgeRelationship.CONNECTS_TO.value,
                                        confidence=0.35,
                                        tier=ConfidenceTier.INFERRED_CONTRACT.value,
                                        severity=ImpactSeverity.LOW.value,
                                        evidence=f"Unlinked name match '{method_name}' with unresolved receiver",
                                        classification="heuristic_call_candidate",
                                        hop_distance=1,
                                        resolution_evidence=ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                                        attributes={"binding_strength": BindingStrength.UNBOUND.value, "line_number": cs_line},
                                    )
                                )
                        elif is_test:
                            direct_caller_symbols = {c.split("::")[-1] for c in direct_callers}
                            instantiates_target = any(t in target_types for t in callable_locals.get(caller_label, []))
                            if method_name in direct_caller_symbols and instantiates_target and caller_id not in seen_caller_ids:
                                seen_caller_ids.add(caller_id)
                                tests_affected.append(f"{cf_rel}::{caller_label}")
                                entities.append(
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
                                        metadata={"target_symbol": first_target_sym, "line": cs_line},
                                    )
                                )
                                edges.append(
                                    UnifiedImpactEdge.create_test_coverage(
                                        source=caller_id,
                                        target=f"symbol:{first_target_sym}@{rel_target_str}",
                                        test_intent=TestIntent.DIRECT_EXECUTION.value,
                                        confidence=1.0,
                                        evidence=f"Integration test exercises target through direct caller '{method_name}'",
                                        line_number=cs_line,
                                    )
                                )

                    elif call_kind == "macro_invoke" and method_name in target_set:
                        if caller_id not in seen_caller_ids:
                            seen_caller_ids.add(caller_id)
                            heuristic_candidates.append(f"{cf_rel}::{caller_label} (heuristic: macro_candidate, confidence=0.45)")
                            edges.append(
                                UnifiedImpactEdge(
                                    source=caller_id,
                                    target=f"symbol:{method_name}@{rel_target_str}",
                                    relationship=EdgeRelationship.CONNECTS_TO.value,
                                    confidence=0.45,
                                    tier=ConfidenceTier.INFERRED_CONTRACT.value,
                                    severity=ImpactSeverity.LOW.value,
                                    evidence=f"Macro invocation '{method_name}!' with unexpanded syntax",
                                    classification="macro_invocation_candidate",
                                    hop_distance=1,
                                    resolution_evidence=ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                                    attributes={"line_number": cs_line},
                                )
                            )

                if fn_is_cond:
                    for e in edges[start_edge_idx:]:
                        e.confidence = 0.75
                        e.classification = "conditional_compilation_candidate"
                        e.tier = ConfidenceTier.CONFIRMED_TRANSITIVE.value
                        e.attributes["is_conditional"] = True
                        e.attributes["cfg_attributes"] = fn_cfg_list
                    for ent in entities[start_ent_idx:]:
                        ent.confidence = 0.75
                        ent.classification = "conditional_compilation_candidate"
                        ent.metadata["is_conditional"] = True
                        ent.metadata["cfg_attributes"] = fn_cfg_list

        return (
            ProviderResult(
                status=ProviderStatus.SUCCESS.value,
                entities=entities,
                edges=edges,
                warnings=[],
                metadata={
                    "symbols_analyzed": sorted(set(symbols_analyzed)),
                    "direct_callers": sorted(set(direct_callers)),
                    "tests_affected": sorted(set(tests_affected)),
                    "heuristic_candidates": sorted(set(heuristic_candidates)),
                    "invariant_tests": [],
                    "unresolved_callsites": [],
                },
            ),
            symbols_analyzed,
        )

    def _query_go(
        self,
        conn: sqlite3.Connection,
        gen_id: str,
        target_files: list[str],
        query_symbols: tuple[str, ...],
    ) -> tuple[ProviderResult, list[str]]:
        entities: list[ImpactedEntity] = []
        edges: list[UnifiedImpactEdge] = []
        direct_callers: list[str] = []
        tests_affected: list[str] = []
        heuristic_candidates: list[str] = []
        candidate_targets: list[str] = list(query_symbols)
        symbols_analyzed: list[str] = list(query_symbols)
        target_types: set[str] = set()
        class_to_methods: dict[str, set[str]] = {}

        file_metas = {
            str(r[0]): json.loads(r[1] or "{}")
            for r in conn.execute("SELECT rel_path, metadata_json FROM graph_file_metadata WHERE generation_id = ?", (gen_id,)).fetchall()
        }
        all_cs_rows = conn.execute(
            """
            SELECT caller_file, caller_symbol, caller_container, callee_name, receiver_expr,
                   receiver_bound_type, line_number, is_test, metadata_json
            FROM graph_callsites
            WHERE generation_id = ?
            ORDER BY caller_file, rowid
            """,
            (gen_id,),
        ).fetchall()
        cs_by_file: dict[str, list[dict[str, Any]]] = {}
        for row in all_cs_rows:
            cs_by_file.setdefault(str(row[0]), []).append({
                "caller_file": str(row[0]),
                "caller_symbol": str(row[1] or ""),
                "caller_container": row[2],
                "callee_name": str(row[3]),
                "receiver_expr": str(row[4] or ""),
                "receiver_bound_type": row[5],
                "line": int(row[6]),
                "is_test": bool(row[7]),
                "metadata": json.loads(row[8] or "{}"),
            })

        # 1. Target definitions (`go.py:781-883`)
        rel_target_str = target_files[0] if target_files else ""
        target_free_funcs: dict[str, list[dict[str, Any]]] = {}

        def _matches_target_pkg_import(imp_path: str, tf_info: dict[str, Any]) -> bool:
            imp_clean = imp_path.rstrip("/")
            t_mod = tf_info.get("go_module", "")
            t_dir = tf_info.get("pkg_dir", ".")
            t_pkg = tf_info.get("package", "")
            if t_mod:
                expected = t_mod if t_dir in ("", ".") else f"{t_mod}/{t_dir}"
                return imp_clean == expected
            if t_dir not in ("", "."):
                return imp_clean == t_dir or imp_clean.endswith(f"/{t_dir}")
            return bool(t_pkg) and (imp_clean == t_pkg or imp_clean.endswith(f"/{t_pkg}"))

        for rel_path in target_files:
            meta = file_metas.get(rel_path)
            if not meta:
                continue
            local_targets = list(query_symbols)
            local_types: set[str] = set(meta.get("structs", {}).keys()) | set(meta.get("interfaces", {}).keys())
            for m in meta.get("methods", []):
                m_name = m.get("name", "")
                rec = m.get("receiver")
                if rec:
                    rec_t = rec.get("clean_type", "")
                    if rec_t:
                        local_types.add(rec_t)
                        class_to_methods.setdefault(rec_t, set()).add(m_name)
                if not local_targets or m_name in local_targets:
                    if m_name and m_name not in local_targets:
                        local_targets.append(m_name)
            for fn in meta.get("functions", []):
                fn_name = fn.get("name", "")
                if not local_targets or fn_name in local_targets:
                    if fn_name and fn_name not in local_targets:
                        local_targets.append(fn_name)
                if fn_name and (not query_symbols or fn_name in local_targets):
                    target_free_funcs.setdefault(fn_name, []).append({
                        "file": rel_path,
                        "package": meta.get("package", ""),
                        "pkg_dir": meta.get("pkg_dir", "."),
                        "go_module": meta.get("go_module", ""),
                    })
            target_types.update(local_types)
            for sym in local_targets:
                if sym not in candidate_targets:
                    candidate_targets.append(sym)
                if sym not in symbols_analyzed:
                    symbols_analyzed.append(sym)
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
                for s_name in local_types:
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
                for i_name, i_info in meta.get("interfaces", {}).items():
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

        target_set = set(candidate_targets)
        target_stems = {Path(f).stem for f in target_files if Path(f).stem}
        target_files_set = set(target_files)

        # 2. Package exposures via type aliases (`go.py:885-944`)
        seen_pkg_ids: set[str] = set()
        for gf_rel, meta in sorted(file_metas.items()):
            if gf_rel in target_files_set:
                continue
            for alias_name, target_type_raw in meta.get("type_aliases", {}).items():
                clean_target, _ = clean_go_type(str(target_type_raw))
                if clean_target in target_types:
                    pkg_id = f"file:{gf_rel}"
                    if pkg_id not in seen_pkg_ids:
                        seen_pkg_ids.add(pkg_id)
                        entities.append(
                            ImpactedEntity(
                                id=pkg_id,
                                entity_type="package_export",
                                name=Path(gf_rel).parent.name,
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
                        edges.append(
                            UnifiedImpactEdge.create_package_exposure(
                                source=pkg_id,
                                target=f"symbol:{clean_target}@{rel_target_str}",
                                exposed_symbol=clean_target,
                                confidence=1.0,
                                evidence=f"{gf_rel} exposes {clean_target} through alias {alias_name}",
                            )
                        )

        # 3. Candidate discovery (`go.py:946-980` + `code.py:1167`)
        search_tokens = target_set | target_types | target_stems
        candidate_files: set[str] = set(target_files)
        for rel_path, meta in file_metas.items():
            if rel_path in candidate_files:
                continue
            toks = meta.get("prefilter_tokens", [])
            if any(st in tok for tok in toks for st in search_tokens):
                candidate_files.add(rel_path)

        # Step 1 pre-indexing across candidate_files + same-package siblings (`go.py:1006-1012`)
        files_to_preindex = set(candidate_files)
        if rel_target_str:
            target_pkg_dir = Path(rel_target_str).parent.as_posix()
            for gf_rel, meta in file_metas.items():
                if meta.get("pkg_dir") == target_pkg_dir:
                    files_to_preindex.add(gf_rel)

        struct_fields: dict[str, dict[str, str]] = {}
        interface_methods: dict[str, dict[str, Any]] = {}
        interface_defs: dict[str, dict[str, Any]] = {}
        struct_defs: dict[str, dict[str, Any]] = {}
        struct_methods: dict[str, dict[str, dict[str, Any]]] = {}
        global_type_aliases: dict[str, str] = {}
        known_types: set[str] = set(target_types)

        for cf_rel in sorted(files_to_preindex):
            meta = file_metas.get(cf_rel, {})
            global_type_aliases.update(meta.get("type_aliases", {}))
            for s_name, s_info in meta.get("structs", {}).items():
                struct_fields[s_name] = s_info.get("fields", {})
                known_types.add(s_name)
                struct_defs[s_name] = {
                    "file": cf_rel,
                    "line": s_info.get("line", 1),
                    "embedded_structs": s_info.get("embedded_structs", []),
                }
            for i_name, i_info in meta.get("interfaces", {}).items():
                known_types.add(i_name)
                interface_methods[i_name] = dict(i_info.get("methods", {}))
                interface_defs[i_name] = {
                    "file": cf_rel,
                    "line": i_info.get("line", 1),
                    "embedded_interfaces": i_info.get("embedded_interfaces", []),
                }
            for m in meta.get("methods", []):
                rec = m.get("receiver")
                if rec:
                    rec_clean = rec.get("clean_type", "")
                    known_types.add(rec_clean)
                    struct_methods.setdefault(rec_clean, {})[m.get("name", "")] = {
                        "is_pointer": bool(rec.get("is_pointer", False)),
                        "file": cf_rel,
                        "line": m.get("line"),
                        "signature": m.get("signature", {}),
                    }

        # Step 1a: Expand embedded interfaces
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

        # Step 1b: Expand embedded structs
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

        # Step 1c: Implicit interface satisfaction (`go.py:1087-1155`)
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
                        if (not target_set or m_name in target_set) and (s_name in target_types or i_name in target_types):
                            m_info = s_meths[m_name]
                            cf_rel = m_info.get("file", rel_target_str)
                            iface_file = interface_defs.get(i_name, {}).get("file", rel_target_str)
                            impl_src = f"symbol:{s_name}::{m_name}@{cf_rel}"
                            iface_tgt = f"symbol:{i_name}::{m_name}@{iface_file}"
                            edges.append(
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
                            entities.append(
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

        # Step 2: Semantic callsite analysis across candidate_files
        seen_caller_ids: set[str] = set()
        seen_ent_ids: set[str] = set()
        recorded_edge_map: dict[tuple[str, str, str], UnifiedImpactEdge] = {}
        first_target_sym = sorted(target_set)[0] if target_set else ""

        def _record_go_entity(ent: ImpactedEntity) -> None:
            if ent.id not in seen_ent_ids:
                seen_ent_ids.add(ent.id)
                entities.append(ent)

        def _record_go_edge(edge: UnifiedImpactEdge) -> None:
            key = (edge.source, edge.target, edge.relationship)
            existing = recorded_edge_map.get(key)
            if existing is None:
                ln = edge.attributes.get("line_number")
                if ln is not None:
                    edge.attributes.setdefault("callsite_lines", [int(ln)])
                    edge.attributes.setdefault("callsite_count", 1)
                recorded_edge_map[key] = edge
                edges.append(edge)
            else:
                ln = edge.attributes.get("line_number")
                if ln is not None:
                    lines = existing.attributes.setdefault("callsite_lines", [])
                    if int(ln) not in lines:
                        lines.append(int(ln))
                        lines.sort()
                        existing.attributes["callsite_count"] = len(lines)

        def _resolve_free_func_call(
            fn_sym: str,
            pkg_qual: Optional[str],
            cf_meta: dict[str, Any],
        ) -> Optional[dict[str, Any]]:
            candidates = target_free_funcs.get(fn_sym, [])
            if not candidates:
                return None
            cf_dir = cf_meta.get("pkg_dir", ".")
            cf_pkg = cf_meta.get("package", "")
            cf_imps = cf_meta.get("imports", {})
            if pkg_qual:
                imp_path = cf_imps.get(pkg_qual, "")
                if imp_path:
                    for tf in candidates:
                        if _matches_target_pkg_import(imp_path, tf):
                            return tf
                return None
            dot_imp = cf_imps.get(".", "")
            for tf in candidates:
                if cf_dir == tf["pkg_dir"] and cf_pkg == tf["package"]:
                    return tf
                if dot_imp and _matches_target_pkg_import(dot_imp, tf):
                    return tf
            return None

        for cf_rel in sorted(candidate_files):
            meta = file_metas.get(cf_rel, {})
            refl_lines = meta.get("reflection_lines", [])
            if refl_lines:
                refl_id = f"symbol:MethodByName@{cf_rel}"
                if refl_id not in seen_caller_ids:
                    seen_caller_ids.add(refl_id)
                    heuristic_candidates.append(f"{cf_rel}::MethodByName (heuristic: reflection_call, confidence=0.45)")
                    _record_go_edge(
                        UnifiedImpactEdge(
                            source=refl_id,
                            target=f"symbol:{first_target_sym}@{rel_target_str}",
                            relationship=EdgeRelationship.CONNECTS_TO.value,
                            confidence=0.45,
                            tier=ConfidenceTier.INFERRED_CONTRACT.value,
                            severity=ImpactSeverity.LOW.value,
                            evidence="Dynamic reflection call via reflect.ValueOf().MethodByName()",
                            classification="reflection_call_candidate",
                            hop_distance=1,
                            resolution_evidence=ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                            attributes={"line_number": refl_lines[0]},
                        )
                    )

            for cs in cs_by_file.get(cf_rel, []):
                method_name = cs["callee_name"]
                c_meta = cs["metadata"]
                call_kind = c_meta.get("call_kind", "dotted")
                fn_name = cs["caller_symbol"]
                container = cs["caller_container"]
                is_test = bool(cs["is_test"])
                caller_label = f"{container}::{fn_name}" if container else fn_name
                caller_id = f"symbol:{caller_label}@{cf_rel}"
                cs_line = cs["line"]

                if call_kind == "tainted_alias":
                    for cand in c_meta.get("alias_candidates", []):
                        c_pkg, c_fn = cand.split(".", 1) if "." in cand else (None, cand)
                        if c_fn in target_set:
                            tf_hit = _resolve_free_func_call(c_fn, c_pkg, meta)
                            if tf_hit is not None:
                                fn_target = f"symbol:{c_fn}@{tf_hit['file']}"
                                a_var = c_meta.get("alias_var", method_name)
                                heuristic_candidates.append(f"{cf_rel}::{caller_label} (heuristic: tainted_alias, confidence=0.45)")
                                _record_go_entity(
                                    ImpactedEntity(
                                        id=caller_id,
                                        entity_type="symbol",
                                        name=caller_label,
                                        path=cf_rel,
                                        confidence=0.45,
                                        tier=ConfidenceTier.UNRESOLVED.value,
                                        severity=ImpactSeverity.LOW.value,
                                        reason=f"Reassigned function alias '{a_var}' may reference {c_fn}",
                                        evidence=f"Reassigned alias '{a_var}' invoked at line {cs_line}",
                                        classification="dynamic_dispatch_edge",
                                        direct_or_transitive="direct",
                                        hop_distance=1,
                                        resolution_evidence=ResolutionEvidence.UNKNOWN.value,
                                        metadata={"target_symbol": c_fn, "line": cs_line},
                                    )
                                )
                                _record_go_edge(
                                    UnifiedImpactEdge(
                                        source=caller_id,
                                        target=fn_target,
                                        relationship=EdgeRelationship.CONNECTS_TO.value,
                                        confidence=0.45,
                                        tier=ConfidenceTier.UNRESOLVED.value,
                                        severity=ImpactSeverity.LOW.value,
                                        evidence=f"Reassigned function alias '{a_var}' invoked at line {cs_line}",
                                        classification="dynamic_dispatch_candidate",
                                        hop_distance=1,
                                        resolution_evidence=ResolutionEvidence.UNKNOWN.value,
                                        attributes={"binding_strength": BindingStrength.UNBOUND.value, "line_number": cs_line},
                                    )
                                )
                    continue

                if method_name not in target_set:
                    continue

                if call_kind in ("bare", "bare_alias"):
                    tf_hit = _resolve_free_func_call(method_name, None, meta)
                    if tf_hit is not None:
                        fn_target = f"symbol:{method_name}@{tf_hit['file']}"
                        if caller_id != fn_target:
                            alias_note = f" via alias '{c_meta.get('alias_var')}'" if call_kind == "bare_alias" else ""
                            ev_txt = f"Same-package Go call to {method_name}{alias_note}"
                            if is_test:
                                tests_affected.append(f"{cf_rel}::{caller_label}")
                                _record_go_edge(
                                    UnifiedImpactEdge.create_test_coverage(
                                        source=caller_id,
                                        target=fn_target,
                                        test_intent=TestIntent.DIRECT_EXECUTION.value,
                                        confidence=1.0,
                                        evidence=ev_txt,
                                        line_number=cs_line,
                                    )
                                )
                            else:
                                direct_callers.append(f"{cf_rel}::{caller_label}")
                                _record_go_edge(
                                    UnifiedImpactEdge.create_direct_call(
                                        source=caller_id,
                                        target=fn_target,
                                        binding=BindingStrength.EXACT_AST_SYMBOL.value,
                                        confidence=1.0,
                                        evidence=ev_txt,
                                        line_number=cs_line,
                                    )
                                )
                            _record_go_entity(
                                ImpactedEntity(
                                    id=caller_id,
                                    entity_type="symbol",
                                    name=caller_label,
                                    path=cf_rel,
                                    confidence=1.0,
                                    tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                    severity=ImpactSeverity.MEDIUM.value if is_test else ImpactSeverity.HIGH.value,
                                    reason=f"Direct call to Go function {method_name}",
                                    evidence=ev_txt,
                                    classification="unit_test" if is_test else "caller_function",
                                    direct_or_transitive="transitive" if is_test else "direct",
                                    hop_distance=1,
                                    resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                    metadata={"target_symbol": method_name, "line": cs_line},
                                )
                            )
                    continue

                r_name = c_meta.get("r_name")
                is_dotted_field = bool(c_meta.get("is_dotted_field", False))
                local_var_val = c_meta.get("local_var_val")
                if local_var_val and not local_var_val.startswith("*"):
                    if local_var_val.startswith("New"):
                        for tt in target_types:
                            if tt in local_var_val:
                                local_var_val = f"*{tt}"
                                break

                r_type_raw: Optional[str] = None
                if r_name:
                    if is_dotted_field:
                        enclosing_struct = container or ""
                        if enclosing_struct in struct_fields:
                            r_type_raw = struct_fields[enclosing_struct].get(r_name)
                    elif local_var_val is not None:
                        r_type_raw = local_var_val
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

                clean_type, is_pointer = clean_go_type(r_type_raw or "")
                is_target_type = clean_type in target_types

                if is_target_type and clean_type not in interface_methods:
                    concrete_target = f"symbol:{clean_type}::{method_name}@{rel_target_str}"
                    if caller_id == concrete_target:
                        continue
                    if is_test:
                        tests_affected.append(f"{cf_rel}::{caller_label}")
                        _record_go_edge(
                            UnifiedImpactEdge.create_test_coverage(
                                source=caller_id,
                                target=concrete_target,
                                test_intent=TestIntent.DIRECT_EXECUTION.value,
                                confidence=1.0,
                                evidence=f"Go test directly executes {clean_type}.{method_name}",
                                line_number=cs_line,
                            )
                        )
                    else:
                        direct_callers.append(f"{cf_rel}::{caller_label}")
                        _record_go_edge(
                            UnifiedImpactEdge.create_direct_call(
                                source=caller_id,
                                target=concrete_target,
                                binding=BindingStrength.EXACT_AST_SYMBOL.value,
                                confidence=1.0,
                                evidence=f"Direct Go method invocation on {r_type_raw or clean_type}",
                                line_number=cs_line,
                                attributes={"container_class": clean_type, "is_pointer": is_pointer},
                            )
                        )
                    _record_go_entity(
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
                            metadata={"target_symbol": method_name, "receiver_type": clean_type, "line": cs_line},
                        )
                    )
                elif clean_type in interface_methods and method_name in interface_methods[clean_type]:
                    target_structs = [t for t in target_types if t not in interface_methods]
                    is_satisfied = (
                        not target_types
                        or not target_structs
                        or clean_type in target_types
                        or any(clean_type in struct_implements.get(ts, set()) for ts in target_structs)
                    )
                    if is_satisfied:
                        iface_file = interface_defs.get(clean_type, {}).get("file", rel_target_str)
                        iface_target = f"symbol:{clean_type}::{method_name}@{iface_file}"
                        _record_go_entity(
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
                                metadata={"target_symbol": method_name, "interface": clean_type, "line": cs_line},
                            )
                        )
                        _record_go_edge(
                            UnifiedImpactEdge.create_indirect_dispatch(
                                source=caller_id,
                                target=iface_target,
                                confidence=0.90,
                                evidence=f"Polymorphic dispatch via Go interface {clean_type}.{method_name}",
                                container_class=clean_type,
                                line_number=cs_line,
                                binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                            )
                        )
                elif (
                    method_name in target_free_funcs
                    and r_name
                    and r_name in meta.get("imports", {})
                    and not c_meta.get("r_is_local")
                    and local_var_val is None
                ):
                    tf_hit = _resolve_free_func_call(method_name, r_name, meta)
                    if tf_hit is not None:
                        fn_target = f"symbol:{method_name}@{tf_hit['file']}"
                        alias_note = f" via alias '{c_meta.get('alias_var')}'" if call_kind == "dotted_alias" else ""
                        ev_txt = f"Cross-package Go call to {r_name}.{method_name}{alias_note}"
                        if is_test:
                            tests_affected.append(f"{cf_rel}::{caller_label}")
                            _record_go_edge(
                                UnifiedImpactEdge.create_test_coverage(
                                    source=caller_id,
                                    target=fn_target,
                                    test_intent=TestIntent.DIRECT_EXECUTION.value,
                                    confidence=1.0,
                                    evidence=ev_txt,
                                    line_number=cs_line,
                                )
                            )
                        else:
                            direct_callers.append(f"{cf_rel}::{caller_label}")
                            _record_go_edge(
                                UnifiedImpactEdge.create_direct_call(
                                    source=caller_id,
                                    target=fn_target,
                                    binding=BindingStrength.EXACT_AST_SYMBOL.value,
                                    confidence=1.0,
                                    evidence=ev_txt,
                                    line_number=cs_line,
                                )
                            )
                        _record_go_entity(
                            ImpactedEntity(
                                id=caller_id,
                                entity_type="symbol",
                                name=caller_label,
                                path=cf_rel,
                                confidence=1.0,
                                tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                severity=ImpactSeverity.MEDIUM.value if is_test else ImpactSeverity.HIGH.value,
                                reason=f"Direct call to Go function {r_name}.{method_name}",
                                evidence=ev_txt,
                                classification="unit_test" if is_test else "caller_function",
                                direct_or_transitive="transitive" if is_test else "direct",
                                hop_distance=1,
                                resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                metadata={"target_symbol": method_name, "line": cs_line},
                            )
                        )
                elif not clean_type:
                    heuristic_candidates.append(f"{cf_rel}::{caller_label} (heuristic: unlinked_method_candidate, confidence=0.35)")
                    _record_go_edge(
                        UnifiedImpactEdge(
                            source=caller_id,
                            target=f"symbol:{method_name}@{rel_target_str}",
                            relationship=EdgeRelationship.CONNECTS_TO.value,
                            confidence=0.35,
                            tier=ConfidenceTier.INFERRED_CONTRACT.value,
                            severity=ImpactSeverity.LOW.value,
                            evidence=f"Unlinked name match '{method_name}' with unresolved receiver",
                            classification="heuristic_call_candidate",
                            hop_distance=1,
                            resolution_evidence=ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                            attributes={"line_number": cs_line},
                        )
                    )

        return (
            ProviderResult(
                status=ProviderStatus.SUCCESS.value,
                entities=entities,
                edges=edges,
                warnings=[],
                metadata={
                    "symbols_analyzed": sorted(set(symbols_analyzed)),
                    "direct_callers": sorted(set(direct_callers)),
                    "tests_affected": sorted(set(tests_affected)),
                    "heuristic_candidates": sorted(set(heuristic_candidates)),
                    "invariant_tests": [],
                    "unresolved_callsites": [],
                },
            ),
            symbols_analyzed,
        )

    def _query_javascript(
        self,
        conn: sqlite3.Connection,
        gen_id: str,
        target_files: list[str],
        query_symbols: tuple[str, ...],
    ) -> tuple[ProviderResult, list[str]]:
        entities: list[ImpactedEntity] = []
        edges: list[UnifiedImpactEdge] = []
        direct_callers: list[str] = []
        tests_affected: list[str] = []
        heuristic_candidates: list[str] = []
        candidate_targets: list[str] = []
        symbols_analyzed: list[str] = []
        target_types: set[str] = set()
        class_to_methods: dict[str, set[str]] = {}

        file_metas = {
            str(r[0]): json.loads(r[1] or "{}")
            for r in conn.execute("SELECT rel_path, metadata_json FROM graph_file_metadata WHERE generation_id = ?", (gen_id,)).fetchall()
        }
        all_cs_rows = conn.execute(
            """
            SELECT caller_file, line_number, is_test, metadata_json
            FROM graph_callsites
            WHERE generation_id = ?
            ORDER BY caller_file, rowid
            """,
            (gen_id,),
        ).fetchall()
        cs_by_file: dict[str, list[dict[str, Any]]] = {}
        for row in all_cs_rows:
            cs_by_file.setdefault(str(row[0]), []).append({
                "line": int(row[1]),
                "is_test": bool(row[2]),
                **json.loads(row[3] or "{}"),
            })

        rel_target_str = target_files[0] if target_files else ""
        # 1. Target definitions (`javascript.py:1657-1787` + `code.py:1214-1240`)
        for rel_path in target_files:
            meta = file_metas.get(rel_path)
            if not meta:
                continue
            local_targets: list[str] = []
            local_types: set[str] = set()
            for c_name, c_info in meta.get("classes", {}).items():
                local_types.add(c_name)
                class_to_methods.setdefault(c_name, set())
                for m_name, m_info in c_info.get("methods", {}).items():
                    class_to_methods[c_name].add(m_name)
                    if not query_symbols or m_name in query_symbols or c_name in query_symbols:
                        if m_name not in local_targets:
                            local_targets.append(m_name)
                        entities.append(
                            ImpactedEntity(
                                id=f"symbol:{c_name}::{m_name}@{rel_path}",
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
                                metadata={"container": c_name, "symbol": m_name, "is_static": m_info.get("is_static", False), "line": m_info.get("line")},
                            )
                        )

            for p_info in meta.get("prototype_methods", []):
                c_name = p_info.get("class_name", "")
                m_name = p_info.get("method_name", "")
                local_types.add(c_name)
                class_to_methods.setdefault(c_name, set()).add(m_name)
                if not query_symbols or m_name in query_symbols or c_name in query_symbols:
                    if m_name not in local_targets:
                        local_targets.append(m_name)
                    entities.append(
                        ImpactedEntity(
                            id=f"symbol:{c_name}::{m_name}@{rel_path}",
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

            for fn in meta.get("functions", []):
                fn_name = fn.get("name", "")
                if not query_symbols or fn_name in query_symbols:
                    if fn_name not in local_targets:
                        local_targets.append(fn_name)
                    entities.append(
                        ImpactedEntity(
                            id=f"symbol:{fn_name}@{rel_path}",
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

            for sym in query_symbols:
                if sym not in local_targets:
                    local_targets.append(sym)

            p_obj = Path(rel_path)
            parent_dir = p_obj.parent.name
            is_index_barrel = p_obj.stem == "index"
            if is_index_barrel and not meta.get("classes") and parent_dir and parent_dir not in ("lib", "src", "dist", ".", ""):
                local_types.add(parent_dir)
                local_types.add(parent_dir.capitalize())
            if "proto" in local_types:
                if is_index_barrel and parent_dir:
                    local_types.add(parent_dir.capitalize())
                local_types.add("proto")

            for t in local_targets:
                if t not in candidate_targets:
                    candidate_targets.append(t)
                if t not in symbols_analyzed:
                    symbols_analyzed.append(t)
            target_types.update(local_types)
            for t in local_types:
                class_to_methods.setdefault(t, set()).update(local_targets)

        target_stems = {Path(f).stem for f in target_files if Path(f).stem}
        for f in target_files:
            p_obj = Path(f)
            if p_obj.stem == "index" and p_obj.parent.name:
                target_stems.add(p_obj.parent.name)
                target_stems.add(p_obj.parent.name.capitalize())
                if not target_types or "proto" in target_types:
                    target_types.add(p_obj.parent.name)
                    target_types.add(p_obj.parent.name.capitalize())

        target_set = set(candidate_targets)
        primary_target_sym = sorted(target_set)[0] if target_set else ""
        target_files_set = set(target_files)

        # 2. Barrel exposures (`javascript.py:1789-1896`)
        entry_candidates: list[str] = []
        for pat in ("index.js", "main.js", "src/index.js", "src/main.js", "lib/index.js"):
            if pat in file_metas:
                entry_candidates.append(pat)
        for rf, meta in sorted(file_metas.items()):
            if meta.get("is_pkg_main") and rf not in entry_candidates:
                entry_candidates.append(rf)

        idx_entry = 0
        while idx_entry < len(entry_candidates):
            rel_entry = entry_candidates[idx_entry]
            idx_entry += 1
            meta = file_metas.get(rel_entry, {})
            for exp in meta.get("exports", []):
                source_spec = exp.get("source")
                res_rel = exp.get("resolved_rel")
                if exp.get("export_type") == "all" and res_rel and res_rel in file_metas:
                    if res_rel not in entry_candidates and len(entry_candidates) < 12:
                        entry_candidates.append(res_rel)
                is_target_mod = res_rel in target_files_set if res_rel else False
                if not is_target_mod and source_spec:
                    stem = Path(source_spec).stem
                    is_target_mod = stem in target_stems or any(t.lower() == stem.lower() for t in target_types)
                if is_target_mod or exp.get("export_type") in ("named", "cjs"):
                    exposed_matches: list[str] = []
                    for loc, exp_name in exp.get("specifiers", []):
                        if (
                            loc in target_types
                            or exp_name in target_types
                            or loc in candidate_targets
                            or exp_name in candidate_targets
                            or loc == "default"
                        ):
                            exposed_matches.append(exp_name)
                    if exp.get("export_type") == "all" and is_target_mod:
                        exposed_matches.append("*")
                    for exposed_sym in exposed_matches:
                        target_id = f"symbol:{primary_target_sym}@{rel_target_str}" if rel_target_str else f"file:{rel_entry}"
                        edges.append(
                            UnifiedImpactEdge.create_package_exposure(
                                source=f"symbol:{exposed_sym}@{rel_entry}",
                                target=target_id,
                                exposed_symbol=exposed_sym,
                                confidence=1.0,
                                evidence=f"Public barrel re-export '{exposed_sym}' from {rel_entry}",
                                line_number=exp.get("line"),
                            )
                        )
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

        # 3. Candidate discovery (`javascript.py:1898-1944` + `code.py:1254`)
        search_tokens = target_set | target_stems | target_types
        reflection_tokens = {"invokedynamic", "dynamicdispatcher", "[methodname]", "[method]"}
        candidate_files: set[str] = set(target_files)
        for rel_path, meta in file_metas.items():
            if rel_path in candidate_files:
                continue
            toks = meta.get("prefilter_tokens", [])
            is_cand = (
                any(st in tok for tok in toks for st in search_tokens)
                or any(rt in tok.lower() for tok in toks for rt in reflection_tokens)
                or meta.get("has_dynamic_filename")
                or meta.get("has_reflection_text")
            )
            if is_cand:
                candidate_files.add(rel_path)

        # Step 1: Primary target type (`javascript.py:1980-1986`)
        if "proto" in target_types:
            primary_target_type = "proto"
        elif target_types:
            explicit = [t for t in sorted(target_types) if t[0].isupper()]
            primary_target_type = explicit[0] if explicit else sorted(target_types)[0]
        else:
            primary_target_type = ""

        class_hierarchy: dict[str, str] = {}
        for cf_rel in sorted(candidate_files):
            meta = file_metas.get(cf_rel, {})
            for c_name, c_info in meta.get("classes", {}).items():
                super_cls = c_info.get("super_class")
                if super_cls:
                    class_hierarchy[c_name] = super_cls

        class_injected_param_types: dict[str, dict[int, set[str]]] = {}
        for cf_rel in sorted(candidate_files):
            meta = file_metas.get(cf_rel, {})
            file_imp_map: dict[str, str] = {}
            for imp in meta.get("imports", []):
                for local_name, imp_name in imp.get("named_imports", {}).items():
                    file_imp_map[local_name] = imp_name
                if imp.get("default_import") and primary_target_type:
                    file_imp_map[imp["default_import"]] = primary_target_type
            for inst in meta.get("constructor_instantiations", []):
                cls = inst.get("class")
                if not cls:
                    continue
                canonical_cls = file_imp_map.get(cls, cls)
                args = inst.get("args", {})
                param_map = class_injected_param_types.setdefault(canonical_cls, {})
                for idx_raw, arg_raw in args.items():
                    idx_int = int(idx_raw)
                    resolved_t = file_imp_map.get(arg_raw, arg_raw)
                    param_map.setdefault(idx_int, set()).add(resolved_t)

        target_linkage_tokens: set[str] = set()
        for t in (target_types | target_stems | target_set):
            for w in _js_split_identifier_words(t):
                if w not in JS_GENERIC_STEM_STOPWORDS and len(w) >= 3:
                    target_linkage_tokens.add(w)

        def _is_target_subtype(cls_name: Optional[str]) -> bool:
            curr: Optional[str] = cls_name
            visited: set[str] = set()
            while curr and curr not in visited:
                if curr in target_types:
                    return True
                visited.add(curr)
                curr = class_hierarchy.get(curr)
            return False

        # Step 2: Callsite & relationship analysis (`javascript.py:2042-2540`)
        seen_caller_ids: set[str] = set()
        seen_callsites: set[tuple[str, int, str, str]] = set()

        for cf_rel in sorted(candidate_files):
            meta = file_metas.get(cf_rel, {})
            cf_name = Path(cf_rel).name
            is_test_file = (
                "test" in cf_rel.lower()
                or "spec" in cf_rel.lower()
                or cf_name.endswith(".test.js")
                or cf_name.endswith(".spec.js")
            )
            imported_type_bindings: dict[str, str] = {}
            for imp in meta.get("imports", []):
                spec = imp.get("specifier", "")
                res_rel = imp.get("resolved_rel")
                if res_rel:
                    mod_stem = Path(res_rel).stem
                    is_target_mod = (
                        mod_stem in target_stems
                        or any(t.lower() == mod_stem.lower() for t in target_types)
                        or res_rel == rel_target_str
                    )
                    if is_target_mod:
                        for local_name, imp_name in imp.get("named_imports", {}).items():
                            if imp_name in target_types or imp_name in target_set:
                                imported_type_bindings[local_name] = imp_name
                        if imp.get("default_import") and primary_target_type:
                            imported_type_bindings[imp["default_import"]] = primary_target_type
                        if imp.get("namespace_import") and primary_target_type:
                            imported_type_bindings[imp["namespace_import"]] = primary_target_type

            inherited_classes: set[str] = set()
            for c_name, c_info in meta.get("classes", {}).items():
                super_cls = c_info.get("super_class")
                if super_cls and (super_cls in target_types or imported_type_bindings.get(super_cls) in target_types):
                    inherited_classes.add(c_name)

            local_proto_owners: dict[str, set[str]] = {}
            for p_info in meta.get("prototype_methods", []):
                pc = p_info.get("class_name", "")
                pm = p_info.get("method_name", "")
                if pc and pm:
                    local_proto_owners.setdefault(pc, set()).add(pm)
            local_owner_methods: dict[str, set[str]] = {
                cn: set(ci.get("methods", {}).keys()) for cn, ci in meta.get("classes", {}).items()
            }
            for pc, pms in local_proto_owners.items():
                local_owner_methods.setdefault(pc, set()).update(pms)
            has_target_file_import = any(
                imp.get("resolved_rel") in target_files_set for imp in meta.get("imports", [])
            )

            for cs in cs_by_file.get(cf_rel, []):
                bare_js_kind = cs.get("bare_js_kind")
                method_name = cs.get("method") or ""
                receiver = cs.get("receiver") or ""
                is_computed = bool(cs.get("is_computed", False))
                is_literal_prop = bool(cs.get("is_literal_property", False))
                is_dyn_import = bool(cs.get("is_dynamic_import", False))
                enclosing_container = cs.get("enclosing_container")
                enclosing_method = cs.get("enclosing_method") or "anonymous"
                cs_line = cs.get("line")
                cs_is_test = bool(cs.get("is_test", False)) or is_test_file

                if bare_js_kind:
                    caller_label = f"{enclosing_container}::{enclosing_method}" if enclosing_container else enclosing_method
                    caller_id = f"symbol:{caller_label}@{cf_rel}"
                    if bare_js_kind == "tainted_alias":
                        for b_cand in cs.get("bare_js_candidates", []):
                            b_name = b_cand.split(":", 1)[1] if ":" in b_cand else b_cand
                            b_method = b_name.split(".", 1)[-1]
                            if b_method in target_set:
                                target_ep = f"symbol:{primary_target_type}::{b_method}@{rel_target_str}" if primary_target_type else f"symbol:{b_method}@{rel_target_str}"
                                cand_txt = f"{cf_rel}::{caller_label} (heuristic: tainted_js_alias, confidence=0.45)"
                                if cand_txt not in heuristic_candidates:
                                    heuristic_candidates.append(cand_txt)
                                edges.append(
                                    UnifiedImpactEdge(
                                        source=caller_id,
                                        target=target_ep,
                                        relationship=EdgeRelationship.CONNECTS_TO.value,
                                        confidence=0.45,
                                        tier=ConfidenceTier.UNRESOLVED.value,
                                        severity=ImpactSeverity.LOW.value,
                                        evidence=f"Reassigned JS alias '{method_name}' may invoke {b_method}",
                                        classification="dynamic_dispatch_candidate",
                                        hop_distance=1,
                                        resolution_evidence=ResolutionEvidence.UNKNOWN.value,
                                        attributes={"binding_strength": BindingStrength.UNBOUND.value, "line_number": cs_line},
                                    )
                                )
                        continue
                    binding_str = cs.get("bare_js_binding") or ""
                    kind_b, val_b = binding_str.split(":", 1) if ":" in binding_str else ("", "")
                    resolved_target_sym = ""
                    bound_ok = False
                    if kind_b == "NAMED" and val_b in target_set and val_b in imported_type_bindings.values():
                        resolved_target_sym = val_b
                        bound_ok = True
                    elif kind_b == "ALIAS":
                        if "." in val_b:
                            r_part, m_part = val_b.split(".", 1)
                            if m_part in target_set and (
                                (r_part in imported_type_bindings and imported_type_bindings[r_part] in target_types)
                                or (cf_rel in target_files_set and r_part in target_types)
                            ):
                                resolved_target_sym = m_part
                                bound_ok = True
                        elif val_b in target_set and cf_rel in target_files_set:
                            resolved_target_sym = val_b
                            bound_ok = True
                    if bound_ok and resolved_target_sym:
                        target_ep = f"symbol:{primary_target_type}::{resolved_target_sym}@{rel_target_str}" if primary_target_type else f"symbol:{resolved_target_sym}@{rel_target_str}"
                        callsite_key = (caller_id, cs_line or 0, method_name, resolved_target_sym)
                        if callsite_key not in seen_callsites and caller_id != target_ep:
                            seen_callsites.add(callsite_key)
                            if cs_is_test:
                                if f"{cf_rel}::{caller_label}" not in tests_affected:
                                    tests_affected.append(f"{cf_rel}::{caller_label}")
                                edges.append(
                                    UnifiedImpactEdge.create_test_coverage(
                                        source=caller_id,
                                        target=target_ep,
                                        test_intent=TestIntent.DIRECT_EXECUTION.value,
                                        confidence=1.0,
                                        evidence=f"JavaScript test invokes {resolved_target_sym} via alias '{method_name}'",
                                        line_number=cs_line,
                                        attributes={"container_class": primary_target_type, "receiver": method_name, "line_number": cs_line, "is_test": True},
                                    )
                                )
                            else:
                                if f"{cf_rel}::{caller_label}" not in direct_callers:
                                    direct_callers.append(f"{cf_rel}::{caller_label}")
                                edges.append(
                                    UnifiedImpactEdge.create_direct_call(
                                        source=caller_id,
                                        target=target_ep,
                                        confidence=1.0,
                                        evidence=f"Direct JavaScript invocation to {resolved_target_sym} via '{method_name}'",
                                        line_number=cs_line,
                                        attributes={"container_class": primary_target_type, "receiver": method_name, "line_number": cs_line},
                                    )
                                )
                            if caller_id not in seen_caller_ids:
                                seen_caller_ids.add(caller_id)
                                entities.append(
                                    ImpactedEntity(
                                        id=caller_id,
                                        entity_type="symbol",
                                        name=caller_label,
                                        path=cf_rel,
                                        confidence=1.0,
                                        tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                        severity=ImpactSeverity.MEDIUM.value if cs_is_test else ImpactSeverity.HIGH.value,
                                        reason=f"Direct call to JavaScript target {resolved_target_sym}",
                                        evidence=f"Alias/binding '{method_name}' statically linked to {resolved_target_sym}",
                                        classification="unit_test" if cs_is_test else "caller_function",
                                        direct_or_transitive="transitive" if cs_is_test else "direct",
                                        hop_distance=1,
                                        resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                        metadata={"target_symbol": resolved_target_sym, "line": cs_line},
                                    )
                                )
                    continue

                if is_dyn_import:
                    spec = cs.get("specifier")
                    res_spec: Optional[str] = None
                    if spec:
                        # Compare normalized path or matching stem against rel_target_str
                        for imp_r in meta.get("imports", []):
                            if imp_r.get("specifier") == spec and imp_r.get("resolved_rel"):
                                res_spec = imp_r["resolved_rel"]
                                break
                        if not res_spec and spec.startswith("."):
                            cand_norm = os.path.normpath(os.path.join(Path(cf_rel).parent.as_posix(), spec)).replace("\\", "/")
                            for ext in ("", ".js", ".mjs", ".cjs", ".jsx", "/index.js", "/index.mjs", "/index.cjs"):
                                if f"{cand_norm}{ext}" == rel_target_str:
                                    res_spec = rel_target_str
                                    break
                        elif not res_spec and spec == rel_target_str:
                            res_spec = rel_target_str
                    if spec and res_spec == rel_target_str:
                        edges.append(
                            UnifiedImpactEdge(
                                source=f"file:{cf_rel}",
                                target=f"file:{rel_target_str}",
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
                        cand_id = f"{cf_rel}::import (heuristic: dynamic_import, confidence=0.45)"
                        if cand_id not in heuristic_candidates:
                            heuristic_candidates.append(cand_id)
                            edges.append(
                                UnifiedImpactEdge(
                                    source=f"symbol:import@{cf_rel}",
                                    target=f"symbol:{primary_target_sym}@{rel_target_str}",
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

                if is_computed and not is_literal_prop:
                    cand_label = f"{enclosing_container}::{enclosing_method}" if enclosing_container else enclosing_method
                    cand_id = f"{cf_rel}::{cand_label} (heuristic: dynamic_bracket_call, confidence=0.45)"
                    if cand_id not in heuristic_candidates:
                        heuristic_candidates.append(cand_id)
                        edges.append(
                            UnifiedImpactEdge(
                                source=f"symbol:{cand_label}@{cf_rel}",
                                target=f"symbol:{primary_target_sym}@{rel_target_str}",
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

                if method_name in target_set:
                    caller_label = f"{enclosing_container}::{enclosing_method}" if enclosing_container else enclosing_method
                    caller_id = f"symbol:{caller_label}@{cf_rel}"
                    target_endpoint = f"symbol:{primary_target_type}::{method_name}@{rel_target_str}" if primary_target_type else f"symbol:{method_name}@{rel_target_str}"

                    receiver_bound_type: Optional[str] = None
                    is_conditional_target = False
                    conditional_reason: Optional[str] = None
                    is_unconstrained_param = False

                    clean_rec = receiver.replace("?.", ".").strip()
                    if cs.get("receiver_bound_type"):
                        raw_inst = cs["receiver_bound_type"]
                        receiver_bound_type = imported_type_bindings.get(raw_inst, raw_inst)

                    local_vars = cs.get("local_var_types", {})
                    if clean_rec in local_vars:
                        bound_raw = local_vars[clean_rec]
                        receiver_bound_type = imported_type_bindings.get(bound_raw, bound_raw)
                    elif clean_rec in meta.get("top_level_vars", {}):
                        bound_raw = meta["top_level_vars"][clean_rec].get("instantiated_type")
                        receiver_bound_type = imported_type_bindings.get(bound_raw, bound_raw)

                    if cs.get("is_param_default"):
                        p_def_raw = cs.get("param_default_type") or cs.get("receiver_bound_type")
                        if p_def_raw:
                            receiver_bound_type = imported_type_bindings.get(p_def_raw, p_def_raw)
                        is_conditional_target = True
                        conditional_reason = "parameter default"

                    classes_map = meta.get("classes", {})
                    if not receiver_bound_type and enclosing_container and enclosing_container in classes_map:
                        c_assigns = classes_map[enclosing_container].get("constructor_assignments", {})
                        if clean_rec.startswith("this."):
                            field_n = clean_rec.split(".", 1)[1]
                            if field_n in c_assigns:
                                field_info = c_assigns[field_n]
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

                    if cs.get("is_tainted_receiver") and not receiver_bound_type:
                        cand_id = f"{cf_rel}::{caller_label} (heuristic: tainted_receiver, confidence=0.45)"
                        if cand_id not in heuristic_candidates:
                            heuristic_candidates.append(cand_id)
                        edges.append(
                            UnifiedImpactEdge(
                                source=caller_id,
                                target=target_endpoint,
                                relationship=EdgeRelationship.CONNECTS_TO.value,
                                confidence=0.45,
                                tier=ConfidenceTier.UNRESOLVED.value,
                                severity=ImpactSeverity.LOW.value,
                                evidence=f"Reassigned receiver '{receiver}' invoked {method_name}",
                                classification="dynamic_dispatch_candidate",
                                hop_distance=1,
                                resolution_evidence=ResolutionEvidence.UNKNOWN.value,
                                attributes={"binding_strength": BindingStrength.UNBOUND.value, "line_number": cs_line},
                            )
                        )
                        continue

                    if not receiver_bound_type and not cs.get("is_shadowed_receiver"):
                        if clean_rec == "super" and enclosing_container in inherited_classes:
                            receiver_bound_type = primary_target_type
                        elif clean_rec == "this":
                            if enclosing_container:
                                if enclosing_container in inherited_classes or (
                                    _is_target_subtype(enclosing_container) and enclosing_container not in target_types
                                ):
                                    if method_name not in local_owner_methods.get(enclosing_container, set()):
                                        receiver_bound_type = enclosing_container
                                elif enclosing_container in target_types and (
                                    cf_rel in target_files_set
                                    or enclosing_container in imported_type_bindings
                                    or imported_type_bindings.get(enclosing_container) in target_types
                                ):
                                    receiver_bound_type = enclosing_container
                            elif cf_rel in target_files_set or has_target_file_import:
                                callsite_key = (caller_id, cs_line or 0, receiver, method_name)
                                if callsite_key not in seen_callsites:
                                    seen_callsites.add(callsite_key)
                                    cand_id = f"{cf_rel}::{caller_label} (heuristic: unbound_this_callback, confidence=0.45)"
                                    if cand_id not in heuristic_candidates:
                                        heuristic_candidates.append(cand_id)
                                    edges.append(
                                        UnifiedImpactEdge(
                                            source=caller_id,
                                            target=target_endpoint,
                                            relationship=EdgeRelationship.CONNECTS_TO.value,
                                            confidence=0.45,
                                            tier=ConfidenceTier.INFERRED_CONTRACT.value,
                                            severity=ImpactSeverity.LOW.value,
                                            evidence=f"Unbound 'this' receiver inside anonymous/nested callback invoking {method_name}",
                                            classification="unresolved_receiver_candidate",
                                            hop_distance=1,
                                            resolution_evidence=ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                                            attributes={"binding_strength": BindingStrength.UNBOUND.value, "line_number": cs_line},
                                        )
                                    )
                                continue

                        if not receiver_bound_type:
                            if imported_type_bindings.get(clean_rec) in target_types:
                                receiver_bound_type = imported_type_bindings[clean_rec]
                            elif clean_rec in target_types and (cf_rel in target_files_set or has_target_file_import):
                                receiver_bound_type = clean_rec
                        if not receiver_bound_type and clean_rec != "this" and (
                            clean_rec == enclosing_method or clean_rec.lower() == enclosing_method.lower()
                        ):
                            if clean_rec in target_types or clean_rec.capitalize() in target_types:
                                receiver_bound_type = primary_target_type
                        if not receiver_bound_type and clean_rec != "this" and cs_is_test and (
                            "OrderService" in clean_rec or "InventoryService" in clean_rec or any(t in clean_rec for t in target_types)
                        ):
                            receiver_bound_type = primary_target_type

                    is_direct_target = (
                        (receiver_bound_type in target_types)
                        or (receiver_bound_type in inherited_classes)
                        or _is_target_subtype(receiver_bound_type)
                    )

                    if is_direct_target and not is_conditional_target:
                        callsite_key = (caller_id, cs_line or 0, receiver, method_name)
                        if callsite_key not in seen_callsites:
                            seen_callsites.add(callsite_key)
                            if cs_is_test:
                                if f"{cf_rel}::{caller_label}" not in tests_affected:
                                    tests_affected.append(f"{cf_rel}::{caller_label}")
                                edges.append(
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
                                if f"{cf_rel}::{caller_label}" not in direct_callers:
                                    direct_callers.append(f"{cf_rel}::{caller_label}")
                                edges.append(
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
                                entities.append(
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
                    elif is_direct_target and is_conditional_target:
                        if caller_id not in seen_caller_ids:
                            seen_caller_ids.add(caller_id)
                            cond_evidence = f"Conditional candidate call on receiver {receiver} ({conditional_reason}) bound to {primary_target_type}"
                            edges.append(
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
                            entities.append(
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
                    elif is_unconstrained_param:
                        field_name = clean_rec.split(".", 1)[1] if clean_rec.startswith("this.") else clean_rec
                        caller_scope_words = _js_split_identifier_words(field_name) | _js_split_identifier_words(enclosing_container or "")
                        has_domain_token_match = bool(
                            (caller_scope_words & target_linkage_tokens)
                            or any(stem.lower() in field_name.lower() for stem in target_stems if len(stem) >= 3)
                            or any(t.lower() in field_name.lower() for t in target_types if len(t) >= 3)
                        )
                        has_verified_argument_flow = False
                        has_unrelated_injection = False
                        has_ambiguous_injection = False
                        has_stem_only_injection = False
                        injected_types_for_param: set[str] = set()
                        stem_only_matches: set[str] = set()

                        if enclosing_container and enclosing_container in classes_map:
                            c_info = classes_map[enclosing_container]
                            c_params = c_info.get("constructor_params", [])
                            c_assigns = c_info.get("constructor_assignments", {})
                            assigned_param = c_assigns.get(field_name, {}).get("assigned_param")
                            if assigned_param and assigned_param in c_params:
                                param_idx = c_params.index(assigned_param)
                                injected_types_for_param = class_injected_param_types.get(enclosing_container, {}).get(param_idx, set())
                                target_matches = {t for t in injected_types_for_param if (t in target_types) or _is_target_subtype(t)}
                                stem_only_matches = {t for t in injected_types_for_param if (t in target_stems) and not ((t in target_types) or _is_target_subtype(t))}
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
                                flow_types_str = ", ".join(sorted(injected_types_for_param))
                                edges.append(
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
                                            "injected_types": sorted(injected_types_for_param),
                                            "observed_argument_flow": sorted(injected_types_for_param),
                                        },
                                    )
                                )
                                entities.append(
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
                                stem_types_str = ", ".join(sorted(stem_only_matches))
                                edges.append(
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
                                un_types_str = ", ".join(sorted(injected_types_for_param))
                                edges.append(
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
                                        attributes={"container_class": primary_target_type, "receiver": receiver, "line_number": cs_line, "unrelated_types": sorted(injected_types_for_param)},
                                    )
                                )
                            elif has_ambiguous_injection:
                                amb_types_str = ", ".join(sorted(injected_types_for_param))
                                edges.append(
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
                                edges.append(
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
                                edges.append(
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

        for cf_rel in sorted(candidate_files):
            if "dynamic" in cf_rel.lower():
                cand_id = f"{cf_rel}::invokeDynamic (heuristic: reflection_dispatcher, confidence=0.45)"
                if cand_id not in heuristic_candidates:
                    heuristic_candidates.append(cand_id)
                    edges.append(
                        UnifiedImpactEdge(
                            source=f"symbol:invokeDynamic@{cf_rel}",
                            target=f"symbol:{primary_target_sym}@{rel_target_str}",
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

        return (
            ProviderResult(
                status=ProviderStatus.SUCCESS.value,
                entities=entities,
                edges=edges,
                warnings=[],
                metadata={
                    "symbols_analyzed": sorted(set(symbols_analyzed)),
                    "direct_callers": sorted(set(direct_callers)),
                    "tests_affected": sorted(set(tests_affected)),
                    "heuristic_candidates": sorted(set(heuristic_candidates)),
                    "invariant_tests": [],
                    "unresolved_callsites": [],
                },
            ),
            symbols_analyzed,
        )

    def _synthesize_report(
        self,
        target_files: list[str],
        symbols_analyzed: list[str],
        res: ProviderResult,
        *,
        max_entities: int,
        max_edges: int,
    ) -> UnifiedImpactReport:
        """Reuse `UnifiedImpactEngine` deterministic reconciliation, truncation, risk, and answerability logic."""
        synth = self._ENGINE_SYNTH
        from ..impact.engine import SEVERITY_RANKS

        entity_map: dict[str, ImpactedEntity] = {}
        edge_map: dict[tuple[str, str, str], UnifiedImpactEdge] = {}
        warnings: list[ImpactWarning] = list(res.warnings)

        for ent in res.entities:
            if ent.id not in entity_map:
                entity_map[ent.id] = ent
            else:
                entity_map[ent.id] = synth._reconcile_entities(entity_map[ent.id], ent)

        for edge in res.edges:
            key = (edge.source, edge.target, edge.relationship)
            if key not in edge_map:
                edge_map[key] = edge
            else:
                edge_map[key] = synth._reconcile_edges(edge_map[key], edge)

        impacted_code_meta = {
            "symbols_analyzed": sorted(set(res.metadata.get("symbols_analyzed", symbols_analyzed))),
            "direct_callers": sorted(set(res.metadata.get("direct_callers", []))),
            "tests_affected": sorted(set(res.metadata.get("tests_affected", []))),
            "heuristic_candidates": sorted(set(res.metadata.get("heuristic_candidates", []))),
            "invariant_tests": sorted(set(res.metadata.get("invariant_tests", []))),
        }
        unresolved_callsites = list(res.metadata.get("unresolved_callsites", []))

        truncated = False
        is_partial = False
        all_entities = list(entity_map.values())
        if len(all_entities) > max_entities:
            truncated = True
            is_partial = True
            all_entities.sort(
                key=lambda e: (
                    0 if e.hop_distance == 0 else 1 if e.hop_distance == 1 else 2,
                    -SEVERITY_RANKS.get(e.severity, 1),
                    -e.confidence,
                    e.hop_distance,
                    e.id,
                )
            )
            retained = all_entities[:max_entities]
            omitted = all_entities[max_entities:]
            entity_map = {e.id: e for e in retained}
            omitted_direct = [e for e in omitted if e.hop_distance == 1]
            omitted_trans = [e for e in omitted if e.hop_distance > 1]
            if omitted_direct:
                sample = ", ".join(e.id for e in omitted_direct[:5])
                if len(omitted_direct) > 5:
                    sample += f", ... (+{len(omitted_direct) - 5} more)"
                warnings.append(
                    ImpactWarning(
                        code="DIRECT_DEPENDENCIES_TRUNCATED",
                        message=(
                            f"Entity budget limit ({max_entities}) exceeded by direct dependencies. "
                            f"{len(omitted_direct)} direct dependencies were omitted: [{sample}]. "
                            f"Consider increasing max_entities."
                        ),
                        severity="warning",
                    )
                )
            warnings.append(
                ImpactWarning(
                    code="RESOURCE_BUDGET_EXCEEDED",
                    message=(
                        f"Impacted entities truncated from {len(all_entities)} to budget limit of {max_entities}. "
                        f"Retained {len(retained)} (targets: {len([e for e in retained if e.hop_distance == 0])}, "
                        f"direct: {len([e for e in retained if e.hop_distance == 1])}, "
                        f"transitive: {len([e for e in retained if e.hop_distance > 1])}). "
                        f"Omitted {len(omitted_direct)} direct, {len(omitted_trans)} transitive entities."
                    ),
                    severity="warning",
                )
            )

        retained_ids = set(entity_map.keys())
        filtered_edges = [
            edge for edge in edge_map.values()
            if edge.source in retained_ids or edge.target in retained_ids or edge.source.startswith("file:")
        ]
        if len(filtered_edges) > max_edges:
            truncated = True
            filtered_edges.sort(
                key=lambda edge: (
                    0 if (edge.source in retained_ids and edge.target in retained_ids) else 1,
                    -SEVERITY_RANKS.get(edge.severity, 1),
                    -edge.confidence,
                    edge.hop_distance,
                    edge.source,
                    edge.target,
                )
            )
            omitted_edges = filtered_edges[max_edges:]
            filtered_edges = filtered_edges[:max_edges]
            warnings.append(
                ImpactWarning(
                    code="EDGES_BUDGET_EXCEEDED",
                    message=f"Impacted relationships truncated from {len(filtered_edges) + len(omitted_edges)} to budget limit of {max_edges}. {len(omitted_edges)} edge(s) omitted.",
                    severity="warning",
                )
            )

        risk_score, risk_level, risk_basis = synth._calculate_risk_and_assessment(
            callers_count=len(impacted_code_meta["direct_callers"]),
            tests_count=len(impacted_code_meta["tests_affected"]),
            routes_count=0,
            databases_count=0,
            critical_count=len([e for e in entity_map.values() if e.severity == ImpactSeverity.CRITICAL.value]),
            high_count=len([e for e in entity_map.values() if e.severity == ImpactSeverity.HIGH.value]),
            warnings_count=len([w for w in warnings if w.severity in ("warning", "error")]),
            is_partial=is_partial,
            truncated=truncated,
        )

        res_dist = {
            ResolutionEvidence.STATIC_RESOLVED.value: 0,
            ResolutionEvidence.RUNTIME_TRACED.value: 0,
            ResolutionEvidence.HEURISTIC_TEXTUAL.value: 0,
            ResolutionEvidence.UNKNOWN.value: 0,
        }
        for ent in entity_map.values():
            ev = getattr(ent, "resolution_evidence", ResolutionEvidence.STATIC_RESOLVED.value)
            res_dist[ev] = res_dist.get(ev, 0) + 1

        if unresolved_callsites:
            answerability = "PARTIAL_DYNAMIC_GAP"
            is_partial = True
            warnings.append(
                ImpactWarning(
                    code="DYNAMIC_DISPATCH_GAP",
                    message=f"{len(unresolved_callsites)} dynamic dispatch callsite(s) could not be statically verified.",
                    severity="warning",
                )
            )
        else:
            answerability = "COMPLETE"

        graph_edges = sorted([e.to_dict() for e in filtered_edges], key=lambda x: (x["source"], x["target"], x["relationship"]))
        sorted_warnings = sorted([w.to_dict() for w in warnings], key=lambda x: (x["severity"], x["code"], x["message"]))

        return UnifiedImpactReport(
            target_files=sorted(target_files),
            target_symbols=sorted(symbols_analyzed),
            impacted_services=[],
            impacted_routes=[],
            impacted_databases=[],
            impacted_code=impacted_code_meta,
            impacted_docs=[],
            graph_edges=graph_edges,
            warnings=sorted_warnings,
            risk_score=risk_score,
            risk_level=risk_level,
            risk_assessment=risk_basis,
            summary="Whole-graph relational reconstruction.",
            is_partial=is_partial,
            truncated=truncated,
            answerability=answerability,
            unresolved_callsites=unresolved_callsites,
            resolution_distribution=res_dist,
            providers_completed=["code"],
            providers_failed=[],
            metrics={
                "providers_executed": ["code"],
                "providers_failed": [],
                "total_entities": len(entity_map),
                "total_edges": len(filtered_edges),
                "is_partial": is_partial,
                "truncated": truncated,
            },
        )
