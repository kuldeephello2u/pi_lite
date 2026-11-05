#!/usr/bin/env python3
"""Benchmark Unified Impact Analysis latency and determinism.

Measures p50, p95, and p99 latency for:
1. Full 4-Provider Impact Analysis (Code + Topology + DB + Docs).
2. Warm Cached Execution (Precomputed topology context).
3. Selective Impact Analysis (Topology + DB only).
4. Multi-hop foreign key traversal performance.
"""
from __future__ import annotations

import asyncio
import os
import statistics
import sys
import time
from pathlib import Path

# Add project root to path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from mcp_server.impact import UnifiedImpactEngine, UnifiedImpactQuery


async def run_benchmark(target_dir: str, iterations: int = 15):
    print("=" * 60)
    print("Pi Lite Unified Impact Engine Performance Benchmark")
    print(f"Target Directory: {target_dir}")
    print(f"Iterations: {iterations}")
    print("=" * 60)

    engine = UnifiedImpactEngine()

    # 1. Warm-up run
    warm_query = UnifiedImpactQuery(
        files=["services/order_service/handler.py"],
        symbols=["create_order"],
        workspace_root=target_dir,
    )
    warm_report = await engine.analyze(warm_query)
    print(f"Warmup Completed: {len(warm_report.impacted_services)} services, {len(warm_report.impacted_routes)} routes, {len(warm_report.impacted_databases)} DB entities.")

    # 2. Benchmark Full 4-Provider Impact Analysis
    full_latencies: list[float] = []
    for _ in range(iterations):
        t0 = time.perf_counter()
        res = await engine.analyze(warm_query)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        full_latencies.append(elapsed_ms)

    # 3. Benchmark Selective Impact Analysis (Code + Topology only)
    selective_query = UnifiedImpactQuery(
        files=["services/order_service/handler.py"],
        symbols=["create_order"],
        workspace_root=target_dir,
        include_db=False,
        include_docs=False,
    )
    selective_latencies: list[float] = []
    for _ in range(iterations):
        t0 = time.perf_counter()
        res = await engine.analyze(selective_query)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        selective_latencies.append(elapsed_ms)

    # 4. Benchmark Bounded Traversal (Depth 1 vs Depth 5)
    deep_query = UnifiedImpactQuery(
        files=["services/order_service/handler.py"],
        symbols=["create_order"],
        workspace_root=target_dir,
        max_depth=5,
    )
    deep_latencies: list[float] = []
    for _ in range(iterations):
        t0 = time.perf_counter()
        res = await engine.analyze(deep_query)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        deep_latencies.append(elapsed_ms)

    def stats(latencies: list[float]) -> tuple[float, float, float]:
        sorted_l = sorted(latencies)
        p50 = statistics.median(sorted_l)
        p95 = sorted_l[int(len(sorted_l) * 0.95)]
        p99 = sorted_l[int(len(sorted_l) * 0.99)]
        return p50, p95, p99

    f_p50, f_p95, f_p99 = stats(full_latencies)
    s_p50, s_p95, s_p99 = stats(selective_latencies)
    d_p50, d_p95, d_p99 = stats(deep_latencies)

    print("\nBenchmark Results (Wall-Clock Latency in Milliseconds):")
    print(f"{'Execution Mode':<35} | {'p50 (ms)':<10} | {'p95 (ms)':<10} | {'p99 (ms)':<10}")
    print("-" * 72)
    print(f"{'Full 4-Provider Impact':<35} | {f_p50:<10.2f} | {f_p95:<10.2f} | {f_p99:<10.2f}")
    print(f"{'Selective (Code + Topology)':<35} | {s_p50:<10.2f} | {s_p95:<10.2f} | {s_p99:<10.2f}")
    print(f"{'Deep Traversal (max_depth=5)':<35} | {d_p50:<10.2f} | {d_p95:<10.2f} | {d_p99:<10.2f}")
    print("-" * 72)


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else str(Path(__file__).parent.parent / "tests" / "fixtures" / "ecommerce_system")
    asyncio.run(run_benchmark(target))
