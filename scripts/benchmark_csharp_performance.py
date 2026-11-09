#!/usr/bin/env python3
"""scripts/benchmark_csharp_performance.py: Benchmarking cold/warm latency and peak RSS for C#."""
from __future__ import annotations

import json
import os
import resource
import statistics
import subprocess
import sys
import time
from pathlib import Path

WORKER_CODE = """
import asyncio
import gc
import json
import os
import resource
import statistics
import sys
import time

repo_root = sys.argv[1]
ws = sys.argv[2]
files = json.loads(sys.argv[3])
symbols = json.loads(sys.argv[4])
iterations = int(sys.argv[5])

if repo_root in sys.path:
    sys.path.remove(repo_root)
sys.path.insert(0, repo_root)

for mod in list(sys.modules.keys()):
    if mod.startswith("mcp_server"):
        del sys.modules[mod]

from mcp_server.impact.engine import UnifiedImpactEngine
from mcp_server.impact.models import UnifiedImpactQuery
from mcp_server.impact.providers.code import _AST_CACHE
from mcp_server.topology.cache import get_cache_for_root

async def run():
    gc.collect()
    _AST_CACHE.clear()
    if os.path.exists(ws):
        get_cache_for_root(ws).clear()
    engine_cold = UnifiedImpactEngine()
    q_cold = UnifiedImpactQuery(
        files=files,
        symbols=symbols,
        workspace_root=ws,
        include_db=False,
        include_topology=False,
        include_docs=False,
    )
    t0 = time.perf_counter()
    rep_cold = await engine_cold.analyze(q_cold)
    cold_ms = (time.perf_counter() - t0) * 1000.0

    warm_engine = UnifiedImpactEngine()
    warm_times = []
    last_rep_dict = None
    for _ in range(iterations):
        q_warm = UnifiedImpactQuery(
            files=files,
            symbols=symbols,
            workspace_root=ws,
            include_db=False,
            include_topology=False,
            include_docs=False,
        )
        t0 = time.perf_counter()
        rep_warm = await warm_engine.analyze(q_warm)
        warm_times.append((time.perf_counter() - t0) * 1000.0)
        last_rep_dict = rep_warm.to_dict()

    sorted_warm = sorted(warm_times)
    p50 = statistics.median(sorted_warm)
    p95 = sorted_warm[int(len(sorted_warm) * 0.95)] if len(sorted_warm) > 1 else sorted_warm[0]
    peak_rss_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss

    res = {
        "cold_latency_ms": round(cold_ms, 2),
        "warm_p50_ms": round(p50, 2),
        "warm_p95_ms": round(p95, 2),
        "peak_rss_kb": peak_rss_kb,
        "peak_rss_mb": round(peak_rss_kb / 1024.0, 2),
        "files_scanned": last_rep_dict.get("meta", {}).get("files_scanned", 0),
        "graph_edges": len(last_rep_dict.get("graph_edges", []) or []),
    }
    print(json.dumps(res))

asyncio.run(run())
"""

def main():
    repo_root = str(Path(__file__).resolve().parent.parent)
    queries = {
        "csharp_dev": {
            "name": "C# Dev Fixture (OrderService)",
            "workspace": str(Path(repo_root) / "tests/fixtures/phase11/csharp"),
            "files": ["Services/OrderService.cs"],
            "symbols": ["ProcessOrder"],
        },
        "csharp_transfer": {
            "name": "C# Transfer Fixture (InventoryService)",
            "workspace": str(Path(repo_root) / "tests/fixtures/phase11_transfer/csharp"),
            "files": ["Services/InventoryService.cs"],
            "symbols": ["ReserveStock"],
        },
        "csharp_holdout": {
            "name": "C# Holdout Fixture (BillingService)",
            "workspace": str(Path(repo_root) / "tests/fixtures/phase11_semantic_holdout/csharp"),
            "files": ["Services/BillingService.cs"],
            "symbols": ["ProcessInvoice"],
        },
        "csharp_blind": {
            "name": "C# Blind Generalization (FlightNav)",
            "workspace": str(Path(repo_root) / "tests/fixtures/phase11_blind_generalization/csharp"),
            "files": ["Services/FlightNavigationService.cs"],
            "symbols": ["PlotCourse"],
        },
    }

    results = {}
    print(f"{'FIXTURE':<35} | {'COLD (ms)':<10} | {'WARM p50 (ms)':<14} | {'WARM p95 (ms)':<14} | {'PEAK RSS (MB)':<12} | {'EDGES':<6}")
    print("-" * 100)

    for k, q in queries.items():
        cmd = [
            sys.executable,
            "-c",
            WORKER_CODE,
            repo_root,
            q["workspace"],
            json.dumps(q["files"]),
            json.dumps(q["symbols"]),
            "10",
        ]
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if p.returncode != 0:
            print(f"Error benchmarking {k}: {p.stderr}")
            continue
        last_line = [l for l in p.stdout.strip().split("\n") if l][-1]
        data = json.loads(last_line)
        results[k] = data
        print(f"{q['name']:<35} | {data['cold_latency_ms']:<10} | {data['warm_p50_ms']:<14} | {data['warm_p95_ms']:<14} | {data['peak_rss_mb']:<12} | {data['graph_edges']:<6}")

    out_file = Path(repo_root) / "docs/architecture/phase11/phase11c9_csharp_benchmark.json"
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"\nSaved benchmark results to {out_file}")

if __name__ == "__main__":
    main()
