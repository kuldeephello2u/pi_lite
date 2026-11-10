#!/usr/bin/env python3
"""evaluate_phase12a_real_repo.py: Independent Real-Repository Accuracy Qualification Harness for Pi Lite Phase 12A.

Evaluates Pi Lite's semantic impact analysis engine against real-world open-source repositories:
- Python: pallets/click
- TypeScript: colinhacks/zod
- Java: square/javapoet
- C++: fmtlib/fmt

Tracks:
1. Exact TP, FP, FN, TN counts
2. Precision, Recall, Negative Rejection Rate
3. Resource efficiency: Cold latency, Warm p50/p95 latency, Peak RSS
4. Defect taxonomy classification (Category A, B, C, D)
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
import resource
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Set, Tuple

PI_LITE_ROOT = Path(__file__).resolve().parent.parent
if str(PI_LITE_ROOT) not in sys.path:
    sys.path.insert(0, str(PI_LITE_ROOT))

from mcp_server.impact.engine import UnifiedImpactEngine
from mcp_server.impact.models import UnifiedImpactQuery

DEFAULT_MANIFEST_DIR = PI_LITE_ROOT / "docs" / "architecture" / "phase12" / "manifests_real_repo"
DEFAULT_OUTPUT = PI_LITE_ROOT / "docs" / "architecture" / "phase12" / "phase12a_baseline_qualification_report.json"
DEFAULT_ADJUDICATION_LEDGER = PI_LITE_ROOT / "docs" / "architecture" / "phase12" / "phase12a_manifest_adjudication_ledger.json"


def normalize_path(p: str) -> str:
    if not p:
        return ""
    return p.replace("\\", "/").strip("./")


def match_record_in_report(rec: Dict[str, Any], scenario: Dict[str, Any], report_dict: Dict[str, Any]) -> bool:
    category = rec.get("category")
    src_file = normalize_path(rec.get("source_file", ""))
    src_sym = rec.get("source_symbol")
    edges = report_dict.get("graph_edges", [])
    impacted_code = report_dict.get("impacted_code", {})
    if not isinstance(impacted_code, dict):
        impacted_code = {}

    if category == "DEFINES_TARGET":
        for e in edges:
            if e.get("relationship") == "declares_method":
                return True
        symbols_analyzed = impacted_code.get("symbols_analyzed", [])
        if rec.get("target_symbol") in symbols_analyzed:
            return True
        return False

    elif category == "CALLS_DIRECT":
        for e in edges:
            if e.get("relationship") == "calls":
                src = e.get("source", "")
                if src_file and src_file in src:
                    if not src_sym or src_sym in src:
                        return True
        return False

    elif category == "DISPATCHES_INDIRECT":
        for e in edges:
            if e.get("relationship") in ("dispatches_indirect", "connects_to"):
                src = e.get("source", "")
                if src_file and src_file in src:
                    return True
        return False

    elif category == "TEST_COVERAGE":
        for e in edges:
            if e.get("relationship") in ("covers_test", "calls") and e.get("attributes", {}).get("is_test"):
                src = e.get("source", "")
                if src_file and src_file in src:
                    return True
            elif e.get("relationship") == "covers_test":
                src = e.get("source", "")
                if src_file and src_file in src:
                    return True
        tests_list = impacted_code.get("tests_affected", [])
        for t in tests_list:
            if src_file and src_file in str(t):
                return True
        return False

    elif category == "EXPOSES_PACKAGE":
        for e in edges:
            if e.get("relationship") == "exposes_package":
                src = e.get("source", "")
                if src_file and src_file in src:
                    return True
        return False

    elif category == "NEGATIVE_CONTROL":
        # Negative control should NOT match any edge or caller
        for e in edges:
            src = e.get("source", "")
            if src_file and src_file in src and src_sym and src_sym in src:
                return True  # If found, negative control was erroneously triggered (FP)
        for c in impacted_code.get("direct_callers", []):
            if src_file and src_file in c and src_sym and src_sym in c:
                return True
        return False

    return False


async def evaluate_manifest(
    engine: UnifiedImpactEngine,
    manifest_path: Path,
) -> Dict[str, Any]:
    with open(manifest_path, "r", encoding="utf-8") as f:
        manifest = json.load(f)

    repo_info = manifest.get("repository", {})
    fixture_root_rel = manifest.get("fixture_root", "")
    fixture_root = PI_LITE_ROOT / fixture_root_rel

    if not fixture_root.is_dir():
        return {
            "language": manifest.get("language"),
            "repository": repo_info,
            "status": "SKIPPED_NOT_FOUND",
            "error": f"Repository directory not found on disk: {fixture_root}",
        }

    scenarios_results = []
    total_tp = 0
    total_fp = 0
    total_fn = 0
    total_tn = 0

    all_defects = []

    # Load adjudication ledger if available
    adjudicated_invalid: Set[Tuple[str, int]] = set()
    if DEFAULT_ADJUDICATION_LEDGER.is_file():
        try:
            with open(DEFAULT_ADJUDICATION_LEDGER, "r", encoding="utf-8") as f:
                adj_data = json.load(f)
                for item in adj_data.get("adjudicated_records", []):
                    if item.get("adjudication_status") == "INVALID_EXPECTED_POSITIVE":
                        adjudicated_invalid.add((item.get("repository", ""), item.get("record_id", -1)))
        except Exception:
            pass

    for sc in manifest.get("scenarios", []):
        target_file = sc["target_file"]
        target_symbol = sc["target_symbol"]

        # Cold query
        t0 = time.perf_counter()
        cold_report = await engine.analyze(
            UnifiedImpactQuery(
                files=[target_file],
                symbols=[target_symbol],
                workspace_root=str(fixture_root),
                include_db=False,
                include_topology=False,
                include_docs=False,
            )
        )
        cold_latency_ms = (time.perf_counter() - t0) * 1000.0
        peak_rss_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0

        # Warm queries (5 iterations)
        warm_latencies = []
        for _ in range(5):
            tw0 = time.perf_counter()
            await engine.analyze(
                UnifiedImpactQuery(
                    files=[target_file],
                    symbols=[target_symbol],
                    workspace_root=str(fixture_root),
                    include_db=False,
                    include_topology=False,
                    include_docs=False,
                )
            )
            warm_latencies.append((time.perf_counter() - tw0) * 1000.0)

        warm_latencies.sort()
        p50_latency_ms = warm_latencies[len(warm_latencies) // 2]
        p95_latency_ms = warm_latencies[int(len(warm_latencies) * 0.95)]

        report_dict = cold_report.to_dict()
        edges_emitted = len(report_dict.get("graph_edges", []))

        # Evaluate records
        sc_tp = 0
        sc_fp = 0
        sc_fn = 0
        sc_tn = 0
        records_detail = []

        scenario_records = [r for r in manifest.get("records", []) if r.get("scenario_id") == sc.get("scenario_id")]

        for rec in scenario_records:
            matched = match_record_in_report(rec, sc, report_dict)
            cat = rec.get("category")

            rec_id = rec.get("id")
            is_adj_invalid = (repo_info.get("name", ""), rec_id) in adjudicated_invalid

            if cat == "NEGATIVE_CONTROL":
                if matched:
                    # Negative control was NOT rejected -> False Positive
                    sc_fp += 1
                    status = "FALSE_POSITIVE"
                else:
                    # Negative control was successfully rejected -> True Negative
                    sc_tn += 1
                    status = "TRUE_NEGATIVE"
            else:
                if matched:
                    sc_tp += 1
                    status = "TRUE_POSITIVE"
                else:
                    sc_fn += 1
                    status = "FALSE_NEGATIVE"
                    if is_adj_invalid:
                        status = "FALSE_NEGATIVE (ADJUDICATED_INVALID_RECORD)"

            rec_entry: Dict[str, Any] = {
                "record_id": rec_id,
                "category": cat,
                "source_file": rec.get("source_file"),
                "source_symbol": rec.get("source_symbol"),
                "status": status,
            }
            if is_adj_invalid:
                rec_entry["adjudication"] = "INVALID_EXPECTED_POSITIVE (Verified absent in repository source; excluded from valid positive denominator in adjudicated scoring)"
            records_detail.append(rec_entry)

        # Defect diagnostics: only log unadjudicated genuine adapter defects
        unadjudicated_fns = [
            r for r in records_detail
            if r["category"] != "NEGATIVE_CONTROL" and "FALSE_NEGATIVE" in r["status"] and not r.get("adjudication")
        ]
        if unadjudicated_fns or edges_emitted == 0:
            for u in unadjudicated_fns:
                all_defects.append({
                    "category": "Unresolved Candidate Extraction",
                    "code": f"{manifest.get('language', '').upper()}_UNRESOLVED_CALLSITE",
                    "description": f"Callsite {u.get('source_file')}::{u.get('source_symbol')} not emitted by adapter.",
                    "impact": "Unrecovered relationship in real-repository analysis.",
                })

        total_tp += sc_tp
        total_fp += sc_fp
        total_fn += sc_fn
        total_tn += sc_tn

        scenarios_results.append({
            "scenario_id": sc.get("scenario_id"),
            "target_file": target_file,
            "target_symbol": target_symbol,
            "cold_latency_ms": round(cold_latency_ms, 2),
            "warm_p50_ms": round(p50_latency_ms, 2),
            "warm_p95_ms": round(p95_latency_ms, 2),
            "peak_rss_mb": round(peak_rss_mb, 2),
            "edges_emitted": edges_emitted,
            "tp": sc_tp,
            "fp": sc_fp,
            "fn": sc_fn,
            "tn": sc_tn,
            "records": records_detail,
        })

    precision = round(total_tp / (total_tp + total_fp), 4) if (total_tp + total_fp) > 0 else None
    recall = round(total_tp / (total_tp + total_fn), 4) if (total_tp + total_fn) > 0 else 0.0
    neg_rejection = round(total_tn / (total_tn + total_fp), 4) if (total_tn + total_fp) > 0 else 1.0

    total_adjudicated_fn = sum(
        1 for sc_res in scenarios_results for r in sc_res.get("records", [])
        if r["category"] != "NEGATIVE_CONTROL" and "FALSE_NEGATIVE" in r["status"] and not r.get("adjudication")
    )
    recall_adjudicated = round(total_tp / (total_tp + total_adjudicated_fn), 4) if (total_tp + total_adjudicated_fn) > 0 else 0.0

    return {
        "language": manifest.get("language"),
        "repository": repo_info,
        "status": "QUALIFIED",
        "scenarios": scenarios_results,
        "metrics": {
            "tp": total_tp,
            "fp": total_fp,
            "fn": total_fn,
            "tn": total_tn,
            "precision": precision,
            "recall": recall,
            "negative_control_rejection_rate": neg_rejection,
            "adjudicated_fn": total_adjudicated_fn,
            "adjudicated_recall": recall_adjudicated,
            "frozen_manifest_metrics": {
                "tp": total_tp,
                "fp": total_fp,
                "fn": total_fn,
                "tn": total_tn,
                "precision": precision,
                "recall": recall,
                "negative_control_rejection_rate": neg_rejection,
            },
            "independently_adjudicated_metrics": {
                "tp": total_tp,
                "fp": total_fp,
                "fn": total_adjudicated_fn,
                "tn": total_tn,
                "precision": precision,
                "recall": recall_adjudicated,
                "negative_control_rejection_rate": neg_rejection,
            },
        },
        "defects": all_defects,
    }


def run_manifest_in_subprocess(manifest_path: Path) -> Dict[str, Any]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(PI_LITE_ROOT) + (os.pathsep + env["PYTHONPATH"] if "PYTHONPATH" in env else "")
    cmd = [
        sys.executable,
        "-c",
        (
            "import asyncio, json, sys, os; "
            f"sys.path.insert(0, '{PI_LITE_ROOT}'); "
            "from scripts.evaluate_phase12a_real_repo import evaluate_manifest_isolated; "
            "res = asyncio.run(evaluate_manifest_isolated(sys.argv[1])); "
            "print('__ISOLATED_RESULT_START__' + json.dumps(res) + '__ISOLATED_RESULT_END__')"
        ),
        str(manifest_path.resolve()),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=str(PI_LITE_ROOT), env=env)
    if proc.returncode != 0:
        return {
            "status": "ERROR",
            "error": proc.stderr or proc.stdout,
        }
    stdout = proc.stdout
    start_tag = "__ISOLATED_RESULT_START__"
    end_tag = "__ISOLATED_RESULT_END__"
    if start_tag in stdout and end_tag in stdout:
        json_str = stdout.split(start_tag)[1].split(end_tag)[0]
        return json.loads(json_str)
    return json.loads(stdout)


async def evaluate_manifest_isolated(manifest_path_str: str) -> Dict[str, Any]:
    manifest_path = Path(manifest_path_str)
    engine = UnifiedImpactEngine()
    return await evaluate_manifest(engine, manifest_path)


async def run_qualification(
    manifest_dir: Path = DEFAULT_MANIFEST_DIR,
    output_path: Optional[Path] = DEFAULT_OUTPUT,
    use_subprocess: bool = True,
    milestone: str = "Phase 12A.3 — Real-Repository Generalization First-Run Qualification Report",
) -> Dict[str, Any]:
    manifest_files = sorted(list(manifest_dir.glob("manifest_*.json")))

    results = []
    if use_subprocess:
        for mf in manifest_files:
            res = run_manifest_in_subprocess(mf)
            results.append(res)
    else:
        engine = UnifiedImpactEngine()
        for mf in manifest_files:
            res = await evaluate_manifest(engine, mf)
            results.append(res)

    report = {
        "milestone": milestone,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "repositories_evaluated": len(results),
        "results": results,
    }

    if output_path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)

    return report


def print_qualification_table(report: Dict[str, Any]) -> None:
    print("\n" + "=" * 130)
    print("PHASE 12A — REAL-REPOSITORY ACCURACY QUALIFICATION CERTIFICATION REPORT")
    print("=" * 130)
    header = (
        f"{'REPOSITORY':<22} | {'LANG':<6} | {'COLD(ms)':<8} | {'WARM p50':<8} | {'RSS(MB)':<7} | "
        f"{'EDGES':<5} | {'TP':<2} | {'FP':<2} | {'FN':<2} | {'PREC':<6} | {'FROZEN':<7} | {'ADJUDICATED':<11} | {'NEG REJ':<7}"
    )
    print(header)
    print("-" * 130)

    tot_tp = 0
    tot_fp = 0
    tot_fn = 0
    tot_tn = 0
    tot_adj_fn = 0

    for r in report.get("results", []):
        if r.get("status") == "ERROR":
            print(f"ERROR evaluating {r.get('error', 'unknown error')}")
            continue

        repo_name = r.get("repository", {}).get("name", "unknown")
        lang = r.get("language", "")
        metrics = r.get("metrics", {})
        scs = r.get("scenarios", [{}])[0]

        cold_ms = scs.get("cold_latency_ms", 0.0)
        p50_ms = scs.get("warm_p50_ms", 0.0)
        rss_mb = scs.get("peak_rss_mb", 0.0)
        edges = scs.get("edges_emitted", 0)

        tp = metrics.get("tp", 0)
        fp = metrics.get("fp", 0)
        fn = metrics.get("fn", 0)
        adj_fn = metrics.get("adjudicated_fn", fn)
        prec = f"{metrics.get('precision')*100:.1f}%" if metrics.get("precision") is not None else "N/A"
        rec = f"{metrics.get('recall')*100:.1f}%" if metrics.get("recall") is not None else "N/A"
        adj_rec = f"{metrics.get('adjudicated_recall')*100:.1f}%" if metrics.get("adjudicated_recall") is not None else rec
        neg = f"{metrics.get('negative_control_rejection_rate')*100:.1f}%" if metrics.get("negative_control_rejection_rate") is not None else "N/A"

        tot_tp += tp
        tot_fp += fp
        tot_fn += fn
        tot_tn += metrics.get("tn", 0)
        tot_adj_fn += adj_fn

        print(
            f"{repo_name:<22} | {lang:<6} | {cold_ms:<8.1f} | {p50_ms:<8.1f} | {rss_mb:<7.1f} | "
            f"{edges:<5} | {tp:<2} | {fp:<2} | {fn:<2} | {prec:<6} | {rec:<7} | {adj_rec:<11} | {neg:<7}"
        )
    print("=" * 130)

    overall_frozen_rec = (tot_tp / (tot_tp + tot_fn)) * 100.0 if (tot_tp + tot_fn) > 0 else 0.0
    overall_adj_rec = (tot_tp / (tot_tp + tot_adj_fn)) * 100.0 if (tot_tp + tot_adj_fn) > 0 else 0.0
    overall_prec = (tot_tp / (tot_tp + tot_fp)) * 100.0 if (tot_tp + tot_fp) > 0 else 100.0
    overall_neg = (tot_tn / (tot_tn + tot_fp)) * 100.0 if (tot_tn + tot_fp) > 0 else 100.0

    print(f"OVERALL FROZEN MANIFEST SCORE:     {tot_tp} TP, {tot_fp} FP, {tot_fn} FN (Recall: {overall_frozen_rec:.1f}%, Precision: {overall_prec:.1f}%, Neg Rejection: {overall_neg:.1f}%)")
    print(f"OVERALL INDEPENDENTLY ADJUDICATED: {tot_tp} TP, {tot_fp} FP, {tot_adj_fn} FN (Recall: {overall_adj_rec:.1f}%, Precision: {overall_prec:.1f}%, Neg Rejection: {overall_neg:.1f}%)")
    print("=" * 130 + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate Pi Lite on real-world repositories.")
    parser.add_argument("--manifest-dir", type=Path, default=DEFAULT_MANIFEST_DIR)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument(
        "--milestone",
        type=str,
        default="Phase 12A.3 — Real-Repository Generalization First-Run Qualification Report",
    )
    args = parser.parse_args()

    report = asyncio.run(run_qualification(args.manifest_dir, args.output, milestone=args.milestone))
    print_qualification_table(report)


if __name__ == "__main__":
    main()
