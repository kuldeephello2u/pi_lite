# 04. Autonomous Agent Development Workflow

This document details the disciplined, graph-first software engineering lifecycle for autonomous coding agents operating under Pi Lite in `DEV` mode.

---

## 1. The Graph-First Development Lifecycle

The diagram below illustrates the token-efficient sequence of operations for any coding task:

```mermaid
flowchart TD
    T0["1. Task Ingress"] -->|"task_started"| T1["2. Code Discovery"]
    T1 -->|"search_graph / trace_dependencies"| T2["3. Bounded Read"]
    T2 -->|"read_file(StartLine, EndLine)"| T3["4. Pre-Edit Impact Analysis"]
    T3 -->|"analyze_impact"| T4["5. Code Modification"]
    T4 -->|"write_file / edit_file"| T5["6. Record Edit Batch"]
    T5 -->|"edit_completed"| T6["7. Focused Testing"]
    T6 -->|"tests_run (impacted slice)"| T7{"Tests Pass?"}
    T7 -- No --> T4
    T7 -- Yes --> T8["8. Full Regression Gate"]
    T8 -->|"pytest / test runner"| T9["9. Commit & Task Closure"]
    T9 -->|"commit_created + postflight_batch"| T10["Task Done"]
```

---

## 2. Step-by-Step Operation Guide

### Step 1: Task Ingress (`task_started`)
At the start of every logical task, register task intent and scope in the deterministic telemetry ledger:

```python
task_started(
    mode="DEV",
    category="feature", # or "bugfix", "refactor", "investigation"
    intent="Implement JWT token revocation mechanism",
    objective="Add blacklist table and authentication middleware check",
    workspace="/absolute/path/to/my-project"
)
```

### Step 2: Graph-First Symbol Discovery (`search_graph` & `trace_dependencies`)
Locate code symbols using AST pattern queries instead of searching broad text:

* **Find Class & Methods**:
  ```python
  search_graph(name_pattern="AuthService.*")
  ```
  Returns exact declared methods with start and end line numbers.
* **Find Downstream Callers**:
  ```python
  trace_dependencies(symbol="AuthService.verify_token", depth=2)
  ```

### Step 3: Bounded Source Reading
Never read entire 500-line files into the agent context window when only one function is being edited. Use the exact line spans returned by `search_graph`:

```python
read_file(
    Path="/absolute/path/to/my-project/auth/service.py",
    StartLine=45,
    EndLine=90
)
```

### Step 4: Pre-Edit Impact Analysis (`analyze_impact`)
Before modifying any file, assess its blast radius, downstream callers, and risk score:

```python
analyze_impact(
    file="auth/service.py",
    workspace="/absolute/path/to/my-project"
)
```
Review the returned `impacted_nodes` to identify dependent modules and test files that will be affected by your change.

> [!NOTE]
> File impact analysis and symbol inspection utilize Pi Lite's direct SQLite fast-paths, achieving observed benchmark latencies around ~1.1 ms p50 (telemetry benchmark, not an SLA guarantee), compared to ~1,400 ms for cold subprocess CLI calls.

### Step 5: Implement Changes & Record Batch (`edit_completed`)
Perform cohesive edits using standard file editing tools. Once a batch of related changes is written, record edit provenance:

```python
edit_completed(
    files_changed=2,
    intent="Added token revocation check to auth service and middleware",
    workspace="/absolute/path/to/my-project"
)
```

### Step 6: Focused Testing (`tests_run`)
Run the focused test slice identified by `analyze_impact` (or via `resolve_impact_directed_tests`):

```bash
pytest tests/test_auth_service.py -v
```

Record the test results honestly:
```python
tests_run(
    command="pytest tests/test_auth_service.py -v",
    passed=12,
    failed=0,
    exit_code=0,
    duration_ms=850.0,
    workspace="/absolute/path/to/my-project"
)
```

### Step 7: Full Regression Gate
Before committing or creating a pull request, run the complete repository test suite to guarantee zero unintended regressions:

```bash
pytest tests/
```

### Step 8: Commit & Task Closure (`commit_created` & `postflight_batch`)
Create the Git commit and close out the task in the telemetry ledger:

```python
commit_created(
    intent="feat(auth): add JWT token revocation check",
    workspace="/absolute/path/to/my-project"
)

postflight_batch(
    workspace="/absolute/path/to/my-project"
)
```

---

## 3. When to Use Graph Tools vs. Shell Tools

| Task | Preferred Tool | Why |
|---|---|---|
| **Locating a function or class** | `search_graph(name_pattern=...)` | Returns exact AST location, file, and line spans without false text matches |
| **Finding callers of a function** | `analyze_impact` / `trace_dependencies` | Queries compiled call graph; immune to comment or string name collisions |
| **Searching config files / JSON / YAML** | Shell `grep` / `rg` | Non-code files are not part of the AST property graph |
| **Searching error message strings** | Shell `grep` / `rg` | Literal string constants are best found via fast text search |
| **Listing unindexed files** | Shell `find` / `git ls-files` | Covers raw assets, test fixtures, and scripts |

Proceed to **[05. Git Worktree Management](05_git_worktree_management.md)**.
