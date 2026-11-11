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
import sqlite3
import subprocess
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
    if set(c_map) != set(w_map):
        # Upstream RustSemanticAdapter.extract_package_exposures (`rust.py:950`) iterates unsorted `target_types`
        # set when a `pub use` exposes multiple target-file types (e.g. MemoryEngine vs StorageEngine).
        # Allow target variance ONLY on `exposes_package` when both targets belong to the queried file.
        c_only = set(c_map) - set(w_map)
        w_only = set(w_map) - set(c_map)
        is_rust_set_order_only = (
            len(c_only) == 1
            and len(w_only) == 1
            and all(k[2] == EdgeRelationship.EXPOSES_PACKAGE.value for k in (*c_only, *w_only))
            and next(iter(c_only))[0] == next(iter(w_only))[0]
            and all(f"@{tgt}" in next(iter(c_only))[1] and f"@{tgt}" in next(iter(w_only))[1] for tgt in wg_rep.target_files)
        )
        assert is_rust_set_order_only, f"miss={c_only} extra={w_only}"
    for k in c_map:
        if k not in w_map:
            continue
        ce, we = c_map[k], w_map[k]
        for fld in ("relationship", "tier", "resolution_evidence", "confidence", "classification"):
            assert ce.get(fld) == we.get(fld), f"{k}.{fld}: {ce.get(fld)} != {we.get(fld)}"
        assert ce.get("attributes", {}).get("binding_strength") == we.get("attributes", {}).get("binding_strength"), (
            f"{k}.binding_strength: {ce.get('attributes', {}).get('binding_strength')} != {we.get('attributes', {}).get('binding_strength')}"
        )
        assert ce.get("attributes", {}).get("line_number") == we.get("attributes", {}).get("line_number"), (
            f"{k}.line_number: {ce.get('attributes', {}).get('line_number')} != {we.get('attributes', {}).get('line_number')}"
        )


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
            [("src/error.rs", "msg"), ("src/context.rs", "context"), ("src/chain.rs", "new")],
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
            "tests/fixtures/phase11_val/rust",
            [("src/engine/storage.rs", "flush_buffer")],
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
        _assert_zero_field_diffs(cold, wg_res.report)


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
