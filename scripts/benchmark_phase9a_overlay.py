"""
Phase 9A Benchmark: WorkingTreeOverlay Async Execution & Latency Profiling

Profiles:
1. Git subprocess time (OS overhead)
2. AST extraction time (working-tree analysis cost)
3. Overlay total time (actual overlay contribution)
4. SQLite execution time (graph query performance)
5. Complete MCP request (user-visible latency)
6. Event-loop lag during concurrent requests (confirm responsiveness improvement)
"""

import asyncio
import json
import os
import sys
import time
from pathlib import Path

# Set environment for benchmark
os.environ["CBM_SQLITE_READ_ENABLED"] = "false"
os.environ["CBM_SQLITE_SHADOW_ENABLED"] = "true"
target_ws = "/home/kuldeep/Desktop/code/listing_engine"
os.environ["PI_LITE_ROOT"] = target_ws

home = Path(__file__).resolve().parents[1]
if str(home) not in sys.path:
    sys.path.insert(0, str(home))

from mcp_server.cbm_client import CBMClient
from mcp_server.working_tree_overlay import WorkingTreeOverlay

SAMPLE_FILES = [
    "catalog/regulatory/fast_intake.py",
    "catalog/listing/resolver.py",
    "catalog/regulatory/ingest.py",
    "catalog/domain_lite/models.py",
    "catalog/domain_lite/drift.py",
    "catalog/domain_lite/pipeline.py",
    "catalog/domain_lite/governance.py",
    "tests/test_audit_independent_verification.py",
    "tests/test_audit_p0_remediation.py",
    "tests/test_channel_existence_gate.py",
    "tests/test_content_generator.py",
    "catalog/regulatory/claim_firewall.py",
    "catalog/regulatory/list_flow.py",
    "catalog/regulatory/evidence_audit.py",
    "catalog/exporters/woocommerce_cli.py",
]


async def run_benchmark():
    client = CBMClient()
    overlay = WorkingTreeOverlay(target_ws)

    print("=" * 70)
    print("PHASE 9A WORKING-TREE OVERLAY BENCHMARK")
    print("Target Workspace:", target_ws)
    print("=" * 70)

    # --------------------------------------------------------------------------
    # 1. Overlay Component-Level Breakdown (Sequential - 30 runs)
    # --------------------------------------------------------------------------
    git_times = []
    ast_times = []
    overlay_totals = []

    for file_path in SAMPLE_FILES * 2:
        res = await overlay.get_effective_file_analysis_async(file_path)
        timings = res.get("_timings", {})
        git_times.append(timings.get("git_status_ms", 0.0))
        ast_times.append(timings.get("ast_ms", 0.0))
        overlay_totals.append(timings.get("overlay_ms", 0.0))

    # --------------------------------------------------------------------------
    # 2. End-to-End inspect_file Calls (Shadow Mode - 30 runs)
    # --------------------------------------------------------------------------
    mcp_totals = []
    sqlite_execs = []

    for file_path in SAMPLE_FILES * 2:
        t0 = time.perf_counter()
        res = await client.execute("inspect_file", {"path": file_path, "target_workspace": target_ws})
        tot = (time.perf_counter() - t0) * 1000.0
        mcp_totals.append(tot)
        timings = res.get("_timings", {})
        sqlite_execs.append(timings.get("sqlite_exec_ms", 0.0))

    # --------------------------------------------------------------------------
    # 3. Concurrent Event Loop Lag Profiling (16 Concurrent Requests)
    # --------------------------------------------------------------------------
    lags = []
    stop_heartbeat = asyncio.Event()

    async def heartbeat():
        while not stop_heartbeat.is_set():
            t = time.perf_counter()
            await asyncio.sleep(0.001)
            lag = (time.perf_counter() - t - 0.001) * 1000.0
            lags.append(lag)

    hb_task = asyncio.create_task(heartbeat())

    tasks = [
        client.execute("inspect_file", {"path": f, "target_workspace": target_ws})
        for f in SAMPLE_FILES
    ]
    await asyncio.gather(*tasks)

    stop_heartbeat.set()
    await hb_task

    def stats(arr):
        if not arr:
            return {"avg": 0.0, "p50": 0.0, "p95": 0.0, "p99": 0.0, "max": 0.0}
        s = sorted(arr)
        n = len(s)
        def pct(p):
            idx = int(round((p / 100.0) * (n - 1)))
            return round(s[idx], 2)
        return {
            "avg": round(sum(s) / n, 2),
            "p50": pct(50),
            "p95": pct(95),
            "p99": pct(99),
            "max": round(max(s), 2),
        }

    report = {
        "git_subprocess_ms": stats(git_times),
        "ast_extraction_ms": stats(ast_times),
        "overlay_total_ms": stats(overlay_totals),
        "sqlite_exec_ms": stats(sqlite_execs),
        "mcp_request_total_ms": stats(mcp_totals),
        "event_loop_lag_ms": stats(lags),
    }

    print("\nBenchmark Results Summary:")
    print(json.dumps(report, indent=2))
    return report


if __name__ == "__main__":
    asyncio.run(run_benchmark())
