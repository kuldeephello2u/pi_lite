"""Phase R2B.2B1 Stage 2 — Polyglot Legacy Baseline Profiler across TS, JS, Rust, Go, C++."""
from __future__ import annotations

import cProfile
import json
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

from mcp_server.semantic_index.whole_graph import (  # noqa: E402
    WholeGraphIndexBuilder,
    WholeGraphIndexStore,
    WholeGraphQueryEngine,
    discover_language_files,
)


def summarize(vals: list[float]) -> dict[str, Any]:
    s = sorted(vals)
    n = len(s)

    def pct(p: float) -> float:
        if n == 1:
            return round(s[0], 2)
        idx = (p / 100.0) * (n - 1)
        lo = int(idx)
        hi = min(n - 1, lo + 1)
        frac = idx - lo
        return round(s[lo] + (s[hi] - s[lo]) * frac, 2)

    return {
        "runs": n,
        "p50": pct(50.0),
        "p95": pct(95.0),
        "p99": pct(99.0),
        "min": round(s[0], 2),
        "max": round(s[-1], 2),
        "stdev": round(statistics.stdev(s), 2) if n > 1 else 0.0,
    }


def extract_cprofile_buckets(pr: cProfile.Profile) -> dict[str, Any]:
    ps = pstats.Stats(pr)
    json_ms, json_calls = 0.0, 0
    pathlib_ms, pathlib_calls = 0.0, 0
    sqlite_ms, sqlite_calls = 0.0, 0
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
        elif "sqlite3" in fn_file or "sqlite3." in fn_name:
            sqlite_ms += tt_ms
            sqlite_calls += nc
    top = sorted(ps.stats.items(), key=lambda kv: kv[1][2], reverse=True)[:8]
    cwd = str(PI_LITE_ROOT) + "/"
    return {
        "cprofile_total_self_ms": round(total_ms, 2),
        "json_self_ms": round(json_ms, 2),
        "json_decode_calls": json_calls,
        "pathlib_self_ms": round(pathlib_ms, 2),
        "pathlib_calls": pathlib_calls,
        "sqlite_self_ms": round(sqlite_ms, 2),
        "sqlite_calls": sqlite_calls,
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


def measure_child_memory(db_path: Path, ws: Path, tf: str, sym: str, fast_fp: bool) -> dict[str, Any]:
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

db_p, ws_p, tf, sym, fast_fp = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5] == '1'
eng = WholeGraphQueryEngine(WholeGraphIndexStore(Path(db_p)))
m0 = vmhwm()
tracemalloc.start()
res = eng.query(ws_p, [tf], [sym], query_mode='legacy', fast_freshness=fast_fp)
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
        [sys.executable, "-c", probe, str(db_path), str(ws), tf, sym, "1" if fast_fp else "0"],
        cwd=str(PI_LITE_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout.strip().splitlines()[-1])


def run_profiling() -> dict[str, Any]:
    workloads = [
        {
            "language": "typescript",
            "repo_name": "external_eval/zod_repo",
            "workspace": PI_LITE_ROOT / "external_eval" / "zod_repo",
            "file": "src/types.ts",
            "symbol": "safeParse",
            "dirty_file": "src/types.ts",
            "dirty_append": "\nexport const _r2b2b1_probe = 1;\n",
        },
        {
            "language": "javascript",
            "repo_name": "external_eval/express_repo",
            "workspace": PI_LITE_ROOT / "external_eval" / "express_repo",
            "file": "lib/application.js",
            "symbol": "lazyrouter",
            "dirty_file": "lib/application.js",
            "dirty_append": "\n// r2b2b1 probe\n",
        },
        {
            "language": "rust",
            "repo_name": "external_eval/anyhow_repo",
            "workspace": PI_LITE_ROOT / "external_eval" / "anyhow_repo",
            "file": "src/error.rs",
            "symbol": "msg",
            "dirty_file": "src/error.rs",
            "dirty_append": "\n// r2b2b1 probe\n",
        },
        {
            "language": "go",
            "repo_name": "external_eval/cobra_repo",
            "workspace": PI_LITE_ROOT / "external_eval" / "cobra_repo",
            "file": "args.go",
            "symbol": "ExactArgs",
            "dirty_file": "args.go",
            "dirty_append": "\n// r2b2b1 probe\n",
        },
        {
            "language": "cpp",
            "repo_name": "external_eval/fmt_repo",
            "workspace": PI_LITE_ROOT / "external_eval" / "fmt_repo",
            "file": "include/fmt/core.h",
            "symbol": "vformat",
            "dirty_file": "include/fmt/core.h",
            "dirty_append": "\n// r2b2b1 probe\n",
        },
    ]

    td_obj = tempfile.TemporaryDirectory()
    td = Path(td_obj.name)
    out_rows: list[dict[str, Any]] = []
    try:
        for spec in workloads:
            lang = spec["language"]
            ws: Path = spec["workspace"]
            if not ws.is_dir():
                out_rows.append({"language": lang, "repo_name": spec["repo_name"], "available": False})
                continue

            src_files = discover_language_files(ws, lang)
            src_total_bytes = sum((ws / rp).stat().st_size for rp in src_files if (ws / rp).is_file())

            db = td / f"{lang}_v1.db"
            store = WholeGraphIndexStore(db, enable_python_projections=False)
            bm = WholeGraphIndexBuilder(store).build_full(ws, lang)
            inc_noop = WholeGraphIndexBuilder(store).build_incremental(ws, lang)

            with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as conn:
                meta_stats = conn.execute(
                    "SELECT COUNT(*), COALESCE(SUM(length(metadata_json)), 0), COALESCE(MAX(length(metadata_json)), 0) "
                    "FROM graph_file_metadata WHERE generation_id = ?",
                    (bm.generation_id,),
                ).fetchone()
                cs_cnt = int(conn.execute("SELECT COUNT(*) FROM graph_callsites WHERE generation_id = ?", (bm.generation_id,)).fetchone()[0])
                sym_cnt = int(conn.execute("SELECT COUNT(*) FROM symbol_declarations WHERE generation_id = ?", (bm.generation_id,)).fetchone()[0])
                dep_cnt = int(conn.execute("SELECT COUNT(*) FROM semantic_dependencies WHERE generation_id = ?", (bm.generation_id,)).fetchone()[0])

            # Incremental 1-file dirty benchmark on isolated copy
            ws_copy = td / f"{lang}_copy"
            shutil.copytree(ws, ws_copy)
            db_copy = td / f"{lang}_copy_v1.db"
            st_copy = WholeGraphIndexStore(db_copy, enable_python_projections=False)
            WholeGraphIndexBuilder(st_copy).build_full(ws_copy, lang)
            dp = ws_copy / spec["dirty_file"]
            dp.write_text(dp.read_text(encoding="utf-8", errors="ignore") + spec["dirty_append"], encoding="utf-8")
            inc_dirty = WholeGraphIndexBuilder(st_copy).build_incremental(ws_copy, lang)

            eng = WholeGraphQueryEngine(store)
            mode_bench: dict[str, Any] = {}
            fanout: dict[str, Any] = {}
            for label, ffp in [("legacy_orig_fp", False), ("legacy_fast_fp", True)]:
                t_c0 = perf_counter()
                r0 = eng.query(ws, [spec["file"]], [spec["symbol"]], query_mode="legacy", fast_freshness=ffp)
                first_ms = round((perf_counter() - t_c0) * 1000.0, 2)
                if not fanout and r0.report is not None:
                    fanout = {
                        "status": r0.status,
                        "edges": len(r0.report.graph_edges),
                        "entities": r0.report.metrics.get("total_entities"),
                        "direct_callers": len(r0.report.impacted_code.get("direct_callers", [])),
                        "tests_affected": len(r0.report.impacted_code.get("tests_affected", [])),
                        "heuristic_candidates": len(r0.report.impacted_code.get("heuristic_candidates", [])),
                    }
                for _ in range(3):
                    eng.query(ws, [spec["file"]], [spec["symbol"]], query_mode="legacy", fast_freshness=ffp)
                tots, fps, trs = [], [], []
                for _ in range(15):
                    r = eng.query(ws, [spec["file"]], [spec["symbol"]], query_mode="legacy", fast_freshness=ffp)
                    tots.append(r.total_ms)
                    fps.append(r.fingerprint_check_ms)
                    trs.append(r.graph_traversal_ms)
                mode_bench[label] = {
                    "first_ms": first_ms,
                    "total_ms": summarize(tots),
                    "fp_ms_p50": summarize(fps)["p50"],
                    "tr_ms_p50": summarize(trs)["p50"],
                }

            pr = cProfile.Profile()
            pr.enable()
            for _ in range(5):
                eng.query(ws, [spec["file"]], [spec["symbol"]], query_mode="legacy", fast_freshness=False)
            pr.disable()

            mem_orig = measure_child_memory(db, ws, spec["file"], spec["symbol"], False)
            mem_fast = measure_child_memory(db, ws, spec["file"], spec["symbol"], True)

            out_rows.append({
                "language": lang,
                "repo_name": spec["repo_name"],
                "target": f"{spec['file']}::{spec['symbol']}",
                "available": True,
                "source_files_count": len(src_files),
                "source_total_bytes": src_total_bytes,
                "db_bytes": store.db_footprint_bytes(),
                "full_build": {
                    "total_ms": bm.total_build_ms,
                    "parse_ms": bm.parse_ms,
                    "persist_ms": bm.persist_ms,
                },
                "incremental": {
                    "noop_ms": inc_noop.total_build_ms,
                    "one_file_dirty_ms": inc_dirty.total_build_ms,
                    "dirty_files": inc_dirty.dirty_files_count,
                    "reused_files": inc_dirty.reused_files_count,
                },
                "table_sizes": {
                    "metadata_rows": int(meta_stats[0]),
                    "metadata_json_total_bytes": int(meta_stats[1]),
                    "metadata_json_max_bytes": int(meta_stats[2]),
                    "callsites_rows": cs_cnt,
                    "symbols_rows": sym_cnt,
                    "dependencies_rows": dep_cnt,
                },
                "fanout": fanout,
                "query_modes": mode_bench,
                "cold_child_memory": {
                    "orig_fp": mem_orig,
                    "fast_fp": mem_fast,
                },
                "cprofile_5x_orig_fp": extract_cprofile_buckets(pr),
            })

        out_p = Path(__file__).resolve().parent / "polyglot_baselines.json"
        out_p.write_text(json.dumps({"workloads": out_rows}, indent=2, sort_keys=True), encoding="utf-8")
        print(f"[R2B.2B1 Stage 2] Wrote {out_p}")
        for r in out_rows:
            if not r.get("available"):
                print(f"  {r['language']}: MISSING")
                continue
            qm = r["query_modes"]["legacy_orig_fp"]
            qmf = r["query_modes"]["legacy_fast_fp"]
            ts = r["table_sizes"]
            cp = r["cprofile_5x_orig_fp"]
            mm = r["cold_child_memory"]["orig_fp"]
            print(
                f"  {r['language']:10s} ({r['source_files_count']:3d}f, {r['source_total_bytes']/1024:.0f}KiB, db={r['db_bytes']/1048576:.2f}MiB, meta_json={ts['metadata_json_total_bytes']/1024:.0f}KiB) | "
                f"orig p50={qm['total_ms']['p50']}ms p95={qm['total_ms']['p95']}ms (fp={qm['fp_ms_p50']} tr={qm['tr_ms_p50']}) | "
                f"fast_fp p50={qmf['total_ms']['p50']}ms p95={qmf['total_ms']['p95']}ms | "
                f"VmHWM={mm['vmhwm_after_mb']}MB tm={mm['tracemalloc_peak_mb']}MB | "
                f"json={cp['json_self_ms']}ms({cp['json_decode_calls']}c) path={cp['pathlib_self_ms']}ms({cp['pathlib_calls']}c)"
            )
        return {"workloads": out_rows}
    finally:
        td_obj.cleanup()


if __name__ == "__main__":
    run_profiling()

