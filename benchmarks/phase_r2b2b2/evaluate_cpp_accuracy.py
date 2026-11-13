"""Phase R2B.2B2 — Independent C++ Semantic Accuracy & Parity Evaluator."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import Any

PI_LITE_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PI_LITE_ROOT) not in sys.path:
    sys.path.insert(0, str(PI_LITE_ROOT))

from benchmarks.phase_r2b2a.run_phase_r2b2a_benchmark import compare_reports
from benchmarks.phase_r2b2b2.clang_ast_oracle import extract_clang_ast_calls
from mcp_server.semantic_index import ReconstructionStatus
from mcp_server.semantic_index.whole_graph import (
    WholeGraphIndexBuilder,
    WholeGraphIndexStore,
    WholeGraphQueryEngine,
)

CORPUS_DIR = PI_LITE_ROOT / "tests" / "fixtures" / "phase_r2b2b2" / "cpp_accuracy_corpus"
MANIFEST_PATH = CORPUS_DIR / "ground_truth_manifest.json"
DEFAULT_OUT_PATH = PI_LITE_ROOT / "benchmarks" / "phase_r2b2b2" / "cpp_accuracy_report.json"


def run_compiler_ground_truth_checks(
    corpus_dir: Path = CORPUS_DIR,
    extra_define: str | None = "ENABLE_EXPERIMENTAL_AUDIT",
    macro_probe: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Use clang++ (dev/audit check only; zero production dependency) to validate C++17 ground truth."""
    clang = shutil.which("clang++")
    if not clang:
        return {"available": False, "reason": "clang++ not found"}

    tu_files = sorted(
        [str(p.relative_to(corpus_dir)) for p in (corpus_dir / "src").glob("*.cpp")]
        + [str(p.relative_to(corpus_dir)) for p in (corpus_dir / "tests").glob("*.cpp")]
    )
    res_default = subprocess.run(
        [clang, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-fsyntax-only", "-Iinclude", *tu_files],
        cwd=str(corpus_dir),
        capture_output=True,
        text=True,
        check=False,
    )
    res_exp_ok = True
    exp_stderr = ""
    if extra_define:
        res_exp = subprocess.run(
            [
                clang,
                "-std=c++17",
                "-Wall",
                "-Wextra",
                "-Werror",
                f"-D{extra_define}",
                "-fsyntax-only",
                "-Iinclude",
                *tu_files,
            ],
            cwd=str(corpus_dir),
            capture_output=True,
            text=True,
            check=False,
        )
        res_exp_ok = res_exp.returncode == 0
        exp_stderr = res_exp.stderr.strip()

    probe_file = (macro_probe or {}).get("file", "src/templates_and_macros.cpp")
    probe_tokens = (macro_probe or {}).get(
        "expected_tokens",
        ["telemetry::emit_event(u)", "telemetry::emit_event(777)"],
    )
    macro_expanded = False
    if (corpus_dir / probe_file).exists() and extra_define:
        prep = subprocess.run(
            [clang, "-std=c++17", "-E", "-P", f"-D{extra_define}", "-Iinclude", probe_file],
            cwd=str(corpus_dir),
            capture_output=True,
            text=True,
            check=False,
        )
        macro_expanded = prep.returncode == 0 and all(tok in prep.stdout for tok in probe_tokens)
    return {
        "available": True,
        "compiler": clang,
        "tu_count": len(tu_files),
        "default_syntax_zero_warnings": res_default.returncode == 0,
        "experimental_macro_syntax_zero_warnings": res_exp_ok,
        "macro_and_ifdef_preprocessor_verified": macro_expanded,
        "default_stderr": res_default.stderr.strip(),
        "experimental_stderr": exp_stderr,
    }


_KIND_TO_EDGE_CLASSES: dict[str, set[str]] = {
    "direct_caller": {"direct_call", "direct_caller"},
    "test_caller": {"test_coverage", "test_caller"},
    "indirect_dispatch": {"indirect_dispatch"},
    "package_export_exposure": {"package_export_exposure"},
    "conditional_compilation_candidate": {"conditional_compilation_candidate"},
    "dynamic_dispatch_candidate": {"dynamic_dispatch_candidate"},
    "unresolved": {"unresolved"},
}


def _edge_matches_kind(edge: dict[str, Any], kind: str) -> bool:
    cls = str(edge.get("classification") or "")
    rel = str(edge.get("relationship") or "")
    if cls in _KIND_TO_EDGE_CLASSES.get(kind, {kind}):
        return True
    if kind == "package_export_exposure" and rel == "exposes_package":
        return True
    if kind == "test_caller" and rel == "tests":
        return True
    return False


def _edge_matches_sub(edge: dict[str, Any], substr: str) -> bool:
    hay = " ".join(
        str(x or "")
        for x in (
            edge.get("source"),
            edge.get("target"),
            edge.get("evidence"),
            edge.get("classification"),
        )
    )
    return substr in hay


def _entity_matches_sub(ent: dict[str, Any], substr: str) -> bool:
    hay = " ".join(str(x or "") for x in (ent.get("id"), ent.get("name"), ent.get("path"), ent.get("classification")))
    return substr in hay


def _conf_bucket_for_kind(kind: str) -> str:
    if kind in ("direct_caller", "direct_call", "test_caller", "test_coverage"):
        return "verified_direct"
    if kind == "indirect_dispatch":
        return "indirect_dispatch"
    if kind == "conditional_compilation_candidate":
        return "conditional"
    if kind == "dynamic_dispatch_candidate":
        return "heuristic_candidate"
    if kind == "unresolved":
        return "unresolved"
    if kind == "package_export_exposure":
        return "package_export_exposure"
    return "other"


def _conf_bucket_for_edge(edge: dict[str, Any]) -> str:
    cls = str(edge.get("classification") or "")
    rel = str(edge.get("relationship") or "")
    if cls == "package_export_exposure" or rel == "exposes_package":
        return "package_export_exposure"
    return _conf_bucket_for_kind(cls)


def evaluate_accuracy_corpus(
    corpus_dir: Path = CORPUS_DIR,
    manifest_path: Path = MANIFEST_PATH,
    *,
    cross_check_clang_ast: bool = True,
) -> dict[str, Any]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    compiler_ref = run_compiler_ground_truth_checks(
        corpus_dir,
        extra_define=manifest.get("compiler_extra_define", "ENABLE_EXPERIMENTAL_AUDIT"),
        macro_probe=manifest.get("macro_probe"),
    )
    clang_ast_summary: dict[str, Any] = {"available": False, "skipped": not cross_check_clang_ast}
    ast_calls: list[dict[str, Any]] = []
    if cross_check_clang_ast:
        ast_res = extract_clang_ast_calls(
            corpus_dir,
            extra_defines=((manifest["compiler_extra_define"],) if manifest.get("compiler_extra_define") else ()),
        )
        ast_calls = list(ast_res.get("calls", []))
        clang_ast_summary = {
            "available": bool(ast_res.get("available")),
            "tu_count": ast_res.get("tu_count", 0),
            "error_count": len(ast_res.get("errors", [])),
            "errors": ast_res.get("errors", []),
            "extracted_call_count": len(ast_calls),
        }

    with tempfile.TemporaryDirectory(prefix="r2b2b2_acc_") as td:
        db_path = Path(td) / "cpp_accuracy.db"
        store = WholeGraphIndexStore(db_path, enable_cpp_projections=True)
        build_metrics = WholeGraphIndexBuilder(store).build_full(corpus_dir, "cpp")
        engine = WholeGraphQueryEngine(store)

        case_results: list[dict[str, Any]] = []
        by_category: dict[str, dict[str, int]] = {}
        conf_class_totals: dict[str, dict[str, int]] = {
            b: {"tp": 0, "fp": 0, "fn": 0}
            for b in (
                "verified_direct",
                "indirect_dispatch",
                "conditional",
                "heuristic_candidate",
                "unresolved",
                "package_export_exposure",
            )
        }
        high_confidence_fp_count = 0
        high_confidence_fp_items: list[dict[str, Any]] = []
        ast_matched_calls = 0
        ast_missed_by_pi_lite: list[dict[str, Any]] = []
        pi_lite_verified_outside_ast: list[dict[str, Any]] = []
        group_totals: dict[str, dict[str, int]] = {
            "static_determinable": {
                "tp": 0,
                "fp": 0,
                "fn": 0,
                "verified_emitted": 0,
                "conditional_emitted": 0,
                "unresolved_or_heuristic_emitted": 0,
                "incorrect_confidence_count": 0,
            },
            "conditional_macro_or_heuristic": {
                "tp": 0,
                "fp": 0,
                "fn": 0,
                "verified_emitted": 0,
                "conditional_emitted": 0,
                "unresolved_or_heuristic_emitted": 0,
                "incorrect_confidence_count": 0,
            },
        }
        parity_all_ok = True

        def _bump_cat(cat: str, key: str, val: int = 1) -> None:
            b = by_category.setdefault(
                cat,
                {
                    "tp": 0,
                    "fp": 0,
                    "fn": 0,
                    "verified_emitted": 0,
                    "conditional_emitted": 0,
                    "unresolved_or_heuristic_emitted": 0,
                    "incorrect_confidence_count": 0,
                },
            )
            b[key] += val

        negative_rules_total = 0
        negative_rules_passed = 0
        negative_violations: list[dict[str, Any]] = []
        cross_tu_tp = 0
        cross_tu_fn = 0

        for case in manifest["cases"]:
            tfile = case["target_file"]
            tsym = case["target_symbol"]
            cat = case["category"]
            grp = case["evaluation_group"]

            r_leg = engine.query(corpus_dir, [tfile], [tsym], query_mode="legacy", fast_freshness=False)
            r_sel = engine.query(corpus_dir, [tfile], [tsym], query_mode="selective_projected", fast_freshness=True)
            r_fb = engine.query(corpus_dir, [tfile], [tsym], query_mode="selective_projected_with_fallback", fast_freshness=True)
            diff_sel = compare_reports(r_leg, r_sel)
            diff_fb = compare_reports(r_leg, r_fb)
            if not (diff_sel["exact_parity"] and diff_fb["exact_parity"]):
                parity_all_ok = False

            edges = list(r_sel.report.graph_edges) if r_sel.report else []
            non_target_edges = [
                e for e in edges if e.get("classification") != "target_definition"
            ]
            # Tally emitted confidence buckets
            verified_cnt = sum(1 for e in non_target_edges if float(e.get("confidence", 0.0)) >= 0.75)
            cond_cnt = sum(1 for e in non_target_edges if e.get("classification") == "conditional_compilation_candidate")
            heur_cnt = sum(1 for e in non_target_edges if e.get("classification") in ("dynamic_dispatch_candidate", "unresolved"))
            _bump_cat(cat, "verified_emitted", verified_cnt)
            _bump_cat(cat, "conditional_emitted", cond_cnt)
            _bump_cat(cat, "unresolved_or_heuristic_emitted", heur_cnt)
            group_totals[grp]["verified_emitted"] += verified_cnt
            group_totals[grp]["conditional_emitted"] += cond_cnt
            group_totals[grp]["unresolved_or_heuristic_emitted"] += heur_cnt

            matched_edge_ids: set[int] = set()
            tp_items: list[str] = []
            fn_items: list[dict[str, Any]] = []
            fp_items: list[dict[str, Any]] = []
            conf_errors: list[dict[str, Any]] = []

            # Check expected_positive
            for exp in case.get("expected_positive", []):
                sub = exp["caller_substr"]
                kind = exp["kind"]
                exp_line = exp.get("expected_line")
                file_part, *sym_parts = sub.split("::")
                sym_tail = sym_parts[-1] if sym_parts else ""
                hits = []
                for idx, e in enumerate(non_target_edges):
                    src = str(e.get("source") or "")
                    e_line = (e.get("attributes") or {}).get("line_number")
                    if (
                        file_part in src
                        and (not sym_tail or sym_tail in src)
                        and _edge_matches_kind(e, kind)
                        and (exp_line is None or e_line == exp_line)
                    ):
                        hits.append((idx, e))
                if not hits:
                    fn_items.append({"id": exp["id"], "reason": "missing_expected_positive", "expected": sub, "kind": kind, "expected_line": exp_line})
                    _bump_cat(cat, "fn", 1)
                    group_totals[grp]["fn"] += 1
                    conf_class_totals.setdefault(_conf_bucket_for_kind(kind), {"tp": 0, "fp": 0, "fn": 0})["fn"] += 1
                    continue

                for idx, _ in hits:
                    matched_edge_ids.add(idx)

                bad_conf = False
                min_c = float(exp.get("min_confidence", 0.0))
                for _, e in hits:
                    if float(e.get("confidence", 0.0)) < min_c:
                        bad_conf = True
                        conf_errors.append({"id": exp["id"], "expected_min": min_c, "actual": e.get("confidence"), "edge": e})
                if bad_conf:
                    _bump_cat(cat, "incorrect_confidence_count", 1)
                    group_totals[grp]["incorrect_confidence_count"] += 1
                tp_items.append(exp["id"])
                _bump_cat(cat, "tp", 1)
                group_totals[grp]["tp"] += 1
                conf_class_totals.setdefault(_conf_bucket_for_kind(kind), {"tp": 0, "fp": 0, "fn": 0})["tp"] += 1

            # Check expected_conditional_or_unresolved
            for exp_cu in case.get("expected_conditional_or_unresolved", []):
                cu_cat = exp_cu.get("category_override", cat)
                sub = exp_cu["caller_substr"]
                exp_kind = exp_cu.get("kind")
                exp_line = exp_cu.get("expected_line")
                cu_bucket = _conf_bucket_for_kind(str(exp_kind or "conditional_compilation_candidate"))
                file_part, *sym_parts = sub.split("::")
                sym_tail = sym_parts[-1] if sym_parts else ""
                hits = [
                    (idx, e)
                    for idx, e in enumerate(non_target_edges)
                    if file_part in str(e.get("source") or "")
                    and (not sym_tail or sym_tail in str(e.get("source") or ""))
                    and (exp_kind is None or _edge_matches_kind(e, exp_kind))
                    and (exp_line is None or (e.get("attributes") or {}).get("line_number") == exp_line)
                ]
                if not hits:
                    fn_items.append({
                        "id": exp_cu["id"],
                        "category": cu_cat,
                        "reason": "missing_conditional_or_heuristic_edge",
                        "expected": sub,
                        "note": exp_cu.get("note", ""),
                    })
                    _bump_cat(cu_cat, "fn", 1)
                    group_totals[grp]["fn"] += 1
                    conf_class_totals.setdefault(cu_bucket, {"tp": 0, "fp": 0, "fn": 0})["fn"] += 1
                    continue
                for idx, e in hits:
                    matched_edge_ids.add(idx)
                    conf_val = float(e.get("confidence", 0.0))
                    cls_val = str(e.get("classification") or "")
                    is_verified_direct = cls_val in ("direct_caller", "test_caller") or conf_val >= 0.85
                    if exp_cu.get("must_not_be_verified_direct") and is_verified_direct:
                        conf_errors.append({
                            "id": exp_cu["id"],
                            "reason": "overconfident_verified_direct_on_unresolved_or_callback",
                            "actual_conf": conf_val,
                            "actual_classification": cls_val,
                            "edge": e,
                        })
                        _bump_cat(cu_cat, "incorrect_confidence_count", 1)
                        group_totals[grp]["incorrect_confidence_count"] += 1
                    elif "max_confidence" in exp_cu and conf_val > float(exp_cu["max_confidence"]):
                        conf_errors.append({
                            "id": exp_cu["id"],
                            "reason": "exceeded_max_confidence",
                            "actual_conf": conf_val,
                            "max_confidence": exp_cu["max_confidence"],
                            "edge": e,
                        })
                        _bump_cat(cu_cat, "incorrect_confidence_count", 1)
                        group_totals[grp]["incorrect_confidence_count"] += 1
                tp_items.append(exp_cu["id"])
                _bump_cat(cu_cat, "tp", 1)
                group_totals[grp]["tp"] += 1
                conf_class_totals.setdefault(cu_bucket, {"tp": 0, "fp": 0, "fn": 0})["tp"] += 1

            # Check expected_negative rules individually + unexpected unmatched edges -> False Positives
            neg_list = case.get("expected_negative", [])
            neg_subs = [n["forbidden_substr"] for n in neg_list]
            for neg_rule in neg_list:
                negative_rules_total += 1
                fsub = neg_rule["forbidden_substr"]
                viol_edges = [e for e in non_target_edges if _edge_matches_sub(e, fsub)]
                if not viol_edges:
                    negative_rules_passed += 1
                else:
                    negative_violations.append({
                        "case_id": case["case_id"],
                        "forbidden_substr": fsub,
                        "count": len(viol_edges),
                    })
            for idx, e in enumerate(non_target_edges):
                if idx in matched_edge_ids:
                    continue
                is_forbidden = any(_edge_matches_sub(e, fs) for fs in neg_subs)
                fp_items.append({
                    "forbidden_match": is_forbidden,
                    "source": e.get("source"),
                    "target": e.get("target"),
                    "classification": e.get("classification"),
                    "confidence": e.get("confidence"),
                    "line": (e.get("attributes") or {}).get("line_number"),
                })
                _bump_cat(cat, "fp", 1)
                group_totals[grp]["fp"] += 1
                ebucket = _conf_bucket_for_edge(e)
                conf_class_totals.setdefault(ebucket, {"tp": 0, "fp": 0, "fn": 0})["fp"] += 1
                if float(e.get("confidence", 0.0)) >= 0.75:
                    high_confidence_fp_count += 1
                    conf_errors.append({"reason": "false_positive_emitted_as_verified", "edge": e})
                    _bump_cat(cat, "incorrect_confidence_count", 1)
                    group_totals[grp]["incorrect_confidence_count"] += 1
                    src_str = str(e.get("source") or "")
                    tgt_str = str(e.get("target") or "")
                    valid_alias: bool | None = None
                    if ebucket == "package_export_exposure" and src_str.startswith("file:"):
                        hdr_rel = src_str[len("file:"):].split("@", 1)[0]
                        hdr_p = corpus_dir / hdr_rel
                        tgt_short = tgt_str.replace("symbol:", "").split("@", 1)[0].split("::")[-1]
                        if hdr_p.exists() and tgt_short:
                            hdr_txt = hdr_p.read_text(encoding="utf-8", errors="ignore")
                            valid_alias = f"using " in hdr_txt and tgt_short in hdr_txt
                    tgt_sym_part = tgt_str.replace("symbol:", "").split("@", 1)[0]
                    is_class_member_on_class_query = (
                        not is_forbidden
                        and ebucket in ("verified_direct", "indirect_dispatch")
                        and "::" in tgt_sym_part
                        and (
                            tgt_sym_part.startswith(f"{tsym}::")
                            or ebucket == "indirect_dispatch"
                        )
                    )
                    if ebucket == "package_export_exposure" and valid_alias is True:
                        audit_cat = "B_valid_package_export_outside_method_case"
                    elif is_class_member_on_class_query:
                        audit_cat = "B_valid_out_of_case_member_caller"
                    else:
                        audit_cat = "A_genuine_incorrect_relationship"
                    high_confidence_fp_items.append({
                        "case_id": case["case_id"],
                        "bucket": ebucket,
                        "audit_category": audit_cat,
                        "classification": e.get("classification"),
                        "relationship": e.get("relationship"),
                        "source": src_str,
                        "target": tgt_str,
                        "confidence": e.get("confidence"),
                        "valid_header_alias": valid_alias,
                    })

            if cross_check_clang_ast and ast_calls:
                case_ast_calls = [
                    ac for ac in ast_calls
                    if ac.get("callee_name") == tsym
                    and ac.get("callee_file") == tfile
                    and not str(ac.get("callee_fqn") or "").startswith("<var:")
                ]
                for ac in case_ast_calls:
                    caller_short = str(ac.get("caller_fqn") or "").split("::")[-1]
                    tu_f = str(ac.get("tu_file") or "")
                    matched = any(
                        tu_f in str(e.get("source") or "")
                        and (not caller_short or caller_short in str(e.get("source") or ""))
                        for e in non_target_edges
                    )
                    if matched:
                        ast_matched_calls += 1
                    else:
                        ast_missed_by_pi_lite.append({
                            "case_id": case["case_id"],
                            "tu_file": tu_f,
                            "caller_fqn": ac.get("caller_fqn"),
                            "callee_fqn": ac.get("callee_fqn"),
                            "line": ac.get("line"),
                            "ast_kind": ac.get("ast_kind"),
                        })
                for e in non_target_edges:
                    if str(e.get("classification") or "") not in ("direct_caller", "test_caller", "indirect_dispatch"):
                        continue
                    src = str(e.get("source") or "")
                    src_file = src.split("@", 1)[1] if "@" in src else ""
                    src_sym = src.replace("symbol:", "").split("@", 1)[0].split("::")[-1]
                    if not src_file:
                        continue
                    in_ast = any(
                        str(ac.get("tu_file") or "") == src_file
                        and str(ac.get("caller_fqn") or "").split("::")[-1] == src_sym
                        for ac in case_ast_calls
                    )
                    if not in_ast:
                        pi_lite_verified_outside_ast.append({
                            "case_id": case["case_id"],
                            "source": src,
                            "target": e.get("target"),
                            "classification": e.get("classification"),
                            "line": (e.get("attributes") or {}).get("line_number"),
                        })

            # Cross-TU subset tally across explicit cross_tu_* / filesink_*_caller items
            for eid in tp_items:
                if "cross_tu" in eid or "filesink_app" in eid or "filesink_test" in eid:
                    cross_tu_tp += 1
            for fn_i in fn_items:
                eid = str(fn_i.get("id") or "")
                if "cross_tu" in eid or "filesink_app" in eid or "filesink_test" in eid:
                    cross_tu_fn += 1

            case_results.append({
                "case_id": case["case_id"],
                "category": cat,
                "evaluation_group": grp,
                "target": f"{tfile}::{tsym}",
                "status": r_sel.status,
                "legacy_selective_exact_parity": bool(diff_sel["exact_parity"] and diff_fb["exact_parity"]),
                "tp": len(tp_items),
                "fp": len(fp_items),
                "fn": len(fn_items),
                "matched_ids": tp_items,
                "false_negatives": fn_items,
                "false_positives": fp_items,
                "incorrect_confidence": conf_errors,
            })

        def _finalize_bucket(b: dict[str, int]) -> dict[str, Any]:
            tp, fp, fn = b["tp"], b["fp"], b["fn"]
            prec = round(tp / (tp + fp), 4) if (tp + fp) > 0 else 1.0
            rec = round(tp / (tp + fn), 4) if (tp + fn) > 0 else 1.0
            return {**b, "precision": prec, "recall": rec}

        verified_combined = {
            "tp": (
                conf_class_totals["verified_direct"]["tp"]
                + conf_class_totals["indirect_dispatch"]["tp"]
                + conf_class_totals["package_export_exposure"]["tp"]
            ),
            "fp": (
                conf_class_totals["verified_direct"]["fp"]
                + conf_class_totals["indirect_dispatch"]["fp"]
                + conf_class_totals["package_export_exposure"]["fp"]
            ),
            "fn": (
                conf_class_totals["verified_direct"]["fn"]
                + conf_class_totals["indirect_dispatch"]["fn"]
                + conf_class_totals["package_export_exposure"]["fn"]
            ),
        }
        function_call_verified = {
            "tp": (
                conf_class_totals["verified_direct"]["tp"]
                + conf_class_totals["indirect_dispatch"]["tp"]
            ),
            "fp": (
                conf_class_totals["verified_direct"]["fp"]
                + conf_class_totals["indirect_dispatch"]["fp"]
            ),
            "fn": (
                conf_class_totals["verified_direct"]["fn"]
                + conf_class_totals["indirect_dispatch"]["fn"]
            ),
        }
        high_conf_fp_by_cls: dict[str, int] = {}
        audit_cat_counts: dict[str, int] = {}
        for item in high_confidence_fp_items:
            bname = str(item.get("bucket") or "other")
            high_conf_fp_by_cls[bname] = high_conf_fp_by_cls.get(bname, 0) + 1
            acat = str(item.get("audit_category") or "A_genuine_incorrect_relationship")
            audit_cat_counts[acat] = audit_cat_counts.get(acat, 0) + 1
        pkg_unlisted_items = [i for i in high_confidence_fp_items if i.get("bucket") == "package_export_exposure"]
        high_confidence_fp_breakdown = {
            "total": high_confidence_fp_count,
            "genuine_incorrect_high_conf_fp": audit_cat_counts.get("A_genuine_incorrect_relationship", 0),
            "verified_function_call_fp": sum(
                1 for i in high_confidence_fp_items if i.get("bucket") in ("verified_direct", "indirect_dispatch")
            ),
            "package_export_exposure_unlisted_fp": len(pkg_unlisted_items),
            "package_export_exposure_valid_header_alias_count": sum(
                1 for i in pkg_unlisted_items if i.get("valid_header_alias") is True
            ),
            "other_high_confidence_fp": sum(
                1
                for i in high_confidence_fp_items
                if i.get("bucket") not in ("verified_direct", "indirect_dispatch", "package_export_exposure")
            ),
            "audit_category_counts": audit_cat_counts,
            "by_classification": high_conf_fp_by_cls,
            "items": high_confidence_fp_items,
        }
        if cross_check_clang_ast and clang_ast_summary.get("available"):
            clang_ast_summary.update({
                "cases_ast_matched_calls": ast_matched_calls,
                "cases_ast_missed_count": len(ast_missed_by_pi_lite),
                "cases_ast_missed_by_pi_lite": ast_missed_by_pi_lite,
                "pi_lite_verified_outside_ast_count": len(pi_lite_verified_outside_ast),
                "pi_lite_verified_outside_ast": pi_lite_verified_outside_ast,
            })

        return {
            "corpus": manifest["corpus_name"],
            "source_files_count": build_metrics.source_files_count,
            "compiler_reference": compiler_ref,
            "clang_ast_cross_check": clang_ast_summary,
            "legacy_vs_selective_all_cases_exact_parity": parity_all_ok,
            "high_confidence_fp_count": high_confidence_fp_count,
            "high_confidence_fp_breakdown": high_confidence_fp_breakdown,
            "verified_relationships_summary": _finalize_bucket(verified_combined),
            "function_call_verified_summary": _finalize_bucket(function_call_verified),
            "relationship_type_breakdown": {
                "verified_direct_calls": _finalize_bucket(conf_class_totals["verified_direct"]),
                "indirect_dispatch": _finalize_bucket(conf_class_totals["indirect_dispatch"]),
                "package_export_exposure": _finalize_bucket(conf_class_totals["package_export_exposure"]),
                "conditional_candidates": _finalize_bucket(conf_class_totals["conditional"]),
                "heuristic_relationships": _finalize_bucket(conf_class_totals["heuristic_candidate"]),
                "unresolved_calls": _finalize_bucket(conf_class_totals["unresolved"]),
            },
            "confidence_class_summary": {
                cname: _finalize_bucket(cvals) for cname, cvals in conf_class_totals.items()
            },
            "groups_separated": {
                grp_name: _finalize_bucket(grp_vals) for grp_name, grp_vals in group_totals.items()
            },
            "negative_cases_summary": {
                "total_rules": negative_rules_total,
                "passed_rules": negative_rules_passed,
                "violated_rules": len(negative_violations),
                "violations": negative_violations,
            },
            "cross_tu_relationships_summary": {
                "tp": cross_tu_tp,
                "fn": cross_tu_fn,
                "recall": round(cross_tu_tp / (cross_tu_tp + cross_tu_fn), 4) if (cross_tu_tp + cross_tu_fn) else 1.0,
            },
            "by_category": {
                cat_name: _finalize_bucket(cat_vals) for cat_name, cat_vals in sorted(by_category.items())
            },
            "cases": case_results,
        }


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Evaluate C++ X-Ray accuracy corpus.")
    parser.add_argument("--corpus", type=Path, default=CORPUS_DIR)
    parser.add_argument("--manifest", type=Path, default=None)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_PATH)
    parser.add_argument("--no-clang-ast", action="store_true")
    args = parser.parse_args()

    manifest_path = args.manifest or (args.corpus / "ground_truth_manifest.json")
    report = evaluate_accuracy_corpus(
        corpus_dir=args.corpus,
        manifest_path=manifest_path,
        cross_check_clang_ast=not args.no_clang_ast,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "compiler_ok": report["compiler_reference"].get("default_syntax_zero_warnings"),
        "clang_ast_cross_check": report["clang_ast_cross_check"],
        "parity_ok": report["legacy_vs_selective_all_cases_exact_parity"],
        "high_confidence_fp_count": report["high_confidence_fp_count"],
        "high_confidence_fp_breakdown": {
            k: v for k, v in report["high_confidence_fp_breakdown"].items() if k != "items"
        },
        "verified_relationships_summary": report["verified_relationships_summary"],
        "function_call_verified_summary": report["function_call_verified_summary"],
        "relationship_type_breakdown": report["relationship_type_breakdown"],
        "confidence_class_summary": report["confidence_class_summary"],
        "groups_separated": report["groups_separated"],
        "by_category": report["by_category"],
    }, indent=2))


if __name__ == "__main__":
    main()
