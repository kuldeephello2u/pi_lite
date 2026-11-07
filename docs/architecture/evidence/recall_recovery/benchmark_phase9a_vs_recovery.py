#!/usr/bin/env python3
"""benchmark_phase9a_vs_recovery.py: Comparative benchmark between Phase 9A Baseline (af49c56)
and Phase 9B Targeted Recall Recovery on Listing Engine."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import time

TARGET_WORKSPACE = "/home/kuldeep/Desktop/code/listing_engine_main"
PHASE9A_BASELINE = "/tmp/pi_lite_phase9a_baseline"
PHASE9B_FEATURE = "/home/kuldeep/Desktop/code/pi_lite"

# Frozen, deduplicated benchmark cases
CASES = [
    {
        "id": "Q1",
        "domain": "Amazon submission pipeline changes",
        "description": "Live mutation submission pipeline (SpApiSubmissionAdapter.execute_live_submission)",
        "file": "catalog/amazon/submission.py",
        "symbol": "execute_live_submission",
        "argument_filter": None,
        "correlation": {},
        "ground_truth_code": {
            "catalog/amazon/submission.py",
            "catalog/amazon/family_executor.py",
            "catalog/amazon/qualify_phase11c3.py",
            "catalog/services/amazon_service.py",
        },
        "ground_truth_tests": {
            "tests/test_adversarial_mutation_safety.py",
            "tests/test_sp_api_exact_approval_and_reconciliation.py",
            "tests/test_sp_api_submission_adapter.py",
            "tests/test_live_mutation_boundary_guards.py",
            "tests/test_p0_workstream1_invariants.py",
            "tests/legacy_phase11c/test_phase11c3_qualification.py",
            "tests/legacy_phase11c/test_phase11c10_family_execution.py",
        },
    },
    {
        "id": "Q2",
        "domain": "Local catalogue/recovery contract dependencies",
        "description": "Atomic submission synchronisation and RecoveryEnvelope contract key linkage",
        "file": "catalog/storage/submission_sync.py",
        "symbol": "record_atomic_submission_sync",
        "argument_filter": None,
        "correlation": {"contract_key": "canonical_payload_sha256"},
        "ground_truth_code": {
            "catalog/storage/submission_sync.py",
            "catalog/storage/replay_sync.py",
            "catalog/regulatory/execute_pipeline.py",
        },
        "ground_truth_tests": {
            "tests/catalog/storage/test_submission_sync.py",
        },
    },
    {
        "id": "Q3",
        "domain": "SKU verification/readback changes",
        "description": "Listing status reconciliation and readback state verification",
        "file": "catalog/reconciliation/reconciler.py",
        "symbol": "reconcile",
        "argument_filter": None,
        "correlation": {},
        "ground_truth_code": {
            "catalog/reconciliation/reconciler.py",
            "catalog/reconciliation/refresh_adapter.py",
            "catalog/preflight/engine.py",
            "catalog/cli.py",
            "catalog/reconciliation/__init__.py",
        },
        "ground_truth_tests": {
            "tests/test_listing_status_reconciliation.py",
            "tests/test_explainable_listing_preflight.py",
            "tests/test_durable_notification_ingestion.py",
            "tests/test_governed_marketplace_refresh.py",
        },
    },
]


def run_engine_query(pi_lite_root: str, case: dict, warm_iterations: int = 5) -> dict:
    payload = {
        "file": case["file"],
        "symbol": case["symbol"],
        "argument_filter": case.get("argument_filter"),
        "correlation": case.get("correlation", {}),
    }
    case_json = json.dumps(payload)
    worker_script = f"""
import asyncio
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, {repr(pi_lite_root)})

from mcp_server.impact.engine import UnifiedImpactEngine
from mcp_server.impact.models import UnifiedImpactQuery

async def main():
    case_data = json.loads({repr(case_json)})
    workspace_root = {repr(TARGET_WORKSPACE)}
    engine = UnifiedImpactEngine()

    query_kwargs = dict(
        files=[case_data["file"]],
        symbols=[case_data["symbol"]],
        workspace_root=workspace_root,
        correlation=case_data.get("correlation", {{}}),
        include_db=False,
        include_topology=False,
        include_docs=False,
    )
    if "argument_filter" in case_data and case_data["argument_filter"]:
        query_kwargs["argument_filter"] = case_data["argument_filter"]

    query = UnifiedImpactQuery(**query_kwargs)

    cold_ms = 0.0
    warm_latencies = []
    report = None

    # 1 cold run + {warm_iterations} warm runs
    for i in range(1 + {warm_iterations}):
        t0 = time.perf_counter()
        report = await engine.analyze(query)
        dt = (time.perf_counter() - t0) * 1000.0
        if i == 0:
            cold_ms = dt
        else:
            warm_latencies.append(dt)

    warm_latencies.sort()
    p50 = warm_latencies[len(warm_latencies) // 2]
    p95 = warm_latencies[-1]

    report_dict = report.to_dict()

    out = {{
        "cold_ms": cold_ms,
        "p50_ms": p50,
        "p95_ms": p95,
        "report": report_dict,
    }}
    print("===RESULT_JSON_START===")
    print(json.dumps(out))
    print("===RESULT_JSON_END===")

asyncio.run(main())
"""
    res = subprocess.run([sys.executable, "-c", worker_script], capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"Engine query failed: {res.stderr}\nOutput: {res.stdout}")

    raw = res.stdout
    start_marker = "===RESULT_JSON_START==="
    end_marker = "===RESULT_JSON_END==="
    if start_marker not in raw or end_marker not in raw:
        raise RuntimeError(f"Could not parse engine output: {raw}\nStderr: {res.stderr}")

    json_str = raw.split(start_marker)[1].split(end_marker)[0].strip()
    return json.loads(json_str)


def extract_evaluation_metrics(report_dict: dict, ground_truth_all: set[str], ground_truth_tests: set[str], root_path: str):
    root = Path(root_path)
    found_files = set()
    found_tests = set()
    false_authoritative_claims = set()
    stale_facts = set()

    for tf in report_dict.get("target_files", []):
        found_files.add(tf.replace("\\", "/").strip("./"))

    code_info = report_dict.get("impacted_code", {}) or {}
    for caller in code_info.get("direct_callers", []):
        p = caller.split("::")[0].replace("\\", "/").strip("./")
        if p:
            found_files.add(p)
    for test in code_info.get("tests_affected", []):
        p = test.split("::")[0].replace("\\", "/").strip("./")
        if p:
            found_files.add(p)
            found_tests.add(p)

    # Check entities and edges for resolution evidence and authoritative claims
    for entity in report_dict.get("impacted_entities", []):
        ep = entity.get("path", "").replace("\\", "/").strip("./")
        res_ev = entity.get("resolution_evidence", "")
        if ep:
            found_files.add(ep)
            if res_ev == "STATIC_RESOLVED":
                if ep not in ground_truth_all:
                    false_authoritative_claims.add(ep)
            if not (root / ep).is_file():
                stale_facts.add(ep)

    for edge in report_dict.get("graph_edges", []):
        src = edge.get("source", "")
        res_ev = edge.get("resolution_evidence", "")
        src_path = ""
        if "@" in src:
            src_path = src.split("@")[1].strip()
        elif src.startswith("file:"):
            src_path = src.replace("file:", "").strip()

        if src_path:
            norm_src = src_path.replace("\\", "/").strip("./")
            found_files.add(norm_src)
            # Check if claimed as verified STATIC_RESOLVED
            if res_ev == "STATIC_RESOLVED":
                if norm_src not in ground_truth_all:
                    false_authoritative_claims.add(norm_src)

            # Check if file exists on disk (stale check)
            if not (root / norm_src).is_file():
                stale_facts.add(norm_src)

    tp = found_files & ground_truth_all
    fp = found_files - ground_truth_all
    fn = ground_truth_all - found_files

    precision = len(tp) / len(found_files) if found_files else 0.0
    recall = len(tp) / len(ground_truth_all) if ground_truth_all else 0.0
    tests_found_cnt = len(found_tests & ground_truth_tests)

    json_str = json.dumps(report_dict)
    context_bytes = len(json_str.encode("utf-8"))
    tokens_est = context_bytes // 4

    meta = report_dict.get("metrics", {})
    files_inspected = meta.get("files_scanned") or report_dict.get("files_scanned") or len(found_files)

    return {
        "found_files": sorted(found_files),
        "true_positives": sorted(tp),
        "false_positives": sorted(fp),
        "false_negatives": sorted(fn),
        "precision": precision,
        "recall": recall,
        "tests_found": f"{tests_found_cnt}/{len(ground_truth_tests)}",
        "tests_found_num": tests_found_cnt,
        "tests_total_num": len(ground_truth_tests),
        "false_authoritative": sorted(false_authoritative_claims),
        "stale_facts": sorted(stale_facts),
        "context_bytes": context_bytes,
        "tokens_est": tokens_est,
        "files_inspected": files_inspected,
        "is_partial": report_dict.get("is_partial", False),
        "warnings": [w.get("code") for w in report_dict.get("warnings", [])],
        "answerability": report_dict.get("answerability", "COMPLETE"),
        "unresolved_count": len(report_dict.get("unresolved_callsites", [])),
    }


def main():
    print("=" * 80)
    print("COMPARATIVE BENCHMARK: PHASE 9A BASELINE vs PHASE 9B TARGETED RECALL RECOVERY")
    print(f"Target Workspace: {TARGET_WORKSPACE}")
    print(f"Baseline Root:   {PHASE9A_BASELINE} (af49c56)")
    print(f"Recovery Root:   {PHASE9B_FEATURE} (feat/targeted-recall-recovery)")
    print("=" * 80)

    results = []

    base_tp_total = 0
    base_gt_total = 0
    base_recalls = []

    feat_tp_total = 0
    feat_gt_total = 0
    feat_recalls = []

    for case in CASES:
        cid = case["id"]
        gt_all = case["ground_truth_code"] | case["ground_truth_tests"]
        gt_tests = case["ground_truth_tests"]

        print(f"\n--- Running Scenario {cid}: {case['domain']} ---")

        # 1. Baseline
        base_res = run_engine_query(PHASE9A_BASELINE, case, warm_iterations=5)
        base_metrics = extract_evaluation_metrics(base_res["report"], gt_all, gt_tests, TARGET_WORKSPACE)
        base_metrics["cold_ms"] = base_res["cold_ms"]
        base_metrics["p50_ms"] = base_res["p50_ms"]
        base_metrics["p95_ms"] = base_res["p95_ms"]

        # 2. Recovery
        feat_res = run_engine_query(PHASE9B_FEATURE, case, warm_iterations=5)
        feat_metrics = extract_evaluation_metrics(feat_res["report"], gt_all, gt_tests, TARGET_WORKSPACE)
        feat_metrics["cold_ms"] = feat_res["cold_ms"]
        feat_metrics["p50_ms"] = feat_res["p50_ms"]
        feat_metrics["p95_ms"] = feat_res["p95_ms"]

        base_tp_total += len(base_metrics["true_positives"])
        base_gt_total += len(gt_all)
        base_recalls.append(base_metrics["recall"])

        feat_tp_total += len(feat_metrics["true_positives"])
        feat_gt_total += len(gt_all)
        feat_recalls.append(feat_metrics["recall"])

        case_summary = {
            "id": cid,
            "domain": case["domain"],
            "ground_truth_count": len(gt_all),
            "baseline": base_metrics,
            "recovery": feat_metrics,
        }
        results.append(case_summary)

        print(f"Baseline: Recall {base_metrics['recall']*100:.1f}%, Precision {base_metrics['precision']*100:.1f}%, Tests {base_metrics['tests_found']}, Cold {base_metrics['cold_ms']:.1f}ms, p50 {base_metrics['p50_ms']:.1f}ms, Bytes {base_metrics['context_bytes']}")
        print(f"Recovery: Recall {feat_metrics['recall']*100:.1f}%, Precision {feat_metrics['precision']*100:.1f}%, Tests {feat_metrics['tests_found']}, Cold {feat_metrics['cold_ms']:.1f}ms, p50 {feat_metrics['p50_ms']:.1f}ms, Bytes {feat_metrics['context_bytes']}")
        print(f"Delta Recall: +{(feat_metrics['recall'] - base_metrics['recall'])*100:.1f}%")
        print(f"False Authoritative Claims: Baseline={len(base_metrics['false_authoritative'])}, Recovery={len(feat_metrics['false_authoritative'])}")
        print(f"Stale Facts: Baseline={len(base_metrics['stale_facts'])}, Recovery={len(feat_metrics['stale_facts'])}")

    base_macro_recall = (sum(base_recalls) / len(base_recalls)) * 100.0
    feat_macro_recall = (sum(feat_recalls) / len(feat_recalls)) * 100.0

    base_micro_recall = (base_tp_total / base_gt_total) * 100.0
    feat_micro_recall = (feat_tp_total / feat_gt_total) * 100.0

    print("\n" + "=" * 80)
    print("AGGREGATE RECALL SUMMARY")
    print(f"Phase 9A Baseline: Macro Recall = {base_macro_recall:.1f}% | Micro Recall = {base_micro_recall:.1f}% ({base_tp_total}/{base_gt_total})")
    print(f"Phase 9B Recovery: Macro Recall = {feat_macro_recall:.1f}% | Micro Recall = {feat_micro_recall:.1f}% ({feat_tp_total}/{feat_gt_total})")
    print("=" * 80)

    out_path = Path("/home/kuldeep/.gemini/antigravity/brain/300aa132-4a5f-4c5b-bbdb-487e679aad1f/scratch/benchmark_phase9b_results.json")
    payload = {
        "macro_recall": {
            "baseline": base_macro_recall,
            "recovery": feat_macro_recall,
        },
        "micro_recall": {
            "baseline": base_micro_recall,
            "recovery": feat_micro_recall,
            "baseline_counts": f"{base_tp_total}/{base_gt_total}",
            "recovery_counts": f"{feat_tp_total}/{feat_gt_total}",
        },
        "cases": results,
    }
    out_path.write_text(json.dumps(payload, indent=2))
    print(f"Benchmark results written to: {out_path}")
    print("=" * 80)

if __name__ == "__main__":
    main()
