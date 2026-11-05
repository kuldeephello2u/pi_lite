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

### Risk of Omitting the `workspace` Parameter
If an agent or client omits the `workspace` parameter, Pi Lite falls back through the chain. If an earlier session wrote to `/tmp/.pi_lite/active_root` or if a static `PI_LITE_ROOT` is configured in `mcp_config.json`, the query will silently execute against the **previous repository**, causing false symbol lookups or 1.4-second cold CLI fallbacks.

> [!CAUTION]
> **Mandatory Explicit Workspace Argument for AI Agents**
> While Pi Lite implements a robust 6-step fallback chain, **AI agents must always pass the explicit `workspace` parameter** on every single tool call.
>
> Relying on ambient fallback resolution (`~/.pi_lite/active_root`, `/tmp/.pi_lite/active_root`, `PI_LITE_ROOT`, or `os.getcwd()`) is dangerous in multi-repository environments:
> - If an earlier task or another background agent modified `/tmp/.pi_lite/active_root`, queries without an explicit `workspace` will silently target the **wrong codebase**.
> - Stale workspace context can cause AST queries to return symbols from an unrelated project or trigger unexpected ~1.4-second cold CLI fallbacks.
> - **Operational Rule**: Treat ambient root resolution as an interactive developer convenience only. Automated agent tooling must always pass `workspace="/absolute/path/to/repo"`.

> [!IMPORTANT]
> **Best Practice for AI Coding Agents**: Always provide the explicit, absolute path of the target workspace in the `workspace` parameter for every tool invocation.

---

## 2. Tools Accepting the `workspace` Parameter

The following core Pi Lite tools accept an explicit `workspace` parameter:

| Tool Name | Parameter Name | Accepted Type | Description |
|---|---|---|---|
| `task_started` | `workspace` | `string` (path) | Sets workspace context for task telemetry |
| `edit_completed` | `workspace` | `string` (path) | Records batch modifications for the workspace |
| `tests_run` | `workspace` | `string` (path) | Scopes test telemetry to the active workspace |
| `analyze_impact` | `workspace` | `string` (path) | Targets blast-radius analysis to the active workspace |
| `check_architecture` | `workspace` | `string` (path) | Validates architecture rules within target workspace |
| `scan_topology` | `workspace` | `string` (path) | Scans package dependencies for target workspace |
| `bridge_info` | `workspace` | `string` (path) | Inspects active worktree and bridge status |
| `preflight_batch` | `workspace` | `string` (path) | Runs batch preflight checks for target workspace |
| `postflight_batch` | `workspace` | `string` (path) | Completes and records batch task telemetry |

---

## 3. How to Verify the Resolved Workspace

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

## 4. Multi-Project MCP Configuration Best Practices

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

## 5. Git Ignore and Exclude Hygiene

When using Pi Lite's ephemeral worktree management (Phase 11C), worktrees are stored inside `<canonical_root>/.worktrees/`.

To ensure this directory is never accidentally tracked by Git without modifying your tracked `.gitignore` file, add `.worktrees/` to your local Git exclude file:

```bash
# Add to repository local git exclude (untracked)
echo ".worktrees/" >> /absolute/path/to/my-project/.git/info/exclude
```

Pi Lite automatically ensures this exclusion is present whenever `create_worktree()` is called.

Proceed to **[03. Initial Indexing & Verification](03_initial_indexing.md)**.
