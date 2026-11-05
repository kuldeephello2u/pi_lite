# 03. Initial Indexing & Database Integrity

Before Pi Lite can provide sub-millisecond graph queries, your target repository must be indexed into a CBM property graph and SQLite database. This guide details the indexing command, project identity derivation, and database verification.

---

## 1. Project ID Derivation Formula

Pi Lite and the underlying CBM engine derive a deterministic `project_id` from the canonical workspace path.

### The Formula
1. Normalize and resolve the absolute filesystem path (e.g. `/home/user/code/my-project`).
2. Strip leading and trailing slashes.
3. Replace all remaining slashes (`/`) with dashes (`-`).

```bash
# Bash example:
TARGET_PATH="/home/user/code/my-project"
PROJECT_ID=$(echo "$TARGET_PATH" | sed 's|^/||; s|/$||; s|/|-|g')
echo "$PROJECT_ID"
# Output: home-user-code-my-project
```

The compiled SQLite database will always be written to:
```
~/.cache/codebase-memory-mcp/${PROJECT_ID}.db
```

---

## 2. Running Initial Indexing

Execute the CBM binary CLI against your target project:

```bash
TARGET_WORKSPACE="/absolute/path/to/my-project"

# 1. Run the CBM indexer
~/.pi_lite/bin/codebase-memory-mcp cli index_repository \
  "{\"repo_path\": \"${TARGET_WORKSPACE}\"}"
```

### Supported Languages
The CBM parser natively indexes AST symbols (classes, functions, methods, imports, calls) for:
* **Python** (`.py`)
* **TypeScript & JavaScript** (`.ts`, `.tsx`, `.js`, `.jsx`)
* **Go** (`.go`)
* **Rust** (`.rs`)

Other file types (Markdown, JSON, YAML, Bash) are tracked in `file_hashes` for working-tree change detection, but do not emit AST symbol nodes.

---

## 3. Database Schema Verification

Once indexing completes, verify that the compiled database contains all required tables and indexes:

```bash
PROJECT_ID=$(echo "${TARGET_WORKSPACE}" | sed 's|^/||; s|/$||; s|/|-|g')
DB_PATH="${HOME}/.cache/codebase-memory-mcp/${PROJECT_ID}.db"

# 1. Verify required tables exist
sqlite3 "$DB_PATH" "SELECT name FROM sqlite_master WHERE type='table';"
```

Expected core tables:
* **`projects`**: Project metadata (`name`, `indexed_at`, `root_path`).
* **`nodes`**: AST symbol definitions (`name`, `qualified_name`, `label`, `file_path`, `start_line`, `end_line`).
* **`edges`**: Relational call and import edges (`source_id`, `target_id`, `type`).
* **`file_hashes`**: Content digests and modification timestamps for incremental reindexing.

### Verify Project Record Identity
```bash
sqlite3 "$DB_PATH" "SELECT name, root_path, indexed_at FROM projects;"
```
Output must match your project ID and root path:
```
home-user-code-my-project|/absolute/path/to/my-project|2026-11-05T12:00:00Z
```

---

## 4. Record Indexed Commit Sidecar (Phase 11B Safety)

To enable safe worktree database reuse across matching commits, record the exact Git commit SHA that was indexed:

```bash
# 1. Get current Git HEAD commit SHA
HEAD_SHA=$(git -C "${TARGET_WORKSPACE}" rev-parse HEAD)

# 2. Write sidecar metadata
python3 -c "
from mcp_server.worktree_resolver import record_database_indexed_commit
record_database_indexed_commit('$DB_PATH', '$HEAD_SHA', '$TARGET_WORKSPACE', '$PROJECT_ID')
print('Recorded sidecar for commit:', '$HEAD_SHA')
"
```

This generates `${DB_PATH}.meta.json`, enabling Pi Lite to verify whether secondary Git worktrees share the exact same commit and can safely reuse the compiled graph.

---

## 5. WAL Checkpoint Verification

Pi Lite requires SQLite databases to be operating in Write-Ahead Logging (WAL) mode with zero pending checkpoint frames for optimal multi-process reader performance:

```bash
sqlite3 "$DB_PATH" "PRAGMA journal_mode;"
# Output must be: wal

sqlite3 "$DB_PATH" "PRAGMA wal_checkpoint(TRUNCATE);"
# Output: 0|0|0  (busy=0, log_frames=0, checkpointed=0)
```

---

## 6. Testing First Graph Query

Once the database is verified, run a test symbol query:

```bash
PYTHONPATH=/absolute/path/to/pi_lite /absolute/path/to/pi_lite/mcp_server/.venv/bin/python3 -c "
import asyncio
from mcp_server.cbm_client import CBMClient

async def main():
    client = CBMClient()
    # Direct SQLite inspect_file fast path (~1.1ms p50 observed benchmark)
    res = await client.execute('inspect_file', {
        'path': 'my_module.py',
        'workspace': '${TARGET_WORKSPACE}'
    }, use_sqlite=True)
    print('Symbols found in file:', len(res.get('symbols', [])))

asyncio.run(main())
"
```

Once verified, proceed to **[04. Agent Development Workflow](04_agent_development_workflow.md)**.
