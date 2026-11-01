# Codebase Memory (CBM) Direct SQLite Read Adapter: Release & Operations Guide

## 1. Overview & Architecture

The Direct SQLite Read Adapter provides a sub-millisecond, read-only fast path for `pi_lite`'s graph inspection tools (`inspect_file` and `analyze_file_impact`).

```
                              ┌──────────────────────────────────┐
                              │           CBMClient              │
                              └─────────────────┬────────────────┘
                                                │
                 ┌──────────────────────────────┴──────────────────────────────┐
                 ▼ (if CBM_SQLITE_READ_ENABLED)                                ▼ (default or fallback)
  ┌──────────────────────────────┐                              ┌──────────────────────────────┐
  │      SQLiteReadAdapter       │                              │        CBM CLI Subprocess    │
  │  (mode=ro, query_only=ON)    │                              │      (codebase-memory-mcp)   │
  └──────────────┬───────────────┘                              └──────────────┬───────────────┘
                 │                                                             │
                 ▼                                                             ▼
  ┌──────────────────────────────┐                              ┌──────────────────────────────┐
  │     Live SQLite DB (~/.cache)│                              │        Cypher Queries        │
  └──────────────┬───────────────┘                              └──────────────┬───────────────┘
                 │                                                             │
                 └──────────────────────────────┬──────────────────────────────┘
                                                ▼
                               ┌──────────────────────────────────┐
                               │       WorkingTreeOverlay         │
                               │  (AST parser, git status check)  │
                               └────────────────┬─────────────────┘
                                                ▼
                               ┌──────────────────────────────────┐
                               │      MCP Response Payload        │
                               └──────────────────────────────────┘
```

### Architectural Guarantees:
1. **Uncommitted Changes Authority**: Committed SQLite symbols are always merged with live working-tree AST changes via `WorkingTreeOverlay`. Modified, staged, untracked, and deleted files reflect live disk state.
2. **Strict Read Isolation**: Database is opened strictly via URI mode `file:{path}?mode=ro` with `PRAGMA query_only = ON;` and `PRAGMA busy_timeout = 5000;`. Connections are thread-owned and closed immediately per operation.
3. **Bounded Concurrency**: Uses a dedicated bounded `ThreadPoolExecutor` (default 4 workers) dispatched off the asyncio event loop.
4. **Instant CLI Fallback**: Any schema incompatibility, database lock, corruption, or missing database automatically triggers immediate fallback to the authoritative CBM CLI with zero caller disruption.

---

## 2. Configuration & Precedence Matrix

The feature is controlled via two environment variables:

```bash
CBM_SQLITE_READ_ENABLED=false     # Authoritative SQLite fast-path with CLI fallback
CBM_SQLITE_SHADOW_ENABLED=false   # Authoritative CLI with background SQLite shadow comparison
```

### Supported Combinations

| `CBM_SQLITE_READ_ENABLED` | `CBM_SQLITE_SHADOW_ENABLED` | Operating Mode | Description |
|:---:|:---:|---|---|
| **`false` (default)** | **`false` (default)** | **CLI Baseline** | Default release state. All queries route to CBM CLI subprocesses. SQLite adapter is completely idle. |
| `false` | `true` | **Shadow Mode** | CLI executes authoritatively; SQLite executes in parallel to verify 100% semantic parity. Divergences are logged to `ShadowLedger`. |
| `true` | `false` | **Authoritative Fast Path** | SQLite executes authoritatively (p50: ~11–13 ms). On any error, transparently falls back to CBM CLI. |
| `true` | `true` | **REJECTED** | Fails closed with `ValueError`. Mutually exclusive configuration to avoid authority ambiguity. |

---

## 3. Immediate Rollback Procedure

If any anomaly, schema drift, or instability is observed in production:

### Step 1: Immediate Environment Variable Rollback
Disable the fast path in the running shell or environment:
```bash
export CBM_SQLITE_READ_ENABLED=false
export CBM_SQLITE_SHADOW_ENABLED=false
```

### Step 2: Restart Pi Lite MCP Server
```bash
bash pi_lite_restart.sh
```

### Verification
Run `inspect_file` or check `pi_lite.log`. System will log:
```
Using default CBM CLI path for inspect_file
```
No git reverts or code modifications are required for an instant rollback.

---

## 4. SQLite Database Lifecycle & WAL Replacement Protocol

### The WAL Sidecar Risk
In SQLite WAL mode (`PRAGMA journal_mode=WAL;`), database state spans the main database file (`.db`), the write-ahead log (`.db-wal`), and the shared memory index (`.db-shm`).
* **Hazard**: Replacing only the main database file while stale `-wal` or `-shm` sidecars remain causes SQLite to apply old WAL frames to the new database, resulting in stale data reads, schema mismatch errors, or data corruption.
* **Governed Solution**: Always use `safe_replace_database(new_db_path, target_db_path)` from `mcp_server.cbm_sqlite`:
  1. Truncates and checkpoints any WAL in the source database.
  2. Atomically replaces the main database file via `os.replace`.
  3. Unlinks any lingering target `-wal` and `-shm` sidecars belonging to the old generation.

---

## 5. Performance & Concurrency Benchmarks

Measured on 50 representative repository files across `listing_engine` (57.31 MB database, 72,970 edges):

### Head-to-Head Latency Comparison

| Tool / Layer | Metric | CBM CLI Baseline | SQLite Fast Path | Speedup Multiplier |
|---|---|---|---|:---:|
| **`inspect_file` (MCP)** | p50 / p95 / p99 | 115.92 ms / 207.55 ms / 214.66 ms | 10.91 ms / 13.78 ms / 22.95 ms | **10.63x faster** |
| **`analyze_file_impact` (MCP)** | p50 / p95 / p99 | 214.31 ms / 278.60 ms / 307.06 ms | 13.65 ms / 26.93 ms / 31.46 ms | **15.70x faster** |
| **Pure SQLite Execution** | p50 / p95 / p99 | N/A (Subprocess ~95ms) | 0.62 ms / 2.87 ms / 10.15 ms | **>150x faster** |
| **Queue-Wait Latency** | p50 / p95 / max | N/A (Async subprocess) | 0.06 ms / 0.17 ms / 0.42 ms | Sub-millisecond queue wait |

### Concurrency & Saturation Telemetry
* **32 Concurrent Coroutines (320 requests)**: Completed in 2.91s (~110 req/s throughput).
* **Active Workers**: Peak 4/4 (strictly bounded). Zero hung tasks, zero deadlocks.
* **Peak WAL Size During Active Indexing**: 321.91 KB. PASSIVE checkpoint returns `busy=0` (completely unblocked by readers).

