"""Phase 12B.4a-1 Certification Evaluator: Workstream B (Unseen-Target Independence) & D (Scalability / Break-Even)."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import resource
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _peak_rss_mb() -> float:
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2)


def _evaluate_worker(manifest_path: Path, db_dir: Path, measure_incremental: bool) -> dict[str, Any]:
    from evaluate_phase12b4a_reconstruction import _pick_unseen_and_uncovered_targets
    from mcp_server.impact.providers.code import _AST_CACHE
    from mcp_server.semantic_index import (
        IndexedQueryReconstructionEngine,
        ProductionShadowBridge,
        ReconstructionParityComparator,
        SemanticIndexStore,
        ShadowQuerySpec,
        canonical_workspace_id,
    )
    from mcp_server.semantic_index.shadow import _execute_production_query

    m = json.loads(manifest_path.read_text(encoding="utf-8"))
    lang = m["language"]
    repo_info = m["repository"]
    fixture_dir = REPO_ROOT / m["fixture_root"]
    scenario = m["scenarios"][0]
    primary_file = scenario["target_file"]
    primary_sym = scenario.get("target_symbol")

    unseen_target, _uncovered_file = _pick_unseen_and_uncovered_targets(fixture_dir, primary_file, primary_sym)
    q_primary = ShadowQuerySpec(files=(primary_file,), symbols=(primary_sym,) if primary_sym else ())
    q_unseen = ShadowQuerySpec(files=(unseen_target[0],), symbols=(unseen_target[1],) if unseen_target[1] else ())
    covered_targets = sorted({primary_file, unseen_target[0]})

    print(f"[{lang}] stage=1_nofan_start", file=sys.stderr, flush=True)
    # 1. Truly-unqueried control: build WITHOUT per-symbol fanout (`whole_q` only)
    nofan_db = db_dir / f"{lang}_nofan.db"
    nofan_store = SemanticIndexStore(nofan_db)
    _AST_CACHE.clear()
    t_nofan0 = time.perf_counter()
    nofan_res = ProductionShadowBridge(nofan_store).build_file_scoped(
        fixture_dir,
        covered_targets,
        include_per_symbol_fanout=False,
        store_snapshots=False,
    )
    nofan_build_ms = round((time.perf_counter() - t_nofan0) * 1000.0, 3)
    with nofan_store.open_pinned_read_session(canonical_workspace_id(fixture_dir)) as r:
        nofan_cov = r.get_coverage()
    unqueried_strict_res = IndexedQueryReconstructionEngine(nofan_store, allow_cold_fallback=False).reconstruct(
        fixture_dir, q_unseen
    )

    print(f"[{lang}] stage=2_fscoped_start nofan_ms={nofan_build_ms}", file=sys.stderr, flush=True)
    # 2. Certified FILE_SCOPED relational build (`include_per_symbol_fanout=True, store_snapshots=False`)
    fscope_db = db_dir / f"{lang}_fscoped.db"
    fscope_store = SemanticIndexStore(fscope_db)
    _AST_CACHE.clear()
    t_build0 = time.perf_counter()
    build_res = ProductionShadowBridge(fscope_store).build_file_scoped(
        fixture_dir,
        covered_targets,
        include_per_symbol_fanout=True,
        store_snapshots=False,
    )
    cold_build_ms = round((time.perf_counter() - t_build0) * 1000.0, 3)
    print(f"[{lang}] stage=3_parity_start build_ms={cold_build_ms} scans={build_res.production_scan_count}", file=sys.stderr, flush=True)

    conn = sqlite3.connect(str(fscope_db))
    try:
        snap_rows = conn.execute("SELECT COUNT(*) FROM shadow_query_snapshots").fetchone()[0]
    finally:
        conn.close()

    with fscope_store.open_pinned_read_session(canonical_workspace_id(fixture_dir)) as r:
        cov = r.get_coverage()
        cov_meta = dict(cov.metadata) if cov else {}

    comp = ReconstructionParityComparator(fscope_store)
    _AST_CACHE.clear()
    primary_parity = comp.compare(fixture_dir, q_primary, reject_vacuous_empty=True)
    _AST_CACHE.clear()
    unseen_parity = comp.compare(fixture_dir, q_unseen, reject_vacuous_empty=False)

    # Determine whether targets were explicitly pre-scanned during build
    queried_log = build_res.queried_targets_log
    prim_explicit = any(
        tuple(fs) == q_primary.files and tuple(syms) == q_primary.symbols for fs, syms in queried_log
    )
    unseen_explicit = any(
        tuple(fs) == q_unseen.files and tuple(syms) == q_unseen.symbols for fs, syms in queried_log
    )
    unseen_classification = (
        "PRECOMPUTED_TARGET_EVIDENCE_RELATIONAL_RECONSTRUCTION"
        if unseen_explicit
        else "GENERALIZED_UNQUERIED_TARGET_RECONSTRUCTION"
    )

    # Also test a truly unqueried symbol query on a QUERY_SCOPED build containing only `q_primary`
    qscope_db = db_dir / f"{lang}_qscoped.db"
    qscope_store = SemanticIndexStore(qscope_db)
    ProductionShadowBridge(qscope_store).build_full(fixture_dir, [q_primary], store_snapshots=False)
    truly_unqueried_qscoped = IndexedQueryReconstructionEngine(qscope_store, allow_cold_fallback=False).reconstruct(
        fixture_dir, q_unseen
    )

    # Break-even queries against cold analysis
    cold_ms = primary_parity.cold_ms
    rec_ms = primary_parity.reconstruction.total_ms
    u_cold_ms = unseen_parity.cold_ms
    u_rec_ms = unseen_parity.reconstruction.total_ms
    break_even_prim = (
        math.ceil(cold_build_ms / (cold_ms - rec_ms))
        if (cold_ms > rec_ms and primary_parity.is_genuine_reconstruction_pass)
        else None
    )
    break_even_unseen = (
        math.ceil(cold_build_ms / (u_cold_ms - u_rec_ms))
        if (u_cold_ms > u_rec_ms and unseen_parity.is_genuine_reconstruction_pass)
        else None
    )

    # 3. Incremental rebuild cost after 1 relevant source edit (when requested for representative repos)
    inc_metrics: dict[str, Any] = {"measured": False}
    if measure_incremental:
        from mcp_server.semantic_index.dependencies import compute_source_diff
        from mcp_server.semantic_index.invalidation import compute_reverse_invalidation_closure
        from mcp_server.semantic_index.fingerprint import capture_config_fingerprint, capture_source_snapshot
        from mcp_server.semantic_index.incremental import _capture_immutable_buffers
        from mcp_server.semantic_index.shadow import _ShadowFileDiscoverer

        print(f"[{lang}] stage=4_incremental_start", file=sys.stderr, flush=True)
        # Choose `unseen_target[0]` for multi-hundred-symbol headers (cpp/kotlin/ts) so single-file rebuild
        # measures cleanly in seconds while exact invalidation closure is measured on BOTH files cleanly.
        probe_file = unseen_target[0] if lang in ("cpp", "kotlin", "typescript") else primary_file
        probe_sym_cold_ms = u_cold_ms if probe_file == unseen_target[0] else cold_ms
        probe_sym_rec_ms = u_rec_ms if probe_file == unseen_target[0] else rec_ms
        orig_text = (fixture_dir / probe_file).read_text(encoding="utf-8", errors="ignore")
        edited_text = orig_text + "\n/* phase12b4a1_single_edit_probe */\n"

        # Compute reverse invalidation closure for 1-line edit to `primary_file`
        all_ws = _ShadowFileDiscoverer().discover_workspace_files(fixture_dir)
        _, base_hashes = _capture_immutable_buffers(fixture_dir, all_ws, {})
        edited_primary = (fixture_dir / primary_file).read_text(encoding="utf-8", errors="ignore") + "\n/* edit */\n"
        cur_snap = capture_source_snapshot(fixture_dir, overlay_buffers={primary_file: edited_primary})
        _, cur_hashes = _capture_immutable_buffers(
            fixture_dir, all_ws, {primary_file: edited_primary.encode("utf-8")}
        )
        cur_cfg = capture_config_fingerprint(fixture_dir)
        with fscope_store.open_pinned_read_session(canonical_workspace_id(fixture_dir)) as rr:
            diff_rep = compute_source_diff(
                base_file_hashes=base_hashes,
                current_file_hashes=cur_hashes,
                current_snapshot=cur_snap,
                base_config_fingerprint_hash=rr.generation.config_fingerprint,
                current_config=cur_cfg,
                base_config=cur_cfg,
            )
            closure = compute_reverse_invalidation_closure(
                diff=diff_rep,
                base_files=[f.rel_path for f in rr.get_files()],
                current_files=all_ws,
                base_symbols=rr.get_symbols(),
                base_dependencies=rr.get_dependencies(),
                base_edges=rr.get_edges(),
            )

        inc_store = SemanticIndexStore(db_dir / f"{lang}_inc.db")
        t_inc0 = time.perf_counter()
        inc_res = ProductionShadowBridge(inc_store).build_file_scoped(
            fixture_dir,
            [probe_file],
            include_per_symbol_fanout=True,
            store_snapshots=False,
            overlay_buffers={probe_file: edited_text},
        )
        inc_ms = round((time.perf_counter() - t_inc0) * 1000.0, 3)
        inc_metrics = {
            "measured": True,
            "probed_edit_file": probe_file,
            "single_file_dirty_rebuild_ms": inc_ms,
            "dirty_file_production_scans": inc_res.production_scan_count,
            "dirty_file_adapter_exec_ms": inc_res.adapter_execution_ms,
            "primary_edit_dirty_files_count": len(closure.dirty_files),
            "primary_edit_transitively_invalidated_count": len(closure.transitively_invalidated_files),
            "incremental_break_even_queries": (
                math.ceil(inc_ms / (probe_sym_cold_ms - probe_sym_rec_ms))
                if probe_sym_cold_ms > probe_sym_rec_ms
                else None
            ),
            "note": "Snapshot-free (`store_snapshots=False`) FILE_SCOPED rebuild re-scans every callable symbol in the dirty file (`build_incremental()` carry-forward relies on `shadow_query_snapshots`).",
        }

    return {
        "language": lang,
        "repository": repo_info["name"],
        "covered_files": covered_targets,
        "shadow_query_snapshots_rows": snap_rows,
        "workstream_b_independence": {
            "production_scan_count": build_res.production_scan_count,
            "pre_fanout_discovery_scans": build_res.pre_fanout_discovery_scans,
            "build_full_scans": build_res.queries_rebuilt,
            "discovered_candidates_by_file": cov_meta.get("discovered_candidates_count_by_file", {}),
            "analyzed_symbols_count_by_file": {
                k: len(v) for k, v in (cov_meta.get("analyzed_symbols_by_file") or {}).items()
            },
            "zero_external_ref_skipped_by_file": {
                k: len(v) for k, v in (cov_meta.get("zero_external_ref_symbols_by_file") or {}).items()
            },
            "primary_target": f"{primary_file}::{primary_sym}",
            "primary_explicitly_analyzed_during_build": prim_explicit,
            "unseen_target": f"{unseen_target[0]}::{unseen_target[1]}",
            "unseen_explicitly_analyzed_during_build": unseen_explicit,
            "unseen_classification": unseen_classification,
            "whole_only_nofan_completeness": nofan_cov.completeness_level if nofan_cov else None,
            "whole_only_nofan_rejects_unseen_status": unqueried_strict_res.status,
            "whole_only_nofan_rejects_unseen_reason": unqueried_strict_res.reason,
            "query_scoped_rejects_unseen_status": truly_unqueried_qscoped.status,
            "supports_unqueried_targets_flag": cov_meta.get("supports_unqueried_targets"),
        },
        "parity": {
            "primary_status": primary_parity.parity_status,
            "primary_pass": primary_parity.is_genuine_reconstruction_pass,
            "primary_summary": primary_parity.summary,
            "unseen_status": unseen_parity.parity_status,
            "unseen_pass": unseen_parity.is_genuine_reconstruction_pass,
            "unseen_summary": unseen_parity.summary,
        },
        "workstream_d_scalability": {
            "cold_build_ms": cold_build_ms,
            "adapter_execution_ms": build_res.adapter_execution_ms,
            "publish_ms": build_res.publish_ms,
            "nofan_whole_only_build_ms": nofan_build_ms,
            "nofan_scans": nofan_res.production_scan_count,
            "primary_cold_ms": cold_ms,
            "primary_reconstruct_ms": rec_ms,
            "primary_fingerprint_check_ms": primary_parity.reconstruction.fingerprint_check_ms,
            "primary_coverage_check_ms": primary_parity.reconstruction.coverage_check_ms,
            "primary_traversal_ms": primary_parity.reconstruction.graph_traversal_ms,
            "unseen_cold_ms": u_cold_ms,
            "unseen_reconstruct_ms": u_rec_ms,
            "break_even_queries_primary": break_even_prim,
            "break_even_queries_unseen": break_even_unseen,
            "db_footprint_bytes": build_res.db_footprint_bytes,
            "peak_rss_mb": _peak_rss_mb(),
            "incremental_single_edit": inc_metrics,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker-manifest", type=str, default=None)
    parser.add_argument("--worker-db-dir", type=str, default=None)
    parser.add_argument("--measure-incremental", action="store_true")
    args = parser.parse_args()

    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    if args.worker_manifest and args.worker_db_dir:
        out = _evaluate_worker(Path(args.worker_manifest), Path(args.worker_db_dir), args.measure_incremental)
        print(json.dumps(out))
        return

    manifests_dir = REPO_ROOT / "docs" / "architecture" / "phase12" / "manifests_real_repo"
    manifest_paths = sorted(manifests_dir.glob("manifest_*.json"))
    inc_langs = {"cpp", "kotlin", "typescript", "rust", "java", "csharp"}
    rows: list[dict[str, Any]] = []

    with TemporaryDirectory(prefix="pi_phase12b4a1_") as tmp_dir:
        tmp_root = Path(tmp_dir)
        for idx, mpath in enumerate(manifest_paths):
            m = json.loads(mpath.read_text(encoding="utf-8"))
            lang = m["language"]
            db_dir = tmp_root / f"repo_{idx:02d}"
            db_dir.mkdir(parents=True, exist_ok=True)
            cmd = [
                sys.executable,
                __file__,
                "--worker-manifest",
                str(mpath),
                "--worker-db-dir",
                str(db_dir),
            ]
            if lang in inc_langs:
                cmd.append("--measure-incremental")
            proc = subprocess.run(cmd, cwd=str(REPO_ROOT), stdout=subprocess.PIPE, text=True)
            if proc.returncode != 0:
                raise RuntimeError(f"Worker failed for {mpath.name}")
            row = json.loads(proc.stdout.strip().splitlines()[-1])
            rows.append(row)
            wb = row["workstream_b_independence"]
            wd = row["workstream_d_scalability"]
            print(
                f"[{row['language']:10s}] scans={wb['production_scan_count']:3d} "
                f"unseen_explicit={wb['unseen_explicitly_analyzed_during_build']} "
                f"nofan={wb['whole_only_nofan_completeness']}->{wb['whole_only_nofan_rejects_unseen_status']} "
                f"build={wd['cold_build_ms']:8.1f}ms rec={wd['primary_reconstruct_ms']:6.2f}ms "
                f"cold={wd['primary_cold_ms']:6.1f}ms breakeven_p={wd['break_even_queries_primary']} "
                f"rss={wd['peak_rss_mb']:5.1f}MB"
            )

    summary = {
        "phase": "12B.4a-1",
        "title": "Indexed Reconstruction Completeness, Unseen-Query Independence & Scalability Certification",
        "production_indexed_reads_enabled": False,
        "repositories_evaluated": len(rows),
        "all_zero_snapshots": all(r["shadow_query_snapshots_rows"] == 0 for r in rows),
        "unseen_queries_explicitly_precomputed": sum(
            1 for r in rows if r["workstream_b_independence"]["unseen_explicitly_analyzed_during_build"]
        ),
        "unseen_queries_truly_unqueried": sum(
            1 for r in rows if not r["workstream_b_independence"]["unseen_explicitly_analyzed_during_build"]
        ),
        "nofan_demoted_to_query_scoped": all(
            r["workstream_b_independence"]["whole_only_nofan_completeness"] == "QUERY_SCOPED"
            and r["workstream_b_independence"]["whole_only_nofan_rejects_unseen_status"] == "REJECTED_INCOMPLETE_COVERAGE"
            for r in rows
        ),
        "results": rows,
    }
    out_path = REPO_ROOT / "docs" / "architecture" / "phase12" / "phase12b4a1_certification_report.json"
    out_path.write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")


if __name__ == "__main__":
    main()

