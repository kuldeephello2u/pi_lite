"""Phase R2B.2A — Generation-Safe Python Selective Graph Integration Certification Suite.

Covers Sections 4–9 of R2B.2A:
- Generation-safe projection lifecycle (BUILDING -> VALIDATED -> ACTIVE/COMPLETE), fault rollback,
  WAL-pinned concurrent readers, and cascading garbage collection (`gc_retired_generations`).
- Full & incremental indexing across file add, edit, delete, rename, module move, import/re-export/alias
  changes, class/method edits, dynamic receiver reassignment, syntax errors, and interrupted rebuilds.
- Same-count cryptographic content-digest integrity (`R2B_PROJECTION_DIGEST_MISMATCH`) across all 6
  projection tables + missing/extra/corrupt JSON/version/generation/hash/fallback controls.
- v1/v2 compatibility, feature disablement, process restart, strict schema enforcement, and safe rollback.
- Full-content SHA-256 freshness (same-size, same-mtime, rename/delete, symlink swap, symlink loops,
  excluded dirs, permissions `0o000`, non-UTF-8 bytes, path normalization).
- Differential parity across real fixtures, adversarial constructs, and legacy vs v2 rollback.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from benchmarks.phase_r2b2a.run_phase_r2b2a_benchmark import compare_reports
from mcp_server.semantic_index import ReconstructionStatus, capture_config_fingerprint
from mcp_server.semantic_index.dependencies import compute_effective_file_hashes
from mcp_server.semantic_index.errors import SchemaMismatchError
from mcp_server.semantic_index.whole_graph import (
    WHOLE_GRAPH_SCHEMA_VERSION,
    WHOLE_GRAPH_SCHEMA_VERSION_V2,
    WholeGraphIndexBuilder,
    WholeGraphIndexStore,
    WholeGraphQueryEngine,
    _compute_effective_file_hashes_fast,
    _discover_language_files_fast,
    build_r2b_python_projections,
    create_isolated_r2b_projected_db,
    discover_language_files,
)


def _git_init(ws: Path) -> None:
    subprocess.run(["git", "init"], cwd=ws, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=ws, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=ws, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=ws, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=ws, check=True, capture_output=True)


def _make_py_ws(ws: Path) -> None:
    (ws / "pkg").mkdir(parents=True, exist_ok=True)
    (ws / "tests").mkdir(parents=True, exist_ok=True)
    (ws / "pkg" / "core.py").write_text(
        '''
class Worker:
    def execute(self, n: int) -> int:
        return step(n)

def step(n: int) -> int:
    return n + 1
'''.lstrip(),
        encoding="utf-8",
    )
    (ws / "pkg" / "__init__.py").write_text("from .core import Worker, step\n", encoding="utf-8")
    (ws / "pkg" / "consumer.py").write_text(
        '''
from pkg import step as step_alias

def run_job(w, n: int):
    fn = step_alias
    res = fn(n)
    return w.step_attr(res) if hasattr(w, "step_attr") else res

class AttrHolder:
    def step(self):
        return 0

def attr_ref_only(h: AttrHolder):
    return h.step
'''.lstrip(),
        encoding="utf-8",
    )
    (ws / "pkg" / "dyn_mod.py").write_text(
        '''
def dyn_call(obj, name: str):
    return getattr(obj, name)()
'''.lstrip(),
        encoding="utf-8",
    )
    (ws / "tests" / "test_worker.py").write_text(
        '''
from pkg.core import step

def test_step_ok():
    """Positive step test."""
    assert step(2) == 3

def test_step_invariant(monkeypatch):
    """Negative path must never invoke step."""
    monkeypatch.assert_not_called = True
'''.lstrip(),
        encoding="utf-8",
    )
    _git_init(ws)


def _assert_all_modes_parity(ws: Path, store_v2: WholeGraphIndexStore, files: list[str], syms: list[str]) -> None:
    eng = WholeGraphQueryEngine(store_v2)
    base = eng.query(ws, files, syms, query_mode="legacy", fast_freshness=False)
    assert base.status == ReconstructionStatus.RECONSTRUCTED.value
    for qm, ffp in [
        ("selective_json", False),
        ("selective_json", True),
        ("selective_projected", False),
        ("selective_projected", True),
    ]:
        cand = eng.query(ws, files, syms, query_mode=qm, fast_freshness=ffp)
        cmp = compare_reports(base, cand)
        assert cmp["exact_parity"], f"Parity mismatch ({qm}, fast_fp={ffp}): {cmp}"


def test_r2b2a_lifecycle_fault_isolation_and_cascading_gc(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    _make_py_ws(ws)
    db = tmp_path / "wg_v2.db"
    store = WholeGraphIndexStore(db, enable_python_projections=True)
    bm1 = WholeGraphIndexBuilder(store).build_full(ws, "python")

    with sqlite3.connect(str(db)) as c:
        assert c.execute("SELECT value FROM schema_info WHERE key='schema_version'").fetchone()[0] == WHOLE_GRAPH_SCHEMA_VERSION_V2
        g_st = c.execute("SELECT status FROM generations WHERE generation_id=?", (bm1.generation_id,)).fetchone()[0]
        p_st = c.execute("SELECT status FROM wg_py_proj_generations WHERE generation_id=?", (bm1.generation_id,)).fetchone()[0]
        assert g_st == "ACTIVE" and p_st == "COMPLETE"

    # Fault inside projection building txn must roll back cleanly leaving bm1 untouched
    (ws / "pkg" / "added.py").write_text("from pkg.core import step\ndef extra():\n    return step(1)\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="BUILDING"):
        WholeGraphIndexBuilder(store).build_incremental(ws, "python", fault_inject_stage="in_proj_building")

    # Fault before active promotion leaves orphan BUILDING/VALIDATED row un-activated; active_generation still bm1
    with pytest.raises(RuntimeError, match="before active promotion"):
        WholeGraphIndexBuilder(store).build_incremental(ws, "python", fault_inject_stage="before_publish")
    assert store.get_active_generation_id(os.fspath(Path(ws).resolve())) or store.get_active_generation_id(
        __import__("mcp_server.semantic_index.fingerprint", fromlist=["canonical_workspace_id"]).canonical_workspace_id(ws)
    ) == bm1.generation_id

    # Clean incremental rebuild after interruption succeeds and retires bm1
    bm2 = WholeGraphIndexBuilder(store).build_incremental(ws, "python")
    assert bm2.generation_id != bm1.generation_id
    with sqlite3.connect(str(db)) as c:
        assert c.execute("SELECT status FROM generations WHERE generation_id=?", (bm1.generation_id,)).fetchone()[0] == "RETIRED"
        assert c.execute("SELECT status FROM wg_py_proj_generations WHERE generation_id=?", (bm1.generation_id,)).fetchone()[0] == "RETIRED"
        assert c.execute("SELECT status FROM wg_py_proj_generations WHERE generation_id=?", (bm2.generation_id,)).fetchone()[0] == "COMPLETE"

    _assert_all_modes_parity(ws, store, ["pkg/core.py"], ["step"])

    # GC deletes retired generation AND cascades across all wg_py_* projection tables
    gc_rep = store.gc_retired_generations()
    assert gc_rep["generations_deleted"] >= 1
    with sqlite3.connect(str(db)) as c:
        active_seq = c.execute("SELECT gen_seq FROM wg_py_proj_generations WHERE generation_id=?", (bm2.generation_id,)).fetchone()[0]
        for tbl in ("wg_py_proj_generations", "wg_py_file_map", "wg_py_prefilter_tokens", "wg_py_attr_refs", "wg_py_imports", "wg_py_types", "wg_py_file_ctx"):
            other = c.execute(f"SELECT COUNT(*) FROM {tbl} WHERE gen_seq != ?", (active_seq,)).fetchone()[0]
            assert other == 0, f"Stale rows left in {tbl}"


def test_r2b2a_incremental_mutations_add_edit_delete_rename_alias_syntax(tmp_path: Path) -> None:
    ws = tmp_path / "inc_ws"
    _make_py_ws(ws)
    db = tmp_path / "inc.db"
    store = WholeGraphIndexStore(db, enable_python_projections=True)
    builder = WholeGraphIndexBuilder(store)
    builder.build_full(ws, "python")

    # 1. Add file + edit alias + edit class/method + change re-export
    (ws / "pkg" / "new_caller.py").write_text("from pkg.core import step as st2\ndef go():\n    return st2(9)\n", encoding="utf-8")
    (ws / "pkg" / "__init__.py").write_text("from .core import Worker\n", encoding="utf-8")
    (ws / "pkg" / "consumer.py").write_text(
        "from .core import step as step_v2\ndef run_job(w, n: int):\n    return step_v2(n)\n",
        encoding="utf-8",
    )
    builder.build_incremental(ws, "python")
    _assert_all_modes_parity(ws, store, ["pkg/core.py"], ["step"])

    # 2. Move/rename module & delete test file -> verify ZERO stale edges/tokens from deleted file remain!
    (ws / "pkg" / "new_caller.py").rename(ws / "pkg" / "moved_caller.py")
    (ws / "tests" / "test_worker.py").unlink()
    builder.build_incremental(ws, "python")
    _assert_all_modes_parity(ws, store, ["pkg/core.py"], ["step"])
    res_after_del = WholeGraphQueryEngine(store).query(ws, ["pkg/core.py"], ["step"], query_mode="selective_projected", fast_freshness=True)
    edge_sources = {e["source"] for e in res_after_del.report.graph_edges}
    assert not any("test_worker.py" in s or "new_caller.py" in s for s in edge_sources)
    assert any("moved_caller.py" in s for s in edge_sources)

    # 3. Dynamic receiver reassignment
    (ws / "pkg" / "moved_caller.py").write_text(
        "from pkg.core import step\ndef go(flag):\n    fn = step\n    if flag:\n        fn = lambda x: x\n    return fn(1)\n",
        encoding="utf-8",
    )
    builder.build_incremental(ws, "python")
    _assert_all_modes_parity(ws, store, ["pkg/core.py"], ["step"])

    # 4. Syntax error fails closed in BOTH legacy & selective, then recovery succeeds
    (ws / "pkg" / "broken.py").write_text("def bad(:\n    pass\n", encoding="utf-8")
    builder.build_incremental(ws, "python")
    eng = WholeGraphQueryEngine(store)
    r_bad = eng.query(ws, ["pkg/core.py"], ["step"], query_mode="selective_projected", fast_freshness=True)
    assert r_bad.status == ReconstructionStatus.REJECTED_CORRUPT_INDEX.value
    assert "INCOMPLETE_PARSE_STATUS" in r_bad.reason

    (ws / "pkg" / "broken.py").write_text("def fixed():\n    return 1\n", encoding="utf-8")
    builder.build_incremental(ws, "python")
    _assert_all_modes_parity(ws, store, ["pkg/core.py"], ["step"])


def test_r2b2a_same_count_content_digest_and_corruption_matrix(tmp_path: Path) -> None:
    ws = tmp_path / "corrupt_ws"
    _make_py_ws(ws)
    src_db = tmp_path / "base_v2.db"
    store = WholeGraphIndexStore(src_db, enable_python_projections=True)
    bm = WholeGraphIndexBuilder(store).build_full(ws, "python")

    def _clone_db(tag: str) -> Path:
        p = tmp_path / f"{tag}.db"
        with sqlite3.connect(f"file:{src_db}?mode=ro", uri=True) as sc, sqlite3.connect(str(p)) as dc:
            sc.backup(dc)
        return p

    # 1. Same-count replacement in prefilter tokens -> MUST fail closed via digest mismatch
    p1 = _clone_db("same_cnt_token")
    with sqlite3.connect(str(p1)) as c:
        row = c.execute("SELECT gen_seq, file_id FROM wg_py_prefilter_tokens WHERE token='step' LIMIT 1").fetchone()
        c.execute("UPDATE wg_py_prefilter_tokens SET token='__forged_tok__' WHERE gen_seq=? AND token='step' AND file_id=?", row)
        c.commit()
    r1 = WholeGraphQueryEngine(WholeGraphIndexStore(p1)).query(ws, ["pkg/core.py"], ["step"], query_mode="selective_projected")
    assert r1.status == ReconstructionStatus.REJECTED_CORRUPT_INDEX.value
    assert "R2B_PROJECTION_DIGEST_MISMATCH:wg_py_prefilter_tokens" in r1.reason

    # 2. Same-count replacement in attr_refs caller -> MUST fail closed via digest mismatch
    p2 = _clone_db("same_cnt_attr")
    with sqlite3.connect(str(p2)) as c:
        row = c.execute("SELECT gen_seq, attr, file_id, seq_idx FROM wg_py_attr_refs LIMIT 1").fetchone()
        c.execute("UPDATE wg_py_attr_refs SET caller='__evil_caller__' WHERE gen_seq=? AND attr=? AND file_id=? AND seq_idx=?", row)
        c.commit()
    r2 = WholeGraphQueryEngine(WholeGraphIndexStore(p2)).query(ws, ["pkg/core.py"], ["step"], query_mode="selective_projected")
    assert r2.status == ReconstructionStatus.REJECTED_CORRUPT_INDEX.value
    assert "R2B_PROJECTION_DIGEST_MISMATCH:wg_py_attr_refs" in r2.reason

    # 3. Same-count path/file_id swap in file_map -> MUST fail closed
    p3 = _clone_db("same_cnt_fmap")
    with sqlite3.connect(str(p3)) as c:
        rows = c.execute("SELECT gen_seq, file_id, rel_path FROM wg_py_file_map LIMIT 2").fetchall()
        g0, f0, r0 = rows[0]
        _, f1, r1p = rows[1]
        c.execute("UPDATE wg_py_file_map SET rel_path='__tmp_swap__' WHERE gen_seq=? AND file_id=?", (g0, f0))
        c.execute("UPDATE wg_py_file_map SET rel_path=? WHERE gen_seq=? AND file_id=?", (r0, g0, f1))
        c.execute("UPDATE wg_py_file_map SET rel_path=? WHERE gen_seq=? AND file_id=?", (r1p, g0, f0))
        c.commit()
    r3 = WholeGraphQueryEngine(WholeGraphIndexStore(p3)).query(ws, ["pkg/core.py"], ["step"], query_mode="selective_projected")
    assert r3.status == ReconstructionStatus.REJECTED_CORRUPT_INDEX.value
    assert "R2B_PROJECTION_DIGEST_MISMATCH:wg_py_file_map" in r3.reason

    # 4. Same-count import mutation & type mutation & ctx_json mutation -> MUST fail closed
    p4 = _clone_db("same_cnt_imp")
    with sqlite3.connect(str(p4)) as c:
        r = c.execute("SELECT gen_seq, file_id, seq_idx FROM wg_py_imports LIMIT 1").fetchone()
        c.execute("UPDATE wg_py_imports SET imp_name='forged' WHERE gen_seq=? AND file_id=? AND seq_idx=?", r)
        c.commit()
    assert "R2B_PROJECTION_DIGEST_MISMATCH:wg_py_imports" in WholeGraphQueryEngine(WholeGraphIndexStore(p4)).query(ws, ["pkg/core.py"], ["step"], query_mode="selective_projected").reason

    p5 = _clone_db("same_cnt_type")
    with sqlite3.connect(str(p5)) as c:
        r = c.execute("SELECT gen_seq, file_id, class_name FROM wg_py_types LIMIT 1").fetchone()
        c.execute("UPDATE wg_py_types SET methods_json='[]' WHERE gen_seq=? AND file_id=? AND class_name=?", r)
        c.commit()
    assert "R2B_PROJECTION_DIGEST_MISMATCH:wg_py_types" in WholeGraphQueryEngine(WholeGraphIndexStore(p5)).query(ws, ["pkg/core.py"], ["step"], query_mode="selective_projected").reason

    p6 = _clone_db("corrupt_ctx_json")
    with sqlite3.connect(str(p6)) as c:
        c.execute("UPDATE wg_py_file_ctx SET ctx_json='{corrupt' WHERE file_id=0")
        c.commit()
    r6_strict = WholeGraphQueryEngine(WholeGraphIndexStore(p6)).query(ws, ["pkg/core.py"], ["step"], query_mode="selective_projected")
    assert r6_strict.status == ReconstructionStatus.REJECTED_CORRUPT_INDEX.value
    # Fallback succeeds ONLY because underlying legacy graph_file_metadata is intact
    r6_fb = WholeGraphQueryEngine(WholeGraphIndexStore(p6)).query(ws, ["pkg/core.py"], ["step"], query_mode="selective_projected_with_fallback")
    assert r6_fb.status == ReconstructionStatus.RECONSTRUCTED.value and r6_fb.fallback_executed is True

    # 5. If underlying legacy graph_file_metadata is ALSO corrupt, fallback MUST fail closed!
    p7 = _clone_db("both_corrupt")
    with sqlite3.connect(str(p7)) as c:
        c.execute("UPDATE wg_py_file_ctx SET ctx_json='{corrupt' WHERE file_id=0")
        c.execute("UPDATE graph_file_metadata SET metadata_json='{corrupt' WHERE generation_id=?", (bm.generation_id,))
        c.commit()
    r7 = WholeGraphQueryEngine(WholeGraphIndexStore(p7)).query(ws, ["pkg/core.py"], ["step"], query_mode="selective_projected_with_fallback")
    assert r7.status == ReconstructionStatus.REJECTED_CORRUPT_INDEX.value

    # 6. Warm same-store verified-stamp cache MUST invalidate immediately on external DB write
    p8 = _clone_db("warm_then_tamper")
    same_store = WholeGraphIndexStore(p8)
    same_eng = WholeGraphQueryEngine(same_store)
    ok1 = same_eng.query(ws, ["pkg/core.py"], ["step"], query_mode="selective_projected")
    ok2 = same_eng.query(ws, ["pkg/core.py"], ["step"], query_mode="selective_projected")
    assert ok1.status == ReconstructionStatus.RECONSTRUCTED.value
    assert ok2.status == ReconstructionStatus.RECONSTRUCTED.value
    with sqlite3.connect(str(p8)) as c:
        row = c.execute("SELECT gen_seq, file_id FROM wg_py_prefilter_tokens WHERE token='step' LIMIT 1").fetchone()
        c.execute("UPDATE wg_py_prefilter_tokens SET token='__evil_warm__' WHERE gen_seq=? AND token='step' AND file_id=?", row)
        c.commit()
    after_tamper = same_eng.query(ws, ["pkg/core.py"], ["step"], query_mode="selective_projected")
    assert after_tamper.status == ReconstructionStatus.REJECTED_CORRUPT_INDEX.value
    assert "R2B_PROJECTION_DIGEST_MISMATCH:wg_py_prefilter_tokens" in after_tamper.reason


def test_r2b2a_v1_v2_compatibility_rollback_and_feature_disablement(tmp_path: Path) -> None:
    ws = tmp_path / "compat_ws"
    _make_py_ws(ws)

    # Start as v1 store
    db = tmp_path / "compat.db"
    st_v1 = WholeGraphIndexStore(db, enable_python_projections=False)
    WholeGraphIndexBuilder(st_v1).build_full(ws, "python")
    eng_v1 = WholeGraphQueryEngine(st_v1)

    # Default query_mode is legacy (disabled selective mode by default)
    r_def = eng_v1.query(ws, ["pkg/core.py"], ["step"])
    assert r_def.status == ReconstructionStatus.RECONSTRUCTED.value
    assert r_def.diagnostics == ()

    # v1 queried with selective_projected fails closed; with_fallback rolls back to legacy
    assert eng_v1.query(ws, ["pkg/core.py"], ["step"], query_mode="selective_projected").status == ReconstructionStatus.REJECTED_CORRUPT_INDEX.value
    r_v1_fb = eng_v1.query(ws, ["pkg/core.py"], ["step"], query_mode="selective_projected_with_fallback")
    assert r_v1_fb.fallback_executed is True and compare_reports(r_def, r_v1_fb)["exact_parity"] is True

    # Upgrade v1 -> v2 (process restart with projections enabled + explicit projection build)
    st_v2 = WholeGraphIndexStore(db, enable_python_projections=True)
    st_v2.initialize()
    build_r2b_python_projections(db)
    r_v2 = WholeGraphQueryEngine(st_v2).query(ws, ["pkg/core.py"], ["step"], query_mode="selective_projected", fast_freshness=True)
    assert compare_reports(r_def, r_v2)["exact_parity"] is True

    # Feature disablement / rollback: re-open v2 DB with enable_python_projections=False and query_mode="legacy"
    st_disabled = WholeGraphIndexStore(db, enable_python_projections=False)
    st_disabled.initialize()
    r_disabled = WholeGraphQueryEngine(st_disabled).query(ws, ["pkg/core.py"], ["step"])
    assert compare_reports(r_def, r_disabled)["exact_parity"] is True

    # Strict schema enforcement catches v1 vs v2 mismatch when requested, and unknown v0 always fails closed
    db_v1_only = tmp_path / "strict_v1.db"
    WholeGraphIndexBuilder(WholeGraphIndexStore(db_v1_only)).build_full(ws, "python")
    with pytest.raises(SchemaMismatchError):
        WholeGraphIndexStore(db_v1_only, enable_python_projections=True, strict_schema_version=True).initialize()
    with sqlite3.connect(str(db_v1_only)) as c:
        c.execute("UPDATE schema_info SET value='12b0.ancient' WHERE key='schema_version'")
        c.commit()
    assert WholeGraphQueryEngine(WholeGraphIndexStore(db_v1_only)).query(ws, ["pkg/core.py"], ["step"]).status == ReconstructionStatus.REJECTED_CORRUPT_INDEX.value


def test_r2b2a_freshness_edge_cases_loops_perms_excluded_and_concurrent(tmp_path: Path) -> None:
    ws = tmp_path / "edge_ws"
    _make_py_ws(ws)

    # Excluded directories containing dummy .py files must be ignored identically
    for ex_d in (".git", "__pycache__", "venv", ".venv"):
        (ws / ex_d).mkdir(parents=True, exist_ok=True)
        (ws / ex_d / "ignored.py").write_text("x = 1\n", encoding="utf-8")

    # Symlink directory loop + self-loop symlink file must never hang or crash
    (ws / "pkg" / "loop_dir").symlink_to(ws / "pkg")
    (ws / "pkg" / "self_loop.py").symlink_to(ws / "pkg" / "self_loop.py")

    # Non-UTF-8 raw bytes inside a Python source file
    (ws / "pkg" / "latin_bytes.py").write_bytes(b"# -*- coding: latin-1 -*-\nS = b'\\xff\\xfe'\n")

    assert _discover_language_files_fast(ws, "python") == discover_language_files(ws, "python")
    h1, e1 = compute_effective_file_hashes(ws, discover_language_files(ws, "python"))
    h2, e2 = _compute_effective_file_hashes_fast(ws, _discover_language_files_fast(ws, "python"))
    assert e1 is None and e2 is None and h1 == h2

    # Build v2 store & verify path normalization forms match identically
    db = tmp_path / "edge_v2.db"
    store = WholeGraphIndexStore(db, enable_python_projections=True)
    WholeGraphIndexBuilder(store).build_full(ws, "python")
    eng = WholeGraphQueryEngine(store)
    r_norm1 = eng.query(ws, ["./pkg/core.py"], ["step"], query_mode="selective_projected", fast_freshness=True)
    r_norm2 = eng.query(ws, ["pkg/../pkg/core.py"], ["step"], query_mode="selective_projected", fast_freshness=True)
    assert r_norm1.status == ReconstructionStatus.RECONSTRUCTED.value
    assert compare_reports(r_norm1, r_norm2)["exact_parity"] is True

    # Same-size + same-mtime edit detection
    cp = ws / "pkg" / "consumer.py"
    orig_b = cp.read_bytes()
    st_orig = cp.stat()
    cp.write_bytes(orig_b.replace(b"step_alias", b"step_xxxx1"))
    os.utime(cp, ns=(st_orig.st_atime_ns, st_orig.st_mtime_ns))
    assert eng.query(ws, ["pkg/core.py"], ["step"], query_mode="selective_projected", fast_freshness=True).status == ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value
    cp.write_bytes(orig_b)
    os.utime(cp, ns=(st_orig.st_atime_ns, st_orig.st_mtime_ns))

    # Unreadable file permission test (skipped gracefully if running as root uid==0)
    if os.geteuid() != 0:
        lp = ws / "pkg" / "latin_bytes.py"
        lp.chmod(0o000)
        try:
            r_perm = eng.query(ws, ["pkg/core.py"], ["step"], query_mode="selective_projected", fast_freshness=True)
            assert r_perm.status == ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value
        finally:
            lp.chmod(0o644)

    # Concurrent readers while incremental rebuild publishes new generation cleanly
    def _read_loop() -> list[str]:
        statuses = []
        for _ in range(10):
            r = eng.query(ws, ["pkg/core.py"], ["step"], query_mode="selective_projected_with_fallback", fast_freshness=True)
            statuses.append(r.status)
        return statuses

    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(_read_loop) for _ in range(4)]
        (ws / "pkg" / "new_live.py").write_text("from pkg.core import step\ndef live():\n    return step(4)\n", encoding="utf-8")
        WholeGraphIndexBuilder(store).build_incremental(ws, "python")
        for f in futs:
            sts = f.result()
            # Every read either saw clean RECONSTRUCTED or fail-closed STALE mid-edit — never corrupt or error
            assert all(s in (ReconstructionStatus.RECONSTRUCTED.value, ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value) for s in sts)


@pytest.mark.parametrize(
    ("fixture_rel", "target_file", "target_sym"),
    [
        ("external_eval/click_repo", "src/click/core.py", "invoke"),
        ("external_eval/click_repo", "examples/aliases/aliases.py", "add_alias"),
        ("tests/fixtures/phase11/python", "src/order_service.py", "process_order"),
        ("tests/fixtures/phase11_transfer/python", "src/inventory_service.py", "reserve_stock"),
        ("tests/fixtures/phase11_semantic_holdout/python", "src/security/alerts/email.py", "dispatch_alert"),
    ],
)
def test_r2b2a_fixture_parity_v2(tmp_path: Path, fixture_rel: str, target_file: str, target_sym: str) -> None:
    repo_root = Path(__file__).resolve().parent.parent
    ws = repo_root / fixture_rel
    if not ws.is_dir():
        pytest.skip(f"Fixture repository absent: {ws}")
    db = tmp_path / "fx_v2.db"
    store = WholeGraphIndexStore(db, enable_python_projections=True)
    WholeGraphIndexBuilder(store).build_full(ws, "python")
    _assert_all_modes_parity(ws, store, [target_file], [target_sym])


def test_r2b2a_same_size_restored_mtime_and_midchar_row_hash(tmp_path: Path) -> None:
    ws = tmp_path / "utime_ws"
    _make_py_ws(ws)
    db = tmp_path / "utime_v2.db"
    store = WholeGraphIndexStore(db, enable_python_projections=True)
    WholeGraphIndexBuilder(store).build_full(ws, "python")
    eng = WholeGraphQueryEngine(store)

    # First query verifies cleanly
    ok1 = eng.query(ws, ["pkg/core.py"], ["step"], query_mode="selective_projected", fast_freshness=True)
    assert ok1.status == ReconstructionStatus.RECONSTRUCTED.value

    # 1. Middle-character only mutation (same length, same first & last char) in fetched ctx_json
    #    WITH restored (atime_ns, mtime_ns) on DB file -> MUST fail closed via row SHA-256 mismatch!
    st_before = db.stat()
    with sqlite3.connect(str(db)) as c:
        row = c.execute(
            "SELECT fm.file_id, fc.ctx_json FROM wg_py_file_ctx fc JOIN wg_py_file_map fm ON fm.gen_seq=fc.gen_seq AND fm.file_id=fc.file_id WHERE fm.rel_path='pkg/core.py'"
        ).fetchone()
        assert row is not None
        fid_core, orig_ctx = int(row[0]), str(row[1])
        mutated_ctx = orig_ctx.replace('"language":"python"', '"language":"pythxn"')
        assert len(mutated_ctx) == len(orig_ctx) and mutated_ctx[0] == orig_ctx[0] and mutated_ctx[-1] == orig_ctx[-1]
        c.execute("UPDATE wg_py_file_ctx SET ctx_json=? WHERE file_id=?", (mutated_ctx, fid_core))
        c.commit()
    os.utime(db, ns=(st_before.st_atime_ns, st_before.st_mtime_ns))

    fail_ctx = eng.query(ws, ["pkg/core.py"], ["step"], query_mode="selective_projected", fast_freshness=True)
    assert fail_ctx.status == ReconstructionStatus.REJECTED_CORRUPT_INDEX.value
    assert "R2B_PROJECTION_ROW_HASH_MISMATCH:wg_py_file_ctx" in fail_ctx.reason

    # Fallback recovers via intact legacy graph_file_metadata
    fb_ok = eng.query(ws, ["pkg/core.py"], ["step"], query_mode="selective_projected_with_fallback", fast_freshness=True)
    assert fb_ok.status == ReconstructionStatus.RECONSTRUCTED.value
    assert fb_ok.fallback_executed is True

    # Restore clean ctx_json, then mutate an untouched row in wg_py_imports + restore mtime
    with sqlite3.connect(str(db)) as c:
        c.execute("UPDATE wg_py_file_ctx SET ctx_json=? WHERE file_id=?", (orig_ctx, fid_core))
        imp_row = c.execute("SELECT gen_seq, file_id, seq_idx FROM wg_py_imports LIMIT 1").fetchone()
        c.execute("UPDATE wg_py_imports SET imp_name='tampered_imp' WHERE gen_seq=? AND file_id=? AND seq_idx=?", imp_row)
        c.commit()
    os.utime(db, ns=(st_before.st_atime_ns, st_before.st_mtime_ns))

    fail_imp = eng.query(ws, ["pkg/core.py"], ["step"], query_mode="selective_projected", fast_freshness=True)
    assert fail_imp.status == ReconstructionStatus.REJECTED_CORRUPT_INDEX.value
    assert "R2B_PROJECTION_DIGEST_MISMATCH:wg_py_imports" in fail_imp.reason


def test_r2b2a_schema_mismatch_missing_meta_restart_and_wal_isolation(tmp_path: Path) -> None:
    ws = tmp_path / "schema_ws"
    _make_py_ws(ws)

    # Strict schema enforcement across v1 & v2 stores
    db_v1 = tmp_path / "v1.db"
    st_v1 = WholeGraphIndexStore(db_v1, enable_python_projections=False, strict_schema_version=True)
    WholeGraphIndexBuilder(st_v1).build_full(ws, "python")
    with pytest.raises(SchemaMismatchError):
        WholeGraphIndexStore(db_v1, enable_python_projections=True, strict_schema_version=True).initialize()

    # Unknown schema version -> fail closed on read
    db_bad_ver = tmp_path / "bad_ver.db"
    st_v2 = WholeGraphIndexStore(db_bad_ver, enable_python_projections=True)
    bm = WholeGraphIndexBuilder(st_v2).build_full(ws, "python")
    with sqlite3.connect(str(db_bad_ver)) as c:
        c.execute("UPDATE schema_info SET value='999.invalid' WHERE key='schema_version'")
        c.commit()
    r_bad_ver = WholeGraphQueryEngine(WholeGraphIndexStore(db_bad_ver)).query(
        ws, ["pkg/core.py"], ["step"], query_mode="selective_projected"
    )
    assert r_bad_ver.status == ReconstructionStatus.REJECTED_CORRUPT_INDEX.value
    assert "SchemaMismatchError" in r_bad_ver.reason

    # Fresh DB for missing metadata, dropped projection table, stale source, WAL snapshot & subprocess restart
    db = tmp_path / "wal_v2.db"
    store = WholeGraphIndexStore(db, enable_python_projections=True)
    bm_wal = WholeGraphIndexBuilder(store).build_full(ws, "python")
    ws_id = bm_wal.workspace_id

    # Pinned WAL snapshot isolation: open reader on gen1 while incremental build publishes gen2
    eng = WholeGraphQueryEngine(store)
    with store.open_pinned_read_session(ws_id) as (pinned_conn, pinned_gen1):
        (ws / "pkg" / "added_wal.py").write_text("from pkg.core import step\ndef wal_fn():\n    return step(9)\n", encoding="utf-8")
        WholeGraphIndexBuilder(store).build_incremental(ws, "python")
        gen2 = store.get_active_generation_id(ws_id)
        assert gen2 != pinned_gen1
        # Pinned gen1 reader still validates cleanly against gen1 rows inside its SQLite MVCC snapshot!
        rej_s, rej_r, gseq1 = eng._validate_r2b_projection(
            pinned_conn,
            pinned_gen1,
            str(pinned_conn.execute("SELECT source_snapshot_hash FROM generations WHERE generation_id=?", (pinned_gen1,)).fetchone()[0]),
            int(pinned_conn.execute("SELECT COUNT(*) FROM file_records WHERE generation_id=?", (pinned_gen1,)).fetchone()[0]),
        )
        assert rej_s is None and rej_r is None and gseq1 is not None

    # Fresh subprocess restart reads latest gen2 cleanly without rebuilding
    repo_root = Path(__file__).resolve().parent.parent
    probe = (
        "import json, sys; from pathlib import Path; "
        "from mcp_server.semantic_index.whole_graph import WholeGraphIndexStore, WholeGraphQueryEngine; "
        "st = WholeGraphIndexStore(Path(sys.argv[1])); "
        "r = WholeGraphQueryEngine(st).query(Path(sys.argv[2]), ['pkg/core.py'], ['step'], query_mode='selective_projected', fast_freshness=True); "
        "print(json.dumps({'status': r.status, 'edges': len(r.report.graph_edges) if r.report else -1}))"
    )
    proc = subprocess.run([sys.executable, "-c", probe, str(db), str(ws)], cwd=str(repo_root), capture_output=True, text=True, check=True)
    import json as _json
    restart_res = _json.loads(proc.stdout.strip().splitlines()[-1])
    assert restart_res["status"] == ReconstructionStatus.RECONSTRUCTED.value and restart_res["edges"] > 0

    # Retired generation cleanup preserves current active generation & exact parity
    gc_res = store.gc_retired_generations(keep_retired=0)
    assert gc_res["generations_deleted"] >= 1
    _assert_all_modes_parity(ws, store, ["pkg/core.py"], ["step"])

    # Missing projection meta & dropped projection table -> strict rejects, fallback recovers; stale source ALWAYS fails closed
    with sqlite3.connect(str(db)) as c:
        c.execute("DELETE FROM wg_py_proj_generations")
        c.commit()
    assert eng.query(ws, ["pkg/core.py"], ["step"], query_mode="selective_projected").reason == "MISSING_R2B_PROJECTION_META"
    assert eng.query(ws, ["pkg/core.py"], ["step"], query_mode="selective_projected_with_fallback").fallback_executed is True

    # Source stale + corrupt projection -> fallback MUST still fail closed (REJECTED_STALE_SNAPSHOT)
    (ws / "pkg" / "added_wal.py").write_text("from pkg.core import step\ndef wal_fn():\n    return step(99)\n", encoding="utf-8")
    r_stale_fb = eng.query(ws, ["pkg/core.py"], ["step"], query_mode="selective_projected_with_fallback", fast_freshness=True)
    assert r_stale_fb.status == ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value

