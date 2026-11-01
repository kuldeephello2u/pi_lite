"""
Phase 6: Final Head-to-Head Comparative Benchmark (CLI vs SQLite).

Measures pure query latency and end-to-end MCP latency across 50 representative
repository files with identical warm-up and workloads.
"""

import asyncio
from pathlib import Path
import time
import pytest

from mcp_server.cbm_client import CBMClient
from tests.test_cbm_sqlite_soak import REPRESENTATIVE_50_FILES, WS, PROJECT_ID, DB_PATH

pytestmark = pytest.mark.skipif(not DB_PATH.exists(), reason="Live CBM database required for benchmarking")


@pytest.mark.asyncio
async def test_head_to_head_cli_vs_sqlite_benchmark():
    """
    Executes identical 50-file workloads across both CLI and SQLite fast path:
    1. inspect_file (Pure Query & End-to-End MCP)
    2. analyze_file_impact (Pure Query & End-to-End MCP)
    Outputs p50, p95, p99, and speedup multipliers.
    """
    client = CBMClient()

    # Step 1: Warm-up (5 files)
    for f in REPRESENTATIVE_50_FILES[:5]:
        await client.execute("inspect_file", {"path": f, "workspace": WS}, use_sqlite=False)
        await client.execute("inspect_file", {"path": f, "workspace": WS}, use_sqlite=True)

    # Step 2: Benchmark CLI Path
    cli_inspect_e2e = []
    cli_impact_e2e = []

    for f in REPRESENTATIVE_50_FILES:
        t0 = time.perf_counter()
        res = await client.execute("inspect_file", {"path": f, "workspace": WS}, use_sqlite=False)
        cli_inspect_e2e.append((time.perf_counter() - t0) * 1000.0)
        assert res is not None

        t0 = time.perf_counter()
        res_imp = await client.execute("analyze_file_impact", {"file_path": f, "workspace": WS}, use_sqlite=False)
        cli_impact_e2e.append((time.perf_counter() - t0) * 1000.0)
        assert res_imp is not None

    # Step 3: Benchmark SQLite Fast Path
    client.sqlite_adapter.reset_telemetry()
    sql_inspect_e2e = []
    sql_impact_e2e = []

    for f in REPRESENTATIVE_50_FILES:
        t0 = time.perf_counter()
        res = await client.execute("inspect_file", {"path": f, "workspace": WS}, use_sqlite=True)
        sql_inspect_e2e.append((time.perf_counter() - t0) * 1000.0)
        assert res is not None

        t0 = time.perf_counter()
        res_imp = await client.execute("analyze_file_impact", {"file_path": f, "workspace": WS}, use_sqlite=True)
        sql_impact_e2e.append((time.perf_counter() - t0) * 1000.0)
        assert res_imp is not None

    sql_telemetry = client.sqlite_adapter.get_telemetry_snapshot()

    def calc_p(arr):
        s = sorted(arr)
        n = len(s)
        return {
            "p50": round(s[int(n * 0.50)], 2),
            "p95": round(s[int(n * 0.95)], 2),
            "p99": round(s[int(n * 0.99)], 2),
        }

    cli_insp_stats = calc_p(cli_inspect_e2e)
    cli_imp_stats = calc_p(cli_impact_e2e)
    sql_insp_stats = calc_p(sql_inspect_e2e)
    sql_imp_stats = calc_p(sql_impact_e2e)

    print("\n================== Phase 6 Head-to-Head Benchmark ==================")
    print("Workload: 50 representative files, sequential execution with warm-up")
    print("--------------------------------------------------------------------")
    print(f"inspect_file (End-to-End MCP):")
    print(f"  CLI Path    : p50={cli_insp_stats['p50']}ms, p95={cli_insp_stats['p95']}ms, p99={cli_insp_stats['p99']}ms")
    print(f"  SQLite Path : p50={sql_insp_stats['p50']}ms, p95={sql_insp_stats['p95']}ms, p99={sql_insp_stats['p99']}ms")
    speedup_insp = cli_insp_stats['p50'] / max(0.01, sql_insp_stats['p50'])
    print(f"  E2E Speedup : {speedup_insp:.2f}x faster (p50)")
    print("--------------------------------------------------------------------")
    print(f"analyze_file_impact (End-to-End MCP):")
    print(f"  CLI Path    : p50={cli_imp_stats['p50']}ms, p95={cli_imp_stats['p95']}ms, p99={cli_imp_stats['p99']}ms")
    print(f"  SQLite Path : p50={sql_imp_stats['p50']}ms, p95={sql_imp_stats['p95']}ms, p99={sql_imp_stats['p99']}ms")
    speedup_imp = cli_imp_stats['p50'] / max(0.01, sql_imp_stats['p50'])
    print(f"  E2E Speedup : {speedup_imp:.2f}x faster (p50)")
    print("--------------------------------------------------------------------")
    print(f"Pure SQLite Database Execution (Off-Loop Thread Worker):")
    print(f"  SQLite Exec (sqlite_exec_ms) : p50={sql_telemetry['sqlite_exec_ms']['p50']}ms, p95={sql_telemetry['sqlite_exec_ms']['p95']}ms, p99={sql_telemetry['sqlite_exec_ms']['p99']}ms")
    print(f"  Queue Wait (queue_wait_ms)   : p50={sql_telemetry['queue_wait_ms']['p50']}ms, p95={sql_telemetry['queue_wait_ms']['p95']}ms, max={sql_telemetry['queue_wait_ms']['max']}ms")
    print(f"  Adapter Total (adapter_total): p50={sql_telemetry['adapter_total_ms']['p50']}ms, p95={sql_telemetry['adapter_total_ms']['p95']}ms, max={sql_telemetry['adapter_total_ms']['max']}ms")
    print("====================================================================")

    assert speedup_insp >= 2.0
    assert speedup_imp >= 2.0
    client.sqlite_adapter.close()

