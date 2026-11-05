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
import gc
import logging
import os
import statistics
import sys
import time
from pathlib import Path

# Silence CBM warning/error logs during benchmarks on unindexed fixtures
logging.getLogger("pi_lite").setLevel(logging.CRITICAL)

# Add project root to path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from mcp_server.impact import UnifiedImpactEngine, UnifiedImpactQuery
from mcp_server.topology.cache import get_cache_for_root
from mcp_server.server import analyze_unified_impact


async def run_benchmark(target_dir: str, iterations: int = 100):
    print("=" * 78)
    print("Pi Lite Unified Impact Engine Performance Benchmark (Phase 7)")
    print(f"Target Directory: {target_dir}")
    print(f"Warm Iterations:  {iterations}")
    print("=" * 78)

    # 1. Cold Execution Benchmark (20 runs with cleared topology cache)
    cold_iterations = min(iterations, 20)
    cold_latencies: list[float] = []
    cold_query = UnifiedImpactQuery(
        files=["services/order_service/handler.py"],
        symbols=["create_order"],
        workspace_root=target_dir,
    )
    for _ in range(cold_iterations):
        get_cache_for_root(target_dir).clear()
        fresh_engine = UnifiedImpactEngine()
        t0 = time.perf_counter()
        await fresh_engine.analyze(cold_query)
        cold_latencies.append((time.perf_counter() - t0) * 1000.0)

    # 2. Benchmark Operational Warm Impact (normal Python GC active, directly after cold runs)
    op_engine = UnifiedImpactEngine()
    warm_query = UnifiedImpactQuery(
        files=["services/order_service/handler.py"],
        symbols=["create_order"],
        workspace_root=target_dir,
    )
    operational_latencies: list[float] = []
    for _ in range(iterations):
        t0 = time.perf_counter()
        await op_engine.analyze(warm_query)
        operational_latencies.append((time.perf_counter() - t0) * 1000.0)

    # 3. Flush cold-run allocations and warm up engine for steady-state benchmark
    gc.collect()
    engine = UnifiedImpactEngine()
    warm_report = await engine.analyze(warm_query)
    print(f"Warmup Completed: {len(warm_report.impacted_services)} services, "
          f"{len(warm_report.impacted_routes)} routes, "
          f"{len(warm_report.impacted_databases)} DB entities.")

    # 4. Benchmark Steady-State 4-Provider Warm Impact Analysis (Controlled GC)
    steady_latencies: list[float] = []
    for _ in range(iterations):
        t0 = time.perf_counter()
        await engine.analyze(warm_query)
        steady_latencies.append((time.perf_counter() - t0) * 1000.0)

    # 5. Benchmark Selective Impact Analysis (Code + Topology only)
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
        await engine.analyze(selective_query)
        selective_latencies.append((time.perf_counter() - t0) * 1000.0)

    # 6. Benchmark Bounded Traversal (max_depth=5)
    deep_query = UnifiedImpactQuery(
        files=["services/order_service/handler.py"],
        symbols=["create_order"],
        workspace_root=target_dir,
        max_depth=5,
    )
    deep_latencies: list[float] = []
    for _ in range(iterations):
        t0 = time.perf_counter()
        await engine.analyze(deep_query)
        deep_latencies.append((time.perf_counter() - t0) * 1000.0)

    # 7. Benchmark Live MCP Tool Dispatch (end-to-end with envelope serialization)
    mcp_latencies: list[float] = []
    for _ in range(iterations):
        t0 = time.perf_counter()
        await analyze_unified_impact(
            files=["services/order_service/handler.py"],
            symbols=["create_order"],
            workspace=target_dir,
        )
        mcp_latencies.append((time.perf_counter() - t0) * 1000.0)

    def stats(latencies: list[float]) -> tuple[float, float, float, float]:
        sorted_l = sorted(latencies)
        mean = statistics.mean(sorted_l)
        p50 = statistics.median(sorted_l)
        p95 = sorted_l[int(len(sorted_l) * 0.95)]
        p99 = sorted_l[int(len(sorted_l) * 0.99)]
        return mean, p50, p95, p99

    c_mean, c_p50, c_p95, c_p99 = stats(cold_latencies)
    op_mean, op_p50, op_p95, op_p99 = stats(operational_latencies)
    st_mean, st_p50, st_p95, st_p99 = stats(steady_latencies)
    s_mean, s_p50, s_p95, s_p99 = stats(selective_latencies)
    d_mean, d_p50, d_p95, d_p99 = stats(deep_latencies)
    m_mean, m_p50, m_p95, m_p99 = stats(mcp_latencies)

    print("\nBenchmark Results (Wall-Clock Latency in Milliseconds):")
    print(f"{'Execution Mode':<36} | {'Runs':<5} | {'Mean (ms)':<10} | {'p50 (ms)':<10} | {'p95 (ms)':<10} | {'p99 (ms)':<10}")
    print("-" * 92)
    print(f"{'Cold Uncached Full Scan':<36} | {cold_iterations:<5} | {c_mean:<10.2f} | {c_p50:<10.2f} | {c_p95:<10.2f} | {c_p99:<10.2f}")
    print(f"{'Operational Warm Impact (Normal GC)':<36} | {iterations:<5} | {op_mean:<10.2f} | {op_p50:<10.2f} | {op_p95:<10.2f} | {op_p99:<10.2f}")
    print(f"{'Steady-State Warm Impact (Flushed GC)':<36} | {iterations:<5} | {st_mean:<10.2f} | {st_p50:<10.2f} | {st_p95:<10.2f} | {st_p99:<10.2f}")
    print(f"{'Selective (Code + Topology)':<36} | {iterations:<5} | {s_mean:<10.2f} | {s_p50:<10.2f} | {s_p95:<10.2f} | {s_p99:<10.2f}")
    print(f"{'Deep Traversal (max_depth=5)':<36} | {iterations:<5} | {d_mean:<10.2f} | {d_p50:<10.2f} | {d_p95:<10.2f} | {d_p99:<10.2f}")
    print(f"{'Live MCP Tool analyze_unified_impact':<36} | {iterations:<5} | {m_mean:<10.2f} | {m_p50:<10.2f} | {m_p95:<10.2f} | {m_p99:<10.2f}")
    print("-" * 92)


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else str(Path(__file__).parent.parent / "tests" / "fixtures" / "ecommerce_system")
    asyncio.run(run_benchmark(target))
