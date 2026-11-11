"""Phase 12C.3 source-grounded semantic accuracy remediation & unseen holdout tests."""
from __future__ import annotations

import sqlite3
import subprocess
from pathlib import Path

import pytest

from mcp_server.impact.models import (
    BindingStrength,
    ConfidenceTier,
    EdgeRelationship,
    ResolutionEvidence,
)
from mcp_server.semantic_index import ConfigFingerprint, ReconstructionStatus
from mcp_server.semantic_index.whole_graph import (
    WholeGraphIndexBuilder,
    WholeGraphIndexStore,
    WholeGraphQueryEngine,
)

PI_LITE_ROOT = Path(__file__).resolve().parent.parent


def _git_init(ws: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=str(ws), check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(ws), check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=str(ws), check=True)
    subprocess.run(["git", "add", "."], cwd=str(ws), check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(ws), check=True)


def _build_and_query(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ws: Path,
    lang: str,
    target_files: list[str],
    symbols: list[str],
    *,
    db_name: str = "wg.db",
    strict_dynamic_rejection: bool = False,
) -> tuple[WholeGraphIndexStore, WholeGraphQueryEngine, object]:
    store = WholeGraphIndexStore(tmp_path / db_name)
    with monkeypatch.context() as mp:
        mp.setattr(
            "mcp_server.semantic_index.shadow._execute_production_query",
            lambda *a, **k: (_ for _ in ()).throw(AssertionError("Cold fallback banned during WG build")),
        )
        bm = WholeGraphIndexBuilder(store).build_full(ws, lang)
    assert bm.target_specific_production_scans_count == 0
    with sqlite3.connect(store.db_path) as conn:
        snap = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='shadow_query_snapshots'").fetchall()
        assert snap == []
    qe = WholeGraphQueryEngine(store)
    with monkeypatch.context() as mp:
        mp.setattr(
            "mcp_server.semantic_index.shadow._execute_production_query",
            lambda *a, **k: (_ for _ in ()).throw(AssertionError("Cold fallback banned during WG query")),
        )
        res = qe.query(ws, target_files, symbols, strict_dynamic_rejection=strict_dynamic_rejection)
    return store, qe, res


# ---------------------------------------------------------------------------
# Unseen multi-language semantic holdout fixtures
# ---------------------------------------------------------------------------


def test_python_unseen_imports_reexports_aliases_and_distinct_callers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify Python imports never emit calls, __init__ exposes_package holds, and alias shadowing holds."""
    ws = tmp_path / "py_unseen"
    (ws / "billing").mkdir(parents=True)
    (ws / "tests").mkdir(parents=True)
    (ws / "billing" / "__init__.py").write_text(
        "from .core import compute_fee as compute_fee\n",
        encoding="utf-8",
    )
    (ws / "billing" / "core.py").write_text(
        "def compute_fee(amount: int) -> int:\n"
        "    return amount * 2\n",
        encoding="utf-8",
    )
    (ws / "billing" / "passive_importer.py").write_text(
        "from billing.core import compute_fee\n\n"
        "def unrelated_helper(x: int) -> int:\n"
        "    return x + 1\n",
        encoding="utf-8",
    )
    (ws / "billing" / "handlers.py").write_text(
        "from billing.core import compute_fee as calc_fee\n\n"
        "class FileHandler:\n"
        "    def convert(self, v: int) -> int:\n"
        "        return calc_fee(v)\n\n"
        "class PathHandler:\n"
        "    def convert(self, v: int) -> int:\n"
        "        return calc_fee(v + 1)\n\n"
        "def reassigned_handler(flag: bool, v: int) -> int:\n"
        "    fn = calc_fee\n"
        "    if flag:\n"
        "        fn = other_calc\n"
        "    return fn(v)\n",
        encoding="utf-8",
    )
    (ws / "tests" / "test_fee.py").write_text(
        "from billing.core import compute_fee\n\n"
        "def test_fee_calc():\n"
        "    assert compute_fee(5) == 10\n",
        encoding="utf-8",
    )
    _git_init(ws)

    _, _, res = _build_and_query(tmp_path, monkeypatch, ws, "python", ["billing/core.py"], ["compute_fee"])
    assert res.status == ReconstructionStatus.RECONSTRUCTED.value and res.report is not None
    rep = res.report

    # Import statements must NOT become direct_callers or calls edges
    assert rep.impacted_code["direct_callers"] == ["billing/handlers.py::convert"]
    assert rep.impacted_code["tests_affected"] == ["tests/test_fee.py::test_fee_calc"]
    assert not any("passive_importer.py" in dc for dc in rep.impacted_code["direct_callers"])
    assert not any("__init__.py" in dc for dc in rep.impacted_code["direct_callers"])

    edges = rep.graph_edges
    call_edges = [e for e in edges if e["relationship"] == EdgeRelationship.CALLS.value]
    assert {e["source"] for e in call_edges} == {
        "symbol:FileHandler.convert@billing/handlers.py",
        "symbol:PathHandler.convert@billing/handlers.py",
    }
    assert any(
        e["relationship"] == EdgeRelationship.EXPOSES_PACKAGE.value and e["source"] == "file:billing/__init__.py"
        for e in edges
    )
    # Reassigned alias must stay conservative (UNBOUND / CONNECTS_TO), not CALLS
    reassigned = [e for e in edges if e["source"] == "symbol:reassigned_handler@billing/handlers.py"]
    assert len(reassigned) == 1 and reassigned[0]["relationship"] == EdgeRelationship.CONNECTS_TO.value


def test_go_unseen_bare_calls_shadowing_aliases_cross_pkg_and_value_refs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify Go bare package calls, aliases, shadowing, nested closures, passive refs, and pkg scoping."""
    ws = tmp_path / "go_unseen"
    (ws / "validator").mkdir(parents=True)
    (ws / "otherpkg").mkdir(parents=True)
    (ws / "consumer").mkdir(parents=True)
    (ws / "go.mod").write_text("module example.com/ledgers\n\ngo 1.22\n", encoding="utf-8")

    (ws / "validator" / "rules.go").write_text(
        "package validator\n\n"
        "type Spec struct { Check func(int) bool }\n\n"
        "func ValidateCount(n int) bool {\n"
        "    return n > 0\n"
        "}\n\n"
        "func CheckPositive(n int) bool {\n"
        "    return ValidateCount(n)\n"
        "}\n\n"
        "func PassiveValueRef() Spec {\n"
        "    return Spec{Check: ValidateCount}\n"
        "}\n",
        encoding="utf-8",
    )
    (ws / "validator" / "scopes.go").write_text(
        "package validator\n\n"
        "func UseLocalAlias(x int) bool {\n"
        "    fn := ValidateCount\n"
        "    return fn(x)\n"
        "}\n\n"
        "func ReassignedAlias(flag bool, x int) bool {\n"
        "    fn := ValidateCount\n"
        "    if flag {\n"
        "        fn = CheckPositive\n"
        "    }\n"
        "    return fn(x)\n"
        "}\n\n"
        "func ShadowedParam(ValidateCount func(int) bool, x int) bool {\n"
        "    return ValidateCount(x)\n"
        "}\n\n"
        "func ShadowedBlockAndClosure(x int) bool {\n"
        "    ValidateCount := func(v int) bool { return v == 0 }\n"
        "    _ = ValidateCount(x)\n"
        "    inner := func(ValidateCount func(int) bool) bool {\n"
        "        return ValidateCount(x)\n"
        "    }\n"
        "    return inner(func(v int) bool { return true })\n"
        "}\n",
        encoding="utf-8",
    )
    (ws / "validator" / "rules_test.go").write_text(
        "package validator\n\n"
        "import \"testing\"\n\n"
        "func TestValidateCount(t *testing.T) {\n"
        "    if !ValidateCount(3) {\n"
        "        t.Fatal(\"failed\")\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )
    (ws / "consumer" / "app.go").write_text(
        "package consumer\n\n"
        "import val \"example.com/ledgers/validator\"\n\n"
        "func RunImportAlias(n int) bool {\n"
        "    return val.ValidateCount(n)\n"
        "}\n\n"
        "func UnrelatedLocalReceiver(n int) bool {\n"
        "    var other struct{ ValidateCount func(int) bool }\n"
        "    return other.ValidateCount(n)\n"
        "}\n",
        encoding="utf-8",
    )
    (ws / "otherpkg" / "rules.go").write_text(
        "package otherpkg\n\n"
        "func ValidateCount(n int) bool { return n < 0 }\n\n"
        "func CallSamePkg(n int) bool {\n"
        "    return ValidateCount(n)\n"
        "}\n",
        encoding="utf-8",
    )
    _git_init(ws)

    _, _, res = _build_and_query(tmp_path, monkeypatch, ws, "go", ["validator/rules.go"], ["ValidateCount"])
    assert res.status == ReconstructionStatus.RECONSTRUCTED.value and res.report is not None
    rep = res.report

    assert set(rep.impacted_code["direct_callers"]) == {
        "validator/rules.go::CheckPositive",
        "validator/scopes.go::UseLocalAlias",
        "consumer/app.go::RunImportAlias",
    }
    assert rep.impacted_code["tests_affected"] == ["validator/rules_test.go::TestValidateCount"]

    # Negative controls rejected cleanly
    all_edge_srcs = {e["source"] for e in rep.graph_edges}
    assert "symbol:PassiveValueRef@validator/rules.go" not in all_edge_srcs
    assert "symbol:ShadowedParam@validator/scopes.go" not in all_edge_srcs
    assert "symbol:ShadowedBlockAndClosure@validator/scopes.go" not in all_edge_srcs
    assert "symbol:CallSamePkg@otherpkg/rules.go" not in all_edge_srcs

    # Reassigned alias conservative only
    reassigned = [e for e in rep.graph_edges if e["source"] == "symbol:ReassignedAlias@validator/scopes.go"]
    assert len(reassigned) == 1 and reassigned[0]["relationship"] == EdgeRelationship.CONNECTS_TO.value


def test_javascript_unseen_property_prototype_cjs_shadowing_and_callback_ambiguity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify JS property/prototype this, CommonJS require, shadowing, reassignment, decoys & unbound callback."""
    ws = tmp_path / "js_unseen"
    (ws / "src").mkdir(parents=True)
    (ws / "src" / "router.js").write_text(
        "var app = exports = module.exports = {};\n\n"
        "app.lazyInit = function lazyInit() {\n"
        "  return { ready: true };\n"
        "};\n\n"
        "app.dispatch = function dispatch() {\n"
        "  return this.lazyInit();\n"
        "};\n\n"
        "['get', 'post'].forEach(function (verb) {\n"
        "  app[verb] = function () {\n"
        "    return this.lazyInit();\n"
        "  };\n"
        "});\n",
        encoding="utf-8",
    )
    (ws / "src" / "cjsCaller.js").write_text(
        "const router = require('./router');\n\n"
        "function bootRouter() {\n"
        "  return router.lazyInit();\n"
        "}\n\n"
        "function aliasedCall() {\n"
        "  const fn = router.lazyInit;\n"
        "  return fn();\n"
        "}\n\n"
        "function shadowedParam(router) {\n"
        "  return router.lazyInit();\n"
        "}\n\n"
        "function reassignedRef() {\n"
        "  let r = router;\n"
        "  r = getOther();\n"
        "  return r.lazyInit();\n"
        "}\n",
        encoding="utf-8",
    )
    (ws / "src" / "unrelated.js").write_text(
        "const app = {};\n"
        "app.lazyInit = function () { return false; };\n"
        "app.otherWork = function () {\n"
        "  return this.lazyInit();\n"
        "};\n\n"
        "function callDecoy() {\n"
        "  return app.lazyInit();\n"
        "}\n",
        encoding="utf-8",
    )
    _git_init(ws)

    _, _, res = _build_and_query(tmp_path, monkeypatch, ws, "javascript", ["src/router.js"], ["lazyInit"])
    assert res.status == ReconstructionStatus.RECONSTRUCTED.value and res.report is not None
    rep = res.report

    assert set(rep.impacted_code["direct_callers"]) == {
        "src/router.js::app::dispatch",
        "src/cjsCaller.js::bootRouter",
        "src/cjsCaller.js::aliasedCall",
    }
    # Negative controls rejected cleanly
    assert not any("unrelated.js" in dc for dc in rep.impacted_code["direct_callers"])
    assert not any("shadowedParam" in dc for dc in rep.impacted_code["direct_callers"])
    assert not any("reassignedRef" in dc for dc in rep.impacted_code["direct_callers"])
    assert not any("anonymous" in dc for dc in rep.impacted_code["direct_callers"])

    # Unbound callback `this.lazyInit()` & reassigned ref preserved conservatively
    edge_by_src = {(e["source"], e["relationship"]): e for e in rep.graph_edges}
    assert ("symbol:anonymous@src/router.js", EdgeRelationship.CONNECTS_TO.value) in edge_by_src
    assert edge_by_src[("symbol:anonymous@src/router.js", EdgeRelationship.CONNECTS_TO.value)]["confidence"] < 0.7
    assert ("symbol:reassignedRef@src/cjsCaller.js", EdgeRelationship.CONNECTS_TO.value) in edge_by_src


def test_typescript_unseen_same_file_inheritance_generics_and_deduplication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify TS same-file this/super, generics, override exclusion, interface dispatch & mirror isolation."""
    ws = tmp_path / "ts_unseen"
    (ws / "src").mkdir(parents=True)
    (ws / "mirror").mkdir(parents=True)
    (ws / "src" / "schema.ts").write_text(
        "export interface IValidator {\n"
        "  safeCheck(input: unknown): boolean;\n"
        "}\n\n"
        "export class BaseSchema implements IValidator {\n"
        "  safeCheck(input: unknown): boolean {\n"
        "    return input !== null;\n"
        "  }\n\n"
        "  checkTwice(input: unknown): boolean {\n"
        "    const a = this.safeCheck(input);\n"
        "    const b = this.safeCheck(input);\n"
        "    return a && b;\n"
        "  }\n"
        "}\n\n"
        "export class GenericChild<T> extends BaseSchema {\n"
        "  runGeneric(v: T): boolean {\n"
        "    return this.safeCheck(v);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    (ws / "src" / "child.ts").write_text(
        "import { BaseSchema } from './schema';\n\n"
        "export class OverridingChild extends BaseSchema {\n"
        "  safeCheck(input: unknown): boolean {\n"
        "    return false;\n"
        "  }\n\n"
        "  callOwnOverride(x: unknown): boolean {\n"
        "    return this.safeCheck(x);\n"
        "  }\n\n"
        "  callParentSuper(x: unknown): boolean {\n"
        "    return super.safeCheck(x);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    (ws / "src" / "poly.ts").write_text(
        "import { IValidator } from './schema';\n\n"
        "export function checkPoly(v: IValidator, x: unknown): boolean {\n"
        "  return v.safeCheck(x);\n"
        "}\n",
        encoding="utf-8",
    )
    # Unlinked duplicate file defining its own BaseSchema must not be confused
    (ws / "mirror" / "schema.ts").write_text(
        "export class BaseSchema {\n"
        "  safeCheck(input: unknown): boolean { return true; }\n"
        "  mirrorCall(input: unknown): boolean { return this.safeCheck(input); }\n"
        "}\n",
        encoding="utf-8",
    )
    _git_init(ws)

    _, _, res = _build_and_query(tmp_path, monkeypatch, ws, "typescript", ["src/schema.ts"], ["safeCheck"])
    assert res.status == ReconstructionStatus.RECONSTRUCTED.value and res.report is not None
    rep = res.report

    assert set(rep.impacted_code["direct_callers"]) == {
        "src/schema.ts::BaseSchema::checkTwice",
        "src/schema.ts::GenericChild::runGeneric",
        "src/child.ts::OverridingChild::callParentSuper",
    }
    assert not any("callOwnOverride" in dc for dc in rep.impacted_code["direct_callers"])
    assert not any("mirror/schema.ts" in dc for dc in rep.impacted_code["direct_callers"])

    # Verify checkTwice deduplicates into 1 canonical CALLS edge with 2 callsite_lines
    twice_edges = [
        e for e in rep.graph_edges
        if e["source"] == "symbol:BaseSchema::checkTwice@src/schema.ts"
        and e["relationship"] == EdgeRelationship.CALLS.value
    ]
    assert len(twice_edges) == 1
    assert twice_edges[0]["attributes"]["callsite_count"] == 2
    assert twice_edges[0]["attributes"]["callsite_lines"] == [11, 12]

    # Verify polymorphic interface dispatch stays in graph_edges as dispatches_indirect, not direct_callers
    assert any(
        e["source"] == "symbol:checkPoly@src/poly.ts"
        and e["relationship"] == EdgeRelationship.DISPATCHES_INDIRECT.value
        for e in rep.graph_edges
    )
    assert "src/poly.ts::checkPoly" not in rep.impacted_code["direct_callers"]


def test_cpp_unseen_include_guards_templates_inheritance_and_unrelated_iface_rejection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify C++ include guards aren't conditional, SFINAE templates name real fn, and unrelated IFoo is rejected."""
    ws = tmp_path / "cpp_unseen"
    (ws / "include").mkdir(parents=True)
    (ws / "src").mkdir(parents=True)
    (ws / "include" / "engine.hpp").write_text(
        "#ifndef UNSEEN_ENGINE_HPP_\n"
        "#define UNSEEN_ENGINE_HPP_\n\n"
        "namespace core {\n\n"
        "#define ENABLE_CHECK(...) typename = void\n\n"
        "inline int executeCore(int x) {\n"
        "  return x + 1;\n"
        "}\n\n"
        "template <typename T, ENABLE_CHECK(T)>\n"
        "inline int wrappedExecute(T x) {\n"
        "  return executeCore(x);\n"
        "}\n\n"
        "class IRunner {\n"
        "public:\n"
        "  virtual ~IRunner() = default;\n"
        "  virtual void runJob(int x) = 0;\n"
        "};\n\n"
        "class TurboRunner : public IRunner {\n"
        "public:\n"
        "  void runJob(int x) override {\n"
        "    executeCore(x);\n"
        "  }\n"
        "};\n\n"
        "}  // namespace core\n\n"
        "#endif  // UNSEEN_ENGINE_HPP_\n",
        encoding="utf-8",
    )
    (ws / "include" / "unrelated.hpp").write_text(
        "#ifndef UNRELATED_HPP_\n"
        "#define UNRELATED_HPP_\n\n"
        "namespace core {\n\n"
        "class IUnrelated {\n"
        "public:\n"
        "  virtual ~IUnrelated() = default;\n"
        "  virtual void runJob(int x) = 0;\n"
        "};\n\n"
        "}  // namespace core\n\n"
        "#endif  // UNRELATED_HPP_\n",
        encoding="utf-8",
    )
    (ws / "src" / "platform.cpp").write_text(
        "#include \"engine.hpp\"\n"
        "#include \"unrelated.hpp\"\n\n"
        "namespace core {\n\n"
        "int alwaysCalled(int x) {\n"
        "  return executeCore(x);\n"
        "}\n\n"
        "int platformOnly(int x) {\n"
        "#ifdef ENABLE_PLATFORM_SPECIAL\n"
        "  return executeCore(x);\n"
        "#else\n"
        "  return 0;\n"
        "#endif\n"
        "}\n\n"
        "void driveValidInterface(IRunner* runner, int x) {\n"
        "  runner->runJob(x);\n"
        "}\n\n"
        "void driveUnrelatedInterface(IUnrelated* other, int x) {\n"
        "  other->runJob(x);\n"
        "}\n\n"
        "}  // namespace core\n",
        encoding="utf-8",
    )
    _git_init(ws)

    # 1. Free function executeCore: header include guard must NOT demote wrappedExecute or name it ENABLE_CHECK
    _, _, res_core = _build_and_query(
        tmp_path, monkeypatch, ws, "cpp", ["include/engine.hpp"], ["executeCore"], db_name="cpp1.db"
    )
    assert res_core.status == ReconstructionStatus.RECONSTRUCTED.value and res_core.report is not None
    rep_core = res_core.report
    assert set(rep_core.impacted_code["direct_callers"]) == {
        "include/engine.hpp::TurboRunner::runJob",
        "include/engine.hpp::wrappedExecute",
        "src/platform.cpp::alwaysCalled",
    }
    assert not any("ENABLE_CHECK" in dc or "ENABLE_CHECK" in e["source"] for dc in rep_core.impacted_code["direct_callers"] for e in rep_core.graph_edges)
    # Conditional #ifdef branch preserved in graph_edges (is_conditional=True) but excluded from direct_callers UI
    plat_edge = [e for e in rep_core.graph_edges if e["source"] == "symbol:platformOnly@src/platform.cpp"]
    assert len(plat_edge) == 1 and plat_edge[0]["is_conditional"] is True and plat_edge[0]["confidence"] < 0.85

    # 2. Virtual method runJob on TurboRunner: IRunner dispatch included, IUnrelated dispatch rejected!
    _, _, res_job = _build_and_query(
        tmp_path, monkeypatch, ws, "cpp", ["include/engine.hpp"], ["runJob"], db_name="cpp2.db"
    )
    assert res_job.status == ReconstructionStatus.RECONSTRUCTED.value and res_job.report is not None
    job_sources = {e["source"] for e in res_job.report.graph_edges}
    assert "symbol:driveValidInterface@src/platform.cpp" in job_sources
    assert "symbol:driveUnrelatedInterface@src/platform.cpp" not in job_sources


def test_ui_direct_callers_vs_graph_edges_contract_and_lifecycle_invariants(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify exact 5-key MCP impacted_code contract, UI vs graph_edges mapping, and fail-closed lifecycle guards."""
    ws = tmp_path / "lifecycle_ws"
    (ws / "pkg").mkdir(parents=True)
    (ws / "pkg" / "svc.py").write_text("def op(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
    (ws / "pkg" / "user.py").write_text(
        "from pkg.svc import op\n\n"
        "def run_op(x: int) -> int:\n"
        "    return op(x)\n\n"
        "def run_dyn(obj, attr: str) -> int:\n"
        "    return getattr(obj, attr)(1)\n",
        encoding="utf-8",
    )
    _git_init(ws)

    cfg = ConfigFingerprint(engine_version="1.0.0", extra=(("mode", "phase12c3"),))
    store1 = WholeGraphIndexStore(tmp_path / "wg1.db")
    store2 = WholeGraphIndexStore(tmp_path / "wg2.db")
    m1 = WholeGraphIndexBuilder(store1).build_full(ws, "python", config=cfg)
    WholeGraphIndexBuilder(store2).build_full(ws, "python", config=cfg)

    qe1 = WholeGraphQueryEngine(store1)
    res1 = qe1.query(ws, ["pkg/svc.py"], ["op"], config=cfg)
    res2 = WholeGraphQueryEngine(store2).query(ws, ["pkg/svc.py"], ["op"], config=cfg)
    assert res1.status == ReconstructionStatus.RECONSTRUCTED.value and res1.report is not None
    assert res2.report is not None

    # Exact 5-key MCP impacted_code contract preserved
    assert set(res1.report.impacted_code.keys()) == {
        "direct_callers",
        "tests_affected",
        "heuristic_candidates",
        "invariant_tests",
        "symbols_analyzed",
    }
    assert res1.report.impacted_code["direct_callers"] == ["pkg/user.py::run_op"]
    assert res1.report.graph_edges == res2.report.graph_edges

    # Strict dynamic boundary fails closed
    strict_res = qe1.query(ws, ["pkg/svc.py"], ["op"], config=cfg, strict_dynamic_rejection=True)
    assert strict_res.status == ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value

    # Stale index fail-closed until incremental rebuild
    (ws / "pkg" / "user.py").write_text(
        "from pkg.svc import op\n\ndef run_op(x: int) -> int:\n    return op(x) + 1\n",
        encoding="utf-8",
    )
    stale_res = qe1.query(ws, ["pkg/svc.py"], ["op"], config=cfg)
    assert stale_res.status == ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value
    WholeGraphIndexBuilder(store1).build_incremental(ws, "python", config=cfg)
    clean_res = qe1.query(ws, ["pkg/svc.py"], ["op"], config=cfg, strict_dynamic_rejection=True)
    assert clean_res.status == ReconstructionStatus.RECONSTRUCTED.value

    # Config fingerprint mismatch must fail closed
    cfg_other = ConfigFingerprint(engine_version="1.0.0", extra=(("mode", "other"),))
    assert qe1.query(ws, ["pkg/svc.py"], ["op"], config=cfg_other).status != ReconstructionStatus.RECONSTRUCTED.value

    # Pinned-reader consistency across concurrent incremental rename
    ws_id = m1.workspace_id
    assert ws_id
    with store1.open_pinned_read_session(ws_id) as (p_conn, p_gen):
        old_files_in_pin = {r[0] for r in p_conn.execute("SELECT rel_path FROM graph_file_metadata WHERE generation_id = ?", (p_gen,)).fetchall()}
        assert "pkg/user.py" in old_files_in_pin
        # Rename pkg/user.py -> pkg/renamed_user.py while reader holds pinned generation
        (ws / "pkg" / "renamed_user.py").write_text(
            "from pkg.svc import op\n\ndef run_renamed(x: int) -> int:\n    return op(x)\n",
            encoding="utf-8",
        )
        (ws / "pkg" / "user.py").unlink()
        WholeGraphIndexBuilder(store1).build_incremental(ws, "python", config=cfg)
        # Pinned reader still sees its exact immutable generation snapshot
        still_pinned = {r[0] for r in p_conn.execute("SELECT rel_path FROM graph_file_metadata WHERE generation_id = ?", (p_gen,)).fetchall()}
        assert "pkg/user.py" in still_pinned and "pkg/renamed_user.py" not in still_pinned

    # New query reflects renamed caller with zero stale references to old file
    renamed_res = qe1.query(ws, ["pkg/svc.py"], ["op"], config=cfg)
    assert renamed_res.status == ReconstructionStatus.RECONSTRUCTED.value and renamed_res.report is not None
    assert renamed_res.report.impacted_code["direct_callers"] == ["pkg/renamed_user.py::run_renamed"]
    assert not any("pkg/user.py" in e["source"] for e in renamed_res.report.graph_edges)

    # Delete caller completely -> incremental rebuild clears edges cleanly
    (ws / "pkg" / "renamed_user.py").unlink()
    WholeGraphIndexBuilder(store1).build_incremental(ws, "python", config=cfg)
    after_del = qe1.query(ws, ["pkg/svc.py"], ["op"], config=cfg)
    assert after_del.status == ReconstructionStatus.RECONSTRUCTED.value and after_del.report is not None
    assert after_del.report.impacted_code["direct_callers"] == []

    # Corrupt DB fails closed without fabricating output
    (tmp_path / "wg2.db").write_bytes(b"not a valid sqlite database!")
    corrupt_res = WholeGraphQueryEngine(store2).query(ws, ["pkg/svc.py"], ["op"], config=cfg)
    assert corrupt_res.status != ReconstructionStatus.RECONSTRUCTED.value
    assert corrupt_res.report is None


# ---------------------------------------------------------------------------
# Real-repo accuracy regression smoke tests for all 5 fixed failure classes
# ---------------------------------------------------------------------------


def test_real_repo_five_remediation_targets_accuracy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify real external_eval / holdout targets reflect all 5 Phase 12C.3 semantic accuracy fixes."""
    required = {
        "click": PI_LITE_ROOT / "external_eval" / "click_repo",
        "cobra": PI_LITE_ROOT / "external_eval" / "cobra_repo",
        "express": PI_LITE_ROOT / "external_eval" / "express_repo",
        "zod": PI_LITE_ROOT / "external_eval" / "zod_repo",
        "fmt": PI_LITE_ROOT / "external_eval" / "fmt_repo",
        "cpp_holdout": PI_LITE_ROOT / "tests" / "fixtures" / "phase11_semantic_holdout" / "cpp",
    }
    if not all(p.is_dir() for p in required.values()):
        pytest.skip("Required external_eval or holdout fixture directories missing")

    # 1. Python (click::format_filename): imports excluded from calls & direct_callers
    _, _, r_py = _build_and_query(tmp_path, monkeypatch, required["click"], "python", ["src/click/utils.py"], ["format_filename"], db_name="click.db")
    assert set(r_py.report.impacted_code["direct_callers"]) == {
        "src/click/exceptions.py::__init__",
        "src/click/types.py::convert",
        "src/click/utils.py::__repr__",
    }
    assert any(e["relationship"] == EdgeRelationship.EXPOSES_PACKAGE.value and e["source"] == "file:src/click/__init__.py" for e in r_py.report.graph_edges)

    # 2. Go (cobra::ExactArgs): all 1 prod + 16 test callers recovered
    _, _, r_go = _build_and_query(tmp_path, monkeypatch, required["cobra"], "go", ["args.go"], ["ExactArgs"], db_name="cobra.db")
    assert r_go.report.impacted_code["direct_callers"] == ["args.go::ExactValidArgs"]
    assert len(r_go.report.impacted_code["tests_affected"]) == 16

    # 3. JavaScript (express::lazyrouter): 4 static `this.lazyrouter()` + L496 conservative ambiguity
    _, _, r_js = _build_and_query(tmp_path, monkeypatch, required["express"], "javascript", ["lib/application.js"], ["lazyrouter"], db_name="express.db")
    assert set(r_js.report.impacted_code["direct_callers"]) == {
        "lib/application.js::app::all",
        "lib/application.js::app::param",
        "lib/application.js::app::route",
        "lib/application.js::app::use",
    }
    assert any(
        e["source"] == "symbol:anonymous@lib/application.js" and e["relationship"] == EdgeRelationship.CONNECTS_TO.value and e["confidence"] < 0.7
        for e in r_js.report.graph_edges
    )

    # 4. TypeScript (zod::safeParse): same-file ZodType::parse, isOptional, isNullable recovered
    _, _, r_ts = _build_and_query(tmp_path, monkeypatch, required["zod"], "typescript", ["src/types.ts"], ["safeParse"], db_name="zod.db")
    assert set(r_ts.report.impacted_code["direct_callers"]) == {
        "src/types.ts::ZodType::isNullable",
        "src/types.ts::ZodType::isOptional",
        "src/types.ts::ZodType::parse",
    }

    # 5a. C++ holdout (processInvoice): zero fabricated IBillingReceiver indirect dispatch
    _, _, r_cpp_h = _build_and_query(tmp_path, monkeypatch, required["cpp_holdout"], "cpp", ["include/billing_service.hpp"], ["processInvoice"], db_name="cpp_h.db")
    assert r_cpp_h.report.impacted_code["direct_callers"] == ["src/invoice_controller.cpp::InvoiceController::createInvoice"]
    assert not any("IBillingReceiver" in e["target"] for e in r_cpp_h.report.graph_edges)

    # 5b. C++ fmt (vformat): real header callers promoted out of include-guard conditional, FMT_ENABLE_IF renamed cleanly, os.cc stays conditional
    _, _, r_fmt = _build_and_query(tmp_path, monkeypatch, required["fmt"], "cpp", ["include/fmt/core.h"], ["vformat"], db_name="fmt.db")
    assert set(r_fmt.report.impacted_code["direct_callers"]) == {
        "include/fmt/color.h::format",
        "include/fmt/core.h::format",
        "include/fmt/format-inl.h::vsystem_error",
        "include/fmt/format.h::format",
        "include/fmt/xchar.h::format",
    }
    assert not any("FMT_ENABLE_IF" in e["source"] for e in r_fmt.report.graph_edges)
    os_edges = [e for e in r_fmt.report.graph_edges if e["source"] == "symbol:vwindows_error@src/os.cc"]
    assert len(os_edges) == 1 and os_edges[0]["is_conditional"] is True
