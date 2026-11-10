# Pi Lite Phase 12B.1 — Semantic Index Storage & Generation Lifecycle Specification

**Status:** IMPLEMENTED FOUNDATION (DISCONNECTED FROM PRODUCTION IMPACT READ ROUTING)  
**Branch:** `feat/phase12b1-semantic-index-foundation`  
**Schema Version:** `12b1.v1`  
**Module Package:** [`mcp_server/semantic_index/`](../../../mcp_server/semantic_index/__init__.py)  
**Architecture Baseline:** [phase12a6_semantic_indexing_architecture_v2.md](phase12a6_semantic_indexing_architecture_v2.md)

---

## 1. Boundary & Safety Contract

1. **Zero Production Read Routing**: `UnifiedImpactEngine` and `CodeImpactProvider` continue executing cold AST semantic analysis exclusively. `SemanticIndexPrototypeReader` is an isolated read-only facade only.
2. **Zero CBM Interference**: Storage resides in a dedicated SQLite WAL database (default `<workspace>/.pi_lite/semantic_index_v1.db`), completely separate from `codebase-memory-mcp` databases handled by `mcp_server/cbm_sqlite.py`.
3. **Fail-Closed Consistency**: Unknown VCS state, config unavailability, schema mismatch, SQLite corruption, concurrent publication conflict, or orphaned references raise typed exceptions and signal fallback to cold analysis.

---

## 2. Isolated SQLite Storage Schema (`12b1.v1`)

Implemented in [`mcp_server/semantic_index/schema.py`](../../../mcp_server/semantic_index/schema.py) with `PRAGMA foreign_keys = ON`, `PRAGMA journal_mode = WAL`, and `PRAGMA synchronous = NORMAL`:

| Table | Primary Key | Foreign Keys / Constraints | Purpose |
|---|---|---|---|
| `schema_info` | `key` | — | Stores `schema_version = '12b1.v1'` |
| `generations` | `generation_id` | `status IN ('BUILDING','VALIDATED','ACTIVE','RETIRED','INVALID','QUARANTINED')`, non-negative counts | Tracks generation lifecycle, hashes, counts & timestamps |
| `active_generation` | `workspace_id` | `generation_id -> generations(generation_id)` | Atomic active pointer per workspace |
| `file_records` | `(generation_id, rel_path)` | `generation_id -> generations ON DELETE CASCADE` | File content SHA-256, language, test flag, parse status |
| `symbol_declarations` | `(generation_id, symbol_uid)` | `(generation_id, rel_path) -> file_records ON DELETE CASCADE` | Declared targets & callers bound to indexed files |
| `call_edges` | `(generation_id, edge_id)` | `generation_id -> generations ON DELETE CASCADE`, confidence `[0.0, 1.0]`, `is_conditional IN (0,1)` | Preserves full `UnifiedImpactEdge` metadata & attributes |
| `semantic_dependencies` | `(generation_id, dependent_path, dependency_target, dependency_kind)` | `(generation_id, dependent_path) -> file_records ON DELETE CASCADE` | Dependency graph reserved for Phase 12B.2 invalidation |

---

## 3. Generation Lifecycle State Machine

Implemented via `GenerationState`, `ALLOWED_STATE_TRANSITIONS`, and `assert_legal_transition()` in [`store.py`](../../../mcp_server/semantic_index/store.py):

```mermaid
stateDiagram-v2
    [*] --> BUILDING : open_build_session()
    BUILDING --> VALIDATED : validate() [integrity + count checks]
    BUILDING --> INVALID : abort() / crash recovery on restart
    VALIDATED --> ACTIVE : publish() [atomic active_generation swap]
    VALIDATED --> INVALID : abort() / publish conflict
    ACTIVE --> RETIRED : superseded by subsequent publish()
    RETIRED --> INVALID : marked invalid
    ACTIVE --> QUARANTINED : corruption / audit anomaly
    RETIRED --> QUARANTINED : corruption / audit anomaly
    INVALID --> QUARANTINED : corruption / audit anomaly
```

---

## 4. Transactional Publication & Pinned Read Protocol

1. **Staged Write Isolation**: `GenerationBuildSession` writes inside a writer-locked (`semantic_index_v1.db.writer.lock` + SQLite `BEGIN IMMEDIATE`) transaction as `BUILDING`. Readers resolve only `active_generation` joined to `status = 'ACTIVE'`, so staged or interrupted `BUILDING` rows are never exposed.
2. **Atomic Pointer Swap (Not WAL Checkpointing)**: `publish()` validates referential completeness (verifying symbol/edge endpoints and foreign keys), checks optimistic concurrency (`expected_active_generation_id == current active`), marks the previous `ACTIVE` row `RETIRED`, marks the new row `ACTIVE`, and updates `active_generation` inside one `BEGIN IMMEDIATE ... COMMIT` transaction.
3. **Reader Pinning**: `open_pinned_read_session()` uses a double-checked shared lease (`GenerationPinLease`: in-process refcount + cross-process `fcntl.flock(LOCK_SH)`) paired with a `mode=ro` SQLite connection holding an active `BEGIN DEFERRED` transaction (`PRAGMA query_only = ON`).
   - Concurrent `publish()` operations do not alter the pinned reader's snapshot.
   - `prune_generations()` refuses to delete any generation for which `is_generation_pinned()` returns `True` (checked via non-blocking `flock(LOCK_EX | LOCK_NB)` and process refcount).

---

## 5. Generation Identity & Quarantine

- **Identity**: `compute_generation_id()` hashes `(canonical_workspace_id, SourceSnapshot.digest(), ConfigFingerprint.digest(), schema_version, is_ephemeral)`.
  - `SourceSnapshot` uses `git rev-parse HEAD^{tree}` (tree content hash, never commit SHA alone), `git status --porcelain -z -u`, editor overlays, and explicit generated artifacts.
  - `ConfigFingerprint` captures engine/adapter versions, build/feature flags, compiler macros, and manifest configuration file hashes.
- **Quarantine**: [`quarantine.py`](../../../mcp_server/semantic_index/quarantine.py) preserves `.db`/`-wal`/`-shm` snapshots in `.pi_lite/quarantine/snap_<ts>_<nonce>/` plus `diag_<ts>_<nonce>.json` metadata before any optional reset, never deleting the sole recoverable diagnostic copy.

---

## 6. Known Limitations & Phase 12B.2 Dependencies

1. **Full Generation Ingestion Only**: Phase 12B.1 builds complete generation snapshots; `IncrementalInvalidationHook` (`fingerprint.py`) defines the contract interface, while backward transitive closure calculation and row-copying belong to **Phase 12B.2**.
2. **Adapter Extraction Wiring Not Connected**: Language adapters still execute directly via cold parsing in `CodeImpactProvider`; shadow parity testing across all 11 languages is scoped to **Phase 12B.3**.
3. **Storage Reclamation**: `DELETE FROM generations` frees logical rows within WAL space up to `max_db_bytes`; `PRAGMA incremental_vacuum` scheduling during idle windows will accompany Phase 12B.2/12B.3 compaction.

