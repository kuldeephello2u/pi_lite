# 02. Workspace Configuration & Resolution

When working across multiple repositories and Git worktrees, Pi Lite must accurately determine which codebase a given tool call is targeting. This document describes the deterministic resolution hierarchy and configuration best practices.

---

## 1. The 6-Step Workspace Resolution Hierarchy

When an MCP tool request is received, Pi Lite resolves the target repository using the following strict fallback chain:

```mermaid
flowchart TD
    A["Incoming Tool Request"] --> B{"1. Does payload contain 'workspace' or 'root'?"}
    B -- Yes --> B1["Use explicit workspace argument"]
    B -- No --> C{"2. Does ~/.pi_lite/active_root exist?"}
    C -- Yes --> C1["Read workspace from user active_root file"]
    C -- No --> D{"3. Does /tmp/.pi_lite/active_root exist?"}
    D -- Yes --> D1["Read workspace from temporary active_root file"]
    D -- No --> E{"4. Is PI_LITE_ROOT env var set?"}
    E -- Yes --> E1["Use PI_LITE_ROOT environment variable"]
    E -- No --> F{"5. Is PROJECT_ROOT env var set?"}
    F -- Yes --> F1["Use PROJECT_ROOT environment variable"]
    F -- No --> G["6. Fall back to os.getcwd()"]
```

### Risk of Ambient Workspace Resolution
When a tool does not receive an explicit `workspace` parameter, Pi Lite falls back through the 6-step resolution chain. If an earlier session wrote to `/tmp/.pi_lite/active_root` or if a static `PI_LITE_ROOT` is configured in `mcp_config.json`, ambient queries will silently execute against the **previous repository**, causing false symbol lookups or unexpected 1.4-second cold CLI fallbacks.

> [!CAUTION]
> **Understanding Tool Schema Boundaries: Explicit vs. Ambient Tools**
> Not all MCP tools accept a `workspace` parameter. Agents must distinguish between:
> 1. **Tools with an explicit `workspace` parameter**: Always pass `workspace="/absolute/path/to/repo"`.
> 2. **Ambient tools without a `workspace` parameter** (`search_graph`, `query_graph`, `manage_adr`): These query the MCP server's resolved active workspace. Do **not** pass nonexistent arguments to their schemas.
> 3. **Multi-repository workflows**: When switching repositories for ambient graph queries, update `~/.pi_lite/active_root` or configure dedicated MCP server instances per project.

---

## 2. Tools Accepting the `workspace` Parameter

The following 15 Pi Lite tools explicitly expose a `workspace` parameter:

| Tool Name | Parameter Name | Accepted Type | Description |
|---|---|---|---|
| `task_started` | `workspace` | `string` (path) | Scopes task intent and ingress telemetry to workspace |
| `edit_completed` | `workspace` | `string` (path) | Records batch file modification provenance |
| `tests_run` | `workspace` | `string` (path) | Records test execution metrics and command outcomes |
| `commit_created` | `workspace` | `string` (path) | Records git commit SHA and intent |
| `analyze_impact` | `workspace` | `string` (path) | Targets blast-radius and caller analysis to workspace |
| `trace_dependencies` | `workspace` | `string` (path) | Scopes symbol caller and dependency graph traversal |
| `status` | `workspace` | `string` (path) | Retrieves operational statistics for target workspace |
| `check_architecture` | `workspace` | `string` (path) | Validates architecture rules within target workspace |
| `scan_topology` | `workspace` | `string` (path) | Scans microservice routes and RPCs for target workspace |
| `preflight_batch` | `workspace` | `string` (path) | Runs batch preflight validation for target workspace |
| `postflight_batch` | `workspace` | `string` (path) | Finalizes and records batch task closure |
| `record_outcome` | `workspace` | `string` (path) | Records generic operational outcomes |
| `bridge_info` | `workspace` | `string` (path) | Inspects active worktree and bridge status |
| `explore_repository` | `workspace` | `string` (path) | Scopes text and concept exploration |
| `map_concept` | `workspace` | `string` (path) | Maps conceptual architectures within target workspace |

---

## 3. Ambient Tools (No `workspace` Parameter)

The following 3 tools execute against the MCP server's **resolved active root** and do not accept a `workspace` argument in their schemas:

| Tool Name | Registered Parameters | Target Resolution Mechanism |
|---|---|---|
| `search_graph` | `name_pattern`, `label` | Queries property graph using server active root |
| `query_graph` | `query` (Cypher) | Executes raw Cypher against server active root |
| `manage_adr` | `action`, `title`, `content` | Reads/writes ADRs in `<active_root>/docs/adr/` |

> [!IMPORTANT]
> To target a specific project with `search_graph` or `query_graph`:
> 1. Set the user active root before calling: `echo "/path/to/my-project" > ~/.pi_lite/active_root`, or
> 2. Configure dedicated per-project MCP server definitions with `PI_LITE_ROOT` in your client config.

---

## 4. How to Verify the Resolved Workspace

To verify which workspace Pi Lite has resolved and check if an indexed graph database is connected:

### Using the `status` Tool
Call `status()`:
```json
{
  "status": "ready",
  "data": {
    "active_workspace": "/absolute/path/to/my-project",
    "project_id": "absolute-path-to-my-project",
    "sqlite_available": true,
    "cbm_available": true
  }
}
```

### Using the `bridge_info` Tool
Call `bridge_info(workspace="/absolute/path/to/my-project")`:
```json
{
  "target_workspace": "/absolute/path/to/my-project",
  "canonical_root": "/absolute/path/to/my-project",
  "is_worktree": true,
  "is_linked": false,
  "worktree_type": "primary_root",
  "head_commit": "3f10bf24...",
  "branch": "main"
}
```

---

## 5. Multi-Project MCP Configuration Best Practices

When using Pi Lite across multiple projects, do **not** configure a static `PI_LITE_ROOT` in your global `mcp_config.json`. Instead, allow dynamic resolution:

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

If your workflow requires setting an active root without passing `workspace` in every single call, set the user active root file:
```bash
echo "/absolute/path/to/my-project" > ~/.pi_lite/active_root
```
Or use the process-local temporary file:
```bash
mkdir -p /tmp/.pi_lite
echo "/absolute/path/to/my-project" > /tmp/.pi_lite/active_root
```

---

## 6. Git Ignore and Exclude Hygiene

When using Pi Lite's ephemeral worktree management (Phase 11C), worktrees are stored inside `<canonical_root>/.worktrees/`.

To ensure this directory is never accidentally tracked by Git without modifying your tracked `.gitignore` file, add `.worktrees/` to your local Git exclude file:

```bash
# Add to repository local git exclude (untracked)
echo ".worktrees/" >> /absolute/path/to/my-project/.git/info/exclude
```

Pi Lite automatically ensures this exclusion is present whenever `create_worktree()` is called.

Proceed to **[03. Initial Indexing & Verification](03_initial_indexing.md)**.
