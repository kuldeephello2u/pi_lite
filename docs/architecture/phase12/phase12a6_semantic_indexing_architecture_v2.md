# Pi Lite Generation-Safe Semantic Indexing Architecture (Specification v2 — Hardened)

**Document Status:** HARDENED ARCHITECTURAL BLUEPRINT (PRE-IMPLEMENTATION SPECIFICATION)  
**Milestone:** Phase 12A.6 — Wave 3 Remediation & Index Architecture Hardening  
**Supersedes:** [phase12a5_semantic_indexing_architecture.md](phase12a5_semantic_indexing_architecture.md)  
**Target Storage Engine:** SQLite (WAL mode) + In-Memory L1 `BoundedASTCache` + `WorkingTreeOverlay`

---

## 1. Executive Objective & Revisions from v1

This hardened specification (v2) establishes the invariant contracts required before implementing persistent cross-query semantic caching in Pi Lite. Following the Phase 12A.5 architectural review, four critical design ambiguities have been resolved:

1. **Decoupled Atomic Publication**: Logical generation publication is strictly executed via a single ACID SQLite transaction updating an **active-generation pointer** after structural validation—never relying on `WAL` checkpointing as a publication boundary.
2. **Coherent Snapshot & Config Identity**: Generation identities incorporate an immutable snapshot hash spanning tracked Git trees, working-tree dirty diffs, unsaved editor overlays, compiler flags, and generated files—not merely `HEAD` + mutable counters.
3. **Transitive Semantic Dependency Graph**: Dependency invalidation explicitly models interface/trait implementations, macro/preprocessor definitions, barrel re-exports, and generated-code triggers beyond naive syntax imports.
4. **Non-Destructive Quarantine & Recovery**: Corrupted or invalid generations are quarantined with diagnostic preservation and transactional rollback to the prior verified generation or cold analysis—never immediate destructive DB deletion.

---

## 2. Existing Infrastructure Baseline

| Component | Module | Current Capability | Architectural Role in v2 |
|---|---|---|---|
| `BoundedASTCache` | `mcp_server/impact/ast_cache.py` | Process-local bounded LRU cache for syntax ASTs | L1 volatile AST cache; keyed by immutable `(content_sha256, adapter_version, config_hash)` |
| `SQLiteReadAdapter` | `mcp_server/storage/sqlite_read_adapter.py` | Connection pooling, WAL mode, busy timeout, canary checks | Foundation connection manager for read-only reader pinning & atomic read transactions |
| `WorkingTreeOverlay` | `mcp_server/impact/working_tree_overlay.py` | Tracks dirty working tree paths & in-memory buffer hashes | Computes uncommitted source overlay delta and ephemeral generation fingerprints |

---

## 3. Core Architecture Invariants (1–10)

### Guarantee 1: Immutable Generation Identities & Coherent Source Snapshots
A semantic index generation $G$ is uniquely identified by an immutable composite key:
```
generation_id = SHA256(
    workspace_root_canonical +
    source_snapshot_hash +
    config_fingerprint +
    schema_version
)
```
Where `source_snapshot_hash` deterministically aggregates:
- `git_tree_hash` (root tree hash of `HEAD`, capturing tracked file contents without relying solely on commit message/metadata).
- `working_tree_diff_hash` (ordered `(rel_path, content_sha256, status)` for all modified/untracked files outside `.gitignore`).
- `editor_overlay_hash` (ordered `(rel_path, buffer_sha256)` for unsaved LSP/IDE overlays via `WorkingTreeOverlay`).
- `generated_files_hash` (ordered checksums of tracked build outputs/codegen targets matching workspace patterns).

**Property:** Any byte-level mutation in any tracked file, uncommitted diff, overlay buffer, or build artifact yields a mathematically distinct `generation_id`.

---

### Guarantee 2: SQLite Transactional Publication (Active-Generation Pointer)
WAL checkpoints merely flush frames from `-wal` to the main `.db` file and are **never** an atomic publication boundary for logical schema revisions.

Publication MUST follow a strict two-phase SQLite commit protocol:
1. **Stage Phase (Unpublished)**: Writer inserts `generation_id` into `generations` with `status = 'BUILDING'`, populates all partitioned rows (`file_records`, `symbol_declarations`, `call_edges`, `semantic_dependencies`) tagged with `generation_id`, and validates structural completeness (zero orphaned edge endpoints, zero partial file failures).
2. **Publish Phase (Atomic Pointer Swap)**: Inside a single `BEGIN IMMEDIATE ... COMMIT` transaction:
   ```sql
   UPDATE generations SET status = 'VALIDATED', published_at = ? WHERE generation_id = ?;
   INSERT OR REPLACE INTO active_generation (workspace_id, generation_id, published_at)
   VALUES (?, ?, ?);
   ```
Readers querying `active_generation` atomically observe either the complete previous generation $G_{n-1}$ or the complete new generation $G_n$. Mixed-generation reads are structurally impossible.

---

### Guarantee 3: Reader Pinning & Concurrent Writer Safety
- **Reader Pinning**: Every `UnifiedImpactEngine.analyze` call executes an initial `BEGIN DEFERRED` read transaction, selects `generation_id` from `active_generation`, and holds that SQLite snapshot lock across all subsequent queries for that analysis pass. Even if a background writer commits $G_{n+1}$ mid-query, the reader's SQLite snapshot remains strictly pinned to $G_n$.
- **Writer Serialization**: Concurrent index builders acquire a single SQLite write transaction (`BEGIN IMMEDIATE`) with `busy_timeout = 5000ms` or file lock coordination; if a writer fails to acquire write lock within budget, it yields immediately without blocking query latency and falls back to cold analysis.

---

### Guarantee 4: Transitive Semantic Dependency Invalidation
Static file `import` graphs fail to capture semantic dependencies where syntax imports do not exist or are indirect. The dependency table tracks explicit typed edges:

| Dependency Kind | Example | Invalidation Behavior on Target Change |
|---|---|---|
| `MODULE_IMPORT` | ES `import`, Python `from x import y`, Go `import` | Invalidates importer file AST & edge rows |
| `TYPE_INHERITANCE` | Java `extends`, C# `: Base`, TS `implements` | Invalidates all subtype & callsite dispatch edges |
| `TRAIT_MIXIN_COMPOSITION` | PHP `use Trait`, Rust `impl Trait for Struct` | Invalidates composed classes and trait conflict checks |
| `MACRO_PREPROCESSOR` | C/C++ `#define`, `#include`, Rust `#[cfg]` | Conservative invalidation of all translation units matching macro symbol |
| `BARREL_REEXPORT` | TS/JS `index.ts`, Dart barrel exports, CommonJS `exports.X` | Transitively invalidates package consumers importing barrel |
| `DYNAMIC_AMBIGUOUS_BOUNDARY` | Reflection / macro-generated identifiers | Triggers bounded conservative workspace re-scan flag |

When dirty file $F$ is mutated, backward BFS over `semantic_dependencies` calculates the exact dirty closure $D(F)$ so incremental index construction copies validated rows for $V \setminus D(F)$ and only re-parses $D(F)$.

---

### Guarantee 5: Compiler Flags, Feature Flags & Environment Fingerprints
Semantic truth depends on build configuration (e.g., C++ `-DENABLE_V2`, Rust `--features experimental`, TypeScript `tsconfig.json` path mappings):
```
config_fingerprint = SHA256(
    pi_lite_engine_version +
    per_language_adapter_versions_json +
    active_build_flags_sorted +
    active_feature_flags_sorted +
    compiler_macros_hash +
    manifest_configs_hash (tsconfig.json, Cargo.toml, go.mod, composer.json)
)
```
Changing compiler flags or build configuration automatically produces a new `config_fingerprint` and partitions cache state cleanly without cross-contaminating active `#ifdef` or `#[cfg]` conditional branches.

---

### Guarantee 6: Working-Tree Edits & Editor Overlays
- Committed states share base generation rows (`is_ephemeral = 0`).
- Uncommitted working-tree edits or IDE overlay buffers compute an incremental delta from the committed tree and publish an ephemeral sub-generation (`is_ephemeral = 1`, TTL-governed).
- Unsaved buffers never mutate or corrupt committed baseline generations. Once buffers are saved/committed or reverted, stale ephemeral generations become eligible for garbage collection.

---

### Guarantee 7: Bounded Memory & Persistent Storage Budgets
1. **L1 Cache (`BoundedASTCache`)**: Capped at **50 MB** RAM or **512 parsed AST entries** via deterministic LRU eviction.
2. **L2 Storage (`pi_lite_index_v1.db`)**: Maximum disk footprint of **500 MB** per workspace.
3. **Retention Policy**: Maintain at most $K = 3$ latest verified generations (`active_generation` + 2 rollback candidates) plus 1 active ephemeral overlay generation. Background pruning (`DELETE FROM ... WHERE generation_id NOT IN (...)` followed by bounded `PRAGMA incremental_vacuum`) executes only when no reader pins the pruned generation.

---

### Guarantee 8: Crash Consistency, Recovery & Rollback
- All writes occur under SQLite `PRAGMA journal_mode = WAL` and `PRAGMA synchronous = NORMAL`.
- If the writer crashes during `BUILDING`, uncommitted WAL pages are rolled back automatically by SQLite on recovery, and any orphaned `status = 'BUILDING'` rows never alter `active_generation`.
- On startup or corruption signal, integrity verification checks `active_generation` consistency (`status == 'VALIDATED'` and row counts match header metadata). If the active pointer references a flawed generation, the engine executes an atomic rollback to the newest valid prior generation $G_{n-1}$.

---

### Guarantee 9: Non-Destructive Quarantine & Read-Only Cold Fallback
The engine MUST **never** immediately delete a corrupted or mismatched SQLite index file as its primary recovery action:
1. **Quarantine**: On SQLite `DatabaseError` / structural checksum mismatch, mark the generation `status = 'QUARANTINED'`, capture diagnostic state (schema version, checksum diff, traceback, active generation metadata) into `.pi_lite/quarantine/diag_<timestamp>.json`, and retain the database file up to the retention cap (max 2 archived corrupt snapshots) for post-mortem engineering audit.
2. **Seamless Cold Fallback**: The engine immediately fails open to read-only cold AST parsing (current Phase 12 production behavior) with a structured warning (`INDEX_QUARANTINED_COLD_FALLBACK`), guaranteeing zero query downtime and zero false positives.

---

### Guarantee 10: Deterministic Verification Matrix (Required Before Implementation)
Prior to enabling persistent indexing in production, Phase 12B MUST pass an automated test suite verifying:
1. **Stale Generation Rejection**: Mutating a file invalidates $G_n$; reader pinned to $G_n$ finishes consistently, while subsequent queries see $G_{n+1}$.
2. **Configuration Isolation**: Toggling `-DFEATURE_X=1` or Rust `#[cfg]` changes `config_fingerprint` and isolates conditional compilation edges.
3. **Partial Write / Crash Injection**: Simulated `KeyboardInterrupt` / process kill mid-write leaves `active_generation` pointing cleanly at $G_{n-1}$ with zero corrupted edges exposed.
4. **Quarantine Preservation**: Corrupted page injection moves generation to `QUARANTINED`, preserves `.pi_lite/quarantine/` evidence, and returns 100% accurate cold-parse results without deleting the DB file.
5. **Overlay Coherency**: Unsaved buffer overlay overrides disk file content without polluting committed generations.

---

## 4. Hardened SQLite Relational Schema (`pi_lite_index_v1.db`)

```sql
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_info (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS generations (
    generation_id TEXT PRIMARY KEY,          -- SHA256(workspace + snapshot + config + schema)
    workspace_id TEXT NOT NULL,
    source_snapshot_hash TEXT NOT NULL,
    config_fingerprint TEXT NOT NULL,
    git_head_sha TEXT,
    is_ephemeral INTEGER NOT NULL DEFAULT 0, -- 1 for dirty overlay/working-tree
    status TEXT NOT NULL CHECK(status IN ('BUILDING', 'VALIDATED', 'QUARANTINED', 'EXPIRED')),
    file_count INTEGER NOT NULL DEFAULT 0,
    edge_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    published_at TEXT
);

CREATE TABLE IF NOT EXISTS active_generation (
    workspace_id TEXT PRIMARY KEY,
    generation_id TEXT NOT NULL REFERENCES generations(generation_id),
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
    generation_id TEXT NOT NULL REFERENCES generations(generation_id) ON DELETE CASCADE,
    symbol_uid TEXT NOT NULL,
    rel_path TEXT NOT NULL,
    name TEXT NOT NULL,
    container TEXT,
    kind TEXT NOT NULL,
    line_start INTEGER NOT NULL,
    is_exported INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (generation_id, symbol_uid)
);

CREATE TABLE IF NOT EXISTS call_edges (
    generation_id TEXT NOT NULL REFERENCES generations(generation_id) ON DELETE CASCADE,
    source_uid TEXT NOT NULL,
    target_uid TEXT NOT NULL,
    relationship TEXT NOT NULL,
    classification TEXT NOT NULL,
    tier TEXT NOT NULL,
    confidence REAL NOT NULL,
    resolution_evidence TEXT NOT NULL,
    is_conditional INTEGER NOT NULL DEFAULT 0,
    condition_expr TEXT,
    line_number INTEGER,
    attributes_json TEXT,
    PRIMARY KEY (generation_id, source_uid, target_uid, relationship, line_number)
);

CREATE TABLE IF NOT EXISTS semantic_dependencies (
    generation_id TEXT NOT NULL REFERENCES generations(generation_id) ON DELETE CASCADE,
    dependent_path TEXT NOT NULL,
    dependency_target TEXT NOT NULL,         -- file path, symbol UID, macro, or trait
    dependency_kind TEXT NOT NULL,           -- MODULE_IMPORT | TYPE_INHERITANCE | TRAIT_MIXIN_COMPOSITION | MACRO_PREPROCESSOR | BARREL_REEXPORT
    is_conservative INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (generation_id, dependent_path, dependency_target, dependency_kind)
);

CREATE INDEX IF NOT EXISTS idx_edges_target ON call_edges(generation_id, target_uid);
CREATE INDEX IF NOT EXISTS idx_deps_target ON semantic_dependencies(generation_id, dependency_target);
CREATE INDEX IF NOT EXISTS idx_symbols_name ON symbol_declarations(generation_id, name);
```

