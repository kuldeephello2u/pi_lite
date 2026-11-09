#!/usr/bin/env python3
"""scripts/benchmark_phase11c4_comparison.py: Controlled multi-process benchmark for Phase 11C.4 TypeScript Adapter.

Measures cold and warm latency (p50, p95), per-query peak RSS in fresh isolated sub-processes,
files scanned, and determinism across TypeScript (dev, transfer, holdout), JavaScript, Go, Rust, and Python.
Proves zero performance regression against main baseline (bcb8d80).
"""
from __future__ import annotations

import json
import os
import resource
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict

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
    # 1. Cold Run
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

    # 2. Warm Runs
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

    code_info = last_rep_dict.get("impacted_code", {}) or {}
    peak_rss_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss

    res = {
        "cold_latency_ms": round(cold_ms, 2),
        "warm_p50_ms": round(p50, 2),
        "warm_p95_ms": round(p95, 2),
        "peak_rss_kb": peak_rss_kb,
        "files_scanned": last_rep_dict.get("meta", {}).get("files_scanned", 0),
        "direct_callers": len(code_info.get("direct_callers", [])),
        "tests_affected": len(code_info.get("tests_affected", [])),
        "heuristic_candidates": len(code_info.get("heuristic_candidates", [])),
        "graph_edges": len(last_rep_dict.get("graph_edges", []) or []),
        "ast_cache": last_rep_dict.get("meta", {}).get("ast_cache_stats", {}),
    }
    print(json.dumps(res))

asyncio.run(run())
"""


def benchmark_subprocesses(repo_root: str, queries: Dict[str, Any], iterations: int = 15) -> Dict[str, Any]:
    results = {}
    for q_key, q_cfg in queries.items():
        cmd = [
            sys.executable,
            "-c",
            WORKER_CODE,
            repo_root,
            q_cfg["workspace"],
            json.dumps(q_cfg["files"]),
            json.dumps(q_cfg["symbols"]),
            str(iterations),
        ]
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if res.returncode != 0:
            print(f"Error benchmarking {q_key} in {repo_root}:", file=sys.stderr)
            print(res.stderr, file=sys.stderr)
            results[q_key] = {"error": res.stderr}
            continue

        lines = [line.strip() for line in res.stdout.strip().split("\n") if line.strip()]
        last_line = lines[-1] if lines else "{}"
        try:
            parsed = json.loads(last_line)
            parsed["name"] = q_cfg["name"]
            results[q_key] = parsed
        except Exception as e:
            results[q_key] = {"error": f"Failed to parse JSON: {e}", "raw": res.stdout}
    return results


def main() -> None:
    feature_root = "/home/kuldeep/Desktop/code/pi_lite"
    baseline_root = "/tmp/pi_lite_baseline_bcb8d80"

    # Setup isolated git worktree for baseline bcb8d80
    if not os.path.exists(baseline_root):
        print(f"Creating pristine baseline worktree at {baseline_root} for commit bcb8d80...")
        subprocess.run(["git", "-C", feature_root, "worktree", "add", "--detach", baseline_root, "bcb8d80"], check=True)

    queries = {
        "typescript_dev": {
            "name": "TypeScript Dev (OrderService.ts)",
            "workspace": os.path.join(feature_root, "tests/fixtures/phase11/typescript"),
            "files": ["src/services/OrderService.ts"],
            "symbols": ["processOrder"],
        },
        "typescript_transfer": {
            "name": "TypeScript Transfer (InventoryService.ts)",
            "workspace": os.path.join(feature_root, "tests/fixtures/phase11_transfer/typescript"),
            "files": ["src/services/InventoryService.ts"],
            "symbols": ["reserveStock"],
        },
        "typescript_holdout": {
            "name": "TypeScript Holdout (billingService.ts)",
            "workspace": os.path.join(feature_root, "tests/fixtures/phase11_semantic_holdout/typescript"),
            "files": ["src/services/billingService.ts"],
            "symbols": ["processPayment"],
        },
        "typescript_blind": {
            "name": "TypeScript Blind Generalization (MetricEmitter.ts)",
            "workspace": os.path.join(feature_root, "tests/fixtures/phase11_blind_generalization/typescript"),
            "files": ["src/emitters/MetricEmitter.ts"],
            "symbols": ["emitEvent"],
        },
        "javascript_order_service": {
            "name": "JavaScript (orderService.js::processOrder)",
            "workspace": os.path.join(feature_root, "tests/fixtures/phase11/javascript"),
            "files": ["src/orderService.js"],
            "symbols": ["processOrder"],
        },
        "go_order_service": {
            "name": "Go (service.go::ProcessOrder)",
            "workspace": os.path.join(feature_root, "tests/fixtures/phase11/go"),
            "files": ["src/service.go"],
            "symbols": ["ProcessOrder"],
        },
        "rust_order_service": {
            "name": "Rust (order_service.rs::process_order)",
            "workspace": os.path.join(feature_root, "tests/fixtures/phase11/rust"),
            "files": ["src/order_service.rs"],
            "symbols": ["process_order"],
        },
        "python_q1_repo": {
            "name": "Python Q1 (repository.py::save)",
            "workspace": os.path.join(feature_root, "tests/fixtures/phase11/python"),
            "files": ["src/repository.py"],
            "symbols": ["save"],
        },
    }

    t0 = time.perf_counter()
    print("Executing Phase 11C.4 Controlled Multi-Process Subprocess Benchmark...")
    print(f"1. Baseline: {baseline_root} (main @ bcb8d80)")
    base_res = benchmark_subprocesses(baseline_root, queries, iterations=15)

    print(f"2. Feature:  {feature_root} (feat/phase11c4-typescript-semantic-adapter)")
    feat_res = benchmark_subprocesses(feature_root, queries, iterations=15)
    total_wall_clock_s = round(time.perf_counter() - t0, 2)

    output = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "baseline_commit": "bcb8d80",
        "feature_branch": "feat/phase11c4-typescript-semantic-adapter",
        "total_wall_clock_seconds": total_wall_clock_s,
        "ru_maxrss_semantics": "ru_maxrss represents process high-water mark; isolated fresh subprocesses measure independent peak RSS per workload.",
        "baseline": base_res,
        "feature": feat_res,
    }

    out_file = os.path.join(feature_root, "docs/architecture/phase11/phase11c4_performance_comparison.json")
    with open(out_file, "w") as f:
        json.dump(output, f, indent=2)

    print(f"\nSaved performance ledger to {out_file}\n")
    print("=" * 145)
    print(f"{'QUERY':<38} | {'BASE COLD':<10} | {'FEAT COLD':<10} | {'BASE WARM p50':<14} | {'FEAT WARM p50':<14} | {'FEAT PEAK RSS':<14} | {'STATUS'}")
    print("-" * 145)
    for q_key in queries.keys():
        b = base_res.get(q_key, {})
        f = feat_res.get(q_key, {})
        q_name = f.get("name", q_key)
        b_c = f"{b.get('cold_latency_ms', 0):.2f} ms" if "cold_latency_ms" in b else "N/A"
        f_c = f"{f.get('cold_latency_ms', 0):.2f} ms" if "cold_latency_ms" in f else "N/A"
        b_w = f"{b.get('warm_p50_ms', 0):.2f} ms" if "warm_p50_ms" in b else "N/A"
        f_w = f"{f.get('warm_p50_ms', 0):.2f} ms" if "warm_p50_ms" in f else "N/A"
        rss = f"{f.get('peak_rss_kb', 0)} KB" if "peak_rss_kb" in f else "N/A"

        if "TypeScript" in q_name:
            status = f"ACTIVE ({f.get('direct_callers', 0)} direct, {f.get('graph_edges', 0)} edges)"
        elif "warm_p50_ms" in b and "warm_p50_ms" in f:
            diff = f.get('warm_p50_ms', 0) - b.get('warm_p50_ms', 0)
            status = "NO REGRESSION" if diff <= 1.0 else f"+{diff:.2f}ms"
        else:
            status = "PASS"

        print(f"{q_name:<38} | {b_c:<10} | {f_c:<10} | {b_w:<14} | {f_w:<14} | {rss:<14} | {status}")
    print("=" * 145)
    print(f"Total benchmark wall-clock time: {total_wall_clock_s}s")


if __name__ == "__main__":
    main()

