#!/usr/bin/env python3
"""phase10_comparative_benchmark.py: Controlled comparative performance benchmark.

Executes identical queries under controlled cold + 5 warm iterations across
baseline main (554668a) and feature branch (feat/phase10-typed-impact-and-recall).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
import statistics
import sys
import time
from typing import Any

WORKSPACE_ROOT = "/home/kuldeep/Desktop/code/listing_engine_main"

SCENARIOS = [
    {
        "id": "Q1",
        "file": "catalog/amazon/submission.py",
        "symbol": "execute_live_submission",
        "correlation": {},
    },
    {
        "id": "Q2",
        "file": "catalog/storage/submission_sync.py",
        "symbol": "record_atomic_submission_sync",
        "correlation": {"contract_key": "canonical_payload_sha256"},
    },
    {
        "id": "Q3",
        "file": "catalog/reconciliation/reconciler.py",
        "symbol": "reconcile",
        "correlation": {},
    },
]


def run_benchmark_for_repo(repo_path: str, repo_label: str) -> dict[str, Any]:
    """Runs cold + 5 warm queries in a separate subprocess or module load."""
    if repo_path in sys.path:
        sys.path.remove(repo_path)
    sys.path.insert(0, repo_path)

    # Purge any previously imported modules from sys.modules
    for mod_name in list(sys.modules.keys()):
        if mod_name.startswith("mcp_server"):
            del sys.modules[mod_name]

    from mcp_server.impact.engine import UnifiedImpactEngine
    from mcp_server.impact.models import UnifiedImpactQuery
    from mcp_server.impact.providers.code import _AST_CACHE

    engine = UnifiedImpactEngine()
    scenario_results = {}

    for sc in SCENARIOS:
        sc_id = sc["id"]
        _AST_CACHE.clear()

        query = UnifiedImpactQuery(
            files=[sc["file"]],
            symbols=[sc["symbol"]],
            workspace_root=WORKSPACE_ROOT,
            correlation=sc.get("correlation", {}),
            include_db=False,
            include_topology=False,
            include_docs=False,
        )

        # 1 Cold run
        t0 = time.perf_counter()
        cold_rep = asyncio.run(engine.analyze(query))
        cold_duration = (time.perf_counter() - t0) * 1000.0

        cold_stats = dict(_AST_CACHE.stats)
        code_meta = cold_rep.impacted_code or {}

        # 5 Warm runs
        warm_durations: list[float] = []
        for _ in range(5):
            t0 = time.perf_counter()
            _ = asyncio.run(engine.analyze(query))
            dur = (time.perf_counter() - t0) * 1000.0
            warm_durations.append(dur)

        warm_stats = dict(_AST_CACHE.stats)
        warm_sorted = sorted(warm_durations)
        # p50 is median
        p50 = statistics.median(warm_durations)
        # p95: with 5 runs, index 4 (0-based) is 95th+
        p95 = warm_sorted[4] if len(warm_sorted) >= 5 else warm_sorted[-1]

        scenario_results[sc_id] = {
            "scenario_id": sc_id,
            "target_symbol": sc["symbol"],
            "target_file": sc["file"],
            "cold_ms": round(cold_duration, 2),
            "warm_ms_runs": [round(x, 2) for x in warm_durations],
            "warm_p50_ms": round(p50, 2),
            "warm_p95_ms": round(p95, 2),
            "warm_min_ms": round(min(warm_durations), 2),
            "warm_max_ms": round(max(warm_durations), 2),
            "warm_mean_ms": round(statistics.mean(warm_durations), 2),
            "cold_cache_stats": cold_stats,
            "final_cache_stats": warm_stats,
            "direct_callers_count": len(code_meta.get("direct_callers", [])),
            "tests_affected_count": len(code_meta.get("tests_affected", [])),
            "heuristic_candidates_count": len(code_meta.get("heuristic_candidates", [])),
            "invariant_tests_count": len(code_meta.get("invariant_tests", [])),
        }

    return {
        "repo_label": repo_label,
        "repo_path": repo_path,
        "scenarios": scenario_results,
    }


def main():
    parser = argparse.ArgumentParser(description="Phase 10 Comparative Latency Benchmark")
    parser.add_argument("--baseline-repo", default="/tmp/pi_lite_main_baseline", help="Path to baseline repo")
    parser.add_argument("--feature-repo", default="/home/kuldeep/Desktop/code/pi_lite", help="Path to feature repo")
    parser.add_argument("--out-json", default="docs/architecture/evidence/phase10_comparative_benchmark_results.json", help="Output JSON")
    args = parser.parse_args()

    print("=" * 80)
    print("PI LITE PHASE 10 CONTROLLED LATENCY BENCHMARK")
    print(f"Target Workspace: {WORKSPACE_ROOT}")
    print(f"Baseline Repo:    {args.baseline_repo}")
    print(f"Feature Repo:     {args.feature_repo}")
    print("Protocol:         1 Cold Run + 5 Warm Runs per scenario")
    print("=" * 80)

    # Note: Run each in a clean subprocess to ensure isolated module imports and memory state
    import subprocess

    def run_sub(repo: str, label: str) -> dict[str, Any]:
        cmd = [
            sys.executable,
            "-c",
            f"""
import sys, json
sys.path.insert(0, '{os.path.abspath(__file__ + "/..")}')
from phase10_comparative_benchmark import run_benchmark_for_repo
res = run_benchmark_for_repo('{repo}', '{label}')
print('__RESULT__JSON__' + json.dumps(res))
""",
        ]
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True)
        for line in proc.stdout.splitlines():
            if line.startswith("__RESULT__JSON__"):
                return json.loads(line[len("__RESULT__JSON__"):])
        raise RuntimeError(f"Failed to parse result from subprocess: {proc.stdout}\n{proc.stderr}")

    print("\nRunning baseline benchmarks (main 554668a)...")
    baseline_res = run_sub(args.baseline_repo, "Baseline main (554668a)")
    print("Baseline benchmarks completed.")

    print("\nRunning feature benchmarks (feat/phase10-typed-impact-and-recall)...")
    feature_res = run_sub(args.feature_repo, "Feature branch (Phase 10D)")
    print("Feature benchmarks completed.")

    comparison = {
        "workspace": WORKSPACE_ROOT,
        "baseline": baseline_res,
        "feature": feature_res,
        "comparison_summary": {},
    }

    print("\n" + "=" * 90)
    print(f"{'Scenario':<8} | {'Metric':<14} | {'Baseline (main)':<20} | {'Phase 10D':<20} | {'Delta':<15}")
    print("-" * 90)

    for sc_id in ["Q1", "Q2", "Q3"]:
        b_sc = baseline_res["scenarios"][sc_id]
        f_sc = feature_res["scenarios"][sc_id]

        cold_delta = f_sc["cold_ms"] - b_sc["cold_ms"]
        p50_delta = f_sc["warm_p50_ms"] - b_sc["warm_p50_ms"]
        p95_delta = f_sc["warm_p95_ms"] - b_sc["warm_p95_ms"]

        comparison["comparison_summary"][sc_id] = {
            "cold_delta_ms": round(cold_delta, 2),
            "warm_p50_delta_ms": round(p50_delta, 2),
            "warm_p95_delta_ms": round(p95_delta, 2),
            "baseline_p50_ms": b_sc["warm_p50_ms"],
            "feature_p50_ms": f_sc["warm_p50_ms"],
            "p50_speedup_ratio": round(b_sc["warm_p50_ms"] / f_sc["warm_p50_ms"], 2) if f_sc["warm_p50_ms"] > 0 else 1.0,
        }

        print(f"{sc_id:<8} | {'Cold Latency':<14} | {b_sc['cold_ms']:>10.2f} ms        | {f_sc['cold_ms']:>10.2f} ms        | {cold_delta:>+10.2f} ms")
        print(f"{'':<8} | {'Warm p50':<14} | {b_sc['warm_p50_ms']:>10.2f} ms        | {f_sc['warm_p50_ms']:>10.2f} ms        | {p50_delta:>+10.2f} ms")
        print(f"{'':<8} | {'Warm p95':<14} | {b_sc['warm_p95_ms']:>10.2f} ms        | {f_sc['warm_p95_ms']:>10.2f} ms        | {p95_delta:>+10.2f} ms")
        print(f"{'':<8} | {'Warm Runs':<14} | {str(b_sc['warm_ms_runs']):<20} | {str(f_sc['warm_ms_runs']):<20} |")
        print(f"{'':<8} | {'Cache Hits':<14} | {b_sc['final_cache_stats']['hits']:>10}           | {f_sc['final_cache_stats']['hits']:>10}           |")
        print(f"{'':<8} | {'Cache Evictions':<14} | {b_sc['final_cache_stats']['evictions']:>10}           | {f_sc['final_cache_stats']['evictions']:>10}           |")
        print("-" * 90)

    out_path = Path(args.out_json)
    if not out_path.is_absolute():
        out_path = Path("/home/kuldeep/Desktop/code/pi_lite") / out_path
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(comparison, f, indent=2)

    print(f"\nDetailed comparative benchmark report saved to: {out_path}\n")


if __name__ == "__main__":
    main()

