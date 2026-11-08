# Pi Lite Phase 11 — Ground-Truth Benchmark Specification

**Milestone**: Phase 11A — Multi-Language Semantic Accuracy  
**Document**: Ground-Truth Benchmark Specification & Evaluation Schema  
**Target Languages**: Python, Rust, Go, JavaScript, TypeScript, Java, PHP, Dart/Flutter, Kotlin, C#/.NET, C++  
**Authoritative Core**: CBM / SQLite Graph, Bounded Cache, Git Working-Tree Freshness  
**Date**: 2026-11-08  

---

## 1. Overview & Evaluation Philosophy

Pi Lite Phase 11 expands deterministic dependency and impact analysis across 11 programming languages and frameworks. To ensure that accuracy is rigorously verified and to avoid superficial keyword matching, every language ecosystem is evaluated against an **independently annotated ground-truth benchmark**.

### 1.1 Core Principles
1. **Separation of Concerns**: Direct callers (`calls`), indirect dynamic/polymorphic dispatchers (`dispatches_indirect`), test coverage (`covers_test`), and package re-exports (`exposes_package`) represent distinct semantic relationships. They must never be aggregated into an ambiguous "dependency" list.
2. **Negative-Control Enforcement**: To prove that an adapter is truly semantic rather than a fuzzy text grep, every test suite must include negative controls—methods, functions, or variables with identical names living in unrelated namespaces, classes, or structures. An adapter that matches a negative control incurs an immediate precision failure.
3. **Honest Uncertainty & Candidate Segregation**: When static analysis cannot prove a call target (due to dynamic reflection, runtime dependency injection without manifest typing, untyped `any`/`dynamic` dispatch, or unexpanded macros), the relationship must **fail closed**:
   - It must NOT be emitted as a verified `STATIC_RESOLVED` direct call.
   - It MUST be isolated into `heuristic_candidates` with `HEURISTIC_TEXTUAL` or `UNKNOWN` resolution evidence.
4. **Decoupled Language Scorecards**: Each language is evaluated individually. High performance in Python must not mask regressions in Rust or Go.

---

## 2. Ground-Truth Record Schema

Each ground-truth manifest is a JSON file (`manifest_<language>.json`) conforming to the following formal schema:

```json
{
  "$schema": "http://json-schema.org/draft-07/schema#",
  "title": "PiLitePhase11LanguageGroundTruthManifest",
  "type": "object",
  "required": ["language", "version", "fixture_root", "scenarios", "records"],
  "properties": {
    "language": {
      "type": "string",
      "enum": [
        "python", "rust", "go", "javascript", "typescript",
        "java", "php", "dart", "kotlin", "csharp", "cpp"
      ]
    },
    "version": { "type": "string" },
    "fixture_root": { "type": "string" },
    "description": { "type": "string" },
    "metadata": {
      "type": "object",
      "properties": {
        "total_records": { "type": "integer" },
        "direct_invocations": { "type": "integer" },
        "indirect_dispatch": { "type": "integer" },
        "negative_controls": { "type": "integer" },
        "package_exposures": { "type": "integer" },
        "test_coverage": { "type": "integer" },
        "heuristic_candidates": { "type": "integer" }
      }
    },
    "scenarios": {
      "type": "array",
      "items": {
        "type": "object",
        "required": ["scenario_id", "target_file", "target_symbol"],
        "properties": {
          "scenario_id": { "type": "string" },
          "description": { "type": "string" },
          "target_file": { "type": "string" },
          "target_symbol": { "type": "string" },
          "target_container": { "type": ["string", "null"] }
        }
      }
    },
    "records": {
      "type": "array",
      "items": {
        "type": "object",
        "required": [
          "id",
          "scenario_id",
          "target_file",
          "target_symbol",
          "source_file",
          "category",
          "expected_relationship",
          "evidence_standard"
        ],
        "properties": {
          "id": { "type": "integer" },
          "scenario_id": { "type": "string" },
          "target_file": { "type": "string" },
          "target_symbol": { "type": "string" },
          "source_file": { "type": "string" },
          "source_symbol": { "type": ["string", "null"] },
          "category": {
            "type": "string",
            "enum": [
              "DEFINES_TARGET",
              "CALLS_DIRECT",
              "DISPATCHES_INDIRECT",
              "COVERS_TEST",
              "EXPOSES_PACKAGE",
              "NEGATIVE_CONTROL",
              "HEURISTIC_CANDIDATE"
            ]
          },
          "expected_relationship": {
            "type": "string",
            "enum": [
              "defines",
              "calls",
              "dispatches_indirect",
              "covers_test",
              "exposes_package",
              "connects_to",
              "none"
            ]
          },
          "evidence_standard": { "type": "string" },
          "evidence_location": { "type": "string" },
          "is_direct_invocation": { "type": "boolean" },
          "is_indirect_dispatch": { "type": "boolean" },
          "is_test_coverage": { "type": "boolean" },
          "is_package_exposure": { "type": "boolean" },
          "is_negative_control": { "type": "boolean" },
          "is_heuristic_candidate": { "type": "boolean" },
          "is_verified_broad_impact": { "type": "boolean" },
          "is_candidate_broad_impact": { "type": "boolean" }
        }
      }
    }
  }
}
```

---

## 3. Relationship Categories and Adjudication Criteria

Every ground-truth entry belongs to one of seven deterministic categories:

| Category | Description | Direct Caller? | Broad Impact? | Evaluator Expectation |
|---|---|:---:|:---:|---|
| `DEFINES_TARGET` | File where the target function, method, or class is defined. | No | No | Emitted as target definition, excluded from external caller denominators. |
| `CALLS_DIRECT` | Source file contains an unambiguous, statically resolved invocation of the target. | **Yes** | **Yes** | Emitted as verified direct caller (`STATIC_RESOLVED`, confidence $\ge 0.85$, relationship `calls`). |
| `DISPATCHES_INDIRECT` | Polymorphic call through an interface, trait, virtual method table, or DI container. | No | **Yes** | Emitted as indirect dispatch (`STATIC_RESOLVED` or `RUNTIME_TRACED`, confidence $\ge 0.70$, relationship `dispatches_indirect`). |
| `COVERS_TEST` | Unit, integration, or contract test asserting on target behavior (positive or negative invariants). | No* (*unless test invokes target directly) | **Yes** | Emitted under `impacted_tests` or relationship `covers_test`. If it executes a direct call, it counts in direct call metrics. |
| `EXPOSES_PACKAGE` | Re-exports target via barrel file (`index.ts`), `pub use`, or `__all__`. | No | **Yes** | Emitted under package surface or relationship `exposes_package`. |
| `NEGATIVE_CONTROL` | Syntactically similar or identical symbol on an unrelated class/struct. | **NO** | **NO** | **MUST NOT be returned** in callers or broad impact. Returning this is a False Positive. |
| `HEURISTIC_CANDIDATE` | Dynamic invocation (reflection, unexpanded macro, untyped dispatch). | No | Candidate Only | Must be isolated in `heuristic_candidates` with confidence $< 0.70$. Must NOT appear in verified callers. |

---

## 4. Benchmark Scoring and Metric Formulas

For each language $L$ and scenario $S$, the evaluation harness computes:

### 4.1 Direct Invocation Metrics
- **Ground Truth Direct Callers ($GT_{direct}$)**: Total records with `is_direct_invocation == true`.
- **True Positives Direct ($TP_{direct}$)**: Emitted callers classified as `calls` with `STATIC_RESOLVED` evidence matching ground truth.
- **False Positives Direct ($FP_{direct}$)**: Emitted callers claiming `calls` with `STATIC_RESOLVED` that do NOT resolve to target (including negative controls).
- **False Negatives Direct ($FN_{direct}$)**: Expected direct callers missed by the engine ($GT_{direct} - TP_{direct}$).
$$\text{Direct Invocation Recall} = \frac{TP_{direct}}{GT_{direct}}$$
$$\text{Direct Caller Precision} = \frac{TP_{direct}}{TP_{direct} + FP_{direct}}$$

### 4.2 Indirect Dispatch Metrics
- **Ground Truth Indirect ($GT_{indirect}$)**: Total records with `is_indirect_dispatch == true`.
- **True Positives Indirect ($TP_{indirect}$)**: Emitted relationships classified as `dispatches_indirect`.
$$\text{Indirect Dispatch Recall} = \frac{TP_{indirect}}{GT_{indirect}}$$

### 4.3 Broad Impact Coverage
- **Verified Broad Impact Recall ($R_{broad}$)**:
$$\text{Verified Broad Recall} = \frac{TP_{direct} + TP_{indirect} + TP_{package} + TP_{test}}{GT_{verified\_broad}}$$
- **Candidate-Inclusive Broad Coverage ($C_{inclusive}$)**:
$$C_{inclusive} = \frac{TP_{verified\_broad} + TP_{candidate\_broad}}{GT_{inclusive\_broad}}$$

### 4.4 Negative-Control Rejection Rate (Zero Hallucination Gate)
- **Ground Truth Negative Controls ($GT_{neg}$)**: Total records with `is_negative_control == true`.
- **True Negatives ($TN_{neg}$)**: Negative control records correctly excluded from all verified results.
- **False Positives ($FP_{neg}$)**: Negative control records incorrectly returned as callers or broad impact.
$$\text{Negative Control Rejection Rate} = \frac{TN_{neg}}{GT_{neg}} = 1.00 \quad (\text{Mandatory } 100\%)$$

### 4.5 Heuristic Segregation Rate
- **Ground Truth Ambiguous/Dynamic Cases ($GT_{heuristic}$)**:
$$\text{Segregation Rate} = \frac{\text{Emitted in heuristic candidates}}{\text{Total emitted dynamic/ambiguous cases}} = 1.00$$

---

## 5. Multi-Language Test Fixture Architecture

All fixtures reside in `tests/fixtures/phase11/<language>/`. Each fixture is a self-contained, valid project structure:

```
tests/fixtures/phase11/
├── python/
│   ├── pyproject.toml
│   └── src/ & tests/
├── rust/
│   ├── Cargo.toml
│   └── src/ & tests/
├── go/
│   ├── go.mod
│   └── pkg/ & tests/
├── javascript/
│   ├── package.json
│   └── src/ & test/
├── typescript/
│   ├── package.json, tsconfig.json
│   └── src/ & test/
├── java/
│   ├── pom.xml
│   └── src/main/ & src/test/
├── php/
│   ├── composer.json
│   └── src/ & tests/
├── dart_flutter/
│   ├── pubspec.yaml
│   └── lib/ & test/
├── kotlin/
│   ├── build.gradle.kts
│   └── src/main/ & src/test/
├── csharp/
│   ├── Project.csproj
│   └── Services/ & Tests/
└── cpp/
    ├── CMakeLists.txt
    └── include/, src/, tests/
```

Every fixture project provides:
1. **Target Module**: A canonical definition (e.g. `OrderService.executeOrder` or `execute_pipeline`).
2. **Direct Caller Module**: Statically imported and executed caller.
3. **Indirect Dispatcher Module**: An interface, trait, or virtual call implementing/dispatching target.
4. **Re-Export / Barrel Module**: Public API surface re-export.
5. **Negative Control Module**: Identically named method on an unrelated structure (e.g., `AuditLogger.executeOrder` or `UnrelatedPipeline.execute_pipeline`).
6. **Test File**: Unit test exercising target (direct call and invariant assertion).
7. **Dynamic / Ambiguous Module**: Dynamic call (e.g., reflection or untyped dynamic dispatch) demonstrating explicit uncertainty segregation.

