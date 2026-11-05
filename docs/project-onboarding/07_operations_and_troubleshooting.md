# 07. Operations, Monitoring & Troubleshooting

This document covers operational maintenance, performance diagnostics, lock recovery, and troubleshooting for the Pi Lite MCP server.

---

## 1. Diagnosing Cold CLI Fallback (The 1.4-Second Latency)

### Symptom
An MCP query like `analyze_impact` or `inspect_file` takes **~1,300–1,500 ms** instead of the expected observed **$<70$ ms** overlay latency (~1.1 ms p50 for direct SQLite reads).

### Root Cause Analysis
Pi Lite's SQLite fast path only executes when an authoritative, schema-compliant database exists for the requested workspace. If the database cannot be located or verified, Pi Lite silently and safely **falls back to spawning the Node.js CBM CLI subprocess**.

Spawning the Node.js process and loading the property graph from disk accounts for the ~1.4s cold startup overhead.

> [!NOTE]
> Latency figures (~1.1 ms p50 direct SQLite, <70 ms working-tree overlay) reflect observed benchmark telemetry rather than guaranteed service-level targets.

```mermaid
flowchart TD
    Q["Tool Call (analyze_impact)"] --> R{"resolve_database_route()"}
    R -- Direct DB Found --> F1["SQLite Fast Path (~1.1ms p50 observed)"]
    R -- Matching Worktree --> F2["SQLite Fast Path (<70ms observed via Overlay)"]
    R -- Missing DB --> CLI["CBM CLI Fallback (~1,400ms)"]
    R -- Divergent Worktree Commit --> CLI
```

### Common Triggers & Fixes:
1. **Unindexed Repository**:
   - *Check*: Does `~/.cache/codebase-memory-mcp/<project_id>.db` exist?
   - *Fix*: Run initial indexing:
     ```bash
     ~/.pi_lite/bin/codebase-memory-mcp cli index_repository "{\"repo_path\": \"/path/to/project\"}"
     ```
2. **Worktree Commit Divergence**:
   - *Check*: The target is a Git worktree whose `HEAD` commit differs from the primary repository commit.
   - *Fix*: Rebase or fast-forward the worktree to match the indexed commit, or re-index the worktree independently.
3. **Mismatched Project ID / Workspace Path**:
   - *Check*: Is the workspace path passed with a symlink or trailing slash?
   - *Fix*: Pass the canonical resolved path (`os.path.realpath`).

---

## 2. SQLite WAL Checkpoints & Lock Recovery

Pi Lite uses SQLite Write-Ahead Logging (`wal` mode). Multiple readers can access the database concurrently without blocking each other.

### Checking Lock Status
If queries report `DatabaseBusyError` or timeout waiting for the database:

```bash
PROJECT_ID="my-project-id"
DB_PATH="${HOME}/.cache/codebase-memory-mcp/${PROJECT_ID}.db"

# Check if lockfile exists
ls -la "${DB_PATH}.lock"

# Check WAL checkpoint status
sqlite3 "$DB_PATH" "PRAGMA wal_checkpoint(TRUNCATE);"
```

If `wal_checkpoint(TRUNCATE)` returns `1|X|Y` (busy=1):
* An external process (such as a lingering indexing subprocess) holds an uncommitted write lock.
* Find processes holding the database:
  ```bash
  fuser "$DB_PATH"
  ```
* Terminate stale indexer processes and re-run `PRAGMA wal_checkpoint(TRUNCATE);`.

---

## 3. Reader Lease Coordination & Generation Retirement

When Pi Lite builds a new database generation via `switch_generation()`:
1. The new database is compiled into a generation directory (`gen_<timestamp>`).
2. Active readers holding open read leases (`GenerationReaderLease`) on the previous generation continue reading undisturbed.
3. The canonical symlink is atomically swapped via `os.replace`.
4. The old generation is only retired (`retire_generation()`) after all active reader leases have closed.

### Invariant: Lock-File Inode Stability (Never Unlink `.lock` Files)

> [!CAUTION]
> **Never manually delete or unlink generation `.lock` files (`rm -f ${DB_PATH}.lock`).**
> Unlinking an active or inactive lock file violates lock-file inode stability: another concurrently starting process will create a new inode at the same pathname, creating separate kernel lock domains and permitting concurrent writers to corrupt database state.

Key principles of Pi Lite's lock management:
1. **Kernel-Managed Automatic Release**: Linux `flock` locks are bound to process file descriptors in the kernel. When a process terminates or crashes, the kernel automatically and instantly releases all held `flock` locks.
2. **Persistent Lock Files Are Normal**: An empty, persistent `.lock` file with zero active processes is completely harmless and standard operating procedure for advisory locks. It does **not** block new readers or writers.
3. **Safe Generation Retirement**: Stale generations are cleaned up exclusively through the governed `retire_generation()` mechanism, which acquires an exclusive non-blocking lock before retirement.
4. **Active Lease Deferral**: If an active reader lease is detected, generation retirement is deferred until the lease is released. Never force deletion of locked generations.

---

## 4. Telemetry Ledger Integrity

Pi Lite maintains a deterministic task and outcome ledger in `~/.pi_lite/telemetry.jsonl` (or project-level log).

### Inspecting Recent Telemetry Events
```bash
tail -n 20 ~/.pi_lite/telemetry.jsonl | jq .
```

Each event records:
* `event`: (`task_started`, `edit_completed`, `tests_run`, `commit_created`, `postflight_batch`).
* `agent`: Active agent identifier.
* `mode`: Active operating mode (`DEV`, `LISTING`, `REVIEW`).
* `workspace`: Target repository path.
* `success`: Boolean outcome status.
* `latency_ms`: Deterministic wall-clock latency of the operation.

---

## 5. Summary Troubleshooting Matrix

| Issue | Probable Cause | Corrective Action |
|---|---|---|
| **Query takes ~1.4s** | Unindexed workspace or worktree commit divergence | Run CBM indexer or rebase worktree to match indexed commit |
| **`ProjectMismatchError`** | Database `projects.root_path` does not match active workspace | Re-index repository or update project record in SQLite |
| **`DatabaseBusyError`** | WAL checkpoint blocked by active writer | Run `fuser` on DB file, kill stale writer, run `wal_checkpoint(TRUNCATE)` |
| **Symbols not found** | File created after last index run and not in working tree overlay | Working-tree overlay automatically parses modified Python files; verify git status |
| **Tool hangs** | Unbounded recursive search or cloud mount traversal | Ensure all paths are local; never run unbounded traversals across network mounts |
