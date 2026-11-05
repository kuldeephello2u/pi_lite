# 06. Impact-Directed Test Automation

Running an entire monolithic regression test suite after every minor line edit slows down agent iteration cycles. Pi Lite provides **impact-directed test selection** to identify the focused subset of tests affected by a code modification.

---

## 1. The Core Testing Protocol

```mermaid
flowchart LR
    A["Target File Edit"] --> B["analyze_impact(file)"]
    B --> C["resolve_impact_directed_tests"]
    C --> D{"Confidence Tier?"}
    D -- HIGH --> E["Run Direct Tests + Integration Gate (1-3s)"]
    D -- MEDIUM --> F["Run Dependency Tests + Module Suite (5-10s)"]
    D -- LOW --> G["Run Broader Directory Test Suite (30-60s)"]
    E --> H["Iterate Quickly"]
    F --> H
    G --> H
    H --> I["Pre-Commit: Full Regression Suite (Mandatory)"]
```

> [!IMPORTANT]
> **Graph-Derived Test Selection is Evidence-Based Assistance, Not a Mathematical Guarantee.**
> While AST call graphs accurately trace static function and method invocations, they cannot predict dynamic runtime reflections, monkey-patching, or multi-service API contracts. Therefore:
> 1. Use impact-directed testing for **rapid inner-loop iterations**.
> 2. Always run the **full regression suite** (`pytest tests/`) as the final pre-commit / release gate.

---

## 2. The Three Confidence Tiers

Pi Lite categorizes test selection into three explicit confidence levels (`SelectionConfidence`):

| Confidence Level | Criteria | Selected Test Scope | Typical Execution Time |
|---|---|---|:---:|
| **`HIGH`** | Directly associated unit test file exists (e.g. `tests/test_auth.py` for `auth.py`), AND downstream caller tests are identified in the graph. | Direct test file(s) + graph-impacted caller tests + critical domain integration suites. | 1–3 seconds |
| **`MEDIUM`** | No 1:1 direct test file exists, but graph impact analysis identified upstream callers with existing tests. | Dependency-derived caller test files + the enclosing module test suite. | 4–10 seconds |
| **`LOW`** | No direct or graph-derived test files could be located (unindexed, isolated, or new file). | Falls back to the nearest directory test suite or the broader `tests/` suite. | Variable |

---

## 3. Test File Resolution Conventions

Pi Lite's test selector (`test_selector.py`) maps source files to test files using canonical repository conventions:

1. **Direct Name Mapping**:
   `app/auth/service.py` $\rightarrow$ checks for:
   * `tests/test_service.py`
   * `tests/auth/test_service.py`
   * `tests/test_auth_service.py`
   * Any file in `tests/` matching `test_*service*.py`.
2. **Graph Impact Mapping**:
   Inspects `impacted_nodes` returned by `analyze_impact`.
   * Any node whose file path contains `test_*.py` is added as an impacted test.
   * For non-test caller nodes (e.g. `app/controllers/user_controller.py`), searches for that caller's direct test (`tests/test_user_controller.py`).
3. **Domain Integration Pairing**:
   The engine checks if the modified file path matches configured domain heuristics (e.g. keywords like `security`, `auth`, `regulatory`, `pipeline`). If matched, it pairs specific project integration test suites. Note: This relies on configured domain heuristics, not a universal integration-test discovery engine.

---

## 4. Programmatic Test Selection Example

Coding agents can resolve the test plan programmatically using `resolve_impact_directed_tests`:

```python
from mcp_server.test_selector import resolve_impact_directed_tests

# 1. Obtain impact data from analyze_impact
impact_data = {
    "symbols_analyzed": ["verify_token", "revoke_token"],
    "impacted_nodes": [
        {"file_path": "app/middleware/auth_gate.py", "relation": "CALLS"},
        {"file_path": "tests/test_token_revocation.py", "relation": "TESTS"}
    ]
}

# 2. Resolve impact-directed test plan (Python / pytest)
plan = resolve_impact_directed_tests(
    target_file="app/auth/service.py",
    impact_data=impact_data,
    repo_root="/path/to/my-project"
)

print("Confidence:", plan.confidence.value)
# Output: high

print("Selected Tests:", plan.selected_test_files)
# Output: ['tests/test_service.py', 'tests/test_token_revocation.py', 'tests/test_auth_gate.py']

print("Pytest Command:", plan.pytest_command)
# Output: pytest tests/test_service.py tests/test_token_revocation.py tests/test_auth_gate.py -v
```

---

## 5. Language Scope & Automation Boundaries

The table below delineates the exact scope of Pi Lite's test automation across supported languages:

| Capability | Actual Scope |
|---|---|
| **CBM AST Indexing** | Python, TypeScript, JavaScript, Go, Rust |
| **Built-in Test Selector (`test_selector.py`)** | Python / pytest (`test_*.py` conventions) |
| **Non-Python Test Discovery** | Manual graph analysis (`analyze_impact`, `trace_dependencies`) or project-specific integration |
| **Jest, Vitest, Go, Cargo Execution** | Manual CLI commands; automated runner adapters not yet implemented |

> [!NOTE]
> `test_selector.py` is purpose-built for Python environments using `pytest`. For non-Python codebases (TypeScript, Go, Rust), agents should query `analyze_impact` to identify impacted source caller files and invoke package-level test commands.

### JavaScript / TypeScript Projects (Jest / Vitest)
Inspect impacted caller files from `analyze_impact` and invoke your test runner manually:
```bash
# Example using Jest:
npx jest src/services/__tests__/service.test.ts src/middleware/__tests__/auth_gate.test.ts

# Example using Vitest:
npx vitest run src/services/__tests__/service.test.ts
```

### Go Projects (`go test`)
Pass the impacted package paths to `go test`:
```bash
go test -v ./internal/auth/... ./internal/middleware/...
```

### Rust Projects (`cargo test`)
Pass the test binary or target module:
```bash
cargo test --test test_auth
```

Proceed to **[07. Operations & Troubleshooting](07_operations_and_troubleshooting.md)**.
