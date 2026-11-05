# 01. Installation & Environment Setup

This guide walks through installing and verifying the dependencies required to run the Pi Lite MCP server on your local machine.

---

## 1. Prerequisites

Verify that the following standard tools are available:

| Dependency | Minimum Version | Verification Command | Purpose |
|---|---|---|---|
| **Python** | 3.10+ (3.12 recommended) | `python3 --version` | Runs the MCP server and SQLite fast-path reader |
| **Git** | 2.30+ | `git --version` | Working-tree diffs, status overlay, and worktree routing |
| **Node.js** | 18+ (LTS) | `node --version` | Runtime environment for the underlying CBM engine |
| **SQLite** | 3.35+ | `sqlite3 --version` | Validates database queries and WAL checkpoints |

---

## 2. Directory Structure Setup

Pi Lite standardizes on a local user-level root directory for binaries and caches:

```bash
# Create local bin directory
mkdir -p ~/.pi_lite/bin

# Create local CBM cache directory
mkdir -p ~/.cache/codebase-memory-mcp
```

---

## 3. Install the `codebase-memory-mcp` Binary

The CBM binary compiles your source code AST into a property graph and SQLite database.

```bash
# 1. Place or link the binary into ~/.pi_lite/bin/
# (If building from source or downloaded archive):
chmod +x ~/.pi_lite/bin/codebase-memory-mcp

# 2. Verify binary execution
~/.pi_lite/bin/codebase-memory-mcp --version
```

If the binary is placed in another location, create a symlink to standard path:
```bash
ln -sf /path/to/compiled/codebase-memory-mcp ~/.pi_lite/bin/codebase-memory-mcp
```

---

## 4. Set Up the Python Virtual Environment

Pi Lite runs its FastMCP server inside a dedicated virtual environment within the repository root:

```bash
cd /absolute/path/to/pi_lite

# 1. Create virtual environment
python3 -m venv mcp_server/.venv

# 2. Activate and upgrade packaging tools
source mcp_server/.venv/bin/activate
pip install --upgrade pip setuptools wheel

# 3. Install dependencies
pip install -r mcp_server/requirements.txt
```

Verify that required dependencies (`fastmcp`, `pydantic`, `anyio`, `pytest`) are installed:
```bash
python3 -c "import fastmcp, pydantic, sqlite3; print('Environment healthy')"
```

---

## 5. Register Pi Lite with Your MCP Client

Add the `pi_lite` server to your MCP client configuration.

> [!WARNING]
> Do **not** use shell variable expansion (like `${HOME}` or `$USER`) in MCP JSON config files unless your specific client explicitly attests that it expands them. Use explicit, verified absolute filesystem paths.

### Antigravity / Gemini CLI Configuration
In `~/.gemini/antigravity/mcp_config.json`:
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

### Claude Desktop Configuration
In `~/.config/Claude/claude_desktop_config.json`:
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

---

## 6. Verification Checklist

Run these commands to verify that the installation is complete and healthy:

1. **Verify Python Server Health**:
   ```bash
   PYTHONPATH=/absolute/path/to/pi_lite /absolute/path/to/pi_lite/mcp_server/.venv/bin/python3 -c "
   from mcp_server.server import mcp
   print('Server imported successfully with', len(mcp._tool_manager._tools), 'tools')
   "
   ```
2. **Verify SQLite Fast-Path Read Adapter**:
   ```bash
   PYTHONPATH=/absolute/path/to/pi_lite /absolute/path/to/pi_lite/mcp_server/.venv/bin/python3 -c "
   from mcp_server.cbm_sqlite import SQLiteReadAdapter
   adapter = SQLiteReadAdapter()
   print('SQLiteReadAdapter initialized successfully')
   "
   ```
3. **Verify Git Worktree Resolver**:
   ```bash
   PYTHONPATH=/absolute/path/to/pi_lite /absolute/path/to/pi_lite/mcp_server/.venv/bin/python3 -c "
   from mcp_server.worktree_resolver import resolve_worktree_identity
   ident = resolve_worktree_identity('/absolute/path/to/pi_lite')
   print('Worktree identity resolved:', ident.worktree_type.value)
   "
   ```

Once all checks pass, proceed to **[02. Workspace Configuration](02_workspace_configuration.md)**.
