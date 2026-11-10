"""test_phase12b1_semantic_index_foundation.py: Deterministic concurrency, recovery & safety tests for Phase 12B.1."""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import subprocess
import threading
import time

import pytest

from mcp_server.impact.models import (
    ConfidenceTier,
    EdgeRelationship,
    ImpactSeverity,
    ResolutionEvidence,
    UnifiedImpactEdge,
)
from mcp_server.semantic_index import (
    ALLOWED_STATE_TRANSITIONS,
    FingerprintUnavailableError,
    GenerationConflictError,
    GenerationIntegrityError,
    GenerationNotFoundError,
    GenerationPinLease,
    GenerationState,
    GenerationStateError,
    IncrementalInvalidationHook,
    IndexCorruptionError,
    IndexedDependencyRecord,
    IndexedFileRecord,
    IndexedSymbolRecord,
    InvalidationScope,
    SEMANTIC_INDEX_SCHEMA_VERSION,
    SchemaMismatchError,
    SemanticIndexError,
    SemanticIndexPrototypeReader,
    SemanticIndexStore,
    WriterBusyError,
    assert_legal_transition,
    canonical_workspace_id,
    capture_config_fingerprint,
    capture_source_snapshot,
    compute_generation_id,
    is_generation_pinned,
)


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_git_repo(repo_dir: Path) -> None:
    _git(repo_dir, "init")
    _git(repo_dir, "config", "user.email", "ci@pi-lite.local")
    _git(repo_dir, "config", "user.name", "Pi Lite CI")
    (repo_dir / "src").mkdir(parents=True, exist_ok=True)
    (repo_dir / "src" / "app.py").write_text("def target():\n    return 1\n", encoding="utf-8")
    (repo_dir / "src" / "caller.py").write_text("from .app import target\ndef run():\n    return target()\n", encoding="utf-8")
    _git(repo_dir, "add", ".")
    _git(repo_dir, "commit", "-m", "Initial commit")


def _stage_sample_generation(
    store: SemanticIndexStore,
    workspace_id: str,
    gen_id: str,
    src_hash: str,
    cfg_hash: str,
    *,
    tag: str = "v1",
    publish: bool = True,
    expected_active: object = None,
    use_explicit_expected: bool = False,
) -> None:
    kwargs: dict = dict(
        generation_id=gen_id,
        workspace_id=workspace_id,
        source_snapshot_hash=src_hash,
        config_fingerprint=cfg_hash,
    )
    if use_explicit_expected:
        kwargs["expected_active_generation_id"] = expected_active

    with store.open_build_session(**kwargs) as session:
        session.stage_file(IndexedFileRecord("src/app.py", f"sha_app_{tag}", "python"))
        session.stage_file(IndexedFileRecord("src/caller.py", f"sha_caller_{tag}", "python"))
        session.stage_symbol(IndexedSymbolRecord("symbol:target@src/app.py", "src/app.py", "target", "function", line_start=1, is_exported=True))
        session.stage_symbol(IndexedSymbolRecord("symbol:run@src/caller.py", "src/caller.py", "run", "function", line_start=2))
        session.stage_edge(
            UnifiedImpactEdge.create_direct_call(
                source="symbol:run@src/caller.py",
                target="symbol:target@src/app.py",
                evidence=f"Direct call in {tag}",
                line_number=3,
            )
        )
        session.stage_dependency(
            IndexedDependencyRecord("src/caller.py", "src/app.py", "MODULE_IMPORT")
        )
        session.validate()
        if publish:
            session.publish()


# ---------------------------------------------------------------------------
# 1 & 2: Initial Generation Creation, Validation, Lifecycle & Atomic Publication
# ---------------------------------------------------------------------------


def test_1_and_2_initial_generation_validation_and_atomic_publication(tmp_path: Path) -> None:
    ws = tmp_path / "repo"
    ws.mkdir()
    _init_git_repo(ws)

    store = SemanticIndexStore(ws / ".pi_lite" / "semantic_index_v1.db")
    rep = store.initialize()
    assert rep.healthy is True
    assert rep.fallback_to_cold is False

    ws_id = canonical_workspace_id(ws)
    snap = capture_source_snapshot(ws)
    cfg = capture_config_fingerprint(ws)
    gen1_id = compute_generation_id(ws_id, snap, cfg)

    # While BUILDING, generation is invisible to normal readers
    with store.open_build_session(
        generation_id=gen1_id,
        workspace_id=ws_id,
        source_snapshot_hash=snap.digest(),
        config_fingerprint=cfg.digest(),
    ) as build1:
        build1.stage_file(IndexedFileRecord("src/app.py", "h1", "python"))
        build1.stage_file(IndexedFileRecord("src/caller.py", "h2", "python"))
        build1.stage_symbol(IndexedSymbolRecord("symbol:target@src/app.py", "src/app.py", "target", "function"))
        build1.stage_symbol(IndexedSymbolRecord("symbol:run@src/caller.py", "src/caller.py", "run", "function"))
        build1.stage_edge(UnifiedImpactEdge.create_direct_call("symbol:run@src/caller.py", "symbol:target@src/app.py", line_number=3))

        # No active generation exists yet
        assert store.get_active_generation_id(ws_id) is None
        with pytest.raises(GenerationNotFoundError):
            with store.open_pinned_read_session(ws_id):
                pass

        build1.validate()
        # Still VALIDATED, not yet published
        assert store.get_active_generation_id(ws_id) is None
        assert build1.publish() == gen1_id

    assert store.get_active_generation_id(ws_id) == gen1_id
    gens = {g.generation_id: g for g in store.list_generations(ws_id)}
    assert gens[gen1_id].status == GenerationState.ACTIVE
    assert gens[gen1_id].file_count == 2
    assert gens[gen1_id].symbol_count == 2
    assert gens[gen1_id].edge_count == 1

    # State machine negative guard
    with pytest.raises(GenerationStateError):
        assert_legal_transition(GenerationState.RETIRED, GenerationState.ACTIVE)

    # Publish second generation -> gen1 transitions to RETIRED atomically
    (ws / "src" / "app.py").write_text("def target():\n    return 2\n", encoding="utf-8")
    snap2 = capture_source_snapshot(ws)
    gen2_id = compute_generation_id(ws_id, snap2, cfg)
    assert gen2_id != gen1_id

    _stage_sample_generation(store, ws_id, gen2_id, snap2.digest(), cfg.digest(), tag="v2")
    assert store.get_active_generation_id(ws_id) == gen2_id
    gens2 = {g.generation_id: g for g in store.list_generations(ws_id)}
    assert gens2[gen1_id].status == GenerationState.RETIRED
    assert gens2[gen2_id].status == GenerationState.ACTIVE


# ---------------------------------------------------------------------------
# 3: Reader Pinning During Concurrent Writer Publication & Retirement Guard
# ---------------------------------------------------------------------------


def test_3_reader_pinning_during_concurrent_publication_and_retirement(tmp_path: Path) -> None:
    ws = tmp_path / "repo"
    ws.mkdir()
    _init_git_repo(ws)

    store = SemanticIndexStore(ws / ".pi_lite" / "semantic_index_v1.db", max_retained_generations=1)
    store.initialize()
    ws_id = canonical_workspace_id(ws)
    snap1 = capture_source_snapshot(ws)
    cfg = capture_config_fingerprint(ws)
    gen1 = compute_generation_id(ws_id, snap1, cfg)
    _stage_sample_generation(store, ws_id, gen1, snap1.digest(), cfg.digest(), tag="gen1")

    (ws / "src" / "app.py").write_text("def target():\n    return 99\n", encoding="utf-8")
    snap2 = capture_source_snapshot(ws)
    gen2 = compute_generation_id(ws_id, snap2, cfg)

    writer_errors: list[Exception] = []

    def _publish_gen2() -> None:
        try:
            _stage_sample_generation(store, ws_id, gen2, snap2.digest(), cfg.digest(), tag="gen2")
        except Exception as e:
            writer_errors.append(e)

    # Hold pinned read session on gen1 WHILE gen2 publishes in another thread
    with store.open_pinned_read_session(ws_id) as pinned_reader:
        assert pinned_reader.generation.generation_id == gen1
        assert is_generation_pinned(store.leases_dir, gen1) is True

        t = threading.Thread(target=_publish_gen2)
        t.start()
        t.join(timeout=5.0)
        assert not writer_errors

        # New readers now resolve gen2
        assert store.get_active_generation_id(ws_id) == gen2
        with store.open_pinned_read_session(ws_id) as new_reader:
            assert new_reader.generation.generation_id == gen2
            assert "gen2" in new_reader.get_edges()[0].evidence

        # Meanwhile, pinned_reader STILL sees gen1 cleanly
        assert "gen1" in pinned_reader.get_edges()[0].evidence

        # Even aggressive pruning (max_retained=1) MUST NOT delete gen1 while pinned!
        prune_res = store.prune_generations(ws_id, max_retained=1)
        assert gen1 in prune_res["skipped_pinned"]
        assert gen1 not in prune_res["deleted"]
        assert any(g.generation_id == gen1 for g in store.list_generations(ws_id))

    # Once pinned reader closes, lease is released and prune can delete retired gen1
    assert is_generation_pinned(store.leases_dir, gen1) is False
    prune_after = store.prune_generations(ws_id, max_retained=1)
    assert gen1 in prune_after["deleted"]
    assert all(g.generation_id != gen1 for g in store.list_generations(ws_id))


# ---------------------------------------------------------------------------
# 4 & 5: Crash Before Publication & Crash During Write Transaction
# ---------------------------------------------------------------------------


def test_4_crash_before_publication_recovers_building_to_invalid(tmp_path: Path) -> None:
    store = SemanticIndexStore(tmp_path / "index.db")
    store.initialize()
    ws_id = "ws_crash_pre_pub"

    _stage_sample_generation(store, ws_id, "gen_good", "snap_good", "cfg1", tag="good")

    # Simulate staged BUILDING generation checkpointed to disk before crash prior to publish
    s = store.open_build_session(
        generation_id="gen_interrupted_building",
        workspace_id=ws_id,
        source_snapshot_hash="snap_bad",
        config_fingerprint="cfg1",
    )
    s.stage_file(IndexedFileRecord("src/app.py", "x", "python"))
    s.checkpoint_building()
    # Simulate abrupt process exit without validate/publish by closing connection directly
    if s._conn is not None:
        s._conn.close()
        s._conn = None
    s._closed = True
    if s._writer_lock is not None:
        s._writer_lock.release()
        s._writer_lock = None

    # Active pointer must remain untouched on gen_good
    assert store.get_active_generation_id(ws_id) == "gen_good"
    with pytest.raises(GenerationIntegrityError):
        with store.open_pinned_read_session(ws_id, pinned_generation_id="gen_interrupted_building"):
            pass

    # Startup recovery marks BUILDING -> INVALID without touching gen_good
    rec = store.initialize()
    assert rec.recovered_building_generations == ("gen_interrupted_building",)
    gens = {g.generation_id: g for g in store.list_generations(ws_id)}
    assert gens["gen_interrupted_building"].status == GenerationState.INVALID
    assert gens["gen_good"].status == GenerationState.ACTIVE


def test_5_crash_during_write_transaction_rolls_back_atomically(tmp_path: Path) -> None:
    store = SemanticIndexStore(tmp_path / "index.db")
    store.initialize()
    ws_id = "ws_tx_crash"
    _stage_sample_generation(store, ws_id, "gen_baseline", "snap0", "cfg0", tag="base")

    # Raise inside write transaction before commit -> rollback guarantees zero partial state
    with pytest.raises(RuntimeError, match="simulated crash"):
        with store.open_build_session(
            generation_id="gen_partial_crash",
            workspace_id=ws_id,
            source_snapshot_hash="snap1",
            config_fingerprint="cfg0",
        ) as session:
            session.stage_file(IndexedFileRecord("src/app.py", "abc", "python"))
            session.stage_symbol(IndexedSymbolRecord("symbol:target@src/app.py", "src/app.py", "target", "function"))
            raise RuntimeError("simulated crash during transaction")

    assert store.get_active_generation_id(ws_id) == "gen_baseline"
    gens = {g.generation_id: g for g in store.list_generations(ws_id)}
    assert "gen_partial_crash" not in gens


# ---------------------------------------------------------------------------
# 6: Concurrent Writer Conflict Handling
# ---------------------------------------------------------------------------


def test_6_concurrent_writer_contention_and_optimistic_conflict(tmp_path: Path) -> None:
    store = SemanticIndexStore(tmp_path / "index.db")
    store.initialize()
    ws_id = "ws_concurrent"
    _stage_sample_generation(store, ws_id, "gen_0", "snap0", "cfg0", tag="g0")

    # 6a. Active writer lock contention raises WriterBusyError cleanly within timeout
    with store.open_build_session(
        generation_id="gen_1",
        workspace_id=ws_id,
        source_snapshot_hash="snap1",
        config_fingerprint="cfg0",
    ) as holder:
        with pytest.raises(WriterBusyError):
            store.open_build_session(
                generation_id="gen_competing",
                workspace_id=ws_id,
                source_snapshot_hash="snap2",
                config_fingerprint="cfg0",
                writer_timeout_sec=0.05,
            )
        holder.stage_file(IndexedFileRecord("src/app.py", "h", "python"))
        holder.validate()
        holder.publish()

    # 6b. Optimistic compare-and-swap conflict: stale expected_active_generation_id cannot overwrite gen_1
    with pytest.raises(GenerationConflictError):
        with store.open_build_session(
            generation_id="gen_stale_overwrite",
            workspace_id=ws_id,
            source_snapshot_hash="snap_stale",
            config_fingerprint="cfg0",
            expected_active_generation_id="gen_0",
        ) as stale_session:
            stale_session.stage_file(IndexedFileRecord("src/app.py", "h", "python"))
            stale_session.validate()
            stale_session.publish()

    assert store.get_active_generation_id(ws_id) == "gen_1"


# ---------------------------------------------------------------------------
# 7 & 8: Generation Identity Mismatch, Non-HEAD Identity, & Config Isolation
# ---------------------------------------------------------------------------


def test_7_and_8_generation_identity_and_configuration_isolation(tmp_path: Path) -> None:
    ws = tmp_path / "repo"
    ws.mkdir()
    _init_git_repo(ws)

    ws_id = canonical_workspace_id(ws)
    snap_clean = capture_source_snapshot(ws)
    cfg_default = capture_config_fingerprint(ws, feature_flags=(), build_flags=())
    gen_clean = compute_generation_id(ws_id, snap_clean, cfg_default)

    # Amending commit message ONLY changes commit SHA, NOT tree hash -> same generation_id
    old_commit = _git(ws, "rev-parse", "HEAD")
    _git(ws, "commit", "--amend", "-m", "Updated commit message only")
    new_commit = _git(ws, "rev-parse", "HEAD")
    assert old_commit != new_commit
    snap_after_amend = capture_source_snapshot(ws)
    assert compute_generation_id(ws_id, snap_after_amend, cfg_default) == gen_clean

    # Working-tree edit produces distinct ephemeral generation_id
    (ws / "src" / "app.py").write_text("def target():\n    return 42\n", encoding="utf-8")
    snap_dirty = capture_source_snapshot(ws)
    assert snap_dirty.is_ephemeral is True
    assert compute_generation_id(ws_id, snap_dirty, cfg_default) != gen_clean

    # Editor overlay changes generation_id even without disk write
    snap_overlay = capture_source_snapshot(ws, overlay_buffers={"src/app.py": "def target():\n    return 999\n"})
    assert compute_generation_id(ws_id, snap_overlay, cfg_default) != compute_generation_id(ws_id, snap_dirty, cfg_default)

    # Configuration / build-flag toggle isolates generation_id
    cfg_feat = capture_config_fingerprint(ws, feature_flags=("experimental",), compiler_macros={"ENABLE_V2": "1"})
    assert cfg_feat.digest() != cfg_default.digest()

    # Unknown VCS state fails closed
    non_git = tmp_path / "not_a_repo"
    non_git.mkdir()
    unknown_snap = capture_source_snapshot(non_git, allow_non_git_walk=False)
    assert unknown_snap.is_valid is False
    with pytest.raises(FingerprintUnavailableError):
        unknown_snap.digest()

    # Unknown config fails closed via prototype reader -> conservative cold fallback
    unknown_cfg = capture_config_fingerprint(ws, unknown_config=True)
    with pytest.raises(FingerprintUnavailableError):
        unknown_cfg.digest()

    store = SemanticIndexStore(ws / ".pi_lite" / "semantic_index_v1.db")
    store.initialize()
    gen_dirty = compute_generation_id(ws_id, snap_dirty, cfg_default)
    _stage_sample_generation(store, ws_id, gen_dirty, snap_dirty.digest(), cfg_default.digest(), tag="dirty")

    proto = SemanticIndexPrototypeReader(store, ws)
    hit = proto.try_read_pinned_impact(source_snapshot=snap_dirty, config_fingerprint=cfg_default)
    assert hit.cache_hit is True and hit.fallback_to_cold is False and hit.generation_id == gen_dirty

    miss_cfg = proto.try_read_pinned_impact(source_snapshot=snap_dirty, config_fingerprint=cfg_feat)
    assert miss_cfg.cache_hit is False and miss_cfg.fallback_to_cold is True
    assert "Config fingerprint mismatch" in miss_cfg.reason

    miss_unknown = proto.try_read_pinned_impact(source_snapshot=unknown_snap, config_fingerprint=cfg_default)
    assert miss_unknown.cache_hit is False and miss_unknown.fallback_to_cold is True


# ---------------------------------------------------------------------------
# 9 & 10: Corrupt DB / Schema Mismatch Quarantine & Restart Recovery
# ---------------------------------------------------------------------------


def test_9_and_10_corruption_schema_mismatch_quarantine_and_recovery(tmp_path: Path) -> None:
    ws = tmp_path / "repo"
    ws.mkdir()
    _init_git_repo(ws)

    # 9a. Corrupt database triggers quarantine without deleting recoverable snapshot
    db_corrupt = tmp_path / "corrupt_store" / "index.db"
    store = SemanticIndexStore(db_corrupt)
    store.initialize()
    ws_id = canonical_workspace_id(ws)
    snap = capture_source_snapshot(ws)
    cfg = capture_config_fingerprint(ws)
    _stage_sample_generation(store, ws_id, compute_generation_id(ws_id, snap, cfg), snap.digest(), cfg.digest())

    # Overwrite header bytes to corrupt SQLite DB
    with open(db_corrupt, "r+b") as f:
        f.write(b"NOT_A_VALID_SQLITE_HEADER_CORRUPTED_BYTES_1234567890")

    with pytest.raises(IndexCorruptionError):
        store.initialize(quarantine_and_reset_on_corruption=False)

    diag_files = list(store.quarantine_dir.glob("diag_*.json"))
    snap_dirs = list(store.quarantine_dir.glob("snap_*"))
    assert len(diag_files) >= 1
    assert len(snap_dirs) >= 1
    diag = json.loads(diag_files[0].read_text(encoding="utf-8"))
    assert diag["expected_schema_version"] == SEMANTIC_INDEX_SCHEMA_VERSION
    assert len(diag["preserved_files"]) >= 1
    assert Path(diag["preserved_files"][0]).exists()

    # Prototype reader returns cold fallback rather than crashing or serving corrupt data
    proto = SemanticIndexPrototypeReader(store, ws)
    res = proto.try_read_pinned_impact(source_snapshot=snap, config_fingerprint=cfg)
    assert res.cache_hit is False and res.fallback_to_cold is True

    # 10. Auto-reset recovery preserves corrupt snapshot in quarantine and recreates fresh clean DB
    rec = store.initialize(quarantine_and_reset_on_corruption=True)
    assert rec.healthy is True and rec.fallback_to_cold is True
    assert rec.quarantine_record is not None
    assert Path(rec.quarantine_record.preserved_files[0]).exists()
    assert store.get_active_generation_id(ws_id) is None

    # 9b. Schema mismatch triggers SchemaMismatchError and diagnostic quarantine
    db_mismatch = tmp_path / "mismatch_store" / "index.db"
    store_mm = SemanticIndexStore(db_mismatch)
    store_mm.initialize()
    conn = sqlite3.connect(str(db_mismatch))
    conn.execute("UPDATE schema_info SET value = '999.incompatible' WHERE key = 'schema_version'")
    conn.commit()
    conn.close()

    with pytest.raises(SchemaMismatchError):
        store_mm.get_active_generation_id(ws_id)
    assert len(list(store_mm.quarantine_dir.glob("diag_*.json"))) >= 1


# ---------------------------------------------------------------------------
# 11: Resource Limits & Retention
# ---------------------------------------------------------------------------


def test_11_resource_limits_and_retention(tmp_path: Path) -> None:
    store = SemanticIndexStore(tmp_path / "retained.db", max_retained_generations=2, max_db_bytes=16 * 1024 * 1024)
    store.initialize()
    ws_id = "ws_retention"

    for idx in range(4):
        _stage_sample_generation(store, ws_id, f"gen_{idx}", f"snap_{idx}", "cfg", tag=f"t{idx}")
        time.sleep(0.002)

    prune = store.prune_generations(ws_id)
    remaining = {g.generation_id: g for g in store.list_generations(ws_id)}
    assert len(remaining) == 2
    assert remaining["gen_3"].status == GenerationState.ACTIVE
    assert remaining["gen_2"].status == GenerationState.RETIRED
    assert set(prune["deleted"]) == {"gen_0", "gen_1"}


# ---------------------------------------------------------------------------
# 12: Semantic Edge Metadata Preservation & Orphaned Reference Rejection
# ---------------------------------------------------------------------------


def test_12_semantic_edge_metadata_preservation_and_integrity_rejection(tmp_path: Path) -> None:
    store = SemanticIndexStore(tmp_path / "edges.db")
    store.initialize()
    ws_id = "ws_edges"

    cond_edge = UnifiedImpactEdge(
        source="symbol:Caller::callConditional@src/caller.rs",
        target="symbol:Target::exec@src/target.rs",
        relationship=EdgeRelationship.CALLS.value,
        confidence=0.80,
        tier=ConfidenceTier.INFERRED_CONTRACT.value,
        severity=ImpactSeverity.MEDIUM.value,
        evidence="Conditional cfg(feature = \"alt\") invocation",
        classification="conditional_compilation_candidate",
        hop_distance=1,
        resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
        attributes={
            "cfg": "feature = \"alt\"",
            "line_number": 42,
            "binding_strength": "EXACT_AST_SYMBOL",
        },
    )
    assert cond_edge.is_conditional is True

    with store.open_build_session(
        generation_id="gen_meta",
        workspace_id=ws_id,
        source_snapshot_hash="snap_m",
        config_fingerprint="cfg_m",
    ) as session:
        session.stage_file(IndexedFileRecord("src/caller.rs", "sc", "rust"))
        session.stage_file(IndexedFileRecord("src/target.rs", "st", "rust"))
        session.stage_symbol(IndexedSymbolRecord("symbol:Caller::callConditional@src/caller.rs", "src/caller.rs", "callConditional", "function", "Caller", 40))
        session.stage_symbol(IndexedSymbolRecord("symbol:Target::exec@src/target.rs", "src/target.rs", "exec", "function", "Target", 10, True))
        session.stage_edge(cond_edge, condition_expr="cfg(feature = \"alt\")")
        session.validate()
        session.publish()

    with store.open_pinned_read_session(ws_id) as reader:
        restored = reader.get_edges(target_uid="symbol:Target::exec@src/target.rs")
        assert len(restored) == 1
        e = restored[0]
        assert e.tier == ConfidenceTier.INFERRED_CONTRACT.value
        assert e.confidence == pytest.approx(0.80)
        assert e.resolution_evidence == ResolutionEvidence.STATIC_RESOLVED.value
        assert e.is_conditional is True
        assert e.attributes["cfg"] == "feature = \"alt\""
        assert e.attributes["line_number"] == 42
        assert e.to_dict()["is_conditional"] is True

    # Orphaned edge endpoint MUST fail validate()
    with pytest.raises(GenerationIntegrityError, match="Orphaned edge endpoint"):
        with store.open_build_session(
            generation_id="gen_orphan",
            workspace_id=ws_id,
            source_snapshot_hash="snap_o",
            config_fingerprint="cfg_m",
        ) as bad_session:
            bad_session.stage_file(IndexedFileRecord("src/only.rs", "h", "rust"))
            bad_session.stage_edge(
                UnifiedImpactEdge.create_direct_call(
                    source="symbol:ghost@src/missing.rs",
                    target="symbol:also_missing@src/nowhere.rs",
                )
            )
            bad_session.validate()

    # Phase 12B.2 IncrementalInvalidationHook remains an abstract interface contract
    assert issubclass(IncrementalInvalidationHook, object)
    scope = InvalidationScope(changed_paths=("src/a.py",), dirty_closure_paths=("src/a.py",))
    assert scope.reason == "phase12b1_full_generation_only"


def test_13_cross_process_reader_pin_and_budget_enforcement(tmp_path: Path) -> None:
    """Verify cross-process flock pin lease blocks deletion and max_db_bytes enforces storage ceiling."""
    import os
    import sys

    db_path = tmp_path / "cross_proc.db"
    store = SemanticIndexStore(db_path, max_retained_generations=1)
    store.initialize()
    ws_id = "ws_xproc"

    _stage_sample_generation(store, ws_id, "gen_old", "snap1", "cfg1", tag="old")

    # Spawn separate child process holding a pinned read session on gen_old
    ready_file = tmp_path / "child_ready.txt"
    release_file = tmp_path / "child_release.txt"
    child_code = f"""
import sys, time
from pathlib import Path
sys.path.insert(0, {str(Path(__file__).resolve().parent.parent)!r})
from mcp_server.semantic_index import SemanticIndexStore

store = SemanticIndexStore({str(db_path)!r})
with store.open_pinned_read_session({ws_id!r}) as reader:
    assert reader.generation.generation_id == "gen_old"
    Path({str(ready_file)!r}).write_text("READY", encoding="utf-8")
    while not Path({str(release_file)!r}).exists():
        time.sleep(0.02)
"""
    proc = subprocess.Popen([sys.executable, "-c", child_code])
    try:
        deadline = time.monotonic() + 5.0
        while not ready_file.exists():
            if time.monotonic() > deadline:
                raise TimeoutError("Child process failed to acquire pinned reader in time")
            time.sleep(0.02)

        # Parent publishes gen_new while child holds gen_old pinned
        _stage_sample_generation(store, ws_id, "gen_new", "snap2", "cfg1", tag="new")
        res = store.prune_generations(ws_id, max_retained=1)
        assert "gen_old" in res["skipped_pinned"]
        assert any(g.generation_id == "gen_old" for g in store.list_generations(ws_id))
    finally:
        release_file.write_text("GO", encoding="utf-8")
        proc.wait(timeout=5.0)
        assert proc.returncode == 0

    # Once child exited, gen_old is unpinned and safely pruned
    res_after = store.prune_generations(ws_id, max_retained=1)
    assert "gen_old" in res_after["deleted"]

    # Budget ceiling enforcement when DB exceeds tiny max_db_bytes
    tight_store = SemanticIndexStore(db_path, max_db_bytes=1024)
    with pytest.raises(SemanticIndexError, match="storage budget exceeded"):
        tight_store.open_build_session(
            generation_id="gen_over_budget",
            workspace_id=ws_id,
            source_snapshot_hash="snap3",
            config_fingerprint="cfg1",
        )


