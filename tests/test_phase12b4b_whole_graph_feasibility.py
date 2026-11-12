"""Phase 12B.4b Isolated Whole-Graph Extraction & Unqueried Query Parity Tests."""
from __future__ import annotations

import asyncio
from pathlib import Path
import sqlite3
import subprocess

import pytest

from mcp_server.impact.engine import UnifiedImpactEngine
from mcp_server.impact.models import UnifiedImpactQuery
from mcp_server.impact.providers.code import CodeImpactProvider, _AST_CACHE
from mcp_server.semantic_index import ConfigFingerprint, ReconstructionStatus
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


def _assert_exact_parity(cold, wg_res) -> None:
    assert wg_res.status == ReconstructionStatus.RECONSTRUCTED.value, wg_res.reason
    assert wg_res.reconstructed_from == "WHOLE_GRAPH_RELATIONAL"
    assert not wg_res.fallback_executed
    wg = wg_res.report
    assert wg is not None
    assert wg.answerability == cold.answerability
    assert wg.truncated == cold.truncated
    assert wg.unresolved_callsites == cold.unresolved_callsites
    assert wg.risk_score == cold.risk_score
    assert wg.risk_level == cold.risk_level

    c_edges = {(e["source"], e["target"], e["relationship"]): e for e in cold.graph_edges}
    w_edges = {(e["source"], e["target"], e["relationship"]): e for e in wg.graph_edges}
    assert set(c_edges) == set(w_edges), f"miss={set(c_edges)-set(w_edges)} extra={set(w_edges)-set(c_edges)}"
    for k in c_edges:
        for fld in ("classification", "tier", "severity", "confidence", "resolution_evidence", "is_conditional"):
            assert c_edges[k].get(fld) == w_edges[k].get(fld), f"diff on {k}.{fld}: {c_edges[k].get(fld)} vs {w_edges[k].get(fld)}"
        assert c_edges[k].get("attributes", {}).get("line_number") == w_edges[k].get("attributes", {}).get("line_number")

    for field in ("direct_callers", "tests_affected", "heuristic_candidates", "invariant_tests"):
        assert sorted(set(cold.impacted_code.get(field, []))) == sorted(set(wg.impacted_code.get(field, [])))


def _assert_versioned_parity(
    cold,
    wg_res,
    *,
    expected_legacy_cold_only_edges: set[tuple[str, str, str]] = frozenset(),
    expected_source_wg_only_edges: set[tuple[str, str, str]] = frozenset(),
    expected_legacy_cold_only_direct: set[str] = frozenset(),
    expected_source_wg_only_direct: set[str] = frozenset(),
    expected_legacy_cold_only_tests: set[str] = frozenset(),
) -> None:
    """Enforce Phase 12C.3 versioned parity contract: legacy cold behavior, source-grounded WG behavior, and shared invariants."""
    assert wg_res.status == ReconstructionStatus.RECONSTRUCTED.value, wg_res.reason
    assert wg_res.reconstructed_from == "WHOLE_GRAPH_RELATIONAL"
    assert not wg_res.fallback_executed
    wg = wg_res.report
    assert wg is not None

    # Shared structural invariants must remain identical
    assert wg.answerability == cold.answerability
    assert wg.truncated == cold.truncated
    assert wg.unresolved_callsites == cold.unresolved_callsites

    c_edges = {(e["source"], e["target"], e["relationship"]): e for e in cold.graph_edges}
    w_edges = {(e["source"], e["target"], e["relationship"]): e for e in wg.graph_edges}

    # Verify both exact legacy cold divergences AND exact source-grounded WG improvements
    assert set(c_edges) - set(w_edges) == expected_legacy_cold_only_edges
    assert set(w_edges) - set(c_edges) == expected_source_wg_only_edges

    # All shared edges must preserve exact field-level parity
    for k in set(c_edges) & set(w_edges):
        for fld in ("classification", "tier", "severity", "confidence", "resolution_evidence", "is_conditional"):
            assert c_edges[k].get(fld) == w_edges[k].get(fld), f"diff on {k}.{fld}: {c_edges[k].get(fld)} vs {w_edges[k].get(fld)}"
        assert c_edges[k].get("attributes", {}).get("line_number") == w_edges[k].get("attributes", {}).get("line_number")

    c_dir = set(cold.impacted_code.get("direct_callers", []))
    w_dir = set(wg.impacted_code.get("direct_callers", []))
    assert c_dir - w_dir == expected_legacy_cold_only_direct
    assert w_dir - c_dir == expected_source_wg_only_direct

    c_tst = set(cold.impacted_code.get("tests_affected", []))
    w_tst = set(wg.impacted_code.get("tests_affected", []))
    assert c_tst - w_tst == expected_legacy_cold_only_tests
    assert w_tst - c_tst == set()

    for field in ("heuristic_candidates", "invariant_tests"):
        assert sorted(set(cold.impacted_code.get(field, []))) == sorted(set(wg.impacted_code.get(field, [])))


def test_python_multifile_whole_graph_unqueried_parity_and_incremental(tmp_path: Path) -> None:
    _AST_CACHE.clear()
    ws = tmp_path / "py_ws"
    (ws / "pkg").mkdir(parents=True)
    (ws / "tests").mkdir(parents=True)
    (ws / "pkg" / "__init__.py").write_text("from .service import BillingService, charge\n", encoding="utf-8")
    (ws / "pkg" / "service.py").write_text(
        "from typing import Protocol\n\n"
        "class IPaymentGateway(Protocol):\n"
        "    def settle(self, amt: int) -> int: ...\n\n"
        "class BillingService:\n"
        "    def settle(self, amt: int) -> int:\n"
        "        return amt + 1\n\n"
        "def charge(amt: int) -> int:\n"
        "    return amt * 2\n",
        encoding="utf-8",
    )
    (ws / "pkg" / "worker.py").write_text(
        "from pkg.service import charge as run_charge, IPaymentGateway\n\n"
        "def run_job(x: int) -> int:\n"
        "    return run_charge(x)\n\n"
        "def process_proto(gw: IPaymentGateway, amt: int) -> int:\n"
        "    return gw.settle(amt)\n",
        encoding="utf-8",
    )
    (ws / "pkg" / "unrelated.py").write_text(
        "class AuditLogger:\n"
        "    def emit(self) -> None:\n"
        "        pass\n",
        encoding="utf-8",
    )
    (ws / "tests" / "test_billing.py").write_text(
        "from pkg.service import charge\n\n"
        "def test_charge():\n"
        "    assert charge(3) == 6\n\n"
        "def test_never_calls_charge(mock_obj):\n"
        '    """Read-only path must never call charge."""\n'
        "    mock_obj.charge.assert_not_called()\n",
        encoding="utf-8",
    )
    _git_init(ws)

    db_path = tmp_path / "py_wg.db"
    store = WholeGraphIndexStore(db_path)
    metrics = WholeGraphIndexBuilder(store).build_full(ws, "python")
    assert metrics.source_files_count == 5
    assert metrics.semantic_scans_count == 5

    # Verify zero shadow_query_snapshots table and proper schema version
    conn = sqlite3.connect(str(db_path))
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert "shadow_query_snapshots" not in tables
        ver = conn.execute("SELECT value FROM schema_info WHERE key='schema_version'").fetchone()[0]
        assert ver == WHOLE_GRAPH_SCHEMA_VERSION
    finally:
        conn.close()

    q_eng = WholeGraphQueryEngine(store)
    _py_charge_legacy_edges = {
        ("symbol:pkg/__init__.py@pkg/__init__.py", "symbol:charge@pkg/service.py", "calls"),
        ("symbol:pkg/worker.py@pkg/worker.py", "symbol:charge@pkg/service.py", "calls"),
        ("symbol:tests/test_billing.py@tests/test_billing.py", "symbol:charge@pkg/service.py", "covers_test"),
    }
    for tgt_file, tgt_sym in [("pkg/service.py", "charge"), ("pkg/service.py", "settle")]:
        _AST_CACHE.clear()
        cold = asyncio.run(
            UnifiedImpactEngine(providers=[CodeImpactProvider()]).analyze(
                UnifiedImpactQuery(workspace_root=str(ws), files=[tgt_file], symbols=[tgt_sym], include_docs=False, include_db=False, include_topology=False)
            )
        )
        wg_res = q_eng.query(ws, [tgt_file], [tgt_sym])
        if tgt_sym == "charge":
            # A. Legacy cold emits bogus AST import-as-call edges on charge;
            # B. Phase 12C.3 WG removes those false calls while retaining exposes_package & executable calls;
            # C. All shared edges & invariants match cold field-by-field.
            _assert_versioned_parity(
                cold,
                wg_res,
                expected_legacy_cold_only_edges=_py_charge_legacy_edges,
                expected_legacy_cold_only_direct={"pkg/__init__.py::pkg/__init__.py", "pkg/worker.py::pkg/worker.py"},
                expected_legacy_cold_only_tests={"tests/test_billing.py::tests/test_billing.py"},
            )
            assert wg_res.report is not None
            assert wg_res.report.impacted_code["direct_callers"] == ["pkg/worker.py::run_job"]
            assert any(
                e["source"] == "file:pkg/__init__.py" and e["relationship"] == "exposes_package"
                for e in wg_res.report.graph_edges
            )
        else:
            _assert_exact_parity(cold, wg_res)

    # Single-file edit triggers selective incremental rebuild + retains versioned parity
    (ws / "pkg" / "worker.py").write_text(
        "from pkg.service import charge\n\n"
        "def run_job(x: int) -> int:\n"
        "    return charge(x)\n\n"
        "def run_batch(y: int) -> int:\n"
        "    return charge(y)\n",
        encoding="utf-8",
    )
    # Fail closed before rebuild
    stale = q_eng.query(ws, ["pkg/service.py"], ["charge"])
    assert stale.status == ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value

    inc_m = WholeGraphIndexBuilder(store).build_incremental(ws, "python")
    assert inc_m.mode == "incremental"
    assert inc_m.dirty_files_count == 1  # Only worker.py rebuilt (nothing imports worker.py)
    assert inc_m.reused_files_count == 4

    cold_after = asyncio.run(
        UnifiedImpactEngine(providers=[CodeImpactProvider()]).analyze(
            UnifiedImpactQuery(workspace_root=str(ws), files=["pkg/service.py"], symbols=["charge"], include_docs=False, include_db=False, include_topology=False)
        )
    )
    wg_after = q_eng.query(ws, ["pkg/service.py"], ["charge"])
    _assert_versioned_parity(
        cold_after,
        wg_after,
        expected_legacy_cold_only_edges=_py_charge_legacy_edges,
        expected_legacy_cold_only_direct={"pkg/__init__.py::pkg/__init__.py", "pkg/worker.py::pkg/worker.py"},
        expected_legacy_cold_only_tests={"tests/test_billing.py::tests/test_billing.py"},
    )
    assert wg_after.report is not None
    assert sorted(wg_after.report.impacted_code["direct_callers"]) == ["pkg/worker.py::run_batch", "pkg/worker.py::run_job"]


def test_typescript_and_cpp_whole_graph_unqueried_parity_and_boundaries(tmp_path: Path) -> None:
    _AST_CACHE.clear()
    # 1. TypeScript multi-file repo (concrete, interface dispatch, barrel export, conditional fallback, unrelated negative control)
    ts_ws = tmp_path / "ts_ws"
    (ts_ws / "src").mkdir(parents=True)
    (ts_ws / "src" / "OrderService.ts").write_text(
        "export interface IOrderService {\n"
        "    submit(id: string): boolean;\n"
        "}\n"
        "export class OrderService implements IOrderService {\n"
        "    submit(id: string): boolean { return true; }\n"
        "    cancel(id: string): void {}\n"
        "}\n",
        encoding="utf-8",
    )
    (ts_ws / "src" / "index.ts").write_text("export { OrderService } from './OrderService';\n", encoding="utf-8")
    (ts_ws / "src" / "Handler.ts").write_text(
        "import { OrderService, IOrderService } from './OrderService';\n"
        "export class Handler {\n"
        "    private svc: OrderService;\n"
        "    constructor(svc: OrderService) { this.svc = svc; }\n"
        "    handle(id: string): boolean { return this.svc.submit(id); }\n"
        "}\n"
        "export function dispatchIface(iface: IOrderService, id: string): boolean {\n"
        "    return iface.submit(id);\n"
        "}\n",
        encoding="utf-8",
    )
    _git_init(ts_ws)

    ts_store = WholeGraphIndexStore(tmp_path / "ts_wg.db")
    ts_m = WholeGraphIndexBuilder(ts_store).build_full(ts_ws, "typescript")
    assert ts_m.source_files_count == 3
    assert ts_m.semantic_scans_count == 3
    ts_eng = WholeGraphQueryEngine(ts_store)

    for sym in ("submit", "cancel"):
        cold = asyncio.run(
            UnifiedImpactEngine(providers=[CodeImpactProvider()]).analyze(
                UnifiedImpactQuery(workspace_root=str(ts_ws), files=["src/OrderService.ts"], symbols=[sym], include_docs=False, include_db=False, include_topology=False)
            )
        )
        _assert_exact_parity(cold, ts_eng.query(ts_ws, ["src/OrderService.ts"], [sym]))

    # 2. C++ multi-file repo (concrete method, test caller, conditional branch, header alias)
    cpp_ws = tmp_path / "cpp_ws"
    (cpp_ws / "include").mkdir(parents=True)
    (cpp_ws / "test").mkdir(parents=True)
    (cpp_ws / "include" / "Engine.hpp").write_text(
        "namespace app {\n"
        "class Engine {\n"
        "public:\n"
        "    int compute(int x) { return x + 1; }\n"
        "    void reset() {}\n"
        "};\n"
        "}\n",
        encoding="utf-8",
    )
    (cpp_ws / "test" / "engine_test.cpp").write_text(
        "#include \"../include/Engine.hpp\"\n"
        "int run_check() {\n"
        "    app::Engine eng;\n"
        "    return eng.compute(41);\n"
        "}\n",
        encoding="utf-8",
    )
    _git_init(cpp_ws)

    cpp_store = WholeGraphIndexStore(tmp_path / "cpp_wg.db")
    cpp_m = WholeGraphIndexBuilder(cpp_store).build_full(cpp_ws, "cpp")
    assert cpp_m.source_files_count == 2
    assert cpp_m.semantic_scans_count == 2
    cpp_eng = WholeGraphQueryEngine(cpp_store)

    for sym in ("compute", "reset"):
        cold = asyncio.run(
            UnifiedImpactEngine(providers=[CodeImpactProvider()]).analyze(
                UnifiedImpactQuery(workspace_root=str(cpp_ws), files=["include/Engine.hpp"], symbols=[sym], include_docs=False, include_db=False, include_topology=False)
            )
        )
        _assert_exact_parity(cold, cpp_eng.query(cpp_ws, ["include/Engine.hpp"], [sym]))

    # Fail-closed checks: config change, missing coverage, truncated flag, argument_filter
    assert cpp_eng.query(cpp_ws, ["include/Engine.hpp"], ["compute"], config=ConfigFingerprint(build_flags=("O3",))).status == ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value
    assert cpp_eng.query(cpp_ws, ["include/Engine.hpp"], ["compute"], argument_filter="foo").status == ReconstructionStatus.REJECTED_UNSUPPORTED.value

    conn = sqlite3.connect(str(tmp_path / "cpp_wg.db"))
    try:
        conn.execute("UPDATE index_coverage SET is_truncated = 1")
        conn.commit()
    finally:
        conn.close()
    assert cpp_eng.query(cpp_ws, ["include/Engine.hpp"], ["compute"]).reason == "INDEX_GENERATION_TRUNCATED"

    conn = sqlite3.connect(str(tmp_path / "cpp_wg.db"))
    try:
        conn.execute("DELETE FROM index_coverage")
        conn.commit()
    finally:
        conn.close()
    assert cpp_eng.query(cpp_ws, ["include/Engine.hpp"], ["compute"]).status == ReconstructionStatus.REJECTED_CORRUPT_INDEX.value


def test_real_repo_unqueried_smoke_and_production_flag_isolation(tmp_path: Path) -> None:
    """Verify genuinely unqueried real-repo targets and strict dynamic fail-closed rejection."""
    repo_root = Path(__file__).resolve().parent.parent
    click_dir = repo_root / "external_eval" / "click_repo"
    zod_dir = repo_root / "external_eval" / "zod_repo"
    fmt_dir = repo_root / "external_eval" / "fmt_repo"
    if not (click_dir.is_dir() and zod_dir.is_dir() and fmt_dir.is_dir()):
        pytest.skip("Pinned external_eval repositories not present")

    # Python (pallets/click): clean target passes parity; core.py::invoke fails closed under strict dynamic guard
    py_store = WholeGraphIndexStore(tmp_path / "click_wg.db")
    WholeGraphIndexBuilder(py_store).build_full(click_dir, "python")
    py_eng = WholeGraphQueryEngine(py_store)
    cold_alias = asyncio.run(
        UnifiedImpactEngine(providers=[CodeImpactProvider()]).analyze(
            UnifiedImpactQuery(workspace_root=str(click_dir), files=["examples/aliases/aliases.py"], symbols=["add_alias"], include_docs=False, include_db=False, include_topology=False)
        )
    )
    _assert_exact_parity(cold_alias, py_eng.query(click_dir, ["examples/aliases/aliases.py"], ["add_alias"]))
    dyn_strict = py_eng.query(click_dir, ["src/click/core.py"], ["invoke"], strict_dynamic_rejection=True)
    assert dyn_strict.status == ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value
    assert "DYNAMIC_DISPATCH_GAP_BOUNDARY" in dyn_strict.reason

    # TypeScript (colinhacks/zod): secondary unqueried target `safeParse` recovers 3 same-file `this.safeParse()` callers omitted by legacy cold
    ts_store = WholeGraphIndexStore(tmp_path / "zod_wg.db")
    WholeGraphIndexBuilder(ts_store).build_full(zod_dir, "typescript")
    cold_safe = asyncio.run(
        UnifiedImpactEngine(providers=[CodeImpactProvider()]).analyze(
            UnifiedImpactQuery(workspace_root=str(zod_dir), files=["src/types.ts"], symbols=["safeParse"], include_docs=False, include_db=False, include_topology=False)
        )
    )
    wg_safe = WholeGraphQueryEngine(ts_store).query(zod_dir, ["src/types.ts"], ["safeParse"])
    expected_zod_same_file_edges = {
        ("symbol:ZodType::parse@src/types.ts", "symbol:ZodType::safeParse@src/types.ts", "calls"),
        ("symbol:ZodType::isOptional@src/types.ts", "symbol:ZodType::safeParse@src/types.ts", "calls"),
        ("symbol:ZodType::isNullable@src/types.ts", "symbol:ZodType::safeParse@src/types.ts", "calls"),
    }
    _assert_versioned_parity(
        cold_safe,
        wg_safe,
        expected_source_wg_only_edges=expected_zod_same_file_edges,
        expected_source_wg_only_direct={
            "src/types.ts::ZodType::isNullable",
            "src/types.ts::ZodType::isOptional",
            "src/types.ts::ZodType::parse",
        },
    )
    assert cold_safe.impacted_code["direct_callers"] == []
    assert wg_safe.report is not None
    for e in wg_safe.report.graph_edges:
        if (e["source"], e["target"], e["relationship"]) in expected_zod_same_file_edges:
            assert e["confidence"] == 1.0 and e["resolution_evidence"] == "STATIC_RESOLVED"

    # C++ (fmtlib/fmt): secondary unqueried target `print` eliminates 2 bogus FMT_ENABLE_IF edges & promotes unconditional header println callers
    cpp_store = WholeGraphIndexStore(tmp_path / "fmt_wg.db")
    WholeGraphIndexBuilder(cpp_store).build_full(fmt_dir, "cpp")
    cold_print = asyncio.run(
        UnifiedImpactEngine(providers=[CodeImpactProvider()]).analyze(
            UnifiedImpactQuery(workspace_root=str(fmt_dir), files=["include/fmt/core.h"], symbols=["print"], include_docs=False, include_db=False, include_topology=False)
        )
    )
    wg_print = WholeGraphQueryEngine(cpp_store).query(fmt_dir, ["include/fmt/core.h"], ["print"])
    assert wg_print.status == ReconstructionStatus.RECONSTRUCTED.value
    assert wg_print.reconstructed_from == "WHOLE_GRAPH_RELATIONAL"
    assert not wg_print.fallback_executed
    assert wg_print.report is not None
    assert wg_print.report.answerability == cold_print.answerability
    assert wg_print.report.unresolved_callsites == cold_print.unresolved_callsites
    # Legacy cold had 2 bogus FMT_ENABLE_IF edges & 0 direct_callers (blocked by header include-guard is_conditional)
    c_print_edges = {(e["source"], e["target"], e["relationship"]): e for e in cold_print.graph_edges}
    w_print_edges = {(e["source"], e["target"], e["relationship"]): e for e in wg_print.report.graph_edges}
    assert set(c_print_edges) - set(w_print_edges) == {
        ("symbol:FMT_ENABLE_IF@include/fmt/color.h", "symbol:fmt::print@include/fmt/core.h", "calls"),
        ("symbol:FMT_ENABLE_IF@include/fmt/compile.h", "symbol:fmt::print@include/fmt/core.h", "calls"),
    }
    assert set(w_print_edges) - set(c_print_edges) == {
        ("symbol:TEST@test/compile-fp-test.cc", "symbol:fmt::print@include/fmt/core.h", "covers_test"),
        ("symbol:get_locale@test/util.cc", "symbol:fmt::print@include/fmt/core.h", "calls"),
        ("symbol:main@test/add-subdirectory-test/main.cc", "symbol:fmt::print@include/fmt/core.h", "covers_test"),
        ("symbol:main@test/find-package-test/main.cc", "symbol:fmt::print@include/fmt/core.h", "covers_test"),
    }
    assert cold_print.impacted_code["direct_callers"] == []
    assert sorted(wg_print.report.impacted_code["direct_callers"]) == [
        "include/fmt/core.h::println",
        "include/fmt/ostream.h::println",
        "include/fmt/xchar.h::println",
        "test/util.cc::get_locale",
    ]
    assert sorted(wg_print.report.impacted_code["tests_affected"]) == sorted(
        set(cold_print.impacted_code["tests_affected"])
        | {
            "test/add-subdirectory-test/main.cc::main",
            "test/compile-fp-test.cc::TEST",
            "test/find-package-test/main.cc::main",
        }
    )

