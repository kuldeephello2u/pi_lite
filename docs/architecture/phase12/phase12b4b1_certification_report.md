# Pi Lite Phase 12B.4b-1 — Whole-Graph Independent Integrity & Matched Benchmark Certification Report

**Branch:** `feat/phase12b4b-whole-graph-feasibility`  
**Base (`main`):** `49cd71c6b39d33d098f8be46029f9ac85eeaccaa`  
**Prior Candidate:** `11ded35d6afb04316e7ac696b4f8acdabc79d6f5`  
**Production Indexed Reads:** `DISABLED` (`production_indexed_reads_enabled = false`)  
**Machine-Readable Benchmark Artifact:** `docs/architecture/phase12/phase12b4b1_certification_report.json`

---

## Executive Summary

1. **Workstream A — Production Oracle Defect Confirmed (`code.py`, Read-Only Audit):** Stage 4 of `CodeImpactProvider.analyze` (`mcp_server/impact/providers/code.py`) references nonexistent enum attributes `EdgeRelationship.MAY_CALL` (`lines 2344, 2521`) and `BindingStrength.UNLINKED_NAME_MATCH` (`line 2353`). Only Python Stage 4 is affected across all 11 adapters (all other 10 adapters return earlier and emit `EdgeRelationship.CONNECTS_TO`). Because each per-file pass wraps analysis in `try ... except Exception: continue` (`line 2531`) *after* mutating `heuristic_candidates` and `entities`, cold Python analysis silently drops both the dynamic/unlinked edge and every remaining callsite in affected files while leaving partial entity entries behind.
2. **Workstream B — Genuine Unseen Reconstruction & Zero Production Scans:** `WholeGraphIndexBuilder` executes **`0` target-specific production scans** (`target_specific_production_scans = 0`) and creates **`0` query-snapshot tables or rows**. Verified across `click`, `zod`, and `fmt`: all **`8/8`** clean unqueried targets match cold edges with **`0` missing** and **`0` extra** edges, while `pallets/click` (`src/click/core.py::invoke`) recovers `208` valid graph edges vs cold oracle's truncated `28` (`+180` valid test/caller edges dropped by the `MAY_CALL` crash) and fails closed under `strict_dynamic_rejection=True` (`REJECTED_INCOMPLETE_COVERAGE` / `DYNAMIC_DISPATCH_GAP_BOUNDARY:src/click/core.py`).
3. **Workstream C — Isolated Schema (`12b4b.wg.v1`) & Atomic Lifecycle Safety:** `WholeGraphIndexStore` uses a separate SQLite schema `12b4b.wg.v1` incompatible with `12b3.v1` and `12b4.v1` (`SchemaMismatchError`). Faults injected at `in_building_txn` and `before_publish` preserve the prior `ACTIVE` generation, WAL pinned-reader sessions isolate concurrent readers during rebuilds, corrupt DB/JSON payloads fail closed, and legacy CBM SQLite databases remain byte-for-byte unchanged.
4. **Workstream D — Matched Reproducible Benchmark (`12B.4a` vs `12B.4b`):** In fresh isolated subprocesses on pinned `pallets/click`, `colinhacks/zod`, and `fmtlib/fmt`, whole-graph indexing cuts full cold build time by **`18.27x`** (Python: `10,736.2 ms -> 587.7 ms`), **`94.88x`** (TypeScript: `78,241.4 ms -> 824.7 ms`), and **`138.77x`** (C++: `349,123.0 ms -> 2,515.9 ms`) while upgrading coverage from `2` covered files (`FILE_SCOPED`) to all `71` / `157` / `67` repository files (`REPOSITORY_COMPLETE`). SQL-native incremental carry-forward (`_publish_incremental_sql`) cuts single-edit rebuilds by **`10.61x`** (`120.5 ms` Python), **`47.10x`** (`296.5 ms` TypeScript), and **`84.60x`** (`365.5 ms` C++).

---

## Workstream A — Production Oracle Defect Audit (`EdgeRelationship.MAY_CALL` / `BindingStrength.UNLINKED_NAME_MATCH`)

**Audit Scope (Strictly Read-Only — Zero Production Code Edits):**

- **Exact Locations:** `grep -rn "MAY_CALL\|UNLINKED_NAME_MATCH"` across `mcp_server/`, `tests/`, and `docs/architecture/phase12/manifests_real_repo/` yields only 3 occurrences, all inside Python Stage 4 of `mcp_server/impact/providers/code.py`:
  - `code.py:2344`: `relationship=EdgeRelationship.MAY_CALL.value` (unlinked candidate branch)
  - `code.py:2353`: `"binding_strength": BindingStrength.UNLINKED_NAME_MATCH.value`
  - `code.py:2521`: `relationship=EdgeRelationship.MAY_CALL.value` (`visitor.dynamic_candidates` branch)
- **Enum Verification (`mcp_server/impact/models.py`):** `EdgeRelationship` defines 16 members (no `MAY_CALL`); `BindingStrength` defines 5 members ending at `UNBOUND` (no `UNLINKED_NAME_MATCH`).
- **Adapter Scope:** Only the Python path in `CodeImpactProvider.analyze` reaches lines 2344–2531; the other 10 language adapters return earlier and emit `EdgeRelationship.CONNECTS_TO.value`.
- **Silent Suppression & Truncation Mechanism (`code.py:2531`):**
  1. `pallets/click` (`src/click/core.py::invoke`): `CallSiteVisitor` extracted `260` confirmed calls and `1` dynamic candidate across `15` affected files (`src/click/testing.py` + `14` `tests/test_*.py`), yet `CodeImpactProvider` appended `15` `heuristic_candidates` and `entities` before crashing with `AttributeError` in each file and catching it via `except Exception: continue` (`code.py:2531`), dropping all subsequent callsites/edges (`has_edge=False` on all 15 `heuristic_candidates`, leaving `28` cold edges vs `208` valid whole-graph edges).
  2. Frozen Phase 11 Transfer Python fixture (`tests/fixtures/phase11_transfer/python`, `src/inventory_service.py::reserve_stock`): `src/dynamic_stock_dispatcher.py::invoke` (`getattr(target, 'reserve_stock')(sku, qty)`) was added to `heuristic_candidates` (`1`) and `entities`, crashed at `code.py:2344`, and yielded `0` edges from `DynamicDispatcher.invoke` (cold `edges=5`). Phase 11 (`process_order`) and Holdout (`dispatch_alert`) Python fixtures had `heur=0, unres=0`.
- **Recommended `DEV` Remediation Plan (Separate Approved Task):**
  1. Fix `code.py:2344, 2353, 2521` in a dedicated `DEV` task — either add `EdgeRelationship.MAY_CALL` and `BindingStrength.UNLINKED_NAME_MATCH` to `models.py` (with schema/contract review) or map unlinked/dynamic calls to sanctioned `EdgeRelationship.CONNECTS_TO` + `BindingStrength.WEAK_NAME_MATCH` / `UNBOUND` and re-order list mutation so edges/entities remain atomic, plus replace broad `except Exception: continue` or surface parse/internal errors cleanly.
  2. Re-run Phase 11 / Transfer / 12A qualification oracle baselines after fixing `code.py`, since `pallets/click::invoke` and `phase11_transfer/python::reserve_stock` cold outputs will legitimately gain missing edges.

---

## Workstream B — Independent Whole-Graph Correctness & Hardenings

Implemented in `mcp_server/semantic_index/whole_graph.py` and verified by `tests/test_phase12b4b1_integrity_audit.py` + `evaluate_phase12b4b1_matched_benchmark.py`:

| Repository & Language | Target | Cold Edges | WG Edges | Missing | Extra | Default WG Status | Strict Dynamic Mode (`strict_dynamic_rejection=True`) |
|---|---|---:|---:|---:|---:|---|---|
| `pallets/click` (`python`) | `examples/aliases/aliases.py::add_alias` | `1` | `1` | `0` | `0` | `RECONSTRUCTED` | `RECONSTRUCTED` |
| `pallets/click` (`python`) | `src/click/core.py::invoke` | `28` (truncated by `MAY_CALL` bug) | `208` | `0` | `+180` valid direct/test edges recovered | `RECONSTRUCTED` | `REJECTED_INCOMPLETE_COVERAGE` (`DYNAMIC_DISPATCH_GAP_BOUNDARY:src/click/core.py`) |
| `colinhacks/zod` (`typescript`) | `src/types.ts::parse` | `500` | `500` | `0` | `0` | `RECONSTRUCTED` | `RECONSTRUCTED` |
| `colinhacks/zod` (`typescript`) | `src/types.ts::safeParse` | `146` | `146` | `0` | `0` | `RECONSTRUCTED` | `RECONSTRUCTED` |
| `colinhacks/zod` (`typescript`) | `deno/lib/ZodError.ts::errors` | `2` | `2` | `0` | `0` | `RECONSTRUCTED` | `RECONSTRUCTED` |
| `colinhacks/zod` (`typescript`) | `src/helpers/parseUtil.ts::makeIssue` | `2` | `2` | `0` | `0` | `RECONSTRUCTED` | `RECONSTRUCTED` |
| `fmtlib/fmt` (`cpp`) | `include/fmt/core.h::vformat` | `11` | `11` | `0` | `0` | `RECONSTRUCTED` | `RECONSTRUCTED` |
| `fmtlib/fmt` (`cpp`) | `include/fmt/core.h::print` | `18` | `18` | `0` | `0` | `RECONSTRUCTED` | `RECONSTRUCTED` |
| `fmtlib/fmt` (`cpp`) | `include/fmt/args.h::clear` | `8` | `8` | `0` | `0` | `RECONSTRUCTED` | `RECONSTRUCTED` |

Additional Workstream B hardening & negative controls verified in `tests/test_phase12b4b1_integrity_audit.py`:
- **Zero Target-Specific Build Scans & Snapshot-Free Schema:** Enforced via test monkeypatch banning `_execute_production_query`, `CodeImpactProvider.analyze`, and `UnifiedImpactEngine.analyze` during `build_full` and `build_incremental`, plus verifying zero `*snapshot*` tables in SQLite and `target_specific_production_scans_count == 0`.
- **Fail-Closed Query Guards (`WholeGraphQueryEngine.query`):**
  - Verifies `parse_status == "OK"`, `completeness_level == "REPOSITORY_COMPLETE"`, `whole_graph_extraction == True`, `has_partial_provider == 0`, and valid JSON metadata.
  - Missing file returns `REJECTED_TARGET_MISSING` (`TARGET_FILE_NOT_FOUND_IN_INDEX`).
  - Missing symbol returns `REJECTED_TARGET_MISSING` (`TARGET_SYMBOL_NOT_FOUND_IN_INDEX`).
  - Multiple unqualified matches across distinct containers/files reject with `AMBIGUOUS_UNQUALIFIED_SYMBOL` (`reject_on_truncation` & exact-target distinction preserved).
  - Budget exhaustion (`max_entities` / `max_edges`) marks `truncated=True`, `completeness="TRUNCATED"`, and when `reject_on_truncation=True` rejects with `REJECTED_TRUNCATED` (`TRUNCATED_OUTPUT_REQUIRES_LARGER_BUDGET`).
- **Edge Semantics & Incremental File Lifecycle (`C++`):** Overload/template disambiguation (`operator<<`), file deletion, file rename, and excluded generated-file cleanup all maintain exact graph parity across incremental SQL carry-forward rebuilds.

---

## Workstream C — Schema Isolation (`12b4b.wg.v1`) & Fault Recovery

Verified in `tests/test_phase12b4b1_integrity_audit.py::test_workstream_c_schema_isolation_faults_pinned_reader_and_cbm_safety`:
1. `WholeGraphIndexStore` rejects legacy Phase 12B (`12b4.v1` / `12b3.v1`) databases with `SchemaMismatchError`.
2. Faults injected during `in_building_txn` and `before_publish` fail without disturbing the prior `ACTIVE` generation or active pinned WAL reader snapshots; subsequent clean `build_incremental` succeeds.
3. Corrupt SQLite bytes or malformed `metadata_json` rows fail closed (`SchemaMismatchError` / `IndexCorruptionError` / `REJECTED_CORRUPT_INDEX`).
4. Separate CBM SQLite databases remain untouched with identical `SHA256` digests.

---

## Workstream D — Matched Reproducible Benchmark (`12B.4a` vs `12B.4b`)

**Environment (`docs/architecture/phase12/phase12b4b1_certification_report.json`):** `Intel(R) Core(TM) i5-4590S CPU @ 3.00GHz` (`4` cores), `Linux-7.0.0-42-generic-x86_64-with-glibc2.39`, Python `3.12.3`, fresh subprocess per sample, `VmHWM` Peak RSS from `/proc/self/status`, SQL-native incremental carry-forward (`_publish_incremental_sql`).

*Scope Difference:* Phase 12B.4a builds only cover `2` selected target files (`FILE_SCOPED`, `109–272` production scans); Phase 12B.4b Whole-Graph indexes **all** source files in the repository (`REPOSITORY_COMPLETE`, `1` parser pass, `0` target scans).

### Build, Incremental Rebuild, Resource & Query Latency Summary

| Language & Repo (Files) | Metric | Phase 12B.4a (`FILE_SCOPED`, 2 files) | Phase 12B.4b Whole-Graph (`REPOSITORY_COMPLETE`, all files) | Speedup / Notes |
|---|---|---:|---:|---|
| **`python`** `pallets/click` (`71` files) | Cold Build Median `[Min–Max]` | `10,736.2 ms` `[9,816.8–11,244.6]` (`n=3`, `109` scans) | **`587.7 ms`** `[540.0–715.8]` (`n=3`, `0` target scans) | **`18.27×`** (`fp=20.2`, `parse=404.1`, `persist=171.0 ms`) |
| | Single-Edit Inc Rebuild | `1,277.8 ms` `[1,006.6–1,385.4]` (`17` scans) | **`120.5 ms`** `[118.8–137.7]` (`1` dirty / `70` reused) | **`10.61×`** (`inc_parse=2.3`, `inc_persist=86.7 ms`) |
| | Peak RSS (`VmHWM`) / DB Size | `61.23 MB` / `1.86 MB` | `69.11 MB` / `6.25 MB` | Clean bounded footprint |
| | Probe Query (`add_alias`) | — | `72.1 ms` vs Cold `18.9 ms` (`break_even = N/A`) | Cold Python is faster on tiny 1-edge helper; WG wins on core/multi-caller targets |
| **`typescript`** `colinhacks/zod` (`157` files) | Cold Build Median `[Min–Max]` | `78,241.4 ms` `[76,645.2–79,837.6]` (`n=2`, `272` scans) | **`824.7 ms`** `[705.8–857.5]` (`n=3`, `0` target scans) | **`94.88×`** (`fp=28.7`, `parse=528.1`, `persist=256.7 ms`) |
| | Single-Edit Inc Rebuild | `13,966.8 ms` `[13,920.0–14,013.7]` (`43` scans) | **`296.5 ms`** `[291.4–358.5]` (`9` dirty / `148` reused) | **`47.10×`** (`inc_parse=79.3`, `inc_persist=154.2 ms`) |
| | Peak RSS (`VmHWM`) / DB Size | `65.97 MB` / `8.16 MB` | `53.53 MB` / `9.58 MB` | Lower RSS than 12B.4a |
| | Query Break-Even | — | `parse`: `141.0 ms` vs `481.3 ms` (**`3`** queries); `safeParse`: `137.8` vs `333.1` (**`5`**); `errors`: `107.0` vs `299.1` (**`5`**) | Amortizes full-repo build in 3–5 queries |
| **`cpp`** `fmtlib/fmt` (`67` files) | Cold Build `[Min–Max]` | `349,123.0 ms` (`n=1`, `165` scans) | **`2,515.9 ms`** `[2,490.6–2,548.6]` (`n=3`, `0` target scans) | **`138.77×`** (`fp=29.9`, `parse=2,002.4`, `persist=456.2 ms`) |
| | Single-Edit Inc Rebuild | `30,925.9 ms` (`n=1`, `15` scans) | **`365.5 ms`** `[346.7–423.4]` (`4` dirty / `63` reused) | **`84.60×`** (`inc_parse=27.0`, `inc_persist=238.6 ms`) |
| | Peak RSS (`VmHWM`) / DB Size | `96.38 MB` / `3.72 MB` | `110.68 MB` / `13.95 MB` | Clean bounded footprint |
| | Query Break-Even | — | `vformat`: `140.4 ms` vs `1,849.1 ms` (**`2`** queries); `print`: `161.0` vs `1,851.0` (**`2`**); `clear`: `160.3` vs `1,931.4` (**`2`**) | Amortizes full-repo build in **2** queries |

---

## Workstream E & F — Final Verification & Production Isolation Guard

All final regression runs were executed after the last code edit on branch `feat/phase12b4b-whole-graph-feasibility`:
- **Full Repository Suite (`python3 -m pytest tests/ -q`):** **`726 passed, 2 skipped, 4 warnings in 191.91s`** (`0` failures).
- **Targeted Certification Breakdown (`python3 -m pytest -rs -q tests/test_phase12b4b*.py tests/test_phase12b*.py tests/test_*_semantic_adapter.py tests/test_phase11_evaluation.py tests/test_phase12a_qualification.py tests/test_six_fixture_differential.py tests/test_cbm_sqlite*.py tests/test_mcp_registry.py tests/test_server.py tests/test_doc_sync.py tests/test_repository_hygiene.py`):** **`366 passed in 149.47s`** (`0` failures, `0` skipped).
- **Production Indexed Reads:** `production_indexed_reads_enabled = False` verified across codebase and evaluator artifacts.
- **Protected Files Isolation:** Zero diff vs `main` (`49cd71c6b39d33d098f8be46029f9ac85eeaccaa`) across `mcp_server/impact/`, `mcp_server/cbm_sqlite.py`, `mcp_server/server.py`, and `docs/architecture/phase12/manifests_real_repo/`.
- **Branch & Git Hygiene:** Changes committed cleanly on `feat/phase12b4b-whole-graph-feasibility` only; `main` untouched; no remote push, tag, deployment, or merge executed.

