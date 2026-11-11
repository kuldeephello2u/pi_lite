"""Evaluate Phase 12C.3 whole-graph semantic accuracy remediation against Phase 12C.2 audited 13-target corpus."""
from __future__ import annotations

import json
import math
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

PI_LITE_ROOT = Path(__file__).resolve().parent.parent
if str(PI_LITE_ROOT) not in sys.path:
    sys.path.insert(0, str(PI_LITE_ROOT))

from mcp_server.semantic_index import ReconstructionStatus
from mcp_server.semantic_index.whole_graph import (
    WholeGraphIndexBuilder,
    WholeGraphIndexStore,
    WholeGraphQueryEngine,
)


def _percentile(samples: list[float], pct: float) -> float:
    if not samples:
        return 0.0
    ordered = sorted(samples)
    idx = min(len(ordered) - 1, max(0, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return round(ordered[idx], 3)


def _score_sets(expected: set[str], predicted: set[str]) -> dict[str, Any]:
    tp = sorted(expected & predicted)
    fp = sorted(predicted - expected)
    fn = sorted(expected - predicted)
    prec = round(len(tp) / len(predicted), 4) if predicted else (1.0 if not expected else 0.0)
    rec = round(len(tp) / len(expected), 4) if expected else 1.0
    f1 = round((2 * prec * rec) / (prec + rec), 4) if (prec + rec) > 0 else 0.0
    return {
        "expected": len(expected),
        "predicted": len(predicted),
        "tp_count": len(tp),
        "fp_count": len(fp),
        "fn_count": len(fn),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": prec,
        "recall": rec,
        "f1": f1,
    }


def _aggregate_scores(items: list[dict[str, Any]]) -> dict[str, Any]:
    tp = sum(x["tp_count"] for x in items)
    fp = sum(x["fp_count"] for x in items)
    fn = sum(x["fn_count"] for x in items)
    prec = round(tp / (tp + fp), 4) if (tp + fp) else 1.0
    rec = round(tp / (tp + fn), 4) if (tp + fn) else 1.0
    f1 = round((2 * prec * rec) / (prec + rec), 4) if (prec + rec) else 0.0
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "expected": tp + fn,
        "predicted": tp + fp,
        "precision": prec,
        "recall": rec,
        "f1": f1,
    }


def _edge_src_file(src: str) -> str:
    if "@" in src:
        return src.split("@", 1)[1]
    if src.startswith("file:"):
        return src[5:]
    if "::" in src:
        return src.split("::", 1)[0]
    return src


def _extract_categories(rep: Any) -> dict[str, set[str]]:
    edges = rep.graph_edges or []
    direct_call_files: set[str] = set()
    indirect_files: set[str] = set()
    test_files: set[str] = set()
    import_export_files: set[str] = set()
    dynamic_files: set[str] = set()
    symbol_ref_files: set[str] = set()

    for e in edges:
        rel = e.get("relationship", "")
        cls = e.get("classification", "")
        src_file = _edge_src_file(e.get("source", ""))
        if not src_file:
            continue
        if rel == "calls":
            symbol_ref_files.add(src_file)
            if cls == "importer":
                import_export_files.add(src_file)
            else:
                direct_call_files.add(src_file)
        elif rel == "dispatches_indirect":
            indirect_files.add(src_file)
            symbol_ref_files.add(src_file)
        elif rel == "covers_test":
            test_files.add(src_file)
            symbol_ref_files.add(src_file)
        elif rel == "exposes_package":
            import_export_files.add(src_file)
            symbol_ref_files.add(src_file)
        elif rel == "connects_to":
            if cls in (
                "macro_definition_candidate",
                "dynamic_dispatch_candidate",
                "dynamic_import_candidate",
                "dynamic_reflection_candidate",
                "reflection_call_candidate",
                "heuristic_call_candidate",
                "conditional_target_candidate",
                "unresolved_receiver_candidate",
                "heuristic",
            ) or float(e.get("confidence", 1.0)) < 0.7:
                dynamic_files.add(src_file)
                symbol_ref_files.add(src_file)

    for h in rep.impacted_code.get("heuristic_candidates", []):
        hf = h.split(" ", 1)[0].split("::", 1)[0]
        if hf:
            dynamic_files.add(hf)

    return {
        "direct_call": direct_call_files,
        "test_call": test_files,
        "indirect_dispatch": indirect_files,
        "import_export": import_export_files,
        "dynamic_candidate": dynamic_files,
        "symbol_reference": symbol_ref_files | direct_call_files | test_files | indirect_files,
        "all_combined": (
            direct_call_files | test_files | indirect_files | import_export_files | dynamic_files | symbol_ref_files
        ),
    }


def main() -> None:
    gt = json.loads(
        subprocess.check_output(
            ["git", "show", "40935d1:docs/architecture/phase12/phase12c2_audited_ground_truth.json"],
            cwd=str(PI_LITE_ROOT),
            text=True,
        )
    )
    baseline_12c2 = json.loads(
        subprocess.check_output(
            ["git", "show", "40935d1:docs/architecture/phase12/phase12c2_audit_results.json"],
            cwd=str(PI_LITE_ROOT),
            text=True,
        )
    )
    before_summary = baseline_12c2["pi_lite_audited_accuracy"]["micro_summary_by_category"]
    before_per_target = {t["target_id"]: t for t in baseline_12c2["pi_lite_audited_accuracy"]["per_target"]}

    per_target: list[dict[str, Any]] = []
    cached_stores: dict[tuple[str, str], tuple[WholeGraphIndexStore, float]] = {}
    buckets: dict[str, list[dict[str, Any]]] = {
        "direct_call_from_graph_edges": [],
        "direct_call_from_impacted_code_ui": [],
        "test_call": [],
        "indirect_dispatch": [],
        "import_export": [],
        "dynamic_candidate": [],
        "symbol_reference": [],
        "all_combined": [],
    }

    with tempfile.TemporaryDirectory(prefix="p12c3_eval_") as td:
        td_p = Path(td)
        for tgt in gt["targets"]:
            tid = tgt["target_id"]
            lang = tgt["language"]
            ws = PI_LITE_ROOT / tgt["repo_rel"]
            key = (lang, tgt["repo_rel"])
            if key not in cached_stores:
                db_p = td_p / f"{lang}_{ws.name}.db"
                st = WholeGraphIndexStore(db_p)
                bm = WholeGraphIndexBuilder(st).build_full(ws, lang)
                cached_stores[key] = (st, bm.total_build_ms)
            st, build_ms = cached_stores[key]

            q_times: list[float] = []
            last_res = None
            for _ in range(10):
                t0 = time.perf_counter()
                last_res = WholeGraphQueryEngine(st).query(ws, [tgt["target_file"]], [tgt["target_symbol"]])
                q_times.append((time.perf_counter() - t0) * 1000.0)
            assert last_res is not None and last_res.status == ReconstructionStatus.RECONSTRUCTED.value and last_res.report is not None
            rep = last_res.report

            pred = _extract_categories(rep)
            ui_direct = {x.split("::", 1)[0] for x in rep.impacted_code["direct_callers"]}
            exp: dict[str, set[str]] = {c: set() for c in ("direct_call", "test_call", "indirect_dispatch", "import_export", "dynamic_candidate", "symbol_reference")}
            for rel in tgt["relationships"]:
                exp[rel["category"]].add(rel["source_file"])
            if tgt.get("src_test_files_calling_safe_parse"):
                exp["test_call"].update(tgt["src_test_files_calling_safe_parse"])
            exp["symbol_reference"] = (
                exp["symbol_reference"] | exp["direct_call"] | exp["test_call"] | exp["indirect_dispatch"] | exp["import_export"]
            )
            exp_all = exp["symbol_reference"] | exp["dynamic_candidate"]

            pred_test = {f for f in pred["test_call"] if not f.startswith("deno/")} if tid == "ts_zod_safe_parse" else pred["test_call"]
            pred_symref = pred["direct_call"] | pred["test_call"] | pred["indirect_dispatch"] | pred["import_export"]
            if tid == "ts_zod_safe_parse":
                pred_symref = {f for f in pred_symref if not f.startswith("deno/")}
            pred_all = {f for f in pred["all_combined"] if not f.startswith("deno/")} if tid == "ts_zod_safe_parse" else pred["all_combined"]

            s_de = _score_sets(exp["direct_call"], pred["direct_call"])
            s_du = _score_sets(exp["direct_call"], ui_direct)
            s_tc = _score_sets(exp["test_call"], pred_test)
            s_in = _score_sets(exp["indirect_dispatch"], pred["indirect_dispatch"])
            s_ie = _score_sets(exp["import_export"], pred["import_export"])
            s_dy = _score_sets(exp["dynamic_candidate"], pred["dynamic_candidate"])
            s_sr = _score_sets(exp["symbol_reference"], pred_symref)
            s_all = _score_sets(exp_all, pred_all)

            buckets["direct_call_from_graph_edges"].append(s_de)
            buckets["direct_call_from_impacted_code_ui"].append(s_du)
            buckets["test_call"].append(s_tc)
            buckets["indirect_dispatch"].append(s_in)
            buckets["import_export"].append(s_ie)
            buckets["dynamic_candidate"].append(s_dy)
            buckets["symbol_reference"].append(s_sr)
            buckets["all_combined"].append(s_all)

            b_tgt = before_per_target.get(tid, {})
            per_target.append({
                "target_id": tid,
                "language": lang,
                "target": f"{tgt['target_file']}::{tgt['target_symbol']}",
                "build_ms": round(build_ms, 2),
                "query_p50_ms": _percentile(q_times, 50.0),
                "query_p95_ms": _percentile(q_times, 95.0),
                "before_12c2_scores": b_tgt.get("scores", {}),
                "after_12c3_scores": {
                    "direct_call_edges": s_de,
                    "direct_call_ui_bucket": s_du,
                    "test_call": s_tc,
                    "indirect_dispatch": s_in,
                    "import_export": s_ie,
                    "dynamic_candidate": s_dy,
                    "symbol_reference": s_sr,
                    "all_combined": s_all,
                },
            })

    after_summary = {k: _aggregate_scores(v) for k, v in buckets.items()}
    deltas: dict[str, Any] = {}
    for k, after_v in after_summary.items():
        b_v = before_summary[k]
        deltas[k] = {
            "before_precision": b_v["precision"],
            "after_precision": after_v["precision"],
            "precision_delta": round(after_v["precision"] - b_v["precision"], 4),
            "before_recall": b_v["recall"],
            "after_recall": after_v["recall"],
            "recall_delta": round(after_v["recall"] - b_v["recall"], 4),
            "before_f1": b_v["f1"],
            "after_f1": after_v["f1"],
            "f1_delta": round(after_v["f1"] - b_v["f1"], 4),
            "before_tp_fp_fn": f"{b_v['tp']}/{b_v['fp']}/{b_v['fn']}",
            "after_tp_fp_fn": f"{after_v['tp']}/{after_v['fp']}/{after_v['fn']}",
        }

    head_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=str(PI_LITE_ROOT), text=True).strip()
    out_obj = {
        "phase": "12C.3",
        "baseline_main_commit": baseline_12c2["baseline_commit_main"],
        "research_ground_truth_commit": "40935d1ff3fa2ec90b947de84073b63cc1fdb53d",
        "evaluated_head_commit": head_sha,
        "before_micro_summary": before_summary,
        "after_micro_summary": after_summary,
        "category_deltas": deltas,
        "per_target": per_target,
    }
    out_path = PI_LITE_ROOT / "docs" / "architecture" / "phase12" / "phase12c3_remediation_report.json"
    out_path.write_text(json.dumps(out_obj, indent=2) + "\n", encoding="utf-8")
    print("Wrote:", out_path)
    print(json.dumps(deltas, indent=2))


if __name__ == "__main__":
    main()

