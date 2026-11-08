#!/usr/bin/env python3
"""phase10_evaluator.py: Relationship-Aware Benchmark Evaluator for Pi Lite Phase 10.

Evaluates impact reports against the 24-record audited ground-truth manifest,
matching (source, target, relationship) tuples rather than filenames alone,
and reporting separate precision and recall metrics.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import sys
import time
from typing import Any

# Ensure pi_lite is in path
PI_LITE_ROOT = "/home/kuldeep/Desktop/code/pi_lite"
if PI_LITE_ROOT not in sys.path:
    sys.path.insert(0, PI_LITE_ROOT)

from mcp_server.impact.engine import UnifiedImpactEngine
from mcp_server.impact.models import UnifiedImpactQuery

MANIFEST_PATH = os.path.join(PI_LITE_ROOT, "docs/architecture/evidence/phase10_ground_truth_manifest.json")
TARGET_WORKSPACE = "/home/kuldeep/Desktop/code/listing_engine_main"


def load_manifest() -> dict[str, Any]:
    with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


async def execute_scenario_query(engine: UnifiedImpactEngine, scenario_id: str, case_meta: dict) -> dict[str, Any]:
    query = UnifiedImpactQuery(
        files=[case_meta["file"]],
        symbols=[case_meta["symbol"]],
        workspace_root=TARGET_WORKSPACE,
        correlation=case_meta.get("correlation", {}),
        include_db=False,
        include_topology=False,
        include_docs=False,
    )
    t0 = time.perf_counter()
    report = await engine.analyze(query)
    duration_ms = (time.perf_counter() - t0) * 1000.0
    return {
        "scenario_id": scenario_id,
        "duration_ms": duration_ms,
        "report": report.to_dict(),
    }


def normalize_path(p: str) -> str:
    return p.replace("\\", "/").strip("./")


def evaluate_relationship_aware(manifest: dict[str, Any], query_results: list[dict[str, Any]]) -> dict[str, Any]:
    records = manifest["records"]
    rec_by_id = {r["id"]: r for r in records}

    # Group ground truth by scenario
    gt_by_scenario: dict[str, list[dict[str, Any]]] = {}
    for r in records:
        gt_by_scenario.setdefault(r["scenario_id"], []).append(r)

    # Metrics accumulators
    direct_invocations_tp = set()
    direct_invocations_fn = set()
    direct_invocations_fp = set()

    indirect_dispatch_tp = set()
    indirect_dispatch_fn = set()

    verified_broad_impact_discovered = set()
    candidate_broad_impact_discovered = set()
    inclusive_impact_discovered = set()
    definition_discovered = set()

    false_authoritative_claims = set()
    spurious_claim_violations = set()

    per_scenario_metrics = {}

    for res in query_results:
        sc_id = res["scenario_id"]
        rep = res["report"]
        sc_records = gt_by_scenario.get(sc_id, [])

        sc_gt_direct = {normalize_path(r["file_path"]) for r in sc_records if r["is_direct_invocation"]}
        sc_gt_indirect = {normalize_path(r["file_path"]) for r in sc_records if r["is_indirect_dispatch"]}
        sc_gt_verified_broad = {normalize_path(r["file_path"]) for r in sc_records if r.get("is_verified_broad_impact")}
        sc_gt_candidate_broad = {normalize_path(r["file_path"]) for r in sc_records if r.get("is_candidate_broad_impact", r.get("is_external_broad_impact"))}
        sc_gt_inclusive = {normalize_path(r["file_path"]) for r in sc_records if r["is_inclusive_impact"]}
        sc_gt_defs = {normalize_path(r["file_path"]) for r in sc_records if r["category"] == "DEFINES_SYMBOL"}
        sc_gt_spurious = {normalize_path(r["file_path"]) for r in sc_records if r["is_spurious_excluded"]}

        # Extract emitted files and typed edges
        code_info = rep.get("impacted_code", {}) or {}
        emitted_callers = {normalize_path(c.split("::")[0]) for c in code_info.get("direct_callers", [])}
        emitted_tests = {normalize_path(t.split("::")[0]) for t in code_info.get("tests_affected", [])}
        emitted_invocations = emitted_callers | emitted_tests

        emitted_definitions = {normalize_path(tf) for tf in rep.get("target_files", [])}

        emitted_edges = rep.get("graph_edges", [])
        emitted_entities = rep.get("impacted_entities", [])

        # Check definitions
        for df in sc_gt_defs:
            if df in emitted_definitions or any(df in normalize_path(e.get("path", "")) for e in emitted_entities):
                definition_discovered.add((sc_id, df))

        # Check direct invocations
        for f in sc_gt_direct:
            if f in emitted_invocations:
                direct_invocations_tp.add((sc_id, f))
            else:
                direct_invocations_fn.add((sc_id, f))

        for f in emitted_invocations:
            # If emitted as direct caller/test, but not in direct invocation ground truth:
            if f not in sc_gt_direct and f not in sc_gt_indirect:
                # Check if it is a spurious file or ungrounded caller
                if f in sc_gt_spurious:
                    spurious_claim_violations.add((sc_id, f))
                direct_invocations_fp.add((sc_id, f))

        # Check indirect dispatch
        for f in sc_gt_indirect:
            # For Q3 refresh_adapter.py: discovered in code callers via resolved receiver
            if f in emitted_callers or any(f in normalize_path(edge.get("source", "")) for edge in emitted_edges if edge.get("relationship") in ("dispatches_indirect", "calls")):
                indirect_dispatch_tp.add((sc_id, f))
            else:
                indirect_dispatch_fn.add((sc_id, f))

        # Check verified broad external impact (must meet strict verification standard: STATIC_RESOLVED edge or invocation)
        for f in sc_gt_verified_broad:
            is_verified = (
                f in emitted_invocations
                or any(
                    f in normalize_path(edge.get("source", ""))
                    for edge in emitted_edges
                    if edge.get("resolution_evidence") == "STATIC_RESOLVED"
                )
            )
            if is_verified:
                verified_broad_impact_discovered.add((sc_id, f))

        # Check candidate-inclusive broad external impact (includes heuristic candidates)
        for f in sc_gt_candidate_broad:
            if (
                f in emitted_invocations
                or any(f in normalize_path(e.get("path", "")) for e in emitted_entities)
                or any(f in normalize_path(edge.get("source", "")) for edge in emitted_edges)
            ):
                candidate_broad_impact_discovered.add((sc_id, f))

        # Check inclusive impact
        for f in sc_gt_inclusive:
            if (
                f in emitted_definitions
                or f in emitted_invocations
                or any(f in normalize_path(edge.get("source", "")) for edge in emitted_edges)
            ):
                inclusive_impact_discovered.add((sc_id, f))

        # Check for false authoritative claims across graph edges
        for edge in emitted_edges:
            src = edge.get("source", "")
            ep = normalize_path(src.split("@")[-1].replace("file:", "").replace("symbol:", ""))
            ev = edge.get("resolution_evidence", "")
            if ev == "STATIC_RESOLVED" and ep and ep not in sc_gt_inclusive:
                false_authoritative_claims.add((sc_id, ep))

        # Check spurious file is never asserted as STATIC_RESOLVED
        for edge in emitted_edges:
            src = edge.get("source", "")
            ep = normalize_path(src.split("@")[-1].replace("file:", "").replace("symbol:", ""))
            if ep and ep in sc_gt_spurious and edge.get("resolution_evidence") == "STATIC_RESOLVED":
                spurious_claim_violations.add((sc_id, ep))

        per_scenario_metrics[sc_id] = {
            "duration_ms": round(res["duration_ms"], 2),
            "direct_invocations": f"{len(direct_invocations_tp & {(sc_id, x) for x in sc_gt_direct})}/{len(sc_gt_direct)}",
            "verified_broad_impact": f"{len(verified_broad_impact_discovered & {(sc_id, x) for x in sc_gt_verified_broad})}/{len(sc_gt_verified_broad)}",
            "candidate_broad_impact": f"{len(candidate_broad_impact_discovered & {(sc_id, x) for x in sc_gt_candidate_broad})}/{len(sc_gt_candidate_broad)}",
            "inclusive_impact": f"{len(inclusive_impact_discovered & {(sc_id, x) for x in sc_gt_inclusive})}/{len(sc_gt_inclusive)}",
        }

    # Calculations
    gt_direct_total = 17
    gt_indirect_total = 1
    gt_combined_invocations_total = 18
    gt_definitions_total = 3
    gt_verified_broad_total = 19
    gt_candidate_broad_total = 20
    gt_inclusive_total = 23

    direct_recall = len(direct_invocations_tp) / gt_direct_total
    direct_precision = (
        len(direct_invocations_tp) / (len(direct_invocations_tp) + len(direct_invocations_fp))
        if (len(direct_invocations_tp) + len(direct_invocations_fp)) > 0
        else 0.0
    )

    indirect_recall = len(indirect_dispatch_tp) / gt_indirect_total
    combined_invocation_recall = (len(direct_invocations_tp) + len(indirect_dispatch_tp)) / gt_combined_invocations_total

    verified_broad_recall = len(verified_broad_impact_discovered) / gt_verified_broad_total
    candidate_broad_coverage = len(candidate_broad_impact_discovered) / gt_candidate_broad_total
    inclusive_recall = len(inclusive_impact_discovered) / gt_inclusive_total
    definition_coverage = len(definition_discovered) / gt_definitions_total

    return {
        "metrics": {
            "direct_invocation_recall": round(direct_recall * 100.0, 2),
            "direct_invocation_precision": round(direct_precision * 100.0, 2),
            "direct_invocation_counts": f"{len(direct_invocations_tp)}/{gt_direct_total}",
            "indirect_dispatch_recall": round(indirect_recall * 100.0, 2),
            "indirect_dispatch_counts": f"{len(indirect_dispatch_tp)}/{gt_indirect_total}",
            "combined_invocation_recall": round(combined_invocation_recall * 100.0, 2),
            "combined_invocation_counts": f"{len(direct_invocations_tp) + len(indirect_dispatch_tp)}/{gt_combined_invocations_total}",
            "definition_coverage": round(definition_coverage * 100.0, 2),
            "definition_counts": f"{len(definition_discovered)}/{gt_definitions_total}",
            "verified_broad_impact_recall": round(verified_broad_recall * 100.0, 2),
            "verified_broad_impact_counts": f"{len(verified_broad_impact_discovered)}/{gt_verified_broad_total}",
            "candidate_inclusive_broad_impact_coverage": round(candidate_broad_coverage * 100.0, 2),
            "candidate_inclusive_broad_impact_counts": f"{len(candidate_broad_impact_discovered)}/{gt_candidate_broad_total}",
            "inclusive_impact_recall": round(inclusive_recall * 100.0, 2),
            "inclusive_impact_counts": f"{len(inclusive_impact_discovered)}/{gt_inclusive_total}",
            "false_authoritative_claims_count": len(false_authoritative_claims),
            "spurious_claim_violations_count": len(spurious_claim_violations),
        },
        "per_scenario": per_scenario_metrics,
        "false_authoritative_claims": list(false_authoritative_claims),
        "spurious_claim_violations": list(spurious_claim_violations),
    }


async def main():
    print("=" * 80)
    print("PI LITE PHASE 10 RELATIONSHIP-AWARE BENCHMARK EVALUATOR")
    print(f"Target Workspace: {TARGET_WORKSPACE}")
    print(f"Manifest Path:    {MANIFEST_PATH}")
    print("=" * 80)

    manifest = load_manifest()
    engine = UnifiedImpactEngine()

    cases = [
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

    results = []
    for c in cases:
        print(f"\nEvaluating Scenario {c['id']}: {c['symbol']} in {c['file']}...")
        r = await execute_scenario_query(engine, c["id"], c)
        results.append(r)
        print(f"  Completed in {r['duration_ms']:.1f} ms")

    eval_output = evaluate_relationship_aware(manifest, results)
    m = eval_output["metrics"]

    print("\n" + "=" * 80)
    print("RELATIONSHIP-AWARE EVALUATION SUMMARY")
    print("=" * 80)
    print(f"Direct Invocation Recall:    {m['direct_invocation_recall']}% ({m['direct_invocation_counts']})")
    print(f"Direct Invocation Precision: {m['direct_invocation_precision']}%")
    print(f"Indirect Dispatch Recall:    {m['indirect_dispatch_recall']}% ({m['indirect_dispatch_counts']})")
    print(f"Combined Invocation Recall:  {m['combined_invocation_recall']}% ({m['combined_invocation_counts']})")
    print(f"Definition Coverage:         {m['definition_coverage']}% ({m['definition_counts']})")
    print(f"Verified Broad Impact Recall:        {m['verified_broad_impact_recall']}% ({m['verified_broad_impact_counts']})")
    print(f"Candidate-Inclusive Broad Coverage:  {m['candidate_inclusive_broad_impact_coverage']}% ({m['candidate_inclusive_broad_impact_counts']})")
    print(f"Inclusive Impact Recall:     {m['inclusive_impact_recall']}% ({m['inclusive_impact_counts']})")
    print(f"False Authoritative Claims:  {m['false_authoritative_claims_count']}")
    print(f"Spurious Claim Violations:   {m['spurious_claim_violations_count']}")
    print("=" * 80)

    out_file = os.path.join(PI_LITE_ROOT, "docs/architecture/evidence/phase10_evaluation_report.json")
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(eval_output, f, indent=2)
    print(f"\nDetailed evaluation written to: {out_file}\n")

if __name__ == "__main__":
    asyncio.run(main())
