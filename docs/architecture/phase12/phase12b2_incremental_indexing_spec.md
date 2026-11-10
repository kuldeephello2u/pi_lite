# Pi Lite Phase 12B.2 — Incremental Semantic Indexing & Dependency Invalidation Specification

**Status:** IMPLEMENTED INCREMENTAL BUILDER (DISCONNECTED FROM PRODUCTION IMPACT READ ROUTING)  
**Branch:** `feat/phase12b2-incremental-semantic-index`  
**Module Package:** [`mcp_server/semantic_index/`](../../../mcp_server/semantic_index/__init__.py)  
**Architecture Baseline:** [phase12b1_semantic_index_storage_spec.md](phase12b1_semantic_index_storage_spec.md)

---

## 1. Boundary & Safety Invariants

1. **Zero Production Read Routing**: `UnifiedImpactEngine` and `CodeImpactProvider` remain untouched and strictly execute cold semantic analysis.
2. **Coherent Snapshot Publication**: Every incremental build publishes one complete immutable generation in SQLite (`active_generation` atomic swap); mixed-generation reads are prevented.
3. **Fail-Closed Conservatism**: Unknown snapshots, unreadable files, missing base configuration metadata, global compiler/feature-flag mutations, or `DYNAMIC_AMBIGUOUS_BOUNDARY` edges abort selective carry-forward and execute a full cold rebuild.

---

## 2. Dirty-Source Detection (`dependencies.py`)

Implemented in [`compute_effective_file_hashes`](../../../mcp_server/semantic_index/dependencies.py) and [`compute_source_diff`](../../../mcp_server/semantic_index/dependencies.py):
- Compares base generation `file_records` SHA-256 digests against current effective hashes (disk content overridden by unsaved `overlay_buffers` when present), combined with `SourceSnapshot` (`HEAD^{tree}`, `git ls-files --stage -z` index hash, `git status --porcelain -z -u`, overlays, generated artifacts) and structured `ConfigFingerprint`.
- Detects: added files, modified disk contents, dirty/cleared overlays, renamed files (via Git `R`/`C` pairs or unique content-hash pairing), deleted files, replaced generated artifacts, and config file vs global flag/macro changes.
- File timestamps (`mtime`) and Git commit messages never cause false misses or unnecessary invalidations.

---

## 3. Typed Semantic Dependency Model & Reverse Closure (`invalidation.py`)

Tracks all eight typed relationships in `SemanticDependencyKind`:
`MODULE_IMPORT`, `BARREL_REEXPORT`, `TYPE_INHERITANCE`, `TRAIT_MIXIN_COMPOSITION`, `MACRO_PREPROCESSOR`, `CONFIGURATION_DEPENDENCY`, `GENERATED_SOURCE_DEPENDENCY`, and `DYNAMIC_AMBIGUOUS_BOUNDARY`.

[`compute_reverse_invalidation_closure`](../../../mcp_server/semantic_index/invalidation.py) runs a **cycle-safe BFS**:
1. Seeds dirty/deleted/renamed files and scoped changed config files (`config_file:<rel>`).
2. Enqueues file paths, declared `symbol_uid`s, `type:<Container>` tokens, and metadata `provides_targets` (`macro:...`, `kt_import:...`, `php_ns:...`, `generated:...`).
3. Traverses both explicit reverse `semantic_dependencies` AND reverse incoming `call_edges` so circular imports terminate cleanly and no carried-forward edge can ever dangle toward a deleted or modified file.
4. Any affected `DYNAMIC_AMBIGUOUS_BOUNDARY` / `is_conservative=True` dependency or global config mutation sets `requires_full_rebuild=True`.

---

## 4. Incremental Construction & Cold Rebuild Fallback (`incremental.py`)

[`IncrementalIndexBuilder.build_incremental_generation`](../../../mcp_server/semantic_index/incremental.py):
1. Opens a pinned read session on `base_generation` (`GenerationBuildSession` uses `expected_active_generation_id=base_gen.generation_id` optimistic concurrency).
2. Computes `SourceDiffReport` and `ReverseDependencyClosurePlan`.
3. Carries forward `file_records`, `symbol_declarations`, `call_edges` (preserving deterministic `edge_id`s, `provenance_json`, `tier`, `confidence`, and `is_conditional`), and `semantic_dependencies` strictly for `reusable_files`.
4. Re-extracts `rebuild_files` via `SemanticWorkspaceExtractor`, validates FK/referential integrity, and atomically swaps `active_generation`.
5. Falls back to `build_full_generation()` on validation failure or conservative trigger; if an unexpected crash occurs mid-build, SQLite rolls back atomically keeping the base generation `ACTIVE`.

---

## 5. Source Snapshot Consistency & Configuration Integrity (Phase 12B.2a)

1. **Immutable Captured Inputs + Pre-Publication Revalidation (`incremental.py`)**:
   - At build start, `IncrementalIndexBuilder` captures every discovered file's raw `bytes` (applying frozen `overlay_buffers` copies) and auxiliary manifest files (`composer.json`) into immutable in-memory buffers before running extractors — extractors never read mutable workspace files from disk mid-build.
   - Immediately before `GenerationBuildSession.publish()`, `_verify_live_snapshot_consistency()` re-validates live `SourceSnapshot.digest()`, live file discovery & hashes, and live `ConfigFingerprint` manifest hashes. Any mid-build disk, overlay, generated, or config change aborts the staging transaction cleanly with `SnapshotStaleError` (or restarts safely up to `max_snapshot_retries`).
2. **Configuration Metadata Integrity (`load_and_verify_config_metadata`)**:
   - Config JSON snapshots under `.pi_lite/configs/<hash>.json` are written atomically via temp file + `os.replace()` and verified on read by recomputing `cfg.digest() == expected_cfg_hash`. Missing, corrupted, truncated, or tampered configs fail closed to conservative full rebuild.
3. **Reduced Extractor Boundary (`SUPPORTED_EXTRACTOR_LANGUAGES`)**:
   - `PolyglotSemanticWorkspaceExtractor` supports `8` languages (`python`, `javascript`, `typescript`, `cpp`, `rust`, `php`, `kotlin`, `dart`) and tags published generations with `status_reason = "NON_PRODUCTION_REDUCED_EXTRACTOR:polyglot_8lang"`. Encountering unsupported languages (e.g. `.java`, `.go`, `.cs`) fails closed with `UnsupportedLanguageError`.

---

## 6. Remaining Phase 12B.3 Dependencies & Limitations

1. **Adapter Shadow Parity Wiring**: Phase 12B.2 verifies multi-language parity using the isolated [`PolyglotSemanticWorkspaceExtractor`](../../../mcp_server/semantic_index/incremental.py); wiring the full 11 production adapters in `mcp_server/impact/languages/*.py` into shadow indexing parity tests belongs to **Phase 12B.3**.
2. **Production Read-Path Enablement**: Persisted semantic index queries remain disabled in `UnifiedImpactEngine` until **Phase 12B.4** gates pass.
3. **Deleted-Row Compaction**: SQLite WAL frees space logically on retired-generation pruning; explicit `PRAGMA incremental_vacuum` scheduling belongs to Phase 12B.3 maintenance tuning.

