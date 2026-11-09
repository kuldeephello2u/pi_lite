#!/usr/bin/env python3
"""evaluate_phase11_accuracy.py: Multi-Language Semantic Accuracy Evaluator for Pi Lite Phase 11.

Evaluates impact analysis accuracy across 11 programming languages:
Python, Rust, Go, JavaScript, TypeScript, Java, PHP, Dart/Flutter, Kotlin, C#, and C++.

Tracks:
1. Direct Invocation Recall & Undefined Precision (N/A when TP+FP=0)
2. Indirect Dispatch Recall
3. Verified Broad Impact Recall
4. Candidate-Inclusive Broad Coverage
5. Negative Control Rejection Rate (Distinguishing Verified Discriminating vs Vacuous Rejection)
6. Heuristic Candidate Segregation Rate
7. Total Prediction Counts
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
import time
from typing import Any, Dict, List, Optional, Set, Tuple

# Ensure pi_lite repository root is in sys.path
PI_LITE_ROOT = "/home/kuldeep/Desktop/code/pi_lite"
if PI_LITE_ROOT not in sys.path:
    sys.path.insert(0, PI_LITE_ROOT)

from mcp_server.impact.engine import UnifiedImpactEngine
from mcp_server.impact.models import UnifiedImpactQuery

DEFAULT_MANIFEST_DIR = os.path.join(PI_LITE_ROOT, "docs/architecture/phase11/manifests")
TRANSFER_MANIFEST_DIR = os.path.join(PI_LITE_ROOT, "docs/architecture/phase11/manifests_transfer")
SEMANTIC_HOLDOUT_MANIFEST_DIR = os.path.join(PI_LITE_ROOT, "docs/architecture/phase11/manifests_semantic_holdout")
VAL_MANIFEST_DIR = os.path.join(PI_LITE_ROOT, "docs/architecture/phase11/manifests_val")
DEFAULT_LEDGER_OUTPUT = os.path.join(PI_LITE_ROOT, "docs/architecture/phase11/phase11_baseline_accuracy_ledger.json")


def normalize_path(p: str) -> str:
    """Normalize file path for cross-platform comparison."""
    if not p:
        return ""
    return p.replace("\\", "/").strip("./")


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


def edge_matches_target(edge: dict[str, Any], rec: dict[str, Any], scenario: dict[str, Any]) -> bool:
    """Verify full target identity (container + symbol + file) matching."""
    expected_container = rec.get("target_container") or scenario.get("target_container")
    expected_symbol = rec.get("target_symbol") or scenario.get("target_symbol")
    expected_file = normalize_path(rec.get("target_file") or scenario.get("target_file", ""))

    target_str = edge.get("target", "")
    attrs = edge.get("attributes", {}) or {}

    # Extract target file if present
    target_file = ""
    target_sym_full = target_str
    if "@" in target_str:
        target_sym_full, target_file = target_str.split("@", 1)
        target_sym_full = target_sym_full.replace("symbol:", "").replace("file:", "").strip()
        target_file = normalize_path(target_file)

    # Check file match if expected_file and target_file are both present
    if expected_file and target_file:
        if target_file != expected_file and not expected_file.endswith(target_file) and not target_file.endswith(expected_file):
            implementor_files = [normalize_path(f) for f in attrs.get("implemented_by_files", [])]
            if not (edge.get("relationship") == "dispatches_indirect" and any(f == expected_file or expected_file.endswith(f) or f.endswith(expected_file) for f in implementor_files)):
                return False

    # Extract container and symbol
    edge_container = attrs.get("container_class")
    edge_symbol = target_sym_full
    if "::" in target_sym_full:
        edge_container, edge_symbol = target_sym_full.split("::", 1)

    # Check symbol match
    if expected_symbol:
        if edge_symbol != expected_symbol and expected_symbol not in edge_symbol:
            return False

    # Check container match
    # 1. If record explicitly demands a target_container, edge must supply and match it
    if rec.get("target_container"):
        tgt_c = rec.get("target_container")
        if edge_container != tgt_c and (not edge_container or edge_container.split(".")[-1] != tgt_c):
            implementors = attrs.get("implemented_by", [])
            if not (edge.get("relationship") == "dispatches_indirect" and (tgt_c in implementors or any(i.split(".")[-1] == tgt_c for i in implementors))):
                return False
    # 2. If scenario specifies container and edge provides a container, they must match
    elif expected_container and edge_container:
        if edge_container != expected_container and edge_container.split(".")[-1] != expected_container:
            implementors = attrs.get("implemented_by", [])
            if not (edge.get("relationship") == "dispatches_indirect" and (expected_container in implementors or any(i.split(".")[-1] == expected_container for i in implementors))):
                return False

    return True


def evaluate_manifest(manifest: dict[str, Any], scenario_results: list[dict[str, Any]]) -> dict[str, Any]:
    """Evaluate scenario query results against an individual language ground-truth manifest."""
    language = manifest["language"]
    records = manifest["records"]
    scenario_map = {sc["scenario_id"]: sc for sc in manifest.get("scenarios", [])}

    # Record classifications
    gt_direct = [r for r in records if r.get("is_direct_invocation")]
    gt_prod_direct = [r for r in records if r.get("is_direct_invocation") and not r.get("is_test_coverage")]
    gt_test_coverage = [r for r in records if r.get("is_test_coverage")]
    gt_indirect = [r for r in records if r.get("is_indirect_dispatch")]
    gt_verified_broad = [r for r in records if r.get("is_verified_broad_impact")]
    gt_candidate_broad = [r for r in records if r.get("is_candidate_broad_impact")]
    gt_negatives = [r for r in records if r.get("is_negative_control")]
    gt_heuristics = [r for r in records if r.get("is_heuristic_candidate")]

    # Accumulators
    tp_direct: Set[int] = set()
    tp_prod_direct: Set[int] = set()
    tp_test_coverage: Set[int] = set()
    fp_direct: Set[str] = set()
    tp_call_sites: Set[str] = set()
    fp_call_sites: Set[str] = set()
    tp_caller_files: Set[str] = set()
    fp_caller_files: Set[str] = set()
    tp_source_symbols: Set[str] = set()
    fp_source_symbols: Set[str] = set()
    fn_direct: Set[int] = set()
    fn_prod_direct: Set[int] = set()
    fn_test_coverage: Set[int] = set()

    tp_indirect: Set[int] = set()
    fn_indirect: Set[int] = set()

    discovered_verified_broad: Set[int] = set()
    discovered_candidate_broad: Set[int] = set()

    negative_control_violations: List[dict[str, Any]] = []
    heuristic_segregation_successes: Set[int] = set()
    heuristic_segregation_failures: Set[int] = set()

    total_predicted_callers = 0
    total_predicted_tests = 0
    total_predicted_edges = 0

    for sc_res in scenario_results:
        sc_id = sc_res["scenario_id"]
        scenario = scenario_map.get(sc_id, {})
        rep = sc_res["report"]
        code_info = rep.get("impacted_code", {}) or {}

        emitted_callers = {normalize_path(c.split("::")[0]) for c in code_info.get("direct_callers", [])}
        emitted_tests = {normalize_path(t.split("::")[0]) for t in code_info.get("tests_affected", [])}
        emitted_candidates = {normalize_path(h.split("::")[0]) for h in code_info.get("heuristic_candidates", [])}
        emitted_invocations = emitted_callers | emitted_tests

        emitted_edges = rep.get("graph_edges", []) or []
        total_predicted_callers += len(emitted_callers)
        total_predicted_tests += len(emitted_tests)
        total_predicted_edges += len(emitted_edges)

        edge_map: Dict[str, List[dict[str, Any]]] = {}
        for edge in emitted_edges:
            src = edge.get("source", "")
            src_path = src.split("@")[-1].replace("file:", "").replace("symbol:", "").strip()
            norm_src = normalize_path(src_path)
            edge_map.setdefault(norm_src, []).append(edge)

        # Check all records for this scenario
        sc_records = [r for r in records if r.get("scenario_id") == sc_id]

        for rec in sc_records:
            rec_id = rec["id"]
            src_path = normalize_path(rec["source_file"])

            # Negative Control Verification
            if rec.get("is_negative_control"):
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
                matching_edges = [
                    e for e in edge_map.get(src_path, [])
                    if e.get("relationship") in ("calls", "covers_test")
                    and e.get("confidence", 0.0) >= 0.70
                    and edge_matches_target(e, rec, scenario)
                ]
                if matching_edges:
                    matched = True
                elif src_path in emitted_invocations:
                    if edge_map.get(src_path):
                        matched = any(edge_matches_target(e, rec, scenario) for e in edge_map.get(src_path, []))
                    else:
                        matched = True

                if matched:
                    tp_direct.add(rec_id)
                    if not rec.get("is_test_coverage"):
                        tp_prod_direct.add(rec_id)
                    else:
                        tp_test_coverage.add(rec_id)
                else:
                    fn_direct.add(rec_id)
                    if not rec.get("is_test_coverage"):
                        fn_prod_direct.add(rec_id)
                    else:
                        fn_test_coverage.add(rec_id)

            # Indirect Dispatch Verification
            if rec.get("is_indirect_dispatch"):
                matched = any(
                    e.get("relationship") == "dispatches_indirect"
                    and edge_matches_target(e, rec, scenario)
                    for e in edge_map.get(src_path, [])
                )
                if matched:
                    tp_indirect.add(rec_id)
                else:
                    fn_indirect.add(rec_id)

            # Broad Impact Verification
            if rec.get("is_verified_broad_impact"):
                matched_broad = False
                matching_broad = [
                    e for e in edge_map.get(src_path, [])
                    if e.get("relationship") in ("calls", "dispatches_indirect", "covers_test", "exposes_package")
                    and e.get("confidence", 0.0) >= 0.70
                    and (
                        edge_matches_target(e, rec, scenario)
                        or (rec.get("is_package_exposure") and (
                            (rec.get("target_container") or scenario.get("target_container", "")) in e.get("target", "")
                            or e.get("attributes", {}).get("exposed_symbol") == (rec.get("target_container") or scenario.get("target_container"))
                        ))
                    )
                ]
                if matching_broad:
                    matched_broad = True
                elif src_path in emitted_invocations:
                    if edge_map.get(src_path):
                        matched_broad = any(edge_matches_target(e, rec, scenario) for e in edge_map.get(src_path, []))
                    else:
                        matched_broad = True

                if matched_broad:
                    discovered_verified_broad.add(rec_id)
                    discovered_candidate_broad.add(rec_id)

        # Distinct Call-Site / Call-Expression Precision:
        # Evaluates individual emitted call edges: (source_file, source_symbol, line_number, target_symbol)
        # Each unique ground truth record can match at most ONE emitted callsite expression
        emitted_prod_calls = code_info.get("direct_callers", [])
        sc_gt_prod_records = [r for r in gt_prod_direct if r.get("scenario_id") == sc_id]

        emitted_call_edges = [
            e for e in emitted_edges
            if e.get("relationship") == "calls"
            and not e.get("attributes", {}).get("is_test")
            and "test" not in normalize_path(e.get("source", "").split("@")[-1]).lower()
        ]

        matched_gt_rec_ids: Set[int] = set()

        if emitted_call_edges:
            for c_edge in emitted_call_edges:
                e_src = c_edge.get("source", "")
                e_file = normalize_path(e_src.split("@")[-1].replace("file:", "").replace("symbol:", "").strip())
                e_sym = e_src.split("@")[0].replace("symbol:", "").strip()
                e_line = c_edge.get("attributes", {}).get("line_number") or c_edge.get("line_number") or 1
                e_target = c_edge.get("target", "")
                callsite_id = f"{e_file}::{e_sym}:{e_line} -> {e_target}"

                # Match against an available, unmatched ground-truth direct record
                matched_rec = None
                for rec in sc_gt_prod_records:
                    if rec["id"] in matched_gt_rec_ids:
                        continue
                    r_file = normalize_path(rec["source_file"])
                    r_sym = rec.get("source_symbol")
                    if r_file == e_file:
                        if not r_sym or r_sym == e_sym or r_sym in e_sym:
                            if edge_matches_target(c_edge, rec, scenario):
                                matched_rec = rec
                                break

                if matched_rec is not None:
                    matched_gt_rec_ids.add(matched_rec["id"])
                    tp_call_sites.add(callsite_id)
                else:
                    fp_call_sites.add(callsite_id)
        else:
            for emitted_caller in emitted_prod_calls:
                parts = emitted_caller.split("::")
                e_file = normalize_path(parts[0])
                e_sym = parts[-1]
                e_cls = parts[1] if len(parts) >= 3 else None
                matched = False
                for rec in sc_gt_prod_records:
                    if rec["id"] in matched_gt_rec_ids:
                        continue
                    r_file = normalize_path(rec["source_file"])
                    r_sym = rec.get("source_symbol")
                    if r_file == e_file:
                        if not r_sym or r_sym == e_sym or r_sym in e_sym or (e_cls and r_sym in e_cls):
                            matched = True
                            matched_gt_rec_ids.add(rec["id"])
                            break
                if matched:
                    tp_call_sites.add(emitted_caller)
                else:
                    fp_call_sites.add(emitted_caller)

        # Source-Symbol Level Precision:
        # Evaluates unique containing source functions / methods (source_file, source_symbol)
        emitted_source_symbols = set(emitted_prod_calls)
        for e_sym_id in emitted_source_symbols:
            parts = e_sym_id.split("::")
            e_file = normalize_path(parts[0])
            e_sym = parts[-1]
            e_cls = parts[1] if len(parts) >= 3 else None
            matched = False
            for rec in sc_gt_prod_records:
                r_file = normalize_path(rec["source_file"])
                r_sym = rec.get("source_symbol")
                if r_file == e_file:
                    if not r_sym or r_sym == e_sym or r_sym in e_sym or (e_cls and r_sym in e_cls):
                        matched = True
                        break
            if matched:
                tp_source_symbols.add(e_sym_id)
            else:
                fp_source_symbols.add(e_sym_id)

        # Check caller-file granularity precision:
        # Unique files containing production direct callers
        emitted_caller_files = {normalize_path(c.split("::")[0]) for c in emitted_prod_calls}
        sc_gt_caller_files = {normalize_path(r["source_file"]) for r in sc_gt_prod_records}
        sc_valid_callers = {
            normalize_path(r["source_file"])
            for r in sc_records
            if r.get("is_direct_invocation") or r.get("is_indirect_dispatch")
        }
        for f in emitted_caller_files:
            if f in sc_gt_caller_files:
                tp_caller_files.add(f)
            elif f not in sc_valid_callers:
                fp_caller_files.add(f)
                fp_direct.add(f)

    # Compute Metrics with Undefined Precision Handling
    num_gt_direct = len(gt_direct)
    num_tp_direct = len(tp_direct)
    direct_recall = (num_tp_direct / num_gt_direct) if num_gt_direct > 0 else 0.0

    num_gt_prod_direct = len(gt_prod_direct)
    num_tp_prod_direct = len(tp_prod_direct)
    prod_direct_recall = (num_tp_prod_direct / num_gt_prod_direct) if num_gt_prod_direct > 0 else 0.0

    num_gt_test_coverage = len(gt_test_coverage)
    num_tp_test_coverage = len(tp_test_coverage)
    test_coverage_recall = (num_tp_test_coverage / num_gt_test_coverage) if num_gt_test_coverage > 0 else 0.0

    # Call-site direct precision (TP = matched call sites, FP = spurious call sites)
    num_tp_cs = len(tp_call_sites)
    num_fp_cs = len(fp_call_sites)
    if (num_tp_cs + num_fp_cs) == 0:
        call_site_direct_precision: Optional[float] = None
    else:
        call_site_direct_precision = round(num_tp_cs / (num_tp_cs + num_fp_cs), 4)

    # Source-symbol direct precision (TP = matched caller symbols, FP = spurious caller symbols)
    num_tp_sym = len(tp_source_symbols)
    num_fp_sym = len(fp_source_symbols)
    if (num_tp_sym + num_fp_sym) == 0:
        source_symbol_direct_precision: Optional[float] = None
    else:
        source_symbol_direct_precision = round(num_tp_sym / (num_tp_sym + num_fp_sym), 4)

    # Caller-file direct precision (TP = matched caller files, FP = spurious caller files)
    num_tp_cf = len(tp_caller_files)
    num_fp_cf = len(fp_caller_files)
    if (num_tp_cf + num_fp_cf) == 0:
        caller_file_direct_precision: Optional[float] = None
    else:
        caller_file_direct_precision = round(num_tp_cf / (num_tp_cf + num_fp_cf), 4)

    gt_unique_caller_files = {normalize_path(r["source_file"]) for r in gt_prod_direct}

    # Baseline direct_caller_precision (preserved for backward compatibility with established contract)
    num_fp_direct = len(fp_direct)
    if (num_tp_direct + num_fp_direct) == 0:
        direct_precision: Optional[float] = None
    else:
        direct_precision = round(num_tp_direct / (num_tp_direct + num_fp_direct), 4)

    num_gt_indirect = len(gt_indirect)
    num_tp_indirect = len(tp_indirect)
    indirect_recall: Optional[float] = round(num_tp_indirect / num_gt_indirect, 4) if num_gt_indirect > 0 else None

    num_gt_verified_broad = len(gt_verified_broad)
    num_tp_verified_broad = len(discovered_verified_broad)
    verified_broad_recall = (num_tp_verified_broad / num_gt_verified_broad) if num_gt_verified_broad > 0 else 0.0

    num_gt_candidate_broad = len(gt_candidate_broad)
    num_tp_candidate_broad = len(discovered_candidate_broad)
    candidate_broad_coverage = (num_tp_candidate_broad / num_gt_candidate_broad) if num_gt_candidate_broad > 0 else 0.0

    num_gt_negatives = len(gt_negatives)
    num_violations = len(negative_control_violations)

    # Requirement A: Distinguish verified discriminating rejection from vacuous rejection
    total_predictions = total_predicted_callers + total_predicted_tests + total_predicted_edges
    is_vacuous_pass = (total_predictions == 0)

    if num_violations > 0:
        negative_rejection_status = "VIOLATION"
        negative_rejection_rate = round((num_gt_negatives - num_violations) / num_gt_negatives, 4)
    elif is_vacuous_pass:
        negative_rejection_status = "VACUOUS_PASS (0 predictions)"
        negative_rejection_rate = 1.0
    else:
        negative_rejection_status = "VERIFIED_DISCRIMINATING"
        negative_rejection_rate = 1.0

    num_gt_heuristics = len(gt_heuristics)
    num_segregated = len(heuristic_segregation_successes)
    heuristic_segregation_rate = (num_segregated / num_gt_heuristics) if num_gt_heuristics > 0 else 1.0

    return {
        "language": language,
        "total_records": len(records),
        "prediction_counts": {
            "predicted_callers": total_predicted_callers,
            "predicted_tests": total_predicted_tests,
            "predicted_graph_edges": total_predicted_edges,
            "total_predictions": total_predictions,
        },
        "metrics": {
            "call_site_direct_precision": call_site_direct_precision,
            "source_symbol_direct_precision": source_symbol_direct_precision,
            "caller_file_direct_precision": caller_file_direct_precision,
            "production_direct_call_recall": round(prod_direct_recall, 4),
            "caller_file_direct_recall": round(num_tp_cf / len(gt_unique_caller_files), 4) if gt_unique_caller_files else 0.0,
            "test_coverage_recall": round(test_coverage_recall, 4),
            "combined_direct_invocation_recall": round(direct_recall, 4),
            "direct_invocation_recall": round(direct_recall, 4),
            "direct_caller_precision": direct_precision,  # baseline direct precision (preserved for established contract)
            "indirect_dispatch_recall": indirect_recall,  # null if gt_indirect is empty
            "verified_broad_impact_recall": round(verified_broad_recall, 4),
            "candidate_inclusive_broad_coverage": round(candidate_broad_coverage, 4),
            "negative_control_rejection_rate": negative_rejection_rate,
            "negative_control_status": negative_rejection_status,
            "is_negative_rejection_vacuous": is_vacuous_pass,
            "heuristic_segregation_rate": round(heuristic_segregation_rate, 4),
        },
        "counts": {
            "tp_direct_call_sites": num_tp_cs,
            "fp_direct_call_sites": num_fp_cs,
            "tp_source_symbols": num_tp_sym,
            "fp_source_symbols": num_fp_sym,
            "tp_caller_files": num_tp_cf,
            "fp_caller_files": num_fp_cf,
            "gt_caller_files": len(gt_unique_caller_files),
            "gt_direct": num_gt_direct,
            "tp_direct": num_tp_direct,
            "fp_direct": num_fp_cs,
            "fn_direct": len(fn_direct),
            "gt_production_direct": num_gt_prod_direct,
            "tp_production_direct": num_tp_prod_direct,
            "fn_production_direct": len(fn_prod_direct),
            "gt_test_coverage": num_gt_test_coverage,
            "tp_test_coverage": num_tp_test_coverage,
            "fn_test_coverage": len(fn_test_coverage),
            "gt_indirect": num_gt_indirect,
            "tp_indirect": num_tp_indirect,
            "fn_indirect": len(fn_indirect),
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
    dataset_name: str = "dev",
) -> dict[str, Any]:
    """Run evaluation across all specified manifests."""
    engine = UnifiedImpactEngine()
    evaluations: List[dict[str, Any]] = []

    for manifest_path in manifest_paths:
        manifest = load_manifest(manifest_path)
        fixture_root = manifest["fixture_root"]
        scenarios = manifest.get("scenarios", [])

        scenario_results = []
        for sc in scenarios:
            res = await execute_scenario(engine, fixture_root, sc)
            scenario_results.append(res)

        eval_result = evaluate_manifest(manifest, scenario_results)
        evaluations.append(eval_result)

    ledger = {
        "milestone": f"Phase 11A.1 — Multi-Language Ground Truth Baseline ({dataset_name})",
        "dataset": dataset_name,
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
    """Print ASCII summary table of multi-language accuracy metrics with honest call-site vs file precision."""
    languages = ledger.get("languages", [])
    print("\n" + "=" * 138)
    print(f"{'LANGUAGE':<12} | {'PREDICTIONS':<11} | {'CS PREC':<9} | {'SYM PREC':<9} | {'FILE PREC':<9} | {'PROD REC':<8} | {'TEST REC':<8} | {'INDIR REC':<10} | {'BROAD REC':<9} | {'NEG REJ':<15} | {'STATUS'}")
    print("-" * 138)
    for lang_res in sorted(languages, key=lambda x: x["language"]):
        lang = lang_res["language"]
        m = lang_res["metrics"]
        preds = lang_res.get("prediction_counts", {}).get("total_predictions", 0)

        cs_prec = f"{m['call_site_direct_precision'] * 100:.1f}%" if m.get("call_site_direct_precision") is not None else "N/A"
        sym_prec = f"{m['source_symbol_direct_precision'] * 100:.1f}%" if m.get("source_symbol_direct_precision") is not None else "N/A"
        f_prec = f"{m['caller_file_direct_precision'] * 100:.1f}%" if m.get("caller_file_direct_precision") is not None else "N/A"
        prod_rec = f"{m['production_direct_call_recall'] * 100:.1f}%"
        test_rec = f"{m['test_coverage_recall'] * 100:.1f}%"

        # Indirect recall with explicit null handling
        if m.get("indirect_dispatch_recall") is None:
            ind_rec = "N/A (0 gt)"
        else:
            ind_rec = f"{m['indirect_dispatch_recall'] * 100:.1f}%"

        b_rec = f"{m['verified_broad_impact_recall'] * 100:.1f}%"

        # Negative rejection qualification
        if m.get("is_negative_rejection_vacuous"):
            neg_rej = "VACUOUS (0)"
        elif m["negative_control_rejection_rate"] < 1.0:
            neg_rej = f"FAIL ({m['negative_control_rejection_rate'] * 100:.1f}%)"
        else:
            neg_rej = "100.0% (DISCRIM)"

        # Status
        if m["negative_control_rejection_rate"] < 1.0:
            status = "FAIL (HALLUCINATION)"
        elif m["direct_invocation_recall"] > 0:
            status = "ACTIVE_RESOLVED"
        else:
            status = "BASELINE (PREC=N/A, VACUOUS_NEG)"

        print(f"{lang:<12} | {preds:<11} | {cs_prec:<9} | {sym_prec:<9} | {f_prec:<9} | {prod_rec:<8} | {test_rec:<8} | {ind_rec:<10} | {b_rec:<9} | {neg_rej:<15} | {status}")
    print("=" * 138 + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate Pi Lite Phase 11 multi-language semantic accuracy.")
    parser.add_argument("--manifest", type=str, help="Specific manifest JSON file to evaluate.")
    parser.add_argument("--language", type=str, default="all", help="Language to evaluate ('all' or specific e.g. 'rust', 'go').")
    parser.add_argument("--dataset", type=str, choices=["dev", "transfer", "holdout", "val"], default="dev", help="Dataset to evaluate: 'dev', 'transfer', 'holdout', or 'val'.")
    parser.add_argument("--manifest-dir", type=str, help="Custom manifest directory.")
    parser.add_argument("--output", type=str, default=DEFAULT_LEDGER_OUTPUT, help="Output path for accuracy ledger JSON.")
    parser.add_argument("--fail-on-negatives", action="store_true", default=True, help="Exit non-zero if negative control violated.")
    args = parser.parse_args()

    if args.manifest_dir:
        manifest_dir = args.manifest_dir
    elif args.dataset == "holdout":
        manifest_dir = SEMANTIC_HOLDOUT_MANIFEST_DIR
    elif args.dataset == "val":
        manifest_dir = VAL_MANIFEST_DIR
    elif args.dataset == "transfer":
        manifest_dir = TRANSFER_MANIFEST_DIR
    else:
        manifest_dir = DEFAULT_MANIFEST_DIR

    if args.manifest:
        manifest_files = [args.manifest]
    elif args.language != "all":
        target = os.path.join(manifest_dir, f"manifest_{args.language}.json")
        if not os.path.isfile(target):
            print(f"Error: manifest file {target} does not exist.")
            return 1
        manifest_files = [target]
    else:
        if not os.path.isdir(manifest_dir):
            print(f"Error: manifest directory {manifest_dir} does not exist.")
            return 1
        manifest_files = sorted([
            os.path.join(manifest_dir, f)
            for f in os.listdir(manifest_dir)
            if f.startswith("manifest_") and f.endswith(".json")
        ])

    print(f"Running Phase 11 evaluation across {len(manifest_files)} {args.dataset} manifest(s)...")
    ledger = asyncio.run(run_evaluation(manifest_files, args.output, dataset_name=args.dataset))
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
