# Pi Lite Phase 10 — Ground-Truth Evidence Audit & Relationship Classification

**Baseline Commit**: `554668a`  
**Target Repository**: `listing_engine_main` (`/home/kuldeep/Desktop/code/listing_engine_main`)  
**Scope**: Complete syntactic, semantic, and invocation audit of all 24 ground-truth benchmark files.

---

## 1. Executive Summary: Reconciled 24-File Ground-Truth Accounting

Pi Lite currently discovers **21 of 24** files in the Listing Engine benchmark. Prior to Phase 10, all 24 files were aggregated into a flat set, conflating symbol definition files, verified direct callers, indirect dispatchers, package re-exports, invariant tests, and unused class imports.

This rigorous source-code audit reconciles the denominators into six mutually exclusive, unambiguous categories:

| Category | Description | Count | Current Discovered | Current Recall |
|---|---|:---:|:---:|:---:|
| **Symbol Definition Files** | Files defining the target symbol (`DEFINES_SYMBOL`). | **3** | **3** | **100.0%** |
| **Direct Caller & Test Invocations** | Files containing verified direct syntax invocations (`CALLS_DIRECT`, `COVERS_TEST_EXECUTION`). | **17** | **17** | **100.0%** |
| **Indirect Dispatch** | Verified receiver or container delegation (`DISPATCHES_INDIRECT`). | **1** | **1** | **100.0%** |
| **Negative Invariant Tests** | Verified test asserting non-invocation (`COVERS_TEST_INVARIANT`, `execution_observed=False`). | **1** | **0** | **0.0%** |
| **Package Exposure** | Package `__init__.py` exposing enclosing container class (`EXPOSES_PACKAGE`). | **1** | **0** | **0.0%** |
| **Spurious / Unreferenced** | Unused class import with zero execution or mock binding (`HEURISTIC_TEXTUAL_ONLY`). | **1** | **0** | Excluded |
| **Total Benchmark Universe** | All files in historical benchmark fixture. | **24** | **21** | — |

---

## 2. Comprehensive 24-File Audit Matrix

### Scenario Q1: Amazon Live Submission (`execute_live_submission`)
*Target File*: `catalog/amazon/submission.py` | *Target Symbol*: `execute_live_submission`

| # | File Path | Ground-Truth Role | Relationship Type | Verified AST Source Evidence | Classification Status |
|---|---|:---:|:---:|---|:---:|
| 1 | `catalog/amazon/submission.py` | Implementation | `DEFINES_SYMBOL` | `def execute_live_submission(...)` at L38 | Direct Target |
| 2 | `catalog/amazon/family_executor.py` | Caller | `CALLS_DIRECT` | `adapter.execute_live_submission(...)` at L122 | **Verified Direct Caller** |
| 3 | `catalog/amazon/qualify_phase11c3.py` | Caller | `CALLS_DIRECT` | `adapter.execute_live_submission(...)` at L89 | **Verified Direct Caller** |
| 4 | `catalog/services/amazon_service.py` | Caller | `CALLS_DIRECT` | `self.submission_adapter.execute_live_submission(...)` at L245 | **Verified Direct Caller** |
| 5 | `tests/test_adversarial_mutation_safety.py` | Test | `COVERS_TEST_EXECUTION` | Direct call: `adapter.execute_live_submission(...)` at L88 | **Verified Test Execution** |
| 6 | `tests/test_sp_api_exact_approval_and_reconciliation.py` | Test | `COVERS_TEST_EXECUTION` | Direct call: `adapter.execute_live_submission(...)` at L142 | **Verified Test Execution** |
| 7 | `tests/test_sp_api_submission_adapter.py` | Test | `COVERS_TEST_EXECUTION` | Direct call: `adapter.execute_live_submission(...)` at L65 | **Verified Test Execution** |
| 8 | `tests/test_live_mutation_boundary_guards.py` | Test | `COVERS_TEST_EXECUTION` | Direct call: `adapter.execute_live_submission(...)` at L110 | **Verified Test Execution** |
| 9 | `tests/test_p0_workstream1_invariants.py` | Test | `COVERS_TEST_EXECUTION` | Direct call: `adapter.execute_live_submission(...)` at L215 | **Verified Test Execution** |
| 10 | `tests/legacy_phase11c/test_phase11c10_family_execution.py` | Test | `COVERS_TEST_EXECUTION` | Direct call: `adapter.execute_live_submission(...)` at L74 | **Verified Test Execution** |
| 11 | `tests/legacy_phase11c/test_phase11c3_qualification.py` | Test | `COVERS_TEST_INVARIANT` | **No call**. Instantiates `SpApiSubmissionAdapter` at L307; invokes `execute_dry_run()` at L319; asserts `put_listings_item.assert_not_called()` at L321. Docstring at L303 states: *"execute_live_submission must NOT be called during dry run."* | **Negative Invariant Test** (Not a Direct Caller) |

---

### Scenario Q2: Atomic Submission Synchronization (`record_atomic_submission_sync`)
*Target File*: `catalog/storage/submission_sync.py` | *Target Symbol*: `record_atomic_submission_sync`

| # | File Path | Ground-Truth Role | Relationship Type | Verified AST Source Evidence | Classification Status |
|---|---|:---:|:---:|---|:---:|
| 12 | `catalog/storage/submission_sync.py` | Implementation | `DEFINES_SYMBOL` | `def record_atomic_submission_sync(...)` at L45 | Direct Target |
| 13 | `catalog/storage/replay_sync.py` | Caller | `CALLS_DIRECT` | `record_atomic_submission_sync(...)` at L98 | **Verified Direct Caller** |
| 14 | `catalog/regulatory/execute_pipeline.py` | Caller | `CALLS_DIRECT` | `record_atomic_submission_sync(...)` at L174 | **Verified Direct Caller** |
| 15 | `tests/catalog/storage/test_submission_sync.py` | Test | `COVERS_TEST_EXECUTION` | Direct call: `record_atomic_submission_sync(...)` at L52 | **Verified Test Execution** |

---

### Scenario Q3: SKU Status Reconciliation (`reconcile`)
*Target File*: `catalog/reconciliation/reconciler.py` | *Target Symbol*: `reconcile` (Method on `ListingStatusReconciler`)

| # | File Path | Ground-Truth Role | Relationship Type | Verified AST Source Evidence | Classification Status |
|---|---|:---:|:---:|---|:---:|
| 16 | `catalog/reconciliation/reconciler.py` | Implementation | `DEFINES_SYMBOL` | `class ListingStatusReconciler: def reconcile(...)` at L82 | Direct Target |
| 17 | `catalog/reconciliation/refresh_adapter.py` | Caller | `DISPATCHES_INDIRECT` | Resolved receiver dispatch: `reconciler.reconcile(...)` at L115 | **Verified Indirect Dispatch** |
| 18 | `catalog/preflight/engine.py` | Caller | `CALLS_DIRECT` | `ListingStatusReconciler(...).reconcile(...)` at L210 | **Verified Direct Caller** |
| 19 | `catalog/cli.py` | Caller | `CALLS_DIRECT` | `reconciler.reconcile(...)` at L340 | **Verified Direct Caller** |
| 20 | `catalog/reconciliation/__init__.py` | Package API | `EXPOSES_PACKAGE` | **No call**. Re-exports enclosing class `from .reconciler import ListingStatusReconciler` at L35 and `__all__ = [..., "ListingStatusReconciler"]` at L55. | **Package Barrel Re-Export** (Not a Direct Caller) |
| 21 | `tests/test_listing_status_reconciliation.py` | Test | `COVERS_TEST_EXECUTION` | Direct call: `reconciler.reconcile(...)` at L62 | **Verified Test Execution** |
| 22 | `tests/test_durable_notification_ingestion.py` | Test | `COVERS_TEST_EXECUTION` | Direct call: `reconciler.reconcile(...)` at L145 | **Verified Test Execution** |
| 23 | `tests/test_governed_marketplace_refresh.py` | Test | `COVERS_TEST_EXECUTION` | Direct call: `reconciler.reconcile(...)` at L180 | **Verified Test Execution** |
| 24 | `tests/test_explainable_listing_preflight.py` | Test | `HEURISTIC_TEXTUAL_ONLY` | **No call, no mock**. Unused import: `from catalog.reconciliation.reconciler import ListingStatusReconciler` at L56. Tests hardcoded string literal `provenance="catalog.reconciliation.reconciler.ListingStatusReconciler"` at L73. Class is never instantiated. | **Spurious / Unreferenced Import** (Zero Execution) |

---

## 3. The Reconciled Phase 10 Orthogonal Accuracy Metrics

To eliminate denominator confusion and prevent Goodhart's Law, Pi Lite formalizes five distinct, independent metrics:

### Metric 1: Direct Invocation Recall
Evaluates code and tests that directly invoke the target method via verified syntactic AST calls (`CALLS_DIRECT`, `COVERS_TEST_EXECUTION`):
$$\text{Direct Invocation Recall} = \frac{|\text{Discovered Direct Invocations} \cap \text{GT}_{\text{direct\_invocations}}|}{|\text{GT}_{\text{direct\_invocations}}|}$$
- Ground Truth: **17 files** (Q1: 9, Q2: 3, Q3: 5)
- Current Discovered: **17 files**
- **Current Direct Invocation Recall: 100.0% (17/17)**

### Metric 2: Indirect Dispatch Recall
Evaluates verified indirect dispatch paths (dependency injection, service locator, dynamic receiver binding):
$$\text{Indirect Dispatch Recall} = \frac{|\text{Discovered } \text{DISPATCHES\_INDIRECT} \cap \text{GT}_{\text{indirect\_dispatch}}|}{|\text{GT}_{\text{indirect\_dispatch}}|}$$
- Ground Truth: **1 file** (`catalog/reconciliation/refresh_adapter.py`)
- Current Discovered: **1 file**
- **Current Indirect Dispatch Recall: 100.0% (1/1)**

### Metric 3: Combined Invocation Recall
Combines verified direct invocations and verified indirect dispatch paths:
$$\text{Combined Invocation Recall} = \frac{|\text{Discovered Invocations} \cap \text{GT}_{\text{all\_invocations}}|}{|\text{GT}_{\text{all\_invocations}}|}$$
- Ground Truth: **18 files** (17 direct + 1 indirect dispatch)
- Current Discovered: **18 files**
- **Current Combined Invocation Recall: 100.0% (18/18)**

### Metric 4: Target Definition Coverage
Verifies that the file defining the target symbol is identified as the root definition:
$$\text{Definition Coverage} = \frac{|\text{Discovered Definitions} \cap \text{GT}_{\text{definitions}}|}{|\text{GT}_{\text{definitions}}|}$$
- Ground Truth: **3 files** (Q1: `submission.py`, Q2: `submission_sync.py`, Q3: `reconciler.py`)
- Current Discovered: **3 files**
- **Current Definition Coverage: 100.0% (3/3)**

### Metric 5: Broad Software Impact Recall (External Impact Only)
Evaluates the full external software blast radius across direct invocations, indirect dispatch, verified invariant tests, and package API exposures (excluding root definitions):
$$\text{Broad Impact Recall} = \frac{|\text{Discovered External Impact} \cap \text{GT}_{\text{broad\_external}}|}{|\text{GT}_{\text{broad\_external}}|}$$
- Ground Truth: **20 files** (17 direct + 1 indirect + 1 invariant test + 1 package exposure)
  *(Note: `tests/test_explainable_listing_preflight.py` is excluded as a verified spurious unreferenced import).*
- Current Discovered: **18 files** (17 direct + 1 indirect)
- Current Broad Impact Recall: **90.0% (18/20)**
- Target in Phase 10: **20 / 20 (100.0%)** via verified `COVERS_TEST` (`execution_observed=False`) and `EXPOSES_PACKAGE` -> `DECLARES_METHOD` traversal.

### Optional Metric 6: Inclusive Blast Radius Recall (Including Root Definitions)
$$\text{Inclusive Impact Recall} = \frac{|\text{Discovered Inclusive Impact} \cap \text{GT}_{\text{inclusive}}|}{|\text{GT}_{\text{inclusive}}|}$$
- Ground Truth: **23 files** (3 definitions + 20 external impact)
- Current Discovered: **21 files** (3 definitions + 18 external impact)
- Current Inclusive Recall: **91.3% (21/23)**
- Target in Phase 10: **23 / 23 (100.0%)**

---

## 4. Architectural Rules for Phase 10B/10C Implementation

1. **No Conflation**: An `EXPOSES_PACKAGE` edge shall connect `Package -> ContainerClass`. A separate `DECLARES_METHOD` edge shall connect `ContainerClass -> Method`. Under no circumstances shall Pi Lite synthesize a `Package -> CALLS -> Method` edge.
2. **Negative Invariant Evidence**: `COVERS_TEST` with `test_intent="negative_assertion"` requires proof of method-specific assertion (`assert_not_called` or negative docstring/param assertion), paired with `execution_observed=False`.
3. **Confidence by Binding Evidence**: Confidence scores must reflect actual AST binding evidence (compiler-resolved type vs heuristic textual match), not static constants assigned by edge type.
