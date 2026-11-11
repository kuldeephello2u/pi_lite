"""Phase R2B.2B1 Stage 6 — C++ Legacy vs Selective Projected Benchmark Suite."""
from __future__ import annotations

import cProfile
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from time import perf_counter
from typing import Any

PI_LITE_ROOT = Path(__file__).resolve().parents[2]
if str(PI_LITE_ROOT) not in sys.path:
    sys.path.insert(0, str(PI_LITE_ROOT))

from benchmarks.phase_r2b2a.run_phase_r2b2a_benchmark import compare_reports, extract_cprofile_buckets, summarize  # noqa: E402
from mcp_server.semantic_index.whole_graph import (  # noqa: E402
    WholeGraphIndexBuilder,
    WholeGraphIndexStore,
    WholeGraphQueryEngine,
)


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
res = eng.query(ws_p, [tf], [sym], query_mode=qmode, fast_freshness=fast_fp)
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


def run_cpp_benchmark() -> dict[str, Any]:
    fmt_ws = PI_LITE_ROOT / "external_eval" / "fmt_repo"
    if not fmt_ws.is_dir():
        raise RuntimeError(f"Missing external_eval/fmt_repo at {fmt_ws}")

    td_obj = tempfile.TemporaryDirectory()
    td = Path(td_obj.name)
    try:
        v1_db = td / "fmt_v1.db"
        v2_db = td / "fmt_v2.db"
        st_v1 = WholeGraphIndexStore(v1_db, enable_cpp_projections=False)
        st_v2 = WholeGraphIndexStore(v2_db, enable_cpp_projections=True)

        bm1 = WholeGraphIndexBuilder(st_v1).build_full(fmt_ws, "cpp")
        v1_bytes = st_v1.db_footprint_bytes()
        bm2 = WholeGraphIndexBuilder(st_v2).build_full(fmt_ws, "cpp")
        v2_bytes = st_v2.db_footprint_bytes()

        inc1 = WholeGraphIndexBuilder(st_v1).build_incremental(fmt_ws, "cpp")
        inc2 = WholeGraphIndexBuilder(st_v2).build_incremental(fmt_ws, "cpp")

        eng_v1 = WholeGraphQueryEngine(st_v1)
        eng_v2 = WholeGraphQueryEngine(st_v2)

        workloads_spec = [
            ("fmt_vformat", "include/fmt/core.h", "vformat"),
            ("fmt_format_to_n", "include/fmt/core.h", "format_to_n"),
        ]
        workloads_out: list[dict[str, Any]] = []
        cprofiles: dict[str, Any] = {}
        mem_rows: list[dict[str, Any]] = []

        for wname, tf, sym in workloads_spec:
            base = eng_v1.query(fmt_ws, [tf], [sym], query_mode="legacy", fast_freshness=False)
            modes = [
                ("legacy_v1_orig_fp", eng_v1, "legacy", False),
                ("legacy_v1_fast_fp", eng_v1, "legacy", True),
                ("legacy_v2_rollback", eng_v2, "legacy", False),
                ("selective_projected_orig_fp", eng_v2, "selective_projected", False),
                ("selective_projected_fast_fp", eng_v2, "selective_projected", True),
            ]
            mode_out: dict[str, Any] = {}
            parity_out: dict[str, Any] = {}
            for mlabel, eng, qm, ffp in modes:
                t_c0 = perf_counter()
                r0 = eng.query(fmt_ws, [tf], [sym], query_mode=qm, fast_freshness=ffp)
                first_ms = round((perf_counter() - t_c0) * 1000.0, 2)
                parity_out[mlabel] = compare_reports(base, r0)
                for _ in range(3):
                    eng.query(fmt_ws, [tf], [sym], query_mode=qm, fast_freshness=ffp)
                tots, fps, trs = [], [], []
                for _ in range(15):
                    r = eng.query(fmt_ws, [tf], [sym], query_mode=qm, fast_freshness=ffp)
                    tots.append(r.total_ms)
                    fps.append(r.fingerprint_check_ms)
                    trs.append(r.graph_traversal_ms)
                mode_out[mlabel] = {
                    "first_ms": first_ms,
                    "total_ms": summarize(tots),
                    "fp_ms_p50": summarize(fps)["p50"],
                    "tr_ms_p50": summarize(trs)["p50"],
                }

            base_orig_p95 = mode_out["legacy_v1_orig_fp"]["total_ms"]["p95"]
            base_fast_p95 = mode_out["legacy_v1_fast_fp"]["total_ms"]["p95"]
            for mlabel in mode_out:
                mp95 = mode_out[mlabel]["total_ms"]["p95"]
                mode_out[mlabel]["speedup_vs_legacy_orig_p95"] = round(base_orig_p95 / mp95, 2) if mp95 > 0 else 0.0
                mode_out[mlabel]["speedup_vs_legacy_fast_p95"] = round(base_fast_p95 / mp95, 2) if mp95 > 0 else 0.0

            workloads_out.append({"name": wname, "file": tf, "symbol": sym, "modes": mode_out, "parity": parity_out})

            if wname == "fmt_vformat":
                mem_rows.append({
                    "name": wname,
                    "legacy_v1_orig_fp": measure_child_memory(v1_db, fmt_ws, tf, sym, "legacy", False),
                    "legacy_v1_fast_fp": measure_child_memory(v1_db, fmt_ws, tf, sym, "legacy", True),
                    "selective_projected_fast_fp": measure_child_memory(v2_db, fmt_ws, tf, sym, "selective_projected", True),
                })
                for plabel, eng_o, qm, ffp in [
                    ("legacy_v1_orig_fp", eng_v1, "legacy", False),
                    ("selective_projected_fast_fp", eng_v2, "selective_projected", True),
                ]:
                    pr = cProfile.Profile()
                    pr.enable()
                    for _ in range(5):
                        eng_o.query(fmt_ws, [tf], [sym], query_mode=qm, fast_freshness=ffp)
                    pr.disable()
                    cprofiles[plabel] = extract_cprofile_buckets(pr)

        # Incremental dirty-edit benchmark on isolated copy of fmt_repo
        inc_scenarios: list[dict[str, Any]] = []

        def _run_inc(sc_name: str, mutate_fn: Any) -> dict[str, Any]:
            sws = td / f"fmt_sc_{sc_name}"
            shutil.copytree(fmt_ws, sws)
            s1 = WholeGraphIndexStore(td / f"fmt_{sc_name}_v1.db", enable_cpp_projections=False)
            s2 = WholeGraphIndexStore(td / f"fmt_{sc_name}_v2.db", enable_cpp_projections=True)
            WholeGraphIndexBuilder(s1).build_full(sws, "cpp")
            WholeGraphIndexBuilder(s2).build_full(sws, "cpp")
            v1_b0 = s1.db_footprint_bytes()
            v2_b0 = s2.db_footprint_bytes()
            mutate_fn(sws, s2)
            b1 = WholeGraphIndexBuilder(s1).build_incremental(sws, "cpp")
            b2 = WholeGraphIndexBuilder(s2).build_incremental(sws, "cpp")
            rl = WholeGraphQueryEngine(s1).query(sws, ["include/fmt/core.h"], ["vformat"], query_mode="legacy", fast_freshness=True)
            rp = WholeGraphQueryEngine(s2).query(sws, ["include/fmt/core.h"], ["vformat"], query_mode="selective_projected", fast_freshness=True)
            return {
                "scenario": sc_name,
                "v1_inc_ms": round(b1.total_build_ms, 2),
                "v2_inc_ms": round(b2.total_build_ms, 2),
                "dirty_files": b2.dirty_files_count,
                "reused_files": b2.reused_files_count,
                "v1_growth_bytes": s1.db_footprint_bytes() - v1_b0,
                "v2_growth_bytes": s2.db_footprint_bytes() - v2_b0,
                "legacy_query_ms": rl.total_ms,
                "projected_query_ms": rp.total_ms,
                "parity": compare_reports(rl, rp),
            }

        inc_scenarios.append(_run_inc("noop", lambda _w, _s: None))
        inc_scenarios.append(_run_inc("one_cc_edit", lambda w, _s: (w / "src" / "os.cc").write_text((w / "src" / "os.cc").read_text(encoding="utf-8") + "\n// r2b2b1 edit\n", encoding="utf-8")))
        inc_scenarios.append(_run_inc("add_alias_header", lambda w, _s: (w / "include" / "fmt" / "r2b_alias.h").write_text('#pragma once\n#include "core.h"\nnamespace fmt { using BufAlias = fmt::buffer<char>; }\n', encoding="utf-8")))

        def _fault_recover(w: Path, s2: WholeGraphIndexStore) -> None:
            (w / "src" / "os.cc").write_text((w / "src" / "os.cc").read_text(encoding="utf-8") + "\n// rec\n", encoding="utf-8")
            try:
                WholeGraphIndexBuilder(s2).build_incremental(w, "cpp", fault_inject_stage="in_proj_building")
            except RuntimeError:
                pass

        inc_scenarios.append(_run_inc("recovery_after_interrupted", _fault_recover))

        out = {
            "repo": "external_eval/fmt_repo",
            "files": bm1.source_files_count,
            "v1_build_ms": bm1.total_build_ms,
            "v2_build_ms": bm2.total_build_ms,
            "v1_inc_noop_ms": inc1.total_build_ms,
            "v2_inc_noop_ms": inc2.total_build_ms,
            "v1_db_bytes": v1_bytes,
            "v2_db_bytes": v2_bytes,
            "v2_delta_bytes": v2_bytes - v1_bytes,
            "v2_delta_pct": round((v2_bytes - v1_bytes) * 100.0 / max(1, v1_bytes), 2),
            "workloads": workloads_out,
            "memory_comparison": mem_rows,
            "cprofile_5x_fmt_vformat": cprofiles,
            "incremental_scenarios": inc_scenarios,
        }
        out_p = Path(__file__).resolve().parent / "cpp_selective_results.json"
        out_p.write_text(json.dumps(out, indent=2, sort_keys=True), encoding="utf-8")
        print(f"[R2B.2B1 Stage 6] Wrote {out_p}")
        print(
            f"  fmt_repo ({bm1.source_files_count}f): db v1={v1_bytes/1048576:.2f}MiB -> v2={v2_bytes/1048576:.2f}MiB (+{out['v2_delta_pct']}%) | "
            f"build v1={bm1.total_build_ms}ms v2={bm2.total_build_ms}ms | inc_noop v1={inc1.total_build_ms}ms v2={inc2.total_build_ms}ms"
        )
        for w in workloads_out:
            m = w["modes"]
            print(
                f"  {w['name']:18s}: leg_orig p95={m['legacy_v1_orig_fp']['total_ms']['p95']}ms | "
                f"leg_fast p95={m['legacy_v1_fast_fp']['total_ms']['p95']}ms | "
                f"sel_orig p95={m['selective_projected_orig_fp']['total_ms']['p95']}ms ({m['selective_projected_orig_fp']['speedup_vs_legacy_orig_p95']}x) | "
                f"sel_fast p50={m['selective_projected_fast_fp']['total_ms']['p50']}ms p95={m['selective_projected_fast_fp']['total_ms']['p95']}ms "
                f"({m['selective_projected_fast_fp']['speedup_vs_legacy_orig_p95']}x vs orig, {m['selective_projected_fast_fp']['speedup_vs_legacy_fast_p95']}x vs fast)"
            )
        return out
    finally:
        td_obj.cleanup()


if __name__ == "__main__":
    run_cpp_benchmark()

