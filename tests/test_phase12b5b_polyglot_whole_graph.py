"""Phase 12B.5b — Batch 1 Polyglot Whole-Graph Tests (`Rust`, `Go`, `JavaScript`).

Verifies:
- Workstream D: Unseen-query field-level parity across pinned real repos (`anyhow`, `cobra`, `express`),
  Phase 11 / Transfer / Val / Holdout / Blind fixtures, zero target-specific production scans during
  build/query, zero `shadow_query_snapshots` tables, negative controls, missing/ambiguous targets.
- Workstream E: Incremental single-file edits, cross-file semantic dependency invalidation, deleted &
  renamed files, config changes, stale snapshots, corrupt DB/coverage, interrupted builds, and
  concurrent pinned WAL readers.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from mcp_server.impact.engine import UnifiedImpactEngine
from mcp_server.impact.models import EdgeRelationship, UnifiedImpactQuery
from mcp_server.impact.providers.code import CodeImpactProvider, _AST_CACHE
from mcp_server.semantic_index import ConfigFingerprint, ReconstructionStatus
from mcp_server.semantic_index.whole_graph import (
    SUPPORTED_WG_LANGUAGES,
    WholeGraphIndexBuilder,
    WholeGraphIndexStore,
    WholeGraphQueryEngine,
    discover_language_files,
)

PI_LITE_ROOT = Path(__file__).resolve().parent.parent


def _git_init(ws: Path) -> None:
    subprocess.run(["git", "init"], cwd=ws, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "wgtest@example.com"], cwd=ws, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "WG Test"], cwd=ws, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=ws, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "base"], cwd=ws, capture_output=True, check=True)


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
    assert wg_rep.impacted_code["direct_callers"] == cold_rep.impacted_code["direct_callers"]
    assert wg_rep.impacted_code["tests_affected"] == cold_rep.impacted_code["tests_affected"]
    assert wg_rep.impacted_code["heuristic_candidates"] == cold_rep.impacted_code["heuristic_candidates"]

    c_map = {(e["source"], e["target"], e["relationship"]): e for e in cold_rep.graph_edges}
    w_map = {(e["source"], e["target"], e["relationship"]): e for e in wg_rep.graph_edges}
    assert set(c_map) == set(w_map), f"miss={set(c_map) - set(w_map)} extra={set(w_map) - set(c_map)}"
    for k in c_map:
        ce, we = c_map[k], w_map[k]
        for fld in ("relationship", "tier", "resolution_evidence", "confidence", "classification"):
            assert ce.get(fld) == we.get(fld), f"{k}.{fld}: {ce.get(fld)} != {we.get(fld)}"
        assert ce.get("attributes", {}).get("binding_strength") == we.get("attributes", {}).get("binding_strength"), (
            f"{k}.binding_strength: {ce.get('attributes', {}).get('binding_strength')} != {we.get('attributes', {}).get('binding_strength')}"
        )
        assert ce.get("attributes", {}).get("line_number") == we.get("attributes", {}).get("line_number"), (
            f"{k}.line_number: {ce.get('attributes', {}).get('line_number')} != {we.get('attributes', {}).get('line_number')}"
        )


# Explicit Phase 12C.3 versioned parity exceptions for Batch 1 targets where cold still
# omits source-verified bare package calls (Go) or property/this callers (JS).
# All other 22/24 Batch 1 queries must still pass untouched `_assert_zero_field_diffs`.
PHASE12C3_VERSIONED_DIVERGENCES: dict[tuple[str, str, str, str], str] = {
    ("go", "external_eval/cobra_repo", "args.go", "ExactArgs"): "go_bare_pkg_calls_12c3",
    ("javascript", "external_eval/express_repo", "lib/application.js", "lazyrouter"): "js_property_this_12c3",
    # Phase 12C.6B fixed cold `rust.py` package exposure precision (`whole_graph.py` intentionally unchanged).
    ("rust", "external_eval/anyhow_repo", "src/error.rs", "msg"): "rust_pkg_precision_12c6b",
    ("rust", "external_eval/anyhow_repo", "src/chain.rs", "new"): "rust_pkg_precision_12c6b",
}


def _assert_versioned_polyglot_parity(
    lang: str,
    fixture_rel: str,
    target_file: str,
    target_sym: str,
    cold_rep: object,
    wg_rep: object,
) -> None:
    key = (lang, fixture_rel, target_file, target_sym)
    exc = PHASE12C3_VERSIONED_DIVERGENCES.get(key)
    if exc is None:
        _assert_zero_field_diffs(cold_rep, wg_rep)
        return

    if exc == "rust_pkg_precision_12c6b":
        # Shared non-package parity holds completely; cold eliminates false `Box@src/error.rs` and `Chain@src/chain.rs` WG exposures.
        expected_wg_false_pkg = {
            "src/error.rs": {("file:src/lib.rs", "symbol:Box@src/error.rs", "exposes_package")},
            "src/chain.rs": {("file:src/lib.rs", "symbol:Chain@src/chain.rs", "exposes_package")},
        }[target_file]
        assert wg_rep.answerability == cold_rep.answerability
        assert wg_rep.unresolved_callsites == cold_rep.unresolved_callsites
        assert wg_rep.impacted_code["direct_callers"] == cold_rep.impacted_code["direct_callers"]
        assert wg_rep.impacted_code["tests_affected"] == cold_rep.impacted_code["tests_affected"]
        assert wg_rep.impacted_code["heuristic_candidates"] == cold_rep.impacted_code["heuristic_candidates"]
        c_map = {(e["source"], e["target"], e["relationship"]): e for e in cold_rep.graph_edges}
        w_map = {(e["source"], e["target"], e["relationship"]): e for e in wg_rep.graph_edges}
        assert set(w_map) - set(c_map) == expected_wg_false_pkg
        assert set(c_map) - set(w_map) == set()
        for k, ce in c_map.items():
            we = w_map[k]
            for fld in ("relationship", "tier", "resolution_evidence", "confidence", "classification"):
                assert ce.get(fld) == we.get(fld)
            assert ce.get("attributes", {}).get("line_number") == we.get("attributes", {}).get("line_number")
        return

    # Shared structural invariants always hold
    assert wg_rep.answerability == cold_rep.answerability
    assert wg_rep.unresolved_callsites == cold_rep.unresolved_callsites
    c_map = {(e["source"], e["target"], e["relationship"]): e for e in cold_rep.graph_edges}
    w_map = {(e["source"], e["target"], e["relationship"]): e for e in wg_rep.graph_edges}
    assert set(c_map).issubset(set(w_map))
    for k in c_map:
        ce, we = c_map[k], w_map[k]
        for fld in ("relationship", "tier", "resolution_evidence", "confidence", "classification"):
            assert ce.get(fld) == we.get(fld)
        assert ce.get("attributes", {}).get("line_number") == we.get("attributes", {}).get("line_number")

    if exc == "go_bare_pkg_calls_12c3":
        # A. Legacy cold omits bare package calls in args.go/args_test.go/command_test.go
        assert cold_rep.impacted_code["direct_callers"] == []
        assert cold_rep.impacted_code["tests_affected"] == []
        assert cold_rep.graph_edges == []
        # B. Source-grounded WG recovers ExactValidArgs (args.go:130) + all 16 test callers
        assert wg_rep.impacted_code["direct_callers"] == ["args.go::ExactValidArgs"]
        assert len(wg_rep.impacted_code["tests_affected"]) == 16
        assert len(w_map) == 17
        assert w_map[("symbol:ExactValidArgs@args.go", "symbol:ExactArgs@args.go", "calls")]["attributes"]["line_number"] == 130
        assert all(
            e["confidence"] == 1.0 and e["resolution_evidence"] == "STATIC_RESOLVED"
            for e in wg_rep.graph_edges
        )
    elif exc == "js_property_this_12c3":
        # A. Legacy cold omits this.lazyrouter() inside app property assignments
        assert cold_rep.impacted_code["direct_callers"] == []
        assert cold_rep.impacted_code["tests_affected"] == []
        assert wg_rep.impacted_code["tests_affected"] == cold_rep.impacted_code["tests_affected"]
        # B. Source-grounded WG recovers 4 static `app.*` callers + L496 ambiguous callback
        assert wg_rep.impacted_code["direct_callers"] == [
            "lib/application.js::app::all",
            "lib/application.js::app::param",
            "lib/application.js::app::route",
            "lib/application.js::app::use",
        ]
        expected_new = {
            ("symbol:app::use@lib/application.js", "symbol:app::lazyrouter@lib/application.js", "calls"),
            ("symbol:app::route@lib/application.js", "symbol:app::lazyrouter@lib/application.js", "calls"),
            ("symbol:app::param@lib/application.js", "symbol:app::lazyrouter@lib/application.js", "calls"),
            ("symbol:app::all@lib/application.js", "symbol:app::lazyrouter@lib/application.js", "calls"),
            ("symbol:anonymous@lib/application.js", "symbol:app::lazyrouter@lib/application.js", "connects_to"),
        }
        assert set(w_map) - set(c_map) == expected_new
        for src in ("symbol:app::use@lib/application.js", "symbol:app::route@lib/application.js", "symbol:app::param@lib/application.js", "symbol:app::all@lib/application.js"):
            e = w_map[(src, "symbol:app::lazyrouter@lib/application.js", "calls")]
            assert e["confidence"] == 1.0 and e["resolution_evidence"] == "STATIC_RESOLVED"
        amb = w_map[("symbol:anonymous@lib/application.js", "symbol:app::lazyrouter@lib/application.js", "connects_to")]
        assert amb["confidence"] == 0.45 and amb["classification"] == "unresolved_receiver_candidate" and amb["attributes"]["line_number"] == 496


def test_supported_languages_and_no_production_imports() -> None:
    """Batch 1 enables Python/TS/C++/Rust/Go/JS while keeping production routing untouched."""
    for lang in ("python", "typescript", "cpp", "rust", "go", "javascript"):
        assert lang in SUPPORTED_WG_LANGUAGES
    for deferred in ("java", "csharp", "php", "kotlin", "dart"):
        assert deferred not in SUPPORTED_WG_LANGUAGES

    for prod_dir in (PI_LITE_ROOT / "mcp_server" / "impact",):
        for pyf in prod_dir.rglob("*.py"):
            assert "whole_graph" not in pyf.read_text(encoding="utf-8", errors="ignore"), pyf
    for root_mod in (PI_LITE_ROOT / "mcp_server" / "server.py", PI_LITE_ROOT / "mcp_server" / "cbm_sqlite.py"):
        if root_mod.is_file():
            assert "whole_graph" not in root_mod.read_text(encoding="utf-8", errors="ignore"), root_mod


@pytest.mark.parametrize(
    ("lang", "fixture_rel", "queries"),
    [
        (
            "rust",
            "external_eval/anyhow_repo",
            [("src/error.rs", "msg"), ("src/chain.rs", "new")],
        ),
        (
            "rust",
            "tests/fixtures/phase11/rust",
            [("src/order_service.rs", "process_order")],
        ),
        (
            "rust",
            "tests/fixtures/phase11_transfer/rust",
            [("src/inventory_service.rs", "reserve_stock")],
        ),
        (
            "rust",
            "tests/fixtures/phase11_semantic_holdout/rust",
            [("src/sinks/kafka.rs", "dispatch_event")],
        ),
        (
            "go",
            "external_eval/cobra_repo",
            [("command.go", "ExecuteC"), ("command.go", "Execute"), ("args.go", "ExactArgs")],
        ),
        (
            "go",
            "tests/fixtures/phase11/go",
            [("pkg/orders/service.go", "ProcessOrder")],
        ),
        (
            "go",
            "tests/fixtures/phase11_transfer/go",
            [("pkg/inventory/service.go", "ReserveStock")],
        ),
        (
            "go",
            "tests/fixtures/phase11_val/go",
            [("pkg/stream/sink.go", "PublishEvent")],
        ),
        (
            "go",
            "tests/fixtures/phase11_semantic_holdout/go",
            [("pkg/engine/docstore.go", "WriteBlock"), ("pkg/engine/interfaces.go", "WriteBlock")],
        ),
        (
            "go",
            "tests/fixtures/phase11_blind_generalization/go",
            [("pkg/exporter/prometheus.go", "ExportMetric")],
        ),
        (
            "javascript",
            "external_eval/express_repo",
            [("lib/router/index.js", "handle"), ("lib/application.js", "lazyrouter"), ("lib/application.js", "use")],
        ),
        (
            "javascript",
            "tests/fixtures/phase11/javascript",
            [("src/orderService.js", "processOrder")],
        ),
        (
            "javascript",
            "tests/fixtures/phase11_transfer/javascript",
            [("src/inventoryService.js", "reserveStock")],
        ),
        (
            "javascript",
            "tests/fixtures/phase11_semantic_holdout/javascript",
            [("src/transports/emailTransport.js", "dispatchNotification")],
        ),
        (
            "javascript",
            "tests/fixtures/phase11_blind_generalization/javascript",
            [("src/client.js", "executeQuery")],
        ),
    ],
)
def test_workstream_d_polyglot_unqueried_field_parity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    lang: str,
    fixture_rel: str,
    queries: list[tuple[str, str]],
) -> None:
    """Verify 1-pass whole-graph build + zero-diff unqueried reconstruction across Rust, Go, JavaScript."""
    ws = PI_LITE_ROOT / fixture_rel
    if not ws.is_dir():
        pytest.skip(f"Fixture repository not found: {ws}")

    store = WholeGraphIndexStore(tmp_path / "wg.db")
    with monkeypatch.context() as mp:
        mp.setattr(
            "mcp_server.semantic_index.shadow._execute_production_query",
            lambda *a, **k: (_ for _ in ()).throw(AssertionError("Production query banned during WG build")),
        )
        bm = WholeGraphIndexBuilder(store).build_full(ws, lang)

    assert bm.target_specific_production_scans_count == 0
    assert bm.source_files_count == len(discover_language_files(ws, lang))
    assert bm.semantic_scans_count == bm.source_files_count

    with sqlite3.connect(store.db_path) as conn:
        snap_tbl = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='shadow_query_snapshots'"
        ).fetchall()
        assert snap_tbl == []

    q_eng = WholeGraphQueryEngine(store)
    for target_file, target_sym in queries:
        cold = _cold(ws, target_file, [target_sym])
        with monkeypatch.context() as mp:
            mp.setattr(
                "mcp_server.semantic_index.shadow._execute_production_query",
                lambda *a, **k: (_ for _ in ()).throw(AssertionError("Production query banned during WG query")),
            )
            wg_res = q_eng.query(ws, [target_file], [target_sym])
        assert wg_res.status == ReconstructionStatus.RECONSTRUCTED.value
        assert wg_res.reconstructed_from == "WHOLE_GRAPH_RELATIONAL"
        assert wg_res.fallback_executed is False
        assert wg_res.report is not None
        _assert_versioned_polyglot_parity(lang, fixture_rel, target_file, target_sym, cold, wg_res.report)


@pytest.mark.parametrize(
    ("lang", "files_map", "missing_sym", "ambiguous_sym"),
    [
        (
            "rust",
            {
                "src/lib.rs": "pub mod a; pub mod b;",
                "src/a.rs": "pub struct A; impl A { pub fn dup(&self) {} pub fn unique_rust() {} }",
                "src/b.rs": "pub struct B; impl B { pub fn dup(&self) {} }",
            },
            "no_such_rust_sym",
            "dup",
        ),
        (
            "go",
            {
                "pkg/a.go": "package pkg\ntype A struct{}\nfunc (a *A) Dup() {}\nfunc UniqueGo() {}\n",
                "pkg/b.go": "package pkg\ntype B struct{}\nfunc (b *B) Dup() {}\n",
            },
            "NoSuchGoSym",
            "Dup",
        ),
        (
            "javascript",
            {
                "src/a.js": "export class A { dup() {} }\nexport function uniqueJs() {}\n",
                "src/b.js": "export class B { dup() {} }\n",
            },
            "noSuchJsSym",
            "dup",
        ),
    ],
)
def test_workstream_d_missing_and_ambiguous_fail_closed(
    tmp_path: Path,
    lang: str,
    files_map: dict[str, str],
    missing_sym: str,
    ambiguous_sym: str,
) -> None:
    """Missing files/symbols and multi-file ambiguous unqualified queries fail closed."""
    ws = tmp_path / f"ws_{lang}"
    for rel, txt in files_map.items():
        p = ws / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(txt, encoding="utf-8")
    _git_init(ws)

    store = WholeGraphIndexStore(tmp_path / f"{lang}.db")
    WholeGraphIndexBuilder(store).build_full(ws, lang)
    q_eng = WholeGraphQueryEngine(store)

    r_empty = q_eng.query(ws, [], [])
    assert r_empty.status == ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value
    assert "EMPTY_QUERY_TARGET" in r_empty.reason

    r_missing_file = q_eng.query(ws, [f"src/does_not_exist.{SUPPORTED_WG_LANGUAGES[lang][0].lstrip('.')}"], [missing_sym])
    assert r_missing_file.status == ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value
    assert "TARGET_FILE_NOT_FOUND_IN_INDEX" in r_missing_file.reason

    r_missing_sym = q_eng.query(ws, [], [missing_sym])
    assert r_missing_sym.status == ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value
    assert "TARGET_SYMBOL_NOT_FOUND_IN_INDEX" in r_missing_sym.reason

    r_ambig = q_eng.query(ws, [], [ambiguous_sym])
    assert r_ambig.status == ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value
    assert "AMBIGUOUS_UNQUALIFIED_SYMBOL" in r_ambig.reason


def test_workstream_d_dynamic_boundaries_persisted_and_negative_controls_rust_go_js(tmp_path: Path) -> None:
    """Dynamic macros, MethodByName, and JS dynamic import/bracket boundaries persist cleanly in SQLite."""
    # Rust dynamic macro & negative control
    r_ws = tmp_path / "r_ws"
    (r_ws / "src").mkdir(parents=True)
    (r_ws / "src" / "svc.rs").write_text("pub struct Svc; impl Svc { pub fn fire(&self) {} }\n", encoding="utf-8")
    (r_ws / "src" / "other.rs").write_text("pub struct Other; impl Other { pub fn fire(&self) {} }\npub fn bad(o: &Other) { o.fire(); }\n", encoding="utf-8")
    (r_ws / "src" / "mac.rs").write_text("macro_rules! invoke_it { ($x:expr) => { $x.fire() }; }\npub fn caller() { invoke_it!(x); }\n", encoding="utf-8")
    _git_init(r_ws)
    r_store = WholeGraphIndexStore(tmp_path / "r.db")
    WholeGraphIndexBuilder(r_store).build_full(r_ws, "rust")
    with sqlite3.connect(r_store.db_path) as conn:
        kinds = {r[0] for r in conn.execute("SELECT boundary_kind FROM graph_dynamic_boundaries").fetchall()}
    assert "MACRO_DEF" in kinds
    assert "MACRO_INVOCATION" in kinds
    r_rep = WholeGraphQueryEngine(r_store).query(r_ws, ["src/svc.rs"], ["fire"]).report
    assert r_rep is not None
    assert not any("other.rs" in c for c in r_rep.impacted_code["direct_callers"])
    assert any("invoke_it" in h for h in r_rep.impacted_code["heuristic_candidates"])

    # Go reflection MethodByName + unrelated receiver rejection
    g_ws = tmp_path / "g_ws"
    (g_ws / "pkg").mkdir(parents=True)
    (g_ws / "pkg" / "svc.go").write_text("package pkg\ntype Svc struct{}\nfunc (s *Svc) Run() {}\n", encoding="utf-8")
    (g_ws / "pkg" / "other.go").write_text("package pkg\ntype Unrel struct{}\nfunc (u *Unrel) Run() {}\nfunc Use(u *Unrel) { u.Run() }\n", encoding="utf-8")
    (g_ws / "pkg" / "dyn.go").write_text("package pkg\nimport \"reflect\"\nfunc Dyn(x any) { reflect.ValueOf(x).MethodByName(\"Run\").Call(nil) }\n", encoding="utf-8")
    _git_init(g_ws)
    g_store = WholeGraphIndexStore(tmp_path / "g.db")
    WholeGraphIndexBuilder(g_store).build_full(g_ws, "go")
    with sqlite3.connect(g_store.db_path) as conn:
        kinds = {r[0] for r in conn.execute("SELECT boundary_kind FROM graph_dynamic_boundaries").fetchall()}
    assert "GO_REFLECTION_METHOD_BY_NAME" in kinds
    g_rep = WholeGraphQueryEngine(g_store).query(g_ws, ["pkg/svc.go"], ["Run"]).report
    assert g_rep is not None
    assert not any("other.go" in c for c in g_rep.impacted_code["direct_callers"])
    assert any("MethodByName" in h for h in g_rep.impacted_code["heuristic_candidates"])

    # JavaScript dynamic import + bracket reflection persistence & unrelated rejection
    j_ws = tmp_path / "j_ws"
    (j_ws / "src").mkdir(parents=True)
    (j_ws / "src" / "svc.js").write_text("export class Svc { fire() {} }\n", encoding="utf-8")
    (j_ws / "src" / "other.js").write_text("export class Other { fire() {} }\nexport function bad() { const o = new Other(); o.fire(); }\n", encoding="utf-8")
    (j_ws / "src" / "dynamic_loader.js").write_text("export async function load(mod, t, m) { await import(mod); return t[m](); }\n", encoding="utf-8")
    _git_init(j_ws)
    j_store = WholeGraphIndexStore(tmp_path / "j.db")
    WholeGraphIndexBuilder(j_store).build_full(j_ws, "javascript")
    with sqlite3.connect(j_store.db_path) as conn:
        kinds = {r[0] for r in conn.execute("SELECT boundary_kind FROM graph_dynamic_boundaries").fetchall()}
    assert "JS_DYNAMIC_IMPORT" in kinds
    assert "JS_DYNAMIC_BRACKET_CALL" in kinds
    j_rep = WholeGraphQueryEngine(j_store).query(j_ws, ["src/svc.js"], ["fire"]).report
    assert j_rep is not None
    assert not any("other.js" in c for c in j_rep.impacted_code["direct_callers"])
    assert any("dynamic_import" in h for h in j_rep.impacted_code["heuristic_candidates"])
    assert any("dynamic_bracket_call" in h for h in j_rep.impacted_code["heuristic_candidates"])


def test_workstream_e_incremental_cross_file_delete_rename_faults_and_pinning(tmp_path: Path) -> None:
    """Verify Workstream E across edit, cross-file invalidation, delete/rename, config/stale/corrupt/interrupt, and concurrent WAL readers."""
    ws = tmp_path / "go_inc"
    (ws / "pkg").mkdir(parents=True)
    (ws / "go.mod").write_text("module example.com/demo\ngo 1.21\n", encoding="utf-8")
    (ws / "pkg" / "iface.go").write_text("package pkg\ntype Worker interface {\n\tDoWork(id string) error\n}\n", encoding="utf-8")
    (ws / "pkg" / "worker.go").write_text("package pkg\ntype Impl struct{}\nfunc (w *Impl) DoWork(id string) error { return nil }\n", encoding="utf-8")
    (ws / "pkg" / "caller.go").write_text("package pkg\nfunc Handle(w Worker) { _ = w.DoWork(\"1\") }\nfunc Direct(i *Impl) { _ = i.DoWork(\"2\") }\n", encoding="utf-8")
    (ws / "pkg" / "unrelated.go").write_text("package pkg\nfunc Helper() int { return 42 }\n", encoding="utf-8")
    (ws / "pkg" / "temp_caller.go").write_text("package pkg\nfunc TempUse(i *Impl) { _ = i.DoWork(\"tmp\") }\n", encoding="utf-8")
    _git_init(ws)

    store = WholeGraphIndexStore(tmp_path / "inc.db")
    builder = WholeGraphIndexBuilder(store)
    bm0 = builder.build_full(ws, "go")
    q_eng = WholeGraphQueryEngine(store)

    # Pin reader session BEFORE concurrent mutations
    with store.open_pinned_read_session(bm0.workspace_id) as (_conn, pinned_gen):
        assert pinned_gen == bm0.generation_id

        # 1. Cross-file semantic invalidation: modify iface.go while holding pinned session open
        (ws / "pkg" / "iface.go").write_text(
            "package pkg\n// updated doc\ntype Worker interface {\n\tDoWork(id string) error\n}\n",
            encoding="utf-8",
        )
        # Before incremental rebuild, live query must fail closed on staleness
        stale_res = q_eng.query(ws, ["pkg/worker.go"], ["DoWork"])
        assert stale_res.status == ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value
        assert "SOURCE_FILES_CHANGED_SINCE_BUILD" in stale_res.reason

        bm1 = builder.build_incremental(ws, "go")
        assert bm1.mode == "incremental"
        assert bm1.dirty_files_count >= 1
        # Pinned generation inside open session remains identical and unaffected
        row_cnt = _conn.execute("SELECT COUNT(*) FROM file_records WHERE generation_id = ?", (pinned_gen,)).fetchone()[0]
        assert row_cnt == 5

    # Post-incremental parity matches cold engine
    _assert_zero_field_diffs(_cold(ws, "pkg/worker.go", ["DoWork"]), q_eng.query(ws, ["pkg/worker.go"], ["DoWork"]).report)

    # 2. Delete + Rename handling: delete temp_caller.go and rename unrelated.go -> misc.go
    (ws / "pkg" / "temp_caller.go").unlink()
    (ws / "pkg" / "unrelated.go").rename(ws / "pkg" / "misc.go")
    bm2 = builder.build_incremental(ws, "go")
    assert bm2.dirty_files_count >= 1
    with sqlite3.connect(store.db_path) as conn:
        active_files = {
            r[0]
            for r in conn.execute("SELECT rel_path FROM file_records WHERE generation_id = ?", (bm2.generation_id,)).fetchall()
        }
    assert "pkg/temp_caller.go" not in active_files
    assert "pkg/unrelated.go" not in active_files
    assert "pkg/misc.go" in active_files
    _assert_zero_field_diffs(_cold(ws, "pkg/worker.go", ["DoWork"]), q_eng.query(ws, ["pkg/worker.go"], ["DoWork"]).report)

    # 3. Config file change triggers fail-closed stale rejection, then incremental fallback rebuild recovers
    (ws / "go.mod").write_text("module example.com/demo\ngo 1.22\n", encoding="utf-8")
    cfg_stale = q_eng.query(ws, ["pkg/worker.go"], ["DoWork"])
    assert cfg_stale.status == ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value
    assert cfg_stale.reason == "CONFIG_FINGERPRINT_CHANGED"
    bm3 = builder.build_incremental(ws, "go")
    assert bm3.mode == "fallback_full"
    assert q_eng.query(ws, ["pkg/worker.go"], ["DoWork"]).status == ReconstructionStatus.RECONSTRUCTED.value

    # 4. Fault-injected interrupted build leaves active generation intact
    (ws / "pkg" / "misc.go").write_text("package pkg\nfunc Helper() int { return 99 }\n", encoding="utf-8")
    for stage in ("in_building_txn", "before_publish"):
        with pytest.raises(RuntimeError, match="Injected fault"):
            builder.build_incremental(ws, "go", fault_inject_stage=stage)
        assert store.get_active_generation_id(bm3.workspace_id) == bm3.generation_id

    bm4 = builder.build_incremental(ws, "go")
    assert q_eng.query(ws, ["pkg/worker.go"], ["DoWork"]).status == ReconstructionStatus.RECONSTRUCTED.value

    # 5. Corrupt parse_status or missing coverage fails closed (checkpoint WAL before copying SQLite file)
    with sqlite3.connect(store.db_path) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    corrupt_db = tmp_path / "corrupt.db"
    corrupt_db.write_bytes(store.db_path.read_bytes())
    with sqlite3.connect(corrupt_db) as conn:
        conn.execute("UPDATE file_records SET parse_status = 'PARSE_ERROR' WHERE generation_id = ?", (bm4.generation_id,))
        conn.commit()
    c_res = WholeGraphQueryEngine(WholeGraphIndexStore(corrupt_db)).query(ws, ["pkg/worker.go"], ["DoWork"])
    assert c_res.status == ReconstructionStatus.REJECTED_CORRUPT_INDEX.value
    assert "INCOMPLETE_PARSE_STATUS" in c_res.reason


def test_workstream_e_rust_and_javascript_incremental_edits(tmp_path: Path) -> None:
    """Verify incremental single-file & cross-file rebuild parity for Rust and JavaScript."""
    # Rust: edit callee file -> caller rebuilt cleanly via dependency closure
    r_ws = tmp_path / "rust_inc"
    (r_ws / "src").mkdir(parents=True)
    (r_ws / "Cargo.toml").write_text('[package]\nname = "demo"\nversion = "0.1.0"\n', encoding="utf-8")
    (r_ws / "src" / "lib.rs").write_text("pub mod svc;\npub mod ctrl;\npub use crate::svc::Svc;\n", encoding="utf-8")
    (r_ws / "src" / "svc.rs").write_text("pub struct Svc;\nimpl Svc { pub fn run(&self) -> i32 { 1 } }\n", encoding="utf-8")
    (r_ws / "src" / "ctrl.rs").write_text("use crate::svc::Svc;\npub fn call_it(s: &Svc) -> i32 { s.run() }\n", encoding="utf-8")
    (r_ws / "src" / "other.rs").write_text("pub fn noop() -> i32 { 0 }\n", encoding="utf-8")
    _git_init(r_ws)

    r_store = WholeGraphIndexStore(tmp_path / "rust_inc.db")
    r_b = WholeGraphIndexBuilder(r_store)
    r_b.build_full(r_ws, "rust")
    (r_ws / "src" / "svc.rs").write_text("pub struct Svc;\nimpl Svc { pub fn run(&self) -> i32 { 2 } }\n", encoding="utf-8")
    r_m = r_b.build_incremental(r_ws, "rust")
    assert r_m.mode == "incremental"
    assert r_m.reused_files_count >= 1  # other.rs reused!
    _assert_zero_field_diffs(
        _cold(r_ws, "src/svc.rs", ["run"]),
        WholeGraphQueryEngine(r_store).query(r_ws, ["src/svc.rs"], ["run"]).report,
    )

    # JavaScript: edit imported target module -> barrel/caller invalidated, untouched file reused
    j_ws = tmp_path / "js_inc"
    (j_ws / "src").mkdir(parents=True)
    (j_ws / "package.json").write_text('{"name": "demo", "main": "src/index.js"}\n', encoding="utf-8")
    (j_ws / "src" / "svc.js").write_text("export class Svc { run() { return 1; } }\n", encoding="utf-8")
    (j_ws / "src" / "index.js").write_text('export { Svc } from "./svc.js";\n', encoding="utf-8")
    (j_ws / "src" / "caller.js").write_text('import { Svc } from "./svc.js";\nexport function go() { const s = new Svc(); return s.run(); }\n', encoding="utf-8")
    (j_ws / "src" / "other.js").write_text("export function ping() { return true; }\n", encoding="utf-8")
    _git_init(j_ws)

    j_store = WholeGraphIndexStore(tmp_path / "js_inc.db")
    j_b = WholeGraphIndexBuilder(j_store)
    j_b.build_full(j_ws, "javascript")
    (j_ws / "src" / "svc.js").write_text("export class Svc { run() { return 2; } }\n", encoding="utf-8")
    j_m = j_b.build_incremental(j_ws, "javascript")
    assert j_m.mode == "incremental"
    assert j_m.reused_files_count >= 1
    _assert_zero_field_diffs(
        _cold(j_ws, "src/svc.js", ["run"]),
        WholeGraphQueryEngine(j_store).query(j_ws, ["src/svc.js"], ["run"]).report,
    )


def test_workstream_b_rust_determinism_and_upstream_set_order_disposition(tmp_path: Path) -> None:
    """Verify both WG and production cold Rust are 100% deterministic across PYTHONHASHSEEDs and cold emits source-grounded exposures."""
    val_ws = PI_LITE_ROOT / "tests/fixtures/phase11_val/rust"
    anyhow_ws = PI_LITE_ROOT / "external_eval/anyhow_repo"
    if not val_ws.is_dir() or not anyhow_ws.is_dir():
        pytest.skip("Rust validation/anyhow fixtures unavailable")

    probe = (
        "import asyncio, json, sys, tempfile\n"
        "from pathlib import Path\n"
        "from mcp_server.impact.engine import UnifiedImpactEngine\n"
        "from mcp_server.impact.models import UnifiedImpactQuery\n"
        "from mcp_server.semantic_index.whole_graph import WholeGraphIndexStore, WholeGraphIndexBuilder, WholeGraphQueryEngine\n"
        "ws, tf, sym = Path(sys.argv[1]), sys.argv[2], sys.argv[3]\n"
        "cold = asyncio.run(UnifiedImpactEngine().analyze(UnifiedImpactQuery(workspace_root=str(ws), files=[tf], symbols=[sym], include_docs=False, include_db=False, include_topology=False)))\n"
        "with tempfile.TemporaryDirectory() as td:\n"
        "    st = WholeGraphIndexStore(Path(td)/'wg.db')\n"
        "    WholeGraphIndexBuilder(st).build_full(ws, 'rust')\n"
        "    wg = WholeGraphQueryEngine(st).query(ws, [tf], [sym]).report\n"
        "print(json.dumps({'cold_edges': cold.graph_edges, 'wg_edges': wg.graph_edges, 'cold_code': cold.impacted_code, 'wg_code': wg.impacted_code}, sort_keys=True))\n"
    )

    seeds = ("0", "1", "7", "42")
    for ws, tf, sym, expected_wg_pkg_targets, expected_cold_pkg_targets in (
        (
            val_ws,
            "src/engine/storage.rs",
            "flush_buffer",
            [("file:src/engine/mod.rs", "symbol:StorageEngine@src/engine/storage.rs"), ("file:src/lib.rs", "symbol:MemoryEngine@src/engine/storage.rs")],
            [
                ("file:src/engine/mod.rs", "symbol:MemoryEngine@src/engine/storage.rs"),
                ("file:src/engine/mod.rs", "symbol:StorageEngine@src/engine/storage.rs"),
                ("file:src/engine/mod.rs", "symbol:StorageError@src/engine/storage.rs"),
                ("file:src/lib.rs", "symbol:MemoryEngine@src/engine/storage.rs"),
                ("file:src/lib.rs", "symbol:StorageEngine@src/engine/storage.rs"),
            ],
        ),
        (
            anyhow_ws,
            "src/context.rs",
            "context",
            [("file:src/lib.rs", "symbol:Result@src/context.rs")],
            [],
        ),
    ):
        wg_snapshots = []
        cold_pkg_variants: set[tuple[tuple[str, str], ...]] = set()
        for seed in seeds:
            env = {**os.environ, "PYTHONHASHSEED": seed}
            proc = subprocess.run(
                [sys.executable, "-c", probe, str(ws), tf, sym],
                cwd=str(PI_LITE_ROOT),
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            payload = json.loads(proc.stdout.strip().splitlines()[-1])
            wg_snapshots.append((payload["wg_edges"], payload["wg_code"]))

            wg_pkg = sorted((e["source"], e["target"]) for e in payload["wg_edges"] if e["relationship"] == "exposes_package")
            assert wg_pkg == sorted(expected_wg_pkg_targets)

            cold_pkg = tuple(sorted((e["source"], e["target"]) for e in payload["cold_edges"] if e["relationship"] == "exposes_package"))
            assert list(cold_pkg) == sorted(expected_cold_pkg_targets)
            cold_pkg_variants.add(cold_pkg)

            # Every non-exposes_package edge (`calls`, `covers_test`, `dispatches_indirect`, `connects_to`) has 0 field diffs
            c_non_pkg = {(e["source"], e["target"], e["relationship"]): e for e in payload["cold_edges"] if e["relationship"] != "exposes_package"}
            w_non_pkg = {(e["source"], e["target"], e["relationship"]): e for e in payload["wg_edges"] if e["relationship"] != "exposes_package"}
            assert c_non_pkg == w_non_pkg
            assert payload["cold_code"] == payload["wg_code"]

        # Both WG and Phase 12C.6B cold Rust are 100% deterministic across all PYTHONHASHSEED runs.
        for snap in wg_snapshots[1:]:
            assert snap == wg_snapshots[0]
        assert len(cold_pkg_variants) == 1


def test_workstream_c_invalidation_efficiency_audit(tmp_path: Path) -> None:
    """Verify selective invalidation vs conservative package-level rebuild boundaries across Rust, Go, and JavaScript."""
    # 1. Rust (`anyhow_repo`): std::fmt does not trigger false rebuild on unrelated test edit;
    #    test file edit rebuilds only 1/36 files (35 reused).
    anyhow_ws = PI_LITE_ROOT / "external_eval/anyhow_repo"
    if anyhow_ws.is_dir():
        r_copy = tmp_path / "anyhow_c"
        shutil.copytree(anyhow_ws, r_copy, ignore=shutil.ignore_patterns(".git"))
        _git_init(r_copy)
        r_store = WholeGraphIndexStore(tmp_path / "r_c.db")
        r_b = WholeGraphIndexBuilder(r_store)
        r_b.build_full(r_copy, "rust")
        tf = r_copy / "tests" / "test_fmt.rs"
        tf.write_text(tf.read_text(encoding="utf-8") + "\n// private test comment\n", encoding="utf-8")
        r_m = r_b.build_incremental(r_copy, "rust")
        assert r_m.mode == "incremental"
        assert r_m.dirty_files_count == 1
        assert r_m.reused_files_count == r_m.source_files_count - 1

    # 2. Go (`cobra_repo`): `_test.go` edit rebuilds only 1/36 (`35` reused);
    #    non-test `args.go` in root package rebuilds the 25 root-package `.go` files cleanly.
    cobra_ws = PI_LITE_ROOT / "external_eval/cobra_repo"
    if cobra_ws.is_dir():
        g_copy = tmp_path / "cobra_c"
        shutil.copytree(cobra_ws, g_copy, ignore=shutil.ignore_patterns(".git"))
        _git_init(g_copy)
        g_store = WholeGraphIndexStore(tmp_path / "g_c.db")
        g_b = WholeGraphIndexBuilder(g_store)
        g_b.build_full(g_copy, "go")
        gt = g_copy / "args_test.go"
        gt.write_text(gt.read_text(encoding="utf-8") + "\n// test helper edit\n", encoding="utf-8")
        g_m_test = g_b.build_incremental(g_copy, "go")
        assert g_m_test.mode == "incremental"
        assert g_m_test.dirty_files_count == 1
        assert g_m_test.reused_files_count == g_m_test.source_files_count - 1

        gp = g_copy / "args.go"
        gp.write_text(gp.read_text(encoding="utf-8") + "\n// package file edit\n", encoding="utf-8")
        g_m_pkg = g_b.build_incremental(g_copy, "go")
        assert g_m_pkg.mode == "incremental"
        assert g_m_pkg.dirty_files_count == 25
        assert g_m_pkg.reused_files_count == g_m_pkg.source_files_count - 25

    # 3. JavaScript: isolated leaf/private helper edit rebuilds 1/4 while imported helper rebuilds only its importers
    j_ws = tmp_path / "js_sel"
    (j_ws / "src").mkdir(parents=True)
    (j_ws / "src" / "leaf.js").write_text("export function leaf() { return 1; }\n", encoding="utf-8")
    (j_ws / "src" / "helper.js").write_text("function priv() { return 2; }\nexport function api() { return priv(); }\n", encoding="utf-8")
    (j_ws / "src" / "consumer.js").write_text('import { api } from "./helper.js";\nexport function run() { return api(); }\n', encoding="utf-8")
    (j_ws / "src" / "other.js").write_text("export function untouched() { return 9; }\n", encoding="utf-8")
    _git_init(j_ws)
    j_store = WholeGraphIndexStore(tmp_path / "j_sel.db")
    j_b = WholeGraphIndexBuilder(j_store)
    j_b.build_full(j_ws, "javascript")
    (j_ws / "src" / "leaf.js").write_text("export function leaf() { return 99; }\n", encoding="utf-8")
    jm1 = j_b.build_incremental(j_ws, "javascript")
    assert jm1.dirty_files_count == 1
    assert jm1.reused_files_count == 3

    (j_ws / "src" / "helper.js").write_text("function priv() { return 3; }\nexport function api() { return priv(); }\n", encoding="utf-8")
    jm2 = j_b.build_incremental(j_ws, "javascript")
    assert jm2.dirty_files_count == 2  # helper.js + consumer.js only; leaf.js & other.js reused!
    assert jm2.reused_files_count == 2
