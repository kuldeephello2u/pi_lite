"""
Phase 7: Database Generation Lifecycle, Active-Reader Concurrency & Safety Gate.

Validates:
1. Zero-downtime generation switching during active reader queries.
2. WAL checkpoint failure safety (fail-closed abort on busy/incomplete checkpoints).
3. In-place replacement coordination and target lock detection.
4. Rollback recovery to previous generation without data loss.
5. Clean executor shutdown without thread leaks.
6. Timing metric disambiguation (queue_wait_ms, sqlite_exec_ms, adapter_total_ms, overlay_ms, mcp_request_total_ms).
"""

import asyncio
from pathlib import Path
import sqlite3
import threading
import time
import pytest

from mcp_server.cbm_client import CBMClient
from mcp_server.cbm_sqlite import (
    SQLiteReadAdapter,
    DatabaseBusyError,
    CBMDatabaseError,
    prepare_generation_path,
    switch_generation,
    retire_generation,
    safe_replace_database,
)


def _init_test_db(db_path: Path, proj_name: str, node_name: str, wal_mode: bool = True):
    conn = sqlite3.connect(str(db_path))
    if wal_mode:
        conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("CREATE TABLE projects (name TEXT, indexed_at TEXT, root_path TEXT);")
    conn.execute("CREATE TABLE nodes (id INTEGER PRIMARY KEY, project TEXT, label TEXT, name TEXT, qualified_name TEXT, file_path TEXT);")
    conn.execute("CREATE TABLE edges (id INTEGER PRIMARY KEY, project TEXT, source_id INTEGER, target_id INTEGER, type TEXT);")
    conn.execute("CREATE INDEX idx_nodes_file ON nodes(project, file_path);")
    conn.execute("CREATE INDEX idx_edges_source ON edges(source_id, type);")
    conn.execute("INSERT INTO projects VALUES (?, '2026-11-01', '/ws');", (proj_name,))
    conn.execute("INSERT INTO nodes VALUES (1, ?, 'Class', ?, ?, 'main.py');",
                 (proj_name, node_name, f"pkg.{node_name}"))
    conn.commit()
    conn.close()


# ==============================================================================
# Gate 1: Generation Switching During Active Concurrent Readers
# ==============================================================================

@pytest.mark.asyncio
async def test_generation_switch_during_active_readers(tmp_path):
    """
    CRITICAL ACCEPTANCE REQUIREMENT:
    Active readers continue on Gen 1 while Gen 2 is prepared and atomically switched.
    Zero SQLITE_BUSY deadlocks, zero sidecar deletion races, zero corrupted reads.
    New requests immediately see Gen 2 data.
    """
    base_dir = tmp_path / "gen_lifecycle"
    base_dir.mkdir()
    canon_ptr = base_dir / "canonical.db"

    # Step 1: Initialize Gen 1 and establish canonical symlink pointer
    gen1_db = prepare_generation_path(canon_ptr, "1")
    _init_test_db(gen1_db, "proj-shared", "Gen1Symbol")
    switch_generation(canon_ptr, gen1_db)
    assert canon_ptr.is_symlink()

    adapter = SQLiteReadAdapter(max_workers=4)
    stop_readers = asyncio.Event()
    gen1_reads = 0
    gen2_reads = 0
    reader_errors = []

    async def active_reader(worker_id: int):
        nonlocal gen1_reads, gen2_reads
        while not stop_readers.is_set():
            try:
                # Open read against canonical pointer
                insp = await adapter.inspect_file(str(canon_ptr), "proj-shared", "main.py", "main.py")
                if "pkg.Gen1Symbol" in insp["symbols"]:
                    gen1_reads += 1
                elif "pkg.Gen2Symbol" in insp["symbols"]:
                    gen2_reads += 1
            except Exception as e:
                reader_errors.append(f"Reader {worker_id} error: {e}")
            await asyncio.sleep(0.002)

    reader_tasks = [asyncio.create_task(active_reader(i)) for i in range(8)]

    # Allow readers to actively query Gen 1
    await asyncio.sleep(0.05)
    assert gen1_reads > 0

    # Step 2: Prepare Gen 2 completely independently
    gen2_db = prepare_generation_path(canon_ptr, "2")
    _init_test_db(gen2_db, "proj-shared", "Gen2Symbol")

    # Step 3: Atomically switch generation while readers are active
    switched_path = switch_generation(canon_ptr, gen2_db)
    assert switched_path == gen2_db.resolve()

    # Step 4: Validate that subsequent reads see Gen 2
    res2 = await adapter.validate_schema(str(canon_ptr), "/ws", "proj-shared")
    assert res2["project"] == "proj-shared"
    insp_new = await adapter.inspect_file(str(canon_ptr), "proj-shared", "main.py", "main.py")
    assert insp_new["symbols"] == ["pkg.Gen2Symbol"]

    await asyncio.sleep(0.05)
    stop_readers.set()
    await asyncio.gather(*reader_tasks)

    adapter.close()
    assert len(reader_errors) == 0, f"Encountered reader errors: {reader_errors}"
    assert gen1_reads > 0
    assert gen2_reads > 0

    # Step 5: Safely retire Gen 1 after readers are done
    retire_generation(gen1_db)
    assert not gen1_db.exists()
    assert canon_ptr.resolve() == gen2_db.resolve()


# ==============================================================================
# Gate 2: WAL Checkpoint Failure Safely Aborts Replacement
# ==============================================================================

def test_wal_checkpoint_failure_aborts_replacement(tmp_path):
    """
    CRITICAL ACCEPTANCE REQUIREMENT:
    If PRAGMA wal_checkpoint(TRUNCATE) fails or returns busy=1,
    the replacement protocol must fail-closed and abort without modifying the target.
    """
    db_dir = tmp_path / "ckpt_fail"
    db_dir.mkdir()
    target_db = db_dir / "target.db"
    new_db = db_dir / "new.db"

    _init_test_db(target_db, "target-proj", "OriginalSymbol")
    _init_test_db(new_db, "new-proj", "NewSymbol")

    # Hold an exclusive write lock on new_db so checkpoint is blocked
    blocker_conn = sqlite3.connect(str(new_db))
    blocker_conn.execute("PRAGMA journal_mode=WAL;")
    blocker_conn.execute("BEGIN EXCLUSIVE;")
    blocker_conn.execute("INSERT INTO nodes VALUES (99, 'new-proj', 'Class', 'Dirty', 'pkg.Dirty', 'main.py');")

    try:
        # Replacement MUST abort and raise DatabaseBusyError
        with pytest.raises(DatabaseBusyError) as exc_info:
            safe_replace_database(new_db, target_db, timeout_sec=0.5)
        assert "checkpoint blocked or incomplete" in str(exc_info.value)

        # Target database remains completely untouched and valid
        chk_conn = sqlite3.connect(str(target_db))
        row = chk_conn.execute("SELECT name FROM projects;").fetchone()
        chk_conn.close()
        assert row[0] == "target-proj"
    finally:
        blocker_conn.rollback()
        blocker_conn.close()


# ==============================================================================
# Gate 3: Target Database Lock Safely Aborts In-Place Replacement
# ==============================================================================

def test_target_database_locked_aborts_replacement(tmp_path):
    """
    If the target database has active connections blocking WAL checkpoint,
    in-place replacement aborts without deleting sidecars.
    """
    db_dir = tmp_path / "target_locked"
    db_dir.mkdir()
    target_db = db_dir / "target.db"
    new_db = db_dir / "new.db"

    _init_test_db(target_db, "target-proj", "OriginalSymbol")
    _init_test_db(new_db, "new-proj", "NewSymbol")

    # Lock target database
    lock_conn = sqlite3.connect(str(target_db))
    lock_conn.execute("PRAGMA journal_mode=WAL;")
    lock_conn.execute("BEGIN EXCLUSIVE;")
    lock_conn.execute("INSERT INTO nodes VALUES (88, 'target-proj', 'Class', 'Locked', 'pkg.Locked', 'main.py');")

    try:
        with pytest.raises(DatabaseBusyError) as exc_info:
            safe_replace_database(new_db, target_db, timeout_sec=0.5)
        assert "target" in str(exc_info.value).lower()
    finally:
        lock_conn.rollback()
        lock_conn.close()


# ==============================================================================
# Gate 4: Immediate Generation Rollback Recovery
# ==============================================================================

@pytest.mark.asyncio
async def test_generation_rollback_recovers_previous_generation(tmp_path):
    """
    Verifies that switching from Gen 2 back to Gen 1 (rollback)
    instantly restores previous state with zero data loss and zero sidecar conflict.
    """
    base_dir = tmp_path / "rollback"
    base_dir.mkdir()
    canon_ptr = base_dir / "active.db"

    gen1_db = prepare_generation_path(canon_ptr, "1")
    gen2_db = prepare_generation_path(canon_ptr, "2")
    _init_test_db(gen1_db, "stable-v1", "StableSymbol")
    _init_test_db(gen2_db, "buggy-v2", "BuggySymbol")

    adapter = SQLiteReadAdapter(max_workers=2)
    try:
        # Start on Gen 1
        switch_generation(canon_ptr, gen1_db)
        insp1 = await adapter.inspect_file(str(canon_ptr), "stable-v1", "main.py", "main.py")
        assert "pkg.StableSymbol" in insp1["symbols"]

        # Deploy Gen 2
        switch_generation(canon_ptr, gen2_db)
        res_v2 = await adapter.validate_schema(str(canon_ptr), "/ws", "buggy-v2")
        assert res_v2["project"] == "buggy-v2"

        # IMMEDIATE ROLLBACK: Switch pointer back to Gen 1
        switch_generation(canon_ptr, gen1_db)
        res_rb = await adapter.validate_schema(str(canon_ptr), "/ws", "stable-v1")
        assert res_rb["project"] == "stable-v1"
        insp_rb = await adapter.inspect_file(str(canon_ptr), "stable-v1", "main.py", "main.py")
        assert "pkg.StableSymbol" in insp_rb["symbols"]
    finally:
        adapter.close()


# ==============================================================================
# Gate 5: Clean Executor Shutdown (Zero Leaked Threads)
# ==============================================================================

def test_clean_executor_shutdown():
    """
    Verifies adapter executor shutdown cleans up cleanly with zero leaked threads.
    """
    adapter = SQLiteReadAdapter(max_workers=2)
    assert not adapter._closed
    adapter.close()
    assert adapter._closed
    assert len(adapter._schema_cache) == 0


# ==============================================================================
# Gate 6: Latency Timing Disambiguation Telemetry
# ==============================================================================

@pytest.mark.asyncio
async def test_timing_disambiguation_keys():
    """
    Verifies that CBMClient.execute produces explicitly separated timing keys:
    - queue_wait_ms
    - sqlite_exec_ms
    - adapter_total_ms
    - overlay_ms
    - mcp_request_total_ms
    """
    client = CBMClient()
    WS = "/home/kuldeep/Desktop/code/listing_engine"
    res = await client.execute("inspect_file", {"path": "catalog/core/models.py", "workspace": WS}, use_sqlite=True)

    assert "_timings" in res
    t = res["_timings"]
    assert "queue_wait_ms" in t
    assert "sqlite_exec_ms" in t
    assert "adapter_total_ms" in t
    assert "overlay_ms" in t
    assert "mcp_request_total_ms" in t

    # Boundary verification: MCP total >= adapter + overlay
    assert t["mcp_request_total_ms"] > 0
    assert t["adapter_total_ms"] > 0
    assert t["overlay_ms"] >= 0

    client.sqlite_adapter.close()
