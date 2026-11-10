# Pi Lite Phase 12B.4a-1 — Indexed Reconstruction Completeness, Unseen-Query Independence & Scalability Certification Report

**Branch:** `feat/phase12b4a-indexed-query-reconstruction`  
**Base (`main`):** `446c7aba417753fcde1f619cb97edab7f455d1ee`  
**Prior Candidate:** `6cb0c3e659c1d79ccabd8a7e65c335874e29ffc0`  
**Production Indexed Reads:** `DISABLED` (`production_indexed_reads_enabled = false`)  
**Machine-Readable Evaluator Artifact:** `docs/architecture/phase12/phase12b4a1_certification_report.json`

---

## Executive Certification Finding

1. **Snapshot Replay Eliminated (`all_zero_snapshots = true`):** Every `FILE_SCOPED` SQLite index across all 11 pinned real repositories stores **`0` rows** in `shadow_query_snapshots`. Reconstruction executes exclusively against persistent relational tables (`file_records`, `symbol_declarations`, `call_edges`, `semantic_dependencies`, `index_coverage`).
2. **Coverage Soundness Enforced (`12b4a1.v1`):** `index_coverage.metadata_json` now carries an explicit structural coverage certificate (`analyzed_symbols_by_file`, `zero_external_ref_symbols_by_file`, `whole_file_queried_files`, `fanout_truncated_files`, `discovered_candidates_count_by_file`, `scanned_workspace_files_count`, `excluded_dirs_configured`, `external_callers_enumerated`, `supports_unqueried_targets`, `precomputed_target_fanout_used`, `complete_relationship_kinds`, `incomplete_provider_layers`). Truncated fanouts, `whole_q`-only builds, unanalyzed symbols, caller-file leakage in `symbol_declarations`, and file-level unresolved dynamic gaps fail closed with explicit `REJECTED_INCOMPLETE_COVERAGE` reasons.
3. **Honest Unseen-Target Classification (`PRECOMPUTED_TARGET_EVIDENCE_RELATIONAL_RECONSTRUCTION`):** Index-time scan instrumentation across all 11 repositories proves **`unseen_queries_explicitly_precomputed = 11`**, **`unseen_queries_truly_unqueried = 0`**, and `supports_unqueried_targets = false`. Passing reconstruction on secondary/unseen targets comes from relational traversal over precomputed per-symbol fanout scans during `build_file_scoped(..., include_per_symbol_fanout=True)` — **not** generalized unqueried-target reconstruction. When per-symbol fanout is disabled (`include_per_symbol_fanout=False`), `nofan` builds demote strictly to `QUERY_SCOPED` (`nofan_demoted_to_query_scoped = true`) and all 11 unseen targets fail closed (`REJECTED_INCOMPLETE_COVERAGE`).
4. **Strict Fail-Closed Python Dynamic-Gap Boundaries:** `pallets/click` now rejects **both** `src/click/core.py::invoke` (`10/11` primary PASS) and `examples/aliases/aliases.py::add_alias` (`10/11` unseen PASS) with `REJECTED_INCOMPLETE_COVERAGE` because file-level scans detect unresolved dynamic dispatch boundaries (`examples/aliases/aliases.py` `whole_q` reports `answerability = PARTIAL_DYNAMIC_GAP` with `8` unresolved callsites).
5. **High Precomputed-Fanout Build Cost on Dense Files:** Cold `FILE_SCOPED` builds execute **`12`–`272` production scans** (`5,239.5 ms` in `express` up to `353,279.5 ms` in C++ `fmtlib/fmt` and `127,358.0 ms` in Kotlin `square/okio`). Furthermore, snapshot-free (`store_snapshots=False`) incremental rebuilds cannot reuse snapshots from `shadow_query_snapshots` and must re-scan all callable candidates in modified files.

---

## Workstream A — Coverage Certificate Soundness (`coverage_certificate_version = "12b4a1.v1"`)

Implemented in `mcp_server/semantic_index/shadow.py` (`_compute_coverage_record`, `build_full`, `build_incremental`, `build_file_scoped`, `build_repository_complete`) and verified in `mcp_server/semantic_index/reconstruction.py` (`_validate_coverage_for_query`):

- **No Promotion from `whole_file_covered` Alone:** If `include_per_symbol_fanout=False` (only `symbols=()` was scanned), `clean_covered_files` stays empty and `completeness_level` remains `QUERY_SCOPED`.
- **Truncation Exclusion:** Any target file whose fanout was skipped (`not include_per_symbol_fanout`, `len(extra_cands) > 150`, or `len(all_cands) > max_symbols_per_file`) is recorded in `fanout_truncated_files`, excluded from `covered_files`, sets `external_callers_enumerated = False`, and rejects queries with `FILE_FANOUT_TRUNCATED_UNCOVERED` / `TARGET_SYMBOL_NOT_CERTIFIED_IN_FILE_COVERAGE`.
- **Certificate-Bound Symbol Check:** Presence of a target in `symbol_declarations` alone never grants coverage (`UNCOVERED_FILE_TARGET_IN_FILE_SCOPED_INDEX` for caller files; `TARGET_SYMBOL_NOT_CERTIFIED_IN_FILE_COVERAGE` if omitted from `analyzed_symbols_by_file` / `zero_external_ref_symbols_by_file`).
- **Repository-Complete Guard:** `REPOSITORY_COMPLETE` requires `external_callers_enumerated = True` (`REPOSITORY_COMPLETE_EXTERNAL_CALLERS_NOT_ENUMERATED` otherwise).
- **Dynamic Gap Detection Across All Executed Scans:** Both `unresolved_callsites`, non-`COMPLETE` `answerability`, and unedged callers (`hop_distance > 0` without outgoing edge) populate `dynamic_gap_files` across symbol and whole-file scans.

Verified in `tests/test_phase12b4a1_certification_audit.py::test_workstream_a_coverage_certificate_soundness` (PASS).

---

## Workstream B — Unseen-Query Independence Audit (11 Pinned Real Repositories)

Every production invocation during `build_file_scoped` was instrumented with `production_scan_count`, `pre_fanout_discovery_scans`, `adapter_execution_ms`, and `queried_targets_log`. All builds ran with `store_snapshots=False` (`0` rows in `shadow_query_snapshots`).

| Language | Repository | Primary Target & Status | Unseen Target & Status | Scans (`Disc+Fan`) | Discovered -> Analyzed | `nofan` Level & Unseen Reject Reason | Classification |
|---|---|---|---|---:|---|---|---|
| `rust` | `dtolnay/anyhow` | `src/error.rs::msg` (`PASS`) | `build/probe.rs::fmt` (`PASS`) | `72` (`4+68`) | `4+64` -> `4+62` (`2` zero-ref) | `QUERY_SCOPED` / `UNCOVERED_QUERY_TARGET_IN_QUERY_SCOPED_INDEX` | `PRECOMPUTED_TARGET_EVIDENCE_RELATIONAL_RECONSTRUCTION` |
| `python` | `pallets/click` | `src/click/core.py::invoke` (`REJECTED_INCOMPLETE_COVERAGE`) | `examples/aliases/aliases.py::add_alias` (`REJECTED_INCOMPLETE_COVERAGE`) | `109` (`2+107`) | `15+91` -> `15+90` (`1` zero-ref) | `QUERY_SCOPED` / `DYNAMIC_DISPATCH_GAP_BOUNDARY:examples/aliases/aliases.py` | `PRECOMPUTED_TARGET_EVIDENCE_RELATIONAL_RECONSTRUCTION` |
| `go` | `spf13/cobra` | `command.go::ExecuteC` (`PASS`) | `bash_completions.go::GenBashCompletion` (`PASS`) | `145` (`4+141`) | `17+122` -> `17+122` | `QUERY_SCOPED` / `UNCOVERED_QUERY_TARGET_IN_QUERY_SCOPED_INDEX` | `PRECOMPUTED_TARGET_EVIDENCE_RELATIONAL_RECONSTRUCTION` |
| `javascript` | `expressjs/express` | `lib/router/index.js::handle` (`PASS`) | `examples/auth/index.js::authenticate` (`PASS`) | `22` (`2+20`) | `3+15` -> `3+15` | `QUERY_SCOPED` / `UNCOVERED_QUERY_TARGET_IN_QUERY_SCOPED_INDEX` | `PRECOMPUTED_TARGET_EVIDENCE_RELATIONAL_RECONSTRUCTION` |
| `cpp` | `fmtlib/fmt` | `include/fmt/core.h::vformat` (`PASS`) | `include/fmt/args.h::clear` (`PASS`) | `165` (`4+161`) | `12+147` -> `12+147` | `QUERY_SCOPED` / `UNCOVERED_QUERY_TARGET_IN_QUERY_SCOPED_INDEX` | `PRECOMPUTED_TARGET_EVIDENCE_RELATIONAL_RECONSTRUCTION` |
| `java` | `square/javapoet` | `.../MethodSpec.java::methodBuilder` (`PASS`) | `.../ArrayTypeName.java::annotated` (`PASS`) | `50` (`4+46`) | `8+38` -> `8+36` (`2` zero-ref) | `QUERY_SCOPED` / `UNCOVERED_QUERY_TARGET_IN_QUERY_SCOPED_INDEX` | `PRECOMPUTED_TARGET_EVIDENCE_RELATIONAL_RECONSTRUCTION` |
| `csharp` | `jbogard/MediatR` | `src/MediatR/Mediator.cs::Send` (`PASS`) | `src/MediatR/Mediator.cs::CreateStream` (`PASS`) | `12` (`2+10`) | `9` -> `9` | `QUERY_SCOPED` / `UNCOVERED_QUERY_TARGET_IN_QUERY_SCOPED_INDEX` | `PRECOMPUTED_TARGET_EVIDENCE_RELATIONAL_RECONSTRUCTION` |
| `php` | `Seldaek/monolog` | `src/Monolog/Logger.php::addRecord` (`PASS`) | `src/Monolog/DateTimeImmutable.php::__construct` (`PASS`) | `41` (`4+37`) | `4+35` -> `4+31` (`4` zero-ref) | `QUERY_SCOPED` / `UNCOVERED_QUERY_TARGET_IN_QUERY_SCOPED_INDEX` | `PRECOMPUTED_TARGET_EVIDENCE_RELATIONAL_RECONSTRUCTION` |
| `kotlin` | `square/okio` | `.../ByteString.kt::encodeUtf8` (`PASS`) | `.../AssetFileSystem.kt::appendingSink` (`PASS`) | `68` (`4+64`) | `25+37` -> `25+37` | `QUERY_SCOPED` / `UNCOVERED_QUERY_TARGET_IN_QUERY_SCOPED_INDEX` | `PRECOMPUTED_TARGET_EVIDENCE_RELATIONAL_RECONSTRUCTION` |
| `dart` | `ReactiveX/rxdart` | `.../behavior_subject.dart::seeded` (`PASS`) | `.../github_api.dart::isEmpty` (`PASS`) | `45` (`4+41`) | `12+27` -> `12+27` | `QUERY_SCOPED` / `UNCOVERED_QUERY_TARGET_IN_QUERY_SCOPED_INDEX` | `PRECOMPUTED_TARGET_EVIDENCE_RELATIONAL_RECONSTRUCTION` |
| `typescript` | `colinhacks/zod` | `src/types.ts::parse` (`PASS`) | `deno/lib/ZodError.ts::errors` (`PASS`) | `272` (`4+268`) | `40+226` -> `40+226` | `QUERY_SCOPED` / `UNCOVERED_QUERY_TARGET_IN_QUERY_SCOPED_INDEX` | `PRECOMPUTED_TARGET_EVIDENCE_RELATIONAL_RECONSTRUCTION` |

**Result:** `10/11` primary `PASS` (`1` safely rejected on dynamic gap), `10/11` unseen `PASS` (`1` safely rejected on file-level dynamic gap), `11/11` unseen targets explicitly precomputed during index build, `0/11` truly unqueried reconstructions, `11/11` `QUERY_SCOPED` rejections when fanout is disabled.

---

## Workstream C — Schema Version Compatibility (`12b3.v1 -> 12b4.v1`) & CBM Isolation

Verified in `tests/test_phase12b4a1_certification_audit.py::test_workstream_c_schema_12b3_to_12b4_compatibility_and_cbm_isolation` (PASS):

1. Opening a valid `12b3.v1` database (lacking `index_coverage` and tagged `schema_version='12b3.v1'`) with strict read (`allow_cold_fallback=False`) fails closed with `REJECTED_CORRUPT_INDEX` (`SchemaMismatchError`).
2. Strict `SemanticIndexStore.initialize(quarantine_and_reset_on_corruption=False)` raises `SchemaMismatchError` while preserving a diagnostic quarantine snapshot under `quarantine_dir/snap_*`.
3. Active `GenerationPinLease` on the `12b3.v1` generation blocks replacement with `GenerationPinnedError`.
4. After lease release, interrupted `build_full(..., fault_inject_stage="before_publish")` leaves **`0` active generations** (`status == GenerationState.INVALID` for faulted attempts); subsequent clean `build_file_scoped` publishes `12b4.v1` with full parity (`PASS`).
5. An isolated legacy CBM SQLite database maintains identical `SHA256` bytes before and after quarantine, fault injection, and `12b4.v1` rebuild.
6. Also fixed a newly uncovered concurrency race in `SemanticIndexStore.initialize` (`mcp_server/semantic_index/store.py`) where uninitialized new DB creation raced with concurrent quarantine verification (`IndexCorruptionError: ZERO_BYTE_DATABASE_FILE`) by wrapping the check-and-create path under `_WriterLock`.

---

## Workstream D — Indexing Scalability, Incremental Rebuild & Break-Even Analysis

### Cold Build, Read Latency & Break-Even Matrix (11 Pinned Repositories)

| Language | `nofan` Build (`ms`) | `FILE_SCOPED` Cold Build (`ms`) | Adapter Exec (`ms`) | Fingerprint (`ms`) | Coverage Check (`ms`) | Reconstruct Prim (`ms`) | Cold Prim (`ms`) | Break-Even Prim (`queries`) | Break-Even Unseen (`queries`) | DB Size (`bytes`) | Peak RSS (`MB`) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `rust` | `349.6` | `9,983.0` | `9,316.7` | `7.5` | `13.1` | `24.3` | `150.5` | `80` | `93` | `573,440` | `36.88` |
| `python` | `584.6` | `9,888.2` | `8,832.6` | `8.2` | `38.4` | `46.9` | `262.4` | `N/A` | `N/A` | `1,843,200` | `60.94` |
| `go` | `720.3` | `47,676.8` | `45,575.8` | `10.4` | `24.5` | `43.7` | `343.4` | `160` | `143` | `1,699,840` | `45.20` |
| `javascript` | `678.3` | `5,239.5` | `4,502.4` | `11.1` | `8.9` | `21.7` | `268.1` | `22` | `33` | `405,504` | `39.03` |
| `cpp` | `4,263.0` | `353,279.5` | `343,548.1` | `8.3` | `41.5` | `60.3` | `2,160.2` | `169` | `189` | `3,723,264` | `94.66` |
| `java` | `485.0` | `6,495.6` | `5,649.4` | `7.4` | `12.3` | `21.2` | `101.7` | `81` | `94` | `389,120` | `38.05` |
| `csharp` | `546.9` | `5,856.0` | `4,729.5` | `9.3` | `9.6` | `20.9` | `483.2` | `13` | `12` | `491,520` | `40.04` |
| `php` | `1,025.1` | `9,644.3` | `8,310.4` | `7.4` | `10.0` | `19.0` | `164.9` | `67` | `37` | `835,584` | `45.91` |
| `kotlin` | `4,741.8` | `127,358.0` | `118,383.7` | `15.2` | `52.2` | `79.3` | `1,852.2` | `72` | `93` | `3,309,568` | `69.54` |
| `dart` | `2,750.3` | `53,830.4` | `48,356.4` | `8.7` | `7.5` | `17.2` | `1,000.0` | `55` | `45` | `516,096` | `41.81` |
| `typescript` | `1,417.5` | `76,414.8` | `72,605.0` | `10.1` | `141.6` | `197.4` | `461.8` | `289` | `530` | `8,163,328` | `65.36` |

### Incremental Single-Edit Rebuild Measurements (6 Measured Repositories)

Because `build_incremental()` carry-forward relies on `shadow_query_snapshots` when skipping clean queries, snapshot-free (`store_snapshots=False`) incremental rebuilds re-scan every callable candidate in the modified dirty file:

| Language | Probed Edited File | Transitively Invalidated Files | Dirty Scans | Dirty Adapter Exec (`ms`) | Single-File Dirty Rebuild (`ms`) | Incremental Break-Even (`queries`) |
|---|---|---:|---:|---:|---:|---:|
| `rust` | `src/error.rs` | `0` | `65` | `8,107.4` | `8,674.2` | `69` |
| `cpp` | `include/fmt/args.h` | `0` | `15` | `26,067.1` | `30,379.3` | `17` |
| `java` | `.../MethodSpec.java` | `5` | `39` | `4,735.9` | `5,229.7` | `65` |
| `csharp` | `src/MediatR/Mediator.cs` | `23` | `12` | `4,870.1` | `5,952.4` | `12` |
| `kotlin` | `.../AssetFileSystem.kt` | `146` | `28` | `36,820.6` | `40,559.5` | `30` |
| `typescript` | `deno/lib/ZodError.ts` | `0` | `43` | `12,578.3` | `13,681.9` | `95` |

### Why C++ Build Time Dominates & Production Implications

In `fmtlib/fmt`, `include/fmt/core.h` (`147` candidates) + `include/fmt/args.h` (`12` candidates) executes `165` sequential `analyze_symbol_impact_production` invocations (`~2.1s` per call under repository-wide adapter scanning -> `343.5s` adapter execution, `353.3s` total). Therefore, per-symbol fanout construction does **not** scale cleanly for dense C++/Kotlin/TypeScript files if enabled synchronously on hot paths; enabling indexed reads for production requires batching/whole-graph single-pass indexing in a subsequent phase rather than repeating N production scans per file.

---

## Workstream E — 12 Adversarial Parity Verification Cases

Verified in `tests/test_phase12b4a1_certification_audit.py::test_workstream_e_12_adversarial_parity_scenarios` (PASS):

1. Unindexed incoming caller outside covered files -> `REJECTED_STALE_SNAPSHOT`
2. Newly added cross-file caller -> `REJECTED_STALE_SNAPSHOT` before rebuild; `PASS` after rebuild
3. Renamed target symbol -> `REJECTED_STALE_SNAPSHOT`
4. Deleted target file -> `REJECTED_STALE_SNAPSHOT`
5. Shifted source line spans -> `REJECTED_STALE_SNAPSHOT`
6. Unresolved dynamic `__getattr__` edge -> `REJECTED_INCOMPLETE_COVERAGE` / `COLD_FALLBACK` (never misclassified as indexed `PASS`)
7. Stale config fingerprint -> `REJECTED_STALE_SNAPSHOT`
8. Deleted `index_coverage` certificate -> `UNKNOWN_INDEX_COVERAGE`
9. Truncated coverage flag (`is_truncated=1`) -> `INDEX_GENERATION_TRUNCATED`
10. Competing identical symbol names across 2 files -> unqualified rejects with `AMBIGUOUS_UNQUALIFIED_SYMBOL`; file-qualified passes parity
11. Partial file-scoped indexing (`max_symbols_per_file=1`) -> `REJECTED_INCOMPLETE_COVERAGE`
12. Corrupted extra injected edge in `call_edges` -> comparator `FAIL` with `len(extra_edges) == 1`

---

## Workstream F — Verification & Regression Summary

1. **Full Repository Suite (`python3 -m pytest tests/ -q`):** **`719 passed, 2 skipped, 4 warnings`** in `174.06s` (`0` failures).
2. **Targeted Certification Breakdown (`python3 -m pytest -rs -q tests/test_phase12b*.py tests/test_*_semantic_adapter.py tests/test_phase11_evaluation.py tests/test_phase12a_qualification.py tests/test_six_fixture_differential.py tests/test_cbm_sqlite*.py tests/test_mcp_registry.py tests/test_server.py`):** **`349 passed, 0 failed, 0 skipped`** in `130.09s`.
3. **Production Flag & Protected Files Guard:**
   - `production_indexed_reads_enabled = false` verified across codebase and evaluator outputs.
   - Zero diff vs `main` (`446c7aba417753fcde1f619cb97edab7f455d1ee`) across `mcp_server/impact/`, `mcp_server/cbm_sqlite.py`, `mcp_server/server.py`, and `docs/architecture/phase12/manifests_real_repo/`.
