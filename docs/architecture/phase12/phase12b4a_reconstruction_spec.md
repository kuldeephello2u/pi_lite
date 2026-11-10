# Pi Lite Phase 12B.4a — Read-Only Indexed-Query Reconstruction & Completeness Specification

**Status:** Implemented & Qualified (Isolated Prototype — **Production Indexed Reads Remain Disabled**)  
**Branch Base:** `main` @ `446c7aba417753fcde1f619cb97edab7f455d1ee`  
**Schema Version:** `12b4.v1` (Backward-incompatible schema triggers quarantine + cold rebuild via Phase 12B.1)

---

## 1. Architectural Invariants

1. **Zero Production Read Coupling:**
   - Zero modifications to `mcp_server/impact/`, `mcp_server/cbm_sqlite.py`, `mcp_server/server.py`, or `docs/architecture/phase12/manifests_real_repo/`.
   - `production_indexed_reads_enabled` remains `False`.
2. **Strict Zero-Snapshot Reconstruction Guarantee:**
   - `IndexedQueryReconstructionEngine` **never** queries or reads `shadow_query_snapshots` (`get_shadow_queries` / `get_shadow_query` are never invoked).
   - Every reconstructed `UnifiedImpactReport` and `ImpactedEntity` list is derived solely from relational SQLite records (`index_coverage`, `file_records`, `symbol_declarations`, `call_edges`, `semantic_dependencies`) under a lease-pinned read-only transaction (`open_pinned_read_session`).
3. **Fail-Closed Freshness & Integrity Enforcement:**
   - Live `SourceSnapshot` and `ConfigFingerprint` are re-verified before reconstruction.
   - Stale files, config changes, unknown tiers, unknown resolution evidences, orphaned edge endpoints, non-`OK` parse statuses, or interrupted `BUILDING` generations fail closed (`REJECTED_STALE_SNAPSHOT`, `REJECTED_CORRUPT_INDEX`, `REJECTED_INCOMPLETE_COVERAGE`), falling back to cold production execution (`COLD_FALLBACK`) only when `allow_cold_fallback=True`.
   - `ReconstructionParityComparator` never counts `COLD_FALLBACK` or snapshot replay as an indexed reconstruction pass (`COLD_FALLBACK_NOT_COUNTED`).

---

## 2. Explicit Index Completeness Model (`IndexCompletenessLevel`)

Stored per generation in the `index_coverage` table (`schema.py`):

| Level | Permitted Indexed Queries | Fail-Closed Rejections |
|---|---|---|
| `UNKNOWN` | None | All queries rejected (`UNKNOWN_INDEX_COVERAGE`). |
| `QUERY_SCOPED` | Exact `(files, symbols, argument_filter)` entries recorded in `covered_targets_json`. | Any unseen target or symbol (`UNCOVERED_QUERY_TARGET_IN_QUERY_SCOPED_INDEX`). |
| `FILE_SCOPED` | Any query whose `files` subset `covered_files_json` (including previously unseen symbols in those files). | Uncovered files (`UNCOVERED_FILE_TARGET_IN_FILE_SCOPED_INDEX`), symbol-only queries (`SYMBOL_ONLY_QUERY_REQUIRES_REPOSITORY_COMPLETE`), missing symbols (`TARGET_SYMBOL_NOT_FOUND_IN_INDEX`). |
| `REPOSITORY_COMPLETE` | File+symbol, whole-file, and unambiguous symbol-only queries across the workspace when non-truncated and non-partial. | Ambiguous unqualified symbols (`AMBIGUOUS_UNQUALIFIED_SYMBOL`), missing files/symbols. |

Additional fail-closed boundaries enforced across all levels:
- `is_truncated = 1` -> `INDEX_GENERATION_TRUNCATED`
- `has_partial_provider = 1` -> `INDEX_PARTIAL_PROVIDER_DEGRADATION`
- Target matching `dynamic_gap_files_json` (either `<rel_path>` or `<rel_path>::<symbol>`) -> `DYNAMIC_DISPATCH_GAP_BOUNDARY`
- `argument_filter` not in `covered_targets` -> `ARGUMENT_FILTER_NOT_RECONSTRUCTABLE` (`REJECTED_UNSUPPORTED`)

---

## 3. Supported vs. Unsupported Query Matrix & Honest Disclosures

- **Supported (Reconstructed Relationallly):**
  - Target resolution & ambiguity detection across explicit `symbol_declarations` and container/interface-qualified `call_edges` (`<Container>::<sym>@<path>`, `<Container>.<sym>@<path>`, PHP `$this->$var` class-member dynamic dispatch).
  - 1-hop incoming adapter edges matching production `CodeImpactProvider` (`calls`, `calls_direct`, `covers_test`, `dispatches_indirect`, `exposes_package`, `declares_method`, `connects_to`, `implements`, `references_type`), plus conservative `DYNAMIC_AMBIGUOUS_BOUNDARY` entries in `semantic_dependencies`.
  - Entity reconciliation & deterministic budget truncation (`max_entities`, `max_edges`, including `DIRECT_DEPENDENCIES_TRUNCATED`, `RESOURCE_BUDGET_EXCEEDED`, `EDGES_BUDGET_EXCEEDED`), `impacted_code` categorization, `risk_score` / `risk_level` / `risk_assessment`, and `resolution_distribution`.
- **Unsupported / Disclosed via `unsupported_fields`:**
  - Non-code providers (`impacted_services`, `impacted_routes`, `impacted_databases`, `impacted_docs`) — always disclosed in `unsupported_fields`.
  - Cold runtime telemetry (`metrics.ast_cache_stats`, `metrics.duration_ms`) — always disclosed in `unsupported_fields`.
  - Dynamic dispatch / provider `MAY_CALL` gaps (`pallets/click` `src/click/core.py::invoke` where `CodeImpactProvider` raises on missing `EdgeRelationship.MAY_CALL` and emits `PARTIAL_DYNAMIC_GAP`) — fails closed (`DYNAMIC_DISPATCH_GAP_BOUNDARY`) rather than fabricating `"COMPLETE"` parity.

---

## 4. Baseline Progression & General Root Causes Resolved

1. **Initial Harness Baseline (`task-27163`, tight indexing budgets + 3-hop BFS):**
   - `0/11` passed (`rust`/`go`/`kotlin`/`dart` missed methods omitted by file-wide `symbols=()` scans; `python`/`cpp`/`typescript` hit `INDEX_GENERATION_TRUNCATED`; `php` had `extra_edges=25` from multi-hop BFS).
2. **Baseline After Removing 3-Hop Over-Expansion & Raising Indexing Budgets (`task-27190`):**
   - `5/11` unseen passed (`python`, `java`, `php`, `dart`, `typescript`) and `all_rejections_enforced = True`; exposed container-qualified target mismatches (`MediatR`, `okio`, `anyhow`, `fmt`), single-record overwriting across multi-query ingestion (`javapoet`, `monolog`, `click`), budget entity alignment (`zod`), `exposes_package` scoping (`fmt`, `zod`, `rxdart`), and Python `MAY_CALL` dynamic-gap boundary (`click::invoke`).
3. **Final General Architectural Fixes Applied:**
   - **Polyglot Candidate Discovery (`shadow.py`):** `_extract_file_symbol_candidates` + single batch verification query in `build_file_scoped` discovers extension methods, factory constructors, and attributed `impl` methods omitted by `symbols=()` without hardcoding any symbol names.
   - **Per-Edge Endpoint & Target Ownership Provenance (`shadow.py` + `reconstruction.py`):** Ranked `symbol_declarations` so target definitions (`hop=0`) are never overwritten by caller records; stored per-edge caller entity attributes (`emits_source_entity`, `source_entity`, `caller_bucket`) and per-file synthetic target owners (`target_owners` for `symbol:`, `symbol:fmt`) in `call_edges.provenance_json` while leaving `edge.attributes` and `shadow_query_snapshots` (0 rows) untouched.
   - **Budget & Warning Alignment (`shadow.py` + `reconstruction.py`):** Aligned `_execute_production_query` entity budget retention (`report.truncated`) and `DIRECT_DEPENDENCIES_TRUNCATED` warning emission with `UnifiedImpactEngine`.
   - **Dynamic-Gap Boundary Enforcement (`shadow.py` + `reconstruction.py`):** Recorded `<file>::<symbol>` in `dynamic_gap_files` on non-`COMPLETE` / `unresolved_callsites` boundaries and enforced `DYNAMIC_DISPATCH_GAP_BOUNDARY` rejection + explicit `COLD_FALLBACK`.

---

## 5. Final 11-Repository Qualification Results (`phase12b4a_reconstruction_report.json`)

All metrics below are from the final isolated subprocess qualification run (`shadow_query_snapshots` row count = **0** across all 11 `FILE_SCOPED` DBs; `all_rejections_enforced = True`):

| Language | Repository | Primary Target | Primary Result (`reconstruct_ms` vs `cold_ms`) | Unseen Target | Unseen Result (`reconstruct_ms` vs `cold_ms`, edges) | DB Footprint | Peak RSS |
|---|---|---|---|---|---|---|---|
| `rust` | `dtolnay/anyhow` | `src/error.rs::msg` | `PASS` (68.1ms vs 241.1ms) | `build/probe.rs::fmt` | `PASS` (34.1ms vs 170.1ms, 40) | 602 KB | 36.05 MB |
| `python` | `pallets/click` | `src/click/core.py::invoke` | `REJECTED_INCOMPLETE_COVERAGE` (`DYNAMIC_DISPATCH_GAP_BOUNDARY` -> `COLD_FALLBACK`, 45.3ms vs 378.0ms) | `examples/aliases/aliases.py::add_alias` | `PASS` (43.8ms vs 17.7ms, 1) | 1,884 KB | 60.64 MB |
| `go` | `spf13/cobra` | `command.go::ExecuteC` | `PASS` (53.4ms vs 382.5ms) | `bash_completions.go::GenBashCompletion` | `PASS` (84.0ms vs 396.3ms, 9) | 1,729 KB | 45.14 MB |
| `javascript` | `expressjs/express` | `lib/router/index.js::handle` | `PASS` (29.8ms vs 440.2ms) | `examples/auth/index.js::authenticate` | `PASS` (31.0ms vs 256.3ms, 5) | 438 KB | 38.93 MB |
| `cpp` | `fmtlib/fmt` | `include/fmt/core.h::vformat` | `PASS` (60.8ms vs 1939.6ms) | `include/fmt/args.h::clear` | `PASS` (71.5ms vs 2122.7ms, 8) | 3,748 KB | 95.02 MB |
| `java` | `square/javapoet` | `src/main/java/com/squareup/javapoet/MethodSpec.java::methodBuilder` | `PASS` (20.0ms vs 127.8ms) | `src/main/java/com/squareup/javapoet/ArrayTypeName.java::annotated` | `PASS` (18.3ms vs 108.9ms, 0) | 418 KB | 37.02 MB |
| `csharp` | `jbogard/MediatR` | `src/MediatR/Mediator.cs::Send` | `PASS` (16.3ms vs 435.2ms) | `src/MediatR/Mediator.cs::CreateStream` | `PASS` (21.2ms vs 507.2ms, 9) | 524 KB | 38.52 MB |
| `php` | `Seldaek/monolog` | `src/Monolog/Logger.php::addRecord` | `PASS` (26.5ms vs 187.1ms) | `src/Monolog/DateTimeImmutable.php::__construct` | `PASS` (19.3ms vs 333.8ms, 0) | 868 KB | 45.61 MB |
| `kotlin` | `square/okio` | `okio/src/commonMain/kotlin/okio/ByteString.kt::encodeUtf8` | `PASS` (53.6ms vs 1936.3ms) | `okio-assetfilesystem/src/main/kotlin/okio/assetfilesystem/AssetFileSystem.kt::appendingSink` | `PASS` (67.8ms vs 1414.2ms, 6) | 3,342 KB | 69.28 MB |
| `dart` | `ReactiveX/rxdart` | `lib/src/subjects/behavior_subject.dart::seeded` | `PASS` (16.2ms vs 1141.8ms) | `example/flutter/github_search/lib/github_api.dart::isEmpty` | `PASS` (17.1ms vs 1057.3ms, 0) | 545 KB | 41.74 MB |
| `typescript` | `colinhacks/zod` | `src/types.ts::parse` | `PASS` (174.1ms vs 539.1ms) | `deno/lib/ZodError.ts::errors` | `PASS` (137.1ms vs 278.6ms, 2) | 8,188 KB | 65.08 MB |

---

## 6. Mutation, Concurrency, Corruption & Lifecycle Fault Qualification

Verified in `tests/test_phase12b4a_faults_and_mutations.py` (`10/10` passing):
1. Source modification after indexing -> `REJECTED_STALE_SNAPSHOT`
2. Config / feature-flag change -> `REJECTED_STALE_SNAPSHOT`
3. Deleted and renamed files -> `REJECTED_STALE_SNAPSHOT`
4. Generated file & unsaved editor-overlay divergence -> `REJECTED_STALE_SNAPSHOT`
5. Concurrent generation publication under `open_pinned_read_session` lease -> pinned reader unaffected & active updates atomically
6. Missing symbol declarations -> fail closed (`REJECTED_INCOMPLETE_COVERAGE` / `REJECTED_CORRUPT_INDEX`)
7. Orphaned edge endpoints / corrupt parse state -> `REJECTED_CORRUPT_INDEX`
8. Truncated coverage & `dynamic_gap_files` boundary -> `REJECTED_INCOMPLETE_COVERAGE`
9. Invalid `resolution_evidence` / `tier` in SQLite -> `REJECTED_CORRUPT_INDEX`
10. Interrupted `BUILDING` generation -> fail closed (`NONE` on strict mode, recovers cleanly to `COLD_FALLBACK` when permitted)
