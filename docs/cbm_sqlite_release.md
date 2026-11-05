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
CBM_SQLITE_READ_ENABLED=true      # Authoritative SQLite fast-path with CLI fallback (GA Default)
CBM_SQLITE_SHADOW_ENABLED=false   # Authoritative CLI with background SQLite shadow comparison
```

### Supported Combinations

| `CBM_SQLITE_READ_ENABLED` | `CBM_SQLITE_SHADOW_ENABLED` | Operating Mode | Description |
|:---:|:---:|---|---|
| **`true` (GA default)** | **`false` (default)** | **Authoritative Fast Path** | Default production state. SQLite executes authoritatively (p50: ~11–13 ms). On any error, transparently falls back to CBM CLI. |
| `false` | `false` | **CLI Baseline** | Opt-out / rollback mode. All queries route to CBM CLI subprocesses. SQLite adapter is completely idle. |
| `false` | `true` | **Shadow Mode** | CLI executes authoritatively; SQLite executes in parallel to verify 100% semantic parity. Divergences are logged to `ShadowLedger`. |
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

## 4. SQLite Database Lifecycle & Zero-Downtime Generation Architecture

### A. Preferred Architecture: Generation-Specific Paths (`switch_generation`)
In SQLite WAL mode (`PRAGMA journal_mode=WAL;`), database state spans three tightly coupled files:
the main database (`.db`), the write-ahead log (`.db-wal`), and the shared memory index (`.db-shm`).

Attempting to delete sidecars from an active database while connections are running can cause race conditions and database locks. Therefore, **generation-specific database paths with atomic pointer swaps** are the preferred replacement architecture:

```
Active Generation:    canonical.db ───────────────► database.gen1.db (with .gen1.db-wal, .gen1.db-shm)
                      (Existing readers execute on Gen 1 undisturbed)

Prepare Gen 2:        database.gen2.db created independently
                      (Index, checkpoint to TRUNCATE, validate schema)

Atomic Switch:        canonical.db ──(os.replace)──► database.gen2.db (with .gen2.db-wal, .gen2.db-shm)
                      (New connections attach to Gen 2; existing Gen 1 readers finish cleanly)

Retire Gen 1:         retire_generation(database.gen1.db)
                      (Called after active readers complete)
```

**Governed API**:
* `prepare_generation_path(base_path, generation_id)`: Generates generation-specific path `base.gen_{id}.db`.
* `switch_generation(canonical_pointer_path, new_generation_db)`: Validates `PRAGMA wal_checkpoint(TRUNCATE)` without locks, and performs atomic symlink swap via `os.replace`.
* `retire_generation(old_gen_path)`: Cleans up obsolete generation and its sidecars once readers have completed.

### B. In-Place Replacement Protocol (`safe_replace_database`)
If in-place database replacement must be performed, `safe_replace_database()` enforces strict lifecycle coordination:
1. **Source Checkpoint**: Runs `PRAGMA wal_checkpoint(TRUNCATE);` on source. If blocked or incomplete (`busy=1`), replacement is **safely aborted** with `DatabaseBusyError`.
2. **Target Checkpoint**: If target exists, runs `PRAGMA wal_checkpoint(TRUNCATE);` on target. If active connections block the checkpoint (`busy=1`), replacement is **safely aborted**.
3. **Adapter Drain**: If an adapter instance is passed, waits for active workers (`_active_workers == 0`) and pending queue (`_pending_jobs == 0`) to drain before proceeding.
4. **Atomic Swap**: Atomically replaces main database file via `os.replace`.
5. **Clean Sidecars**: Unlinks lingering target `-wal` and `-shm` sidecars only after verified checkpoint truncation.

---

## 5. Performance & Concurrency Telemetry

### Timing Metric Boundaries
To prevent mixing different performance boundaries, all latency telemetry uses strict explicit naming:
* `queue_wait_ms`: Time a request spends waiting in the thread pool queue before a worker thread begins execution.
* `sqlite_exec_ms`: Pure SQLite execution time inside the worker thread (B-tree lookup + index join).
* `adapter_total_ms`: `queue_wait_ms + sqlite_exec_ms` (total time spent in the SQLite adapter).
* `overlay_ms`: Duration of `WorkingTreeOverlay` executing `git status --porcelain` and AST parsing.
* `mcp_request_total_ms`: Total end-to-end MCP request time (`adapter_total_ms + overlay_ms` + response serialization).

### Queue-Wait Latency Distinction Explained
* **Under Burst Saturation (32 concurrent coroutines)**: 32 coroutines submit requests simultaneously to 4 executor workers. 4 workers are saturated immediately; the remaining 28 requests queue in memory. Measured queue wait: p50 = **1.31 ms**, p95 = **17.58 ms**, max = **28.25 ms**.
* **Under Sequential Workload (50-file benchmark)**: Requests run sequentially across the 50 files. Because each query completes before the next is dispatched, an executor thread is always immediately idle. Measured queue wait: p50 = **0.06 ms**, p95 = **0.17 ms**, max = **0.42 ms**.

### Head-to-Head Latency Comparison (50 Representative Files)

| Tool / Layer | Metric | CBM CLI Baseline | SQLite Fast Path | Speedup Multiplier |
|---|---|---|---|:---:|
| **`inspect_file` (MCP Total)** | p50 / p95 / p99 | 115.92 ms / 207.55 ms / 214.66 ms | 10.91 ms / 13.78 ms / 22.95 ms | **10.63x faster** |
| **`analyze_file_impact` (MCP Total)** | p50 / p95 / p99 | 214.31 ms / 278.60 ms / 307.06 ms | 13.65 ms / 26.93 ms / 31.46 ms | **15.70x faster** |
| **Pure SQLite Execution (`sqlite_exec_ms`)** | p50 / p95 / p99 | N/A (Subprocess ~95ms) | 0.62 ms / 2.87 ms / 10.15 ms | **>150x faster** |
| **Queue-Wait Latency (`queue_wait_ms`)** | p50 / p95 / max | N/A (Async subprocess) | 0.06 ms / 0.17 ms / 0.42 ms | Negligible wait |
| **Overlay Processing (`overlay_ms`)** | p50 / p95 / p99 | ~10.5 ms | ~10.5 ms | Authority preserved |

### Concurrency & Saturation Telemetry
* **32 Concurrent Coroutines (320 requests)**: Completed in 2.91s (~110 req/s throughput).
* **Active Workers**: Peak 4/4 (strictly bounded). Zero hung tasks, zero deadlocks.
* **Peak WAL Size During Active Indexing**: 321.91 KB. PASSIVE checkpoint returns `busy=0` (completely unblocked by readers).

