# Pi Lite Universal Project Onboarding Guide

> [!NOTE]
> **Pi Lite** is a deterministic, AST-driven codebase intelligence and agent orchestration engine for AI coding assistants. It provides near-instant (~1.1 ms p50 observed latency) symbol search, blast-radius impact analysis, working-tree change overlay, and impact-directed test selection across software projects.

---

## 5-Minute Quickstart

This guide answers five essential questions for connecting an unfamiliar software repository to Pi Lite:

```mermaid
flowchart TD
    A["AI Coding Agent / Developer"] -->|"1. Resolve Workspace Path"| B["Target Project (/path/to/project)"]
    B -->|"2. Run CBM Indexer"| C["codebase-memory-mcp index_repository"]
    C -->|"3. Produce Graph DB"| D["~/.cache/codebase-memory-mcp/<project-id>.db"]
    A -->|"4. Execute MCP Queries"| E["Pi Lite MCP Server (mcp_server.server)"]
    E -->|"Fast-Path Read (~1.1ms p50 observed)"| D
    E -->|"Working-Tree Diffs"| F["WorkingTreeOverlay (local disk)"]
    E -->|"Complex Cypher"| G["CBM CLI Subprocess"]
```

### 1. What is Pi Lite?
Pi Lite is a local Model Context Protocol (MCP) server that provides AI coding assistants with deep, graph-backed intelligence about your repository. Instead of reading whole files into context or executing noisy text greps, agents query Pi Lite's compiled AST graph for exact symbols, callers, dependencies, and blast radius in near-instant time (~1.1 ms p50 observed latency).

### 2. What do I need installed?
1. **Linux or macOS** environment with Python 3.10+.
2. **Git** (for worktree management and working-tree change overlays).
3. **`codebase-memory-mcp` binary**: Installed in `~/.pi_lite/bin/codebase-memory-mcp`.
4. **Python virtual environment**: Configured in `pi_lite/mcp_server/.venv`.

### 3. How do I connect my project?
Add the `pi_lite` MCP server to your MCP configuration file (e.g. `~/.gemini/antigravity/mcp_config.json`, Claude Desktop, or Cursor):

```json
{
  "mcpServers": {
    "pi_lite": {
      "command": "/absolute/path/to/pi_lite/mcp_server/.venv/bin/python3",
      "args": ["-m", "mcp_server.server"],
      "env": {
        "PYTHONPATH": "/absolute/path/to/pi_lite",
        "CBM_SQLITE_READ_ENABLED": "true",
        "CBM_SQLITE_SHADOW_ENABLED": "false"
      }
    }
  }
}
```

> [!IMPORTANT]
> **Explicit Workspace Argument vs. Fallback Resolution**:
> For tools that accept a `workspace` parameter (e.g. `analyze_impact`, `trace_dependencies`, `task_started`), agents should pass the target repository explicitly. For ambient tools without a `workspace` parameter (`search_graph`, `query_graph`), queries target the server's resolved active workspace (configured via `~/.pi_lite/active_root` or per-project MCP instances). Do not pass unadvertised arguments to tools whose schema does not declare them.

### 4. How do I generate and verify its graph database?
Run the CBM indexer against your target repository root:

```bash
# 1. Index your target repository
~/.pi_lite/bin/codebase-memory-mcp cli index_repository \
  "{\"repo_path\": \"/absolute/path/to/your/project\"}"

# 2. Derive the project ID (all slashes replaced with dashes)
PROJECT_ID=$(echo "/absolute/path/to/your/project" | sed 's|^/||; s|/$||; s|/|-|g')

# 3. Verify that the SQLite database was generated
ls -lh ~/.cache/codebase-memory-mcp/${PROJECT_ID}.db
```

### 5. What is the first workflow I should follow?
Test the connection using the `status` and `search_graph` tools:
```python
# Check MCP server status and CBM connectivity
status()

# Locate an indexed symbol in your repository
search_graph(name_pattern="UserService.*")
```

---

## Detailed Documentation Map

| Guide | Description | Primary Audience |
|---|---|---|
| **[01. Installation & Environment](01_installation.md)** | Binary download, virtualenv setup, and MCP client registration. | Operators, DevOps |
| **[02. Workspace Configuration](02_workspace_configuration.md)** | Multi-project root resolution, 6-step fallback chain, and `.worktrees/` exclusion. | Developers, Agents |
| **[03. Initial Indexing & Verification](03_initial_indexing.md)** | Graph compilation, project identity derivation, and WAL checkpoints. | Operators, Agents |
| **[04. Agent Development Workflow](04_agent_development_workflow.md)** | The complete graph-first development loop: discovery, blast radius, testing, commit. | Coding Agents |
| **[05. Git Worktree Management](05_git_worktree_management.md)** | Ephemeral `.worktrees/`, commit-matching database reuse, and fail-closed cleanup. | Agents, DevOps |
| **[06. Impact-Directed Testing](06_impact_directed_testing.md)** | Translating blast radius into focused test runs across High/Medium/Low confidence tiers. | Agents, QA |
| **[07. Operations & Troubleshooting](07_operations_and_troubleshooting.md)** | Diagnosing cold CLI fallbacks, SQLite locks, reader leases, and recovery steps. | Operators |

---

## Language & Project Examples

Pi Lite natively indexes ASTs across multiple programming languages via CBM, but test runner capabilities differ:
* **[Python / Pytest Project Walkthrough](examples/python_project.md)**: Full end-to-end automation with built-in test selection (`test_selector.py`) and native `pytest` command generation.
* **[Generic / Polyglot Project Walkthrough](examples/generic_project.md)**: AST indexing and impact analysis for TypeScript, JavaScript, Go, and Rust. Built-in test selection is Python/pytest-oriented; non-Python test files require manual mapping or project-specific integration, and test CLI commands (`jest`, `vitest`, `go test`, `cargo test`) are not automatically generated by the current selector.

---

## Core Operational Invariants

1. **Authority Boundaries & Performance Characterization**:
   - `inspect_file` and `analyze_file_impact` execute via direct read-only SQLite fast-paths, achieving an observed benchmark of ~1.1 ms p50 sustained latency (benchmarked telemetry, not a rigid SLA guarantee).
   - `query_graph` and `search_graph` execute via the authoritative CBM CLI graph database.
   - `trace_dependencies` operates in two execution phases:
     - **File-anchored initial inspection**: Direct SQLite through `inspect_file` delegation.
     - **File-anchored multi-hop traversal**: Authoritative CBM CLI graph traversal.
     - **Symbol-anchored traversal**: Authoritative CBM CLI graph traversal.
2. **Working-Tree Primacy**:
   - Uncommitted modifications on disk (`WorkingTreeOverlay`) always supersede stale indexed graph nodes.
3. **Fail-Closed Worktree Safety (Commit-Matching Invariant)**:
   - Git worktrees sharing `.git` **cannot** blindly reuse the primary SQLite database. Secondary worktrees can only reuse the primary database if their `HEAD` commit SHA exactly matches the primary repository's indexed commit (`RouteType.SHARED_PRIMARY`).
   - If commits diverge, Pi Lite strictly refuses aliasing (`RouteType.DIVERGENT_FALLBACK`) and falls back to CBM CLI execution, prioritizing graph correctness over speed.
   - Worktree cleanup strictly refuses to delete dirty or unmerged work. Force removal (`--force`) is prohibited.
4. **Evidence Over Assertion**:
   - Impact-directed test selection provides evidence-based prioritization, but is not a guarantee that 100% of transitive tests have been executed. A full regression suite remains the final mandatory gate before release.
5. **Documentation-Driven Feature Development**:
   - No new user-facing Pi Lite feature should be merged into `main` without its corresponding documentation being created or updated. Implementation, tests, schemas, and developer guidance evolve together as a single atomic unit.
