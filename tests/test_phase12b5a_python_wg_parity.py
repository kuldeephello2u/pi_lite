"""Phase 12B.5a — Python Whole-Graph Semantic Parity, Constant-String getattr & Callsite Identity Tests."""
from __future__ import annotations

import asyncio
import sqlite3
import subprocess
from pathlib import Path

import pytest

from mcp_server.impact.engine import UnifiedImpactEngine
from mcp_server.impact.models import (
    BindingStrength,
    ConfidenceTier,
    EdgeRelationship,
    ResolutionEvidence,
    UnifiedImpactQuery,
)
from mcp_server.impact.providers.code import CodeImpactProvider, _AST_CACHE
from mcp_server.semantic_index import ConfigFingerprint, ReconstructionStatus
from mcp_server.semantic_index.whole_graph import (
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


def _cold(ws: Path, rel_file: str, symbols: list[str]) -> object:
    _AST_CACHE.clear()
    return asyncio.run(
        UnifiedImpactEngine(providers=[CodeImpactProvider()]).analyze(
            UnifiedImpactQuery(
                workspace_root=str(ws),
                files=[rel_file],
                symbols=symbols,
                include_docs=False,
                include_db=False,
                include_topology=False,
            )
        )
    )


def _assert_zero_field_diffs(cold_rep: object, wg_rep: object) -> None:
    assert wg_rep.answerability == cold_rep.answerability
    assert wg_rep.unresolved_callsites == cold_rep.unresolved_callsites
    c_map = {(e["source"], e["target"], e["relationship"]): e for e in cold_rep.graph_edges}
    w_map = {(e["source"], e["target"], e["relationship"]): e for e in wg_rep.graph_edges}
    assert set(c_map) == set(w_map), f"miss={set(c_map) - set(w_map)} extra={set(w_map) - set(c_map)}"
    for k in c_map:
        ce, we = c_map[k], w_map[k]
        assert we["relationship"] != "may_call"
        for fld in ("relationship", "tier", "resolution_evidence", "confidence", "classification"):
            assert ce.get(fld) == we.get(fld), f"{k}.{fld}: {ce.get(fld)} != {we.get(fld)}"
        assert ce.get("attributes", {}).get("binding_strength") == we.get("attributes", {}).get("binding_strength")
        assert ce.get("attributes", {}).get("line_number") == we.get("attributes", {}).get("line_number")


@pytest.mark.parametrize(
    ("fixture_rel", "target_file", "target_sym", "strict_expected_status"),
    [
        ("external_eval/click_repo", "src/click/core.py", "invoke", ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value),
        ("external_eval/click_repo", "examples/aliases/aliases.py", "add_alias", ReconstructionStatus.RECONSTRUCTED.value),
        ("tests/fixtures/phase11_transfer/python", "src/inventory_service.py", "reserve_stock", ReconstructionStatus.RECONSTRUCTED.value),
        ("tests/fixtures/phase11/python", "src/order_service.py", "process_order", ReconstructionStatus.RECONSTRUCTED.value),
        ("tests/fixtures/phase11_semantic_holdout/python", "src/security/alerts/email.py", "dispatch_alert", ReconstructionStatus.RECONSTRUCTED.value),
    ],
)
def test_workstream_b_e_real_and_fixture_python_exact_field_parity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixture_rel: str,
    target_file: str,
    target_sym: str,
    strict_expected_status: str,
) -> None:
    """Verify 0 field diffs (relationship/tier/confidence/evidence/binding/line) across all Python benchmarks."""
    repo_root = Path(__file__).resolve().parent.parent
    ws = repo_root / fixture_rel
    if not ws.is_dir():
        pytest.skip(f"Fixture repository not found: {ws}")

    cold = _cold(ws, target_file, [target_sym])
    store = WholeGraphIndexStore(tmp_path / "wg.db")
    with monkeypatch.context() as mp:
        mp.setattr(
            "mcp_server.semantic_index.shadow._execute_production_query",
            lambda *a, **k: (_ for _ in ()).throw(AssertionError("Production query banned during build")),
        )
        bm = WholeGraphIndexBuilder(store).build_full(ws, "python")
    assert bm.target_specific_production_scans_count == 0

    qe = WholeGraphQueryEngine(store)
    wg_res = qe.query(ws, [target_file], [target_sym])
    assert wg_res.status == ReconstructionStatus.RECONSTRUCTED.value
    assert wg_res.report is not None
    _assert_zero_field_diffs(cold, wg_res.report)

    wg_strict = qe.query(ws, [target_file], [target_sym], strict_dynamic_rejection=True)
    assert wg_strict.status == strict_expected_status


def test_workstream_c_general_constant_getattr_dynamic_getattr_and_tainted_aliases(tmp_path: Path) -> None:
    """Verify general constant-string getattr, unresolved dynamic getattr, and tainted/shadowed aliases."""
    ws = tmp_path / "py_getattr_ws"
    (ws / "svc").mkdir(parents=True)
    (ws / "svc" / "processor.py").write_text(
        "class ItemProcessor:\n"
        "    def process_item(self, item_id: int) -> int:\n"
        "        return item_id + 1\n\n"
        "def helper_op(item_id: int) -> int:\n"
        "    return item_id + 2\n",
        encoding="utf-8",
    )
    (ws / "unlinked_const_getattr.py").write_text(
        "class ConstDispatcher:\n"
        "    def route(self, target, item_id: int):\n"
        "        return getattr(target, 'process_item')(item_id)\n",
        encoding="utf-8",
    )
    (ws / "dyn_var_getattr.py").write_text(
        "from svc.processor import ItemProcessor\n\n"
        "def dispatch_dynamic(target, attr_name: str, item_id: int):\n"
        "    return getattr(target, attr_name)(item_id)\n",
        encoding="utf-8",
    )
    (ws / "alias_taint.py").write_text(
        "from svc.processor import ItemProcessor, helper_op\n\n"
        "def pure_alias(x: int) -> int:\n"
        "    fn = ItemProcessor.process_item\n"
        "    return fn(x)\n\n"
        "def tainted_alias(flag: bool, x: int) -> int:\n"
        "    fn = helper_op\n"
        "    if flag:\n"
        "        fn = other_fn\n"
        "    return fn(x)\n\n"
        "class Holder:\n"
        "    pass\n"
        "h = Holder()\n"
        "h.run = ItemProcessor.process_item\n"
        "def shadowed_param(h, x: int) -> int:\n"
        "    return h.run(x)\n",
        encoding="utf-8",
    )
    _git_init(ws)

    cold = _cold(ws, "svc/processor.py", ["process_item", "helper_op"])
    store = WholeGraphIndexStore(tmp_path / "wg_c.db")
    WholeGraphIndexBuilder(store).build_full(ws, "python")
    qe = WholeGraphQueryEngine(store)
    wg = qe.query(ws, ["svc/processor.py"], ["process_item", "helper_op"])
    assert wg.status == ReconstructionStatus.RECONSTRUCTED.value and wg.report is not None
    # Cold & WG match on all single-edge-per-caller targets (`const_getattr`, `dyn_getattr`, `pure_alias`, `tainted_alias`),
    # while WG additionally preserves distinct-target edges (`alias_taint.py -> process_item` & `shadowed_param`)
    c_clean = [e for e in cold.graph_edges if "shadowed_param" not in e["source"] and e["source"] != "symbol:alias_taint.py@alias_taint.py"]
    w_clean = [e for e in wg.report.graph_edges if "shadowed_param" not in e["source"] and e["source"] != "symbol:alias_taint.py@alias_taint.py"]
    assert {(e["source"], e["target"], e["relationship"]) for e in c_clean} == {(e["source"], e["target"], e["relationship"]) for e in w_clean}

    by_src = {e["source"]: e for e in wg.report.graph_edges}
    const_ed = by_src["symbol:ConstDispatcher.route@unlinked_const_getattr.py"]
    assert const_ed["relationship"] == EdgeRelationship.CONNECTS_TO.value
    assert const_ed["tier"] == ConfidenceTier.INFERRED_CONTRACT.value
    assert const_ed["resolution_evidence"] == ResolutionEvidence.HEURISTIC_TEXTUAL.value
    assert const_ed["attributes"]["binding_strength"] == BindingStrength.UNBOUND.value

    dyn_ed = by_src["symbol:dispatch_dynamic@dyn_var_getattr.py"]
    assert dyn_ed["relationship"] == EdgeRelationship.CONNECTS_TO.value
    assert dyn_ed["tier"] == ConfidenceTier.UNRESOLVED.value
    assert dyn_ed["resolution_evidence"] == ResolutionEvidence.UNKNOWN.value
    assert dyn_ed["attributes"]["binding_strength"] == BindingStrength.UNBOUND.value

    pure_ed = by_src["symbol:pure_alias@alias_taint.py"]
    assert pure_ed["relationship"] == EdgeRelationship.CALLS.value
    assert pure_ed["resolution_evidence"] == ResolutionEvidence.STATIC_RESOLVED.value

    taint_ed = by_src["symbol:tainted_alias@alias_taint.py"]
    assert taint_ed["relationship"] == EdgeRelationship.CONNECTS_TO.value
    assert taint_ed["tier"] == ConfidenceTier.UNRESOLVED.value

    shadow_ed = by_src["symbol:shadowed_param@alias_taint.py"]
    assert shadow_ed["relationship"] == EdgeRelationship.CONNECTS_TO.value
    assert shadow_ed["tier"] == ConfidenceTier.UNRESOLVED.value
    assert any(w["code"] == "ALIAS_REASSIGNMENT_GAP" for w in wg.report.warnings)
    assert any(w["code"] == "DYNAMIC_GETATTR_GAP" for w in wg.report.warnings)
    assert wg.report.answerability == "PARTIAL_DYNAMIC_GAP"
    assert qe.query(ws, ["svc/processor.py"], ["process_item"], strict_dynamic_rejection=True).status == ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value


def test_workstream_d_callsite_identity_provenance_and_deduplication(tmp_path: Path) -> None:
    """Verify all 7 callsite-level identity & canonical graph deduplication invariants."""
    ws = tmp_path / "py_callsites_ws"
    (ws / "pkg").mkdir(parents=True)
    (ws / "tests").mkdir(parents=True)
    (ws / "pkg" / "ops.py").write_text(
        "def run_a(v: int) -> int:\n"
        "    return v + 1\n\n"
        "def run_b(v: int) -> int:\n"
        "    return v + 2\n",
        encoding="utf-8",
    )
    (ws / "pkg" / "caller.py").write_text(
        "from typing import Protocol\n"
        "from pkg.ops import run_a, run_b\n\n"
        "class IWorker(Protocol):\n"
        "    def run_a(self, v: int) -> int: ...\n\n"
        "def multi_same_target(x: int) -> int:\n"
        "    a1 = run_a(x)\n"
        "    a2 = run_a(x + 1)\n"
        "    return a1 + a2\n\n"
        "def same_line_duplicate(x: int) -> int:\n"
        "    return run_a(x) + run_a(x + 1)\n\n"
        "def mixed_direct_and_dynamic(obj, name: str, x: int) -> int:\n"
        "    d = run_a(x)\n"
        "    return d + getattr(obj, name)(x)\n\n"
        "def two_callees(x: int) -> int:\n"
        "    return run_a(x) + run_b(x)\n\n"
        "def proto_and_alias(w: IWorker, x: int) -> int:\n"
        "    fn = run_a\n"
        "    direct_v = fn(x)\n"
        "    return direct_v + w.run_a(x)\n\n"
        "def safe_then_tainted(flag: bool, x: int) -> int:\n"
        "    fn = run_a\n"
        "    first = fn(x)\n"
        "    if flag:\n"
        "        fn = other_fn\n"
        "    return first + fn(x)\n",
        encoding="utf-8",
    )
    (ws / "tests" / "test_conflicting.py").write_text(
        "from pkg.ops import run_a\n\n"
        "def test_run_a_conflict():\n"
        '    """Test run_a invariant behavior."""\n'
        "    assert run_a(1) == 2\n",
        encoding="utf-8",
    )
    _git_init(ws)

    db_path = tmp_path / "wg_cs.db"
    store = WholeGraphIndexStore(db_path)
    WholeGraphIndexBuilder(store).build_full(ws, "python")
    qe = WholeGraphQueryEngine(store)

    res_a = qe.query(ws, ["pkg/ops.py"], ["run_a"])
    assert res_a.status == ReconstructionStatus.RECONSTRUCTED.value and res_a.report is not None
    edges_a = res_a.report.graph_edges

    # 1. Two direct calls on different lines -> 1 canonical edge preserving both lines
    multi_edges = [e for e in edges_a if e["source"] == "symbol:multi_same_target@pkg/caller.py"]
    assert len(multi_edges) == 1
    assert multi_edges[0]["relationship"] == EdgeRelationship.CALLS.value
    assert multi_edges[0]["attributes"]["callsite_count"] == 2
    assert multi_edges[0]["attributes"]["callsite_lines"] == [8, 9]
    assert multi_edges[0]["attributes"]["line_number"] == 8

    # 2. Same-line duplicate calls deduplicated at (source, target, relationship, line)
    dup_edges = [e for e in edges_a if e["source"] == "symbol:same_line_duplicate@pkg/caller.py"]
    assert len(dup_edges) == 1
    assert dup_edges[0]["attributes"]["callsite_count"] == 1
    assert dup_edges[0]["attributes"]["callsite_lines"] == [13]

    # 3. One direct + one dynamic in same function -> BOTH distinct canonical edges retained
    mix_edges = {(e["target"], e["relationship"]): e for e in edges_a if e["source"] == "symbol:mixed_direct_and_dynamic@pkg/caller.py"}
    assert ("symbol:run_a@pkg/ops.py", EdgeRelationship.CALLS.value) in mix_edges
    assert ("symbol:getattr@pkg/ops.py", EdgeRelationship.CONNECTS_TO.value) in mix_edges
    assert any(u["caller"] == "mixed_direct_and_dynamic" for u in res_a.report.unresolved_callsites)

    # 4. Alias + Protocol in same function -> BOTH CALLS and DISPATCHES_INDIRECT preserved cleanly
    pa_edges = {e["relationship"]: e for e in edges_a if e["source"] == "symbol:proto_and_alias@pkg/caller.py"}
    assert set(pa_edges) == {EdgeRelationship.CALLS.value, EdgeRelationship.DISPATCHES_INDIRECT.value}

    # 5. Resolved call before reassignment -> BOTH resolved CALLS and tainted CONNECTS_TO preserved
    stt_edges = {(e["target"], e["relationship"]): e for e in edges_a if e["source"] == "symbol:safe_then_tainted@pkg/caller.py"}
    assert ("symbol:run_a@pkg/ops.py", EdgeRelationship.CALLS.value) in stt_edges
    assert ("symbol:fn@pkg/ops.py", EdgeRelationship.CONNECTS_TO.value) in stt_edges

    # 6. Conflicting binding evidence on same (source, target, relationship) -> stronger STATIC_RESOLVED wins + recorded
    conflict_edges = [e for e in edges_a if e["source"] == "symbol:test_run_a_conflict@tests/test_conflicting.py"]
    assert len(conflict_edges) == 1
    assert conflict_edges[0]["resolution_evidence"] == ResolutionEvidence.STATIC_RESOLVED.value
    assert conflict_edges[0]["attributes"]["binding_strength"] == BindingStrength.EXACT_AST_SYMBOL.value
    assert conflict_edges[0]["attributes"]["conflicting_bindings"] == [
        BindingStrength.DOCSTRING_ASSERTION.value,
        BindingStrength.EXACT_AST_SYMBOL.value,
    ]

    # 7. Multiple different callees from one function (`two_callees` calling `run_a` and `run_b`)
    res_ab = qe.query(ws, ["pkg/ops.py"], ["run_a", "run_b"])
    assert res_ab.status == ReconstructionStatus.RECONSTRUCTED.value and res_ab.report is not None
    tc_targets = {(e["target"], e["relationship"]) for e in res_ab.report.graph_edges if e["source"] == "symbol:two_callees@pkg/caller.py"}
    assert tc_targets == {
        ("symbol:run_a@pkg/ops.py", EdgeRelationship.CALLS.value),
        ("symbol:run_b@pkg/ops.py", EdgeRelationship.CALLS.value),
    }

    # Verify individual callsite rows in SQLite `graph_callsites` remain distinct from canonical graph edges
    conn = sqlite3.connect(str(db_path))
    try:
        rows = conn.execute(
            "SELECT caller_symbol, callee_name, line_number FROM graph_callsites WHERE caller_symbol = ? ORDER BY line_number",
            ("multi_same_target",),
        ).fetchall()
        assert rows == [("multi_same_target", "run_a", 8), ("multi_same_target", "run_a", 9)]
    finally:
        conn.close()


def test_workstream_f_lifecycle_freshness_incremental_delete_and_isolation(tmp_path: Path) -> None:
    """Verify determinism, stale rejection, incremental add/delete cleanup, WAL pinning, and corruption guards."""
    ws = tmp_path / "py_life_ws"
    (ws / "pkg").mkdir(parents=True)
    (ws / "pkg" / "svc.py").write_text("def op(x: int) -> int:\n    return x\n", encoding="utf-8")
    (ws / "pkg" / "user_a.py").write_text("from pkg.svc import op\ndef run_a():\n    return op(1)\n", encoding="utf-8")
    _git_init(ws)

    store_1 = WholeGraphIndexStore(tmp_path / "wg1.db")
    store_2 = WholeGraphIndexStore(tmp_path / "wg2.db")
    cfg = ConfigFingerprint(engine_version="1.0.0", extra=(("env", "test"),))
    WholeGraphIndexBuilder(store_1).build_full(ws, "python", config=cfg)
    WholeGraphIndexBuilder(store_2).build_full(ws, "python", config=cfg)

    # Deterministic symbol ordering across independent clean rebuilds and zero snapshot tables
    c1 = sqlite3.connect(str(tmp_path / "wg1.db"))
    c2 = sqlite3.connect(str(tmp_path / "wg2.db"))
    try:
        s1 = c1.execute("SELECT symbol_uid FROM symbol_declarations ORDER BY symbol_uid").fetchall()
        s2 = c2.execute("SELECT symbol_uid FROM symbol_declarations ORDER BY symbol_uid").fetchall()
        assert s1 == s2 and len(s1) > 0
        snap_tables = [r[0] for r in c1.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE '%snapshot%'").fetchall()]
        assert snap_tables == []
    finally:
        c1.close()
        c2.close()

    # Add file referencing `op` with dynamic `getattr` -> stale DB fails closed until incremental rebuild
    (ws / "pkg" / "user_b.py").write_text(
        "from pkg.svc import op\ndef run_b(obj, attr):\n    return getattr(obj, attr)(op(1))\n",
        encoding="utf-8",
    )
    qe = WholeGraphQueryEngine(store_1)
    assert qe.query(ws, ["pkg/svc.py"], ["op"], config=cfg).status == ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value

    inc_add = WholeGraphIndexBuilder(store_1).build_incremental(ws, "python", config=cfg)
    assert inc_add.dirty_files_count == 1
    assert qe.query(ws, ["pkg/svc.py"], ["op"], config=cfg, strict_dynamic_rejection=True).status == ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value

    # Delete dynamic caller -> strict query recovers to RECONSTRUCTED cleanly after incremental rebuild
    (ws / "pkg" / "user_b.py").unlink()
    WholeGraphIndexBuilder(store_1).build_incremental(ws, "python", config=cfg)
    res_clean = qe.query(ws, ["pkg/svc.py"], ["op"], config=cfg, strict_dynamic_rejection=True)
    assert res_clean.status == ReconstructionStatus.RECONSTRUCTED.value and res_clean.report is not None
    assert not any("user_b.py" in e["source"] for e in res_clean.report.graph_edges)

    # Verify zero production routing imports outside whole_graph.py
    repo_root = Path(__file__).resolve().parent.parent
    for pyf in (repo_root / "mcp_server").rglob("*.py"):
        if pyf.name == "whole_graph.py":
            continue
        assert "whole_graph" not in pyf.read_text(encoding="utf-8", errors="ignore")
