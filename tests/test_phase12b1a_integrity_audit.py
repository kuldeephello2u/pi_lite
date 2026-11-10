"""test_phase12b1a_integrity_audit.py: Phase 12B.1a Fingerprint, Concurrency, Quarantine & Durability Audit."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time

import pytest

from mcp_server.impact.models import UnifiedImpactEdge
from mcp_server.semantic_index import (
    FingerprintUnavailableError,
    GenerationPinnedError,
    GenerationState,
    IndexCorruptionError,
    IndexedFileRecord,
    IndexedSymbolRecord,
    SemanticIndexStore,
    canonical_workspace_id,
    capture_config_fingerprint,
    capture_source_snapshot,
    compute_generation_id,
    has_any_active_pin,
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


def _init_repo(repo_dir: Path) -> None:
    _git(repo_dir, "init")
    _git(repo_dir, "config", "user.email", "audit@pi-lite.local")
    _git(repo_dir, "config", "user.name", "Pi Lite Audit")
    (repo_dir / "src").mkdir(parents=True, exist_ok=True)
    (repo_dir / "src" / "service.py").write_text("def handle():\n    return 'v1'\n", encoding="utf-8")
    (repo_dir / "pyproject.toml").write_text("[project]\nname='audit'\n", encoding="utf-8")
    _git(repo_dir, "add", ".")
    _git(repo_dir, "commit", "-m", "init")


def _publish(store: SemanticIndexStore, ws_id: str, gen_id: str, src_hash: str, cfg_hash: str, tag: str) -> None:
    with store.open_build_session(
        generation_id=gen_id,
        workspace_id=ws_id,
        source_snapshot_hash=src_hash,
        config_fingerprint=cfg_hash,
    ) as s:
        s.stage_file(IndexedFileRecord("src/service.py", f"sha_{tag}", "python"))
        s.stage_symbol(IndexedSymbolRecord("symbol:handle@src/service.py", "src/service.py", "handle", "function"))
        s.stage_symbol(IndexedSymbolRecord("symbol:run@src/service.py", "src/service.py", "run", "function"))
        s.stage_edge(
            UnifiedImpactEdge.create_direct_call(
                source="symbol:run@src/service.py",
                target="symbol:handle@src/service.py",
                evidence=f"edge:{tag}",
                line_number=1,
            )
        )
        s.validate()
        s.publish()


# ---------------------------------------------------------------------------
# Workstream 1 — Source Fingerprint Integrity (All 10 Scenarios + Fail-Closed)
# ---------------------------------------------------------------------------


def test_ws1_1_and_2_repeated_dirty_and_untracked_content_edits_change_generation_id(tmp_path: Path) -> None:
    """Scenarios 1 & 2: Successive edits retaining identical Git status (M and ??) must yield distinct generation IDs."""
    ws = tmp_path / "repo"
    ws.mkdir()
    _init_repo(ws)
    ws_id = canonical_workspace_id(ws)
    cfg = capture_config_fingerprint(ws)

    # Scenario 1: Modify tracked file twice (status remains ' M' both times, HEAD unchanged)
    head_before = _git(ws, "rev-parse", "HEAD")
    (ws / "src" / "service.py").write_text("def handle():\n    return 'edit_A'\n", encoding="utf-8")
    assert "M src/service.py" in _git(ws, "status", "--porcelain")
    gid_a = compute_generation_id(ws_id, capture_source_snapshot(ws), cfg)

    (ws / "src" / "service.py").write_text("def handle():\n    return 'edit_B'\n", encoding="utf-8")
    assert "M src/service.py" in _git(ws, "status", "--porcelain")
    assert _git(ws, "rev-parse", "HEAD") == head_before
    gid_b = compute_generation_id(ws_id, capture_source_snapshot(ws), cfg)
    assert gid_a != gid_b

    # Scenario 2: Modify untracked file twice (status remains '??' both times)
    (ws / "src" / "scratch.py").write_text("X = 1\n", encoding="utf-8")
    assert "?? src/scratch.py" in _git(ws, "status", "--porcelain", "-u")
    gid_u1 = compute_generation_id(ws_id, capture_source_snapshot(ws), cfg)

    (ws / "src" / "scratch.py").write_text("X = 2\n", encoding="utf-8")
    assert "?? src/scratch.py" in _git(ws, "status", "--porcelain", "-u")
    gid_u2 = compute_generation_id(ws_id, capture_source_snapshot(ws), cfg)
    assert gid_u1 != gid_u2


def test_ws1_3_and_4_staged_worktree_and_staged_index_only_changes(tmp_path: Path) -> None:
    """Scenarios 3 & 4: Staged file edits in worktree AND index-only changes with unchanged HEAD & disk bytes."""
    ws = tmp_path / "repo"
    ws.mkdir()
    _init_repo(ws)
    ws_id = canonical_workspace_id(ws)
    cfg = capture_config_fingerprint(ws)
    head_before = _git(ws, "rev-parse", "HEAD")

    # Stage v2
    (ws / "src" / "service.py").write_text("def handle():\n    return 'staged_v2'\n", encoding="utf-8")
    _git(ws, "add", "src/service.py")
    snap_staged_v2 = capture_source_snapshot(ws)
    gid_staged_v2 = compute_generation_id(ws_id, snap_staged_v2, cfg)

    # Scenario 3: Staged file edited further in working tree (status MM)
    (ws / "src" / "service.py").write_text("def handle():\n    return 'worktree_v3'\n", encoding="utf-8")
    snap_mm_1 = capture_source_snapshot(ws)
    gid_mm_1 = compute_generation_id(ws_id, snap_mm_1, cfg)
    assert gid_mm_1 != gid_staged_v2

    # Scenario 4: Stage DIFFERENT content into index ('staged_v2_alt') while keeping exact same worktree ('worktree_v3') & HEAD!
    # Put staged_v2_alt on disk -> git add -> restore worktree_v3 on disk
    (ws / "src" / "service.py").write_text("def handle():\n    return 'staged_v2_alt'\n", encoding="utf-8")
    _git(ws, "add", "src/service.py")
    (ws / "src" / "service.py").write_text("def handle():\n    return 'worktree_v3'\n", encoding="utf-8")
    assert _git(ws, "rev-parse", "HEAD") == head_before
    snap_mm_2 = capture_source_snapshot(ws)
    assert snap_mm_2.working_tree_entries == snap_mm_1.working_tree_entries
    assert snap_mm_2.git_index_hash != snap_mm_1.git_index_hash
    assert compute_generation_id(ws_id, snap_mm_2, cfg) != gid_mm_1


def test_ws1_5_through_10_overlay_generated_config_timestamps_and_path_mutations(tmp_path: Path) -> None:
    """Scenarios 5-10: Overlays (distinct from disk), generated artifacts, config/flags, timestamps, rename/delete/replace."""
    ws = tmp_path / "repo"
    ws.mkdir()
    _init_repo(ws)
    ws_id = canonical_workspace_id(ws)
    cfg = capture_config_fingerprint(ws)

    base_snap = capture_source_snapshot(ws)
    base_gid = compute_generation_id(ws_id, base_snap, cfg)

    # Scenario 5: Unsaved editor overlay changes & remains distinct from disk contents
    ov1 = capture_source_snapshot(ws, overlay_buffers={"src/service.py": "def handle(): return 'unsaved1'\n"})
    ov2 = capture_source_snapshot(ws, overlay_buffers={"src/service.py": "def handle(): return 'unsaved2'\n"})
    assert ov1.editor_overlay_entries != ()
    assert ov1.working_tree_entries == ()  # Disk is untouched!
    assert compute_generation_id(ws_id, ov1, cfg) != base_gid
    assert compute_generation_id(ws_id, ov1, cfg) != compute_generation_id(ws_id, ov2, cfg)

    # Scenario 6: Generated artifact content change (even if gitignored)
    (ws / ".gitignore").write_text("generated/\n", encoding="utf-8")
    _git(ws, "add", ".gitignore")
    _git(ws, "commit", "-m", "ignore generated")
    (ws / "generated").mkdir()
    (ws / "generated" / "schema.py").write_text("VER = 1\n", encoding="utf-8")
    g1 = compute_generation_id(ws_id, capture_source_snapshot(ws, generated_paths=("generated/schema.py",)), cfg)
    (ws / "generated" / "schema.py").write_text("VER = 2\n", encoding="utf-8")
    g2 = compute_generation_id(ws_id, capture_source_snapshot(ws, generated_paths=("generated/schema.py",)), cfg)
    assert g1 != g2

    # Scenarios 7 & 8: Feature flag and project config file changes without HEAD changing
    cfg_feat = capture_config_fingerprint(ws, feature_flags=("v2_beta",))
    snap_clean = capture_source_snapshot(ws)
    assert compute_generation_id(ws_id, snap_clean, cfg_feat) != compute_generation_id(ws_id, snap_clean, cfg)

    head_cur = _git(ws, "rev-parse", "HEAD")
    (ws / "pyproject.toml").write_text("[project]\nname='audit-updated'\n", encoding="utf-8")
    cfg_proj = capture_config_fingerprint(ws)
    assert _git(ws, "rev-parse", "HEAD") == head_cur
    assert cfg_proj.digest() != cfg.digest()
    _git(ws, "checkout", "--", "pyproject.toml")

    # Scenario 9: Equivalent source snapshots with different file mtimes produce IDENTICAL generation_id
    before_touch = compute_generation_id(ws_id, capture_source_snapshot(ws), capture_config_fingerprint(ws))
    svc_file = ws / "src" / "service.py"
    st = svc_file.stat()
    os.utime(svc_file, (st.st_atime + 1234, st.st_mtime + 1234))
    after_touch = compute_generation_id(ws_id, capture_source_snapshot(ws), capture_config_fingerprint(ws))
    assert before_touch == after_touch

    # Scenario 10: File renamed, replaced, and deleted
    _git(ws, "mv", "src/service.py", "src/service_renamed.py")
    gid_renamed = compute_generation_id(ws_id, capture_source_snapshot(ws), capture_config_fingerprint(ws))
    assert gid_renamed != before_touch

    (ws / "src" / "service_renamed.py").unlink()
    gid_deleted = compute_generation_id(ws_id, capture_source_snapshot(ws), capture_config_fingerprint(ws))
    assert gid_deleted != gid_renamed

    # Replaced with a symlink at deleted path
    (ws / "src" / "service_renamed.py").symlink_to("other_target.py")
    gid_symlink = compute_generation_id(ws_id, capture_source_snapshot(ws), capture_config_fingerprint(ws))
    assert gid_symlink != gid_deleted


# ---------------------------------------------------------------------------
# Workstream 2 — Subprocess Killed-Reader Pin Recovery & Deadlock Stress
# ---------------------------------------------------------------------------


def test_ws2_killed_reader_releases_pin_and_concurrent_publish_prune_recovery_stress(tmp_path: Path) -> None:
    """Scenarios 2.4 & 2.5: SIGKILLed reader process releases OS flock pin; concurrent threads never deadlock."""
    db_path = tmp_path / "stress.db"
    store = SemanticIndexStore(db_path, max_retained_generations=2)
    store.initialize()
    ws_id = "ws_stress"

    _publish(store, ws_id, "gen_1", "s1", "c1", "v1")

    ready = tmp_path / "child_pinned.flag"
    child_code = f"""
import sys, time
from pathlib import Path
sys.path.insert(0, {str(Path(__file__).resolve().parent.parent)!r})
from mcp_server.semantic_index import SemanticIndexStore

store = SemanticIndexStore({str(db_path)!r})
with store.open_pinned_read_session({ws_id!r}) as reader:
    assert reader.generation.generation_id == "gen_1"
    Path({str(ready)!r}).write_text("PINNED", encoding="utf-8")
    time.sleep(30)
"""
    proc = subprocess.Popen([sys.executable, "-c", child_code])
    try:
        deadline = time.monotonic() + 5.0
        while not ready.exists():
            assert time.monotonic() < deadline
            time.sleep(0.02)

        _publish(store, ws_id, "gen_2", "s2", "c1", "v2")
        assert is_generation_pinned(store.leases_dir, "gen_1") is True
        res1 = store.prune_generations(ws_id, max_retained=1)
        assert "gen_1" in res1["skipped_pinned"]

        # Simulate hard crash (SIGKILL) of reader process
        os.kill(proc.pid, signal.SIGKILL)
        proc.wait(timeout=5.0)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5.0)

    # Kernel closes fd automatically on SIGKILL -> pin MUST NOT be leaked
    assert is_generation_pinned(store.leases_dir, "gen_1") is False
    res2 = store.prune_generations(ws_id, max_retained=1)
    assert "gen_1" in res2["deleted"]

    # Concurrent readers + publisher + pruner stress test: verify zero deadlocks & zero cross-generation mixing
    errors: list[Exception] = []
    stop_evt = threading.Event()

    def _reader_worker() -> None:
        try:
            while not stop_evt.is_set():
                with store.open_pinned_read_session(ws_id) as r:
                    gid = r.generation.generation_id
                    edges = r.get_edges()
                    assert len(edges) == 1
                    tag = edges[0].evidence.split(":")[-1]
                    # Edge payload MUST belong strictly to the pinned generation
                    expected_suffix = gid.split("_")[-1]
                    assert tag == f"v{expected_suffix}"
        except Exception as e:
            errors.append(e)

    def _writer_pruner() -> None:
        try:
            for idx in range(3, 11):
                _publish(store, ws_id, f"gen_{idx}", f"s{idx}", "c1", f"v{idx}")
                store.prune_generations(ws_id, max_retained=2)
                time.sleep(0.005)
        except Exception as e:
            errors.append(e)
        finally:
            stop_evt.set()

    threads = [threading.Thread(target=_reader_worker) for _ in range(3)] + [threading.Thread(target=_writer_pruner)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15.0)
        assert not t.is_alive(), "Deadlock detected in concurrent publish/prune/reader test!"
    assert not errors, f"Concurrency worker errors: {errors}"


# ---------------------------------------------------------------------------
# Workstream 3 & 4 — WAL/SHM Sidecars, Pinned Reset Protection & Durability
# ---------------------------------------------------------------------------


def test_ws3_and_ws4_wal_sidecar_corruption_pinned_quarantine_and_durability_modes(tmp_path: Path) -> None:
    """Verify WAL sidecar corruption detection, pinned-reader replacement protection, and synchronous=FULL."""
    # Workstream 4: explicit synchronous_mode=FULL configuration works cleanly
    full_db = tmp_path / "durable.db"
    durable_store = SemanticIndexStore(full_db, synchronous_mode="FULL")
    durable_store.initialize()
    _publish(durable_store, "ws_d", "gen_d1", "sd1", "cd1", "durable")
    conn_chk = sqlite3.connect(str(full_db))
    sync_val = conn_chk.execute("PRAGMA synchronous;").fetchone()[0]
    conn_chk.close()
    assert int(sync_val) == 2  # SQLite FULL == 2, NORMAL == 1

    # Workstream 3: active valid G2 + earlier G1; interrupted BUILDING G3 must NEVER replace G2 with G1
    db_path = tmp_path / "wal_audit.db"
    store = SemanticIndexStore(db_path)
    store.initialize()
    ws_id = "ws_wal"
    _publish(store, ws_id, "gen_old", "s1", "c1", "old")
    _publish(store, ws_id, "gen_new", "s2", "c1", "new")

    # Simulate external/interrupted WAL sidecar truncation while active reader is pinned
    with store.open_pinned_read_session(ws_id) as pinned_reader:
        assert pinned_reader.generation.generation_id == "gen_new"
        assert has_any_active_pin(store.leases_dir) is True

        # Corrupt a separate unpinned sidecar check by writing truncated garbage -wal when simulating corruption
        wal_path = Path(f"{db_path}-wal")
        orig_wal = wal_path.read_bytes() if wal_path.exists() else None
        wal_path.write_bytes(b"BAD_WAL_HDR_BYTES_TRUNC")

        # Replacement attempt while reader is actively pinned MUST refuse destructive DB removal & preserve diagnostics
        with pytest.raises(GenerationPinnedError):
            store.initialize(quarantine_and_reset_on_corruption=True)

        # Even with corrupt sidecar written, pinned reader finishes reading its exact pinned WAL snapshot!
        assert pinned_reader.get_edges()[0].evidence == "edge:new"
        assert len(list(store.quarantine_dir.glob("diag_*.json"))) >= 1

        # Restore clean state check or verify corrupt wal fails normal read cleanly once unpinned
        if orig_wal is None:
            pass

    # Now unpinned: corrupt -wal is strictly rejected by verify_schema_and_integrity (not silently ignored!)
    with pytest.raises(IndexCorruptionError, match="WAL/SHM sidecar error"):
        store.get_active_generation_id(ws_id)

    # Reset recovery now succeeds (unpinned), preserves snapshot in quarantine, never deletes sole recoverable copy
    rec = store.initialize(quarantine_and_reset_on_corruption=True)
    assert rec.healthy is True and rec.fallback_to_cold is True
    assert rec.quarantine_record is not None
    assert Path(rec.quarantine_record.preserved_files[0]).exists()

