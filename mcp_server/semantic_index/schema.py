"""schema.py: Versioned isolated SQLite schema for Pi Lite Phase 12B.1 Semantic Index.

Note: Strictly isolated from CBM SQLite tables (`~/.cache/codebase-memory-mcp/*.db`).
All writes target the workspace-local semantic index store and enforce PRAGMA foreign_keys = ON.
"""
from __future__ import annotations

import sqlite3
from typing import Iterable

SEMANTIC_INDEX_SCHEMA_VERSION = "12b4.v1"

REQUIRED_TABLES: tuple[str, ...] = (
    "schema_info",
    "generations",
    "active_generation",
    "file_records",
    "symbol_declarations",
    "call_edges",
    "semantic_dependencies",
    "shadow_query_snapshots",
    "index_coverage",
)

LIFECYCLE_STATES: tuple[str, ...] = (
    "BUILDING",
    "VALIDATED",
    "ACTIVE",
    "RETIRED",
    "INVALID",
    "QUARANTINED",
)

SCHEMA_DDL = """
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
    is_ephemeral INTEGER NOT NULL DEFAULT 0 CHECK(is_ephemeral IN (0, 1)),
    status TEXT NOT NULL CHECK(status IN ('BUILDING', 'VALIDATED', 'ACTIVE', 'RETIRED', 'INVALID', 'QUARANTINED')),
    file_count INTEGER NOT NULL DEFAULT 0 CHECK(file_count >= 0),
    symbol_count INTEGER NOT NULL DEFAULT 0 CHECK(symbol_count >= 0),
    edge_count INTEGER NOT NULL DEFAULT 0 CHECK(edge_count >= 0),
    dependency_count INTEGER NOT NULL DEFAULT 0 CHECK(dependency_count >= 0),
    created_at TEXT NOT NULL,
    validated_at TEXT,
    published_at TEXT,
    retired_at TEXT,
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
    is_test INTEGER NOT NULL DEFAULT 0 CHECK(is_test IN (0, 1)),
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
    is_exported INTEGER NOT NULL DEFAULT 0 CHECK(is_exported IN (0, 1)),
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
    confidence REAL NOT NULL CHECK(confidence >= 0.0 AND confidence <= 1.0),
    evidence TEXT NOT NULL DEFAULT '',
    hop_distance INTEGER NOT NULL DEFAULT 1 CHECK(hop_distance >= 0),
    resolution_evidence TEXT NOT NULL,
    is_conditional INTEGER NOT NULL DEFAULT 0 CHECK(is_conditional IN (0, 1)),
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
    is_conservative INTEGER NOT NULL DEFAULT 0 CHECK(is_conservative IN (0, 1)),
    metadata_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (generation_id, dependent_path, dependency_target, dependency_kind),
    FOREIGN KEY (generation_id, dependent_path) REFERENCES file_records(generation_id, rel_path) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS shadow_query_snapshots (
    generation_id TEXT NOT NULL REFERENCES generations(generation_id) ON DELETE CASCADE,
    query_key TEXT NOT NULL,
    target_files_json TEXT NOT NULL,
    target_symbols_json TEXT NOT NULL,
    provider_status TEXT NOT NULL,
    answerability TEXT NOT NULL,
    is_partial INTEGER NOT NULL DEFAULT 0 CHECK(is_partial IN (0, 1)),
    truncated INTEGER NOT NULL DEFAULT 0 CHECK(truncated IN (0, 1)),
    risk_score REAL NOT NULL DEFAULT 0.0,
    risk_level TEXT NOT NULL DEFAULT 'low',
    entities_json TEXT NOT NULL DEFAULT '[]',
    impacted_code_json TEXT NOT NULL DEFAULT '{}',
    unresolved_callsites_json TEXT NOT NULL DEFAULT '[]',
    warnings_json TEXT NOT NULL DEFAULT '[]',
    resolution_distribution_json TEXT NOT NULL DEFAULT '{}',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (generation_id, query_key)
);

CREATE TABLE IF NOT EXISTS index_coverage (
    generation_id TEXT PRIMARY KEY REFERENCES generations(generation_id) ON DELETE CASCADE,
    completeness_level TEXT NOT NULL CHECK(
        completeness_level IN ('UNKNOWN', 'QUERY_SCOPED', 'FILE_SCOPED', 'REPOSITORY_COMPLETE')
    ),
    covered_files_json TEXT NOT NULL DEFAULT '[]',
    covered_targets_json TEXT NOT NULL DEFAULT '[]',
    languages_covered_json TEXT NOT NULL DEFAULT '[]',
    is_truncated INTEGER NOT NULL DEFAULT 0 CHECK(is_truncated IN (0, 1)),
    has_partial_provider INTEGER NOT NULL DEFAULT 0 CHECK(has_partial_provider IN (0, 1)),
    dynamic_gap_files_json TEXT NOT NULL DEFAULT '[]',
    metadata_json TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_generations_workspace_status
    ON generations(workspace_id, status, published_at);
CREATE INDEX IF NOT EXISTS idx_symbols_rel_path
    ON symbol_declarations(generation_id, rel_path);
CREATE INDEX IF NOT EXISTS idx_symbols_name
    ON symbol_declarations(generation_id, name);
CREATE INDEX IF NOT EXISTS idx_edges_target
    ON call_edges(generation_id, target_uid);
CREATE INDEX IF NOT EXISTS idx_edges_source
    ON call_edges(generation_id, source_uid);
CREATE INDEX IF NOT EXISTS idx_deps_target
    ON semantic_dependencies(generation_id, dependency_target);
CREATE INDEX IF NOT EXISTS idx_shadow_queries_gen
    ON shadow_query_snapshots(generation_id, query_key);
"""


VALID_SYNCHRONOUS_MODES: tuple[str, ...] = ("NORMAL", "FULL", "EXTRA")


def apply_sqlite_pragmas(
    conn: sqlite3.Connection,
    *,
    read_only: bool = False,
    busy_timeout_ms: int = 5000,
    synchronous_mode: str = "NORMAL",
) -> None:
    """Apply consistent SQLite PRAGMAs for concurrency, integrity, and WAL behavior."""
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute(f"PRAGMA busy_timeout = {max(100, int(busy_timeout_ms))};")
    if read_only:
        conn.execute("PRAGMA query_only = ON;")
    else:
        sync_u = synchronous_mode.upper()
        if sync_u not in VALID_SYNCHRONOUS_MODES:
            raise ValueError(f"Unsupported synchronous_mode={synchronous_mode!r}; expected one of {VALID_SYNCHRONOUS_MODES}")
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute(f"PRAGMA synchronous = {sync_u};")


def create_schema(conn: sqlite3.Connection) -> None:
    """Create schema tables and seed schema_version if empty."""
    conn.executescript(SCHEMA_DDL)
    conn.execute(
        "INSERT OR IGNORE INTO schema_info (key, value) VALUES ('schema_version', ?)",
        (SEMANTIC_INDEX_SCHEMA_VERSION,),
    )


def get_missing_tables(conn: sqlite3.Connection, expected: Iterable[str] = REQUIRED_TABLES) -> list[str]:
    """Return any required tables absent from sqlite_master."""
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'"
    ).fetchall()
    existing = {r[0] for r in rows}
    return [t for t in expected if t not in existing]

