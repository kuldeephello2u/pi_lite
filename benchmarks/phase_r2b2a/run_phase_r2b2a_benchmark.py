#!/usr/bin/env python3
"""Phase R2B.2A Reproducible Benchmark: Generation-Safe Compact Python Selective Graph Integration.

Compares:
- schema v1 (`enable_python_projections=False`, `legacy` and `selective_json + fast_fp`)
- schema v2 (`enable_python_projections=True`, compact `gen_seq` + `file_id` + 62-bit content-digest checks)
across:
- Full build latency & v1 vs v2 DB footprint (`db_footprint_bytes`)
- Incremental build latency (simulated single-file no-op / dirty edit carry-forward on copied workspace or isolated repo)
- Cold first query, warm p50/p95/p99/stdev (15 runs after 3 warmup)
- End-to-end `build_full -> query` & `v1 -> v2 upgrade`
- cProfile CPU attribution, child-process `VmHWM` + `tracemalloc`, and exact field-level parity
"""
from __future__ import annotations

import cProfile
import json
import os
from pathlib import Path
import pstats
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
from time import perf_counter
from typing import Any

PI_LITE_ROOT = Path(__file__).resolve().parents[2]
if str(PI_LITE_ROOT) not in sys.path:
    sys.path.insert(0, str(PI_LITE_ROOT))

from mcp_server.semantic_index.whole_graph import (
    WholeGraphIndexBuilder,
    WholeGraphIndexStore,
    WholeGraphQueryEngine,
    build_r2b_python_projections,
)


def summarize(values: list[float]) -> dict[str, float]:
    s = sorted(values)
    if not s:
        return {"runs": 0, "p50": 0.0, "p95": 0.0, "p99": 0.0, "min": 0.0, "max": 0.0, "stdev": 0.0}

    def pct(p: float) -> float:
        if len(s) == 1:
            return round(s[0], 2)
        idx = (len(s) - 1) * (p / 100.0)
        lo = int(idx)
        hi = min(lo + 1, len(s) - 1)
        frac = idx - lo
        return round(s[lo] * (1.0 - frac) + s[hi] * frac, 2)

    return {
        "runs": len(s),
        "p50": pct(50.0),
        "p95": pct(95.0),
        "p99": pct(99.0),
        "min": round(s[0], 2),
        "max": round(s[-1], 2),
        "stdev": round(statistics.stdev(s), 2) if len(s) > 1 else 0.0,
    }


def compare_reports(base_res: Any, cand_res: Any) -> dict[str, Any]:
    if base_res.status != cand_res.status:
        return {"exact_parity": False, "reason": f"status:{base_res.status}!={cand_res.status}"}
    b = base_res.report
    c = cand_res.report
    if b is None or c is None:
        return {"exact_parity": b is None and c is None, "reason": "none_report"}

    diffs: list[str] = []
    for fld in (
        "answerability",
        "is_partial",
        "truncated",
        "target_files",
        "target_symbols",
        "warnings",
        "unresolved_callsites",
        "impacted_code",
        "risk_score",
        "risk_level",
        "resolution_distribution",
    ):
        if getattr(b, fld) != getattr(c, fld):
            diffs.append(f"field_diff:{fld}")
    if b.metrics.get("total_entities") != c.metrics.get("total_entities"):
        diffs.append("entities_count_diff")

    b_edges = {(e["source"], e["target"], e["relationship"]): e for e in b.graph_edges}
    c_edges = {(e["source"], e["target"], e["relationship"]): e for e in c.graph_edges}
    missing = sorted(set(b_edges) - set(c_edges))
    extra = sorted(set(c_edges) - set(b_edges))
    if missing:
        diffs.append(f"missing_edges:{len(missing)}")
    if extra:
        diffs.append(f"extra_edges:{len(extra)}")
    for k in sorted(set(b_edges) & set(c_edges)):
        be, ce = b_edges[k], c_edges[k]
        for ef in ("tier", "resolution_evidence", "confidence", "classification", "evidence", "attributes"):
            if be.get(ef) != ce.get(ef):
                diffs.append(f"edge_field:{k}:{ef}")
                break

    return {
        "exact_parity": len(diffs) == 0,
        "edges": len(b.graph_edges),
        "entities": b.metrics.get("total_entities"),
        "diffs": diffs[:10],
    }


def extract_cprofile_buckets(pr: cProfile.Profile) -> dict[str, Any]:
    ps = pstats.Stats(pr)
    json_ms, json_calls = 0.0, 0
    pathlib_ms, pathlib_calls = 0.0, 0
    total_ms = 0.0
    for (fn_file, _, fn_name), (_, nc, tt, _, _) in ps.stats.items():
        tt_ms = tt * 1000.0
        total_ms += tt_ms
        if "/json/" in fn_file:
            json_ms += tt_ms
            if fn_name in ("decode", "raw_decode", "loads"):
                json_calls += nc
        elif "pathlib.py" in fn_file:
            pathlib_ms += tt_ms
            pathlib_calls += nc
    top = sorted(ps.stats.items(), key=lambda kv: kv[1][2], reverse=True)[:8]
    cwd = str(PI_LITE_ROOT) + "/"
    return {
        "cprofile_total_self_ms": round(total_ms, 2),
        "json_self_ms": round(json_ms, 2),
        "json_decode_calls": json_calls,
        "pathlib_self_ms": round(pathlib_ms, 2),
        "pathlib_calls": pathlib_calls,
        "top_funcs": [
            {
                "func": f"{f.replace(cwd, '')}:{ln}({fn})",
                "calls": nc,
                "tottime_ms": round(tt * 1000.0, 2),
                "cumtime_ms": round(ct * 1000.0, 2),
            }
            for (f, ln, fn), (_, nc, tt, ct, _) in top
        ],
    }


def measure_child_memory(db_path: Path, ws: Path, tf: str, sym: str, qmode: str, fast_fp: bool) -> dict[str, Any]:
    probe = """
import json, sys, tracemalloc
from pathlib import Path
from mcp_server.semantic_index.whole_graph import WholeGraphIndexStore, WholeGraphQueryEngine

def vmhwm():
    with open('/proc/self/status', encoding='utf-8') as f:
        for line in f:
            if line.startswith('VmHWM:'):
                return round(int(line.split(':', 1)[1].strip().split()[0]) / 1024.0, 2)
    return 0.0

db_p, ws_p, tf, sym, qmode, fast_fp = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5], sys.argv[6] == '1'
eng = WholeGraphQueryEngine(WholeGraphIndexStore(Path(db_p)))
m0 = vmhwm()
tracemalloc.start()
res = eng.query(ws_p, [tf], [sym] if sym else (), query_mode=qmode, fast_freshness=fast_fp)
_, peak = tracemalloc.get_traced_memory()
tracemalloc.stop()
m1 = vmhwm()
print(json.dumps({
    'status': res.status,
    'vmhwm_before_mb': m0,
    'vmhwm_after_mb': m1,
    'vmhwm_delta_mb': round(m1 - m0, 2),
    'tracemalloc_peak_mb': round(peak / (1024 * 1024), 2),
    'total_ms': res.total_ms,
    'fp_ms': res.fingerprint_check_ms,
    'tr_ms': res.graph_traversal_ms,
}))
"""
    proc = subprocess.run(
        [sys.executable, "-c", probe, str(db_path), str(ws), tf, sym, qmode, "1" if fast_fp else "0"],
        cwd=str(PI_LITE_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout.strip().splitlines()[-1])


def run_benchmark() -> dict[str, Any]:
    workloads = [
        {
            "name": "listing_engine_verify_integrity",
            "workspace": Path("/home/kuldeep/Desktop/code/listing_engine"),
            "file": "catalog/regulatory/certified_state.py",
            "symbol": "verify_integrity",
        },
        {
            "name": "pi_lite_unified_edge",
            "workspace": PI_LITE_ROOT,
            "file": "mcp_server/impact/models.py",
            "symbol": "UnifiedImpactEdge",
        },
        {
            "name": "click_core_invoke",
            "workspace": PI_LITE_ROOT / "external_eval" / "click_repo",
            "file": "src/click/core.py",
            "symbol": "invoke",
        },
        {
            "name": "click_aliases_add_alias",
            "workspace": PI_LITE_ROOT / "external_eval" / "click_repo",
            "file": "examples/aliases/aliases.py",
            "symbol": "add_alias",
        },
    ]

    td_obj = tempfile.TemporaryDirectory()
    td = Path(td_obj.name)
    try:
        built: dict[str, dict[str, Any]] = {}
        results: list[dict[str, Any]] = []
        mem_rows: list[dict[str, Any]] = []
        cprofiles: dict[str, Any] = {}

        for spec in workloads:
            ws = spec["workspace"]
            if not ws.is_dir():
                continue
            ws_key = str(ws.resolve())
            if ws_key not in built:
                v1_db = td / f"{len(built)}_v1.db"
                v2_db = td / f"{len(built)}_v2.db"
                v1_store = WholeGraphIndexStore(v1_db, enable_python_projections=False)
                v2_store = WholeGraphIndexStore(v2_db, enable_python_projections=True)

                bm1 = WholeGraphIndexBuilder(v1_store).build_full(ws, "python")
                v1_bytes = v1_store.db_footprint_bytes()

                bm2 = WholeGraphIndexBuilder(v2_store).build_full(ws, "python")
                v2_bytes = v2_store.db_footprint_bytes()

                inc1 = WholeGraphIndexBuilder(v1_store).build_incremental(ws, "python")
                inc2 = WholeGraphIndexBuilder(v2_store).build_incremental(ws, "python")

                # Measure standalone v1->v2 projection build overhead cleanly on copy of v1
                v1_up_db = td / f"{len(built)}_v1_up.db"
                shutil.copyfile(v1_db, v1_up_db)
                up_stats = build_r2b_python_projections(v1_up_db, generation_id=bm1.generation_id)

                built[ws_key] = {
                    "v1_db": v1_db,
                    "v2_db": v2_db,
                    "v1_store": v1_store,
                    "v2_store": v2_store,
                    "files": bm1.source_files_count,
                    "v1_build_ms": bm1.total_build_ms,
                    "v2_build_ms": bm2.total_build_ms,
                    "v1_inc_noop_ms": inc1.total_build_ms,
                    "v2_inc_noop_ms": inc2.total_build_ms,
                    "v1_db_bytes": v1_bytes,
                    "v2_db_bytes": v2_bytes,
                    "v2_delta_bytes": v2_bytes - v1_bytes,
                    "v2_delta_pct": round((v2_bytes - v1_bytes) * 100.0 / max(1, v1_bytes), 2),
                    "upgrade_stats": up_stats,
                }

            binfo = built[ws_key]
            eng_v1 = WholeGraphQueryEngine(binfo["v1_store"])
            eng_v2 = WholeGraphQueryEngine(binfo["v2_store"])

            base = eng_v1.query(ws, [spec["file"]], [spec["symbol"]], query_mode="legacy", fast_freshness=False)

            modes = [
                ("legacy_v1", eng_v1, "legacy", False),
                ("legacy_v2_rollback", eng_v2, "legacy", False),
                ("selective_json_fast_fp", eng_v1, "selective_json", True),
                ("selective_projected_orig_fp", eng_v2, "selective_projected", False),
                ("selective_projected_fast_fp", eng_v2, "selective_projected", True),
            ]
            mode_out: dict[str, Any] = {}
            parity_out: dict[str, Any] = {}
            for mlabel, eng, qm, ffp in modes:
                t_c0 = perf_counter()
                first_res = eng.query(ws, [spec["file"]], [spec["symbol"]], query_mode=qm, fast_freshness=ffp)
                first_ms = round((perf_counter() - t_c0) * 1000.0, 2)
                parity_out[mlabel] = compare_reports(base, first_res)

                for _ in range(3):
                    eng.query(ws, [spec["file"]], [spec["symbol"]], query_mode=qm, fast_freshness=ffp)
                tots, fps, trs = [], [], []
                for _ in range(15):
                    r = eng.query(ws, [spec["file"]], [spec["symbol"]], query_mode=qm, fast_freshness=ffp)
                    tots.append(r.total_ms)
                    fps.append(r.fingerprint_check_ms)
                    trs.append(r.graph_traversal_ms)
                mode_out[mlabel] = {
                    "first_ms": first_ms,
                    "total_ms": summarize(tots),
                    "fp_ms_p50": summarize(fps)["p50"],
                    "tr_ms_p50": summarize(trs)["p50"],
                }

            base_p95 = mode_out["legacy_v1"]["total_ms"]["p95"]
            for mlabel in mode_out:
                mp95 = mode_out[mlabel]["total_ms"]["p95"]
                mode_out[mlabel]["speedup_vs_legacy_p95"] = round(base_p95 / mp95, 2) if mp95 > 0 else 0.0

            results.append({
                "name": spec["name"],
                "files": binfo["files"],
                "v1_build_ms": binfo["v1_build_ms"],
                "v2_build_ms": binfo["v2_build_ms"],
                "v1_inc_noop_ms": binfo["v1_inc_noop_ms"],
                "v2_inc_noop_ms": binfo["v2_inc_noop_ms"],
                "v1_db_bytes": binfo["v1_db_bytes"],
                "v2_db_bytes": binfo["v2_db_bytes"],
                "v2_delta_bytes": binfo["v2_delta_bytes"],
                "v2_delta_pct": binfo["v2_delta_pct"],
                "modes": mode_out,
                "parity": parity_out,
            })

            if spec["name"] in ("listing_engine_verify_integrity", "pi_lite_unified_edge"):
                mem_rows.append({
                    "name": spec["name"],
                    "legacy_v1": measure_child_memory(binfo["v1_db"], ws, spec["file"], spec["symbol"], "legacy", False),
                    "selective_json_fast_fp": measure_child_memory(binfo["v1_db"], ws, spec["file"], spec["symbol"], "selective_json", True),
                    "selective_projected_fast_fp": measure_child_memory(binfo["v2_db"], ws, spec["file"], spec["symbol"], "selective_projected", True),
                })

            if spec["name"] == "listing_engine_verify_integrity":
                for plabel, eng_o, qm, ffp in [
                    ("legacy_v1", eng_v1, "legacy", False),
                    ("selective_projected_fast_fp", eng_v2, "selective_projected", True),
                ]:
                    pr = cProfile.Profile()
                    pr.enable()
                    for _ in range(5):
                        eng_o.query(ws, [spec["file"]], [spec["symbol"]], query_mode=qm, fast_freshness=ffp)
                    pr.disable()
                    cprofiles[plabel] = extract_cprofile_buckets(pr)

        # Comprehensive Step 4 incremental indexing scenarios on isolated click_repo copies
        click_src = PI_LITE_ROOT / "external_eval" / "click_repo"
        inc_bench: dict[str, Any] = {}
        inc_scenarios: list[dict[str, Any]] = []
        if click_src.is_dir():
            c_ws = td / "click_inc_ws"
            shutil.copytree(click_src, c_ws)
            v1_cdb = td / "c_v1.db"
            v2_cdb = td / "c_v2.db"
            WholeGraphIndexBuilder(WholeGraphIndexStore(v1_cdb, enable_python_projections=False)).build_full(c_ws, "python")
            WholeGraphIndexBuilder(WholeGraphIndexStore(v2_cdb, enable_python_projections=True)).build_full(c_ws, "python")
            core_p = c_ws / "src" / "click" / "core.py"
            core_p.write_text(core_p.read_text(encoding="utf-8") + "\n# r2b2a inc edit\ndef _r2b2a_probe():\n    return 1\n", encoding="utf-8")
            m_inc_v1 = WholeGraphIndexBuilder(WholeGraphIndexStore(v1_cdb, enable_python_projections=False)).build_incremental(c_ws, "python")
            m_inc_v2 = WholeGraphIndexBuilder(WholeGraphIndexStore(v2_cdb, enable_python_projections=True)).build_incremental(c_ws, "python")
            r_inc_leg = WholeGraphQueryEngine(WholeGraphIndexStore(v1_cdb)).query(c_ws, ["src/click/core.py"], ["invoke"], query_mode="legacy")
            r_inc_proj = WholeGraphQueryEngine(WholeGraphIndexStore(v2_cdb)).query(c_ws, ["src/click/core.py"], ["invoke"], query_mode="selective_projected", fast_freshness=True)
            inc_bench = {
                "repo": "click_repo_copy",
                "v1_inc_dirty_ms": m_inc_v1.total_build_ms,
                "v2_inc_dirty_ms": m_inc_v2.total_build_ms,
                "dirty_files": m_inc_v2.dirty_files_count,
                "reused_files": m_inc_v2.reused_files_count,
                "post_inc_parity": compare_reports(r_inc_leg, r_inc_proj),
            }

            def _run_inc_scenario(sc_name: str, mutate_fn: Any) -> dict[str, Any]:
                sws = td / f"sc_ws_{sc_name}"
                shutil.copytree(click_src, sws)
                s_v1 = WholeGraphIndexStore(td / f"sc_{sc_name}_v1.db", enable_python_projections=False)
                s_v2 = WholeGraphIndexStore(td / f"sc_{sc_name}_v2.db", enable_python_projections=True)
                WholeGraphIndexBuilder(s_v1).build_full(sws, "python")
                WholeGraphIndexBuilder(s_v2).build_full(sws, "python")
                v1_before_b = s_v1.db_footprint_bytes()
                v2_before_b = s_v2.db_footprint_bytes()
                mutate_fn(sws, s_v1, s_v2)
                b1 = WholeGraphIndexBuilder(s_v1).build_incremental(sws, "python")
                b2 = WholeGraphIndexBuilder(s_v2).build_incremental(sws, "python")
                v1_after_b = s_v1.db_footprint_bytes()
                v2_after_b = s_v2.db_footprint_bytes()
                rl = WholeGraphQueryEngine(s_v1).query(sws, ["src/click/core.py"], ["invoke"], query_mode="legacy", fast_freshness=True)
                rp = WholeGraphQueryEngine(s_v2).query(sws, ["src/click/core.py"], ["invoke"], query_mode="selective_projected", fast_freshness=True)
                return {
                    "scenario": sc_name,
                    "v1_mode": b1.mode,
                    "v2_mode": b2.mode,
                    "v1_inc_ms": round(b1.total_build_ms, 3),
                    "v2_inc_ms": round(b2.total_build_ms, 3),
                    "v1_db_bytes": v1_after_b,
                    "v2_db_bytes": v2_after_b,
                    "v1_growth_bytes": v1_after_b - v1_before_b,
                    "v2_growth_bytes": v2_after_b - v2_before_b,
                    "v2_vs_v1_overhead_bytes": v2_after_b - v1_after_b,
                    "dirty_files": b2.dirty_files_count,
                    "reused_files": b2.reused_files_count,
                    "legacy_query_status": rl.status,
                    "projected_query_status": rp.status,
                    "legacy_query_ms": rl.total_ms,
                    "projected_query_ms": rp.total_ms,
                    "parity": compare_reports(rl, rp),
                }

            inc_scenarios.append(_run_inc_scenario("noop", lambda _w, _1, _2: None))
            inc_scenarios.append(_run_inc_scenario("one_file_edit", lambda w, _1, _2: (w / "src" / "click" / "types.py").write_text((w / "src" / "click" / "types.py").read_text(encoding="utf-8") + "\n_INC_ONE = 1\n", encoding="utf-8")))
            inc_scenarios.append(_run_inc_scenario("multi_file_edit", lambda w, _1, _2: [(w / "src" / "click" / f).write_text((w / "src" / "click" / f).read_text(encoding="utf-8") + "\n_INC_MULTI = 1\n", encoding="utf-8") for f in ("types.py", "utils.py", "exceptions.py", "formatting.py")]))
            inc_scenarios.append(_run_inc_scenario("import_alias_change", lambda w, _1, _2: (w / "src" / "click" / "r2b_alias_mod.py").write_text("from click.core import invoke as click_invoke_alias\n\ndef call_alias(c):\n    return click_invoke_alias(c)\n", encoding="utf-8")))
            inc_scenarios.append(_run_inc_scenario("file_rename", lambda w, _1, _2: (w / "examples" / "aliases" / "aliases.py").rename(w / "examples" / "aliases" / "aliases_renamed.py")))
            inc_scenarios.append(_run_inc_scenario("file_deletion", lambda w, _1, _2: (w / "examples" / "aliases" / "aliases.py").unlink()))
            inc_scenarios.append(_run_inc_scenario("invalid_syntax", lambda w, _1, _2: (w / "src" / "click" / "broken_inc.py").write_text("def broken(:\n    pass\n", encoding="utf-8")))

            def _fault_then_recover(w: Path, _s1: WholeGraphIndexStore, s2: WholeGraphIndexStore) -> None:
                (w / "src" / "click" / "utils.py").write_text((w / "src" / "click" / "utils.py").read_text(encoding="utf-8") + "\n_INC_REC = 1\n", encoding="utf-8")
                try:
                    WholeGraphIndexBuilder(s2).build_incremental(w, "python", fault_inject_stage="in_proj_building")
                except RuntimeError:
                    pass

            inc_scenarios.append(_run_inc_scenario("recovery_after_interrupted", _fault_then_recover))

        out = {
            "workloads": results,
            "memory_comparison": mem_rows,
            "cprofile_listing_engine_5x": cprofiles,
            "incremental_dirty_edit": inc_bench,
            "incremental_scenarios": inc_scenarios,
        }
        out_p = Path(__file__).resolve().parent / "phase_r2b2a_results.json"
        out_p.write_text(json.dumps(out, indent=2, sort_keys=True), encoding="utf-8")
        print(f"[Phase R2B.2A] Wrote results to {out_p}")
        for w in results:
            m = w["modes"]
            print(
                f"  {w['name']} ({w['files']}f): db v1={w['v1_db_bytes']/1048576:.2f}MiB -> v2={w['v2_db_bytes']/1048576:.2f}MiB (+{w['v2_delta_pct']}%) | "
                f"build v1={w['v1_build_ms']}ms v2={w['v2_build_ms']}ms | inc_noop v1={w['v1_inc_noop_ms']}ms v2={w['v2_inc_noop_ms']}ms"
            )
            print(
                f"    legacy p95={m['legacy_v1']['total_ms']['p95']}ms | "
                f"sel_json+fp p95={m['selective_json_fast_fp']['total_ms']['p95']}ms | "
                f"sel_proj+fp p50={m['selective_projected_fast_fp']['total_ms']['p50']}ms p95={m['selective_projected_fast_fp']['total_ms']['p95']}ms ({m['selective_projected_fast_fp']['speedup_vs_legacy_p95']}x)"
            )
        return out
    finally:
        td_obj.cleanup()


if __name__ == "__main__":
    run_benchmark()

