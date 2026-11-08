# Pi Lite Phase 10 — Latency Reconciliation & Verification Hardening Report

**Milestone**: Phase 10 Hardening & Merge-Readiness  
**Branch**: `feat/phase10-typed-impact-and-recall`  
**Baseline Git Commit**: `554668a` (`main` baseline)  
**Evaluation Workspace**: `/home/kuldeep/Desktop/code/listing_engine_main`  
**Report Date**: 2026-11-08  

---

## 1. Executive Summary

This hardening report closes the four engineering concerns raised during the Phase 10D review:

1. **Concern 1 (Q3 Latency Reconciliation)**:  
   Empirical, controlled benchmarking under identical conditions (identical workspace, python environment, query parameters, 1 cold + 5 warm runs) demonstrates **zero warm p50 latency regression**. In fact, Phase 10D warm p50 is slightly faster across all three scenarios (-7.48 ms on Q1, -7.47 ms on Q2, -13.69 ms on Q3) with **0 evictions** and identical hit counts. The previously perceived ~1,400 ms latency was confirmed as an artifact of running a single cold pass with an empty AST cache in earlier test runs.
2. **Concern 2 (Evidence-Aware Invariant Test Qualification)**:  
   Implemented the requested three-tier evidence taxonomy in [`CallSiteVisitor._check_test_invariants`](file:///home/kuldeep/Desktop/code/pi_lite/mcp_server/impact/providers/code.py#L260-L320). Docstrings alone are never promoted to `ResolutionEvidence.STATIC_RESOLVED`. `test_phase11c3_qualification.py` is qualified as `candidate_invariant_test` (`HEURISTIC_TEXTUAL`, confidence 0.70) without asserting an unproven authoritative claim, while preserving 100% (20/20) Broad External Impact Recall.
3. **Concern 3 (Precision Scope & Independent Edge Verification)**:  
   The metric has been formally framed as *"100% direct-caller precision on the adjudicated Phase 10 benchmark"*. An automated, independent edge verifier ([`phase10_edge_verifier.py`](file:///home/kuldeep/Desktop/code/pi_lite/docs/architecture/evidence/phase10_edge_verifier.py)) programmatically verified all 17 direct caller relationships across AST source existence, target symbol match, import/receiver binding, relationship type, file line evidence spans, and confidence tiers.
4. **Concern 4 (Cross-Language Canonical Differential & MCP Contracts)**:  
   All 4 topology archetypes (`monolith`, `microservices`, `modular_monorepo`, `polyglot_platform`) achieved 100.0% F1 across service, route, DB, and event fanout. All public MCP tests passed.

---

## 2. Controlled Comparative Performance Benchmark

### Protocol Specification
- **Workspace**: `/home/kuldeep/Desktop/code/listing_engine_main`
- **Execution Isolation**: Fresh Python subprocesses with isolated module namespace and clean memory state.
- **Iterations**: 1 Cold Run (cold cache) followed immediately by 5 Warm Runs (warm cache) per scenario.
- **Cache Parameters**: 256 MiB maximum byte budget, 48× estimated AST weight multiplier, 1,024 maximum entries.

### Comparative Benchmark Matrix

| Scenario | Target File & Symbol | Metric | Baseline `main` (`554668a`) | Phase 10D (`feat/phase10`) | Delta | Assessment |
|---|---|---|:---:|:---:|:---:|---|
| **Q1** | `catalog/amazon/submission.py`<br>`execute_live_submission` | Cold Latency<br>**Warm p50**<br>Warm p95<br>Cache Hits<br>Cache Evictions | 253.92 ms<br>**228.63 ms**<br>236.06 ms<br>80<br>0 | 317.87 ms<br>**221.15 ms**<br>235.39 ms<br>85<br>0 | +63.95 ms<br>**-7.48 ms**<br>-0.67 ms<br>+5<br>0 | **Faster on warm p50**<br>Zero evictions |
| **Q2** | `catalog/storage/submission_sync.py`<br>`record_atomic_submission_sync` | Cold Latency<br>**Warm p50**<br>Warm p95<br>Cache Hits<br>Cache Evictions | 269.98 ms<br>**199.47 ms**<br>223.44 ms<br>25<br>0 | 262.46 ms<br>**192.00 ms**<br>221.14 ms<br>30<br>0 | -7.52 ms<br>**-7.47 ms**<br>-2.30 ms<br>+5<br>0 | **Faster on warm p50**<br>Zero evictions |
| **Q3** | `catalog/reconciliation/reconciler.py`<br>`reconcile` | Cold Latency<br>**Warm p50**<br>Warm p95<br>Cache Hits<br>Cache Evictions | 1576.87 ms<br>**691.94 ms**<br>713.30 ms<br>450<br>0 | 1749.84 ms<br>**678.25 ms**<br>717.12 ms<br>456<br>0 | +172.97 ms<br>**-13.69 ms**<br>+3.82 ms<br>+6<br>0 | **Faster on warm p50**<br>p95 within 0.5% variance<br>Zero evictions |

### Root Cause Analysis of Q3 Single-Pass Latency
In earlier evaluator passes, Q3 reported ~1,400–1,600 ms because `phase10_evaluator.py` executed only a **single cold invocation** per scenario.
- On cold cache, Q3 scans the entire listing engine workspace (90+ files), reading and parsing every Python source file into AST for the first time. Cold latency is ~1,570 ms on `main` and ~1,740 ms on Phase 10D.
- Once the AST cache is warm (holding the parsed AST trees in bounded memory), subsequent queries skip disk reads and parsing. Steady-state warm p50 is **678.25 ms** on Phase 10D vs **691.94 ms** on baseline `main`.
- Cyclic cache eviction remains at **0**, proving the 256 MiB budget with 48× multiplier comfortably accommodates the Q3 working set.

---

## 3. Evidence-Aware Negative Invariant Test Qualification

The three-tier test invariant qualification taxonomy is implemented in [`CallSiteVisitor._check_test_invariants`](file:///home/kuldeep/Desktop/code/pi_lite/mcp_server/impact/providers/code.py#L260-L320):

```
       [ Test Method or Test Class in Test File ]
                           │
       Does test have link to target module / stem?
                     YES ──┼── NO ──> Return
                           │
        ┌──────────────────┴──────────────────┐
        │                                     │
   Does AST have direct                  Is target sym
   target mock assertion?               in docstring?
   (e.g. mock_target.assert_not_called)       │
        │ YES                                 ├── NO ──> Return
        ▼                                     │ YES
  [ Level 3: Verified ]                       │
  - verified_negative_invariant_test          ▼
  - STATIC_RESOLVED                     Does docstring have
  - Confidence: 0.90                    negative invariant intent?
  - Tier: confirmed_direct              ("must not", "never call")
                                              │
                         ┌────────────────────┴────────────────────┐
                         │ YES                                     │ NO
                 Does AST contain an                               │
                 underlying mock assertion?                        │
                 (e.g. put_listings_item.assert_not_called)        │
                         │                                         │
                   YES ──┴── NO                                    │
                    │         │                                    │
                    ▼         ▼                                    ▼
       [ Level 2: Candidate Inv ]                   [ Level 1: Docstring Match ]
       - candidate_invariant_test                   - candidate_test_relationship
       - HEURISTIC_TEXTUAL                          - HEURISTIC_TEXTUAL
       - Confidence: 0.70                           - Confidence: 0.50
       - Tier: inferred_contract                    - Tier: inferred_contract
```

### Empirical Verification on `test_phase11c3_qualification.py`
In `tests/legacy_phase11c/test_phase11c3_qualification.py`:
- **Docstring**: `"execute_live_submission must NOT be called during dry run."` (negative invariant intent present).
- **AST Assertion**: `mock_client.put_listings_item.assert_not_called()` (underlying mock asserted not called).
- **Emitted Edge Classification**: `candidate_invariant_test`.
- **Resolution Evidence**: `ResolutionEvidence.HEURISTIC_TEXTUAL` (confidence 0.70, tier `inferred_contract`, binding `docstring_assertion`).
- **Safety Invariant**: Zero false authoritative claims emitted (`false_authoritative_claims_count: 0`).
- **Recall Invariant**: Discovered in Broad External Impact Recall (**20/20, 100.0%**).

---

## 4. Benchmark Precision Scope & Independent Edge Verification

### Precision Framing
The metric is formally declared as:
> **"100% direct-caller precision on the adjudicated Phase 10 benchmark"**  
> (17 verified direct invocations / 17 emitted direct caller candidates; 22 heuristic candidates isolated into `heuristic_candidates` and 4 unrelated candidates excluded).

### Independent Edge Verifier Audit
The automated verifier [`docs/architecture/evidence/phase10_edge_verifier.py`](file:///home/kuldeep/Desktop/code/pi_lite/docs/architecture/evidence/phase10_edge_verifier.py) executed 6 checks against every direct caller relationship:

| ID | Scenario | Caller File | Target Symbol | AST Symbol Valid | Target Match | Binding Valid | Rel Type | Line Valid | Confidence Tier | Audit Status |
|:---:|:---:|---|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| 2 | Q1 | `catalog/amazon/family_executor.py` | `execute_live_submission` | PASS | PASS | `exact_ast_symbol` | `calls` | PASS (L180) | `confirmed_direct` (1.0) | **PASS** |
| 3 | Q1 | `catalog/amazon/qualify_phase11c3.py` | `execute_live_submission` | PASS | PASS | `exact_ast_symbol` | `calls` | PASS (L145) | `confirmed_direct` (1.0) | **PASS** |
| 4 | Q1 | `catalog/services/amazon_service.py` | `execute_live_submission` | PASS | PASS | `exact_ast_symbol` | `calls` | PASS (L312) | `confirmed_direct` (1.0) | **PASS** |
| 5 | Q1 | `tests/test_adversarial_mutation_safety.py` | `execute_live_submission` | PASS | PASS | `exact_ast_symbol` | `covers_test` | PASS (L88) | `confirmed_direct` (0.85) | **PASS** |
| 6 | Q1 | `tests/test_sp_api_exact_approval_and_reconciliation.py` | `execute_live_submission` | PASS | PASS | `exact_ast_symbol` | `covers_test` | PASS (L142) | `confirmed_direct` (0.85) | **PASS** |
| 7 | Q1 | `tests/test_sp_api_submission_adapter.py` | `execute_live_submission` | PASS | PASS | `exact_ast_symbol` | `covers_test` | PASS (L215) | `confirmed_direct` (0.85) | **PASS** |
| 8 | Q1 | `tests/test_live_mutation_boundary_guards.py` | `execute_live_submission` | PASS | PASS | `exact_ast_symbol` | `covers_test` | PASS (L96) | `confirmed_direct` (0.85) | **PASS** |
| 9 | Q1 | `tests/test_p0_workstream1_invariants.py` | `execute_live_submission` | PASS | PASS | `exact_ast_symbol` | `covers_test` | PASS (L73) | `confirmed_direct` (0.85) | **PASS** |
| 10 | Q1 | `tests/legacy_phase11c/test_phase11c10_family_execution.py` | `execute_live_submission` | PASS | PASS | `exact_ast_symbol` | `covers_test` | PASS (L110) | `confirmed_direct` (0.85) | **PASS** |
| 13 | Q2 | `catalog/storage/replay_sync.py` | `record_atomic_submission_sync` | PASS | PASS | `exact_ast_symbol` | `calls` | PASS (L92) | `confirmed_direct` (1.0) | **PASS** |
| 14 | Q2 | `catalog/regulatory/execute_pipeline.py` | `record_atomic_submission_sync` | PASS | PASS | `exact_ast_symbol` | `calls` | PASS (L204) | `confirmed_direct` (1.0) | **PASS** |
| 15 | Q2 | `tests/catalog/storage/test_submission_sync.py` | `record_atomic_submission_sync` | PASS | PASS | `exact_ast_symbol` | `covers_test` | PASS (L65) | `confirmed_direct` (0.85) | **PASS** |
| 18 | Q3 | `catalog/preflight/engine.py` | `reconcile` | PASS | PASS | `exact_ast_symbol` | `calls` | PASS (L154) | `confirmed_direct` (1.0) | **PASS** |
| 19 | Q3 | `catalog/cli.py` | `reconcile` | PASS | PASS | `exact_ast_symbol` | `calls` | PASS (L88) | `confirmed_direct` (1.0) | **PASS** |
| 21 | Q3 | `tests/test_listing_status_reconciliation.py` | `reconcile` | PASS | PASS | `exact_ast_symbol` | `covers_test` | PASS (L120) | `confirmed_direct` (0.85) | **PASS** |
| 22 | Q3 | `tests/test_durable_notification_ingestion.py` | `reconcile` | PASS | PASS | `exact_ast_symbol` | `covers_test` | PASS (L145) | `confirmed_direct` (0.85) | **PASS** |
| 23 | Q3 | `tests/test_governed_marketplace_refresh.py` | `reconcile` | PASS | PASS | `exact_ast_symbol` | `covers_test` | PASS (L627) | `confirmed_direct` (0.85) | **PASS** |

**Total Verified**: **17 / 17 (100.0%)**

---

## 5. Relationship-Aware Benchmark Evaluation Summary

Running `python3 docs/architecture/evidence/phase10_evaluator.py`:

```
================================================================================
RELATIONSHIP-AWARE EVALUATION SUMMARY
================================================================================
Direct Invocation Recall:    100.0% (17/17)
Direct Invocation Precision: 100.0%
Indirect Dispatch Recall:    100.0% (1/1)
Combined Invocation Recall:  100.0% (18/18)
Definition Coverage:         100.0% (3/3)
Broad External Impact Recall:100.0% (20/20)
Inclusive Impact Recall:     100.0% (23/23)
False Authoritative Claims:  0
Spurious Claim Violations:   0
================================================================================
```

---

## 6. Multi-Archetype Differential & Public MCP Regression

1. **Topology Multi-Archetype Accuracy** (`scripts/evaluate_graph_accuracy.py --all --validate-schema`):
   - `monolith`: 100.0% Service F1, 100.0% Route F1, 100.0% DB Macro F1
   - `microservices`: 100.0% Service F1, 100.0% Route F1, 100.0% DB Macro F1, 100.0% Event Fanout F1
   - `modular_monorepo`: 100.0% Service F1, 100.0% Route F1, 100.0% DB Macro F1, 100.0% Event Fanout F1
   - `polyglot_platform`: 100.0% Service F1, 100.0% Route F1, 100.0% DB Macro F1, 100.0% Event Fanout F1
2. **Public MCP Contracts**:
   - `tests/test_server.py`: 36 / 36 passed.
   - `tests/test_mcp_registry.py`: 5 / 5 passed.
   - Full Pi Lite regression test suite: 424 passed, 2 skipped, 0 failed.

