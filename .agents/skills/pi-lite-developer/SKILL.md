---
name: pi-lite-developer
description: High-efficiency software engineering and architecture workflow using pi_lite AST search, impact analysis, and telemetry for DEV mode.
---

# Pi Lite Developer Skill (DEV Mode Workflow)

This skill guides software engineering agents working on repository development, refactoring, and debugging. It establishes a disciplined, token-efficient, graph-first engineering workflow leveraging `pi_lite` AST intelligence and deterministic telemetry.

---

## 1. Core Operating Principles & Invariants

1. **Authority Boundaries**:
   - **SQLite Authoritative**: `inspect_file` and `analyze_file_impact` execute via local SQLite reader pools.
   - **CBM CLI Authoritative**: Multi-hop `trace_dependencies`, `query_graph`, and `search_graph` are backed by the CBM CLI graph database.
   - **Working-Tree Primacy**: Uncommitted working-tree modifications (via the async overlay) remain authoritative over indexed data. A failed Git status check must never be treated as a clean working tree.
2. **Explicit Workspace Resolution**:
   - MCP tool arguments **do not** automatically evaluate shell expressions like `$(pwd)`.
   - Always resolve the absolute filesystem path of the active workspace or worktree first, then pass that exact absolute path to the `workspace` argument across all `pi_lite` tool calls.
3. **Project Isolation & Lifecycle Safeguards**:
   - Telemetry events and graph queries must be strictly scoped to the target repository/worktree. Generation timestamps and reader leases must be preserved.
4. **Documentation-Driven Feature Development & Impact Synchronization**:
   - When developing or modifying Pi Lite itself or analyzed repositories, always evaluate the documentation impact of the change.
   - Run the Documentation Impact Detector (`DocumentationImpactDetector`) to generate the synchronization checklist of affected architecture guides, MCP contracts, and onboarding documents.
   - New user-facing capabilities, MCP tools, database adapters, configuration options, workflows, and invariants must be documented in the appropriate location inside `pi_lite/docs/`.
   - All relative links and schema references must be verified with `DocumentationConsistencyValidator` and `pytest tests/test_onboarding_documentation.py`.
   - Never consider a feature complete or mergeable until its implementation, tests, and documentation checklist are completely satisfied.

---

## 2. Graph-First Code Discovery

### When to Use `pi_lite` Graph Search
- **Locate Indexed Symbols**: Use `search_graph(name_pattern="...")` to find classes, functions, and methods with exact file paths and AST line numbers.
- **Qualified Method Search**: Use dotted patterns to find class methods:
  - `UserService.*` — returns class definition and all declared methods.
  - `OrderProcessor.calculate_tax` — locates a specific method.
- **Transitive Dependency Traversal**: Use `trace_dependencies(symbol="...", depth=3)` to inspect multi-hop callers, imports, and downstream dependencies.
- **Precise File Reading**: Once line ranges are identified from graph queries, read only the relevant line spans (e.g. `read_file(Path=..., StartLine=89, EndLine=145)`) rather than reading entire multi-hundred-line files.

### Legitimate Uses of Shell `grep` and `find`
Do **not** completely abandon standard shell search tools. They remain the right choice for:
- Literal text searches, error messages, and string constants.
- Non-Python files (JSON, YAML, Markdown, bash scripts, configuration files).
- Dynamically generated variables or files not yet indexed in the AST graph.

---

## 3. Impact-Sliced Testing & Verification

1. **Assess Blast Radius Before Editing**:
   - Call `analyze_impact(file="path/to/target.py", workspace="<abs_path>")` before making significant code changes.
   - Inspect `impacted_nodes` to identify dependent modules and downstream test files.
   - *Caution*: Never assume `analyze_impact` returns a specific `recommended_tests` field unless that key is actually present in the response payload. Use the returned list of impacted files and symbols to deduce the appropriate test slice.
2. **Focused Iteration Loop**:
   - During the active coding loop, run only the focused test modules associated with the affected components (typically executing in 1–3 seconds).
   - Iterate quickly without triggering monolithic test runs on every edit.
3. **Pre-Commit Release Gate**:
   - Once the focused tests pass, run the **complete test suite** (`pytest tests/`) once before final commit and integration. Never weaken, skip, or delete existing tests.

---

## 4. Telemetry Accounting & Batching Discipline

1. **Task Ingress**:
   - Call `task_started` once per logical engineering task with explicit `mode="DEV"`, `category` (e.g. `"refactor"`, `"bugfix"`, `"feature"`), `intent`, `objective`, and `workspace`.
2. **Batched Edit Provenance**:
   - Implement related code changes contiguously.
   - Call `edit_completed(files_changed=N, intent="...", workspace="<abs_path>")` once per cohesive editing batch. Avoid micro-telemetry on individual line edits.
3. **Verification Telemetry**:
   - Record test executions with `tests_run(command="...", passed=..., failed=..., exit_code=..., workspace="<abs_path>")`. Always record failures, skips, and interrupts honestly.
4. **Structural & Hygiene Checks (Refactorings)**:
   - When refactoring architecture, moving modules, or deprecating code:
     - Run `check_architecture(workspace="<abs_path>")` to verify module boundary rules.
     - Run `scan_orphans()` to identify unreferenced dead code.
5. **Commit & Task Closure**:
   - After creating the git commit, call `commit_created(intent="...", workspace="<abs_path>")`.
   - Close the task ledger using `record_outcome(event="task_completed", success=True, workspace="<abs_path>")` or `postflight_batch`.

---

## 5. Quick Reference Decision Matrix

| Task Objective | Recommended Tool Sequence | What to Avoid |
|---|---|---|
| **Find symbol / method** | `search_graph(name_pattern="ClassName.*")` | Reading whole files blindly into context |
| **Find callers of a function** | `query_graph(MATCH (c)-[:CALLS]->...)` or `trace_dependencies` | Large recursive text greps with false positives |
| **Evaluate change impact** | `analyze_impact(file="...", workspace="<abs_path>")` | Editing blind without assessing blast radius |
| **Inner coding iteration** | Run focused/impacted pytest module | Running full 75s test suite after minor edits |
| **Verify module boundaries** | `check_architecture(workspace="<abs_path>")` | Assuming imports are compliant without checking |
| **Clean up dead code** | `scan_orphans()` | Leaving unreferenced functions behind |
| **Pre-commit verification** | Run full `pytest tests/` once | Skipping regression tests before final merge |

---

## 6. Onboarding New Projects
For end-to-end guidance on connecting an unfamiliar codebase, setting up CBM indexing, and configuring workspace resolution, refer to the [Pi Lite Project Onboarding Guide](../../../docs/project-onboarding/README.md).
