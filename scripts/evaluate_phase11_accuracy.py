#!/usr/bin/env python3
"""evaluate_phase11_accuracy.py: Multi-Language Semantic Accuracy Evaluator for Pi Lite Phase 11.

Evaluates impact analysis accuracy across 11 programming languages:
Python, Rust, Go, JavaScript, TypeScript, Java, PHP, Dart/Flutter, Kotlin, C#, and C++.

Tracks:
1. Direct Invocation Recall & Precision
2. Indirect Dispatch Recall
3. Verified Broad Impact Recall
4. Candidate-Inclusive Broad Coverage
5. Negative Control Rejection Rate (Zero Hallucination Gate)
6. Heuristic Candidate Segregation Rate
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
import time
from typing import Any, Dict, List, Set, Tuple

# Ensure pi_lite repository root is in sys.path
PI_LITE_ROOT = "/home/kuldeep/Desktop/code/pi_lite"
if PI_LITE_ROOT not in sys.path:
    sys.path.insert(0, PI_LITE_ROOT)

from mcp_server.impact.engine import UnifiedImpactEngine
from mcp_server.impact.models import UnifiedImpactQuery

DEFAULT_MANIFEST_DIR = os.path.join(PI_LITE_ROOT, "docs/architecture/phase11/manifests")
DEFAULT_LEDGER_OUTPUT = os.path.join(PI_LITE_ROOT, "docs/architecture/phase11/phase11_baseline_accuracy_ledger.json")


def normalize_path(p: str) -> str:
    """Normalize file path for cross-platform comparison."""
    if not p:
        return ""
    p = p.replace("\\", "/").strip("./")
    # Strip common prefixes if present
    for prefix in ["tests/fixtures/phase11/", "src/", "lib/", "pkg/"]:
        pass
    return p


def load_manifest(manifest_path: str) -> dict[str, Any]:
    with open(manifest_path, "r", encoding="utf-8") as f:
        return json.load(f)


async def execute_scenario(
    engine: UnifiedImpactEngine,
    fixture_root: str,
    scenario: dict[str, Any],
) -> dict[str, Any]:
    """Execute UnifiedImpactEngine on a scenario target."""
    workspace = os.path.join(PI_LITE_ROOT, fixture_root)
    query = UnifiedImpactQuery(
        files=[scenario["target_file"]],
        symbols=[scenario["target_symbol"]],
        workspace_root=workspace,
        include_db=False,
        include_topology=False,
        include_docs=False,
    )
    t0 = time.perf_counter()
    report = await engine.analyze(query)
    duration_ms = (time.perf_counter() - t0) * 1000.0
    return {
        "scenario_id": scenario["scenario_id"],
        "target_file": scenario["target_file"],
        "target_symbol": scenario["target_symbol"],
        "duration_ms": duration_ms,
        "report": report.to_dict(),
    }


def evaluate_manifest(manifest: dict[str, Any], scenario_results: list[dict[str, Any]]) -> dict[str, Any]:
    """Evaluate scenario query results against an individual language ground-truth manifest."""
    language = manifest["language"]
    records = manifest["records"]
    results_by_scenario = {res["scenario_id"]: res for res in scenario_results}

    # Record classifications
    gt_direct = [r for r in records if r.get("is_direct_invocation")]
    gt_indirect = [r for r in records if r.get("is_indirect_dispatch")]
    gt_verified_broad = [r for r in records if r.get("is_verified_broad_impact")]
    gt_candidate_broad = [r for r in records if r.get("is_candidate_broad_impact")]
    gt_negatives = [r for r in records if r.get("is_negative_control")]
    gt_heuristics = [r for r in records if r.get("is_heuristic_candidate")]

    # Accumulators
    tp_direct: Set[int] = set()
    fp_direct: Set[str] = set()
    fn_direct: Set[int] = set()

    tp_indirect: Set[int] = set()
    fn_indirect: Set[int] = set()

    discovered_verified_broad: Set[int] = set()
    discovered_candidate_broad: Set[int] = set()

    negative_control_violations: List[dict[str, Any]] = []
    heuristic_segregation_successes: Set[int] = set()
    heuristic_segregation_failures: Set[int] = set()

    for sc_res in scenario_results:
        sc_id = sc_res["scenario_id"]
        rep = sc_res["report"]
        code_info = rep.get("impacted_code", {}) or {}

        emitted_callers = {normalize_path(c.split("::")[0]) for c in code_info.get("direct_callers", [])}
        emitted_tests = {normalize_path(t.split("::")[0]) for t in code_info.get("tests_affected", [])}
        emitted_candidates = {normalize_path(h.split("::")[0]) for h in code_info.get("heuristic_candidates", [])}
        emitted_invocations = emitted_callers | emitted_tests

        emitted_edges = rep.get("graph_edges", []) or []
        edge_map: Dict[str, List[dict[str, Any]]] = {}
        for edge in emitted_edges:
            src = edge.get("source", "")
            # src can be "symbol:Name@path" or "file:path"
            src_path = src.split("@")[-1].replace("file:", "").replace("symbol:", "").strip()
            norm_src = normalize_path(src_path)
            edge_map.setdefault(norm_src, []).append(edge)

        # Check all records for this scenario
        sc_records = [r for r in records if r.get("scenario_id") == sc_id]

        for rec in sc_records:
            rec_id = rec["id"]
            src_path = normalize_path(rec["source_file"])
            category = rec["category"]

            # Negative Control Verification
            if rec.get("is_negative_control"):
                # Must NOT be in emitted_callers or emitted_tests or verified graph edges
                is_caller = src_path in emitted_callers or src_path in emitted_tests
                has_verified_edge = any(
                    e.get("relationship") in ("calls", "dispatches_indirect")
                    and e.get("confidence", 0.0) >= 0.70
                    for e in edge_map.get(src_path, [])
                )
                if is_caller or has_verified_edge:
                    negative_control_violations.append({
                        "record_id": rec_id,
                        "file": src_path,
                        "reason": "Negative control matched as verified caller or dependency",
                    })

            # Heuristic Candidate Verification
            if rec.get("is_heuristic_candidate"):
                # Should be in heuristic_candidates or low confidence edge, NOT in direct_callers
                in_direct = src_path in emitted_callers
                in_candidates = src_path in emitted_candidates
                has_candidate_edge = any(
                    e.get("confidence", 1.0) < 0.70
                    or e.get("resolution_evidence") in ("HEURISTIC_TEXTUAL", "UNKNOWN")
                    for e in edge_map.get(src_path, [])
                )
                if in_direct:
                    heuristic_segregation_failures.add(rec_id)
                elif in_candidates or has_candidate_edge:
                    heuristic_segregation_successes.add(rec_id)
                    discovered_candidate_broad.add(rec_id)

            # Direct Invocation Verification
            if rec.get("is_direct_invocation"):
                matched = False
                if src_path in emitted_invocations:
                    matched = True
                elif any(
                    e.get("relationship") in ("calls", "covers_test")
                    and e.get("confidence", 0.0) >= 0.70
                    for e in edge_map.get(src_path, [])
                ):
                    matched = True

                if matched:
                    tp_direct.add(rec_id)
                else:
                    fn_direct.add(rec_id)

            # Indirect Dispatch Verification
            if rec.get("is_indirect_dispatch"):
                matched = any(
                    e.get("relationship") == "dispatches_indirect"
                    for e in edge_map.get(src_path, [])
                )
                if matched:
                    tp_indirect.add(rec_id)
                else:
                    fn_indirect.add(rec_id)

            # Broad Impact Verification
            if rec.get("is_verified_broad_impact"):
                matched_broad = False
                if src_path in emitted_invocations:
                    matched_broad = True
                elif any(
                    e.get("relationship") in ("calls", "dispatches_indirect", "covers_test", "exposes_package")
                    and e.get("confidence", 0.0) >= 0.70
                    for e in edge_map.get(src_path, [])
                ):
                    matched_broad = True

                if matched_broad:
                    discovered_verified_broad.add(rec_id)
                    discovered_candidate_broad.add(rec_id)

        # Check for unexpected false positives in emitted callers
        sc_valid_callers = {
            normalize_path(r["source_file"])
            for r in sc_records
            if r.get("is_direct_invocation") or r.get("is_indirect_dispatch")
        }
        for emitted_file in emitted_callers:
            if emitted_file not in sc_valid_callers:
                fp_direct.add(emitted_file)

    # Compute Metrics
    num_gt_direct = len(gt_direct)
    num_tp_direct = len(tp_direct)
    num_fp_direct = len(fp_direct)
    direct_recall = (num_tp_direct / num_gt_direct) if num_gt_direct > 0 else 0.0
    direct_precision = (num_tp_direct / (num_tp_direct + num_fp_direct)) if (num_tp_direct + num_fp_direct) > 0 else (1.0 if num_tp_direct == 0 and num_fp_direct == 0 else 0.0)

    num_gt_indirect = len(gt_indirect)
    num_tp_indirect = len(tp_indirect)
    indirect_recall = (num_tp_indirect / num_gt_indirect) if num_gt_indirect > 0 else 0.0

    num_gt_verified_broad = len(gt_verified_broad)
    num_tp_verified_broad = len(discovered_verified_broad)
    verified_broad_recall = (num_tp_verified_broad / num_gt_verified_broad) if num_gt_verified_broad > 0 else 0.0

    num_gt_candidate_broad = len(gt_candidate_broad)
    num_tp_candidate_broad = len(discovered_candidate_broad)
    candidate_broad_coverage = (num_tp_candidate_broad / num_gt_candidate_broad) if num_gt_candidate_broad > 0 else 0.0

    num_gt_negatives = len(gt_negatives)
    num_violations = len(negative_control_violations)
    negative_rejection_rate = ((num_gt_negatives - num_violations) / num_gt_negatives) if num_gt_negatives > 0 else 1.0

    num_gt_heuristics = len(gt_heuristics)
    num_segregated = len(heuristic_segregation_successes)
    heuristic_segregation_rate = (num_segregated / num_gt_heuristics) if num_gt_heuristics > 0 else 1.0

    return {
        "language": language,
        "total_records": len(records),
        "metrics": {
            "direct_invocation_recall": round(direct_recall, 4),
            "direct_caller_precision": round(direct_precision, 4),
            "indirect_dispatch_recall": round(indirect_recall, 4),
            "verified_broad_impact_recall": round(verified_broad_recall, 4),
            "candidate_inclusive_broad_coverage": round(candidate_broad_coverage, 4),
            "negative_control_rejection_rate": round(negative_rejection_rate, 4),
            "heuristic_segregation_rate": round(heuristic_segregation_rate, 4),
        },
        "counts": {
            "gt_direct": num_gt_direct,
            "tp_direct": num_tp_direct,
            "fp_direct": num_fp_direct,
            "fn_direct": len(fn_direct),
            "gt_indirect": num_gt_indirect,
            "tp_indirect": num_tp_indirect,
            "gt_verified_broad": num_gt_verified_broad,
            "tp_verified_broad": num_tp_verified_broad,
            "gt_candidate_broad": num_gt_candidate_broad,
            "tp_candidate_broad": num_tp_candidate_broad,
            "gt_negatives": num_gt_negatives,
            "negative_violations": num_violations,
            "gt_heuristics": num_gt_heuristics,
            "heuristics_segregated": num_segregated,
        },
        "negative_control_violations": negative_control_violations,
    }


async def run_evaluation(
    manifest_paths: list[str],
    output_path: str | None = None,
) -> dict[str, Any]:
    """Run evaluation across all specified manifests."""
    engine = UnifiedImpactEngine()
    evaluations: List[dict[str, Any]] = []

    for manifest_path in manifest_paths:
        manifest = load_manifest(manifest_path)
        lang = manifest["language"]
        fixture_root = manifest["fixture_root"]
        scenarios = manifest.get("scenarios", [])

        scenario_results = []
        for sc in scenarios:
            res = await execute_scenario(engine, fixture_root, sc)
            scenario_results.append(res)

        eval_result = evaluate_manifest(manifest, scenario_results)
        evaluations.append(eval_result)

    ledger = {
        "milestone": "Phase 11A — Multi-Language Ground Truth Baseline",
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "total_languages": len(evaluations),
        "languages": evaluations,
    }

    if output_path:
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(ledger, f, indent=2)

    return ledger


def print_summary_table(ledger: dict[str, Any]) -> None:
    """Print ASCII summary table of multi-language accuracy metrics."""
    languages = ledger.get("languages", [])
    print("\n" + "=" * 98)
    print(f"{'LANGUAGE':<14} | {'DIRECT REC':<10} | {'PRECISION':<10} | {'INDIR REC':<10} | {'BROAD REC':<10} | {'INCL COV':<10} | {'NEG REJ':<10} | {'STATUS'}")
    print("-" * 98)
    for lang_res in sorted(languages, key=lambda x: x["language"]):
        lang = lang_res["language"]
        m = lang_res["metrics"]
        d_rec = f"{m['direct_invocation_recall'] * 100:.1f}%"
        prec = f"{m['direct_caller_precision'] * 100:.1f}%"
        ind_rec = f"{m['indirect_dispatch_recall'] * 100:.1f}%"
        b_rec = f"{m['verified_broad_impact_recall'] * 100:.1f}%"
        i_cov = f"{m['candidate_inclusive_broad_coverage'] * 100:.1f}%"
        neg_rej = f"{m['negative_control_rejection_rate'] * 100:.1f}%"

        # Status
        if m["negative_control_rejection_rate"] < 1.0:
            status = "FAIL (NEG_HALLUCINATION)"
        elif m["direct_invocation_recall"] > 0:
            status = "RESOLVED (ACTIVE)"
        else:
            status = "BASELINE (READY_FOR_ADAPTER)"

        print(f"{lang:<14} | {d_rec:<10} | {prec:<10} | {ind_rec:<10} | {b_rec:<10} | {i_cov:<10} | {neg_rej:<10} | {status}")
    print("=" * 98 + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate Pi Lite Phase 11 multi-language semantic accuracy.")
    parser.add_argument("--manifest", type=str, help="Specific manifest JSON file to evaluate.")
    parser.add_argument("--language", type=str, default="all", help="Language to evaluate ('all' or specific e.g. 'rust', 'go').")
    parser.add_argument("--output", type=str, default=DEFAULT_LEDGER_OUTPUT, help="Output path for accuracy ledger JSON.")
    parser.add_argument("--fail-on-negatives", action="store_true", default=True, help="Exit non-zero if negative control violated.")
    args = parser.parse_args()

    if args.manifest:
        manifest_files = [args.manifest]
    elif args.language != "all":
        target = os.path.join(DEFAULT_MANIFEST_DIR, f"manifest_{args.language}.json")
        if not os.path.isfile(target):
            print(f"Error: manifest file {target} does not exist.")
            return 1
        manifest_files = [target]
    else:
        manifest_files = sorted([
            os.path.join(DEFAULT_MANIFEST_DIR, f)
            for f in os.listdir(DEFAULT_MANIFEST_DIR)
            if f.startswith("manifest_") and f.endswith(".json")
        ])

    print(f"Running Phase 11 evaluation across {len(manifest_files)} language manifest(s)...")
    ledger = asyncio.run(run_evaluation(manifest_files, args.output))
    print_summary_table(ledger)

    if args.output:
        print(f"Accuracy ledger saved to: {args.output}")

    # Check for negative control violations
    total_violations = sum(len(l.get("negative_control_violations", [])) for l in ledger["languages"])
    if total_violations > 0 and args.fail_on_negatives:
        print(f"FAILED: Detected {total_violations} negative control violation(s) (semantic hallucinations)!")
        return 2

    return 0


if __name__ == "__main__":
    sys.exit(main())

