"""Phase 12B.4a 11-Language Real-Repository Read-Only Reconstruction & Resource Qualification."""
from __future__ import annotations

import argparse
import asyncio
import json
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


def _pick_unseen_and_uncovered_targets(
    fixture_dir: Path,
    primary_file: str,
    primary_sym: str | None,
) -> tuple[tuple[str, str], str]:
    """Deterministically find a distinct unseen `(file, symbol)` with edges and an uncovered third file."""
    from mcp_server.semantic_index.shadow import ShadowQuerySpec, _ShadowFileDiscoverer, _execute_production_query, _norm_rel_path

    all_files = _ShadowFileDiscoverer().discover_workspace_files(fixture_dir)
    primary_ext = Path(primary_file).suffix.lower()
    same_lang = [
        f
        for f in all_files
        if f != _norm_rel_path(primary_file)
        and Path(f).suffix.lower() == primary_ext
        and "test" not in f.lower()
    ]
    unseen_pair: tuple[str, str] | None = None
    uncovered_file: str | None = None

    _SKIP_TOKENS = frozenset({"anonymous", "if", "for", "while", "switch", "return", "new", "var", "let", "const", "fn", "def", "class"})

    def _is_meaningful_sym(sym: str) -> bool:
        if not sym or len(sym) < 3 or sym in _SKIP_TOKENS:
            return False
        return any(ch.isalpha() for ch in sym)

    # 1. Try finding another meaningful symbol in another non-test file with >= 1 edge
    for cand in same_lang[:15]:
        _, rep, _ = _execute_production_query(fixture_dir, ShadowQuerySpec(files=(cand,), symbols=()))
        syms = [s for s in rep.impacted_code.get("symbols_analyzed", []) if s != primary_sym and _is_meaningful_sym(s)]
        if syms and rep.graph_edges:
            chosen_sym = syms[0]
            for s in syms:
                bare = s.split("::")[-1].split(".")[-1]
                t_uids = {f"symbol:{s}@{cand}", f"symbol:{bare}@{cand}"}
                if any(e.get("target") in t_uids or e.get("source") in t_uids for e in rep.graph_edges):
                    chosen_sym = bare
                    break
            unseen_pair = (cand, chosen_sym)
            break

    # Fallback: pick second meaningful symbol inside primary_file
    if unseen_pair is None:
        _, prep, _ = _execute_production_query(fixture_dir, ShadowQuerySpec(files=(primary_file,), symbols=()))
        for s in prep.impacted_code.get("symbols_analyzed", []):
            bare = s.split("::")[-1].split(".")[-1]
            if bare != primary_sym and _is_meaningful_sym(bare):
                unseen_pair = (primary_file, bare)
                break
    if unseen_pair is None:
        unseen_pair = (primary_file, primary_sym or "")

    for cand in all_files:
        norm = _norm_rel_path(cand)
        if norm != _norm_rel_path(primary_file) and norm != _norm_rel_path(unseen_pair[0]):
            uncovered_file = norm
            break
    if uncovered_file is None:
        uncovered_file = "nonexistent_uncovered_12b4a.txt"

    return unseen_pair, uncovered_file


def _evaluate_repo_worker(manifest_path: Path, db_dir: Path) -> dict[str, Any]:
    from mcp_server.impact.providers.code import _AST_CACHE
    from mcp_server.semantic_index import (
        ConfigFingerprint,
        IndexedQueryReconstructionEngine,
        ProductionShadowBridge,
        ReconstructionParityComparator,
        ReconstructionStatus,
        SemanticIndexStore,
        ShadowQuerySpec,
    )
    from mcp_server.semantic_index.shadow import _execute_production_query

    m = json.loads(manifest_path.read_text(encoding="utf-8"))
    lang = m["language"]
    repo_info = m["repository"]
    fixture_dir = REPO_ROOT / m["fixture_root"]
    scenario = m["scenarios"][0]
    primary_file = scenario["target_file"]
    primary_sym = scenario.get("target_symbol")

    q_primary = ShadowQuerySpec(
        files=(primary_file,),
        symbols=(primary_sym,) if primary_sym else (),
    )
    unseen_target, uncovered_file = _pick_unseen_and_uncovered_targets(fixture_dir, primary_file, primary_sym)
    q_unseen = ShadowQuerySpec(files=(unseen_target[0],), symbols=(unseen_target[1],) if unseen_target[1] else ())
    q_uncovered = ShadowQuerySpec(files=(uncovered_file,), symbols=())
    q_missing = ShadowQuerySpec(files=(primary_file,), symbols=("__nonexistent_symbol_12b4a__",))

    # 1. Build a QUERY_SCOPED generation (`store_snapshots=False`) to test scope boundary on unseen queries
    qscope_db = db_dir / f"{lang}_qscoped.db"
    qscope_store = SemanticIndexStore(qscope_db)
    ProductionShadowBridge(qscope_store).build_full(fixture_dir, [q_primary], store_snapshots=False)
    qscope_engine = IndexedQueryReconstructionEngine(qscope_store, allow_cold_fallback=False)
    unseen_against_qscoped = (
        qscope_engine.reconstruct(fixture_dir, q_unseen)
        if q_unseen.canonical_key() != q_primary.canonical_key()
        else qscope_engine.reconstruct(fixture_dir, q_uncovered)
    )

    # 2. Build a FILE_SCOPED relational generation (`store_snapshots=False` -> 0 rows in shadow_query_snapshots!)
    fscope_db = db_dir / f"{lang}_fscoped.db"
    fscope_store = SemanticIndexStore(fscope_db)
    covered_targets = sorted({primary_file, unseen_target[0]})
    bridge = ProductionShadowBridge(fscope_store)
    build_res = bridge.build_file_scoped(
        fixture_dir,
        covered_targets,
        include_per_symbol_fanout=True,
        store_snapshots=False,
    )

    # Assert mathematically that ZERO shadow_query_snapshots rows exist in fscope_db
    conn = sqlite3.connect(str(fscope_db))
    try:
        snap_rows = conn.execute("SELECT COUNT(*) FROM shadow_query_snapshots").fetchone()[0]
    finally:
        conn.close()
    if snap_rows != 0:
        raise RuntimeError(f"Expected 0 shadow_query_snapshots rows, observed {snap_rows}")

    comp = ReconstructionParityComparator(fscope_store)
    _AST_CACHE.clear()
    primary_parity = comp.compare(fixture_dir, q_primary, reject_vacuous_empty=True)
    _AST_CACHE.clear()
    unseen_parity = comp.compare(fixture_dir, q_unseen, reject_vacuous_empty=False)

    # 3. Verify fail-closed rejections and cold fallback cleanly
    ro_engine = IndexedQueryReconstructionEngine(fscope_store, allow_cold_fallback=False)
    rej_uncovered = ro_engine.reconstruct(fixture_dir, q_uncovered)
    rej_missing = ro_engine.reconstruct(fixture_dir, q_missing)
    stale_cfg = ConfigFingerprint(build_flags=("phase12b4a_stale_probe",))
    rej_stale_cfg = ro_engine.reconstruct(fixture_dir, q_primary, config=stale_cfg)

    fb_engine = IndexedQueryReconstructionEngine(fscope_store, allow_cold_fallback=True)
    fb_res = fb_engine.reconstruct(fixture_dir, q_uncovered)
    prim_fb_status = (
        fb_engine.reconstruct(fixture_dir, q_primary).status
        if primary_parity.parity_status != "PASS"
        else None
    )

    return {
        "language": lang,
        "repository": repo_info["name"],
        "pinned_commit": repo_info["commit"],
        "generation_id": build_res.generation_id,
        "shadow_query_snapshots_row_count": snap_rows,
        "covered_files": covered_targets,
        "query_scoped_rejects_unseen": {
            "status": unseen_against_qscoped.status,
            "reason": unseen_against_qscoped.reason,
        },
        "primary_query": {
            "target": f"{primary_file}::{primary_sym}",
            "parity_status": primary_parity.parity_status,
            "is_genuine_pass": primary_parity.is_genuine_reconstruction_pass,
            "reconstructed_from": primary_parity.reconstruction.reconstructed_from,
            "cold_ms": primary_parity.cold_ms,
            "reconstruct_ms": primary_parity.reconstruction.total_ms,
            "fingerprint_check_ms": primary_parity.reconstruction.fingerprint_check_ms,
            "coverage_check_ms": primary_parity.reconstruction.coverage_check_ms,
            "graph_traversal_ms": primary_parity.reconstruction.graph_traversal_ms,
            "unsupported_fields": list(primary_parity.unsupported_fields),
            "summary": primary_parity.summary,
            "missing_edges": len(primary_parity.missing_edges),
            "extra_edges": len(primary_parity.extra_edges),
            "edge_mismatches": len(primary_parity.edge_mismatches),
            "impacted_code_diffs": list(primary_parity.impacted_code_diffs),
            "metadata_diffs": list(primary_parity.metadata_diffs),
        },
        "unseen_query": {
            "target": f"{unseen_target[0]}::{unseen_target[1]}",
            "parity_status": unseen_parity.parity_status,
            "is_genuine_pass": unseen_parity.is_genuine_reconstruction_pass,
            "reconstructed_from": unseen_parity.reconstruction.reconstructed_from,
            "cold_ms": unseen_parity.cold_ms,
            "reconstruct_ms": unseen_parity.reconstruction.total_ms,
            "edges_reconstructed": len(unseen_parity.reconstruction.report.graph_edges) if unseen_parity.reconstruction.report else 0,
            "unsupported_fields": list(unseen_parity.unsupported_fields),
            "summary": unseen_parity.summary,
            "missing_edges": len(unseen_parity.missing_edges),
            "extra_edges": len(unseen_parity.extra_edges),
            "edge_mismatches": len(unseen_parity.edge_mismatches),
            "impacted_code_diffs": list(unseen_parity.impacted_code_diffs),
            "metadata_diffs": list(unseen_parity.metadata_diffs),
        },
        "rejections_and_fallback": {
            "uncovered_status": rej_uncovered.status,
            "uncovered_reason": rej_uncovered.reason,
            "missing_symbol_status": rej_missing.status,
            "missing_symbol_reason": rej_missing.reason,
            "stale_config_status": rej_stale_cfg.status,
            "cold_fallback_status": fb_res.status,
            "cold_fallback_executed": fb_res.fallback_executed,
            "cold_fallback_ms": fb_res.cold_fallback_ms,
            "primary_fallback_status_when_rejected": prim_fb_status,
        },
        "metrics": {
            "db_footprint_bytes": fscope_store.db_footprint_bytes(),
            "peak_rss_mb": _peak_rss_mb(),
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker-manifest", type=str, default=None)
    parser.add_argument("--worker-db-dir", type=str, default=None)
    args = parser.parse_args()

    if args.worker_manifest and args.worker_db_dir:
        out = _evaluate_repo_worker(Path(args.worker_manifest), Path(args.worker_db_dir))
        print(json.dumps(out))
        return

    manifests_dir = REPO_ROOT / "docs" / "architecture" / "phase12" / "manifests_real_repo"
    manifest_paths = sorted(manifests_dir.glob("manifest_*.json"))
    rows: list[dict[str, Any]] = []

    with TemporaryDirectory(prefix="pi_phase12b4a_") as tmp_dir:
        tmp_root = Path(tmp_dir)
        for idx, mpath in enumerate(manifest_paths):
            db_dir = tmp_root / f"repo_{idx:02d}"
            db_dir.mkdir(parents=True, exist_ok=True)
            proc = subprocess.run(
                [sys.executable, __file__, "--worker-manifest", str(mpath), "--worker-db-dir", str(db_dir)],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
            )
            if proc.returncode != 0:
                raise RuntimeError(f"Worker failed for {mpath.name}:\n{proc.stderr}")
            row = json.loads(proc.stdout.strip().splitlines()[-1])
            rows.append(row)
            p = row["primary_query"]
            u = row["unseen_query"]
            r = row["rejections_and_fallback"]
            print(
                f"[{row['language']:10s}] snaps=0 "
                f"prim={p['parity_status']}({p['reconstruct_ms']:5.2f}ms vs cold {p['cold_ms']:6.1f}ms) "
                f"unseen={u['parity_status']}({u['reconstruct_ms']:5.2f}ms,edges={u['edges_reconstructed']}) "
                f"rej=({r['uncovered_status']},{r['missing_symbol_status']},{r['stale_config_status']}) "
                f"fb={r['cold_fallback_status']} rss={row['metrics']['peak_rss_mb']:5.1f}MB"
            )

    summary = {
        "phase": "12B.4a",
        "title": "Read-Only Indexed-Query Reconstruction & 11-Language Differential Qualification",
        "production_indexed_reads_enabled": False,
        "repositories_evaluated": len(rows),
        "primary_reconstructed_passed": sum(1 for r in rows if r["primary_query"]["is_genuine_pass"]),
        "unseen_reconstructed_passed": sum(1 for r in rows if r["unseen_query"]["is_genuine_pass"]),
        "all_rejections_enforced": all(
            r["rejections_and_fallback"]["uncovered_status"] == "REJECTED_INCOMPLETE_COVERAGE"
            and r["rejections_and_fallback"]["missing_symbol_status"] == "REJECTED_INCOMPLETE_COVERAGE"
            and r["rejections_and_fallback"]["stale_config_status"] == "REJECTED_STALE_SNAPSHOT"
            and r["rejections_and_fallback"]["cold_fallback_status"] == "COLD_FALLBACK"
            and r["query_scoped_rejects_unseen"]["status"] == "REJECTED_INCOMPLETE_COVERAGE"
            for r in rows
        ),
        "results": rows,
    }
    out_path = REPO_ROOT / "docs" / "architecture" / "phase12" / "phase12b4a_reconstruction_report.json"
    out_path.write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")


if __name__ == "__main__":
    main()
