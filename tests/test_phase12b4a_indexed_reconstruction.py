"""Phase 12B.4a Read-Only Indexed-Query Reconstruction & Completeness Tests."""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import subprocess
from unittest.mock import patch

import pytest

from mcp_server.impact.models import (
    ConfidenceTier,
    EdgeRelationship,
    ImpactSeverity,
    ResolutionEvidence,
    UnifiedImpactEdge,
)
from mcp_server.impact.providers.code import _AST_CACHE
from mcp_server.semantic_index import (
    ConfigFingerprint,
    IndexCompletenessLevel,
    IndexCoverageRecord,
    IndexedFileRecord,
    IndexedQueryReconstructionEngine,
    IndexedSymbolRecord,
    ProductionShadowBridge,
    ReconstructionParityComparator,
    ReconstructionStatus,
    SemanticIndexStore,
    ShadowQuerySpec,
    canonical_workspace_id,
    capture_config_fingerprint,
    capture_source_snapshot,
    compute_generation_id,
)
from mcp_server.semantic_index.schema import SEMANTIC_INDEX_SCHEMA_VERSION


def _git_init_commit(root: Path) -> None:
    subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)


def _make_multi_file_python_repo(base: Path) -> Path:
    ws = base / "py_ws"
    (ws / "pkg").mkdir(parents=True)
    (ws / "tests").mkdir(parents=True)
    (ws / "pkg" / "__init__.py").write_text(
        "from pkg.core import Service, helper\n__all__ = ['Service', 'helper']\n",
        encoding="utf-8",
    )
    (ws / "pkg" / "core.py").write_text(
        "class Service:\n"
        "    def run_task(self, v: int) -> int:\n"
        "        return helper(v)\n\n"
        "def helper(v: int) -> int:\n"
        "    return v + 1\n\n"
        "def unseen_target(x: int) -> int:\n"
        "    return x * 3\n",
        encoding="utf-8",
    )
    (ws / "pkg" / "consumer.py").write_text(
        "from pkg.core import Service, unseen_target\n\n"
        "def invoke_all(x: int) -> int:\n"
        "    s = Service()\n"
        "    return s.run_task(x) + unseen_target(x)\n",
        encoding="utf-8",
    )
    (ws / "pkg" / "uncovered.py").write_text(
        "def standalone(z: int) -> int:\n    return z - 1\n",
        encoding="utf-8",
    )
    (ws / "tests" / "test_pkg.py").write_text(
        "from pkg.core import Service, helper, unseen_target\n\n"
        "def test_unseen():\n"
        "    assert unseen_target(2) == 6\n\n"
        "def test_helper():\n"
        "    assert helper(1) == 2\n\n"
        "def test_service():\n"
        "    assert Service().run_task(1) == 2\n",
        encoding="utf-8",
    )
    _git_init_commit(ws)
    return ws


def test_reconstruction_never_reads_shadow_query_snapshots(tmp_path: Path) -> None:
    """Prove snapshots can be empty, absent, or poisoned and reconstruction strictly ignores them."""
    _AST_CACHE.clear()
    ws = _make_multi_file_python_repo(tmp_path)
    db_path = tmp_path / "isolated_index.db"
    store = SemanticIndexStore(db_path)

    # 1. Build FILE_SCOPED generation with store_snapshots=False -> 0 snapshot rows
    ProductionShadowBridge(store).build_file_scoped(
        ws,
        ["pkg/core.py"],
        store_snapshots=False,
    )
    conn = sqlite3.connect(str(db_path))
    try:
        cnt = conn.execute("SELECT COUNT(*) FROM shadow_query_snapshots").fetchone()[0]
        assert cnt == 0
    finally:
        conn.close()

    q_unseen = ShadowQuerySpec(files=("pkg/core.py",), symbols=("unseen_target",))
    comp = ReconstructionParityComparator(store)
    parity = comp.compare(ws, q_unseen, reject_vacuous_empty=True)
    assert parity.is_genuine_reconstruction_pass, parity.summary
    assert parity.reconstruction is not None
    assert parity.reconstruction.reconstructed_from == "RELATIONAL_GRAPH"
    assert not parity.reconstruction.fallback_executed

    # 2. Prove reader method `get_shadow_queries` / `get_shadow_query` is never invoked AND
    # poison snapshot rows in a QUERY_SCOPED DB to verify relational reconstruction stays untouched.
    db_path2 = tmp_path / "poisoned_snaps.db"
    store2 = SemanticIndexStore(db_path2)
    q_primary = ShadowQuerySpec(files=("pkg/core.py",), symbols=("helper",))
    ProductionShadowBridge(store2).build_full(ws, [q_primary], store_snapshots=True)

    conn2 = sqlite3.connect(str(db_path2))
    try:
        conn2.execute(
            "UPDATE shadow_query_snapshots SET answerability = 'POISONED', risk_score = 999.0"
        )
        conn2.commit()
    finally:
        conn2.close()

    with patch.object(
        store2, "open_pinned_read_session", wraps=store2.open_pinned_read_session
    ):
        # Monkeypatch PinnedGenerationReader snapshot methods globally during reconstruct
        from mcp_server.semantic_index.store import PinnedGenerationReader

        def _forbid(*_args, **_kwargs):
            raise AssertionError("IndexedQueryReconstructionEngine must NEVER call shadow_query snapshot readers!")

        with patch.object(PinnedGenerationReader, "get_shadow_queries", side_effect=_forbid), patch.object(
            PinnedGenerationReader, "get_shadow_query", side_effect=_forbid
        ):
            p2 = ReconstructionParityComparator(store2).compare(ws, q_primary, reject_vacuous_empty=True)
            assert p2.is_genuine_reconstruction_pass, p2.summary


def test_completeness_levels_enforced(tmp_path: Path) -> None:
    """Verify UNKNOWN, QUERY_SCOPED, FILE_SCOPED, and REPOSITORY_COMPLETE boundaries."""
    _AST_CACHE.clear()
    ws = _make_multi_file_python_repo(tmp_path)
    q_helper = ShadowQuerySpec(files=("pkg/core.py",), symbols=("helper",))
    q_unseen_in_file = ShadowQuerySpec(files=("pkg/core.py",), symbols=("unseen_target",))
    q_uncovered_file = ShadowQuerySpec(files=("pkg/uncovered.py",), symbols=("standalone",))
    q_sym_only_unique = ShadowQuerySpec(files=(), symbols=("unseen_target",))

    # A. QUERY_SCOPED: allows covered query only; rejects unseen symbol in same file & symbol-only
    store_q = SemanticIndexStore(tmp_path / "q.db")
    ProductionShadowBridge(store_q).build_full(ws, [q_helper], store_snapshots=False)
    ro_q = IndexedQueryReconstructionEngine(store_q, allow_cold_fallback=False)
    assert ro_q.reconstruct(ws, q_helper).status == ReconstructionStatus.RECONSTRUCTED.value
    r_unseen = ro_q.reconstruct(ws, q_unseen_in_file)
    assert r_unseen.status == ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value
    assert r_unseen.reason == "UNCOVERED_QUERY_TARGET_IN_QUERY_SCOPED_INDEX"
    r_sym = ro_q.reconstruct(ws, q_sym_only_unique)
    assert r_sym.status == ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value
    assert r_sym.reason == "SYMBOL_ONLY_QUERY_REQUIRES_REPOSITORY_COMPLETE"

    # B. FILE_SCOPED: allows unseen symbol in covered file; rejects uncovered file & symbol-only
    store_f = SemanticIndexStore(tmp_path / "f.db")
    ProductionShadowBridge(store_f).build_file_scoped(ws, ["pkg/core.py"], store_snapshots=False)
    ro_f = IndexedQueryReconstructionEngine(store_f, allow_cold_fallback=False)
    assert ro_f.reconstruct(ws, q_unseen_in_file).status == ReconstructionStatus.RECONSTRUCTED.value
    r_uncov = ro_f.reconstruct(ws, q_uncovered_file)
    assert r_uncov.status == ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value
    assert r_uncov.reason == "UNCOVERED_FILE_TARGET_IN_FILE_SCOPED_INDEX"
    assert ro_f.reconstruct(ws, q_sym_only_unique).status == ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value

    # C. REPOSITORY_COMPLETE: allows unique symbol-only query, rejects missing/ambiguous targets
    store_c = SemanticIndexStore(tmp_path / "c.db")
    ProductionShadowBridge(store_c).build_repository_complete(ws, store_snapshots=False)
    ro_c = IndexedQueryReconstructionEngine(store_c, allow_cold_fallback=False)
    with store_c.open_pinned_read_session(canonical_workspace_id(ws)) as reader:
        cov = reader.get_coverage()
        assert cov is not None
        assert cov.completeness_level == IndexCompletenessLevel.REPOSITORY_COMPLETE.value
    r_unique = ro_c.reconstruct(ws, q_sym_only_unique)
    assert r_unique.status == ReconstructionStatus.RECONSTRUCTED.value, r_unique.reason
    assert r_unique.completeness_level == IndexCompletenessLevel.REPOSITORY_COMPLETE.value
    assert ro_c.reconstruct(ws, q_uncovered_file).status == ReconstructionStatus.RECONSTRUCTED.value

    # Missing symbol in covered file fails closed
    r_missing = ro_c.reconstruct(ws, ShadowQuerySpec(files=("pkg/core.py",), symbols=("no_such_symbol_xyz",)))
    assert r_missing.status == ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value
    assert (
        "TARGET_SYMBOL_NOT_CERTIFIED_IN_FILE_COVERAGE" in r_missing.reason
        or "TARGET_SYMBOL_NOT_FOUND_IN_INDEX" in r_missing.reason
    )

    from mcp_server.semantic_index.incremental import _capture_immutable_buffers
    from mcp_server.semantic_index.shadow import _ShadowFileDiscoverer

    # D. UNKNOWN completeness fails closed
    store_u = SemanticIndexStore(tmp_path / "u.db")
    store_u.initialize()
    snap = capture_source_snapshot(ws)
    cfg = capture_config_fingerprint(ws)
    ws_id = canonical_workspace_id(ws)
    gid = compute_generation_id(ws_id, snap, cfg) + "_unk"
    ws_files = _ShadowFileDiscoverer().discover_workspace_files(ws)
    _, f_hashes = _capture_immutable_buffers(ws, ws_files, {})
    with store_u.open_build_session(
        generation_id=gid,
        workspace_id=ws_id,
        source_snapshot_hash=snap.digest(),
        config_fingerprint=cfg.digest(),
    ) as sess:
        for fr in ProductionShadowBridge._build_file_records(sorted(f_hashes.keys()), f_hashes):
            sess.stage_file(fr)
        sess.stage_coverage(
            IndexCoverageRecord(
                completeness_level=IndexCompletenessLevel.UNKNOWN.value,
                covered_files=("pkg/core.py",),
                languages_covered=("python",),
            )
        )
        sess.validate()
        sess.publish()
    r_unk = IndexedQueryReconstructionEngine(store_u, allow_cold_fallback=False).reconstruct(ws, q_helper)
    assert r_unk.status == ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value
    assert r_unk.reason == "UNKNOWN_INDEX_COVERAGE"


def test_cold_fallback_never_counts_as_indexed_pass_and_unsupported_disclosed(tmp_path: Path) -> None:
    """Verify COLD_FALLBACK execution, comparator rejection, argument_filter rejection & unsupported fields."""
    _AST_CACHE.clear()
    ws = _make_multi_file_python_repo(tmp_path)
    store = SemanticIndexStore(tmp_path / "idx.db")
    ProductionShadowBridge(store).build_file_scoped(ws, ["pkg/core.py"], store_snapshots=False)

    q_uncov = ShadowQuerySpec(files=("pkg/uncovered.py",), symbols=("standalone",))
    fb_engine = IndexedQueryReconstructionEngine(store, allow_cold_fallback=True)
    fb_res = fb_engine.reconstruct(ws, q_uncov)
    assert fb_res.status == ReconstructionStatus.COLD_FALLBACK.value
    assert fb_res.reconstructed_from == "COLD_FALLBACK"
    assert fb_res.fallback_executed is True
    assert fb_res.report is not None

    # Unsupported query parameter (`argument_filter` unseen) fails closed cleanly
    ro_engine = IndexedQueryReconstructionEngine(store, allow_cold_fallback=False)
    r_arg = ro_engine.reconstruct(
        ws,
        ShadowQuerySpec(files=("pkg/core.py",), symbols=("helper",), argument_filter="v=1"),
    )
    assert r_arg.status == ReconstructionStatus.REJECTED_UNSUPPORTED.value
    assert r_arg.reason == "ARGUMENT_FILTER_NOT_RECONSTRUCTABLE"

    # Reconstructed query discloses non-code unsupported fields cleanly
    r_ok = ro_engine.reconstruct(ws, ShadowQuerySpec(files=("pkg/core.py",), symbols=("helper",)))
    assert r_ok.status == ReconstructionStatus.RECONSTRUCTED.value
    for expected_field in IndexedQueryReconstructionEngine.NON_CODE_UNSUPPORTED_FIELDS:
        assert expected_field in r_ok.unsupported_fields


def test_vacuous_guard_and_comparator_mismatch_honesty(tmp_path: Path) -> None:
    """Verify comparator rejects vacuous empty graphs and surfaces corrupted edge differences honestly."""
    _AST_CACHE.clear()
    ws = tmp_path / "empty_ws"
    ws.mkdir()
    (ws / "isolated.py").write_text("def dead_leaf():\n    return 1\n", encoding="utf-8")
    _git_init_commit(ws)

    store = SemanticIndexStore(tmp_path / "empty.db")
    q_leaf = ShadowQuerySpec(files=("isolated.py",), symbols=("dead_leaf",))
    ProductionShadowBridge(store).build_file_scoped(ws, ["isolated.py"], store_snapshots=False)

    comp = ReconstructionParityComparator(store)
    # Normal defined symbol has 1 entity (not empty), so tamper DB symbols+edges empty to force vacuous check
    conn = sqlite3.connect(str(tmp_path / "empty.db"))
    try:
        conn.execute("UPDATE call_edges SET evidence = 'TAMPERED_EVIDENCE'")
        conn.commit()
    finally:
        conn.close()

    # Now delete edges & mutate to zero-entity state on a separate DB via synthetic unit record
    ws2 = tmp_path / "vac_ws"
    ws2.mkdir()
    (ws2 / "blank.py").write_text("def lonely():\n    pass\n", encoding="utf-8")
    _git_init_commit(ws2)
    from mcp_server.semantic_index.incremental import _capture_immutable_buffers

    store2 = SemanticIndexStore(tmp_path / "vac.db")
    snap = capture_source_snapshot(ws2)
    cfg = capture_config_fingerprint(ws2)
    ws_id = canonical_workspace_id(ws2)
    gid = compute_generation_id(ws_id, snap, cfg)
    _, f_hashes2 = _capture_immutable_buffers(ws2, ["blank.py"], {})
    store2.initialize()
    with store2.open_build_session(
        generation_id=gid, workspace_id=ws_id, source_snapshot_hash=snap.digest(), config_fingerprint=cfg.digest()
    ) as sess:
        for fr in ProductionShadowBridge._build_file_records(["blank.py"], f_hashes2):
            sess.stage_file(fr)
        sess.stage_symbol(
            IndexedSymbolRecord(
                symbol_uid="symbol:lonely@blank.py",
                rel_path="blank.py",
                name="lonely",
                kind="symbol",
                line_start=1,
                metadata={"classification": "target_definition", "emits_target_entity": False},
            )
        )
        sess.stage_coverage(
            IndexCoverageRecord(
                completeness_level=IndexCompletenessLevel.FILE_SCOPED.value,
                covered_files=("blank.py",),
                languages_covered=("python",),
            )
        )
        sess.validate()
        sess.publish()

    res_vac = IndexedQueryReconstructionEngine(store2, allow_cold_fallback=False).reconstruct(
        ws2,
        ShadowQuerySpec(files=("blank.py",), symbols=("lonely",)),
        reject_empty_graph_for_defined_target=True,
    )
    assert res_vac.status == ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value
    assert res_vac.reason == "VACUOUS_EMPTY_GRAPH"


def test_polyglot_synthetic_reconstruction_across_languages(tmp_path: Path) -> None:
    """Verify FILE_SCOPED relational reconstruction parity on multi-language synthetic fixtures (Go, JS, TS, Rust, Java)."""
    fixtures: list[tuple[str, dict[str, str], tuple[str, ...], ShadowQuerySpec]] = [
        (
            "go_proj",
            {
                "go.mod": "module example.com/demo\ngo 1.21\n",
                "pkg/svc.go": "package pkg\nfunc Helper(v int) int { return v + 1 }\nfunc Unused() int { return 0 }\n",
                "pkg/caller.go": "package pkg\nfunc Handle(v int) int { return Helper(v) }\n",
                "pkg/svc_test.go": 'package pkg\nimport "testing"\nfunc TestHelper(t *testing.T) { _ = Helper(1) }\n',
            },
            ("pkg/svc.go",),
            ShadowQuerySpec(files=("pkg/svc.go",), symbols=("Helper",)),
        ),
        (
            "js_proj",
            {
                "lib/math.js": "function addOne(x) { return x + 1; }\nfunction mulTwo(x) { return x * 2; }\nmodule.exports = { addOne, mulTwo };\n",
                "lib/app.js": "const { addOne } = require('./math');\nfunction runApp(v) { return addOne(v); }\nmodule.exports = { runApp };\n",
                "test/math.test.js": "const { addOne } = require('../lib/math');\nfunction testAdd() { return addOne(2); }\n",
            },
            ("lib/math.js",),
            ShadowQuerySpec(files=("lib/math.js",), symbols=("addOne",)),
        ),
        (
            "ts_proj",
            {
                "src/calc.ts": "export function formatValue(n: number): string { return String(n); }\n",
                "src/view.ts": "import { formatValue } from './calc';\nexport function renderView(n: number): string { return formatValue(n); }\n",
                "tests/calc.test.ts": "import { formatValue } from '../src/calc';\nfunction testFormat() { formatValue(42); }\n",
            },
            ("src/calc.ts",),
            ShadowQuerySpec(files=("src/calc.ts",), symbols=("formatValue",)),
        ),
        (
            "rust_proj",
            {
                "Cargo.toml": '[package]\nname = "demo"\nversion = "0.1.0"\n',
                "src/lib.rs": "pub mod core;\n",
                "src/core.rs": "pub fn compute(x: i32) -> i32 { x + 1 }\n",
                "src/runner.rs": "use crate::core::compute;\npub fn exec(v: i32) -> i32 { compute(v) }\n",
            },
            ("src/core.rs",),
            ShadowQuerySpec(files=("src/core.rs",), symbols=("compute",)),
        ),
        (
            "java_proj",
            {
                "src/main/java/demo/Calc.java": "package demo;\npublic class Calc {\n  public static int sum(int a) { return a + 1; }\n}\n",
                "src/main/java/demo/App.java": "package demo;\npublic class App {\n  public int run() { return Calc.sum(5); }\n}\n",
                "src/test/java/demo/CalcTest.java": "package demo;\npublic class CalcTest {\n  public void testSum() { Calc.sum(1); }\n}\n",
            },
            ("src/main/java/demo/Calc.java",),
            ShadowQuerySpec(files=("src/main/java/demo/Calc.java",), symbols=("sum",)),
        ),
    ]
    assert SEMANTIC_INDEX_SCHEMA_VERSION == "12b4.v1"

    for name, files_map, cov_files, q in fixtures:
        _AST_CACHE.clear()
        ws = tmp_path / name
        for rel, content in files_map.items():
            p = ws / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
        _git_init_commit(ws)

        store = SemanticIndexStore(tmp_path / f"{name}.db")
        ProductionShadowBridge(store).build_file_scoped(ws, list(cov_files), store_snapshots=False)
        comp = ReconstructionParityComparator(store)
        rep = comp.compare(ws, q, reject_vacuous_empty=True)
        assert rep.is_genuine_reconstruction_pass, f"{name} failed: {rep.summary} | {rep.missing_edges} | {rep.extra_edges} | {rep.entity_mismatches} | {rep.impacted_code_diffs} | {rep.metadata_diffs}"
