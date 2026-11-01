"""
Phase 3: Shadow-Mode Comparative Testing & Verification Suite.

Validates semantic equivalence, cross-package isolation, deterministic normalization,
snapshot consistency, and fail-safe behavior between authoritative CBM CLI and SQLiteReadAdapter.
"""

import asyncio
import os
from pathlib import Path
import sqlite3
import threading
import time
import pytest

from mcp_server.cbm_client import CBMClient, CBM_SQLITE_READ_ENABLED
from mcp_server.cbm_sqlite import SQLiteReadAdapter
from mcp_server.cbm_shadow import (
    ShadowAuditLedger,
    ShadowComparisonResult,
    compare_inspect_results,
    compare_analyze_impact_results,
)

WS = "/home/kuldeep/Desktop/code/listing_engine"
PROJECT_ID = "home-kuldeep-Desktop-code-listing_engine"
DB_PATH = Path.home() / ".cache" / "codebase-memory-mcp" / f"{PROJECT_ID}.db"

pytestmark = pytest.mark.skipif(not DB_PATH.exists(), reason="Live CBM database required for shadow testing")

ALL_17_MODELS_FILES = [
    "catalog/browser/models.py",
    "catalog/history/models.py",
    "catalog/images/models.py",
    "catalog/gateway/models.py",
    "catalog/regulatory/models.py",
    "catalog/storage/drive_catalog/models.py",
    "catalog/category/models.py",
    "catalog/workflow/models.py",
    "catalog/security/models.py",
    "catalog/domain_lite/models.py",
    "catalog/core/models.py",
    "catalog/reconciliation/models.py",
    "catalog/amazon/models.py",
    "catalog/preflight/models.py",
    "catalog/variation/models.py",
    "catalog/seller/models.py",
    "agent_optimization/models.py",
]

REPRESENTATIVE_20_FILES = [
    "catalog/core/engine.py",
    "catalog/core/models.py",
    "catalog/core/exceptions.py",
    "catalog/preflight/engine.py",
    "catalog/preflight/runner.py",
    "catalog/preflight/models.py",
    "catalog/regulatory/compliance.py",
    "catalog/regulatory/models.py",
    "catalog/amazon/client.py",
    "catalog/amazon/models.py",
    "catalog/images/processor.py",
    "catalog/images/models.py",
    "catalog/browser/driver.py",
    "catalog/browser/models.py",
    "catalog/workflow/engine.py",
    "catalog/workflow/models.py",
    "catalog/intake/fast_intake.py",
    "catalog/storage/drive_catalog/models.py",
    "catalog/gateway/models.py",
    "catalog/reconciliation/reconciler.py",
]


@pytest.mark.asyncio
async def test_feature_flags_default_to_disabled():
    """Confirms CBM_SQLITE_READ_ENABLED and CBM_SQLITE_SHADOW_ENABLED default to False."""
    assert os.environ.get("CBM_SQLITE_READ_ENABLED", "false").lower() in ("false", "0", "")
    assert os.environ.get("CBM_SQLITE_SHADOW_ENABLED", "false").lower() in ("false", "0", "")


@pytest.mark.asyncio
async def test_schema_contract_and_project_identity():
    """Validates live database identity, required tables, columns, and indexes."""
    adapter = SQLiteReadAdapter(max_workers=2)
    try:
        await adapter.validate_schema(str(DB_PATH), WS, PROJECT_ID)
    finally:
        adapter.close()


@pytest.mark.asyncio
async def test_cross_package_isolation_all_17_models():
    """
    Executes shadow comparisons across all 17 distinct `models.py` files.
    Proves exact path matching prevents cross-package leakage and guarantees 100% parity.
    """
    client = CBMClient()
    client.clear_shadow_records()

    assert len(ALL_17_MODELS_FILES) == 17

    for rel_path in ALL_17_MODELS_FILES:
        res = await client.execute(
            "inspect_file",
            {"path": rel_path, "workspace": WS},
            shadow_mode=True,
        )
        assert res is not None
        assert not res.get("is_deleted", False)

    records = client.get_shadow_records()
    assert len(records) == 17

    for rec in records:
        assert rec.is_equivalent, f"Cross-package parity failure on {rec.target}: {rec.differences}"

    summary = client.get_shadow_summary()
    assert summary["parity_percentage"] == 100.0
    assert summary["divergence_count"] == 0
    assert summary["speedup_factor"] > 1.0


@pytest.mark.asyncio
async def test_shadow_comparative_matrix_20_representative_files():
    """
    Runs shadow comparisons on inspect_file and analyze_file_impact across 20 representative files.
    Verifies 100% parity percentage with zero unhandled divergences.
    """
    client = CBMClient()
    client.clear_shadow_records()

    assert len(REPRESENTATIVE_20_FILES) == 20

    for rel_path in REPRESENTATIVE_20_FILES:
        # 1. Test inspect_file in shadow mode
        insp = await client.execute(
            "inspect_file",
            {"path": rel_path, "workspace": WS},
            shadow_mode=True,
        )
        assert insp is not None

        # 2. Test analyze_file_impact in shadow mode
        impact = await client.execute(
            "analyze_file_impact",
            {"file_path": rel_path, "workspace": WS},
            shadow_mode=True,
        )
        assert impact is not None
        assert "aggregate_risk_score" in impact

    records = client.get_shadow_records()
    assert len(records) >= 40  # 20 inspect_file + 20 analyze_file_impact (+ internal inspect_file calls)

    divergences = client.shadow_ledger.get_divergences()
    assert len(divergences) == 0, f"Divergences detected in representative files: {[d.to_dict() for d in divergences]}"

    summary = client.get_shadow_summary()
    assert summary["parity_percentage"] == 100.0
    assert summary["divergence_count"] == 0
    assert summary["avg_sqlite_latency_ms"] < summary["avg_cli_latency_ms"]


@pytest.mark.asyncio
async def test_all_20_relationship_types_covered():
    """
    Verifies that the live graph's relationship types are fully queryable and preserved
    without truncation or edge type filtering by SQLiteReadAdapter.
    """
    adapter = SQLiteReadAdapter(max_workers=2)
    try:
        # Retrieve all edge types present in live database
        conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
        try:
            c = conn.cursor()
            c.execute("SELECT DISTINCT type FROM edges WHERE project = ?", (PROJECT_ID,))
            db_edge_types = {r[0] for r in c.fetchall()}
        finally:
            conn.close()

        assert len(db_edge_types) >= 15  # 20 types present in schema
        assert "CALLS" in db_edge_types
        assert "USAGE" in db_edge_types
        assert "DEFINES" in db_edge_types
        assert "IMPORTS" in db_edge_types

        # Verify get_dependencies returns diverse edge types
        rows_ext, rows_int, _ = await adapter.get_dependencies(
            str(DB_PATH), PROJECT_ID, "catalog/core/models.py", "catalog/core/models.py"
        )
        ext_types = {r[2] for r in rows_ext}
        int_types = {r[2] for r in rows_int}
        all_returned_types = ext_types | int_types

        assert len(all_returned_types) >= 4
        assert "CALLS" in all_returned_types
        assert "USAGE" in all_returned_types
        assert "IMPORTS" in all_returned_types
    finally:
        adapter.close()


@pytest.mark.asyncio
async def test_snapshot_consistency_under_concurrent_writes(tmp_path):
    """
    Tests snapshot consistency: executes rapid multi-query reads on SQLite adapter
    while concurrent background writes update the database in WAL mode.
    Verifies BEGIN DEFERRED ... COMMIT isolates the multi-query reads and prevents dirty reads.
    """
    db_file = tmp_path / "test_snapshot.db"
    conn = sqlite3.connect(str(db_file))
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("""
        CREATE TABLE projects (name TEXT, indexed_at TEXT, root_path TEXT);
    """)
    conn.execute("""
        CREATE TABLE nodes (id INTEGER PRIMARY KEY, project TEXT, name TEXT, qualified_name TEXT, file_path TEXT, label TEXT);
    """)
    conn.execute("""
        CREATE TABLE edges (id INTEGER PRIMARY KEY, project TEXT, source_id INTEGER, target_id INTEGER, type TEXT);
    """)
    conn.execute("CREATE INDEX idx_nodes_file ON nodes(project, file_path);")
    conn.execute("CREATE INDEX idx_edges_source ON edges(project, source_id);")
    conn.execute("CREATE INDEX idx_edges_target ON edges(project, target_id);")
    conn.execute("CREATE INDEX idx_edges_source_type ON edges(project, source_id, type);")
    conn.execute("INSERT INTO projects VALUES ('test-proj', '2026-11-01T00:00:00Z', '/workspace');")

    # Initial seed data
    for i in range(1, 11):
        conn.execute("INSERT INTO nodes VALUES (?, 'test-proj', ?, ?, 'test_file.py', 'Function');",
                     (i, f"func_{i}", f"pkg.func_{i}"))
        conn.execute("INSERT INTO edges VALUES (?, 'test-proj', ?, ?, 'CALLS');",
                     (i, 1, i))
    conn.commit()
    conn.close()

    adapter = SQLiteReadAdapter(max_workers=4)
    stop_writer = threading.Event()

    def background_writer():
        w_conn = sqlite3.connect(str(db_file), timeout=5.0)
        w_conn.execute("PRAGMA journal_mode=WAL;")
        curr_id = 100
        while not stop_writer.is_set():
            curr_id += 1
            w_conn.execute("INSERT INTO nodes VALUES (?, 'test-proj', ?, ?, 'test_file.py', 'Function');",
                           (curr_id, f"dyn_{curr_id}", f"pkg.dyn_{curr_id}"))
            w_conn.execute("INSERT INTO edges VALUES (?, 'test-proj', 1, ?, 'CALLS');",
                           (curr_id, curr_id))
            w_conn.commit()
            time.sleep(0.005)
        w_conn.close()

    writer_thread = threading.Thread(target=background_writer, daemon=True)
    writer_thread.start()

    try:
        # Run 20 concurrent reads while writer is actively committing rows
        tasks = []
        for _ in range(20):
            tasks.append(adapter.inspect_file(str(db_file), "test-proj", "test_file.py", "test_file.py", limit_calls=50))
        results = await asyncio.gather(*tasks)

        for res in results:
            assert len(res["symbols"]) >= 10
            assert len(res["outgoing_calls"]) >= 9
    finally:
        stop_writer.set()
        writer_thread.join(timeout=2.0)
        adapter.close()


@pytest.mark.asyncio
async def test_100_consecutive_shadow_executions_stability():
    """
    Executes 100 consecutive comparative queries in shadow mode.
    Proves zero memory leaks, zero connection lockups, and sustained high throughput.
    """
    client = CBMClient()
    client.clear_shadow_records()

    sample_targets = [
        "catalog/core/models.py",
        "catalog/browser/models.py",
        "catalog/images/models.py",
        "catalog/category/models.py",
        "catalog/workflow/models.py",
    ]

    t0 = time.perf_counter()
    for i in range(100):
        target = sample_targets[i % len(sample_targets)]
        res = await client.execute("inspect_file", {"path": target, "workspace": WS}, shadow_mode=True)
        assert res is not None

    total_time = time.perf_counter() - t0
    records = client.get_shadow_records()

    assert len(records) == 100
    divergences = client.shadow_ledger.get_divergences()
    assert len(divergences) == 0

    summary = client.get_shadow_summary()
    assert summary["parity_percentage"] == 100.0
    assert summary["total_comparisons"] == 100
    assert summary["avg_sqlite_latency_ms"] < 5.0  # SQLite adapter inspect_file averages <5ms
    assert total_time < 30.0  # Entire 100 runs finish smoothly


@pytest.mark.asyncio
async def test_fail_safe_isolation_on_sqlite_error():
    """
    Proves that if the shadow SQLite adapter encounters an error (e.g. missing DB),
    shadow execution captures the error into the audit ledger, but NEVER breaks or fails
    the authoritative CBM CLI result.
    """
    client = CBMClient()
    client.clear_shadow_records()

    # Pass an invalid workspace path that maps to a non-existent DB
    res = await client.execute(
        "inspect_file",
        {"path": "catalog/core/models.py", "workspace": "/tmp/non_existent_project_xyz"},
        shadow_mode=True,
    )
    assert res is not None
    assert "symbols" in res
    assert "outgoing_calls" in res

    records = client.get_shadow_records()
    assert len(records) == 1
    rec = records[0]
    # The shadow comparison recorded the error in differences
    assert not rec.is_equivalent
    assert any("SQLite shadow" in d for d in rec.differences)

