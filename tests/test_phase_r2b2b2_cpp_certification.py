"""Phase R2B.2B2 — C++ Selective-Query Integration, Corruption Matrix & Independent Accuracy Certification."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys

import pytest

from benchmarks.phase_r2b2a.run_phase_r2b2a_benchmark import compare_reports
from benchmarks.phase_r2b2b2.evaluate_cpp_accuracy import CORPUS_DIR, evaluate_accuracy_corpus, run_compiler_ground_truth_checks
from mcp_server.semantic_index import ReconstructionStatus
from mcp_server.semantic_index.errors import SchemaMismatchError
from mcp_server.semantic_index.whole_graph import (
    R2B_CPP_PROJECTION_VERSION,
    WHOLE_GRAPH_SCHEMA_VERSION,
    WHOLE_GRAPH_SCHEMA_VERSION_V2,
    WholeGraphIndexBuilder,
    WholeGraphIndexStore,
    WholeGraphQueryEngine,
    build_r2b_cpp_projections,
)
from tests.test_phase_r2b2b1_cpp_selective_integration import _assert_cpp_modes_parity, _make_cpp_ws

PI_LITE_ROOT = Path(__file__).resolve().parent.parent


def _clone_db(src: Path, dst_dir: Path, name: str) -> Path:
    p = dst_dir / f"{name}.db"
    with sqlite3.connect(f"file:{src}?mode=ro", uri=True) as sc, sqlite3.connect(str(p)) as dc:
        sc.backup(dc)
    return p


def test_r2b2b2_lifecycle_noop_v1_v2_upgrade_concurrent_and_gc(tmp_path: Path) -> None:
    ws = tmp_path / "ws_life"
    _make_cpp_ws(ws)
    db = tmp_path / "life.db"

    # Build v1 store first (enable_cpp_projections=False)
    st_v1 = WholeGraphIndexStore(db, enable_cpp_projections=False)
    bm1 = WholeGraphIndexBuilder(st_v1).build_full(ws, "cpp")
    qe_v1 = WholeGraphQueryEngine(st_v1)
    r_leg1 = qe_v1.query(ws, ["include/processor.hpp"], ["process"], query_mode="legacy")
    assert r_leg1.status == ReconstructionStatus.RECONSTRUCTED.value
    assert qe_v1.query(ws, ["include/processor.hpp"], ["process"], query_mode="selective_projected").status == ReconstructionStatus.REJECTED_CORRUPT_INDEX.value

    # Re-open with enable_cpp_projections=True and run no-op build_incremental:
    # must automatically backfill C++ v2 projection on active generation
    st_v2 = WholeGraphIndexStore(db, enable_cpp_projections=True)
    bm_noop = WholeGraphIndexBuilder(st_v2).build_incremental(ws, "cpp")
    assert bm_noop.generation_id == bm1.generation_id
    assert bm_noop.dirty_files_count == 0
    _assert_cpp_modes_parity(ws, st_v2, ["include/processor.hpp"], ["process"])

    # Injected faults in BUILDING / before_publish / in_proj_building never activate incomplete generation
    (ws / "src" / "new_unit.cpp").write_text('#include "processor.hpp"\nbool nu(pay::StripeGateway& g){return g.process(9);}\n', encoding="utf-8")
    for stage in ("in_building_txn", "in_proj_building", "before_publish"):
        with pytest.raises(RuntimeError, match="Injected fault"):
            WholeGraphIndexBuilder(st_v2).build_incremental(ws, "cpp", fault_inject_stage=stage)
        assert st_v2.get_active_generation_id(bm1.workspace_id) == bm1.generation_id

    # WAL-pinned reader stays isolated while concurrent incremental writer publishes gen2
    qe_v2 = WholeGraphQueryEngine(st_v2)
    with st_v2.open_pinned_read_session(bm1.workspace_id) as (pinned_conn, pinned_gen1):
        assert pinned_gen1 == bm1.generation_id
        bm2 = WholeGraphIndexBuilder(st_v2).build_incremental(ws, "cpp")
        assert bm2.generation_id != bm1.generation_id
        g_hash = str(pinned_conn.execute("SELECT source_snapshot_hash FROM generations WHERE generation_id=?", (pinned_gen1,)).fetchone()[0])
        f_cnt = int(pinned_conn.execute("SELECT COUNT(*) FROM file_records WHERE generation_id=?", (pinned_gen1,)).fetchone()[0])
        rej_s, rej_r, gseq1 = qe_v2._validate_r2b_cpp_projection(pinned_conn, pinned_gen1, g_hash, f_cnt)
        assert rej_s is None and rej_r is None and gseq1 is not None

    _assert_cpp_modes_parity(ws, st_v2, ["include/processor.hpp"], ["process"])

    # Retire & GC old generations (including faulted BUILDING ones) and verify zero orphan rows
    gc_stats = st_v2.gc_retired_generations(bm2.workspace_id, keep_retired=0)
    assert gc_stats["generations_deleted"] >= 1
    with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as c:
        gen_rows = c.execute("SELECT gen_seq, generation_id, status FROM wg_cpp_proj_generations").fetchall()
        assert len(gen_rows) == 1 and gen_rows[0][1] == bm2.generation_id and gen_rows[0][2] == "COMPLETE"
        active_seq = int(gen_rows[0][0])
        for tbl in ("wg_cpp_file_map", "wg_cpp_prefilter_tokens", "wg_cpp_classes", "wg_cpp_type_aliases", "wg_cpp_file_ctx"):
            orphans = int(c.execute(f"SELECT COUNT(*) FROM {tbl} WHERE gen_seq != ?", (active_seq,)).fetchone()[0])
            assert orphans == 0, f"Orphan rows remaining in {tbl}"

    # Strict schema enforcement on fresh v1 DB
    db_strict = tmp_path / "strict_v1.db"
    WholeGraphIndexBuilder(WholeGraphIndexStore(db_strict, enable_cpp_projections=False)).build_full(ws, "cpp")
    with pytest.raises(SchemaMismatchError):
        WholeGraphIndexStore(db_strict, enable_cpp_projections=True, strict_schema_version=True).initialize()


def test_r2b2b2_section5_full_corruption_and_stale_source_matrix(tmp_path: Path) -> None:
    ws = tmp_path / "ws_corrupt"
    _make_cpp_ws(ws)
    src_db = tmp_path / "base_v2.db"
    store = WholeGraphIndexStore(src_db, enable_cpp_projections=True)
    bm = WholeGraphIndexBuilder(store).build_full(ws, "cpp")

    # 1. Missing rows in each projection table
    for tbl, where_sql in [
        ("wg_cpp_file_map", "rowid = (SELECT MIN(rowid) FROM wg_cpp_file_map)" if False else "file_id = (SELECT MAX(file_id) FROM wg_cpp_file_map)"),
        ("wg_cpp_prefilter_tokens", "file_id = 0 AND token = (SELECT token FROM wg_cpp_prefilter_tokens WHERE file_id = 0 LIMIT 1)"),
        ("wg_cpp_classes", "class_key = (SELECT class_key FROM wg_cpp_classes LIMIT 1)"),
        ("wg_cpp_type_aliases", "seq_idx = (SELECT seq_idx FROM wg_cpp_type_aliases LIMIT 1)"),
        ("wg_cpp_file_ctx", "file_id = (SELECT MAX(file_id) FROM wg_cpp_file_ctx)"),
    ]:
        p = _clone_db(src_db, tmp_path, f"missing_{tbl}")
        with sqlite3.connect(str(p)) as c:
            c.execute("PRAGMA foreign_keys = OFF;")
            c.execute(f"DELETE FROM {tbl} WHERE {where_sql}")
            c.commit()
        r = WholeGraphQueryEngine(WholeGraphIndexStore(p)).query(ws, ["include/processor.hpp"], ["process"], query_mode="selective_projected")
        assert r.status == ReconstructionStatus.REJECTED_CORRUPT_INDEX.value, tbl

    # 2. Extra injected row in prefilter tokens
    p_extra = _clone_db(src_db, tmp_path, "extra_tok")
    with sqlite3.connect(str(p_extra)) as c:
        gseq = int(c.execute("SELECT gen_seq FROM wg_cpp_proj_generations LIMIT 1").fetchone()[0])
        c.execute("INSERT INTO wg_cpp_prefilter_tokens (gen_seq, token, file_id, h1, h2) VALUES (?, '__injected_tok__', 0, 1, 2)", (gseq,))
        c.commit()
    r_extra = WholeGraphQueryEngine(WholeGraphIndexStore(p_extra)).query(ws, ["include/processor.hpp"], ["process"], query_mode="selective_projected")
    assert r_extra.status == ReconstructionStatus.REJECTED_CORRUPT_INDEX.value
    assert "R2B_PROJECTION_ROW_COUNT_MISMATCH:wg_cpp_prefilter_tokens" in r_extra.reason

    # 3. Corrupted source path, corrupted namespace metadata, incorrect generation identity, incomplete status
    p_ns = _clone_db(src_db, tmp_path, "bad_ns")
    with sqlite3.connect(str(p_ns)) as c:
        row = c.execute("SELECT gen_seq, file_id, class_key FROM wg_cpp_classes LIMIT 1").fetchone()
        c.execute("UPDATE wg_cpp_classes SET namespace='evil_ns' WHERE gen_seq=? AND file_id=? AND class_key=?", row)
        c.commit()
    assert "R2B_PROJECTION_DIGEST_MISMATCH:wg_cpp_classes" in WholeGraphQueryEngine(WholeGraphIndexStore(p_ns)).query(
        ws, ["include/processor.hpp"], ["process"], query_mode="selective_projected"
    ).reason

    p_gid = _clone_db(src_db, tmp_path, "bad_snap")
    with sqlite3.connect(str(p_gid)) as c:
        c.execute("UPDATE wg_cpp_proj_generations SET source_snapshot_hash='deadbeef'")
        c.commit()
    r_gid = WholeGraphQueryEngine(WholeGraphIndexStore(p_gid)).query(ws, ["include/processor.hpp"], ["process"], query_mode="selective_projected")
    assert r_gid.status == ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value
    assert "R2B_CPP_PROJECTION_SNAPSHOT_MISMATCH" in r_gid.reason

    p_inc = _clone_db(src_db, tmp_path, "incomplete_proj")
    with sqlite3.connect(str(p_inc)) as c:
        c.execute("UPDATE wg_cpp_proj_generations SET status='BUILDING'")
        c.commit()
    assert "INCOMPLETE_R2B_CPP_PROJECTION:BUILDING" in WholeGraphQueryEngine(WholeGraphIndexStore(p_inc)).query(
        ws, ["include/processor.hpp"], ["process"], query_mode="selective_projected"
    ).reason

    # 4. Spoofed coverage count invariant mismatch (ctx_row_count != file_map_count)
    p_cov = _clone_db(src_db, tmp_path, "cov_inv")
    with sqlite3.connect(str(p_cov)) as c:
        c.execute("UPDATE wg_cpp_proj_generations SET ctx_row_count = ctx_row_count - 1")
        c.commit()
    r_cov = WholeGraphQueryEngine(WholeGraphIndexStore(p_cov)).query(ws, ["include/processor.hpp"], ["process"], query_mode="selective_projected")
    assert r_cov.status == ReconstructionStatus.REJECTED_CORRUPT_INDEX.value
    assert "R2B_CPP_PROJECTION_COVERAGE_INVARIANT_MISMATCH" in r_cov.reason

    # 5. Double corruption: corrupt projection + corrupt legacy fallback -> MUST fail closed
    p_both = _clone_db(src_db, tmp_path, "double_corrupt")
    with sqlite3.connect(str(p_both)) as c:
        c.execute("UPDATE wg_cpp_file_ctx SET ctx_json='{broken'")
        c.execute("UPDATE graph_file_metadata SET metadata_json='{broken' WHERE generation_id=?", (bm.generation_id,))
        c.commit()
    r_both = WholeGraphQueryEngine(WholeGraphIndexStore(p_both)).query(
        ws, ["include/processor.hpp"], ["process"], query_mode="selective_projected_with_fallback"
    )
    assert r_both.status == ReconstructionStatus.REJECTED_CORRUPT_INDEX.value

    # 6. Same-size + restored-timestamp source file edit on disk -> MUST reject as STALE even with fast_freshness=True
    chk_file = ws / "src" / "checkout.cpp"
    orig_bytes = chk_file.read_bytes()
    st_src = chk_file.stat()
    mut_bytes = orig_bytes.replace(b"run_direct", b"run_xirect")
    assert len(mut_bytes) == len(orig_bytes)
    chk_file.write_bytes(mut_bytes)
    os.utime(chk_file, ns=(st_src.st_atime_ns, st_src.st_mtime_ns))

    r_stale = WholeGraphQueryEngine(store).query(
        ws, ["include/processor.hpp"], ["process"], query_mode="selective_projected_with_fallback", fast_freshness=True
    )
    assert r_stale.status == ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value
    assert r_stale.reason == "SOURCE_FILES_CHANGED_SINCE_BUILD"


def test_r2b2b2_independent_cpp_corpus_compiler_parity_and_accuracy() -> None:
    # 1. Verify clang++ compiler reference cleanly compiles all TUs in both preprocessor modes
    comp = run_compiler_ground_truth_checks(CORPUS_DIR)
    if comp.get("available"):
        assert comp["default_syntax_zero_warnings"] is True, comp["default_stderr"]
        assert comp["experimental_macro_syntax_zero_warnings"] is True, comp["experimental_stderr"]
        assert comp["macro_and_ifdef_preprocessor_verified"] is True

    # 2. Evaluate Pi Lite C++ engine against source-grounded ground_truth_manifest.json
    report = evaluate_accuracy_corpus(CORPUS_DIR)
    assert report["legacy_vs_selective_all_cases_exact_parity"] is True

    # Separated groups must never be conflated
    groups = report["groups_separated"]
    assert "static_determinable" in groups and "conditional_macro_or_heuristic" in groups
    assert groups["static_determinable"]["tp"] >= 18
    assert groups["conditional_macro_or_heuristic"]["tp"] >= 5

    # Verify virtual dispatch, out-of-line headers, and negative non-call exclusions are exact
    cats = report["by_category"]
    assert cats["inheritance_and_virtual_calls"]["recall"] == 1.0
    assert cats["header_declarations_versus_definitions"]["recall"] == 1.0
    assert report["negative_cases_summary"]["violated_rules"] == 0, report["negative_cases_summary"]


@pytest.mark.parametrize(
    ("ws_rel", "target_file", "target_sym"),
    [
        ("external_eval/fmt_repo", "include/fmt/core.h", "vformat"),
        ("external_eval/fmt_repo", "include/fmt/core.h", "format_to_n"),
        ("tests/fixtures/phase11/cpp", "include/order_service.hpp", "processOrder"),
        ("tests/fixtures/phase11_transfer/cpp", "include/inventory_service.hpp", "reserveStock"),
        ("tests/fixtures/phase11_semantic_holdout/cpp", "include/billing_service.hpp", "processInvoice"),
        ("tests/fixtures/phase11_blind_generalization/cpp", "include/flight_navigation_service.hpp", "plotCourse"),
        ("tests/fixtures/phase_r2b2b2/cpp_accuracy_corpus", "include/telemetry_core.hpp", "write_record"),
    ],
)
def test_r2b2b2_broader_cpp_repos_and_guardrails(tmp_path: Path, ws_rel: str, target_file: str, target_sym: str) -> None:
    ws = PI_LITE_ROOT / ws_rel
    if not ws.is_dir():
        pytest.skip(f"Missing C++ evaluation directory: {ws}")
    db = tmp_path / "repo.db"
    store = WholeGraphIndexStore(db, enable_cpp_projections=True)
    WholeGraphIndexBuilder(store).build_full(ws, "cpp")
    _assert_cpp_modes_parity(ws, store, [target_file], [target_sym])

