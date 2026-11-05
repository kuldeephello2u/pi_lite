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
    T5 -->|"edit_completed"| T5B["7. Documentation Impact Assessment"]
    T5B -->|"Update Docs & Schemas"| T6["8. Focused Testing & Doc Validation"]
    T6 -->|"tests_run (impacted slice + doc tests)"| T7{"Tests Pass?"}
    T7 -- No --> T4
    T7 -- Yes --> T8["9. Full Regression Gate"]
    T8 -->|"pytest / test runner"| T9["10. Commit & Task Closure"]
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

### Step 6: Documentation Impact Assessment & Synchronization
Before proceeding to testing and commit, evaluate whether the modifications introduce new capabilities, configuration variables, tools, or operational behavior. Update the relevant documentation, synchronizing FastMCP tool parameter schemas and developer skill instructions, then validate links using `pytest tests/test_onboarding_documentation.py`.

### Step 7: Focused Testing (`tests_run`)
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

### Step 8: Full Regression Gate
Before committing or creating a pull request, run the complete repository test suite to guarantee zero unintended regressions:

```bash
pytest tests/
```

### Step 9: Commit & Task Closure (`commit_created` & `postflight_batch`)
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

## 3. Engineering Invariant: Documentation-Driven Feature Development

Every feature developed inside `pi_lite` must undergo a documentation impact assessment before merging into `main`.

> [!IMPORTANT]
> **Engineering Invariant**: No new user-facing Pi Lite feature should be merged into `main` without its corresponding documentation being created or updated. Documentation and implementation must evolve together as a single atomic unit.

### Documentation Review Matrix

| Change Introduced in Pi Lite | Documentation That Must Be Reviewed & Updated |
|---|---|
| **New MCP tool** | `02_workspace_configuration.md`, `README.md`, parameters, and schemas |
| **New capability or feature** | Relevant onboarding guide (`05_git_worktree_management.md`, `06_impact_directed_testing.md`) and quickstart |
| **New configuration / env var** | `01_installation.md` and `02_workspace_configuration.md` |
| **New workflow or automation** | `04_agent_development_workflow.md` and `SKILL.md` |
| **Worktree / database lifecycle change** | `05_git_worktree_management.md` and `07_operations_and_troubleshooting.md` |
| **Testing automation** | `06_impact_directed_testing.md` |
| **Performance / architectural change** | `README.md` and `07_operations_and_troubleshooting.md` |
| **Internal bug fix (no behavior change)** | Documentation update not necessarily required (explicitly record rationale in commit) |

### Feature Completion Checklist

A feature is only considered complete and ready for merge when it satisfies:
1. **Implementation completed**: Code written with clean style and error handling.
2. **Relevant tests added**: Unit, acceptance, and edge-case regression tests.
3. **Documentation impact assessed**: Evaluated with `DocumentationImpactDetector` to generate the synchronization checklist.
4. **Existing documentation reviewed**: All touched features verified against docs.
5. **New/changed capabilities documented**: User guides, ADRs, and architecture docs reflect actual behavior accurately.
6. **MCP descriptions and schemas synchronized**: Tool parameter tables match live schemas.
7. **Documentation validated**: `pytest tests/test_onboarding_documentation.py` and `tests/test_doc_sync.py` pass with zero link, schema, or missing-document errors.

---

## 4. When to Use Graph Tools vs. Shell Tools

| Task | Preferred Tool | Why |
|---|---|---|
| **Locating a function or class** | `search_graph(name_pattern=...)` | Returns exact AST location, file, and line spans without false text matches |
| **Finding callers of a function** | `analyze_impact` / `trace_dependencies` | Queries compiled call graph; immune to comment or string name collisions |
| **Searching config files / JSON / YAML** | Shell `grep` / `rg` | Non-code files are not part of the AST property graph |
| **Searching error message strings** | Shell `grep` / `rg` | Literal string constants are best found via fast text search |
| **Listing unindexed files** | Shell `find` / `git ls-files` | Covers raw assets, test fixtures, and scripts |

Proceed to **[05. Git Worktree Management](05_git_worktree_management.md)**.
