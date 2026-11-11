"""Phase 12B.5b Batch 1 Matched Reproducible Benchmark (`Rust`, `Go`, `JavaScript`).

Runs Phase 12B.4a target-fanout indexing vs Phase 12B.5b whole-graph indexing in separate
fresh subprocesses on pinned commits (`dtolnay/anyhow`, `spf13/cobra`, `expressjs/express`),
recording parser passes, full build duration, incremental rebuild duration, query latency,
SQLite persist cost, `VmHWM` peak RSS, DB footprint, break-even queries, and scope notes.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
from pathlib import Path
import platform
import resource
import shutil
import statistics
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _peak_rss_mb() -> float:
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("VmHWM:"):
                kb = float(line.split(":", 1)[1].strip().split()[0])
                return round(kb / 1024.0, 2)
    except (OSError, ValueError, IndexError):
        pass
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2)


def _cpu_model() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or "unknown"


def _init_git_repo(repo_dir: Path) -> None:
    subprocess.run(["git", "init"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "bench@example.com"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Bench"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "bench_base"], cwd=repo_dir, check=True, capture_output=True)


def _worker_12b4a(lang: str, fixture_rel: str, targets: list[str], inc_edit_rel: str) -> dict[str, Any]:
    from mcp_server.impact.providers.code import _AST_CACHE
    import mcp_server.semantic_index.shadow as shadow_mod
    from mcp_server.semantic_index import ProductionShadowBridge, SemanticIndexStore

    orig_exec = shadow_mod._execute_production_query
    scan_counter = [0]
    t_phase = [time.perf_counter()]

    def _logged_exec(wroot: Any, spec: Any, **kw: Any) -> Any:
        scan_counter[0] += 1
        n = scan_counter[0]
        res = orig_exec(wroot, spec, **kw)
        if n <= 3 or n % 25 == 0:
            print(
                f"  [12b4a:{lang}] scan={n} elapsed={time.perf_counter() - t_phase[0]:.1f}s target={spec.files}::{spec.symbols[:3]}",
                file=sys.stderr,
                flush=True,
            )
        return res

    shadow_mod._execute_production_query = _logged_exec
    try:
        root = REPO_ROOT / fixture_rel
        with TemporaryDirectory(prefix="m5b4a_") as td:
            tdir = Path(td)
            store = SemanticIndexStore(tdir / "p4a.db")
            _AST_CACHE.clear()
            t0 = time.perf_counter()
            bres = ProductionShadowBridge(store).build_file_scoped(
                root,
                targets,
                include_per_symbol_fanout=True,
                store_snapshots=False,
            )
            total_ms = round((time.perf_counter() - t0) * 1000.0, 3)

            inc_copy = tdir / "repo_copy"
            shutil.copytree(root, inc_copy, ignore=shutil.ignore_patterns(".git"))
            _init_git_repo(inc_copy)
            inc_store = SemanticIndexStore(tdir / "p4a_inc.db")
            _AST_CACHE.clear()
            scan_counter[0] = 0
            ProductionShadowBridge(inc_store).build_file_scoped(
                inc_copy, [inc_edit_rel], include_per_symbol_fanout=True, store_snapshots=False
            )
            ed_p = inc_copy / inc_edit_rel
            ed_p.write_text(ed_p.read_text(encoding="utf-8", errors="ignore") + "\n// matched_inc_probe\n", encoding="utf-8")
            _AST_CACHE.clear()
            scan_counter[0] = 0
            t_i0 = time.perf_counter()
            inc_res = ProductionShadowBridge(inc_store).build_file_scoped(
                inc_copy, [inc_edit_rel], include_per_symbol_fanout=True, store_snapshots=False
            )
            inc_ms = round((time.perf_counter() - t_i0) * 1000.0, 3)

            return {
                "total_build_ms": total_ms,
                "adapter_execution_ms": bres.adapter_execution_ms,
                "publish_ms": bres.publish_ms,
                "production_scans": bres.production_scan_count,
                "scoped_target_files": len(targets),
                "db_footprint_bytes": store.db_footprint_bytes(),
                "peak_rss_mb": _peak_rss_mb(),
                "inc_rebuild_ms": inc_ms,
                "inc_scans": inc_res.production_scan_count,
            }
    finally:
        shadow_mod._execute_production_query = orig_exec


def _worker_12b5b(lang: str, fixture_rel: str, queries: list[list[str]], inc_edit_rel: str) -> dict[str, Any]:
    from mcp_server.semantic_index.whole_graph import (
        WholeGraphIndexBuilder,
        WholeGraphIndexStore,
        WholeGraphQueryEngine,
    )

    root = REPO_ROOT / fixture_rel
    with TemporaryDirectory(prefix="m5b_") as td:
        tdir = Path(td)
        store = WholeGraphIndexStore(tdir / "wg.db")
        bm = WholeGraphIndexBuilder(store).build_full(root, lang)

        inc_copy = tdir / "repo_copy"
        shutil.copytree(root, inc_copy, ignore=shutil.ignore_patterns(".git"))
        _init_git_repo(inc_copy)
        inc_store = WholeGraphIndexStore(tdir / "wg_inc.db")
        inc_b = WholeGraphIndexBuilder(inc_store)
        inc_b.build_full(inc_copy, lang)
        ed_p = inc_copy / inc_edit_rel
        ed_p.write_text(ed_p.read_text(encoding="utf-8", errors="ignore") + "\n// matched_inc_probe\n", encoding="utf-8")
        inc_m = inc_b.build_incremental(inc_copy, lang)
        wg_peak_rss_mb = max(bm.peak_rss_mb, inc_m.peak_rss_mb, _peak_rss_mb())

        q_eng = WholeGraphQueryEngine(store)
        from mcp_server.impact.engine import UnifiedImpactEngine
        from mcp_server.impact.models import UnifiedImpactQuery
        from mcp_server.impact.providers.code import CodeImpactProvider, _AST_CACHE

        q_timings: dict[str, dict[str, float]] = {}

        async def _run_q() -> None:
            for rel_f, sym in queries:
                _AST_CACHE.clear()
                tc0 = time.perf_counter()
                await UnifiedImpactEngine(providers=[CodeImpactProvider()]).analyze(
                    UnifiedImpactQuery(workspace_root=str(root), files=[rel_f], symbols=[sym], include_docs=False, include_db=False, include_topology=False)
                )
                cold_ms = round((time.perf_counter() - tc0) * 1000.0, 3)
                wg_res = q_eng.query(root, [rel_f], [sym])
                q_timings[f"{rel_f}::{sym}"] = {
                    "wg_query_ms": wg_res.total_ms,
                    "wg_fp_ms": wg_res.fingerprint_check_ms,
                    "wg_traversal_ms": wg_res.graph_traversal_ms,
                    "cold_ms": cold_ms,
                }

        asyncio.run(_run_q())

        return {
            "source_files_count": bm.source_files_count,
            "semantic_scans_count": bm.semantic_scans_count,
            "target_scans_count": bm.target_specific_production_scans_count,
            "fingerprint_ms": bm.fingerprint_ms,
            "parse_ms": bm.parse_ms,
            "persist_ms": bm.persist_ms,
            "total_build_ms": bm.total_build_ms,
            "db_footprint_bytes": bm.db_footprint_bytes,
            "peak_rss_mb": wg_peak_rss_mb,
            "inc_rebuild_ms": inc_m.total_build_ms,
            "inc_parse_ms": inc_m.parse_ms,
            "inc_persist_ms": inc_m.persist_ms,
            "inc_dirty_files": inc_m.dirty_files_count,
            "inc_reused_files": inc_m.reused_files_count,
            "queries": q_timings,
        }


def _stats(vals: list[float]) -> dict[str, Any]:
    s = sorted(vals)
    return {
        "n": len(s),
        "median": round(float(statistics.median(s)), 3),
        "min": round(float(s[0]), 3),
        "max": round(float(s[-1]), 3),
        "samples": [round(float(x), 3) for x in vals],
    }


def _run_subproc(cmd: list[str]) -> dict[str, Any]:
    proc = subprocess.run(cmd, cwd=str(REPO_ROOT), stdout=subprocess.PIPE, stderr=None, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"Benchmark worker failed with rc={proc.returncode}")
    return json.loads(proc.stdout.strip().splitlines()[-1])


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("12b4a", "12b5b"), default=None)
    parser.add_argument("--payload", type=str, default=None)
    args = parser.parse_args()

    if args.mode and args.payload:
        p = json.loads(args.payload)
        if args.mode == "12b4a":
            print(json.dumps(_worker_12b4a(**p)))
        else:
            print(json.dumps(_worker_12b5b(**p)))
        return

    configs = [
        {
            "lang": "rust",
            "repo_name": "dtolnay/anyhow",
            "repo_commit": "8ea1819c4c7829d0eb09e54a52806f382b8d445b",
            "fixture": "external_eval/anyhow_repo",
            "p4a_targets": ["src/error.rs", "src/context.rs"],
            "inc_edit": "src/error.rs",
            "wg_queries": [["src/error.rs", "msg"], ["src/context.rs", "context"], ["src/chain.rs", "new"]],
            "n_4a": 2,
            "n_4b": 3,
        },
        {
            "lang": "go",
            "repo_name": "spf13/cobra",
            "repo_commit": "a0a6ae020bb3899ff0276067863e50523f897370",
            "fixture": "external_eval/cobra_repo",
            "p4a_targets": ["command.go", "args.go"],
            "inc_edit": "args.go",
            "wg_queries": [["command.go", "ExecuteC"], ["command.go", "Execute"], ["args.go", "ExactArgs"]],
            "n_4a": 1,
            "n_4b": 3,
        },
        {
            "lang": "javascript",
            "repo_name": "expressjs/express",
            "repo_commit": "04bc62787be974874bc1467b23606c36bc9779ba",
            "fixture": "external_eval/express_repo",
            "p4a_targets": ["lib/router/index.js", "lib/application.js"],
            "inc_edit": "lib/application.js",
            "wg_queries": [["lib/router/index.js", "handle"], ["lib/application.js", "lazyrouter"], ["lib/application.js", "use"]],
            "n_4a": 1,
            "n_4b": 3,
        },
    ]

    results: list[dict[str, Any]] = []
    for cfg in configs:
        lang = cfg["lang"]
        p4a_runs = []
        for idx in range(cfg["n_4a"]):
            print(f"[bench] {lang} 12b4a iter {idx + 1}/{cfg['n_4a']}", file=sys.stderr, flush=True)
            p4a_runs.append(
                _run_subproc([
                    sys.executable, __file__, "--mode", "12b4a", "--payload",
                    json.dumps({
                        "lang": lang,
                        "fixture_rel": cfg["fixture"],
                        "targets": cfg["p4a_targets"],
                        "inc_edit_rel": cfg["inc_edit"],
                    }),
                ])
            )
        p4b_runs = []
        for idx in range(cfg["n_4b"]):
            print(f"[bench] {lang} 12b5b iter {idx + 1}/{cfg['n_4b']}", file=sys.stderr, flush=True)
            p4b_runs.append(
                _run_subproc([
                    sys.executable, __file__, "--mode", "12b5b", "--payload",
                    json.dumps({
                        "lang": lang,
                        "fixture_rel": cfg["fixture"],
                        "queries": cfg["wg_queries"],
                        "inc_edit_rel": cfg["inc_edit"],
                    }),
                ])
            )

        q_keys = list(p4b_runs[0]["queries"].keys())
        q_summary = {}
        med_wg_build = float(statistics.median([r["total_build_ms"] for r in p4b_runs]))
        for qk in q_keys:
            wg_s = _stats([r["queries"][qk]["wg_query_ms"] for r in p4b_runs])
            c_s = _stats([r["queries"][qk]["cold_ms"] for r in p4b_runs])
            savings = c_s["median"] - wg_s["median"]
            q_summary[qk] = {
                "wg_query_ms": wg_s,
                "cold_ms": c_s,
                "break_even_queries": math.ceil(med_wg_build / savings) if savings > 0.1 else None,
            }

        med_4a_build = float(statistics.median([r["total_build_ms"] for r in p4a_runs]))
        med_4a_inc = float(statistics.median([r["inc_rebuild_ms"] for r in p4a_runs]))
        med_4b_inc = float(statistics.median([r["inc_rebuild_ms"] for r in p4b_runs]))

        row = {
            "language": lang,
            "repository": cfg["repo_name"],
            "commit": cfg["repo_commit"],
            "fixture": cfg["fixture"],
            "source_files_count": p4b_runs[0]["source_files_count"],
            "scope_asymmetry_note": (
                f"Phase 12B.4a baseline scanned only {len(cfg['p4a_targets'])} scoped target file(s) "
                f"({cfg['p4a_targets']}) with {p4a_runs[0]['production_scans']} target-specific production scans; "
                f"Phase 12B.5b whole-graph indexed all {p4b_runs[0]['source_files_count']} workspace source files "
                f"in 1 parser pass (0 target-specific scans) and supports arbitrary unqueried targets."
            ),
            "phase12b4a_matched": {
                "scoped_target_files": p4a_runs[0]["scoped_target_files"],
                "production_scans": p4a_runs[0]["production_scans"],
                "total_build_ms": _stats([r["total_build_ms"] for r in p4a_runs]),
                "adapter_execution_ms": _stats([r["adapter_execution_ms"] for r in p4a_runs]),
                "publish_ms": _stats([r["publish_ms"] for r in p4a_runs]),
                "inc_rebuild_ms": _stats([r["inc_rebuild_ms"] for r in p4a_runs]),
                "inc_scans": p4a_runs[0]["inc_scans"],
                "peak_rss_mb": _stats([r["peak_rss_mb"] for r in p4a_runs]),
                "db_footprint_bytes": p4a_runs[0]["db_footprint_bytes"],
            },
            "phase12b5b_whole_graph": {
                "parser_passes": 1,
                "files_parsed": p4b_runs[0]["semantic_scans_count"],
                "target_specific_production_scans": 0,
                "fingerprint_ms": _stats([r["fingerprint_ms"] for r in p4b_runs]),
                "parse_ms": _stats([r["parse_ms"] for r in p4b_runs]),
                "persist_ms": _stats([r["persist_ms"] for r in p4b_runs]),
                "total_build_ms": _stats([r["total_build_ms"] for r in p4b_runs]),
                "inc_rebuild_ms": _stats([r["inc_rebuild_ms"] for r in p4b_runs]),
                "inc_parse_ms": _stats([r["inc_parse_ms"] for r in p4b_runs]),
                "inc_persist_ms": _stats([r["inc_persist_ms"] for r in p4b_runs]),
                "inc_dirty_files": p4b_runs[0]["inc_dirty_files"],
                "inc_reused_files": p4b_runs[0]["inc_reused_files"],
                "peak_rss_mb": _stats([r["peak_rss_mb"] for r in p4b_runs]),
                "db_footprint_bytes": p4b_runs[0]["db_footprint_bytes"],
                "queries": q_summary,
            },
            "matched_speedup": {
                "cold_build_speedup_x": round(med_4a_build / max(0.1, med_wg_build), 2),
                "inc_rebuild_speedup_x": round(med_4a_inc / max(0.1, med_4b_inc), 2),
            },
        }
        results.append(row)
        print(
            f"[{lang:10s}] 4a_build={med_4a_build:8.1f}ms ({p4a_runs[0]['production_scans']} scans on {len(cfg['p4a_targets'])} files) "
            f"vs 5b_wg={med_wg_build:7.1f}ms (1 pass, {p4b_runs[0]['source_files_count']} files) ({row['matched_speedup']['cold_build_speedup_x']}x) | "
            f"4a_inc={med_4a_inc:7.1f}ms vs 5b_inc={med_4b_inc:6.1f}ms ({row['matched_speedup']['inc_rebuild_speedup_x']}x)"
        )

    report = {
        "phase": "12B.5b",
        "batch": "Batch 1 (Rust, Go, JavaScript)",
        "title": "Polyglot Whole-Graph Batch 1 Matched Reproducible Benchmark & Certification Report",
        "production_indexed_reads_enabled": False,
        "environment": {
            "platform": platform.platform(),
            "python_version": platform.python_version(),
            "cpu_model": _cpu_model(),
            "cpu_count": os.cpu_count(),
        },
        "results": results,
    }
    out_path = REPO_ROOT / "docs" / "architecture" / "phase12" / "phase12b5b_batch1_certification_report.json"
    out_path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(f"Wrote {out_path}")


if __name__ == "__main__":
    main()

