"""Phase 12B.3a Certification Audit Script: Isolated Subprocess Memory/Latency & Real-Repo Incremental Parity."""
from __future__ import annotations

import argparse
import gc
import json
import os
from pathlib import Path
import resource
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _rss_current_mb() -> float:
    """Current resident set size from Linux /proc/self/status VmRSS (fallback ru_maxrss)."""
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmRSS:"):
                kb = int(line.split()[1])
                return round(kb / 1024.0, 2)
    except OSError:
        pass
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2)


def _peak_rss_mb() -> float:
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2)


def _run_single_repo_worker(manifest_path: Path, db_path: Path) -> dict[str, Any]:
    """Run inside a dedicated clean subprocess per repository to measure true memory & latency."""
    startup_before_import_rss = _rss_current_mb()
    startup_before_import_peak = _peak_rss_mb()

    from mcp_server.impact.engine import UnifiedImpactEngine
    from mcp_server.impact.models import UnifiedImpactQuery
    from mcp_server.impact.providers.code import _AST_CACHE
    from mcp_server.semantic_index import (
        ProductionShadowBridge,
        SemanticIndexStore,
        ShadowParityComparator,
        ShadowQuerySpec,
        canonical_workspace_id,
    )
    import asyncio

    startup_after_import_rss = _rss_current_mb()
    startup_after_import_peak = _peak_rss_mb()

    m = json.loads(manifest_path.read_text(encoding="utf-8"))
    lang = m["language"]
    repo_info = m["repository"]
    fixture_dir = REPO_ROOT / m["fixture_root"]
    scenario = m["scenarios"][0]
    q = ShadowQuerySpec(
        files=(scenario["target_file"],),
        symbols=(scenario["target_symbol"],) if scenario.get("target_symbol") else (),
    )

    _AST_CACHE.clear()
    t_cold0 = time.perf_counter()
    asyncio.run(
        UnifiedImpactEngine().analyze(
            UnifiedImpactQuery(
                files=list(q.files),
                symbols=list(q.symbols),
                workspace_root=str(fixture_dir),
                include_code=True,
                include_db=False,
                include_topology=False,
                include_docs=False,
            )
        )
    )
    cold_ms = round((time.perf_counter() - t_cold0) * 1000.0, 3)
    after_cold_rss = _rss_current_mb()
    after_cold_peak = _peak_rss_mb()

    store = SemanticIndexStore(db_path)
    bridge = ProductionShadowBridge(store)
    _AST_CACHE.clear()
    build_res = bridge.build_full(fixture_dir, [q])
    after_build_rss = _rss_current_mb()
    after_build_peak = _peak_rss_mb()

    comparator = ShadowParityComparator(store)
    parity = comparator.compare_query(fixture_dir, q)
    after_compare_peak = _peak_rss_mb()

    _AST_CACHE.clear()
    gc.collect()
    after_cleanup_rss = _rss_current_mb()

    with store.open_pinned_read_session(canonical_workspace_id(fixture_dir)) as reader:
        files_n = len(reader.get_files())
        syms_n = len(reader.get_symbols())
        edges_n = len(reader.get_edges())

    return {
        "language": lang,
        "repository": repo_info["name"],
        "pinned_commit": repo_info["commit"],
        "files_indexed": files_n,
        "symbols_indexed": syms_n,
        "edges_indexed": edges_n,
        "parity_pass": parity.is_parity_pass,
        "parity_summary": parity.summary,
        "cold_analysis_ms": cold_ms,
        "shadow_build_ms": build_res.total_ms,
        "indexed_read_ms": parity.indexed_read_ms,
        "parity_compare_ms": parity.parity_compare_ms,
        "db_footprint_bytes": build_res.db_footprint_bytes,
        "memory_mb": {
            "startup_before_import_rss_mb": startup_before_import_rss,
            "startup_after_import_rss_mb": startup_after_import_rss,
            "startup_peak_mb": startup_after_import_peak,
            "after_cold_rss_mb": after_cold_rss,
            "after_cold_peak_mb": after_cold_peak,
            "after_shadow_build_rss_mb": after_build_rss,
            "after_shadow_build_peak_mb": after_build_peak,
            "after_compare_peak_mb": after_compare_peak,
            "after_cleanup_rss_mb": after_cleanup_rss,
            "ast_cache_bytes": _AST_CACHE.stats.get("bytes_used", 0),
        },
    }


def _run_read_only_worker(workspace_dir: Path, db_path: Path, query_json: str) -> dict[str, Any]:
    """Measure isolated read-only subprocess startup and pinned snapshot read latency + RSS."""
    from mcp_server.semantic_index import SemanticIndexStore, ShadowQuerySpec, canonical_workspace_id

    q_raw = json.loads(query_json)
    q = ShadowQuerySpec(files=tuple(q_raw["files"]), symbols=tuple(q_raw["symbols"]))
    store = SemanticIndexStore(db_path)
    t0 = time.perf_counter()
    with store.open_pinned_read_session(canonical_workspace_id(workspace_dir)) as reader:
        snap = reader.get_shadow_query(q.canonical_key())
        edges = reader.get_edges()
    read_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    return {
        "isolated_read_ms": read_ms,
        "isolated_read_peak_mb": _peak_rss_mb(),
        "snapshot_present": snap is not None,
        "edges_loaded": len(edges),
    }


def run_workstream_c_real_repo_incremental(tmp_root: Path) -> list[dict[str, Any]]:
    """Workstream C: Genuine incremental mutation parity on disposable copies of pinned real repos."""
    from mcp_server.semantic_index import (
        ProductionShadowBridge,
        SemanticIndexStore,
        ShadowParityComparator,
        ShadowQuerySpec,
        canonical_workspace_id,
        capture_config_fingerprint,
    )

    specs = [
        {
            "lang": "python",
            "manifest": "manifest_click_python.json",
            "unrelated_file": "examples/naval/naval.py",
            "unrelated_append": "\n# phase12b3a unrelated edit\ndef _audit_noop():\n    return 1\n",
            "caller_file": "src/click/phase12b3a_caller.py",
            "caller_content": "from click.core import BaseCommand\n\ndef invoke_wrapper(cmd: BaseCommand, ctx):\n    return cmd.invoke(ctx)\n",
        },
        {
            "lang": "typescript",
            "manifest": "manifest_zod_typescript.json",
            "unrelated_file": "src/helpers/errorUtil.ts",
            "unrelated_append": "\nexport const _auditFlag = true;\n",
            "caller_file": "src/phase12b3a_caller.ts",
            "caller_content": "import { z } from './index';\nexport function runAudit(schema: z.ZodType<any>, val: unknown) { return schema.parse(val); }\n",
        },
        {
            "lang": "go",
            "manifest": "manifest_cobra_go.json",
            "unrelated_file": "bash_completions.go",
            "unrelated_append": "\nfunc _auditHelper() int { return 1 }\n",
            "caller_file": "phase12b3a_caller.go",
            "caller_content": "package cobra\n\nfunc AuditExecute(c *Command) error {\n\t_, err := c.ExecuteC()\n\treturn err\n}\n",
        },
        {
            "lang": "java",
            "manifest": "manifest_javapoet_java.json",
            "unrelated_file": "src/main/java/com/squareup/javapoet/Util.java",
            "unrelated_append": "\n// phase12b3a unrelated comment\n",
            "caller_file": "src/main/java/com/squareup/javapoet/AuditCaller.java",
            "caller_content": "package com.squareup.javapoet;\npublic class AuditCaller {\n  public MethodSpec.Builder call() { return MethodSpec.methodBuilder(\"audit\"); }\n}\n",
        },
    ]

    manifests_dir = REPO_ROOT / "docs" / "architecture" / "phase12" / "manifests_real_repo"
    records: list[dict[str, Any]] = []
    for sp in specs:
        m = json.loads((manifests_dir / sp["manifest"]).read_text(encoding="utf-8"))
        src_repo = REPO_ROOT / m["fixture_root"]
        scenario = m["scenarios"][0]
        copy_repo = tmp_root / f"copy_{sp['lang']}"
        shutil.copytree(src_repo, copy_repo)

        q = ShadowQuerySpec(
            files=(scenario["target_file"],),
            symbols=(scenario["target_symbol"],) if scenario.get("target_symbol") else (),
        )
        store = SemanticIndexStore(tmp_root / f"inc_{sp['lang']}.db")
        bridge = ProductionShadowBridge(store)
        comp = ShadowParityComparator(store)

        cfg1 = capture_config_fingerprint(copy_repo, build_flags=("baseline",))
        g1 = bridge.build_full(copy_repo, [q], config=cfg1)
        p1 = comp.compare_query(copy_repo, q, config=cfg1)

        # Mutation 1: Unrelated file edit -> genuine incremental reuse (mode=="incremental", queries_reused==1, queries_rebuilt==0)
        unrel_path = copy_repo / sp["unrelated_file"]
        if unrel_path.is_file():
            unrel_path.write_text(unrel_path.read_text(encoding="utf-8") + sp["unrelated_append"], encoding="utf-8")
        else:
            unrel_path.parent.mkdir(parents=True, exist_ok=True)
            unrel_path.write_text(sp["unrelated_append"], encoding="utf-8")
        g2 = bridge.build_incremental(copy_repo, [q], config=cfg1)
        p2 = comp.compare_query(copy_repo, q, config=cfg1)

        # Mutation 2: Add new caller referencing target symbol -> genuine incremental query rebuild (queries_rebuilt==1)
        caller_path = copy_repo / sp["caller_file"]
        caller_path.write_text(sp["caller_content"], encoding="utf-8")
        g3 = bridge.build_incremental(copy_repo, [q], config=cfg1)
        p3 = comp.compare_query(copy_repo, q, config=cfg1)

        # Mutation 3: Configuration change -> explicitly reported separately as fallback_full
        cfg2 = capture_config_fingerprint(copy_repo, build_flags=("release",))
        g4 = bridge.build_incremental(copy_repo, [q], config=cfg2)
        p4 = comp.compare_query(copy_repo, q, config=cfg2)

        with store.open_pinned_read_session(canonical_workspace_id(copy_repo)) as r3:
            edges_after_caller = len(r3.get_edges())

        records.append(
            {
                "language": sp["lang"],
                "repository": m["repository"]["name"],
                "pinned_commit": m["repository"]["commit"],
                "baseline_build": {"mode": g1.mode, "parity_pass": p1.is_parity_pass, "edges": g1.edges_rebuilt},
                "unrelated_edit": {
                    "mode": g2.mode,
                    "files_reused": g2.files_reused,
                    "files_rebuilt": g2.files_rebuilt,
                    "queries_reused": g2.queries_reused,
                    "queries_rebuilt": g2.queries_rebuilt,
                    "parity_pass": p2.is_parity_pass,
                    "edges": g2.edges_reused + g2.edges_rebuilt,
                },
                "caller_addition": {
                    "mode": g3.mode,
                    "files_reused": g3.files_reused,
                    "files_rebuilt": g3.files_rebuilt,
                    "queries_reused": g3.queries_reused,
                    "queries_rebuilt": g3.queries_rebuilt,
                    "parity_pass": p3.is_parity_pass,
                    "edges": edges_after_caller,
                },
                "config_change_fallback": {
                    "mode": g4.mode,
                    "reason": g4.reason,
                    "parity_pass": p4.is_parity_pass,
                },
            }
        )
    return records


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker-manifest", type=str, default=None)
    parser.add_argument("--worker-db", type=str, default=None)
    parser.add_argument("--read-worker-ws", type=str, default=None)
    parser.add_argument("--read-worker-db", type=str, default=None)
    parser.add_argument("--read-worker-query", type=str, default=None)
    args = parser.parse_args()

    if args.worker_manifest and args.worker_db:
        out = _run_single_repo_worker(Path(args.worker_manifest), Path(args.worker_db))
        print(json.dumps(out))
        return

    if args.read_worker_ws and args.read_worker_db and args.read_worker_query:
        out = _run_read_only_worker(Path(args.read_worker_ws), Path(args.read_worker_db), args.read_worker_query)
        print(json.dumps(out))
        return

    manifests_dir = REPO_ROOT / "docs" / "architecture" / "phase12" / "manifests_real_repo"
    manifest_paths = sorted(manifests_dir.glob("manifest_*.json"))
    isolated_rows: list[dict[str, Any]] = []

    with TemporaryDirectory(prefix="pi_phase12b3a_audit_") as tmp_dir:
        tmp_root = Path(tmp_dir)
        for idx, mpath in enumerate(manifest_paths):
            db_path = tmp_root / f"iso_{idx:02d}.db"
            proc = subprocess.run(
                [sys.executable, __file__, "--worker-manifest", str(mpath), "--worker-db", str(db_path)],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                check=True,
            )
            row = json.loads(proc.stdout.strip().splitlines()[-1])

            m = json.loads(mpath.read_text(encoding="utf-8"))
            sc = m["scenarios"][0]
            q_json = json.dumps({"files": [sc["target_file"]], "symbols": [sc["target_symbol"]] if sc.get("target_symbol") else []})
            r_proc = subprocess.run(
                [
                    sys.executable,
                    __file__,
                    "--read-worker-ws",
                    str(REPO_ROOT / m["fixture_root"]),
                    "--read-worker-db",
                    str(db_path),
                    "--read-worker-query",
                    q_json,
                ],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                check=True,
            )
            r_row = json.loads(r_proc.stdout.strip().splitlines()[-1])
            row["isolated_readonly"] = r_row
            isolated_rows.append(row)
            print(
                f"[ISO {row['language']:10s}] pass={row['parity_pass']} "
                f"cold={row['cold_analysis_ms']:6.1f}ms build={row['shadow_build_ms']:6.1f}ms "
                f"ro_read={r_row['isolated_read_ms']:5.2f}ms "
                f"peak={row['memory_mb']['after_compare_peak_mb']:6.1f}MB "
                f"ro_peak={r_row['isolated_read_peak_mb']:5.1f}MB "
                f"start_rss={row['memory_mb']['startup_before_import_rss_mb']:5.1f}->{row['memory_mb']['startup_after_import_rss_mb']:5.1f}MB"
            )

        inc_rows = run_workstream_c_real_repo_incremental(tmp_root / "inc_copies")
        for r in inc_rows:
            print(
                f"[INC {r['language']:10s}] unrl={r['unrelated_edit']['mode']}(q_reused={r['unrelated_edit']['queries_reused']},pass={r['unrelated_edit']['parity_pass']}) "
                f"call={r['caller_addition']['mode']}(q_rebuilt={r['caller_addition']['queries_rebuilt']},pass={r['caller_addition']['parity_pass']}) "
                f"cfg={r['config_change_fallback']['mode']}(pass={r['config_change_fallback']['parity_pass']})"
            )

    report = {
        "phase": "12B.3a",
        "title": "Independent Shadow Parity, Schema Compatibility & Isolated Resource Audit",
        "isolated_repository_benchmarks": isolated_rows,
        "real_repo_incremental_mutations": inc_rows,
        "all_isolated_parity_passed": all(r["parity_pass"] for r in isolated_rows),
        "all_incremental_parity_passed": all(
            r["baseline_build"]["parity_pass"]
            and r["unrelated_edit"]["parity_pass"]
            and r["caller_addition"]["parity_pass"]
            and r["config_change_fallback"]["parity_pass"]
            for r in inc_rows
        ),
    }
    out_path = REPO_ROOT / "docs" / "architecture" / "phase12" / "phase12b3a_audit_report.json"
    out_path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")


if __name__ == "__main__":
    main()
