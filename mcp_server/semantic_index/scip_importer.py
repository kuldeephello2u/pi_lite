"""scip_importer.py: Generation-Safe SCIP Bundle Importer & Isolated Store (Phase 12C.4).

Contract Version: ``12c.scip_bridge.v1``.

Imports binary ``.scip`` protobuf indexes produced by external compiler-backed tools
(``scip-go``, ``scip-typescript``) into an isolated SQLite store with strict security
boundaries, content/snapshot freshness verification, atomic generation publication,
pinned reader isolation, and explicit relationship taxonomy. Never mutates or imports
production analyzers (`mcp_server/impact/`).
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import hashlib
import json
import os
from pathlib import Path
import posixpath
import re
import resource
import shutil
import sqlite3
import subprocess
import tempfile
import time
from typing import Any, Iterator, Mapping, Optional, Sequence
from urllib.parse import unquote, urlparse

from .errors import (
    GenerationIntegrityError,
    GenerationNotFoundError,
    IndexCorruptionError,
    SnapshotStaleError,
)
from .fingerprint import (
    SourceSnapshot,
    canonical_workspace_id,
    capture_source_snapshot,
)
from .schema import apply_sqlite_pragmas
from .scip_codec import (
    CALLABLE_SYMBOL_KINDS,
    PACKAGE_MODULE_KINDS,
    TYPE_SYMBOL_KINDS,
    ScipDocument,
    ScipIndex,
    ScipOccurrence,
    ScipRange,
    ScipSymbolInformation,
    ScipSymbolRole,
    decode_scip_bytes,
    parse_scip_symbol_descriptor,
)
from .store import GenerationState

SCIP_BRIDGE_SCHEMA_VERSION = "12c.scip_bridge.v1"

_ALLOWED_BUILD_CACHE_MARKERS: tuple[str, ...] = (
    "/.cache/go-build/",
    "/go/pkg/mod/",
    "/pkg/mod/",
    "/usr/local/go/src/",
    "/usr/lib/go/",
)

_ALLOWED_EXTERNAL_REPO_PREFIXES: tuple[str, ...] = (
    "node_modules/",
    "deno/",
    "vendor/",
)

_TEST_FILE_RE = re.compile(
    r"(?:^|/)(?:tests?|__tests__|spec|__mocks__)(?:/|$)"
    r"|(?:_test\.go|\.(?:test|spec)\.(?:ts|tsx|js|jsx|mjs|cjs))$",
    re.IGNORECASE,
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _peak_rss_mb() -> float:
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2)


class ProvenanceCompleteness(str, Enum):
    COMPLETE = "COMPLETE"
    PARTIAL_NO_DOC_TEXT = "PARTIAL_NO_DOC_TEXT"
    PARTIAL_MISSING_PROJECT_ROOT = "PARTIAL_MISSING_PROJECT_ROOT"
    PARTIAL_MIXED = "PARTIAL_MIXED"


class SourceAuthenticityStatus(str, Enum):
    SOURCE_CONTENT_VERIFIED = "SOURCE_CONTENT_VERIFIED"
    SNAPSHOT_ATTESTED = "SNAPSHOT_ATTESTED"
    SOURCE_CORRESPONDENCE_UNPROVEN = "SOURCE_CORRESPONDENCE_UNPROVEN"


class ScipEdgeRelationship(str, Enum):
    CALLS = "calls"
    COVERS_TEST = "covers_test"
    DISPATCHES_INDIRECT = "dispatches_indirect"
    EXPOSES_PACKAGE = "exposes_package"
    REFERENCES_TYPE = "references_type"
    REFERENCES_SYMBOL = "references_symbol"


SCIP_BRIDGE_DDL = """
CREATE TABLE IF NOT EXISTS schema_info (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scip_generations (
    generation_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    workspace_root TEXT NOT NULL,
    state TEXT NOT NULL,
    source_snapshot_hash TEXT NOT NULL,
    provenance_completeness TEXT NOT NULL,
    source_authenticity TEXT NOT NULL,
    is_authoritative INTEGER NOT NULL,
    scip_bundle_sha256 TEXT NOT NULL,
    protocol_version INTEGER NOT NULL,
    provider_name TEXT NOT NULL,
    provider_version TEXT NOT NULL,
    project_root TEXT NOT NULL,
    indexed_docs_count INTEGER NOT NULL,
    skipped_external_count INTEGER NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS active_scip_generation (
    workspace_id TEXT PRIMARY KEY,
    generation_id TEXT NOT NULL REFERENCES scip_generations(generation_id) ON DELETE RESTRICT,
    activated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scip_documents (
    generation_id TEXT NOT NULL REFERENCES scip_generations(generation_id) ON DELETE CASCADE,
    rel_path TEXT NOT NULL,
    language TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    has_doc_text INTEGER NOT NULL,
    text_verified INTEGER NOT NULL,
    position_encoding INTEGER NOT NULL,
    is_test INTEGER NOT NULL,
    PRIMARY KEY (generation_id, rel_path)
);

CREATE TABLE IF NOT EXISTS scip_symbols (
    generation_id TEXT NOT NULL REFERENCES scip_generations(generation_id) ON DELETE CASCADE,
    symbol TEXT NOT NULL,
    rel_path TEXT NOT NULL,
    name TEXT NOT NULL,
    kind INTEGER NOT NULL,
    display_name TEXT NOT NULL,
    enclosing_symbol TEXT NOT NULL,
    suffix TEXT NOT NULL,
    is_local INTEGER NOT NULL,
    is_external INTEGER NOT NULL,
    PRIMARY KEY (generation_id, symbol, rel_path)
);

CREATE TABLE IF NOT EXISTS scip_occurrences (
    generation_id TEXT NOT NULL REFERENCES scip_generations(generation_id) ON DELETE CASCADE,
    rel_path TEXT NOT NULL,
    seq INTEGER NOT NULL,
    symbol TEXT NOT NULL,
    start_line INTEGER NOT NULL,
    start_char INTEGER NOT NULL,
    end_line INTEGER NOT NULL,
    end_char INTEGER NOT NULL,
    enc_start_line INTEGER NOT NULL,
    enc_start_char INTEGER NOT NULL,
    enc_end_line INTEGER NOT NULL,
    enc_end_char INTEGER NOT NULL,
    symbol_roles INTEGER NOT NULL,
    syntax_kind INTEGER NOT NULL,
    enclosing_symbol TEXT NOT NULL,
    PRIMARY KEY (generation_id, rel_path, seq)
);

CREATE TABLE IF NOT EXISTS scip_edges (
    generation_id TEXT NOT NULL REFERENCES scip_generations(generation_id) ON DELETE CASCADE,
    edge_id TEXT NOT NULL,
    src_rel_path TEXT NOT NULL,
    src_symbol TEXT NOT NULL,
    dst_symbol TEXT NOT NULL,
    dst_rel_path TEXT NOT NULL,
    dst_name TEXT NOT NULL,
    relationship TEXT NOT NULL,
    raw_kind TEXT NOT NULL,
    confidence REAL NOT NULL,
    start_line INTEGER NOT NULL,
    start_char INTEGER NOT NULL,
    end_line INTEGER NOT NULL,
    end_char INTEGER NOT NULL,
    is_test INTEGER NOT NULL,
    provenance_json TEXT NOT NULL,
    PRIMARY KEY (generation_id, edge_id)
);

CREATE TABLE IF NOT EXISTS scip_skipped_external_docs (
    generation_id TEXT NOT NULL REFERENCES scip_generations(generation_id) ON DELETE CASCADE,
    raw_path TEXT NOT NULL,
    category TEXT NOT NULL,
    reason TEXT NOT NULL,
    PRIMARY KEY (generation_id, raw_path)
);

CREATE INDEX IF NOT EXISTS idx_scip_edges_gen_dst
    ON scip_edges(generation_id, dst_rel_path, dst_name, relationship);
CREATE INDEX IF NOT EXISTS idx_scip_edges_gen_dst_sym
    ON scip_edges(generation_id, dst_symbol, relationship);
CREATE INDEX IF NOT EXISTS idx_scip_edges_gen_src
    ON scip_edges(generation_id, src_rel_path, relationship);
CREATE INDEX IF NOT EXISTS idx_scip_syms_gen_name
    ON scip_symbols(generation_id, rel_path, name);
"""


@dataclass(frozen=True)
class ScipImportMetrics:
    generation_id: str
    workspace_id: str
    provider_name: str
    provider_version: str
    protocol_version: int
    provenance_completeness: str
    source_authenticity: str
    is_authoritative: bool
    source_snapshot_hash: str
    scip_bundle_sha256: str
    indexed_docs_count: int
    skipped_external_docs_count: int
    symbols_count: int
    duplicate_symbols_count: int
    occurrences_count: int
    edges_count: int
    decode_ms: float
    verify_ms: float
    extract_ms: float
    persist_ms: float
    total_import_ms: float
    peak_rss_mb: float
    db_footprint_bytes: int
    enclosing_fallback_ms: float = 0.0
    enclosing_mapped_count: int = 0


@dataclass(frozen=True)
class ScipEvidenceEdge:
    edge_id: str
    src_rel_path: str
    src_symbol: str
    dst_symbol: str
    dst_rel_path: str
    dst_name: str
    relationship: str
    raw_kind: str
    confidence: float
    start_line: int
    start_char: int
    end_line: int
    end_char: int
    is_test: bool
    via_interface: str = ""
    provenance: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ScipQueryResult:
    status: str  # OK | OK_UNVERIFIED | UNAVAILABLE | REJECTED_STALE | REJECTED_PARTIAL_PROVENANCE | REJECTED_UNPROVEN_SOURCE | REJECTED_MIXED_GENERATIONS | TARGET_NOT_FOUND
    reason: str
    generation_id: Optional[str] = None
    provider_name: str = ""
    provider_version: str = ""
    provenance_completeness: str = ""
    source_authenticity: str = ""
    is_authoritative: bool = False
    source_snapshot_hash: str = ""
    target_files: tuple[str, ...] = ()
    target_symbols: tuple[str, ...] = ()
    resolved_target_symbols: tuple[str, ...] = ()
    edges: tuple[ScipEvidenceEdge, ...] = ()
    query_ms: float = 0.0


def _parse_project_root_uri(raw_root: str) -> Optional[Path]:
    if not raw_root:
        return None
    if "\x00" in raw_root:
        raise GenerationIntegrityError("NULL_BYTE_IN_SCIP_PROJECT_ROOT")
    if raw_root.startswith("file://"):
        parsed = urlparse(raw_root)
        path_str = unquote(parsed.path or "")
        if parsed.netloc and parsed.netloc not in ("", "localhost"):
            raise GenerationIntegrityError(f"UNSUPPORTED_SCIP_PROJECT_ROOT_NETLOC:{parsed.netloc}")
        if not path_str:
            raise GenerationIntegrityError(f"EMPTY_SCIP_PROJECT_ROOT_URI:{raw_root}")
        return Path(path_str).resolve()
    return Path(raw_root).resolve()


def _classify_and_normalize_doc_path(
    raw_path: str,
    workspace_root: Path,
    project_root_path: Optional[Path],
) -> tuple[str, Optional[str], Optional[str]]:
    """Validate and normalize a SCIP Document.relative_path.

    Returns ``(rel_path_or_raw, skip_category, skip_reason)``.
    Raises ``GenerationIntegrityError`` on traversal escapes, null bytes, UNC paths,
    or symlink escapes outside ``workspace_root``.
    """
    if not raw_path:
        raise GenerationIntegrityError("EMPTY_SCIP_DOCUMENT_PATH")
    if "\x00" in raw_path:
        raise GenerationIntegrityError(f"NULL_BYTE_IN_SCIP_PATH:{raw_path!r}")
    if raw_path.startswith("\\\\") or raw_path.startswith("//"):
        raise GenerationIntegrityError(f"UNC_PATH_REJECTED:{raw_path}")

    posix_raw = raw_path.replace("\\", "/")
    canonical_ws = workspace_root.resolve()

    if posix_raw.startswith("file://"):
        parsed = urlparse(posix_raw)
        posix_raw = unquote(parsed.path or "")

    # Allow clean relativization when indexer emitted absolute paths inside project/workspace
    if posix_raw.startswith("/"):
        abs_cand = Path(posix_raw)
        abs_norm_str = posixpath.normpath(posix_raw)
        try:
            rel_cand = abs_cand.resolve().relative_to(canonical_ws).as_posix()
            return _verify_workspace_rel_path(rel_cand, canonical_ws)
        except ValueError:
            # Check strict toolchain cache markers on canonical normalized path
            for marker in _ALLOWED_BUILD_CACHE_MARKERS:
                if marker in abs_norm_str:
                    return (raw_path, "EXTERNAL_BUILD_CACHE", f"TOOLCHAIN_CACHE_EXCLUDED:{marker.strip('/')}")
            raise GenerationIntegrityError(f"SCIP_ABSOLUTE_PATH_OUTSIDE_WORKSPACE:{raw_path}")

    norm_rel = posixpath.normpath(posix_raw)
    if norm_rel in ("", "."):
        raise GenerationIntegrityError(f"INVALID_SCIP_DOCUMENT_PATH:{raw_path}")

    if norm_rel.startswith("../") or norm_rel == "..":
        # scip-go leaks build cache references as ../../../home/<user>/.cache/go-build/...
        resolved_candidate = posixpath.normpath(posixpath.join(str(canonical_ws), norm_rel))
        for marker in _ALLOWED_BUILD_CACHE_MARKERS:
            if marker in resolved_candidate:
                return (raw_path, "EXTERNAL_BUILD_CACHE", f"TOOLCHAIN_CACHE_EXCLUDED:{marker.strip('/')}")
        raise GenerationIntegrityError(f"SCIP_PATH_TRAVERSAL_ESCAPE:{raw_path}")

    # Quarantine non-workspace dependency trees (node_modules, deno std, vendored deps)
    for ext_prefix in _ALLOWED_EXTERNAL_REPO_PREFIXES:
        if norm_rel.startswith(ext_prefix) or f"/{ext_prefix}" in norm_rel:
            return (norm_rel, "EXTERNAL_DEPENDENCY", f"EXTERNAL_PREFIX_EXCLUDED:{ext_prefix.rstrip('/')}")

    return _verify_workspace_rel_path(norm_rel, canonical_ws)


def _verify_workspace_rel_path(norm_rel: str, canonical_ws: Path) -> tuple[str, None, None]:
    candidate = canonical_ws / norm_rel
    # Walk components up to existing parts to catch intermediate/leaf symlink escapes
    probe = canonical_ws
    for part in Path(norm_rel).parts:
        if part in ("", "."):
            continue
        if part == "..":
            raise GenerationIntegrityError(f"SCIP_PATH_TRAVERSAL_ESCAPE:{norm_rel}")
        probe = probe / part
        if probe.is_symlink() or probe.exists():
            resolved = probe.resolve()
            if resolved != canonical_ws and canonical_ws not in resolved.parents:
                raise GenerationIntegrityError(f"SCIP_SYMLINK_ESCAPE:{norm_rel}->{resolved}")
    final_resolved = candidate.resolve()
    if final_resolved != canonical_ws and canonical_ws not in final_resolved.parents:
        raise GenerationIntegrityError(f"SCIP_RESOLVED_PATH_ESCAPE:{norm_rel}->{final_resolved}")
    return (norm_rel, None, None)


def _edge_id(*parts: Any) -> str:
    h = hashlib.sha256()
    for p in parts:
        h.update(str(p).encode("utf-8", errors="replace"))
        h.update(b"\x1f")
    return h.hexdigest()[:24]


_DECL_PREFIX_RE = re.compile(
    r"(?:^|[;{}])\s*(?:template\s*<[^>]*>\s*)?"
    r"(?:(?:virtual|static|inline|extern|explicit|constexpr|consteval|friend|async|pub)\s+)*"
    r"(?:[\w:<>~]+\s+[*&\s]*)$"
)
_DECL_END_RE = re.compile(r"(?:\boverride|\bfinal|=\s*(?:0|default|delete))\s*;\s*$")
_NON_CALL_OP_RE = re.compile(r"(?:&|->\*|\.\*|\b(?:decltype|sizeof|alignof|noexcept))\s*$")


def _find_cbm_binary() -> Optional[str]:
    # 1. Respect explicit env-var override (for CI and hermetic sandbox environments)
    env_override = os.environ.get("PI_LITE_CBM_BIN", "").strip()
    if env_override and Path(env_override).is_file() and os.access(env_override, os.X_OK):
        return env_override

    # 2. Worktree/repo local relative path
    repo_cand = Path(__file__).resolve().parents[2] / ".pi_lite" / "bin" / "codebase-memory-mcp"
    if repo_cand.is_file() and os.access(repo_cand, os.X_OK):
        return str(repo_cand)

    # 3. Main repo root discovery when running inside an isolated git worktree
    try:
        common_git = subprocess.check_output(
            ["git", "rev-parse", "--git-common-dir"],
            cwd=str(Path(__file__).resolve().parent),
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        if common_git:
            main_repo = Path(common_git).resolve().parent
            main_cand = main_repo / ".pi_lite" / "bin" / "codebase-memory-mcp"
            if main_cand.is_file() and os.access(main_cand, os.X_OK):
                return str(main_cand)
    except Exception:
        pass

    # 4. PATH lookup as fallback
    return shutil.which("codebase-memory-mcp")


def _resolve_enclosing_bodies_via_cbm(workspace_root: Path) -> dict[str, list[tuple[int, int]]]:
    """Use CBM's tree-sitter indexer in an isolated temp cache to obtain lexical function body ranges."""
    cbm_bin = _find_cbm_binary()
    if not cbm_bin:
        return {}
    bodies: dict[str, list[tuple[int, int]]] = {}
    try:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            env = dict(os.environ)
            env["HOME"] = str(td_path)
            env["XDG_DATA_HOME"] = str(td_path / "xdg_data")
            env["XDG_CACHE_HOME"] = str(td_path / "xdg_cache")
            proc = subprocess.run(
                [cbm_bin, "cli", "index_repository", json.dumps({"repo_path": str(workspace_root)})],
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            if proc.returncode != 0:
                return {}
            dbs = list(td_path.rglob("*.db"))
            if not dbs:
                return {}
            conn = sqlite3.connect(f"file:{dbs[0]}?mode=ro", uri=True)
            try:
                rows = conn.execute(
                    "SELECT file_path, start_line, end_line FROM nodes "
                    "WHERE label IN ('Function', 'Method') AND start_line > 0 AND end_line >= start_line"
                ).fetchall()
                for fpath, sl, el in rows:
                    rel = str(fpath).replace("\\", "/").lstrip("./")
                    bodies.setdefault(rel, []).append((int(sl) - 1, int(el) - 1))
            finally:
                conn.close()
    except Exception:
        return {}
    return bodies


def _looks_like_declaration_or_non_call(prefix: str, full_line: str, enc_sym: str) -> Optional[str]:
    """Return non-call raw_kind if occurrence context is a directive, address-of, or declaration."""
    stripped_line = full_line.lstrip()
    if stripped_line.startswith("#"):
        return "scip_macro_or_directive_reference"
    if _NON_CALL_OP_RE.search(prefix):
        return "scip_passive_callable_reference"
    if _DECL_END_RE.search(full_line):
        return "scip_declaration_reference"
    if _DECL_PREFIX_RE.search(prefix) and not re.search(r"\breturn\s+$", prefix):
        return "scip_declaration_reference"
    if enc_sym.startswith("file:") and "=" not in prefix and "return" not in prefix:
        return "scip_declaration_reference"
    return None


def _pick_enclosing_symbol(
    occ_range: Optional[ScipRange],
    fallback_enclosing: str,
    rel_path: str,
    scoped_defs: Sequence[tuple[ScipRange, str, int, int]],
) -> str:
    """Pick tightest enclosing non-package definition spanning ``occ_range``."""
    if occ_range is not None and scoped_defs:
        best_sym = ""
        best_key: Optional[tuple[int, int, int]] = None
        for enc_range, sym, is_pkg_level, area in scoped_defs:
            if enc_range.contains(occ_range):
                # Prefer non-package definitions (is_pkg_level == 0) then smallest line/char span
                rank = (is_pkg_level, area, enc_range.end_char - enc_range.start_char)
                if best_key is None or rank < best_key:
                    best_key = rank
                    best_sym = sym
        if best_sym:
            return best_sym
    if fallback_enclosing:
        return fallback_enclosing
    return f"file:{rel_path}"


def _extract_snippet_context(lines: list[str], occ_range: Optional[ScipRange]) -> tuple[str, str, str, bool]:
    """Return ``(line_prefix, token_text, post_ident_text, in_line_comment)`` safely."""
    if occ_range is None or occ_range.start_line < 0 or occ_range.start_line >= len(lines):
        return ("", "", "", False)
    line = lines[occ_range.start_line]
    sc = max(0, min(len(line), occ_range.start_char))
    ec = max(sc, min(len(line), occ_range.end_char if occ_range.end_line == occ_range.start_line else len(line)))
    prefix = line[:sc]
    token = line[sc:ec]
    suffix = line[ec:]
    stripped_prefix = prefix.lstrip()
    in_comment = stripped_prefix.startswith("//") or stripped_prefix.startswith("#") or stripped_prefix.startswith("*")
    return (prefix, token, suffix, in_comment)


def _strip_optional_generic_args(text: str) -> str:
    """Skip leading whitespace and balanced ``[...]`` / ``<...>`` type arguments."""
    s = text.lstrip()
    if not s or s[0] not in ("[", "<"):
        return s
    open_ch = s[0]
    close_ch = "]" if open_ch == "[" else ">"
    depth = 0
    for idx, ch in enumerate(s):
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return s[idx + 1:].lstrip()
    return s


def _is_import_statement_line(prefix: str, full_line: str) -> bool:
    stripped = full_line.lstrip()
    if stripped.startswith(("import ", "import(", "import\t", "import{")):
        return True
    if stripped.startswith("from ") and " import " in full_line:
        return True
    if "require(" in prefix:
        return True
    # Inside Go `import ( ... )` block, lines look like `"pkg/path"` or `alias "pkg/path"`
    if '"' in stripped and stripped.rstrip().endswith('"'):
        before_q = stripped.split('"', 1)[0].strip()
        if not before_q or before_q == "." or before_q == "_" or before_q.isidentifier():
            return True
    return False


class ScipBridgeStore:
    """Thread-safe isolated SQLite store implementing ``12c.scip_bridge.v1``."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)

    def _connect(self, *, read_only: bool = False) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, isolation_level=None)
        if not read_only:
            conn.execute("PRAGMA journal_mode = WAL;")
        apply_sqlite_pragmas(conn, read_only=read_only)
        return conn

    def initialize(self) -> None:
        with self._connect(read_only=False) as conn:
            conn.executescript(SCIP_BRIDGE_DDL)
            conn.execute(
                "INSERT OR IGNORE INTO schema_info (key, value) VALUES ('schema_version', ?)",
                (SCIP_BRIDGE_SCHEMA_VERSION,),
            )

    def db_footprint_bytes(self) -> int:
        total = 0
        for p in (
            self.db_path,
            Path(f"{self.db_path}-wal"),
            Path(f"{self.db_path}-shm"),
        ):
            if p.is_file():
                total += p.stat().st_size
        return total

    def verify_integrity(self) -> dict[str, Any]:
        """Run fail-closed SQLite quick_check and schema table verification."""
        if not self.db_path.is_file():
            raise IndexCorruptionError(f"SCIP_DB_MISSING:{self.db_path}")
        try:
            conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True, timeout=5.0)
        except sqlite3.Error as e:
            raise IndexCorruptionError(f"SCIP_DB_OPEN_FAILED:{e}") from e
        try:
            qc = conn.execute("PRAGMA quick_check;").fetchone()
            if not qc or str(qc[0]).lower() != "ok":
                raise IndexCorruptionError(f"SCIP_DB_QUICK_CHECK_FAILED:{qc}")
            tables = {
                str(r[0])
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            required = {
                "schema_info",
                "scip_generations",
                "active_scip_generation",
                "scip_documents",
                "scip_symbols",
                "scip_occurrences",
                "scip_edges",
                "scip_skipped_external_docs",
            }
            missing = sorted(required - tables)
            if missing:
                raise IndexCorruptionError(f"SCIP_DB_MISSING_TABLES:{','.join(missing)}")
            return {"status": "ok", "tables": sorted(tables)}
        except sqlite3.DatabaseError as e:
            raise IndexCorruptionError(f"SCIP_DB_CORRUPT:{e}") from e
        finally:
            conn.close()

    def get_active_generation_id(self, workspace_id: str) -> Optional[str]:
        if not self.db_path.is_file():
            return None
        conn = self._connect(read_only=True)
        try:
            row = conn.execute(
                "SELECT generation_id FROM active_scip_generation WHERE workspace_id = ?",
                (workspace_id,),
            ).fetchone()
            return str(row[0]) if row else None
        finally:
            conn.close()

    def get_generation_record(self, generation_id: str) -> Optional[dict[str, Any]]:
        if not self.db_path.is_file():
            return None
        conn = self._connect(read_only=True)
        try:
            row = conn.execute(
                """
                SELECT generation_id, workspace_id, workspace_root, state, source_snapshot_hash,
                       provenance_completeness, source_authenticity, is_authoritative,
                       scip_bundle_sha256, protocol_version, provider_name, provider_version,
                       project_root, indexed_docs_count, skipped_external_count, metadata_json, created_at
                FROM scip_generations WHERE generation_id = ?
                """,
                (generation_id,),
            ).fetchone()
            if not row:
                return None
            return {
                "generation_id": str(row[0]),
                "workspace_id": str(row[1]),
                "workspace_root": str(row[2]),
                "state": str(row[3]),
                "source_snapshot_hash": str(row[4]),
                "provenance_completeness": str(row[5]),
                "source_authenticity": str(row[6]),
                "is_authoritative": bool(int(row[7])),
                "scip_bundle_sha256": str(row[8]),
                "protocol_version": int(row[9]),
                "provider_name": str(row[10]),
                "provider_version": str(row[11]),
                "project_root": str(row[12]),
                "indexed_docs_count": int(row[13]),
                "skipped_external_count": int(row[14]),
                "metadata": json.loads(row[15] or "{}"),
                "created_at": str(row[16]),
            }
        finally:
            conn.close()

    def list_skipped_external_docs(self, generation_id: str) -> list[dict[str, str]]:
        conn = self._connect(read_only=True)
        try:
            rows = conn.execute(
                "SELECT raw_path, category, reason FROM scip_skipped_external_docs WHERE generation_id = ? ORDER BY raw_path",
                (generation_id,),
            ).fetchall()
            return [{"raw_path": str(r[0]), "category": str(r[1]), "reason": str(r[2])} for r in rows]
        finally:
            conn.close()

    @contextmanager
    def open_pinned_read_session(self, workspace_id: str) -> Iterator[tuple[sqlite3.Connection, str]]:
        """Pin an atomic read snapshot on the active SCIP generation across concurrent writes."""
        if not self.db_path.is_file():
            raise GenerationNotFoundError(f"SCIP_STORE_MISSING:{self.db_path}")
        conn = self._connect(read_only=True)
        try:
            conn.execute("BEGIN DEFERRED;")
            row = conn.execute(
                "SELECT generation_id FROM active_scip_generation WHERE workspace_id = ?",
                (workspace_id,),
            ).fetchone()
            if not row:
                raise GenerationNotFoundError(f"NO_ACTIVE_SCIP_GENERATION:{workspace_id}")
            gen_id = str(row[0])
            gen_row = conn.execute(
                "SELECT state FROM scip_generations WHERE generation_id = ?",
                (gen_id,),
            ).fetchone()
            if not gen_row or str(gen_row[0]) != GenerationState.ACTIVE.value:
                raise GenerationIntegrityError(f"ACTIVE_SCIP_GENERATION_INVALID_STATE:{gen_id}")
            yield (conn, gen_id)
            conn.execute("COMMIT;")
        except Exception:
            try:
                conn.execute("ROLLBACK;")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()

    def query_target(
        self,
        workspace_root: Path | str,
        target_files: Sequence[str],
        target_symbols: Sequence[str] = (),
        *,
        verify_freshness: bool = True,
        require_complete_provenance: bool = False,
        allow_unproven: bool = False,
        verify_integrity_check: bool = True,
        pinned_generation_id: Optional[str] = None,
    ) -> ScipQueryResult:
        """Query incoming semantic evidence for target files/symbols from active or pinned SCIP generation."""
        t0 = time.perf_counter()
        root = Path(workspace_root).resolve()
        ws_id = canonical_workspace_id(root)
        norm_files = tuple(sorted({Path(f).as_posix().lstrip("./") for f in target_files if f}))
        norm_syms = tuple(s for s in target_symbols if s)

        if not self.db_path.is_file():
            return ScipQueryResult(
                status="UNAVAILABLE",
                reason="SCIP_STORE_NOT_FOUND",
                target_files=norm_files,
                target_symbols=norm_syms,
                query_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            )

        if verify_integrity_check:
            self.verify_integrity()

        try:
            with self.open_pinned_read_session(ws_id) as (conn, active_gen_id):
                gen_id = pinned_generation_id or active_gen_id
                gen_row = conn.execute(
                    """
                    SELECT provider_name, provider_version, provenance_completeness,
                           source_authenticity, is_authoritative, source_snapshot_hash,
                           state, workspace_root
                    FROM scip_generations WHERE generation_id = ?
                    """,
                    (gen_id,),
                ).fetchone()
                if not gen_row:
                    return ScipQueryResult(
                        status="UNAVAILABLE",
                        reason=f"SCIP_GENERATION_NOT_FOUND:{gen_id}",
                        target_files=norm_files,
                        target_symbols=norm_syms,
                        query_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                    )
                (
                    prov_name,
                    prov_ver,
                    prov_comp,
                    src_auth,
                    is_auth_int,
                    indexed_snap_hash,
                    gen_state,
                    gen_ws_root,
                ) = (
                    str(gen_row[0]),
                    str(gen_row[1]),
                    str(gen_row[2]),
                    str(gen_row[3]),
                    bool(int(gen_row[4])),
                    str(gen_row[5]),
                    str(gen_row[6]),
                    str(gen_row[7]),
                )

                if gen_state != GenerationState.ACTIVE.value:
                    return ScipQueryResult(
                        status="REJECTED_STALE",
                        reason=f"NON_ACTIVE_SCIP_GENERATION:{gen_state}",
                        generation_id=gen_id,
                        provider_name=prov_name,
                        provider_version=prov_ver,
                        provenance_completeness=prov_comp,
                        source_authenticity=src_auth,
                        is_authoritative=False,
                        source_snapshot_hash=indexed_snap_hash,
                        target_files=norm_files,
                        target_symbols=norm_syms,
                        query_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                    )

                if Path(gen_ws_root).resolve() != root:
                    return ScipQueryResult(
                        status="REJECTED_STALE",
                        reason=f"WORKSPACE_RELOCATED:{gen_ws_root}!={root}",
                        generation_id=gen_id,
                        provider_name=prov_name,
                        provider_version=prov_ver,
                        provenance_completeness=prov_comp,
                        source_authenticity=src_auth,
                        is_authoritative=False,
                        source_snapshot_hash=indexed_snap_hash,
                        target_files=norm_files,
                        target_symbols=norm_syms,
                        query_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                    )

                if not is_auth_int and not allow_unproven:
                    return ScipQueryResult(
                        status="REJECTED_UNPROVEN_SOURCE",
                        reason=f"UNPROVEN_SCIP_SOURCE_CORRESPONDENCE:{src_auth}",
                        generation_id=gen_id,
                        provider_name=prov_name,
                        provider_version=prov_ver,
                        provenance_completeness=prov_comp,
                        source_authenticity=src_auth,
                        is_authoritative=False,
                        source_snapshot_hash=indexed_snap_hash,
                        target_files=norm_files,
                        target_symbols=norm_syms,
                        query_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                    )

                if require_complete_provenance and prov_comp != ProvenanceCompleteness.COMPLETE.value:
                    return ScipQueryResult(
                        status="REJECTED_PARTIAL_PROVENANCE",
                        reason=f"INCOMPLETE_SCIP_PROVENANCE:{prov_comp}",
                        generation_id=gen_id,
                        provider_name=prov_name,
                        provider_version=prov_ver,
                        provenance_completeness=prov_comp,
                        source_authenticity=src_auth,
                        is_authoritative=is_auth_int,
                        source_snapshot_hash=indexed_snap_hash,
                        target_files=norm_files,
                        target_symbols=norm_syms,
                        query_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                    )

                if verify_freshness:
                    doc_rows = conn.execute(
                        "SELECT rel_path, content_sha256 FROM scip_documents WHERE generation_id = ? ORDER BY rel_path",
                        (gen_id,),
                    ).fetchall()
                    for rel_p, expected_sha in doc_rows:
                        disk_path = root / str(rel_p)
                        if not disk_path.is_file():
                            return ScipQueryResult(
                                status="REJECTED_STALE",
                                reason=f"WORKSPACE_DOCUMENT_DELETED:{rel_p}",
                                generation_id=gen_id,
                                provider_name=prov_name,
                                provider_version=prov_ver,
                                provenance_completeness=prov_comp,
                                source_authenticity=src_auth,
                                is_authoritative=False,
                                source_snapshot_hash=indexed_snap_hash,
                                target_files=norm_files,
                                target_symbols=norm_syms,
                                query_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                            )
                        cur_sha = _sha256_bytes(disk_path.read_bytes())
                        if cur_sha != str(expected_sha):
                            return ScipQueryResult(
                                status="REJECTED_STALE",
                                reason=f"WORKSPACE_DOCUMENT_MODIFIED:{rel_p}",
                                generation_id=gen_id,
                                provider_name=prov_name,
                                provider_version=prov_ver,
                                provenance_completeness=prov_comp,
                                source_authenticity=src_auth,
                                is_authoritative=False,
                                source_snapshot_hash=indexed_snap_hash,
                                target_files=norm_files,
                                target_symbols=norm_syms,
                                query_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                            )
                    live_snap = capture_source_snapshot(root, allow_non_git_walk=True)
                    if not live_snap.is_valid or live_snap.digest() != indexed_snap_hash:
                        return ScipQueryResult(
                            status="REJECTED_STALE",
                            reason="WORKSPACE_SNAPSHOT_CHANGED_SINCE_SCIP_IMPORT",
                            generation_id=gen_id,
                            provider_name=prov_name,
                            provider_version=prov_ver,
                            provenance_completeness=prov_comp,
                            source_authenticity=src_auth,
                            is_authoritative=False,
                            source_snapshot_hash=indexed_snap_hash,
                            target_files=norm_files,
                            target_symbols=norm_syms,
                            query_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                        )

                # Resolve target symbol IDs declared in target_files matching target_symbols
                resolved_syms: set[str] = set()
                if norm_files:
                    placeholders = ",".join("?" for _ in norm_files)
                    sym_rows = conn.execute(
                        f"SELECT symbol, name, suffix, rel_path FROM scip_symbols WHERE generation_id = ? AND rel_path IN ({placeholders}) AND is_local = 0",
                        (gen_id, *norm_files),
                    ).fetchall()
                    for sym_s, sym_name, sym_suf, _ in sym_rows:
                        if not norm_syms:
                            resolved_syms.add(str(sym_s))
                        else:
                            for q in norm_syms:
                                q_leaf = q.split("::")[-1].split(".")[-1].split("#")[-1].rstrip("()")
                                if q == str(sym_s) or q == str(sym_name) or q_leaf == str(sym_name):
                                    resolved_syms.add(str(sym_s))
                elif norm_syms:
                    for q in norm_syms:
                        q_leaf = q.split("::")[-1].split(".")[-1].split("#")[-1].rstrip("()")
                        for r in conn.execute(
                            "SELECT symbol FROM scip_symbols WHERE generation_id = ? AND (symbol = ? OR name = ?) AND is_local = 0",
                            (gen_id, q, q_leaf),
                        ).fetchall():
                            resolved_syms.add(str(r[0]))

                # Also match package/module symbol for file-level imports when norm_files provided
                target_pkg_syms: set[str] = set()
                for s in resolved_syms:
                    if s.endswith("/"):
                        target_pkg_syms.add(s)
                if norm_files:
                    placeholders = ",".join("?" for _ in norm_files)
                    for (ps,) in conn.execute(
                        f"SELECT symbol FROM scip_symbols WHERE generation_id = ? AND rel_path IN ({placeholders}) AND suffix = '/'",
                        (gen_id, *norm_files),
                    ).fetchall():
                        target_pkg_syms.add(str(ps))

                query_syms = resolved_syms | target_pkg_syms
                collected: dict[str, ScipEvidenceEdge] = {}

                # Resolve interface / implementation indirect dispatches:
                # If resolved target symbol T implements interface symbol I (`dispatches_indirect` T -> I),
                # callers invoking I (`calls` / `covers_test` -> I) are indirect dispatchers of T.
                iface_to_impls: dict[str, set[str]] = {}
                if resolved_syms:
                    r_ph = ",".join("?" for _ in resolved_syms)
                    iface_rows = conn.execute(
                        f"""
                        SELECT src_symbol, dst_symbol
                        FROM scip_edges
                        WHERE generation_id = ? AND relationship = ? AND src_symbol IN ({r_ph})
                        """,
                        (gen_id, ScipEdgeRelationship.DISPATCHES_INDIRECT.value, *sorted(resolved_syms)),
                    ).fetchall()
                    for impl_sym, iface_sym in iface_rows:
                        iface_to_impls.setdefault(str(iface_sym), set()).add(str(impl_sym))

                if query_syms:
                    q_ph = ",".join("?" for _ in query_syms)
                    edge_rows = conn.execute(
                        f"""
                        SELECT edge_id, src_rel_path, src_symbol, dst_symbol, dst_rel_path, dst_name,
                               relationship, raw_kind, confidence, start_line, start_char, end_line, end_char,
                               is_test, provenance_json
                        FROM scip_edges
                        WHERE generation_id = ? AND dst_symbol IN ({q_ph})
                        ORDER BY src_rel_path, start_line, start_char, edge_id
                        """,
                        (gen_id, *sorted(query_syms)),
                    ).fetchall()
                    for r in edge_rows:
                        edge = _row_to_evidence_edge(r)
                        if edge.raw_kind == "scip_implementation" and edge.src_symbol in resolved_syms:
                            continue
                        if edge.dst_symbol in iface_to_impls and edge.relationship in (
                            ScipEdgeRelationship.CALLS.value,
                            ScipEdgeRelationship.COVERS_TEST.value,
                        ):
                            continue
                        collected[edge.edge_id] = edge

                if iface_to_impls:
                    i_ph = ",".join("?" for _ in iface_to_impls)
                    icall_rows = conn.execute(
                        f"""
                        SELECT edge_id, src_rel_path, src_symbol, dst_symbol, dst_rel_path, dst_name,
                               relationship, raw_kind, confidence, start_line, start_char, end_line, end_char,
                               is_test, provenance_json
                        FROM scip_edges
                        WHERE generation_id = ? AND relationship IN (?, ?) AND dst_symbol IN ({i_ph})
                        ORDER BY src_rel_path, start_line, start_char, edge_id
                        """,
                        (
                            gen_id,
                            ScipEdgeRelationship.CALLS.value,
                            ScipEdgeRelationship.COVERS_TEST.value,
                            *sorted(iface_to_impls),
                        ),
                    ).fetchall()
                    for r in icall_rows:
                        base = _row_to_evidence_edge(r)
                        ind_id = _edge_id("indirect_via_iface", base.src_rel_path, base.src_symbol, base.dst_symbol, base.start_line, base.start_char)
                        if ind_id not in collected:
                            collected[ind_id] = ScipEvidenceEdge(
                                edge_id=ind_id,
                                src_rel_path=base.src_rel_path,
                                src_symbol=base.src_symbol,
                                dst_symbol=",".join(sorted(iface_to_impls[base.dst_symbol])),
                                dst_rel_path=norm_files[0] if norm_files else "",
                                dst_name=base.dst_name,
                                relationship=ScipEdgeRelationship.DISPATCHES_INDIRECT.value,
                                raw_kind="scip_interface_dispatch",
                                confidence=0.92,
                                start_line=base.start_line,
                                start_char=base.start_char,
                                end_line=base.end_line,
                                end_char=base.end_char,
                                is_test=base.is_test,
                                via_interface=base.dst_symbol,
                                provenance={**base.provenance, "via_interface": base.dst_symbol},
                            )

                sorted_edges = tuple(
                    sorted(collected.values(), key=lambda e: (e.src_rel_path, e.start_line, e.start_char, e.relationship, e.edge_id))
                )
                return ScipQueryResult(
                    status="OK" if is_auth_int else "OK_UNVERIFIED",
                    reason="SCIP_BRIDGE_QUERY_SUCCESS" if is_auth_int else "SCIP_BRIDGE_UNVERIFIED_DIAGNOSTIC",
                    generation_id=gen_id,
                    provider_name=prov_name,
                    provider_version=prov_ver,
                    provenance_completeness=prov_comp,
                    source_authenticity=src_auth,
                    is_authoritative=is_auth_int,
                    source_snapshot_hash=indexed_snap_hash,
                    target_files=norm_files,
                    target_symbols=norm_syms,
                    resolved_target_symbols=tuple(sorted(resolved_syms)),
                    edges=sorted_edges,
                    query_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                )
        except GenerationNotFoundError as e:
            return ScipQueryResult(
                status="UNAVAILABLE",
                reason=str(e),
                target_files=norm_files,
                target_symbols=norm_syms,
                query_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            )


def _row_to_evidence_edge(r: Sequence[Any]) -> ScipEvidenceEdge:
    return ScipEvidenceEdge(
        edge_id=str(r[0]),
        src_rel_path=str(r[1]),
        src_symbol=str(r[2]),
        dst_symbol=str(r[3]),
        dst_rel_path=str(r[4]),
        dst_name=str(r[5]),
        relationship=str(r[6]),
        raw_kind=str(r[7]),
        confidence=float(r[8]),
        start_line=int(r[9]),
        start_char=int(r[10]),
        end_line=int(r[11]),
        end_char=int(r[12]),
        is_test=bool(int(r[13])),
        provenance=json.loads(str(r[14] or "{}")),
    )


class ScipBundleImporter:
    """Deterministic, fail-closed importer from ``.scip`` protobuf into ``ScipBridgeStore``."""

    def __init__(self, store: ScipBridgeStore) -> None:
        self.store = store
        self.store.initialize()

    def import_scip_file(
        self,
        workspace_root: Path | str,
        scip_path: Path | str,
        *,
        expected_snapshot: Optional[SourceSnapshot] = None,
        expected_file_hashes: Optional[Mapping[str, str]] = None,
        require_complete_provenance: bool = False,
        require_project_root: bool = False,
        require_authoritative_source: bool = False,
        build_config_metadata: Optional[Mapping[str, Any]] = None,
        fault_inject_stage: Optional[str] = None,
    ) -> ScipImportMetrics:
        scip_p = Path(scip_path)
        if not scip_p.is_file():
            raise IndexCorruptionError(f"SCIP_FILE_NOT_FOUND:{scip_p}")
        return self.import_scip_bytes(
            workspace_root,
            scip_p.read_bytes(),
            expected_snapshot=expected_snapshot,
            expected_file_hashes=expected_file_hashes,
            require_complete_provenance=require_complete_provenance,
            require_project_root=require_project_root,
            require_authoritative_source=require_authoritative_source,
            build_config_metadata=build_config_metadata,
            fault_inject_stage=fault_inject_stage,
        )

    def import_scip_bytes(
        self,
        workspace_root: Path | str,
        raw_bytes: bytes,
        *,
        expected_snapshot: Optional[SourceSnapshot] = None,
        expected_file_hashes: Optional[Mapping[str, str]] = None,
        require_complete_provenance: bool = False,
        require_project_root: bool = False,
        require_authoritative_source: bool = False,
        build_config_metadata: Optional[Mapping[str, Any]] = None,
        fault_inject_stage: Optional[str] = None,
    ) -> ScipImportMetrics:
        t_start = time.perf_counter()
        ws_root = Path(workspace_root).resolve()
        if not ws_root.is_dir():
            raise GenerationIntegrityError(f"WORKSPACE_ROOT_NOT_FOUND:{ws_root}")
        ws_id = canonical_workspace_id(ws_root)

        # 1. Decode protobuf strictly
        t_dec0 = time.perf_counter()
        bundle_sha = _sha256_bytes(raw_bytes)
        scip_index = decode_scip_bytes(raw_bytes)
        decode_ms = round((time.perf_counter() - t_dec0) * 1000.0, 3)

        # 2. Verify metadata, project_root, paths, doc.text & snapshot freshness
        t_ver0 = time.perf_counter()
        meta = scip_index.metadata
        raw_project_root = meta.project_root if meta else ""
        provider_name = meta.tool_name if meta else "unknown"
        provider_version = meta.tool_version if meta else "unknown"
        protocol_version = meta.version if meta else 0

        parsed_proj_root = _parse_project_root_uri(raw_project_root)
        if parsed_proj_root is None:
            if require_project_root:
                raise GenerationIntegrityError("MISSING_SCIP_PROJECT_ROOT")
        elif parsed_proj_root != ws_root:
            raise GenerationIntegrityError(
                f"SCIP_PROJECT_ROOT_MISMATCH:expected={ws_root}:actual={parsed_proj_root}"
            )

        live_snap = capture_source_snapshot(ws_root, allow_non_git_walk=True)
        if not live_snap.is_valid:
            raise SnapshotStaleError(f"WORKSPACE_SNAPSHOT_INVALID:{live_snap.invalid_reason}")
        if expected_snapshot is not None and live_snap.digest() != expected_snapshot.digest():
            raise SnapshotStaleError("EXPECTED_SOURCE_SNAPSHOT_MISMATCH")

        workspace_docs: list[tuple[str, ScipDocument, bytes, str, bool]] = []
        skipped_external: list[tuple[str, str, str]] = []
        seen_rel_paths: set[str] = set()

        for doc in sorted(scip_index.documents, key=lambda d: d.relative_path):
            norm_path, skip_cat, skip_reason = _classify_and_normalize_doc_path(
                doc.relative_path, ws_root, parsed_proj_root
            )
            if skip_cat is not None:
                skipped_external.append((doc.relative_path, skip_cat, skip_reason or skip_cat))
                continue
            if norm_path in seen_rel_paths:
                raise GenerationIntegrityError(f"DUPLICATE_SCIP_DOCUMENT:{norm_path}")
            seen_rel_paths.add(norm_path)

            disk_file = ws_root / norm_path
            if not disk_file.is_file():
                raise SnapshotStaleError(f"SCIP_DOCUMENT_MISSING_ON_DISK:{norm_path}")
            disk_bytes = disk_file.read_bytes()
            disk_sha = _sha256_bytes(disk_bytes)

            if expected_file_hashes is not None:
                exp_sha = expected_file_hashes.get(norm_path)
                if exp_sha is None:
                    raise SnapshotStaleError(f"UNEXPECTED_SCIP_DOCUMENT_NOT_IN_SNAPSHOT:{norm_path}")
                if exp_sha != disk_sha:
                    raise SnapshotStaleError(f"LIVE_FILE_CHANGED_VS_EXPECTED_HASH:{norm_path}")

            text_verified = False
            effective_has_text = doc.has_text or len(disk_bytes) == 0
            if doc.has_text or (len(disk_bytes) == 0 and doc.text == ""):
                if doc.has_text:
                    doc_text_sha = _sha256_bytes(doc.text.encode("utf-8"))
                    if doc_text_sha != disk_sha:
                        raise SnapshotStaleError(f"SCIP_DOC_TEXT_SHA256_MISMATCH:{norm_path}")
                    text_verified = True
                elif expected_snapshot is not None:
                    text_verified = True

            workspace_docs.append((norm_path, doc, disk_bytes, disk_sha, text_verified or effective_has_text))

        if expected_file_hashes is not None:
            for exp_rel in sorted(expected_file_hashes):
                if exp_rel not in seen_rel_paths:
                    if not (ws_root / exp_rel).is_file():
                        raise SnapshotStaleError(f"SNAPSHOT_FILE_DELETED:{exp_rel}")

        all_have_text = bool(workspace_docs) and all(d[1].has_text or len(d[2]) == 0 for d in workspace_docs)
        if parsed_proj_root is None and not all_have_text:
            provenance_completeness = ProvenanceCompleteness.PARTIAL_MIXED.value
        elif parsed_proj_root is None:
            provenance_completeness = ProvenanceCompleteness.PARTIAL_MISSING_PROJECT_ROOT.value
        elif not all_have_text:
            provenance_completeness = ProvenanceCompleteness.PARTIAL_NO_DOC_TEXT.value
        else:
            provenance_completeness = ProvenanceCompleteness.COMPLETE.value

        if require_complete_provenance and provenance_completeness != ProvenanceCompleteness.COMPLETE.value:
            raise GenerationIntegrityError(f"STRICT_PROVENANCE_REQUIRED:{provenance_completeness}")

        if meta is not None and parsed_proj_root == ws_root and all_have_text and bool(workspace_docs):
            source_authenticity = SourceAuthenticityStatus.SOURCE_CONTENT_VERIFIED.value
            is_authoritative = True
        elif (
            meta is not None
            and parsed_proj_root == ws_root
            and expected_snapshot is not None
            and bool(workspace_docs)
        ):
            source_authenticity = SourceAuthenticityStatus.SNAPSHOT_ATTESTED.value
            is_authoritative = True
        else:
            source_authenticity = SourceAuthenticityStatus.SOURCE_CORRESPONDENCE_UNPROVEN.value
            is_authoritative = False

        if require_authoritative_source and not is_authoritative:
            raise SnapshotStaleError(f"AUTHORITATIVE_SOURCE_REQUIRED:{source_authenticity}")

        verify_ms = round((time.perf_counter() - t_ver0) * 1000.0, 3)

        # 3. Deterministic symbol + occurrence + classified edge extraction
        t_ext0 = time.perf_counter()
        sym_meta: dict[str, tuple[ScipSymbolInformation, str, str, int, bool]] = {}
        # Record external symbols first (may be enriched by doc.symbols if defined locally)
        for es in scip_index.external_symbols:
            parsed = parse_scip_symbol_descriptor(es.symbol)
            sym_meta[es.symbol] = (es, "", parsed.name, es.kind, True)

        # Track file contents per doc for syntax-verified callsite classification
        doc_lines_map: dict[str, list[str]] = {}
        doc_rows: list[tuple[Any, ...]] = []
        sym_rows_map: dict[tuple[str, str], tuple[Any, ...]] = {}
        occ_rows: list[tuple[Any, ...]] = []
        duplicate_symbols_count = 0

        for norm_path, doc, disk_bytes, disk_sha, text_verified in workspace_docs:
            is_test_doc = 1 if _TEST_FILE_RE.search(norm_path) else 0
            doc_lines_map[norm_path] = disk_bytes.decode("utf-8", errors="replace").splitlines()
            doc_rows.append((
                None,  # filled with gen_id
                norm_path,
                doc.language,
                disk_sha,
                1 if doc.has_text else 0,
                1 if text_verified else 0,
                int(doc.position_encoding),
                is_test_doc,
            ))
            for s in doc.symbols:
                parsed = parse_scip_symbol_descriptor(s.symbol)
                eff_name = s.display_name or parsed.name
                row_tuple = (
                    None,
                    s.symbol,
                    norm_path,
                    parsed.name,
                    int(s.kind),
                    eff_name,
                    s.enclosing_symbol,
                    parsed.suffix,
                    1 if parsed.is_local else 0,
                    0,
                )
                prev_sym = sym_rows_map.get((s.symbol, norm_path))
                if prev_sym is not None:
                    duplicate_symbols_count += 1
                    if not parsed.is_local and (prev_sym[4] != int(s.kind) or prev_sym[6] != s.enclosing_symbol):
                        raise GenerationIntegrityError(
                            f"CONFLICTING_DUPLICATE_SCIP_SYMBOL:{norm_path}:{s.symbol}:{prev_sym[4]}!={int(s.kind)}"
                        )
                    continue
                sym_meta[s.symbol] = (s, norm_path, eff_name, s.kind, False)
                sym_rows_map[(s.symbol, norm_path)] = row_tuple

            # Register global non-local definitions whose SymbolInformation omitted an entry
            for occ in doc.occurrences:
                if (occ.symbol_roles & ScipSymbolRole.DEFINITION) and occ.symbol and not occ.symbol.startswith("local "):
                    if (occ.symbol, norm_path) not in sym_rows_map:
                        parsed = parse_scip_symbol_descriptor(occ.symbol)
                        existing = sym_meta.get(occ.symbol)
                        kind_v = existing[3] if existing else 0
                        disp_v = existing[0].display_name if existing else parsed.name
                        enc_v = existing[0].enclosing_symbol if existing else ""
                        if not existing:
                            sym_meta[occ.symbol] = (
                                ScipSymbolInformation(symbol=occ.symbol, kind=kind_v, display_name=disp_v, enclosing_symbol=enc_v),
                                norm_path,
                                parsed.name,
                                kind_v,
                                False,
                            )
                        sym_rows_map[(occ.symbol, norm_path)] = (
                            None,
                            occ.symbol,
                            norm_path,
                            parsed.name,
                            int(kind_v),
                            disp_v or parsed.name,
                            enc_v,
                            parsed.suffix,
                            0,
                            0,
                        )

        # Record external symbol metadata referenced in relationships
        for es in scip_index.external_symbols:
            if (es.symbol, "") not in sym_rows_map:
                parsed = parse_scip_symbol_descriptor(es.symbol)
                sym_rows_map[(es.symbol, "")] = (
                    None,
                    es.symbol,
                    "",
                    parsed.name,
                    int(es.kind),
                    es.display_name or parsed.name,
                    es.enclosing_symbol,
                    parsed.suffix,
                    1 if parsed.is_local else 0,
                    1,
                )

        edges_map: dict[str, tuple[Any, ...]] = {}

        # 3a. Emit interface / implementation relationships from SymbolInformation
        for sym_str, (s_info, src_rel, _, _, is_ext) in sorted(sym_meta.items()):
            if is_ext or not src_rel:
                continue
            for rel_item in s_info.relationships:
                if not rel_item.is_implementation or not rel_item.symbol:
                    continue
                target_meta = sym_meta.get(rel_item.symbol)
                dst_parsed = parse_scip_symbol_descriptor(rel_item.symbol)
                dst_rel = target_meta[1] if target_meta else ""
                dst_name = dst_parsed.name
                eid = _edge_id("impl", src_rel, sym_str, rel_item.symbol)
                edges_map[eid] = (
                    None,
                    eid,
                    src_rel,
                    sym_str,
                    rel_item.symbol,
                    dst_rel,
                    dst_name,
                    ScipEdgeRelationship.DISPATCHES_INDIRECT.value,
                    "scip_implementation",
                    0.96,
                    0,
                    0,
                    0,
                    0,
                    1 if _TEST_FILE_RE.search(src_rel) else 0,
                    json.dumps(
                        {
                            "provider": provider_name,
                            "is_implementation": True,
                            "is_reference": rel_item.is_reference,
                        },
                        sort_keys=True,
                    ),
                )

        # 3b. Extract normalized occurrences & classify non-definition semantic edges
        enclosing_fallback_ms = 0.0
        enclosing_mapped_count = 0
        cbm_bodies: dict[str, list[tuple[int, int]]] = {}
        needs_enclosing_fallback = is_authoritative and any(
            not any((o.symbol_roles & ScipSymbolRole.DEFINITION) and o.enclosing_range is not None for o in d.occurrences)
            and any(not (o.symbol_roles & ScipSymbolRole.DEFINITION) for o in d.occurrences)
            for _, d, _, _, _ in workspace_docs
        )
        if needs_enclosing_fallback:
            t_fb0 = time.perf_counter()
            cbm_bodies = _resolve_enclosing_bodies_via_cbm(ws_root)
            enclosing_fallback_ms = round((time.perf_counter() - t_fb0) * 1000.0, 3)

        for norm_path, doc, _, _, _ in workspace_docs:
            lines = doc_lines_map[norm_path]
            is_test_doc = bool(_TEST_FILE_RE.search(norm_path))

            scoped_defs: list[tuple[ScipRange, str, int, int]] = []
            for occ in doc.occurrences:
                if (occ.symbol_roles & ScipSymbolRole.DEFINITION) and occ.enclosing_range is not None and occ.symbol and not occ.symbol.startswith("local "):
                    parsed = parse_scip_symbol_descriptor(occ.symbol)
                    s_entry = sym_meta.get(occ.symbol)
                    kind_v = s_entry[3] if s_entry else 0
                    is_pkg = 1 if (parsed.suffix == "/" or kind_v in PACKAGE_MODULE_KINDS) else 0
                    area = max(1, (occ.enclosing_range.end_line - occ.enclosing_range.start_line + 1))
                    scoped_defs.append((occ.enclosing_range, occ.symbol, is_pkg, area))

            if not scoped_defs and norm_path in cbm_bodies:
                callable_defs: list[tuple[int, str]] = []
                for occ in doc.occurrences:
                    if not (occ.symbol_roles & ScipSymbolRole.DEFINITION) or occ.range is None or not occ.symbol or occ.symbol.startswith("local "):
                        continue
                    parsed = parse_scip_symbol_descriptor(occ.symbol)
                    s_entry = sym_meta.get(occ.symbol)
                    kind_v = s_entry[3] if s_entry else 0
                    if parsed.suffix == "()." or kind_v in CALLABLE_SYMBOL_KINDS or kind_v in (6, 9, 12):
                        callable_defs.append((occ.range.start_line, occ.symbol))
                for body_start, body_end in cbm_bodies[norm_path]:
                    hdr_end = min(body_end, body_start + 4)
                    matches = [sym for d_line, sym in callable_defs if body_start <= d_line <= hdr_end]
                    if len(matches) == 1:
                        area = max(1, body_end - body_start + 1)
                        scoped_defs.append((
                            ScipRange(start_line=body_start, start_char=0, end_line=body_end, end_char=10**6),
                            matches[0],
                            0,
                            area,
                        ))
                        enclosing_mapped_count += 1

            sorted_occs = sorted(
                doc.occurrences,
                key=lambda o: (
                    o.range.start_line if o.range else -1,
                    o.range.start_char if o.range else -1,
                    o.symbol,
                    o.symbol_roles,
                ),
            )
            for seq, occ in enumerate(sorted_occs):
                r = occ.range
                er = occ.enclosing_range
                s_meta = sym_meta.get(occ.symbol)
                fallback_enc = s_meta[0].enclosing_symbol if s_meta else ""
                enc_sym = _pick_enclosing_symbol(r, fallback_enc, norm_path, scoped_defs)

                occ_rows.append((
                    None,
                    norm_path,
                    seq,
                    occ.symbol,
                    r.start_line if r else -1,
                    r.start_char if r else -1,
                    r.end_line if r else -1,
                    r.end_char if r else -1,
                    er.start_line if er else -1,
                    er.start_char if er else -1,
                    er.end_line if er else -1,
                    er.end_char if er else -1,
                    int(occ.symbol_roles),
                    int(occ.syntax_kind),
                    enc_sym,
                ))

                # Definitions and local variables do not emit incoming cross-symbol reference edges
                if (occ.symbol_roles & ScipSymbolRole.DEFINITION) or not occ.symbol or occ.symbol.startswith("local "):
                    continue

                dst_parsed = parse_scip_symbol_descriptor(occ.symbol)
                dst_kind = s_meta[3] if s_meta else 0
                dst_rel = s_meta[1] if s_meta else ""
                dst_name = dst_parsed.name

                prefix, _, suffix, in_comment = _extract_snippet_context(lines, r)
                full_line = lines[r.start_line] if (r and 0 <= r.start_line < len(lines)) else ""
                if in_comment or occ.syntax_kind == 1:
                    continue

                is_import_role = bool(occ.symbol_roles & ScipSymbolRole.IMPORT)
                is_import_stmt = _is_import_statement_line(prefix, full_line)
                is_pkg_sym = dst_parsed.suffix == "/" or dst_kind in PACKAGE_MODULE_KINDS
                is_type_sym = dst_parsed.suffix == "#" or dst_kind in TYPE_SYMBOL_KINDS
                is_callable_sym = dst_parsed.suffix == "()." or dst_kind in CALLABLE_SYMBOL_KINDS

                after_generics = _strip_optional_generic_args(suffix)
                has_call_parens = after_generics.startswith("(")
                is_bound_or_chained_prop = suffix.lstrip().startswith(".")

                if is_import_role or is_import_stmt:
                    rel_kind = ScipEdgeRelationship.EXPOSES_PACKAGE.value
                    raw_kind = "scip_import"
                    conf = 0.99
                elif is_pkg_sym:
                    rel_kind = ScipEdgeRelationship.REFERENCES_SYMBOL.value
                    raw_kind = "scip_package_qualifier"
                    conf = 0.95
                elif is_type_sym:
                    # Distinguish type instantiations (`new ClassName(`) vs type annotations/constraints
                    stripped_pref = prefix.rstrip()
                    if (
                        dst_kind in (0, 7, 9)  # UNSPECIFIED/CLASS/CONSTRUCTOR
                        and has_call_parens
                        and re.search(r"\bnew\s*$", stripped_pref)
                    ):
                        rel_kind = (
                            ScipEdgeRelationship.COVERS_TEST.value
                            if (is_test_doc or (occ.symbol_roles & ScipSymbolRole.TEST))
                            else ScipEdgeRelationship.CALLS.value
                        )
                        raw_kind = "scip_constructor_call"
                        conf = 0.96
                    else:
                        rel_kind = ScipEdgeRelationship.REFERENCES_TYPE.value
                        raw_kind = "scip_type_reference"
                        conf = 0.98
                elif is_callable_sym:
                    non_call_kind = (
                        "scip_declaration_reference"
                        if (occ.symbol_roles & 16)
                        else _looks_like_declaration_or_non_call(prefix, full_line, enc_sym)
                    )
                    if has_call_parens and not is_bound_or_chained_prop and non_call_kind is None:
                        is_test_call = bool(
                            is_test_doc
                            or (occ.symbol_roles & ScipSymbolRole.TEST)
                            or "test" in enc_sym.lower().split("/")[-1]
                        )
                        rel_kind = (
                            ScipEdgeRelationship.COVERS_TEST.value
                            if is_test_call
                            else ScipEdgeRelationship.CALLS.value
                        )
                        raw_kind = "scip_test_call" if is_test_call else "scip_direct_call"
                        conf = 0.98
                    else:
                        rel_kind = ScipEdgeRelationship.REFERENCES_SYMBOL.value
                        raw_kind = non_call_kind or "scip_passive_callable_reference"
                        conf = 0.97
                else:
                    # Variables, fields, constants, properties (never auto-promoted to calls)
                    rel_kind = ScipEdgeRelationship.REFERENCES_SYMBOL.value
                    raw_kind = "scip_symbol_reference"
                    conf = 0.97

                sl = r.start_line if r else -1
                sc = r.start_char if r else -1
                el = r.end_line if r else -1
                ec = r.end_char if r else -1
                eid = _edge_id(rel_kind, norm_path, enc_sym, occ.symbol, sl, sc)
                edges_map[eid] = (
                    None,
                    eid,
                    norm_path,
                    enc_sym,
                    occ.symbol,
                    dst_rel,
                    dst_name,
                    rel_kind,
                    raw_kind,
                    conf,
                    sl,
                    sc,
                    el,
                    ec,
                    1 if is_test_doc else 0,
                    json.dumps(
                        {
                            "provider": provider_name,
                            "symbol_roles": int(occ.symbol_roles),
                            "has_call_parens": has_call_parens,
                            "is_import": is_import_role or is_import_stmt,
                        },
                        sort_keys=True,
                    ),
                )

        extract_ms = round((time.perf_counter() - t_ext0) * 1000.0, 3)

        build_cfg_dict = dict(build_config_metadata) if build_config_metadata else None
        gen_meta = {
            "tool_arguments": list(meta.tool_arguments) if meta else [],
            "external_symbols_count": len(scip_index.external_symbols),
            "duplicate_symbols_count": duplicate_symbols_count,
        }
        if build_cfg_dict is not None:
            gen_meta["build_config"] = build_cfg_dict

        # Deterministic generation ID bound to workspace + source snapshot + bundle digest + schema (+ build config)
        gen_id_parts = [
            ws_id,
            live_snap.digest(),
            bundle_sha,
            SCIP_BRIDGE_SCHEMA_VERSION,
            provider_name,
            provider_version,
        ]
        if build_cfg_dict and build_cfg_dict.get("build_config_sha256"):
            gen_id_parts.append(str(build_cfg_dict["build_config_sha256"]))
        gen_id = _sha256_bytes("|".join(gen_id_parts).encode("utf-8"))

        # 4. Atomic SQLite publication (BUILDING -> VALIDATED -> ACTIVE)
        t_per0 = time.perf_counter()
        conn = self.store._connect(read_only=False)
        try:
            conn.execute("BEGIN IMMEDIATE;")
            # Clean slate if deterministic same gen_id was previously BUILDING/RETIRED
            conn.execute("DELETE FROM scip_documents WHERE generation_id = ?", (gen_id,))
            conn.execute("DELETE FROM scip_symbols WHERE generation_id = ?", (gen_id,))
            conn.execute("DELETE FROM scip_occurrences WHERE generation_id = ?", (gen_id,))
            conn.execute("DELETE FROM scip_edges WHERE generation_id = ?", (gen_id,))
            conn.execute("DELETE FROM scip_skipped_external_docs WHERE generation_id = ?", (gen_id,))
            conn.execute(
                """
                INSERT OR REPLACE INTO scip_generations (
                    generation_id, workspace_id, workspace_root, state, source_snapshot_hash,
                    provenance_completeness, source_authenticity, is_authoritative,
                    scip_bundle_sha256, protocol_version, provider_name, provider_version,
                    project_root, indexed_docs_count, skipped_external_count, metadata_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    gen_id,
                    ws_id,
                    str(ws_root),
                    GenerationState.BUILDING.value,
                    live_snap.digest(),
                    provenance_completeness,
                    source_authenticity,
                    1 if is_authoritative else 0,
                    bundle_sha,
                    protocol_version,
                    provider_name,
                    provider_version,
                    raw_project_root,
                    len(doc_rows),
                    len(skipped_external),
                    json.dumps(gen_meta, sort_keys=True),
                    _utc_now_iso(),
                ),
            )

            conn.executemany(
                """
                INSERT INTO scip_documents (
                    generation_id, rel_path, language, content_sha256, has_doc_text,
                    text_verified, position_encoding, is_test
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [(gen_id, *row[1:]) for row in doc_rows],
            )
            conn.executemany(
                """
                INSERT INTO scip_symbols (
                    generation_id, symbol, rel_path, name, kind, display_name,
                    enclosing_symbol, suffix, is_local, is_external
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [(gen_id, *row[1:]) for row in sym_rows_map.values()],
            )
            conn.executemany(
                """
                INSERT INTO scip_occurrences (
                    generation_id, rel_path, seq, symbol,
                    start_line, start_char, end_line, end_char,
                    enc_start_line, enc_start_char, enc_end_line, enc_end_char,
                    symbol_roles, syntax_kind, enclosing_symbol
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [(gen_id, *row[1:]) for row in occ_rows],
            )
            conn.executemany(
                """
                INSERT INTO scip_edges (
                    generation_id, edge_id, src_rel_path, src_symbol, dst_symbol, dst_rel_path,
                    dst_name, relationship, raw_kind, confidence,
                    start_line, start_char, end_line, end_char, is_test, provenance_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [(gen_id, *row[1:]) for row in edges_map.values()],
            )
            conn.executemany(
                "INSERT INTO scip_skipped_external_docs (generation_id, raw_path, category, reason) VALUES (?, ?, ?, ?)",
                [(gen_id, raw_p, cat, rsn) for raw_p, cat, rsn in skipped_external],
            )

            conn.execute(
                "UPDATE scip_generations SET state = ? WHERE generation_id = ?",
                (GenerationState.VALIDATED.value, gen_id),
            )

            if fault_inject_stage == "before_commit":
                raise RuntimeError("FAULT_INJECTED_BEFORE_COMMIT")

            # TOCTOU freshness barrier: verify workspace did not change during extract/persist
            pre_commit_snap = capture_source_snapshot(ws_root, allow_non_git_walk=True)
            if not pre_commit_snap.is_valid or pre_commit_snap.digest() != live_snap.digest():
                raise SnapshotStaleError("WORKSPACE_CHANGED_DURING_SCIP_IMPORT")

            prev_row = conn.execute(
                "SELECT generation_id FROM active_scip_generation WHERE workspace_id = ?",
                (ws_id,),
            ).fetchone()
            if prev_row and str(prev_row[0]) != gen_id:
                conn.execute(
                    "UPDATE scip_generations SET state = ? WHERE generation_id = ?",
                    (GenerationState.RETIRED.value, str(prev_row[0])),
                )
            conn.execute(
                """
                INSERT OR REPLACE INTO active_scip_generation (workspace_id, generation_id, activated_at)
                VALUES (?, ?, ?)
                """,
                (ws_id, gen_id, _utc_now_iso()),
            )
            conn.execute(
                "UPDATE scip_generations SET state = ? WHERE generation_id = ?",
                (GenerationState.ACTIVE.value, gen_id),
            )
            conn.execute("COMMIT;")
        except Exception:
            try:
                conn.execute("ROLLBACK;")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()

        persist_ms = round((time.perf_counter() - t_per0) * 1000.0, 3)
        return ScipImportMetrics(
            generation_id=gen_id,
            workspace_id=ws_id,
            provider_name=provider_name,
            provider_version=provider_version,
            protocol_version=protocol_version,
            provenance_completeness=provenance_completeness,
            source_authenticity=source_authenticity,
            is_authoritative=is_authoritative,
            source_snapshot_hash=live_snap.digest(),
            scip_bundle_sha256=bundle_sha,
            indexed_docs_count=len(doc_rows),
            skipped_external_docs_count=len(skipped_external),
            symbols_count=len(sym_rows_map),
            duplicate_symbols_count=duplicate_symbols_count,
            occurrences_count=len(occ_rows),
            edges_count=len(edges_map),
            decode_ms=decode_ms,
            verify_ms=verify_ms,
            extract_ms=extract_ms,
            persist_ms=persist_ms,
            total_import_ms=round((time.perf_counter() - t_start) * 1000.0, 3),
            peak_rss_mb=_peak_rss_mb(),
            db_footprint_bytes=self.store.db_footprint_bytes(),
            enclosing_fallback_ms=enclosing_fallback_ms,
            enclosing_mapped_count=enclosing_mapped_count,
        )
