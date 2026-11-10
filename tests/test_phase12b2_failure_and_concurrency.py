"""test_phase12b2_failure_and_concurrency.py: Failure injection, concurrency, capacity & contract tests (Step 7)."""
from __future__ import annotations

from pathlib import Path
import subprocess

import pytest

from mcp_server.semantic_index import (
    FingerprintUnavailableError,
    GenerationConflictError,
    GenerationState,
    IncrementalIndexBuilder,
    Phase12B2InvalidationEngine,
    SemanticIndexError,
    SemanticIndexStore,
    canonical_workspace_id,
    capture_source_snapshot,
)


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, check=True)


def _setup_repo(ws: Path) -> None:
    ws.mkdir(parents=True, exist_ok=True)
    _git(ws, "init")
    _git(ws, "config", "user.email", "ci@pi-lite.local")
    _git(ws, "config", "user.name", "Pi Lite CI")
    (ws / "a.py").write_text("def a():\n    return 1\n", encoding="utf-8")
    (ws / "b.py").write_text("from a import a\ndef b():\n    return a()\n", encoding="utf-8")
    (ws / "c.py").write_text("def c():\n    return 3\n", encoding="utf-8")
    _git(ws, "add", ".")
    _git(ws, "commit", "-m", "init")


@pytest.mark.parametrize("stage", ["during_carry_forward", "during_rebuild", "before_publish"])
def test_step7_fault_injection_never_exposes_partial_generation_and_cold_fallback_succeeds(tmp_path: Path, stage: str) -> None:
    """Failures during carry-forward, rebuild, or before publication leave base generation authoritative."""
    ws = tmp_path / "repo"
    _setup_repo(ws)
    store = SemanticIndexStore(ws / ".pi_lite" / "idx.db")
    builder = IncrementalIndexBuilder(store)
    ws_id = canonical_workspace_id(ws)

    g1 = builder.build_full_generation(ws)
    (ws / "a.py").write_text("def a():\n    return 2\n", encoding="utf-8")

    # 1. With cold_fallback_on_error=False for carry-forward/before_publish -> raises cleanly & base remains intact
    with pytest.raises(RuntimeError, match="Injected fault"):
        builder.build_incremental_generation(
            ws,
            cold_fallback_on_error=False,
            fault_inject_stage=stage,
        )

    # Base generation must still be ACTIVE and queryable; failed generation must not be ACTIVE
    assert store.get_active_generation_id(ws_id) == g1.generation_id
    with store.open_pinned_read_session(ws_id) as r:
        assert r.generation.generation_id == g1.generation_id
        assert len(r.get_files()) == 3

    # 2. Recovery on restart leaves g1 ACTIVE and cleans up any BUILDING state
    rec = store.initialize()
    assert rec.healthy is True
    assert store.get_active_generation_id(ws_id) == g1.generation_id

    # 3. Clean incremental build succeeds right after failure
    g2 = builder.build_incremental_generation(ws)
    assert g2.mode == "incremental"
    assert store.get_active_generation_id(ws_id) == g2.generation_id


def test_step7_during_rebuild_failure_automatically_falls_back_to_cold_rebuild(tmp_path: Path) -> None:
    ws = tmp_path / "repo"
    _setup_repo(ws)
    store = SemanticIndexStore(ws / ".pi_lite" / "idx.db")
    builder = IncrementalIndexBuilder(store)
    builder.build_full_generation(ws)
    (ws / "a.py").write_text("def a():\n    return 100\n", encoding="utf-8")

    res = builder.build_incremental_generation(
        ws,
        cold_fallback_on_error=True,
        fault_inject_stage="during_rebuild",
    )
    assert res.mode == "fallback_full"
    assert "INCREMENTAL_EXTRACT_FALLBACK" in res.reason


def test_step7_pinned_reader_and_competing_writer_during_incremental_update(tmp_path: Path) -> None:
    ws = tmp_path / "repo"
    _setup_repo(ws)
    store = SemanticIndexStore(ws / ".pi_lite" / "idx.db")
    builder = IncrementalIndexBuilder(store)
    ws_id = canonical_workspace_id(ws)

    g1 = builder.build_full_generation(ws)
    (ws / "a.py").write_text("def a():\n    return 10\n", encoding="utf-8")

    # Pinned reader holds g1 while incremental g2 builds & publishes
    with store.open_pinned_read_session(ws_id) as pinned:
        assert pinned.generation.generation_id == g1.generation_id
        g2 = builder.build_incremental_generation(ws)
        assert g2.mode == "incremental"
        assert store.get_active_generation_id(ws_id) == g2.generation_id
        # Pinned reader STILL sees g1 file hash cleanly
        f_a_pinned = [f for f in pinned.get_files() if f.rel_path == "a.py"][0]
        with store.open_pinned_read_session(ws_id) as latest:
            f_a_new = [f for f in latest.get_files() if f.rel_path == "a.py"][0]
        assert f_a_pinned.content_sha256 != f_a_new.content_sha256

    # Close extra reader cleanly
    # Competing writer with stale expected_active=g1 cannot overwrite g2
    with pytest.raises(GenerationConflictError):
        builder.build_full_generation(
            ws,
            expected_active_generation_id=g1.generation_id,
            use_explicit_expected_active=True,
        )
    assert store.get_active_generation_id(ws_id) == g2.generation_id


def test_step7_unknown_state_and_storage_capacity_and_invalidation_hook(tmp_path: Path) -> None:
    # 1. Unknown/non-git source fails closed rather than trusting stale cache
    non_git = tmp_path / "non_git"
    non_git.mkdir()
    (non_git / "a.py").write_text("def a(): return 1\n", encoding="utf-8")
    store_ng = SemanticIndexStore(tmp_path / "ng.db")
    builder_ng = IncrementalIndexBuilder(store_ng)
    with pytest.raises(FingerprintUnavailableError):
        builder_ng.build_incremental_generation(non_git, allow_non_git_walk=False)

    # 2. Tight storage limit enforced
    ws = tmp_path / "cap_repo"
    _setup_repo(ws)
    tight_store = SemanticIndexStore(ws / ".pi_lite" / "tight.db", max_db_bytes=4096)
    tight_builder = IncrementalIndexBuilder(tight_store)
    with pytest.raises(SemanticIndexError, match="storage budget exceeded"):
        # First build fits if initialized small, then after initial writes >4KB fails closed
        tight_builder.build_full_generation(ws)
        (ws / "c.py").write_text("def c():\n    return 999\n", encoding="utf-8")
        tight_builder.build_incremental_generation(ws)

    # 3. Phase12B2InvalidationEngine matches transitive closure via hook contract
    ws2 = tmp_path / "hook_repo"
    _setup_repo(ws2)
    store2 = SemanticIndexStore(ws2 / ".pi_lite" / "idx.db")
    b2 = IncrementalIndexBuilder(store2)
    g = b2.build_full_generation(ws2)
    engine = Phase12B2InvalidationEngine(store2, canonical_workspace_id(ws2))
    scope = engine.compute_invalidation_scope(g.generation_id, ["a.py"])
    assert set(scope.dirty_closure_paths) == {"a.py", "b.py"}
    assert scope.requires_full_rebuild is False
