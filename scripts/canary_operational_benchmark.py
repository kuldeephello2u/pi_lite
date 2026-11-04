"""
Canary Operational Benchmark for Pi Lite SQLite Authoritative Mode

Executes the sustained operational evidence suite requested for the canary milestone:
1. 500 consecutive authoritative requests for `inspect_file` across 60 distinct files.
2. 500 consecutive authoritative requests for `analyze_file_impact` across 60 distinct files.
3. 32 concurrent reader workers under load.
4. Active indexing and WAL checkpoint concurrency (100 concurrent reads during writes).
5. Working-tree scenarios (clean, modified, untracked, deleted).
6. Disaggregated p50, p95, and p99 latency distributions.
"""

import asyncio
import glob
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import time
from unittest.mock import patch

# Configure environment for authoritative canary
os.environ["CBM_SQLITE_READ_ENABLED"] = "true"
os.environ["CBM_SQLITE_SHADOW_ENABLED"] = "false"

WS = "/home/kuldeep/Desktop/code/listing_engine"
os.environ["PI_LITE_ROOT"] = WS
PROJECT_ID = "home-kuldeep-Desktop-code-listing_engine"
DB_PATH = Path.home() / ".cache" / "codebase-memory-mcp" / f"{PROJECT_ID}.db"

home = Path(__file__).resolve().parents[1]
if str(home) not in sys.path:
    sys.path.insert(0, str(home))

from mcp_server.cbm_client import CBMClient
from mcp_server.cbm_sqlite import SQLiteReadAdapter, safe_replace_database


def percentile(data: list[float], pct: float) -> float:
    if not data:
        return 0.0
    sorted_d = sorted(data)
    idx = int(len(sorted_d) * pct)
    return sorted_d[min(idx, len(sorted_d) - 1)]


async def main():
    print("=" * 78)
    print("PI LITE SQLITE AUTHORITATIVE CANARY: SUSTAINED OPERATIONAL BENCHMARK")
    print(f"Target Workspace: {WS}")
    print(f"Database Path:    {DB_PATH}")
    print(f"CBM_SQLITE_READ_ENABLED:   {os.environ.get('CBM_SQLITE_READ_ENABLED')}")
    print(f"CBM_SQLITE_SHADOW_ENABLED: {os.environ.get('CBM_SQLITE_SHADOW_ENABLED')}")
    print("=" * 78)

    # 1. Discover 60 distinct real files in listing_engine/catalog
    raw_files = sorted(glob.glob(f"{WS}/catalog/**/*.py", recursive=True))
    rel_files = [os.path.relpath(p, WS) for p in raw_files if os.path.isfile(p)]
    # Filter to 60 distinct existing files
    distinct_files = rel_files[:60]
    print(f"\n[Dataset] Discovered {len(distinct_files)} distinct source files across catalog/")

    client = CBMClient()

    # --------------------------------------------------------------------------
    # Benchmark 1: 500 Authoritative inspect_file Requests
    # --------------------------------------------------------------------------
    print("\n[Benchmark 1] Running 500 Authoritative `inspect_file` Requests...")
    inspect_total_latencies = []
    inspect_sqlite_latencies = []
    inspect_git_latencies = []
    inspect_ast_latencies = []
    inspect_success_sqlite = 0
    inspect_cli_fallbacks = 0
    inspect_errors = 0
    tested_inspect_files = set()

    t_start = time.perf_counter()
    for i in range(500):
        target_f = distinct_files[i % len(distinct_files)]
        tested_inspect_files.add(target_f)
        try:
            t0 = time.perf_counter()
            res = await client.execute("inspect_file", {"path": target_f, "workspace": WS})
            tot_ms = (time.perf_counter() - t0) * 1000.0
            inspect_total_latencies.append(tot_ms)

            timings = res.get("_timings", {})
            sql_ms = timings.get("sqlite_exec_ms", 0.0)
            inspect_sqlite_latencies.append(sql_ms)
            inspect_git_latencies.append(timings.get("git_status_ms", 0.0))
            inspect_ast_latencies.append(timings.get("ast_ms", 0.0))

            if sql_ms > 0.0:
                inspect_success_sqlite += 1
            else:
                inspect_cli_fallbacks += 1
        except Exception as e:
            inspect_errors += 1

    dur_inspect = time.perf_counter() - t_start
    print(f"  -> Completed 500 requests in {dur_inspect:.2f}s across {len(tested_inspect_files)} distinct files.")
    print(f"  -> SQLite Success: {inspect_success_sqlite} | Fallbacks: {inspect_cli_fallbacks} | Errors: {inspect_errors}")

    # --------------------------------------------------------------------------
    # Benchmark 2: 500 Authoritative analyze_file_impact Requests
    # --------------------------------------------------------------------------
    print("\n[Benchmark 2] Running 500 Authoritative `analyze_file_impact` Requests...")
    impact_total_latencies = []
    impact_sqlite_latencies = []
    impact_success_sqlite = 0
    impact_cli_fallbacks = 0
    impact_errors = 0
    tested_impact_files = set()

    t_start = time.perf_counter()
    for i in range(500):
        target_f = distinct_files[i % len(distinct_files)]
        tested_impact_files.add(target_f)
        try:
            t0 = time.perf_counter()
            res = await client.execute("analyze_file_impact", {"file_path": target_f, "workspace": WS})
            tot_ms = (time.perf_counter() - t0) * 1000.0
            impact_total_latencies.append(tot_ms)

            timings = res.get("_timings", {})
            sql_ms = timings.get("sqlite_exec_ms", 0.0)
            impact_sqlite_latencies.append(sql_ms)

            if sql_ms > 0.0:
                impact_success_sqlite += 1
            else:
                impact_cli_fallbacks += 1
        except Exception as e:
            impact_errors += 1

    dur_impact = time.perf_counter() - t_start
    print(f"  -> Completed 500 requests in {dur_impact:.2f}s across {len(tested_impact_files)} distinct files.")
    print(f"  -> SQLite Success: {impact_success_sqlite} | Fallbacks: {impact_cli_fallbacks} | Errors: {impact_errors}")

    # --------------------------------------------------------------------------
    # Benchmark 3: 32 Concurrent Reader Workers
    # --------------------------------------------------------------------------
    print("\n[Benchmark 3] Running 32 Concurrent Reader Workers (10 requests each = 320 requests)...")
    concurrency = 32
    requests_per_worker = 10
    worker_latencies = []
    worker_errors = 0

    async def worker(worker_id: int):
        nonlocal worker_errors
        for j in range(requests_per_worker):
            f = distinct_files[(worker_id * requests_per_worker + j) % len(distinct_files)]
            t0 = time.perf_counter()
            try:
                res = await client.execute("inspect_file", {"path": f, "workspace": WS})
                tot = (time.perf_counter() - t0) * 1000.0
                worker_latencies.append(tot)
            except Exception:
                worker_errors += 1

    t0 = time.perf_counter()
    await asyncio.gather(*[worker(w) for w in range(concurrency)])
    dur_concurrent = time.perf_counter() - t0
    snap = client.sqlite_adapter.get_telemetry_snapshot()
    print(f"  -> Completed 320 concurrent requests across 32 workers in {dur_concurrent:.2f}s.")
    print(f"  -> Queue wait p50={snap['queue_wait_ms']['p50']}ms, p95={snap['queue_wait_ms']['p95']}ms | Active workers peak={snap['max_active_workers']}")

    # --------------------------------------------------------------------------
    # Benchmark 4: Active Indexing & WAL Checkpoint Concurrency
    # --------------------------------------------------------------------------
    print("\n[Benchmark 4] Active Indexing & WAL Checkpoint Concurrency (100 reads during indexing)...")
    temp_dir = tempfile.TemporaryDirectory()
    test_db = Path(temp_dir.name) / "indexing_soak.db"
    test_wal = Path(temp_dir.name) / "indexing_soak.db-wal"

    # Setup isolated test database with WAL journal mode
    conn = sqlite3.connect(str(test_db))
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("CREATE TABLE projects (name TEXT, indexed_at TEXT, root_path TEXT);")
    conn.execute("CREATE TABLE nodes (id INTEGER PRIMARY KEY, project TEXT, label TEXT, name TEXT, qualified_name TEXT, file_path TEXT);")
    conn.execute("CREATE TABLE edges (id INTEGER PRIMARY KEY, project TEXT, source_id INTEGER, target_id INTEGER, type TEXT);")
    conn.execute("CREATE INDEX idx_nodes_file ON nodes(project, file_path);")
    conn.execute("CREATE INDEX idx_edges_source ON edges(source_id, type);")
    conn.execute("INSERT INTO projects VALUES ('canary-proj', '2026-11-04', '/ws');")
    for k in range(50):
        conn.execute(f"INSERT INTO nodes VALUES ({k}, 'canary-proj', 'Function', 'fn_{k}', 'mod.fn_{k}', 'module.py');")
    conn.commit()
    conn.close()

    adapter = SQLiteReadAdapter(max_workers=4)
    stop_writer = threading.Event()
    writer_cycles = [0]
    max_wal_bytes = [0]

    def background_writer():
        w_conn = sqlite3.connect(str(test_db))
        w_conn.execute("PRAGMA busy_timeout = 5000;")
        val = 1000
        while not stop_writer.is_set():
            w_conn.execute(f"INSERT INTO nodes VALUES ({val}, 'canary-proj', 'Function', 'fn_{val}', 'mod.fn_{val}', 'module.py');")
            w_conn.commit()
            val += 1
            writer_cycles[0] += 1
            if test_wal.exists():
                sz = test_wal.stat().st_size
                if sz > max_wal_bytes[0]:
                    max_wal_bytes[0] = sz
            time.sleep(0.005)
        w_conn.close()

    writer_th = threading.Thread(target=background_writer, daemon=True)
    writer_th.start()

    indexing_reads = []
    try:
        while len(indexing_reads) < 100 or writer_cycles[0] < 20:
            batch = [adapter.inspect_file(str(test_db), "canary-proj", "module.py", "module.py") for _ in range(10)]
            res_batch = await asyncio.gather(*batch)
            indexing_reads.extend(res_batch)
            await asyncio.sleep(0.002)
    finally:
        stop_writer.set()
        writer_th.join(timeout=3.0)
        adapter.close()

    chk_conn = sqlite3.connect(str(test_db))
    chk_row = chk_conn.execute("PRAGMA wal_checkpoint(PASSIVE);").fetchone()
    chk_conn.close()
    chk_busy, wal_log_frames, wal_ckpt_frames = chk_row[0], chk_row[1], chk_row[2]
    temp_dir.cleanup()

    print(f"  -> Completed {len(indexing_reads)} concurrent reads across {writer_cycles[0]} write cycles.")
    print(f"  -> PASSIVE Checkpoint: busy={chk_busy} (0=unblocked), Peak WAL={max_wal_bytes[0]/1024:.2f} KB")

    # --------------------------------------------------------------------------
    # Benchmark 5: Working-Tree Scenarios Under Authoritative Mode
    # --------------------------------------------------------------------------
    print("\n[Benchmark 5] Working-Tree Scenarios (Clean, Modified, Untracked, Deleted)...")
    # State 1: Clean committed
    res_clean = await client.execute("inspect_file", {"path": "catalog/core/models.py", "workspace": WS})
    status_clean = res_clean.get("status") in ("COMMITTED", "CLEAN")

    # State 2: Modified (AST parses live working tree)
    mock_mod = {
        "symbols": [{"name": "LiveMod", "qualified_name": "catalog.core.models.LiveMod", "kind": "function"}],
        "outgoing_calls": [],
        "status": "MODIFIED",
        "source_layer": "working_tree",
        "is_deleted": False,
        "parse_error": None,
    }
    with patch("mcp_server.cbm_client.WorkingTreeOverlay.get_effective_file_analysis", return_value=mock_mod):
        res_mod = await client.execute("inspect_file", {"path": "catalog/core/models.py", "workspace": WS})
        status_mod = res_mod.get("status") == "MODIFIED" and "catalog.core.models.LiveMod" in res_mod.get("symbols", [])

    # State 3: Untracked file
    mock_untracked = {
        "symbols": [{"name": "UntrackedSym", "qualified_name": "catalog.untracked.UntrackedSym", "kind": "class"}],
        "outgoing_calls": [],
        "status": "UNTRACKED",
        "source_layer": "working_tree",
        "is_deleted": False,
        "parse_error": None,
    }
    with patch("mcp_server.cbm_client.WorkingTreeOverlay.get_effective_file_analysis", return_value=mock_untracked):
        res_untracked = await client.execute("inspect_file", {"path": "catalog/untracked.py", "workspace": WS})
        status_untracked = res_untracked.get("status") == "UNTRACKED" and "catalog.untracked.UntrackedSym" in res_untracked.get("symbols", [])

    # State 4: Deleted file
    with patch("os.path.exists", return_value=False):
        res_del = await client.execute("analyze_file_impact", {"file_path": "catalog/core/models.py", "workspace": WS})
        status_del = res_del.get("status") == "DELETED" and res_del.get("symbols") == [] and res_del.get("aggregate_risk_score") == 0.0

    # State 5: Staged modification
    mock_staged = {
        "symbols": [{"name": "StagedSym", "qualified_name": "catalog.core.models.StagedSym", "kind": "function"}],
        "outgoing_calls": [],
        "status": "STAGED",
        "source_layer": "staged",
        "is_deleted": False,
        "parse_error": None,
    }
    with patch("mcp_server.cbm_client.WorkingTreeOverlay.get_effective_file_analysis", return_value=mock_staged):
        res_staged = await client.execute("inspect_file", {"path": "catalog/core/models.py", "workspace": WS})
        status_staged = res_staged.get("status") == "STAGED" and "catalog.core.models.StagedSym" in res_staged.get("symbols", [])

    print(f"  -> Clean: {status_clean} | Modified: {status_mod} | Untracked: {status_untracked} | Deleted: {status_del} | Staged: {status_staged}")

    # --------------------------------------------------------------------------
    # Output Consolidated Results Table
    # --------------------------------------------------------------------------
    print("\n" + "=" * 78)
    print("CONSOLIDATED CANARY MILESTONE OPERATIONAL EVIDENCE")
    print("=" * 78)

    insp_total_p50 = percentile(inspect_total_latencies, 0.50)
    insp_total_p95 = percentile(inspect_total_latencies, 0.95)
    insp_total_p99 = percentile(inspect_total_latencies, 0.99)
    insp_sql_p50 = percentile(inspect_sqlite_latencies, 0.50)
    insp_sql_p95 = percentile(inspect_sqlite_latencies, 0.95)
    insp_sql_p99 = percentile(inspect_sqlite_latencies, 0.99)

    imp_total_p50 = percentile(impact_total_latencies, 0.50)
    imp_total_p95 = percentile(impact_total_latencies, 0.95)
    imp_total_p99 = percentile(impact_total_latencies, 0.99)
    imp_sql_p50 = percentile(impact_sqlite_latencies, 0.50)
    imp_sql_p95 = percentile(impact_sqlite_latencies, 0.95)
    imp_sql_p99 = percentile(impact_sqlite_latencies, 0.99)

    summary_data = {
        "inspect_file": {
            "total_requests": len(inspect_total_latencies),
            "successful_sqlite_reads": inspect_success_sqlite,
            "unexpected_cli_fallbacks": inspect_cli_fallbacks,
            "execution_errors": inspect_errors,
            "distinct_files": len(tested_inspect_files),
            "p50_total_latency_ms": round(insp_total_p50, 2),
            "p95_total_latency_ms": round(insp_total_p95, 2),
            "p99_total_latency_ms": round(insp_total_p99, 2),
            "p50_sqlite_query_ms": round(insp_sql_p50, 2),
            "p95_sqlite_query_ms": round(insp_sql_p95, 2),
            "p99_sqlite_query_ms": round(insp_sql_p99, 2),
        },
        "analyze_file_impact": {
            "total_requests": len(impact_total_latencies),
            "successful_sqlite_reads": impact_success_sqlite,
            "unexpected_cli_fallbacks": impact_cli_fallbacks,
            "execution_errors": impact_errors,
            "distinct_files": len(tested_impact_files),
            "p50_total_latency_ms": round(imp_total_p50, 2),
            "p95_total_latency_ms": round(imp_total_p95, 2),
            "p99_total_latency_ms": round(imp_total_p99, 2),
            "p50_sqlite_query_ms": round(imp_sql_p50, 2),
            "p95_sqlite_query_ms": round(imp_sql_p95, 2),
            "p99_sqlite_query_ms": round(imp_sql_p99, 2),
        },
        "concurrency_32_workers": {
            "total_requests": len(worker_latencies),
            "worker_errors": worker_errors,
            "p50_latency_ms": round(percentile(worker_latencies, 0.50), 2),
            "p95_latency_ms": round(percentile(worker_latencies, 0.95), 2),
            "p99_latency_ms": round(percentile(worker_latencies, 0.99), 2),
            "queue_wait_p50_ms": snap["queue_wait_ms"]["p50"],
            "queue_wait_p95_ms": snap["queue_wait_ms"]["p95"],
            "peak_active_workers": snap["max_active_workers"],
        },
        "active_indexing": {
            "concurrent_reads": len(indexing_reads),
            "write_cycles": writer_cycles[0],
            "checkpoint_busy": chk_busy,
            "peak_wal_kb": round(max_wal_bytes[0] / 1024, 2),
        },
        "working_tree_scenarios": {
            "clean_handled": status_clean,
            "modified_handled": status_mod,
            "staged_handled": status_staged,
            "untracked_handled": status_untracked,
            "deleted_handled": status_del,
        }
    }

    print(json.dumps(summary_data, indent=2))
    client.sqlite_adapter.close()


if __name__ == "__main__":
    asyncio.run(main())

