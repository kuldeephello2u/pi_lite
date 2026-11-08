#!/usr/bin/env python3
"""scripts/benchmark_phase11c1_comparison.py: Controlled latency, RSS memory, AST cache, and determinism benchmark.

Compares:
- Baseline (main at 9e4d4cd): /tmp/pi_lite_main_baseline
- Feature branch (feat/phase11c1-rust-semantic-adapter): /home/kuldeep/Desktop/code/pi_lite
"""
from __future__ import annotations

import asyncio
import gc
import hashlib
import json
import os
import resource
import statistics
import sys
import time
from pathlib import Path
from typing import Any, Dict, List


def get_current_rss_kb() -> int:
    """Returns current process max RSS in KB."""
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss


async def benchmark_repo(repo_root: str, iterations: int = 20) -> Dict[str, Any]:
    # Ensure clean sys.path and module imports from repo_root
    if repo_root in sys.path:
        sys.path.remove(repo_root)
    sys.path.insert(0, repo_root)

    for mod_name in list(sys.modules.keys()):
        if mod_name.startswith("mcp_server"):
            del sys.modules[mod_name]

    from mcp_server.impact.engine import UnifiedImpactEngine
    from mcp_server.impact.models import UnifiedImpactQuery
    from mcp_server.impact.providers.code import _AST_CACHE
    from mcp_server.topology.cache import get_cache_for_root

    queries = {
        "rust_order_service": {
            "name": "Rust (order_service.rs::process_order)",
            "workspace": os.path.join(repo_root, "tests/fixtures/phase11/rust"),
            "files": ["src/order_service.rs"],
            "symbols": ["process_order"],
        },
        "python_q1_repo": {
            "name": "Python Q1 (repository.py::save)",
            "workspace": os.path.join(repo_root, "tests/fixtures/phase11/python"),
            "files": ["src/repository.py"],
            "symbols": ["save"],
        },
        "python_q2_polyglot": {
            "name": "Python Q2 (billing_service/main.py)",
            "workspace": os.path.join(repo_root, "tests/fixtures/topology_evaluation/polyglot_platform"),
            "files": ["billing_service/main.py"],
            "symbols": ["process_payment"],
        },
        "python_q3_microservices": {
            "name": "Python Q3 (order_service/app.py)",
            "workspace": os.path.join(repo_root, "tests/fixtures/topology_evaluation/mixed_microservices"),
            "files": ["order_service/src/app.py"],
            "symbols": ["create_order"],
        },
    }

    results: Dict[str, Any] = {
        "repo_root": repo_root,
        "iterations": iterations,
        "queries": {},
        "memory": {},
        "ast_cache": {},
        "idempotency_audit": {},
    }

    start_rss = get_current_rss_kb()
    _AST_CACHE.clear()

    for q_key, q_cfg in queries.items():
        ws = q_cfg["workspace"]
        files = q_cfg["files"]
        symbols = q_cfg["symbols"]

        # 1. Cold runs (5 runs with fresh engine and cleared caches)
        cold_times: List[float] = []
        for _ in range(5):
            gc.collect()
            if os.path.exists(ws):
                get_cache_for_root(ws).clear()
            _AST_CACHE.clear()
            engine = UnifiedImpactEngine()
            q = UnifiedImpactQuery(
                files=files,
                symbols=symbols,
                workspace_root=ws,
                include_db=False,
                include_topology=False,
                include_docs=False,
            )
            t0 = time.perf_counter()
            rep = await engine.analyze(q)
            cold_times.append((time.perf_counter() - t0) * 1000.0)

        # 2. Warm runs (repeated runs on the same warm engine instance)
        warm_engine = UnifiedImpactEngine()
        warm_times: List[float] = []
        last_rep_dict = None
        for _ in range(iterations):
            q = UnifiedImpactQuery(
                files=files,
                symbols=symbols,
                workspace_root=ws,
                include_db=False,
                include_topology=False,
                include_docs=False,
            )
            t0 = time.perf_counter()
            rep = await warm_engine.analyze(q)
            warm_times.append((time.perf_counter() - t0) * 1000.0)
            last_rep_dict = rep.to_dict()

        sorted_warm = sorted(warm_times)
        p50 = statistics.median(sorted_warm)
        p95 = sorted_warm[int(len(sorted_warm) * 0.95)] if len(sorted_warm) > 1 else sorted_warm[0]
        avg_cold = statistics.mean(cold_times)

        code_info = last_rep_dict.get("impacted_code", {}) or {}
        direct_callers_count = len(code_info.get("direct_callers", []))
        tests_count = len(code_info.get("tests_affected", []))
        heuristics_count = len(code_info.get("heuristic_candidates", []))
        edges_count = len(last_rep_dict.get("graph_edges", []) or [])
        files_scanned = last_rep_dict.get("meta", {}).get("files_scanned", 0)

        results["queries"][q_key] = {
            "name": q_cfg["name"],
            "cold_latency_ms": round(avg_cold, 2),
            "warm_p50_ms": round(p50, 2),
            "warm_p95_ms": round(p95, 2),
            "files_scanned": files_scanned,
            "direct_callers_emitted": direct_callers_count,
            "tests_emitted": tests_count,
            "heuristics_emitted": heuristics_count,
            "graph_edges_emitted": edges_count,
            "ast_cache_stats": last_rep_dict.get("meta", {}).get("ast_cache_stats", {}),
        }

    # 3. Idempotency & Stale-State Audit: 10 repeated Rust queries on feature branch
    rust_ws = queries["rust_order_service"]["workspace"]
    idempotent_engine = UnifiedImpactEngine()
    structural_hashes = set()
    for _ in range(10):
        q = UnifiedImpactQuery(
            files=["src/order_service.rs"],
            symbols=["process_order"],
            workspace_root=rust_ws,
            include_db=False,
            include_topology=False,
            include_docs=False,
        )
        rep = await idempotent_engine.analyze(q)
        rep_dict = rep.to_dict()
        structural_data = {
            "impacted_code": rep_dict.get("impacted_code"),
            "graph_edges": rep_dict.get("graph_edges"),
            "entities": rep_dict.get("entities"),
            "blast_radius": rep_dict.get("blast_radius"),
        }
        h = hashlib.sha256(json.dumps(structural_data, sort_keys=True).encode("utf-8")).hexdigest()
        structural_hashes.add(h)

    results["idempotency_audit"] = {
        "runs": 10,
        "unique_structural_hashes": len(structural_hashes),
        "is_deterministic_idempotent": len(structural_hashes) == 1,
    }

    peak_rss = get_current_rss_kb()
    results["memory"] = {
        "start_rss_kb": start_rss,
        "peak_rss_kb": peak_rss,
        "rss_delta_kb": peak_rss - start_rss,
    }

    results["ast_cache"] = _AST_CACHE.stats

    return results


async def main():
    baseline_root = "/tmp/pi_lite_main_baseline"
    feature_root = "/home/kuldeep/Desktop/code/pi_lite"

    print("Running Controlled Benchmark...")
    print(f"1. Baseline: {baseline_root} (main at 9e4d4cd)")
    res_base = await benchmark_repo(baseline_root, iterations=20)

    print(f"2. Feature:  {feature_root} (feat/phase11c1-rust-semantic-adapter)")
    res_feat = await benchmark_repo(feature_root, iterations=20)

    output = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "baseline_commit": "9e4d4cd",
        "feature_branch": "feat/phase11c1-rust-semantic-adapter",
        "baseline": res_base,
        "feature": res_feat,
    }

    out_file = os.path.join(feature_root, "docs/architecture/phase11/phase11_performance_comparison.json")
    with open(out_file, "w") as f:
        json.dump(output, f, indent=2)

    print(f"\nSaved benchmark metrics to {out_file}\n")
    print("=" * 116)
    print(f"{'QUERY':<32} | {'BASE COLD':<10} | {'FEAT COLD':<10} | {'BASE WARM p50':<14} | {'FEAT WARM p50':<14} | {'STATUS'}")
    print("-" * 116)
    for q_key in res_base["queries"].keys():
        b = res_base["queries"][q_key]
        f = res_feat["queries"][q_key]
        q_name = b["name"]
        b_c = f"{b['cold_latency_ms']:.2f} ms"
        f_c = f"{f['cold_latency_ms']:.2f} ms"
        b_w = f"{b['warm_p50_ms']:.2f} ms"
        f_w = f"{f['warm_p50_ms']:.2f} ms"

        if "Rust" in q_name:
            status = f"ACTIVE ({f['direct_callers_emitted']} callers, {f['graph_edges_emitted']} edges)"
        else:
            diff = f['warm_p50_ms'] - b['warm_p50_ms']
            status = "NO REGRESSION" if diff <= 1.0 else f"+{diff:.2f}ms"

        print(f"{q_name:<32} | {b_c:<10} | {f_c:<10} | {b_w:<14} | {f_w:<14} | {status}")
    print("=" * 116)
    print(f"AST Cache (Baseline): {res_base['ast_cache']['size']} entries, {res_base['ast_cache']['hits']} hits, {res_base['ast_cache']['misses']} misses, {res_base['ast_cache']['evictions']} evictions")
    print(f"AST Cache (Feature):  {res_feat['ast_cache']['size']} entries, {res_feat['ast_cache']['hits']} hits, {res_feat['ast_cache']['misses']} misses, {res_feat['ast_cache']['evictions']} evictions")
    print(f"Idempotency Audit (Feature): 10/10 runs produced identical hash -> {res_feat['idempotency_audit']['is_deterministic_idempotent']}")
    print(f"Baseline Peak RSS: {res_base['memory']['peak_rss_kb']} KB")
    print(f"Feature  Peak RSS: {res_feat['memory']['peak_rss_kb']} KB (Delta: {res_feat['memory']['peak_rss_kb'] - res_base['memory']['peak_rss_kb']} KB)")


if __name__ == "__main__":
    asyncio.run(main())
