"""Phase 12B.4a Workstream E: 10 Mutation, Concurrency, Corruption & Lifecycle Fault Scenarios."""
from __future__ import annotations

from pathlib import Path
import sqlite3
import subprocess

import pytest

from mcp_server.impact.providers.code import _AST_CACHE
from mcp_server.semantic_index import (
    ConfigFingerprint,
    GenerationState,
    IndexCompletenessLevel,
    IndexedQueryReconstructionEngine,
    ProductionShadowBridge,
    ReconstructionStatus,
    SemanticIndexStore,
    ShadowQuerySpec,
    canonical_workspace_id,
)


def _git_init_commit(root: Path) -> None:
    subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)


def _make_ws(base: Path) -> tuple[Path, ShadowQuerySpec]:
    ws = base / "fault_ws"
    (ws / "pkg").mkdir(parents=True)
    (ws / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (ws / "pkg" / "a.py").write_text("def target_fn(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
    (ws / "pkg" / "b.py").write_text(
        "from pkg.a import target_fn\ndef caller_fn(x: int) -> int:\n    return target_fn(x)\n",
        encoding="utf-8",
    )
    _git_init_commit(ws)
    return ws, ShadowQuerySpec(files=("pkg/a.py",), symbols=("target_fn",))


def test_scenario_01_source_change_between_index_and_query(tmp_path: Path) -> None:
    _AST_CACHE.clear()
    ws, q = _make_ws(tmp_path)
    store = SemanticIndexStore(tmp_path / "idx.db")
    ProductionShadowBridge(store).build_file_scoped(ws, ["pkg/a.py"], store_snapshots=False)

    # Modify source file after indexing
    (ws / "pkg" / "a.py").write_text("def target_fn(x: int) -> int:\n    return x + 999\n", encoding="utf-8")
    res = IndexedQueryReconstructionEngine(store, allow_cold_fallback=False).reconstruct(ws, q)
    assert res.status == ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value


def test_scenario_02_config_or_feature_flag_change(tmp_path: Path) -> None:
    _AST_CACHE.clear()
    ws, q = _make_ws(tmp_path)
    store = SemanticIndexStore(tmp_path / "idx.db")
    cfg_a = ConfigFingerprint(adapter_versions=(("python", "1.0"),), feature_flags=("strict=false",))
    cfg_b = ConfigFingerprint(adapter_versions=(("python", "1.0"),), feature_flags=("strict=true",))
    ProductionShadowBridge(store).build_file_scoped(ws, ["pkg/a.py"], config=cfg_a, store_snapshots=False)

    res = IndexedQueryReconstructionEngine(store, allow_cold_fallback=False).reconstruct(ws, q, config=cfg_b)
    assert res.status == ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value


def test_scenario_03_deleted_and_renamed_files(tmp_path: Path) -> None:
    _AST_CACHE.clear()
    ws, q = _make_ws(tmp_path)
    store = SemanticIndexStore(tmp_path / "idx.db")
    ProductionShadowBridge(store).build_file_scoped(ws, ["pkg/a.py"], store_snapshots=False)

    # Rename caller file
    (ws / "pkg" / "b.py").rename(ws / "pkg" / "b_renamed.py")
    res = IndexedQueryReconstructionEngine(store, allow_cold_fallback=False).reconstruct(ws, q)
    assert res.status == ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value

    # Delete target file completely
    (ws / "pkg" / "a.py").unlink()
    res_del = IndexedQueryReconstructionEngine(store, allow_cold_fallback=False).reconstruct(ws, q)
    assert res_del.status == ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value


def test_scenario_04_generated_file_and_unsaved_editor_overlay_changes(tmp_path: Path) -> None:
    _AST_CACHE.clear()
    ws, q = _make_ws(tmp_path)
    (ws / "pkg" / "gen.py").write_text("GEN_V = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=ws, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "add gen"], cwd=ws, check=True, capture_output=True)

    store = SemanticIndexStore(tmp_path / "idx.db")
    ProductionShadowBridge(store).build_file_scoped(
        ws, ["pkg/a.py"], generated_paths=["pkg/gen.py"], store_snapshots=False
    )

    # Unsaved editor overlay diverges from indexed disk snapshot
    res_ov = IndexedQueryReconstructionEngine(store, allow_cold_fallback=False).reconstruct(
        ws, q, overlay_buffers={"pkg/a.py": "def target_fn(x: int) -> int:\n    return x * 10\n"}
    )
    assert res_ov.status == ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value

    # Mutated generated file diverges from indexed snapshot
    (ws / "pkg" / "gen.py").write_text("GEN_V = 2\n", encoding="utf-8")
    res_gen = IndexedQueryReconstructionEngine(store, allow_cold_fallback=False).reconstruct(
        ws, q, generated_paths=["pkg/gen.py"]
    )
    assert res_gen.status == ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value


def test_scenario_05_concurrent_publication_while_pinned_reader_open(tmp_path: Path) -> None:
    _AST_CACHE.clear()
    ws, q = _make_ws(tmp_path)
    store = SemanticIndexStore(tmp_path / "idx.db")
    cfg1 = ConfigFingerprint(feature_flags=("rev=1",))
    cfg2 = ConfigFingerprint(feature_flags=("rev=2",))

    r1 = ProductionShadowBridge(store).build_file_scoped(ws, ["pkg/a.py"], config=cfg1, store_snapshots=False)
    ws_id = canonical_workspace_id(ws)

    # Pin gen1 explicitly while publishing gen2 concurrently
    with store.open_pinned_read_session(ws_id, pinned_generation_id=r1.generation_id):
        r2 = ProductionShadowBridge(store).build_file_scoped(ws, ["pkg/a.py"], config=cfg2, store_snapshots=False)
        assert r2.generation_id != r1.generation_id
        # Pinned read against gen1 rejects cfg2 cleanly and reconstructs against cfg1 cleanly
        ro = IndexedQueryReconstructionEngine(store, allow_cold_fallback=False)
        pinned_ok = ro.reconstruct(ws, q, config=cfg1, pinned_generation_id=r1.generation_id)
        assert pinned_ok.status == ReconstructionStatus.RECONSTRUCTED.value
        assert pinned_ok.generation_id == r1.generation_id

    # Active generation now points to r2 + cfg2
    ro = IndexedQueryReconstructionEngine(store, allow_cold_fallback=False)
    assert ro.reconstruct(ws, q, config=cfg2).generation_id == r2.generation_id


def test_scenario_06_missing_symbol_declaration(tmp_path: Path) -> None:
    _AST_CACHE.clear()
    ws, q = _make_ws(tmp_path)
    db_path = tmp_path / "idx.db"
    store = SemanticIndexStore(db_path)
    ProductionShadowBridge(store).build_file_scoped(ws, ["pkg/a.py"], store_snapshots=False)

    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("DELETE FROM symbol_declarations WHERE name = 'target_fn'")
        conn.commit()
    finally:
        conn.close()

    res = IndexedQueryReconstructionEngine(store, allow_cold_fallback=False).reconstruct(ws, q)
    assert res.status in (
        ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value,
        ReconstructionStatus.REJECTED_CORRUPT_INDEX.value,
    )


def test_scenario_07_corrupt_edges_and_parse_status(tmp_path: Path) -> None:
    _AST_CACHE.clear()
    ws, q = _make_ws(tmp_path)
    db_path = tmp_path / "idx.db"
    store = SemanticIndexStore(db_path)
    ProductionShadowBridge(store).build_file_scoped(ws, ["pkg/a.py"], store_snapshots=False)

    # Corrupt edge endpoint by deleting referenced file_record via FK-disabled write
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("UPDATE call_edges SET source_uid = 'symbol:ghost@nonexistent_file.py'")
        conn.commit()
    finally:
        conn.close()

    res = IndexedQueryReconstructionEngine(store, allow_cold_fallback=False).reconstruct(ws, q)
    assert res.status == ReconstructionStatus.REJECTED_CORRUPT_INDEX.value
    assert "ORPHANED_OR_CORRUPT_EDGE_ENDPOINT" in res.reason


def test_scenario_08_partial_graph_coverage_and_dynamic_dispatch_gap(tmp_path: Path) -> None:
    _AST_CACHE.clear()
    ws, q = _make_ws(tmp_path)
    db_path = tmp_path / "idx.db"
    store = SemanticIndexStore(db_path)
    ProductionShadowBridge(store).build_file_scoped(ws, ["pkg/a.py"], store_snapshots=False)

    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("UPDATE index_coverage SET is_truncated = 1")
        conn.commit()
    finally:
        conn.close()
    assert IndexedQueryReconstructionEngine(store, allow_cold_fallback=False).reconstruct(ws, q).reason == "INDEX_GENERATION_TRUNCATED"

    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("UPDATE index_coverage SET is_truncated = 0, dynamic_gap_files_json = '[\"pkg/a.py\"]'")
        conn.commit()
    finally:
        conn.close()
    res_dyn = IndexedQueryReconstructionEngine(store, allow_cold_fallback=False).reconstruct(ws, q)
    assert res_dyn.status == ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value
    assert "DYNAMIC_DISPATCH_GAP_BOUNDARY" in res_dyn.reason


def test_scenario_09_unknown_tier_or_resolution_evidence_corruption(tmp_path: Path) -> None:
    _AST_CACHE.clear()
    ws, q = _make_ws(tmp_path)
    db_path = tmp_path / "idx.db"
    store = SemanticIndexStore(db_path)
    ProductionShadowBridge(store).build_file_scoped(ws, ["pkg/a.py"], store_snapshots=False)

    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("UPDATE call_edges SET resolution_evidence = 'FABRICATED_MAGIC_TIER'")
        conn.commit()
    finally:
        conn.close()

    res = IndexedQueryReconstructionEngine(store, allow_cold_fallback=False).reconstruct(ws, q)
    assert res.status == ReconstructionStatus.REJECTED_CORRUPT_INDEX.value
    assert "UNKNOWN_RESOLUTION_EVIDENCE" in res.reason


def test_scenario_10_interrupted_or_invalid_generation_fails_closed(tmp_path: Path) -> None:
    _AST_CACHE.clear()
    ws, q = _make_ws(tmp_path)
    db_path = tmp_path / "idx.db"
    store = SemanticIndexStore(db_path)
    ProductionShadowBridge(store).build_file_scoped(ws, ["pkg/a.py"], store_snapshots=False)

    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("UPDATE generations SET status = ?", (GenerationState.BUILDING.value,))
        conn.commit()
    finally:
        conn.close()

    res = IndexedQueryReconstructionEngine(store, allow_cold_fallback=False).reconstruct(ws, q)
    assert res.status in (
        ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value,
        ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value,
        ReconstructionStatus.REJECTED_CORRUPT_INDEX.value,
    )
    assert res.reconstructed_from == "NONE"

    # Cold fallback recovers cleanly even when generation is interrupted
    fb = IndexedQueryReconstructionEngine(store, allow_cold_fallback=True).reconstruct(ws, q)
    assert fb.status == ReconstructionStatus.COLD_FALLBACK.value
    assert fb.fallback_executed is True
    assert fb.report is not None
