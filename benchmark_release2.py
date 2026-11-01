"""
Reproducible Benchmarking Protocol for pi_lite Performance Optimization Release 2.

Measures:
- 20 iterations of analyze_impact on catalog/regulatory/fast_intake.py and catalog/regulatory/models.py
- Cold run latency (iter 1)
- Warm run latency (iters 2-20): median (p50), p95, min, max
- Detailed stage breakdown:
  * AST Parse & WorkingTreeOverlay
  * CBM Subprocess execution & Cypher graph traversal (reversed, parallelized)
  * Concept Scan (get_affected_business_concepts)
  * Blast Radius Evaluation (evaluate_blast_radius)
  * End-to-end MCP response envelope formatting
"""

import asyncio
import json
import os
import statistics
import sys
import time
from pathlib import Path

# Add pi_lite to python path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from mcp_server.server import analyze_impact, root_dir
from mcp_server.cbm_client import CBMClient
from mcp_server.working_tree_overlay import WorkingTreeOverlay


async def run_benchmark():
    workspace = "/home/kuldeep/Desktop/code/listing_engine"
    targets = [
        "catalog/regulatory/fast_intake.py",
        "catalog/regulatory/models.py",
    ]

    print(f"=== Starting pi_lite Release 2 Performance Benchmark ===")
    print(f"Workspace: {workspace}")
    print(f"Iterations per target: 20 (1 cold + 19 warm)\n")

    results = {}

    for target in targets:
        full_path = os.path.join(workspace, target)
        print(f"Benchmarking target: {target} ({full_path})")

        latencies = []
        envelope_latencies = []
        all_res_summaries = []

        for i in range(1, 21):
            t0 = time.perf_counter()
            res_str = await analyze_impact(file=full_path, workspace=workspace)
            t1 = time.perf_counter()

            total_ms = (t1 - t0) * 1000.0
            latencies.append(total_ms)

            parsed = json.loads(res_str)
            meta_lat = parsed.get("meta", {}).get("latency_ms", total_ms)
            envelope_latencies.append(meta_lat)
            if i == 1:
                all_res_summaries.append(parsed.get("summary", ""))

            print(f"  Iteration {i:2d}: {total_ms:6.2f} ms (meta: {meta_lat:6.2f} ms)")

        cold_lat = latencies[0]
        warm_lats = latencies[1:]
        warm_lats_sorted = sorted(warm_lats)

        warm_median = statistics.median(warm_lats)
        warm_min = min(warm_lats)
        warm_max = max(warm_lats)
        # 95th percentile
        p95_idx = int(round(0.95 * len(warm_lats_sorted))) - 1
        warm_p95 = warm_lats_sorted[max(0, p95_idx)]

        # --- Detailed Stage Breakdown Profiling (5 runs) ---
        stage_ast = []
        stage_cbm = []
        stage_concepts = []
        stage_blast = []

        client = CBMClient()
        overlay = WorkingTreeOverlay(workspace)

        for _ in range(5):
            # Stage 1: AST & Overlay
            s_t0 = time.perf_counter()
            eff = overlay.get_effective_file_analysis(target)
            s_t1 = time.perf_counter()
            stage_ast.append((s_t1 - s_t0) * 1000.0)

            # Stage 2: CBM parallel Cypher queries
            s_t0 = time.perf_counter()
            cbm_out = await client.execute("analyze_file_impact", {
                "file_path": full_path,
                "workspace": workspace,
                "project": "home-kuldeep-Desktop-code-listing_engine",
            })
            s_t1 = time.perf_counter()
            stage_cbm.append((s_t1 - s_t0) * 1000.0)

            # Stage 3: Business concepts
            from mcp_server.server import get_affected_business_concepts, evaluate_blast_radius
            paths = [full_path]
            s_t0 = time.perf_counter()
            _ = get_affected_business_concepts(workspace, paths)
            s_t1 = time.perf_counter()
            stage_concepts.append((s_t1 - s_t0) * 1000.0)

            # Stage 4: Blast radius
            s_t0 = time.perf_counter()
            _ = evaluate_blast_radius(full_path, workspace)
            s_t1 = time.perf_counter()
            stage_blast.append((s_t1 - s_t0) * 1000.0)

        results[target] = {
            "cold_ms": cold_lat,
            "warm_median_ms": warm_median,
            "warm_p95_ms": warm_p95,
            "warm_min_ms": warm_min,
            "warm_max_ms": warm_max,
            "summary": all_res_summaries[0],
            "stage_breakdown_avg_ms": {
                "ast_overlay": statistics.mean(stage_ast),
                "cbm_parallel_cypher": statistics.mean(stage_cbm),
                "concept_scan": statistics.mean(stage_concepts),
                "blast_radius": statistics.mean(stage_blast),
            }
        }
        print()

    print("=== FINAL BENCHMARK SUMMARY ===")
    print(json.dumps(results, indent=2))
    return results


if __name__ == "__main__":
    asyncio.run(run_benchmark())

