# Pi Lite Phase 12B.4b — Whole-Graph Semantic Extraction Architecture & Feasibility Specification

**Branch:** `feat/phase12b4b-whole-graph-feasibility`  
**Base (`main`):** `49cd71c6b39d33d098f8be46029f9ac85eeaccaa`  
**Production Indexed Reads:** `DISABLED` (`production_indexed_reads_enabled = false`)  
**Prototype Module:** `mcp_server/semantic_index/whole_graph.py` (`WHOLE_GRAPH_SCHEMA_VERSION = "12b4b.wg.v1"`)  
**Evaluator Evidence:** `docs/architecture/phase12/phase12b4b_whole_graph_report.json`

---

## Executive Feasibility Decision

**FEASIBLE (Bounded-Pass Single-Parse Whole-Graph Extraction Validated Across Python, TypeScript & C++).**

Replacing Phase 12B.4a's repeated per-symbol production scan fanout (`12`–`272` full scans) with a single bounded workspace parse-and-fact extraction pass (reusing existing production parsers without duplicating parsers or refactoring production query routing) achieves:
- **`13.70x` faster build on Python (`pallets/click`):** `721.7 ms` (`71` file parses, `0` target scans) vs `9,888.2 ms` (`109` production scans).
- **`97.67x` faster build on TypeScript (`colinhacks/zod`):** `782.4 ms` (`157` file parses, `0` target scans) vs `76,414.8 ms` (`272` production scans); incremental single-file edit (`deno/lib/ZodError.ts`) drops from `13,681.9 ms` (`43` scans) to **`588.4 ms`** (`9/157` files rebuilt, `148` reused -> **`23.25x` faster**).
- **`129.75x` faster build on C++ (`fmtlib/fmt`):** `2,722.8 ms` (`67` file parses, `0` target scans) vs `353,279.5 ms` (`165` production scans); incremental single-file edit (`include/fmt/args.h`) drops from `30,379.3 ms` (`15` scans) to **`776.7 ms`** (`4/67` files rebuilt, `63` reused -> **`39.12x` faster**).
- **Zero-Snapshot Genuinely Unqueried Parity:** `0` `shadow_query_snapshots` table/rows, `0` target-specific scans during index build, **`0` missing edges / `0` extra edges / `0` classification/confidence/span diffs** across all clean unqueried targets (up to `500`-edge `zod` `src/types.ts::parse` and `146`-edge `src/types.ts::safeParse`, and all 3 `fmt` targets including `vformat`, `print`, `clear`), and explicit fail-closed rejection on dynamic `getattr` boundaries (`pallets/click` `src/click/core.py::invoke` -> `DYNAMIC_DISPATCH_GAP_BOUNDARY`).

---

## Workstream A — Eleven-Language Adapter Capability Matrix

All 10 language adapters (`mcp_server/impact/languages/`) plus Python (`mcp_server/impact/providers/code.py`) already separate target-agnostic syntax extraction (`*ASTParser.parse_file` + `*CallSiteAnalyzer.analyze` / `ast.parse`) from target-specific filtering (`discover_candidates`, `extract_package_exposures`, and target matching in `analyze_candidates`):

| Language | Parser & Entry Points | Caches / Stateful Attrs | Declarations Extracted | Directed Relationships Emitted | Dynamic / Unresolved Model | Bounded-Pass Extraction Bottleneck |
|---|---|---|---|---|---|---|
| `python` | stdlib `ast.parse` via `_AST_CACHE` + `CallSiteVisitor` (`code.py`) | Global `_AST_CACHE = BoundedASTCache(1024, 256MiB)` | `ClassDef`, `FunctionDef`, `AsyncFunctionDef`, protocols, decorators | `calls`, `covers_test`, `dispatches_indirect`, `exposes_package`, `declares_method`, `produces`, `references` (`MAY_CALL` crashes cold loop) | Populates `unresolved_callsites` (`DYNAMIC_GETATTR_GAP`, `ALIAS_REASSIGNMENT_GAP` -> `PARTIAL_DYNAMIC_GAP`) | `CodeImpactProvider.analyze` hits `AttributeError` on `EdgeRelationship.MAY_CALL` (`code.py:2344`) inside `except Exception: continue` |
| `typescript` | `tokenize_ts` + `TypeScriptASTParser.parse_file` (`typescript.py`) | `_TSCONFIG_CACHE`, `_RESOLVED_PATH_CACHE`, adapter target dicts | Classes, interfaces, methods+sigs, functions, type aliases, barrel exports | `calls`, `covers_test`, `dispatches_indirect`, `implements`, `exposes_package`, `references_type`, `connects_to` | No `unresolved_callsites`; emits `connects_to` + `heuristic_candidates` on `import(expr)` / `obj[dyn]()` / `"dynamic"` files | `analyze_candidates` receives `candidate_files` excluding target files; filters callsites in-loop by `target_set` |
| `cpp` | `tokenize_cpp` + `CppASTParser` + `CppCallSiteAnalyzer` + `CppCompilationDatabase` (`cpp.py`) | Instance `_all_file_trees`, `_all_classes`, `_project_macro_*` (reset per query!) | Classes, structs, namespaces, methods+params, free fns, type aliases (`using`) | `calls`, `covers_test`, `dispatches_indirect`, `exposes_package`, `connects_to` (`is_conditional` `#ifdef` tags) | No `unresolved_callsites`; emits `0.20` `UNKNOWN` `connects_to` on `dynamic` files & `is_dynamic` fn pointers | Fresh `CppSemanticAdapter()` created per query destroys `_all_file_trees`, forcing 165 full token/AST passes (`353s`) |
| `rust` | `tokenize_rust` + `RustASTParser.parse_file` (`rust.py`) | Stateless across calls | `structs`, `traits`, `impls`, `functions`, `uses`, `macro_defs` | `calls`, `covers_test`, `dispatches_indirect`, `exposes_package`, `connects_to` (`trait_impl`, `#[cfg]`) | `heuristic_candidates` + `connects_to` for macros & unlinked receivers | Stateless design makes Step 1 pre-indexing cleanly extractable in 1 pass; `trait_impl` currently uses `connects_to` |
| `go` | `tokenize_go` + `GoASTParser.parse_file` (`go.py`) | Stateless across calls | `package`, `structs`, `interfaces` (with embedded expansion), `methods`, `functions`, `type_aliases` | `calls`, `covers_test`, `dispatches_indirect`, `exposes_package`, `connects_to` (`MethodByName`, `interface_impl`) | `heuristic_candidates` + `connects_to` for `MethodByName`; drops unrelated receivers | `extract_package_exposures` does unbounded `rglob("*.go")`; embedded interface closure is already target-agnostic |
| `javascript` | `tokenize_js` + `JavaScriptASTParser.parse_file` (`javascript.py`) | Stateless (`resolve_js_module_path`) | ESM/CJS imports/exports, `classes`, `functions`, `prototype_methods`, constructor instantiations | `calls`, `covers_test`, `dispatches_indirect`, `exposes_package`, `connects_to` (conditional/dynamic) | `connects_to` for `import(var)`, `obj[expr]()`, parameter defaults | CJS + ESM constructor injection map (`class_injected_param_types`) is global across candidates and reusable 1-pass |
| `java` | `tokenize_java` + `JavaASTParser.parse_file` + `resolve_java_overload` (`java.py`) | Instance `_class_definitions`, `_interface_definitions`, `_target_package` | `package`, imports, `classes`, `interfaces`, `records`, `fields`, overloaded `methods`, `JavaCallSite` | `calls`, `covers_test`, `dispatches_indirect`, `implements`, `exposes_package`, `connects_to` (`Method.invoke`, overload gaps) | `heuristic_candidates` + `connects_to` for `Method.invoke` & ambiguous overloads | `extract_package_exposures` unbounded `rglob("*.java")`; `code.py` excludes `processed_target_files` from `analyze_candidates` |
| `csharp` | `tokenize_csharp` + `CSharpASTParser` + `CSharpCallSiteAnalyzer` (`csharp.py`) | Instance `_all_classes`, `_all_file_trees`, `_extension_methods`, `_di_registrations` | Namespaces, `classes`/`interfaces`/`records`/`structs`, DI registrations, extension methods | `calls`, `covers_test`, `dispatches_indirect`, `exposes_package`, `connects_to` (events `+=`, lambdas) | `heuristic_candidates` + `0.20` `UNKNOWN` on `"dynamic"` files; `?.` sets `conditional_execution` | `extract_package_exposures` parses all `*.cs`, yet `analyze_candidates` re-parses `candidate_files` even if cached; `file_extensions` lacks `@property` |
| `php` | `tokenize_php` + `PhpASTParser` + `PhpCallSiteAnalyzer` + `resolve_trait_composition` (`php.py`) | Instance `_parsed_files`, `_all_classes`, `_interfaces`, `_traits` | Namespaces, uses, classes, interfaces, traits (`insteadof`/`as`), promoted props, standalone fns | `calls`, `covers_test`, `dispatches_indirect`, `exposes_package`, `connects_to` (`trait_composition`, `dynamic`) | `is_dynamic` `$var->$m()` / `call_user_func`; `"dynamic"` filename heuristic | `analyze_candidates` ignores `_parsed_files`; `extract_package_exposures` unbounded `rglob("*.php")` |
| `kotlin` | `tokenize_kotlin` + `KotlinASTParser` + `KotlinCallSiteAnalyzer` (`kotlin.py`) | Instance `_all_classes`, `_all_file_trees`, `_extension_registry` | Packages, imports, `classes`/`interfaces`/`objects`/`companion`, extensions, top-level fns & props | `calls`, `covers_test`, `dispatches_indirect`, `exposes_package`, `connects_to` (`dynamic`) | `?.` sets `conditional_execution`; `0.20` `UNKNOWN` on `"dynamic"` files | `analyze_candidates` re-parses cached `_all_file_trees` files; `extract_package_exposures` unbounded `rglob("*.kt")`; `file_extensions` lacks `@property` |
| `dart` | `tokenize_dart` + `DartASTParser` + `DartCallSiteAnalyzer` (`dart.py`) | Instance `_all_classes`, `_all_file_trees`, `_package_name` | Libraries, `part`/`part of`, imports/exports, `classes`/mixins/extensions, constructors, fns | `calls`, `covers_test`, `dispatches_indirect`, `exposes_package`, `connects_to` (`dynamic`) | Deferred Flutter UI callbacks + `?.`/`?..` set `conditional_execution`; `"dynamic"` heuristic | `analyze_candidates` re-parses `_all_file_trees`; `extract_package_exposures` unbounded `rglob("*.dart")`; `file_extensions` lacks `@property` |

---

## Workstream B — Canonical Whole-Graph Architecture & SQLite Generation Integration

### Canonical Representation (`WHOLE_GRAPH_SCHEMA_VERSION = "12b4b.wg.v1"`)

1. **Identity & Generation Lifecycle Reuse:** Inherits Phase 12B.1–12B.4a generation-safe SQLite (`generations`, `active_generation`, `schema_info`, `config_metadata`, `file_records`), pinned read-only snapshots (`open_pinned_read_session`), and `SourceSnapshot` + `ConfigFingerprint` cryptographic freshness checks. **Completely removes `shadow_query_snapshots`** (no snapshot table exists).
2. **Declarations (`symbol_declarations`):** Stores canonical `symbol_uid` plus structural signatures (`method_sig` param/return types in TS, `params` + `is_virtual`/`is_const` in C++, `bases`/`is_protocol` in Python), enabling query-time overload resolution and structural interface compatibility checks without re-parsing files.
3. **Callsite Facts (`graph_callsites`):** Stores target-agnostic callsite evidence extracted once per file (`caller_file`, `caller_symbol`, `caller_container`, `callee_name`, `receiver_expr`, `receiver_bound_type`, `arg_count`, `arg_types_json`, `line_number`, `is_test`, `is_conditional`, `conditional_reason`, `is_dynamic`, `dynamic_kind`, `metadata_json`).
4. **Module Boundaries & Dependencies (`semantic_dependencies`, `graph_file_metadata`):** Persists `MODULE_IMPORT`, `BARREL_REEXPORT`, `TYPE_INHERITANCE`, plus lightweight prefilter tokens & import bindings per file so candidate-scope filtering runs purely against SQLite.
5. **Dynamic & Incomplete Boundaries (`graph_dynamic_boundaries`, `index_coverage`):** Persists per-file dynamic boundaries (e.g. `DYNAMIC_GETATTR_GAP`) with line numbers and marks `index_coverage` explicitly with `whole_graph_extraction = true`, `supports_unqueried_targets = true`, `precomputed_target_fanout_used = false`, `production_scans_per_target = 0`, and missing layer disclosures (`["services", "routes", "databases", "documentation"]`).
6. **Incremental Invalidation (`compute_reverse_invalidation_closure`):** Single-file edits compute `SourceDiffReport`, traverse `semantic_dependencies` reverse closure, carry forward untouched files from the previous active generation, and re-parse ONLY `dirty + transitively_invalidated` files once each.

---

## Workstreams C, D & E — Three-Language POC Parity & Scalability Results

Measured in fresh isolated subprocesses (`scripts/evaluate_phase12b4b_whole_graph.py`) against matched snapshots and fresh authoritative cold `UnifiedImpactEngine`:

### 1. Build & Incremental Scalability Comparison (Phase 12B.4b vs Phase 12B.4a)

| Language & Repo | Source Files | 12B.4a Prod Scans | 12B.4b WG Scans | 12B.4a Build (`ms`) | 12B.4b Build (`ms`) | Build Speedup | 12B.4a Inc (`ms`) | 12B.4b Inc (`ms`) & Rebuilt Scope | 12B.4b RSS (`MB`) | 12B.4b DB (`bytes`) |
|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|
| `python` (`pallets/click`) | `71` | `109` | `71` (`0` target) | `9,888.2` | **`721.7`** (`parse 509.7`, `persist 190.7`) | **`13.70x`** | N/A | **`333.5`** (`1/71` `aliases.py`) | `69.1` | `6,246,400` |
| `typescript` (`colinhacks/zod`) | `157` | `272` | `157` (`0` target) | `76,414.8` | **`782.4`** (`parse 483.5`, `persist 264.9`) | **`97.67x`** | `13,681.9` (`43` scans) | **`588.4`** (`9/157` `ZodError.ts`+deps) | `68.7` | `9,584,640` |
| `cpp` (`fmtlib/fmt`) | `67` | `165` | `67` (`0` target) | `353,279.5` | **`2,722.8`** (`parse 2,123.2`, `persist 534.0`) | **`129.75x`** | `30,379.3` (`15` scans) | **`776.7`** (`4/67` `args.h`+deps) | `111.8` | `13,950,976` |

### 2. Genuinely Unqueried-Target Parity & Break-Even Matrix

| Language | Unqueried Target | Cold Edges | WG Edges | Missing / Extra / Attr / Span Diffs | Answerability (`Cold` vs `WG`) | Cold (`ms`) | WG (`ms`) | Break-Even (`12B.4b` vs `12B.4a`) |
|---|---|---:|---:|---|---|---:|---:|---:|
| `python` | `examples/aliases/aliases.py::add_alias` | `1` | `1` | `0 / 0 / 0 / 0` (`PASS`) | `COMPLETE` vs `COMPLETE` | `22.5` | `76.7` | `N/A` (cold trivial) |
| `python` | `src/click/core.py::invoke` | `28*` | `REJECTED` (strict) | Fail-closed dynamic boundary | `PARTIAL_DYNAMIC_GAP` | `194.7` | `80.1` | Fails closed safely |
| `typescript` | `src/types.ts::parse` | `500` | `500` | `0 / 0 / 0 / 0` (`PASS`, `trunc=True`) | `COMPLETE` vs `COMPLETE` | `506.1` | `163.8` | **`3` queries** vs `289` |
| `typescript` | `src/types.ts::safeParse` | `146` | `146` | `0 / 0 / 0 / 0` (`PASS`) | `COMPLETE` vs `COMPLETE` | `362.8` | `136.1` | **`4` queries** |
| `typescript` | `deno/lib/ZodError.ts::errors` | `2` | `2` | `0 / 0 / 0 / 0` (`PASS`) | `COMPLETE` vs `COMPLETE` | `294.6` | `104.5` | **`5` queries** vs `530` |
| `typescript` | `src/helpers/parseUtil.ts::makeIssue` | `2` | `2` | `0 / 0 / 0 / 0` (`PASS`) | `COMPLETE` vs `COMPLETE` | `137.1` | `100.5` | **`22` queries** |
| `cpp` | `include/fmt/core.h::vformat` | `11` | `11` | `0 / 0 / 0 / 0` (`PASS`) | `COMPLETE` vs `COMPLETE` | `2,010.5` | `188.7` | **`2` queries** vs `169` |
| `cpp` | `include/fmt/core.h::print` | `18` | `18` | `0 / 0 / 0 / 0` (`PASS`) | `COMPLETE` vs `COMPLETE` | `2,083.8` | `171.0` | **`2` queries** |
| `cpp` | `include/fmt/args.h::clear` | `8` | `8` | `0 / 0 / 0 / 0` (`PASS`) | `COMPLETE` vs `COMPLETE` | `2,056.4` | `193.1` | **`2` queries** vs `189` |

*\*Note on Python `src/click/core.py::invoke`:* Both cold analysis and unstrict whole-graph analysis detect `DYNAMIC_GETATTR_GAP` (`1` unresolved callsite in `src/click/testing.py:27`, `PARTIAL_DYNAMIC_GAP`), and strict whole-graph queries reject cleanly (`REJECTED_INCOMPLETE_COVERAGE: DYNAMIC_DISPATCH_GAP_BOUNDARY:src/click/core.py`). Cold `CodeImpactProvider` also silently swallows an internal `AttributeError` on missing `EdgeRelationship.MAY_CALL` (`code.py:2344`) inside `except Exception: continue` after mutating `entities`/`heuristic_candidates`. Also, all 3 edited-repo incremental rebuilds passed `post_edit_parity_pass = true` (zero diffs post-edit).

---

## Fundamental Blockers, Trade-Offs & Phase 12B.4b/4c Roadmap

### Discovered Blockers & Trade-Offs
1. **Cold Python `CodeImpactProvider` `EdgeRelationship.MAY_CALL` Defect (`code.py:2344, 2353`):** `EdgeRelationship` does not define `MAY_CALL` and `BindingStrength` does not define `UNLINKED_NAME_MATCH`. In repositories with unlinked calls (such as `pallets/click` test files), cold analysis raises `AttributeError`, swallows it inside `except Exception: continue`, and skips remaining callsites in those files. Must be fixed in production `code.py` under a dedicated fix before full-parity Python `MAY_CALL` indexing.
2. **DB Footprint & Python-Side Incremental Row Copying (`persist_ms`):** Storing full whole-graph callsites (`4.2K`–`15.4K` rows) + `graph_file_metadata` increases DB footprint vs sparse partial builds (`6.2 MB` Python, `9.6 MB` TS, `14.0 MB` C++ vs `1.8 MB`/`8.2 MB`/`3.7 MB`). During incremental rebuilds (`588 ms` TS, `777 ms` C++), ~`70%`–`80%` of time is spent roundtripping untouched rows through Python instead of pure SQLite `INSERT INTO ... SELECT ... WHERE generation_id = ?`. Moving untouched carry-forward into pure SQL will reduce incremental updates under `100 ms`.
3. **Global C++ Preprocessor Macro Namespace Ordering:** C++ parses across headers (`FMT_BEGIN_NAMESPACE`) can inherit macro namespace mappings across files; a global macro map change requires conservative full rebuild (`requires_full_rebuild = True`).
4. **Remaining 8 Adapters (`extract_package_exposures` Unbounded `rglob` & Cached Re-Parsing):** Before rolling whole-graph extraction to all 11 languages, `extract_package_exposures` in Go, Java, C#, PHP, Kotlin, and Dart must be bound to discovered workspace file sets rather than separate unbounded `rglob` walks, and `file_extensions` `@property` decorators normalized in `csharp.py`, `kotlin.py`, `dart.py`.

### Complexity Estimate & Implementation Roadmap
- **Estimated Scope to Full 11-Language Whole-Graph Indexing (`Phase 12B.4b -> 12B.4c`):**
  1. **Step 1 (Low risk, ~1-2 days):** Fix `EdgeRelationship.MAY_CALL` / `BindingStrength.UNBOUND` in `code.py` + normalize `file_extensions` properties in `csharp.py`, `kotlin.py`, `dart.py`.
  2. **Step 2 (Medium risk, ~3-4 days):** Extend bounded single-pass extraction in `whole_graph.py` (using existing `*ASTParser` + `*CallSiteAnalyzer`) to Rust, Go, JavaScript, Java, C#, PHP, Kotlin, and Dart, plus SQL-side unchanged-row copy for `<100 ms` incremental rebuilds; migrate `SemanticIndexStore` schema to `12b5.v1` with `12b4.v1 -> 12b5.v1` quarantine/rebuild tests.
  3. **Step 3 (~2-3 days, Qualification Gate):** Pass 11-repo unqueried parity (`0` diffs on all clean targets, `100%` dynamic-gap detection), corruption/pin/recovery fault tests, and resource/latency SLOs (`<5s` build, `<50ms` unqueried query) **before** any opt-in canary indexed-read activation in `Phase 12B.4c`.

