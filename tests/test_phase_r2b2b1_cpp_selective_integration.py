"""Phase R2B.2B1 — Generation-Safe C++ Selective Query PoC Certification Suite."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from benchmarks.phase_r2b2a.run_phase_r2b2a_benchmark import compare_reports
from mcp_server.semantic_index import ReconstructionStatus
from mcp_server.semantic_index.errors import SchemaMismatchError
from mcp_server.semantic_index.whole_graph import (
    WHOLE_GRAPH_SCHEMA_VERSION,
    WHOLE_GRAPH_SCHEMA_VERSION_V2,
    WholeGraphIndexBuilder,
    WholeGraphIndexStore,
    WholeGraphQueryEngine,
    build_r2b_cpp_projections,
)

PI_LITE_ROOT = Path(__file__).resolve().parent.parent


def _make_cpp_ws(ws: Path) -> None:
    (ws / "include").mkdir(parents=True, exist_ok=True)
    (ws / "src").mkdir(parents=True, exist_ok=True)
    (ws / "tests").mkdir(parents=True, exist_ok=True)
    (ws / "include" / "processor.hpp").write_text(
        """#pragma once
#include <string>
namespace pay {
class IPaymentGateway {
public:
    virtual ~IPaymentGateway() = default;
    virtual bool process(int amount) = 0;
};
class StripeGateway : public IPaymentGateway {
public:
    bool process(int amount) override;
    bool process(int amount, const std::string& currency = "USD");
};
}
""",
        encoding="utf-8",
    )
    (ws / "include" / "api.hpp").write_text(
        """#pragma once
#include "processor.hpp"
namespace api {
using PublicGateway = pay::StripeGateway;
}
""",
        encoding="utf-8",
    )
    (ws / "src" / "checkout.cpp").write_text(
        """#include "processor.hpp"
namespace checkout {
bool run_direct(pay::StripeGateway& gw, int x) {
    return gw.process(x);
}
bool run_iface(pay::IPaymentGateway* iface, int x) {
    return iface->process(x);
}
#ifdef EXPERIMENTAL_FLAG
bool run_cond(pay::StripeGateway& gw) {
    return gw.process(42);
}
#endif
}
namespace audit {
class AuditLogger {
public:
    void process(int code) {}
};
}
""",
        encoding="utf-8",
    )
    (ws / "tests" / "test_checkout.cpp").write_text(
        """#include "processor.hpp"
int test_gateway_process() {
    pay::StripeGateway gw;
    return gw.process(10) ? 0 : 1;
}
""",
        encoding="utf-8",
    )


def _assert_cpp_modes_parity(ws: Path, store: WholeGraphIndexStore, target_files: list[str], syms: list[str]) -> None:
    qe = WholeGraphQueryEngine(store)
    base = qe.query(ws, target_files, syms, query_mode="legacy", fast_freshness=False)
    assert base.status == ReconstructionStatus.RECONSTRUCTED.value, base
    for qm, ffp in [
        ("legacy", True),
        ("selective_projected", False),
        ("selective_projected", True),
        ("selective_projected_with_fallback", True),
    ]:
        cand = qe.query(ws, target_files, syms, query_mode=qm, fast_freshness=ffp)
        diff = compare_reports(base, cand)
        assert diff["exact_parity"], f"C++ parity mismatch for ({qm}, fast_fp={ffp}): {diff}"


def test_r2b2b1_cpp_semantics_lifecycle_faults_and_gc(tmp_path: Path) -> None:
    ws = tmp_path / "cpp_ws"
    _make_cpp_ws(ws)
    db = tmp_path / "cpp_v2.db"
    store = WholeGraphIndexStore(db, enable_cpp_projections=True)
    bm1 = WholeGraphIndexBuilder(store).build_full(ws, "cpp")

    qe = WholeGraphQueryEngine(store)
    res = qe.query(ws, ["include/processor.hpp"], ["process"], query_mode="selective_projected", fast_freshness=True)
    assert res.status == ReconstructionStatus.RECONSTRUCTED.value
    assert res.report is not None
    # Preserves direct caller, conditional candidate, test caller, virtual interface dispatch, & type alias exposure
    assert any("checkout.cpp" in d for d in res.report.impacted_code["direct_callers"])
    assert any("test_checkout.cpp" in t for t in res.report.impacted_code["tests_affected"])
    rels = {e["relationship"] for e in res.report.graph_edges}
    assert "exposes_package" in rels
    assert "indirectly_impacts" in rels or any(e.get("classification") == "indirect_dispatch" for e in res.report.graph_edges)
    _assert_cpp_modes_parity(ws, store, ["include/processor.hpp"], ["process"])

    # Injected projection fault rolls back cleanly leaving gen1 active
    (ws / "src" / "extra.cpp").write_text('#include "processor.hpp"\nbool extra(pay::StripeGateway& g){return g.process(5);}\n', encoding="utf-8")
    with pytest.raises(RuntimeError, match="C\\+\\+ projection"):
        WholeGraphIndexBuilder(store).build_incremental(ws, "cpp", fault_inject_stage="in_proj_building")
    assert store.get_active_generation_id(bm1.workspace_id) == bm1.generation_id

    # Clean incremental rebuild promotes gen2, cascades GC across wg_cpp_* tables cleanly
    bm2 = WholeGraphIndexBuilder(store).build_incremental(ws, "cpp")
    assert bm2.generation_id != bm1.generation_id
    _assert_cpp_modes_parity(ws, store, ["include/processor.hpp"], ["process"])
    gc = store.gc_retired_generations(bm2.workspace_id, keep_retired=0)
    assert gc["generations_deleted"] >= 1
    with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as c:
        assert int(c.execute("SELECT COUNT(*) FROM wg_cpp_proj_generations").fetchone()[0]) == 1
        assert int(c.execute("SELECT COUNT(*) FROM wg_cpp_file_map").fetchone()[0]) == bm2.source_files_count


def test_r2b2b1_cpp_incremental_add_edit_rename_delete_and_stale(tmp_path: Path) -> None:
    ws = tmp_path / "cpp_inc"
    _make_cpp_ws(ws)
    db = tmp_path / "cpp_inc.db"
    store = WholeGraphIndexStore(db, enable_cpp_projections=True)
    builder = WholeGraphIndexBuilder(store)
    builder.build_full(ws, "cpp")

    (ws / "src" / "helper.cpp").write_text('#include "processor.hpp"\nbool help_call(pay::StripeGateway& g){return g.process(7);}\n', encoding="utf-8")
    (ws / "include" / "api2.hpp").write_text('#include "processor.hpp"\nnamespace api2 { using Pub2 = pay::StripeGateway; }\n', encoding="utf-8")
    builder.build_incremental(ws, "cpp")
    _assert_cpp_modes_parity(ws, store, ["include/processor.hpp"], ["process"])

    # Rename & delete file -> zero stale callers or type aliases remain
    (ws / "src" / "helper.cpp").rename(ws / "src" / "helper_renamed.cpp")
    (ws / "include" / "api2.hpp").unlink()
    builder.build_incremental(ws, "cpp")
    _assert_cpp_modes_parity(ws, store, ["include/processor.hpp"], ["process"])
    r_after = WholeGraphQueryEngine(store).query(ws, ["include/processor.hpp"], ["process"], query_mode="selective_projected", fast_freshness=True)
    edge_strs = " ".join(e["source"] + " " + e["target"] for e in r_after.report.graph_edges)
    assert "helper.cpp" not in edge_strs and "api2.hpp" not in edge_strs and "helper_renamed.cpp" in edge_strs

    # Dirty source on disk fails closed cleanly (never silently returns stale fallback)
    (ws / "src" / "helper_renamed.cpp").write_text("int changed_live() { return 0; }\n", encoding="utf-8")
    r_stale = WholeGraphQueryEngine(store).query(ws, ["include/processor.hpp"], ["process"], query_mode="selective_projected_with_fallback", fast_freshness=True)
    assert r_stale.status == ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value


def test_r2b2b1_cpp_corruption_matrix_utime_and_row_hash(tmp_path: Path) -> None:
    ws = tmp_path / "cpp_corrupt"
    _make_cpp_ws(ws)
    src_db = tmp_path / "cpp_base.db"
    store = WholeGraphIndexStore(src_db, enable_cpp_projections=True)
    bm = WholeGraphIndexBuilder(store).build_full(ws, "cpp")

    def _clone_db(tag: str) -> Path:
        p = tmp_path / f"{tag}.db"
        with sqlite3.connect(f"file:{src_db}?mode=ro", uri=True) as sc, sqlite3.connect(str(p)) as dc:
            sc.backup(dc)
        return p

    # 1. Same-count token replacement + restored os.utime -> digest mismatch
    p1 = _clone_db("tok")
    st1 = p1.stat()
    with sqlite3.connect(str(p1)) as c:
        row = c.execute("SELECT gen_seq, file_id FROM wg_cpp_prefilter_tokens WHERE token='process' LIMIT 1").fetchone()
        c.execute("UPDATE wg_cpp_prefilter_tokens SET token='__evil_tok__' WHERE gen_seq=? AND file_id=? AND token='process'", row)
        c.commit()
    os.utime(p1, ns=(st1.st_atime_ns, st1.st_mtime_ns))
    r1 = WholeGraphQueryEngine(WholeGraphIndexStore(p1)).query(ws, ["include/processor.hpp"], ["process"], query_mode="selective_projected")
    assert r1.status == ReconstructionStatus.REJECTED_CORRUPT_INDEX.value
    assert "R2B_PROJECTION_DIGEST_MISMATCH:wg_cpp_prefilter_tokens" in r1.reason

    # 2. Same-count wg_cpp_classes mutation -> digest mismatch
    p2 = _clone_db("cls")
    with sqlite3.connect(str(p2)) as c:
        row = c.execute("SELECT gen_seq, file_id, class_key FROM wg_cpp_classes LIMIT 1").fetchone()
        c.execute("UPDATE wg_cpp_classes SET fqcn='evil::Fake' WHERE gen_seq=? AND file_id=? AND class_key=?", row)
        c.commit()
    r2 = WholeGraphQueryEngine(WholeGraphIndexStore(p2)).query(ws, ["include/processor.hpp"], ["process"], query_mode="selective_projected")
    assert r2.status == ReconstructionStatus.REJECTED_CORRUPT_INDEX.value
    assert "R2B_PROJECTION_DIGEST_MISMATCH:wg_cpp_classes" in r2.reason

    # 3. Two-row path swap in wg_cpp_file_map -> digest mismatch
    p3 = _clone_db("fmap")
    with sqlite3.connect(str(p3)) as c:
        rows = c.execute("SELECT gen_seq, file_id, rel_path FROM wg_cpp_file_map LIMIT 2").fetchall()
        g0, f0, r0 = rows[0]
        _, f1, r1p = rows[1]
        c.execute("UPDATE wg_cpp_file_map SET rel_path='__tmp__' WHERE gen_seq=? AND file_id=?", (g0, f0))
        c.execute("UPDATE wg_cpp_file_map SET rel_path=? WHERE gen_seq=? AND file_id=?", (r0, g0, f1))
        c.execute("UPDATE wg_cpp_file_map SET rel_path=? WHERE gen_seq=? AND file_id=?", (r1p, g0, f0))
        c.commit()
    r3 = WholeGraphQueryEngine(WholeGraphIndexStore(p3)).query(ws, ["include/processor.hpp"], ["process"], query_mode="selective_projected")
    assert r3.status == ReconstructionStatus.REJECTED_CORRUPT_INDEX.value
    assert "R2B_PROJECTION_DIGEST_MISMATCH:wg_cpp_file_map" in r3.reason

    # 4. Middle-character same-length edit in fetched wg_cpp_file_ctx + restored utime -> row SHA-256 mismatch + clean fallback
    p4 = _clone_db("ctx_mid")
    st4 = p4.stat()
    with sqlite3.connect(str(p4)) as c:
        row = c.execute(
            "SELECT fm.file_id, fc.ctx_json FROM wg_cpp_file_ctx fc JOIN wg_cpp_file_map fm ON fm.gen_seq=fc.gen_seq AND fm.file_id=fc.file_id WHERE fm.rel_path='src/checkout.cpp'"
        ).fetchone()
        fid_c, orig_cj = int(row[0]), str(row[1])
        mut_cj = orig_cj.replace('"language":"cpp"', '"language":"cxp"')
        assert len(mut_cj) == len(orig_cj) and mut_cj[0] == orig_cj[0] and mut_cj[-1] == orig_cj[-1]
        c.execute("UPDATE wg_cpp_file_ctx SET ctx_json=? WHERE file_id=?", (mut_cj, fid_c))
        c.commit()
    os.utime(p4, ns=(st4.st_atime_ns, st4.st_mtime_ns))
    r4_strict = WholeGraphQueryEngine(WholeGraphIndexStore(p4)).query(ws, ["include/processor.hpp"], ["process"], query_mode="selective_projected")
    assert r4_strict.status == ReconstructionStatus.REJECTED_CORRUPT_INDEX.value
    assert "R2B_PROJECTION_ROW_HASH_MISMATCH:wg_cpp_file_ctx" in r4_strict.reason
    r4_fb = WholeGraphQueryEngine(WholeGraphIndexStore(p4)).query(ws, ["include/processor.hpp"], ["process"], query_mode="selective_projected_with_fallback")
    assert r4_fb.status == ReconstructionStatus.RECONSTRUCTED.value and r4_fb.fallback_executed is True

    # 5. Type alias mutation & double-corrupt fail-closed
    p5 = _clone_db("alias")
    with sqlite3.connect(str(p5)) as c:
        row = c.execute("SELECT gen_seq, file_id, seq_idx FROM wg_cpp_type_aliases LIMIT 1").fetchone()
        c.execute("UPDATE wg_cpp_type_aliases SET alias='TamperedAlias' WHERE gen_seq=? AND file_id=? AND seq_idx=?", row)
        c.commit()
    assert "R2B_PROJECTION_DIGEST_MISMATCH:wg_cpp_type_aliases" in WholeGraphQueryEngine(WholeGraphIndexStore(p5)).query(
        ws, ["include/processor.hpp"], ["process"], query_mode="selective_projected"
    ).reason

    p6 = _clone_db("both_bad")
    with sqlite3.connect(str(p6)) as c:
        c.execute("DROP TABLE wg_cpp_classes")
        c.execute("UPDATE graph_file_metadata SET metadata_json='{corrupt' WHERE generation_id=?", (bm.generation_id,))
        c.commit()
    assert WholeGraphQueryEngine(WholeGraphIndexStore(p6)).query(
        ws, ["include/processor.hpp"], ["process"], query_mode="selective_projected_with_fallback"
    ).status == ReconstructionStatus.REJECTED_CORRUPT_INDEX.value


def test_r2b2b1_cpp_v1_upgrade_disablement_wal_restart_and_other_langs_unsupported(tmp_path: Path) -> None:
    ws = tmp_path / "compat_cpp"
    _make_cpp_ws(ws)
    db = tmp_path / "compat_cpp.db"

    # Build v1 store first
    st_v1 = WholeGraphIndexStore(db, enable_cpp_projections=False)
    bm = WholeGraphIndexBuilder(st_v1).build_full(ws, "cpp")
    with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as c:
        assert str(c.execute("SELECT value FROM schema_info WHERE key='schema_version'").fetchone()[0]) == WHOLE_GRAPH_SCHEMA_VERSION

    # Strict v1 rejects selective_projected, recovers via fallback
    qe_v1 = WholeGraphQueryEngine(st_v1)
    assert qe_v1.query(ws, ["include/processor.hpp"], ["process"], query_mode="selective_projected").status == ReconstructionStatus.REJECTED_CORRUPT_INDEX.value
    assert qe_v1.query(ws, ["include/processor.hpp"], ["process"], query_mode="selective_projected_with_fallback").fallback_executed is True

    # Upgrade v1 -> v2 with build_r2b_cpp_projections
    build_r2b_cpp_projections(db)
    st_v2 = WholeGraphIndexStore(db, enable_cpp_projections=True)
    st_v2.initialize()
    with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as c:
        assert str(c.execute("SELECT value FROM schema_info WHERE key='schema_version'").fetchone()[0]) == WHOLE_GRAPH_SCHEMA_VERSION_V2
    _assert_cpp_modes_parity(ws, st_v2, ["include/processor.hpp"], ["process"])

    # Disable C++ projections: legacy queries still work losslessly
    st_off = WholeGraphIndexStore(db, enable_cpp_projections=False)
    assert WholeGraphQueryEngine(st_off).query(ws, ["include/processor.hpp"], ["process"], query_mode="legacy").status == ReconstructionStatus.RECONSTRUCTED.value

    # Pinned WAL reader isolation across concurrent rebuild + subprocess restart
    qe_v2 = WholeGraphQueryEngine(st_v2)
    with st_v2.open_pinned_read_session(bm.workspace_id) as (pinned_conn, pinned_gen1):
        (ws / "src" / "concurrent_add.cpp").write_text('#include "processor.hpp"\nbool conc(pay::StripeGateway& g){return g.process(3);}\n', encoding="utf-8")
        WholeGraphIndexBuilder(st_v2).build_incremental(ws, "cpp")
        rej_s, rej_r, gseq1 = qe_v2._validate_r2b_cpp_projection(
            pinned_conn,
            pinned_gen1,
            str(pinned_conn.execute("SELECT source_snapshot_hash FROM generations WHERE generation_id=?", (pinned_gen1,)).fetchone()[0]),
            int(pinned_conn.execute("SELECT COUNT(*) FROM file_records WHERE generation_id=?", (pinned_gen1,)).fetchone()[0]),
        )
        assert rej_s is None and rej_r is None and gseq1 is not None

    with ThreadPoolExecutor(max_workers=3) as pool:
        futs = [
            pool.submit(qe_v2.query, ws, ["include/processor.hpp"], ["process"], query_mode="selective_projected", fast_freshness=True)
            for _ in range(6)
        ]
        for f in futs:
            assert f.result().status == ReconstructionStatus.RECONSTRUCTED.value

    probe = (
        "import json, sys; from pathlib import Path; "
        "from mcp_server.semantic_index.whole_graph import WholeGraphIndexStore, WholeGraphQueryEngine; "
        "st = WholeGraphIndexStore(Path(sys.argv[1])); "
        "r = WholeGraphQueryEngine(st).query(Path(sys.argv[2]), ['include/processor.hpp'], ['process'], query_mode='selective_projected', fast_freshness=True); "
        "print(json.dumps({'status': r.status, 'edges': len(r.report.graph_edges) if r.report else 0}))"
    )
    proc = subprocess.run([sys.executable, "-c", probe, str(db), str(ws)], cwd=str(PI_LITE_ROOT), capture_output=True, text=True, check=True)
    import json as _json
    r_proc = _json.loads(proc.stdout.strip().splitlines()[-1])
    assert r_proc["status"] == ReconstructionStatus.RECONSTRUCTED.value and r_proc["edges"] > 0

    # Governance check: TS/JS/Rust/Go remain strictly unimplemented for selective mode in R2B.2B1
    go_ws = PI_LITE_ROOT / "external_eval" / "cobra_repo"
    if go_ws.is_dir():
        go_db = tmp_path / "go.db"
        go_st = WholeGraphIndexStore(go_db)
        WholeGraphIndexBuilder(go_st).build_full(go_ws, "go")
        r_go_sel = WholeGraphQueryEngine(go_st).query(go_ws, ["args.go"], ["ExactArgs"], query_mode="selective_projected")
        assert r_go_sel.status == ReconstructionStatus.REJECTED_UNSUPPORTED.value


@pytest.mark.parametrize(
    ("ws_rel", "target_file", "target_sym"),
    [
        ("external_eval/fmt_repo", "include/fmt/core.h", "vformat"),
        ("tests/fixtures/phase11/cpp", "include/order_service.hpp", "processOrder"),
        ("tests/fixtures/phase11_transfer/cpp", "include/inventory_service.hpp", "reserveStock"),
        ("tests/fixtures/phase11_semantic_holdout/cpp", "include/billing_service.hpp", "processInvoice"),
        ("tests/fixtures/phase11_blind_generalization/cpp", "include/flight_navigation_service.hpp", "plotCourse"),
    ],
)
def test_r2b2b1_cpp_fixture_and_fmt_parity(tmp_path: Path, ws_rel: str, target_file: str, target_sym: str) -> None:
    ws = PI_LITE_ROOT / ws_rel
    if not ws.is_dir():
        pytest.skip(f"Fixture directory missing: {ws}")
    db = tmp_path / "cpp_fx.db"
    store = WholeGraphIndexStore(db, enable_cpp_projections=True)
    WholeGraphIndexBuilder(store).build_full(ws, "cpp")
    _assert_cpp_modes_parity(ws, store, [target_file], [target_sym])

