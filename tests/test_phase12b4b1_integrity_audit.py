"""Phase 12B.4b-1 Independent Integrity, Production-Oracle Defect & Lifecycle Safety Tests."""
from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path
import sqlite3
import subprocess

import pytest

from mcp_server.impact.engine import UnifiedImpactEngine
from mcp_server.impact.models import BindingStrength, EdgeRelationship, UnifiedImpactQuery
from mcp_server.impact.providers.code import CodeImpactProvider, _AST_CACHE
from mcp_server.semantic_index import (
    ConfigFingerprint,
    GenerationState,
    ReconstructionStatus,
    SchemaMismatchError,
    SemanticIndexStore,
)
from mcp_server.semantic_index.schema import SEMANTIC_INDEX_SCHEMA_VERSION
from mcp_server.semantic_index.whole_graph import (
    WHOLE_GRAPH_SCHEMA_VERSION,
    WholeGraphIndexBuilder,
    WholeGraphIndexStore,
    WholeGraphQueryEngine,
)


def _git_init(ws: Path) -> None:
    subprocess.run(["git", "init"], cwd=ws, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=ws, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=ws, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=ws, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=ws, check=True, capture_output=True)


# ---------------------------------------------------------------------------
# Workstream A — Authoritative Production Oracle (`MAY_CALL`) Defect Audit
# ---------------------------------------------------------------------------


def test_workstream_a_production_oracle_may_call_defect_reproduction(tmp_path: Path) -> None:
    """Reproduce silent AttributeError suppression & partial mutation in unmodified CodeImpactProvider."""
    assert not hasattr(EdgeRelationship, "MAY_CALL")
    assert not hasattr(BindingStrength, "UNLINKED_NAME_MATCH")

    ws = tmp_path / "oracle_bug_ws"
    (ws / "pkg").mkdir(parents=True)
    (ws / "tests").mkdir(parents=True)
    (ws / "pkg" / "svc.py").write_text("def target_op(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
    # 1. File with multiple unlinked calls (`code.py:2344`): first call mutates heuristic_candidates,
    # throws AttributeError on EdgeRelationship.MAY_CALL, and aborts the second call inside except Exception.
    (ws / "tests" / "test_unlinked_abort.py").write_text(
        "def test_unlinked_first():\n"
        "    return helper1.target_op(1)\n\n"
        "def test_unlinked_second():\n"
        "    return helper2.target_op(2)\n",
        encoding="utf-8",
    )
    # 2. Linked file with dynamic getattr (`code.py:2521`): mutates heuristic_candidates & unresolved_callsites
    # before crashing on EdgeRelationship.MAY_CALL, omitting its dynamic edge.
    (ws / "pkg" / "dyn_caller.py").write_text(
        "from pkg.svc import target_op\n\n"
        "def call_direct(val: int) -> int:\n"
        "    return target_op(val)\n\n"
        "def dispatch_dyn(obj, attr_name: str, val: int) -> int:\n"
        "    return getattr(obj, attr_name)(val)\n",
        encoding="utf-8",
    )
    _git_init(ws)

    _AST_CACHE.clear()
    cold_rep = asyncio.run(
        UnifiedImpactEngine(providers=[CodeImpactProvider()]).analyze(
            UnifiedImpactQuery(workspace_root=str(ws), files=["pkg/svc.py"], symbols=["target_op"], include_docs=False, include_db=False, include_topology=False)
        )
    )
    # Cold oracle: first unlinked call mutated heuristic_candidates, crashed on EdgeRelationship.MAY_CALL (line 2344),
    # and aborted `test_unlinked_second` completely; dynamic_candidates mutated heuristic_candidates & crashed at line 2521.
    heur = cold_rep.impacted_code["heuristic_candidates"]
    assert any("test_unlinked_first" in h for h in heur)
    assert not any("test_unlinked_second" in h for h in heur)
    assert any("dispatch_dyn" in h for h in heur)
    assert cold_rep.answerability == "PARTIAL_DYNAMIC_GAP"
    assert not any(e["relationship"] == "may_call" for e in cold_rep.graph_edges)

    # Whole-graph avoids the crash and preserves ALL valid semantic facts & edges without abort
    store = WholeGraphIndexStore(tmp_path / "wg_oracle.db")
    WholeGraphIndexBuilder(store).build_full(ws, "python")
    wg_res = WholeGraphQueryEngine(store).query(ws, ["pkg/svc.py"], ["target_op"])
    assert wg_res.status == ReconstructionStatus.RECONSTRUCTED.value
    assert wg_res.report is not None
    wg_heur = wg_res.report.impacted_code["heuristic_candidates"]
    assert any("test_unlinked_first" in h for h in wg_heur)
    assert any("test_unlinked_second" in h for h in wg_heur)
    assert any("dispatch_dyn" in h for h in wg_heur)
    may_sources = {e["source"] for e in wg_res.report.graph_edges if e["relationship"] == "may_call"}
    assert "symbol:test_unlinked_first@tests/test_unlinked_abort.py" in may_sources
    assert "symbol:test_unlinked_second@tests/test_unlinked_abort.py" in may_sources
    assert wg_res.report.answerability == "PARTIAL_DYNAMIC_GAP"
    # Under strict dynamic guard, dynamic gap fails closed cleanly
    wg_strict = WholeGraphQueryEngine(store).query(ws, ["pkg/svc.py"], ["target_op"], strict_dynamic_rejection=True)
    assert wg_strict.status == ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value


# ---------------------------------------------------------------------------
# Workstream B — Zero Production Scans & Semantic Edge Cases
# ---------------------------------------------------------------------------


def test_workstream_b_zero_production_scans_and_unseen_independence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Prove build_full and build_incremental execute ZERO production impact scans and zero snapshot reads."""
    from mcp_server.semantic_index import shadow as shadow_mod

    def _forbid_prod_query(*args, **kwargs):
        raise AssertionError("Production impact query must NEVER run during whole-graph indexing!")

    monkeypatch.setattr(CodeImpactProvider, "analyze", _forbid_prod_query)
    monkeypatch.setattr(shadow_mod, "_execute_production_query", _forbid_prod_query)

    # Multi-file TS repo
    ws = tmp_path / "ts_indep"
    (ws / "src").mkdir(parents=True)
    (ws / "src" / "ServiceA.ts").write_text(
        "export class ServiceA {\n"
        "    save(val: string): void {}\n"
        "    archive(id: string): void {}\n"
        "}\n",
        encoding="utf-8",
    )
    (ws / "src" / "ServiceB.ts").write_text(
        "export class ServiceB {\n"
        "    save(val: string): void {}\n"
        "}\n",
        encoding="utf-8",
    )
    (ws / "src" / "Consumer.ts").write_text(
        "import { ServiceA } from './ServiceA';\n"
        "import { ServiceB } from './ServiceB';\n"
        "export class Consumer {\n"
        "    runA(a: ServiceA): void { a.save('x'); }\n"
        "    runB(b: ServiceB): void { b.save('y'); }\n"
        "    runRaw(raw): void { raw.save('z'); }\n"
        "    runArch(a: ServiceA): void { a.archive('k'); }\n"
        "}\n",
        encoding="utf-8",
    )
    _git_init(ws)

    store = WholeGraphIndexStore(tmp_path / "ts_indep.db")
    bm = WholeGraphIndexBuilder(store).build_full(ws, "typescript")
    assert bm.semantic_scans_count == 3
    assert bm.target_specific_production_scans_count == 0

    # Edit Consumer.ts and run incremental rebuild still under monkeypatched production-scan ban
    (ws / "src" / "Consumer.ts").write_text(
        "import { ServiceA } from './ServiceA';\n"
        "import { ServiceB } from './ServiceB';\n"
        "export class Consumer {\n"
        "    runA(a: ServiceA): void { a.save('x'); }\n"
        "    runB(b: ServiceB): void { b.save('y'); }\n"
        "    runRaw(raw): void { raw.save('z'); }\n"
        "    runArch(a: ServiceA): void { a.archive('k'); }\n"
        "    runArch2(a: ServiceA): void { a.archive('k2'); }\n"
        "}\n",
        encoding="utf-8",
    )
    im = WholeGraphIndexBuilder(store).build_incremental(ws, "typescript")
    assert im.mode == "incremental"
    assert im.dirty_files_count == 1
    assert im.target_specific_production_scans_count == 0

    # Now select targets strictly after indexing:
    q = WholeGraphQueryEngine(store)
    # 1. Duplicate unqualified `save` across ServiceA and ServiceB rejects fail-closed (`AMBIGUOUS_UNQUALIFIED_SYMBOL`)
    amb = q.query(ws, (), ["save"])
    assert amb.status == ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value
    assert "AMBIGUOUS_UNQUALIFIED_SYMBOL" in amb.reason

    # 2. Qualified ServiceA::save attributes runA (concrete) and runRaw (unresolved_receiver), NEVER runB (ServiceB negative control)
    r_a = q.query(ws, ["src/ServiceA.ts"], ["save"])
    assert r_a.status == ReconstructionStatus.RECONSTRUCTED.value
    assert r_a.report is not None
    sources_a = {e["source"] for e in r_a.report.graph_edges}
    assert "symbol:Consumer::runA@src/Consumer.ts" in sources_a
    assert "symbol:Consumer::runRaw@src/Consumer.ts" in sources_a
    assert "symbol:Consumer::runB@src/Consumer.ts" not in sources_a

    # 3. Unqualified unique `archive` resolves unambiguously to ServiceA.ts with both runArch & runArch2
    r_arch = q.query(ws, (), ["archive"])
    assert r_arch.status == ReconstructionStatus.RECONSTRUCTED.value
    assert r_arch.report is not None
    assert "src/Consumer.ts::Consumer::runArch" in r_arch.report.impacted_code["direct_callers"]
    assert "src/Consumer.ts::Consumer::runArch2" in r_arch.report.impacted_code["direct_callers"]

    # 4. Truncation guard: matched-budget truncated vs reject_on_truncation fail-closed
    r_trunc_match = q.query(ws, ["src/ServiceA.ts"], ["archive"], max_edges=1)
    assert r_trunc_match.status == ReconstructionStatus.RECONSTRUCTED.value
    assert r_trunc_match.report is not None
    assert r_trunc_match.report.truncated is True

    r_trunc_strict = q.query(ws, ["src/ServiceA.ts"], ["archive"], max_edges=1, reject_on_truncation=True)
    assert r_trunc_strict.status == ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value
    assert r_trunc_strict.reason == "TRUNCATED_OUTPUT_REQUIRES_LARGER_BUDGET"


def test_workstream_b_cpp_overloads_and_deleted_renamed_generated_files(tmp_path: Path) -> None:
    """Verify C++ arity overload resolution plus deleted, renamed, and newly generated files."""
    ws = tmp_path / "cpp_lifecycle"
    (ws / "include").mkdir(parents=True)
    (ws / "src").mkdir(parents=True)
    (ws / "include" / "Math.hpp").write_text(
        "class Math {\n"
        "public:\n"
        "    int calc(int x) { return x; }\n"
        "    int calc(int x, int y) { return x + y; }\n"
        "};\n",
        encoding="utf-8",
    )
    (ws / "src" / "caller1.cpp").write_text(
        "#include \"../include/Math.hpp\"\n"
        "int one() { Math m; return m.calc(1); }\n",
        encoding="utf-8",
    )
    (ws / "src" / "temp_caller.cpp").write_text(
        "#include \"../include/Math.hpp\"\n"
        "int tmp_call() { Math m; return m.calc(1, 2); }\n",
        encoding="utf-8",
    )
    _git_init(ws)

    store = WholeGraphIndexStore(tmp_path / "cpp_life.db")
    WholeGraphIndexBuilder(store).build_full(ws, "cpp")
    q = WholeGraphQueryEngine(store)

    r0 = q.query(ws, ["include/Math.hpp"], ["calc"])
    assert r0.status == ReconstructionStatus.RECONSTRUCTED.value
    assert r0.report is not None
    assert "src/caller1.cpp::one" in r0.report.impacted_code["direct_callers"]
    assert "src/temp_caller.cpp::tmp_call" in r0.report.impacted_code["direct_callers"]

    # Delete temp_caller.cpp, rename caller1.cpp -> caller_renamed.cpp, add generated file
    (ws / "src" / "temp_caller.cpp").unlink()
    (ws / "src" / "caller1.cpp").rename(ws / "src" / "caller_renamed.cpp")
    (ws / "src" / "gen_caller.cpp").write_text(
        "#include \"../include/Math.hpp\"\n"
        "int gen_entry() { Math m; return m.calc(9); }\n",
        encoding="utf-8",
    )

    # Stale before rebuild
    assert q.query(ws, ["include/Math.hpp"], ["calc"]).status == ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value

    # Incremental rebuild updates graph accurately & compares cleanly against cold analysis
    inc_m = WholeGraphIndexBuilder(store).build_incremental(ws, "cpp")
    assert inc_m.mode == "incremental"
    r1 = q.query(ws, ["include/Math.hpp"], ["calc"])
    assert r1.status == ReconstructionStatus.RECONSTRUCTED.value
    assert r1.report is not None
    cold = asyncio.run(
        UnifiedImpactEngine(providers=[CodeImpactProvider()]).analyze(
            UnifiedImpactQuery(workspace_root=str(ws), files=["include/Math.hpp"], symbols=["calc"], include_docs=False, include_db=False, include_topology=False)
        )
    )
    assert {(e["source"], e["target"], e["relationship"]) for e in r1.report.graph_edges} == {
        (e["source"], e["target"], e["relationship"]) for e in cold.graph_edges
    }
    assert "src/gen_caller.cpp::gen_entry" in r1.report.impacted_code["direct_callers"]
    assert "src/caller_renamed.cpp::one" in r1.report.impacted_code["direct_callers"]
    assert "src/temp_caller.cpp::tmp_call" not in r1.report.impacted_code["direct_callers"]


# ---------------------------------------------------------------------------
# Workstream C — Schema & Storage Isolation, Faults, Pinned Readers, CBM Safety
# ---------------------------------------------------------------------------


def test_workstream_c_schema_isolation_faults_pinned_reader_and_cbm_safety(tmp_path: Path) -> None:
    """Verify 12b4b.wg.v1 isolation, SchemaMismatchError, pinned reader continuity, corrupt rejection, and CBM safety."""
    ws = tmp_path / "safety_ws"
    (ws / "pkg").mkdir(parents=True)
    (ws / "pkg" / "mod.py").write_text("def op():\n    return 1\n", encoding="utf-8")
    (ws / "pkg" / "use.py").write_text("from pkg.mod import op\ndef run():\n    return op()\n", encoding="utf-8")
    _git_init(ws)

    # Create isolated Phase 12B.4a store AND legacy CBM SQLite DB alongside whole-graph prototype DB
    p4a_db = tmp_path / "p4a_12b4.db"
    cbm_db = tmp_path / "legacy_cbm.db"
    wg_db = tmp_path / "wg_proto.db"

    SemanticIndexStore(p4a_db).initialize()
    cbm_db.write_bytes(b"SQLite format 3\x00" + b"CBM_ISOLATION_BYTES" * 16)
    cbm_sha_before = hashlib.sha256(cbm_db.read_bytes()).hexdigest()

    # Mismatched schema version in wg_db fails closed
    conn_bad = sqlite3.connect(str(wg_db))
    conn_bad.execute("CREATE TABLE schema_info (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    conn_bad.execute("INSERT INTO schema_info (key, value) VALUES ('schema_version', '12b3.v1')")
    conn_bad.commit()
    conn_bad.close()
    wg_bad = WholeGraphIndexStore(wg_db)
    with pytest.raises(SchemaMismatchError):
        wg_bad.initialize()

    # Fresh prototype DB builds cleanly; Phase 12B.4a DB retains `12b4.v1`
    wg_db.unlink()
    wg_store = WholeGraphIndexStore(wg_db)
    builder = WholeGraphIndexBuilder(wg_store)
    m1 = builder.build_full(ws, "python")
    assert m1.generation_id == wg_store.get_active_generation_id(m1.workspace_id)

    conn_p4a = sqlite3.connect(str(p4a_db))
    try:
        assert conn_p4a.execute("SELECT value FROM schema_info WHERE key='schema_version'").fetchone()[0] == SEMANTIC_INDEX_SCHEMA_VERSION
    finally:
        conn_p4a.close()

    # Open pinned WAL read session on gen_1 while injecting faults on gen_2 rebuild
    with wg_store.open_pinned_read_session(m1.workspace_id) as (r_conn, pinned_gen):
        assert pinned_gen == m1.generation_id
        # Modify source file to trigger incremental rebuild fault tests
        (ws / "pkg" / "use.py").write_text("from pkg.mod import op\ndef run():\n    return op() + 2\n", encoding="utf-8")

        with pytest.raises(RuntimeError, match="Injected fault inside BUILDING transaction"):
            builder.build_incremental(ws, "python", fault_inject_stage="in_building_txn")
        assert wg_store.get_active_generation_id(m1.workspace_id) == m1.generation_id

        with pytest.raises(RuntimeError, match="Injected fault before active promotion"):
            builder.build_incremental(ws, "python", fault_inject_stage="before_publish")
        # Active generation remains m1 (faulted BUILDING generation NOT promoted)
        assert wg_store.get_active_generation_id(m1.workspace_id) == m1.generation_id

        # Complete valid incremental rebuild while pinned reader still sees pinned_gen consistently
        m2 = builder.build_incremental(ws, "python")
        assert m2.generation_id != pinned_gen
        assert wg_store.get_active_generation_id(m1.workspace_id) == m2.generation_id
        pinned_rows = r_conn.execute("SELECT COUNT(*) FROM file_records WHERE generation_id = ?", (pinned_gen,)).fetchone()[0]
        assert pinned_rows == 2

    # Corrupt coverage / parse status fails closed cleanly
    q_eng = WholeGraphQueryEngine(wg_store)
    assert q_eng.query(ws, ["pkg/mod.py"], ["op"]).status == ReconstructionStatus.RECONSTRUCTED.value

    conn_w = sqlite3.connect(str(wg_db))
    try:
        conn_w.execute("UPDATE index_coverage SET has_partial_provider = 1 WHERE generation_id = ?", (m2.generation_id,))
        conn_w.commit()
    finally:
        conn_w.close()
    assert q_eng.query(ws, ["pkg/mod.py"], ["op"]).reason == "INDEX_PARTIAL_PROVIDER_DEGRADATION"

    conn_w = sqlite3.connect(str(wg_db))
    try:
        conn_w.execute("UPDATE index_coverage SET has_partial_provider = 0, metadata_json = '{bad_json' WHERE generation_id = ?", (m2.generation_id,))
        conn_w.commit()
    finally:
        conn_w.close()
    assert q_eng.query(ws, ["pkg/mod.py"], ["op"]).status == ReconstructionStatus.REJECTED_CORRUPT_INDEX.value

    conn_w = sqlite3.connect(str(wg_db))
    try:
        conn_w.execute("UPDATE file_records SET parse_status = 'PARSE_ERROR' WHERE generation_id = ? AND rel_path = 'pkg/use.py'", (m2.generation_id,))
        conn_w.commit()
    finally:
        conn_w.close()
    r_bad_p = q_eng.query(ws, ["pkg/mod.py"], ["op"])
    assert r_bad_p.status == ReconstructionStatus.REJECTED_CORRUPT_INDEX.value
    assert "INCOMPLETE_PARSE_STATUS" in r_bad_p.reason

    # CBM SQLite DB remains strictly byte-identical
    assert hashlib.sha256(cbm_db.read_bytes()).hexdigest() == cbm_sha_before
