# Pi Lite Phase 12B.3 — Production-Adapter Shadow Indexing & Differential Parity Specification

**Status:** Phase 12B.3 Implementation Specification (Shadow Isolation — Production Indexed Reads **Disabled**)  
**Schema Version:** `12b3.v1`  
**Production Branch Impact:** Zero production read routing changes; `UnifiedImpactEngine`, `CodeImpactProvider`, `cbm_sqlite.py`, and `server.py` emit unchanged cold responses.

---

## 1. Objective & Governance Boundaries

Phase 12B.3 bridges all **11 production semantic adapters** (`python`, `rust`, `go`, `javascript`, `typescript`, `java`, `php`, `dart`, `kotlin`, `csharp`, `cpp`) into the generation-safe `SemanticIndexStore` (`mcp_server/semantic_index/`) in **shadow mode** and proves strict 1:1 differential parity against cold `UnifiedImpactEngine` + `CodeImpactProvider` execution.

Hard invariants:
1. **Production Read Routing Disabled**: `UnifiedImpactEngine` never queries `SemanticIndexStore`.
2. **No Duplicate Parser Stack**: `ProductionShadowBridge` executes unmodified `UnifiedImpactEngine(providers=[CodeImpactProvider()])` inside a thin read-only recording wrapper (`_RecordingCodeProvider`), never re-implementing language adapters.
3. **Zero Silent Normalization / Weakening**: `ShadowParityComparator` compares every record field-by-field (`file_records`, `symbol_declarations`, `call_edges`, `entities`, `impacted_code`, `unresolved_callsites`, `warnings`, `answerability`, `is_partial`, `truncated`, `risk_score`, `risk_level`, `resolution_distribution`) against independent cold runs. Any missing, extra, or mismatched datum sets `is_parity_pass = False`.
4. **No Mutations to Frozen Phase 12A Artifacts**: All 11 pinned real-repository manifests (`docs/architecture/phase12/manifests_real_repo/*`) and prior Phase 12A reports remain untouched.

---

## 2. Canonical Production Graph & Schema (`12b3.v1`)

`schema.py` extends Phase 12B.1 tables cleanly with one generation-scoped table:
- `shadow_query_snapshots`: stores query-level production report envelopes (`query_key`, `target_files_json`, `target_symbols_json`, `provider_status`, `answerability`, `is_partial`, `truncated`, `risk_score`, `risk_level`, `entities_json`, `impacted_code_json`, `unresolved_callsites_json`, `warnings_json`, `resolution_distribution_json`, `metadata_json`) referencing `generations(generation_id) ON DELETE CASCADE`.
- All directed call/dispatch/test/exposure/reference edges remain stored in relational `call_edges` rows with full confidence, tier, severity, evidence, classification, hop distance, resolution evidence, `is_conditional`, `condition_expr`, `line_number`, `provenance_json`, and `attributes_json`.
- `ShadowQuerySnapshotRecord.metadata["edge_ids"]` binds each indexed query snapshot directly to its relational `call_edges.edge_id` rows so reads reconstruct edges from SQLite `call_edges`, never bypassing relational edge storage.
- Non-file endpoints (`contract:*` or unscoped `symbol:<name>` without `@path`) are anchored explicitly in `symbol_declarations` with `metadata.synthetic_endpoint = true` while preserving strict referential integrity (`GenerationBuildSession.strict_referential_integrity = True`) for all file-qualified endpoints.

---

## 3. Minimal Production-Adapter Shadow Bridge Architecture

Implemented in `mcp_server/semantic_index/shadow.py`:

### 3.1 `ProductionShadowBridge`
- **Full Build (`build_full`)**:
  1. Discovers workspace source files across all 11 languages (`PRODUCTION_SHADOW_EXTENSIONS`), pruning non-source dirs (`.git`, `.pi_lite`, `node_modules`, `target`, `dist`, `build`, etc.) and skipping symlinks safely.
  2. Freezes source bytes & SHA-256 digests (`_capture_immutable_buffers`), `SourceSnapshot`, and `ConfigFingerprint`, failing closed on invalid/unreadable state.
  3. When `overlay_buffers` is non-empty, projects an isolated temporary workspace directory with unsaved overlay bytes applied so disk-reading production adapters observe exact editor state without touching real disk files.
  4. Executes `UnifiedImpactEngine(providers=[_RecordingCodeProvider(CodeImpactProvider())])` with `include_code=True`, failing closed (`GenerationIntegrityError`) on provider failure or strict truncation.
  5. Extracts polyglot `semantic_dependencies` across all 11 languages (imports, barrel re-exports, type inheritance/implements, C++ `#include` macros, generated file markers, and conservative dynamic boundaries).
  6. Stages files, symbols, edges, dependencies, and query snapshots in a `BUILDING` transaction, runs `session.validate()`, re-verifies live disk/overlay/config snapshot (`_verify_live_snapshot_consistency` -> `SnapshotStaleError` on mid-build drift), and atomically commits `session.publish()`.

- **Incremental Update (`build_incremental`)**:
  1. Reads active baseline cleanly via `open_pinned_read_session`.
  2. Fast-path returns `mode="reused_active"` if `generation_id`, `source_snapshot_hash`, `config_fingerprint`, and all requested query keys already match.
  3. Verifies persisted config metadata via `load_and_verify_config_metadata`; config mismatch or tamper triggers fail-closed full rebuild (`fallback_full`).
  4. Runs `compute_source_diff` + `compute_reverse_invalidation_closure`.
  5. Conservatively partitions queries via `_query_affected_by_change` (checking dirty closure, query entity/edge/unresolved file scopes, added/removed files, and whole-word symbol/stem lexical scan on modified/added files):
     - Unrelated file changes reuse cached query snapshots, clean symbols, clean edges, clean dependencies, and unchanged `file_records`.
     - Affected queries re-run the real production adapters.
  6. Stages combined generation, validates strict referential integrity, re-verifies live snapshot consistency, and publishes atomically.

### 3.2 `ShadowParityComparator`
- Runs an independent cold `UnifiedImpactEngine` + `CodeImpactProvider` execution against the workspace/overlay snapshot.
- Opens a lease-pinned SQLite read session checking `expected_source_snapshot_hash` and `expected_config_fingerprint`.
- Compares every file hash/language/`is_test`, every reconciled entity and every column/metadata field in relational `symbol_declarations` (UID, path, name, kind, container, `line_start`, tier, confidence, severity, `resolution_evidence`, classification, hop distance, evidence, `entity_metadata`), every relational `call_edges` row (plus provenance `query_keys` consistency), and every query-level field (`impacted_code`, `unresolved_callsites`, `warnings`, `answerability`, `is_partial`, `truncated`, `risk_score`, `risk_level`, `resolution_distribution`).

---

## 4. Relational Reconstruction vs. Snapshot Serialization Scope (Phase 12B.3 Qualification Boundary)

Phase 12B.3 certifies **hybrid relational graph-record fidelity + query-snapshot serialization parity for indexed queries** — it does **not** claim arbitrary unseen-query graph synthesis from SQLite without query execution (which belongs to Phase 12B.4+):

| Data Domain | Source Used by `ShadowParityComparator` | Classification | Effect of Corrupting Relational Table |
|---|---|---|---|
| Workspace files (`rel_path`, `content_sha256`, `language`, `is_test`) | `file_records` SQLite table | **Relational Reconstruction** | Fails parity (`missing_files` / `file_mismatches`) |
| Workspace-file entities (`id`, `path`, `name`, `entity_type`, `line_start`, `container`, `confidence`, `tier`, `severity`, `resolution_evidence`, `classification`, `hop_distance`, `evidence`, `metadata`) | **Cross-checked:** relational `symbol_declarations` AND `shadow_query_snapshots.entities_json` | **Dual Relational + Snapshot** | Fails parity even if `shadow_query_snapshots` is intact |
| Directed edges (`source`, `target`, `relationship`, `confidence`, `tier`, `severity`, `evidence`, `classification`, `hop_distance`, `resolution_evidence`, `is_conditional`, `condition_expr`, `line_number`, `attributes`) | `call_edges` SQLite rows (scoped by `metadata["edge_ids"]` AND cross-checked against `call_edges.provenance_json["query_keys"]`) | **Relational Reconstruction** | Fails parity (`missing_edges` / `extra_edges` / `edge_mismatches`) even if `shadow_query_snapshots` is intact |
| `impacted_code` buckets (`direct_callers`, `tests_affected`, `heuristic_candidates`, `invariant_tests`, `symbols_analyzed`), `unresolved_callsites`, `warnings`, `answerability`, `is_partial`, `truncated`, `risk_score`, `risk_level`, `resolution_distribution`, non-workspace entities | `shadow_query_snapshots` SQLite table | **Query-Snapshot Serialization Replay** | Detected if `shadow_query_snapshots` missing or altered; **cannot** be synthesized from `call_edges` alone for arbitrary un-indexed queries |

---

## 5. Schema Compatibility & Recovery (`12b1.v1` → `12b3.v1`)

- Opening a legacy `12b1.v1` store via direct `SemanticIndexStore.initialize()` or `open_pinned_read_session()` **fails closed** with `SchemaMismatchError`, explicitly recording `observed_schema_version="12b1.v1"` and `missing=["shadow_query_snapshots"]` inside a non-destructive diagnostic quarantine artifact.
- Under `ProductionShadowBridge(auto_quarantine_legacy_schema=True)` (default), encountering `SchemaMismatchError` invokes `quarantine_and_reset_on_corruption=True` (refusing if any active pinned reader lease exists via `GenerationPinnedError`), preserves `.db`/WAL/SHM and `diag_*.json` inside `quarantine/`, initializes a clean `12b3.v1` schema, and executes a clean cold shadow rebuild (`mode="fallback_full"`, `reason="SCHEMA_VERSION_MISMATCH_COLD_REBUILD"`).
- Interrupting the post-quarantine rebuild prior to `publish()` leaves zero `ACTIVE` generations and transitions interrupted `BUILDING` rows to `INVALID` on next initialization, while preserving the quarantined legacy snapshot cleanly.

---

## 6. Known Scope Boundaries (Phase 12B.4 Prerequisites)

- Production MCP/CLI callers remain on cold `UnifiedImpactEngine` until a future Phase 12B.4 shadow-canary / read-routing gate is authorized.
- Cross-layer providers (`topology`, `database`, `documentation`) are explicitly excluded (`include_db=False`, `include_topology=False`, `include_docs=False`) in Phase 12B.3 to isolate code-adapter fidelity; multi-layer persistent caching is out of scope until Phase 12B.4+.
- When `overlay_buffers` is non-empty, `ProductionShadowBridge` materializes a temporary workspace projection rather than injecting memory buffers inside `CodeImpactProvider` (preserving zero production code changes).

