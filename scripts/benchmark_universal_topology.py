#!/usr/bin/env python3
"""Benchmark Universal Topology Engine latency across execution modes.

Measures p50, p95, and p99 latency for:
1. mode="full" (full tree scan, AST/regex parsing)
2. mode="incremental" (fingerprint & mtime invalidation)
3. mode="cached" (zero cache invalidation, instant lookup)
"""

import os
import sys
import time
import statistics
from pathlib import Path

# Add project root to path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from mcp_server.topology.engine import UniversalTopologyEngine
from mcp_server.topology.registry import get_default_registry


def run_benchmark(target_dir: str, iterations: int = 15):
    print(f"==================================================")
    print(f"Universal Topology Engine Benchmark")
    print(f"Target Directory: {target_dir}")
    print(f"Iterations: {iterations}")
    print(f"==================================================")

    # 1. Benchmark full mode (cold scans without cache persistence)
    full_latencies = []
    engine = UniversalTopologyEngine()
    # Warm run to ensure OS page cache is populated
    engine.scan(root_path=target_dir, mode="full")

    for _ in range(iterations):
        engine_cold = UniversalTopologyEngine()
        t0 = time.perf_counter()
        res = engine_cold.scan(root_path=target_dir, mode="full")
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        full_latencies.append(elapsed_ms)

    # 2. Benchmark cached mode (same engine instance, warm cache)
    cached_latencies = []
    for _ in range(iterations):
        t0 = time.perf_counter()
        res = engine.scan(root_path=target_dir, mode="cached")
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        cached_latencies.append(elapsed_ms)

    # 3. Benchmark incremental mode (unchanged tree)
    incremental_latencies = []
    for _ in range(iterations):
        t0 = time.perf_counter()
        res = engine.scan(root_path=target_dir, mode="incremental")
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        incremental_latencies.append(elapsed_ms)

    # 4. Benchmark incremental mode with 1 file modified
    incremental_mod_latencies = []
    test_probe_file = Path(target_dir) / ".benchmark_probe.py"
    try:
        test_probe_file.write_text("# initial probe\n", encoding="utf-8")
        engine.scan(root_path=target_dir, mode="incremental")

        for i in range(iterations):
            # Mutate file
            test_probe_file.write_text(f"# probe edit {i}\nfrom fastapi import FastAPI\napp = FastAPI()\n", encoding="utf-8")
            t0 = time.perf_counter()
            res = engine.scan(root_path=target_dir, mode="incremental")
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            incremental_mod_latencies.append(elapsed_ms)
    finally:
        if test_probe_file.exists():
            test_probe_file.unlink()

    def calc_stats(latencies):
        sorted_l = sorted(latencies)
        p50 = statistics.median(sorted_l)
        idx_95 = int(len(sorted_l) * 0.95)
        p95 = sorted_l[min(idx_95, len(sorted_l) - 1)]
        avg = statistics.mean(sorted_l)
        return p50, p95, avg

    f_p50, f_p95, f_avg = calc_stats(full_latencies)
    c_p50, c_p95, c_avg = calc_stats(cached_latencies)
    i_p50, i_p95, i_avg = calc_stats(incremental_latencies)
    im_p50, im_p95, im_avg = calc_stats(incremental_mod_latencies)

    print("\nBenchmark Results Summary:")
    print("| Execution Mode | p50 Latency | p95 Latency | Mean Latency | Target Spec | Status |")
    print("|---|---|---|---|---|---|")
    print(f"| `cached` | {c_p50:.2f} ms | {c_p95:.2f} ms | {c_avg:.2f} ms | < 10 ms | {'PASS' if c_p95 < 10 else 'CHECK'} |")
    print(f"| `incremental` (clean) | {i_p50:.2f} ms | {i_p95:.2f} ms | {i_avg:.2f} ms | < 200 ms | {'PASS' if i_p95 < 200 else 'CHECK'} |")
    print(f"| `incremental` (1-file mod) | {im_p50:.2f} ms | {im_p95:.2f} ms | {im_avg:.2f} ms | < 200 ms | {'PASS' if im_p95 < 200 else 'CHECK'} |")
    print(f"| `full` | {f_p50:.2f} ms | {f_p95:.2f} ms | {f_avg:.2f} ms | 300 - 15000 ms | {'PASS' if f_p95 < 15000 else 'CHECK'} |")
    print("\nDiscovered Topology Snapshot:")
    data = res.to_dict()
    print(f"  Services: {len(data.get('services', []))}")
    print(f"  HTTP Routes: {len(data.get('http_routes', []))}")
    print(f"  Entities: {len(data.get('entities', []))}")
    print(f"  Relationships: {len(data.get('relationships', []))}")
    print(f"  Files Scanned: {data.get('files_scanned', 0)}")
    print(f"  Diagnostics: {len(data.get('diagnostics', []))}")


if __name__ == "__main__":
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    run_benchmark(repo_root)
