"""Phase R2B.2B2 — C++ Selective-Query Performance, Equal-Freshness & Broader Corpus Certification."""
from __future__ import annotations

import gc
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from typing import Any

PI_LITE_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PI_LITE_ROOT) not in sys.path:
    sys.path.insert(0, str(PI_LITE_ROOT))

from benchmarks.phase_r2b2a.run_phase_r2b2a_benchmark import compare_reports, summarize
from benchmarks.phase_r2b2b1.run_phase_r2b2b1_benchmark import measure_child_memory
from mcp_server.semantic_index import ReconstructionStatus
from mcp_server.semantic_index.whole_graph import (
    WholeGraphIndexBuilder,
    WholeGraphIndexStore,
    WholeGraphQueryEngine,
    discover_language_files,
)

OUT_PATH = PI_LITE_ROOT / "benchmarks" / "phase_r2b2b2" / "cpp_certification_results.json"


def _bench_warm_with_cpu(
    engine: WholeGraphQueryEngine,
    ws: Path,
    target_file: str,
    target_sym: str,
    *,
    query_mode: str,
    fast_freshness: bool,
    runs: int = 20,
) -> dict[str, Any]:
    """Measure first-query, repeated warm p50/p95/p99 wall latency, CPU ms, and status."""
    gc.collect()
    t_cpu_first0 = time.process_time()
    first = engine.query(
        ws,
        [target_file],
        [target_sym],
        query_mode=query_mode,
        fast_freshness=fast_freshness,
    )
    first_cpu_ms = round((time.process_time() - t_cpu_first0) * 1000.0, 3)

    latencies: list[float] = []
    fp_lat: list[float] = []
    tr_lat: list[float] = []
    t_cpu0 = time.process_time()
    for _ in range(runs):
        r = engine.query(
            ws,
            [target_file],
            [target_sym],
            query_mode=query_mode,
            fast_freshness=fast_freshness,
        )
        assert r.status == ReconstructionStatus.RECONSTRUCTED.value, r
        latencies.append(float(r.total_ms))
        fp_lat.append(float(r.fingerprint_check_ms))
        tr_lat.append(float(r.graph_traversal_ms))
    mean_cpu_ms = round(((time.process_time() - t_cpu0) * 1000.0) / max(1, runs), 3)

    summary = summarize(latencies)
    summary["first_total_ms"] = round(float(first.total_ms), 3)
    summary["first_cpu_ms"] = first_cpu_ms
    summary["first_status"] = first.status
    summary["warm_mean_cpu_ms"] = mean_cpu_ms
    summary["fp_p50_ms"] = summarize(fp_lat)["p50"]
    summary["tr_p50_ms"] = summarize(tr_lat)["p50"]
    return summary


def _measure_validation_overhead(store: WholeGraphIndexStore, ws: Path, runs: int = 20) -> dict[str, Any]:
    """Measure fresh in-snapshot `_validate_r2b_cpp_projection` cost separately."""
    from mcp_server.semantic_index.whole_graph import canonical_workspace_id

    ws_id = canonical_workspace_id(ws.resolve())
    engine = WholeGraphQueryEngine(store)
    times: list[float] = []
    with store.open_pinned_read_session(ws_id) as (conn, gen_id):
        g_hash = str(conn.execute("SELECT source_snapshot_hash FROM generations WHERE generation_id = ?", (gen_id,)).fetchone()[0])
        f_cnt = int(conn.execute("SELECT COUNT(*) FROM file_records WHERE generation_id = ?", (gen_id,)).fetchone()[0])
        for _ in range(runs):
            t0 = time.perf_counter()
            st, rsn, gseq = engine._validate_r2b_cpp_projection(conn, gen_id, g_hash, f_cnt)
            times.append((time.perf_counter() - t0) * 1000.0)
            assert st is None and rsn is None and gseq is not None
    times_sorted = sorted(times)
    p95_idx = min(len(times_sorted) - 1, int(0.95 * len(times_sorted)))
    return {
        "runs": runs,
        "p50_ms": round(times_sorted[len(times_sorted) // 2], 3),
        "p95_ms": round(times_sorted[p95_idx], 3),
        "mean_ms": round(sum(times_sorted) / len(times_sorted), 3),
    }


def run_benchmark() -> dict[str, Any]:
    fmt_ws = PI_LITE_ROOT / "external_eval" / "fmt_repo"
    if not fmt_ws.is_dir():
        raise FileNotFoundError(f"Approved C++ repo missing: {fmt_ws}")

    # Inventory available C++ repos honestly (no larger multi-hundred-file C++ repo exists in external_eval)
    ext_cpp_repos: list[dict[str, Any]] = []
    for d in sorted((PI_LITE_ROOT / "external_eval").iterdir()):
        if not d.is_dir():
            continue
        cpp_files = discover_language_files(d, "cpp")
        if cpp_files:
            total_b = sum((d / f).stat().st_size for f in cpp_files)
            ext_cpp_repos.append({"name": d.name, "cpp_files": len(cpp_files), "bytes": total_b})

    results: dict[str, Any] = {
        "external_eval_cpp_inventory": ext_cpp_repos,
        "scaling_corpus_limitation": (
            "external_eval/fmt_repo (67 C++ files, 2,437,958 B) is the largest C++ repository "
            "available in the approved workspace; no multi-hundred-file C++ corpus is present."
        ),
    }

    with tempfile.TemporaryDirectory(prefix="r2b2b2_cert_") as td:
        td_path = Path(td)
        db_v1 = td_path / "fmt_v1.db"
        db_v2 = td_path / "fmt_v2.db"

        st_v1 = WholeGraphIndexStore(db_v1, enable_cpp_projections=False)
        st_v2 = WholeGraphIndexStore(db_v2, enable_cpp_projections=True)

        bm_v1 = WholeGraphIndexBuilder(st_v1).build_full(fmt_ws, "cpp")
        bm_v2 = WholeGraphIndexBuilder(st_v2).build_full(fmt_ws, "cpp")
        bm_v2_noop = WholeGraphIndexBuilder(st_v2).build_incremental(fmt_ws, "cpp")

        # 1-file incremental edit timing on isolated copy of fmt_repo
        fmt_copy = td_path / "fmt_copy"
        shutil.copytree(fmt_ws, fmt_copy)
        db_inc = td_path / "fmt_inc.db"
        st_inc = WholeGraphIndexStore(db_inc, enable_cpp_projections=True)
        WholeGraphIndexBuilder(st_inc).build_full(fmt_copy, "cpp")
        os_cc = fmt_copy / "src" / "os.cc"
        os_cc.write_text(os_cc.read_text(encoding="utf-8") + "\n// r2b2b2 bench edit\n", encoding="utf-8")
        bm_inc_edit = WholeGraphIndexBuilder(st_inc).build_incremental(fmt_copy, "cpp")

        results["build_and_storage"] = {
            "fmt_files": bm_v2.source_files_count,
            "v1_full_build_ms": bm_v1.total_build_ms,
            "v2_full_build_ms": bm_v2.total_build_ms,
            "build_overhead_pct": round(((bm_v2.total_build_ms - bm_v1.total_build_ms) / bm_v1.total_build_ms) * 100.0, 2),
            "v2_inc_noop_ms": bm_v2_noop.total_build_ms,
            "v2_inc_1file_edit": {
                "dirty_files": bm_inc_edit.dirty_files_count,
                "reused_files": bm_inc_edit.reused_files_count,
                "total_build_ms": bm_inc_edit.total_build_ms,
                "parse_ms": bm_inc_edit.parse_ms,
                "persist_ms": bm_inc_edit.persist_ms,
            },
            "v1_db_bytes": bm_v1.db_footprint_bytes,
            "v2_db_bytes": bm_v2.db_footprint_bytes,
            "db_growth_bytes": bm_v2.db_footprint_bytes - bm_v1.db_footprint_bytes,
            "db_growth_pct": round(((bm_v2.db_footprint_bytes - bm_v1.db_footprint_bytes) / bm_v1.db_footprint_bytes) * 100.0, 2),
            "validation_overhead": _measure_validation_overhead(st_v2, fmt_ws, runs=20),
        }

        qe_v1 = WholeGraphQueryEngine(st_v1)
        qe_v2 = WholeGraphQueryEngine(st_v2)

        targets = [
            ("fmt_vformat", "include/fmt/core.h", "vformat"),
            ("fmt_format_to_n", "include/fmt/core.h", "format_to_n"),
        ]
        target_results: dict[str, Any] = {}
        for tname, tfile, tsym in targets:
            base_orig = qe_v1.query(fmt_ws, [tfile], [tsym], query_mode="legacy", fast_freshness=False)
            cand_sel_fast = qe_v2.query(fmt_ws, [tfile], [tsym], query_mode="selective_projected", fast_freshness=True)
            cand_sel_orig = qe_v2.query(fmt_ws, [tfile], [tsym], query_mode="selective_projected", fast_freshness=False)
            cand_fb_fast = qe_v2.query(fmt_ws, [tfile], [tsym], query_mode="selective_projected_with_fallback", fast_freshness=True)
            diff_fast = compare_reports(base_orig, cand_sel_fast)
            diff_orig = compare_reports(base_orig, cand_sel_orig)
            diff_fb = compare_reports(base_orig, cand_fb_fast)
            assert diff_fast["exact_parity"] and diff_orig["exact_parity"] and diff_fb["exact_parity"]

            m_leg_orig = _bench_warm_with_cpu(qe_v1, fmt_ws, tfile, tsym, query_mode="legacy", fast_freshness=False, runs=20)
            m_leg_fast = _bench_warm_with_cpu(qe_v1, fmt_ws, tfile, tsym, query_mode="legacy", fast_freshness=True, runs=20)
            m_sel_orig = _bench_warm_with_cpu(qe_v2, fmt_ws, tfile, tsym, query_mode="selective_projected", fast_freshness=False, runs=20)
            m_sel_fast = _bench_warm_with_cpu(qe_v2, fmt_ws, tfile, tsym, query_mode="selective_projected", fast_freshness=True, runs=20)
            m_fb_fast = _bench_warm_with_cpu(qe_v2, fmt_ws, tfile, tsym, query_mode="selective_projected_with_fallback", fast_freshness=True, runs=20)

            target_results[tname] = {
                "parity": {"exact_parity_all_modes": True},
                "legacy_orig_fp": m_leg_orig,
                "legacy_fast_fp": m_leg_fast,
                "selective_orig_fp": m_sel_orig,
                "selective_fast_fp": m_sel_fast,
                "selective_with_fallback_fast_fp": m_fb_fast,
                "equal_freshness_speedup_orig_fp_p95x": round(m_leg_orig["p95"] / max(0.001, m_sel_orig["p95"]), 2),
                "equal_freshness_speedup_fast_fp_p95x": round(m_leg_fast["p95"] / max(0.001, m_sel_fast["p95"]), 2),
                "headline_speedup_legacy_orig_vs_sel_fast_p95x": round(m_leg_orig["p95"] / max(0.001, m_sel_fast["p95"]), 2),
            }

        results["fmt_targets"] = target_results
        results["cold_subprocess"] = {
            "legacy_v1_orig_fp": measure_child_memory(db_v1, fmt_ws, "include/fmt/core.h", "vformat", "legacy", False),
            "legacy_v1_fast_fp": measure_child_memory(db_v1, fmt_ws, "include/fmt/core.h", "vformat", "legacy", True),
            "selective_v2_orig_fp": measure_child_memory(db_v2, fmt_ws, "include/fmt/core.h", "vformat", "selective_projected", False),
            "selective_v2_fast_fp": measure_child_memory(db_v2, fmt_ws, "include/fmt/core.h", "vformat", "selective_projected", True),
        }

        # Broader heldout/fixture validation + parity
        broader = []
        extra_repos = [
            ("phase11_cpp", "tests/fixtures/phase11/cpp", "include/order_service.hpp", "processOrder"),
            ("phase11_transfer_cpp", "tests/fixtures/phase11_transfer/cpp", "include/inventory_service.hpp", "reserveStock"),
            ("phase11_holdout_cpp", "tests/fixtures/phase11_semantic_holdout/cpp", "include/billing_service.hpp", "processInvoice"),
            ("phase11_blind_cpp", "tests/fixtures/phase11_blind_generalization/cpp", "include/flight_navigation_service.hpp", "plotCourse"),
            ("phase_r2b2b2_accuracy_corpus", "tests/fixtures/phase_r2b2b2/cpp_accuracy_corpus", "include/telemetry_core.hpp", "write_record"),
        ]
        for label, rel_ws, tfile, tsym in extra_repos:
            ws_p = PI_LITE_ROOT / rel_ws
            if not ws_p.is_dir():
                continue
            db_x = td_path / f"{label}.db"
            st_x = WholeGraphIndexStore(db_x, enable_cpp_projections=True)
            bm_x = WholeGraphIndexBuilder(st_x).build_full(ws_p, "cpp")
            qe_x = WholeGraphQueryEngine(st_x)
            r_l = qe_x.query(ws_p, [tfile], [tsym], query_mode="legacy", fast_freshness=False)
            r_s = qe_x.query(ws_p, [tfile], [tsym], query_mode="selective_projected", fast_freshness=True)
            assert r_l.status == ReconstructionStatus.RECONSTRUCTED.value, (label, r_l.status, r_l.reason)
            assert r_s.status == ReconstructionStatus.RECONSTRUCTED.value, (label, r_s.status, r_s.reason)
            diff_x = compare_reports(r_l, r_s)
            assert diff_x["exact_parity"], diff_x
            broader.append({
                "repo": label,
                "files": bm_x.source_files_count,
                "status": r_s.status,
                "legacy_ms": r_l.total_ms,
                "selective_ms": r_s.total_ms,
                "edges": len(r_s.report.graph_edges) if r_s.report else 0,
                "exact_parity": diff_x["exact_parity"],
            })
        results["broader_cpp_repos"] = broader

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "build_and_storage": results["build_and_storage"],
        "fmt_targets": results["fmt_targets"],
        "cold_subprocess": results["cold_subprocess"],
        "broader_cpp_repos": results["broader_cpp_repos"],
    }, indent=2))
    return results


if __name__ == "__main__":
    run_benchmark()
