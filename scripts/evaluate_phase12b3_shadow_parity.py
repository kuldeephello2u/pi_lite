"""Evaluate Phase 12B.3 11-language real-repository shadow indexing & differential parity."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from mcp_server.semantic_index import (  # noqa: E402
    ProductionShadowBridge,
    SemanticIndexStore,
    ShadowParityComparator,
    ShadowQuerySpec,
    canonical_workspace_id,
)


def _git_head(repo_dir: Path) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo_dir), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def evaluate_all_pinned_repositories() -> dict[str, Any]:
    manifests_dir = REPO_ROOT / "docs" / "architecture" / "phase12" / "manifests_real_repo"
    manifest_paths = sorted(manifests_dir.glob("manifest_*.json"))
    if len(manifest_paths) != 11:
        raise RuntimeError(f"Expected 11 pinned manifests in {manifests_dir}, found {len(manifest_paths)}")

    results: list[dict[str, Any]] = []
    all_passed = True

    with TemporaryDirectory(prefix="pi_phase12b3_eval_") as tmp_dir:
        tmp_root = Path(tmp_dir)
        for idx, mpath in enumerate(manifest_paths):
            m = json.loads(mpath.read_text(encoding="utf-8"))
            lang = m["language"]
            repo_info = m["repository"]
            fixture_dir = REPO_ROOT / m["fixture_root"]
            if not fixture_dir.is_dir():
                raise RuntimeError(f"Missing real-repo checkout: {fixture_dir}")

            actual_head = _git_head(fixture_dir)
            if actual_head != repo_info["commit"]:
                raise RuntimeError(
                    f"Pinned commit mismatch for {repo_info['name']}: expected {repo_info['commit']}, actual {actual_head}"
                )

            scenario = m["scenarios"][0]
            q = ShadowQuerySpec(
                files=(scenario["target_file"],),
                symbols=(scenario["target_symbol"],) if scenario.get("target_symbol") else (),
            )

            db_path = tmp_root / f"{idx:02d}_{lang}_shadow.db"
            store = SemanticIndexStore(db_path)
            bridge = ProductionShadowBridge(store)
            comparator = ShadowParityComparator(store)

            build_res = bridge.build_full(fixture_dir, [q])

            t_inc0 = time.perf_counter()
            inc_res = bridge.build_incremental(fixture_dir, [q])
            inc_ms = round((time.perf_counter() - t_inc0) * 1000.0, 3)

            parity = comparator.compare_query(fixture_dir, q)
            if not parity.is_parity_pass:
                all_passed = False

            with store.open_pinned_read_session(
                workspace_id=canonical_workspace_id(fixture_dir),
                pinned_generation_id=build_res.generation_id,
            ) as reader:
                snap = reader.get_shadow_query(q.canonical_key())
                file_count = len(reader.get_files())
                sym_count = len(reader.get_symbols())
                edge_count = len(reader.get_edges())

            entry = {
                "language": lang,
                "repository": repo_info["name"],
                "pinned_commit": actual_head,
                "manifest": mpath.name,
                "fixture_root": m["fixture_root"],
                "target_file": scenario["target_file"],
                "target_symbol": scenario.get("target_symbol"),
                "generation_id": build_res.generation_id,
                "source_snapshot_hash": build_res.source_snapshot_hash,
                "config_fingerprint": build_res.config_fingerprint,
                "incremental_noop_mode": inc_res.mode,
                "counts": {
                    "files_indexed": file_count,
                    "symbols_indexed": sym_count,
                    "edges_indexed": edge_count,
                    "direct_callers": len(snap.impacted_code.get("direct_callers", [])) if snap else 0,
                    "tests_affected": len(snap.impacted_code.get("tests_affected", [])) if snap else 0,
                    "heuristic_candidates": len(snap.impacted_code.get("heuristic_candidates", [])) if snap else 0,
                    "unresolved_callsites": len(snap.unresolved_callsites) if snap else 0,
                },
                "parity": {
                    "is_parity_pass": parity.is_parity_pass,
                    "summary": parity.summary,
                    "missing_files": len(parity.missing_files),
                    "extra_files": len(parity.extra_files),
                    "file_mismatches": len(parity.file_mismatches),
                    "missing_symbols": len(parity.missing_symbols),
                    "extra_symbols": len(parity.extra_symbols),
                    "symbol_mismatches": len(parity.symbol_mismatches),
                    "missing_edges": len(parity.missing_edges),
                    "extra_edges": len(parity.extra_edges),
                    "edge_mismatches": len(parity.edge_mismatches),
                    "impacted_code_diffs": len(parity.impacted_code_diffs),
                    "unresolved_callsite_diffs": len(parity.unresolved_callsite_diffs),
                    "warning_diffs": len(parity.warning_diffs),
                    "report_metadata_diffs": len(parity.report_metadata_diffs),
                },
                "metrics": {
                    "cold_analysis_ms": parity.cold_ms,
                    "shadow_build_ms": build_res.total_ms,
                    "incremental_update_ms": inc_ms,
                    "indexed_read_ms": parity.indexed_read_ms,
                    "parity_compare_ms": parity.parity_compare_ms,
                    "db_footprint_bytes": build_res.db_footprint_bytes,
                    "peak_rss_mb": build_res.peak_rss_mb,
                },
            }
            results.append(entry)
            print(
                f"[{lang:10s}] {repo_info['name']:22s} pass={parity.is_parity_pass} "
                f"cold={parity.cold_ms:7.1f}ms read={parity.indexed_read_ms:5.2f}ms "
                f"build={build_res.total_ms:7.1f}ms db={build_res.db_footprint_bytes}B "
                f"edges={edge_count}"
            )

    summary_report = {
        "phase": "12B.3",
        "title": "Production-Adapter Shadow Indexing & 11-Repository Differential Parity Qualification",
        "repositories_evaluated": len(results),
        "repositories_passed": sum(1 for r in results if r["parity"]["is_parity_pass"]),
        "all_parity_passed": all_passed,
        "production_indexed_reads_enabled": False,
        "results": results,
    }
    out_path = REPO_ROOT / "docs" / "architecture" / "phase12" / "phase12b3_shadow_parity_report.json"
    out_path.write_text(json.dumps(summary_report, indent=2, sort_keys=True), encoding="utf-8")
    return summary_report


if __name__ == "__main__":
    rep = evaluate_all_pinned_repositories()
    if not rep["all_parity_passed"]:
        sys.exit(1)
