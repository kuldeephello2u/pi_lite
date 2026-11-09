# Pi Lite Phase 12A — Real-Repository Accuracy Qualification Plan

## 1. Executive Summary & Qualification Charter

With Phase 11 formally closed and all eleven language semantic adapters integrated into `main` at commit `bdff5f6`, Pi Lite transitions from **language-adapter implementation** to **real-world repository qualification** (Phase 12).

The charter of Phase 12A is empirical and qualification-first:
1. **Independent Evaluation**: Evaluate Pi Lite's semantic impact analysis engine against real, unfamiliar open-source software repositories that were not tailored to benchmark fixtures.
2. **Defect Discovery Over Artificial Perfection**: Permit and faithfully report genuine failures, parser limitations, and false negatives. A documented defect taxonomy on a realistic repository is far more valuable than fabricated 100% scores on artificial micro-fixtures.
3. **No Production Modifications During Measurement**: Freeze production semantic adapters during the qualification run. Record raw first-run outputs, exact True Positive (TP), False Positive (FP), and False Negative (FN) counts, resource consumption, and failure categories.
4. **Governed Remediation**: Propose focused, test-backed remediations only after baseline qualification data is audited and reviewed.

---

## 2. Wave 1 Repository Selection & Provenance

To establish a disciplined methodology before expanding across all eleven languages, Wave 1 evaluates four contrasting language ecosystems spanning dynamic scripting, strictly typed modern web, enterprise object-oriented JVM, and native systems programming:

| Language | Repository | Pinned Commit SHA | Version / Release | License | Architectural Archetype & Complexity |
|---|---|---|---|---|---|
| **Python** | [`pallets/click`](https://github.com/pallets/click) | `874ca2bc1c30d93a4ac6e36a15ed685eafe89097` | Click 8.1.7 | BSD-3-Clause | Composable CLI toolkit; decorator-driven command chaining, context stack, parameter callbacks, class hierarchies |
| **TypeScript** | [`colinhacks/zod`](https://github.com/colinhacks/zod) | `e7a9b9b3033991be6b4225f1be21da39c250bbb0` | Zod 3.22.4 | MIT | Schema validation engine; multi-line generic class headers, fluent builder chains, type unions, recursive schemas |
| **Java** | [`square/javapoet`](https://github.com/square/javapoet) | `714e05ca60179285746604452324262b126dcb2d` | JavaPoet 1.13.0 | Apache-2.0 | Java source generation library; static factory methods, fluent builders, recursive AST emitters, nested class hierarchies |
| **C++** | [`fmtlib/fmt`](https://github.com/fmtlib/fmt) | `e69e5f977d458f2650bb346dadf2ad30c5320281` | {fmt} 10.2.1 | MIT | High-performance formatting library; macro-wrapped namespaces (`FMT_BEGIN_NAMESPACE`), template specializations, trailing returns |

All repositories are cloned with `--depth 1` at their immutable release tags into `external_eval/` (gitignored), ensuring zero external network dependency during evaluation runs and byte-for-byte reproducibility.

---

## 3. Audit: Phase 11 Fixture Assumptions vs. Real-Repository Realities

An audit of the Phase 11 benchmark framework revealed several foundational differences between synthetic fixtures and real-world production codebases:

```
+-------------------------------------------------------------------------------+
| PHASE 11 SYNTHETIC FIXTURE ASSUMPTIONS vs. PHASE 12 REAL REPOSITORY REALITIES |
+-------------------------------------------------------------------------------+
| Dimension        | Phase 11 Benchmark Fixtures   | Real Production Repositories    |
+------------------+-------------------------------+---------------------------------+
| Project Scale    | 5 to 15 files per fixture     | Dozens to hundreds of files     |
| Class Headers    | Single-line `class Foo {`     | Multi-line generics, attributes |
| Namespaces       | Explicit `namespace foo {`    | Macro-wrapped `FMT_BEGIN_NS`    |
| Invocations      | Direct variable method calls  | Static factories, decorators    |
| Re-exports       | Direct `from .x import Y`     | Multi-file transitive facades   |
| Call Depth       | 1-hop direct callers          | Multi-hop architectural layers  |
| File Scan Budget | <20 files, 0% budget pressure | Thousands of candidate files    |
+------------------+-------------------------------+---------------------------------+
```

### Key Technical Findings from Initial Audit:
1. **TypeScript Multi-line Generic Declarations**: `ZodType` is declared across 5 lines:
   ```ts
   export abstract class ZodType<
     Output = any,
     Def extends ZodTypeDef = ZodTypeDef,
     Input = Output
   > { ... }
   ```
   The existing `typescript.py` single-line regex fails to capture this class header, failing to extract targets inside it.
2. **Java Static Factory Method Receiver Classification**:
   In `javapoet`, callers invoke `MethodSpec.methodBuilder("name")`. Because `MethodSpec` is a class name rather than an instantiated variable or constructor-injected field, the Java adapter classifies the relationship as `connects_to` (`confidence=0.40`) rather than `calls` (`confidence=1.0`).
3. **C++ Macro-Wrapped Namespace Boundaries**:
   In `fmt`, all core declarations are bounded by `FMT_BEGIN_NAMESPACE` and `FMT_END_NAMESPACE`. The existing `cpp.py` parser looks strictly for keyword `namespace`, causing symbols to default to `global`. When test suites invoke `fmt::vformat(...)`, the receiver `fmt` is rejected as an unmapped namespace.

---

## 4. Qualification Methodology & Ground Truth Standards

### 4.1 Ground Truth Construction Standards
Ground truth for real repositories is established through **dual-verification**:
1. **Independent AST Inspection**: Every record is traced to an exact line, file, and syntactic AST node verified via compiler/interpreter inspection (`py_compile` / Python AST, `tsc` / AST, `javac`, `clang++ -ast-dump=json`).
2. **Immutable Manifest Ledger**: Stored in `docs/architecture/phase12/manifests_real_repo/` with explicit scenario descriptions and verified relationships.
3. **Negative Controls**: Every scenario requires at least one strict negative control (a same-name symbol in an unrelated class or namespace) to prove the adapter does not rely on naive textual grepping.

### 4.2 Relationship Categories
- `DEFINES_TARGET`: The canonical declaration/definition of the target method/symbol.
- `CALLS_DIRECT`: Static, direct method invocation from a caller method or function (`confidence=1.0`).
- `DISPATCHES_INDIRECT`: Polymorphic interface dispatch, protocol conformance, or virtual override invocation (`confidence=0.85`).
- `TEST_COVERAGE`: Test suite method or test function directly asserting/calling the target symbol.
- `EXPOSES_PACKAGE`: Public facade, re-export, or public header exposure (`confidence=0.95`).
- `NEGATIVE_CONTROL`: Same-name symbol in an unrelated class/namespace that must be strictly rejected (`confidence=0.0`, 0 edges emitted).
- `HEURISTIC_CANDIDATE`: Dynamic or untyped invocation candidate segregated with low confidence (`confidence<=0.30`).

---

## 5. Metrics & Telemetry Accounting Standards

Phase 12A reports **exact counts** alongside derived percentages to prevent small-denominator distortion:

$$\text{Precision} = \frac{\text{TP}}{\text{TP} + \text{FP}} \quad (\text{Reported as N/A if } \text{TP} + \text{FP} = 0)$$

$$\text{Recall} = \frac{\text{TP}}{\text{TP} + \text{FN}}$$

$$\text{Negative Rejection Rate} = \frac{\text{TN}_{\text{rejected}}}{\text{TN}_{\text{total}}}$$

### Telemetry Performance Accounting
- **Cold Indexing Latency (ms)**: Wall-clock time for initial discovery, candidate parsing, and relationship extraction.
- **Warm Query Latency p50 / p95 (ms)**: Latency of subsequent queries against indexed cache across 10 iterations.
- **Peak RSS (MB)**: Maximum resident set size recorded via `resource.getrusage(resource.RUSAGE_SELF)`.
- **Scan Budget Utilization**: Number of files scanned vs. `max_scan_budget` threshold (2,500 files).

---

## 6. Defect Classification Taxonomy

Discrepancies discovered during real-repository qualification are categorized into four standardized defect classes:

```
                     DEFECT CLASSIFICATION TAXONOMY
                                   |
         +-----------------+-------+-------+-----------------+
         |                 |               |                 |
     Category A        Category B      Category C        Category D
   Parser Headers      Resolution     False Negatives    Scalability
    & Boundaries       Downgrades      & Call Gaps     & Budget Limits
```

1. **Category A (Parser Headers & Boundaries)**: The lexical or AST parser fails to extract valid class/function declarations due to syntax variations (multi-line generics, macros, decorators).
2. **Category B (Resolution Downgrades)**: The adapter discovers the callsite but misclassifies or downgrades confidence (e.g. static method call downgraded to `connects_to` 0.40 instead of direct `calls` 1.0).
3. **Category C (False Negatives & Extraction Gaps)**: Callsite is skipped due to complex receiver expression chaining (e.g. fluent builders `a.b().c().target()`).
4. **Category D (Scalability & Budget Limits)**: Candidate discovery exceeds `max_scan_budget` or memory ceiling on large repositories.

---

## 7. Governance Boundaries

1. **Production Code Freeze**: No modifications to `mcp_server/impact/` or existing language adapters are authorized during initial Phase 12A baseline evaluation.
2. **Ground Truth Immutability**: Ground truth records must never be altered to match erroneous engine output.
3. **Zero Git Mutation on `main`**: All work occurs on `feat/phase12a-real-repo-qualification`. No pushes, tags, or deployments.
4. **Phase 12 Roadmap Progression**:
   - **Phase 12A**: Real-Repository Accuracy Qualification (Authorized).
   - **Phase 12B**: Cross-Microservice Dependency Intelligence (Proposal only).
   - **Phase 12C**: Performance & Token-Efficiency Qualification (Proposal only).
   - **Phase 12D**: Agent-Facing Code X-Ray (Proposal only).
