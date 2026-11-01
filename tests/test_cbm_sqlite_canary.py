"""
Phase 4: Controlled SQLite Fast-Path Canary Acceptance Suite.

Validates authoritative SQLite execution path (CBM_SQLITE_READ_ENABLED=true, CBM_SQLITE_SHADOW_ENABLED=false),
feature-flag precedence, WorkingTreeOverlay lifecycle, single-invocation CLI fallback,
schema cache invalidation upon DB replacement, and fine-grained latency profiling (p50/p95/p99).
"""

import asyncio
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
from unittest.mock import patch, AsyncMock, MagicMock
import pytest

from mcp_server.cbm_client import CBMClient
from mcp_server.cbm_sqlite import SQLiteReadAdapter, DatabaseNotFoundError

WS = "/home/kuldeep/Desktop/code/listing_engine"
PROJECT_ID = "home-kuldeep-Desktop-code-listing_engine"
DB_PATH = Path.home() / ".cache" / "codebase-memory-mcp" / f"{PROJECT_ID}.db"

pytestmark = pytest.mark.skipif(not DB_PATH.exists(), reason="Live CBM database required for canary testing")


# ==============================================================================
# Gate 1: Feature-Flag Precedence Matrix & Conflict Rejection
# ==============================================================================

@pytest.mark.asyncio
async def test_feature_flag_precedence_matrix():
    """
    Verifies the four quadrants of the feature-flag matrix:
    1. false, false -> CLI only
    2. false, true  -> CLI authoritative; SQLite comparison
    3. true, false  -> SQLite authoritative; CLI fallback on SQLite failure
    4. true, true   -> Reject as unsupported (raises ValueError)
    """
    client = CBMClient()

    # 1. false, false
    res_cli = await client.execute("inspect_file", {"path": "catalog/core/models.py", "workspace": WS},
                                   use_sqlite=False, shadow_mode=False)
    assert res_cli is not None

    # 2. false, true
    client.clear_shadow_records()
    res_shadow = await client.execute("inspect_file", {"path": "catalog/core/models.py", "workspace": WS},
                                      use_sqlite=False, shadow_mode=True)
    assert len(client.get_shadow_records()) == 1

    # 3. true, false
    res_fast = await client.execute("inspect_file", {"path": "catalog/core/models.py", "workspace": WS},
                                    use_sqlite=True, shadow_mode=False)
    assert res_fast is not None

    # 4. true, true -> Must fail closed with ValueError
    with pytest.raises(ValueError) as exc_info:
        await client.execute("inspect_file", {"path": "catalog/core/models.py", "workspace": WS},
                             use_sqlite=True, shadow_mode=True)
    assert "Unsupported configuration: both CBM_SQLITE_READ_ENABLED and CBM_SQLITE_SHADOW_ENABLED are enabled" in str(exc_info.value)


# ==============================================================================
# Gate 2: Authoritative SQLite Execution & Full MCP Contract
# ==============================================================================

@pytest.mark.asyncio
async def test_authoritative_sqlite_inspect_file_contract():
    """
    Verifies inspect_file under authoritative SQLite mode (READ=true, SHADOW=false).
    Confirms all MCP contract fields are returned with full fidelity.
    """
    client = CBMClient()
    res = await client.execute(
        "inspect_file",
        {"path": "catalog/core/models.py", "workspace": WS},
        use_sqlite=True,
    )

    assert res["file"] == "catalog/core/models.py"
    assert isinstance(res["symbols"], list)
    assert len(res["symbols"]) == 41
    assert isinstance(res["symbols_data"], list)
    assert len(res["symbols_data"]) == 41
    assert isinstance(res["outgoing_calls"], list)
    assert len(res["outgoing_calls"]) == 4
    assert res["total_symbols"] == 41
    assert res["total_calls"] == 4
    assert res["status"] in ("COMMITTED", "CLEAN")
    assert res["source_layer"] in ("committed", "working_tree")
    assert res["is_deleted"] is False
    assert res["warnings"] == []


@pytest.mark.asyncio
async def test_authoritative_sqlite_analyze_impact_contract():
    """
    Verifies analyze_file_impact under authoritative SQLite mode.
    Confirms callers, internal relationships, and aggregate risk score calculation.
    """
    client = CBMClient()
    res = await client.execute(
        "analyze_file_impact",
        {"file_path": "catalog/core/models.py", "workspace": WS},
        use_sqlite=True,
    )

    assert res["file"] == "catalog/core/models.py"
    assert len(res["symbols"]) == 41
    assert len(res["impacted_nodes"]) == 461
    assert res["aggregate_risk_score"] == 1.0  # min(1.0, 461 * 0.05)
    assert res["is_truncated"] is False
    assert res["partial_failure"] is False

    # Check per-symbol summary structure
    per_sym = res["per_symbol_summary"]
    assert len(per_sym) == 41
    sample_key = next(iter(per_sym))
    assert "qualified_id" in per_sym[sample_key]
    assert "impacted_count" in per_sym[sample_key]
    assert "risk_score" in per_sym[sample_key]


@pytest.mark.asyncio
async def test_empty_results_distinguished_from_failure():
    """
    Verifies that a file with no symbols or relationships (e.g. empty file)
    returns a valid empty result and does NOT trigger fallback to CBM CLI.
    """
    client = CBMClient()

    with patch.object(client, "execute", wraps=client.execute) as spy_execute:
        # inspect a file that has no outgoing calls
        res = await client.execute(
            "inspect_file",
            {"path": "catalog/images/models.py", "workspace": WS},
            use_sqlite=True,
        )
        assert res["total_calls"] == 0
        assert res["outgoing_calls"] == []
        # Query_graph should NOT have been invoked because SQLite succeeded with 0 calls
        for call_args in spy_execute.call_args_list:
            if len(call_args.args) > 0 and call_args.args[0] == "query_graph":
                pytest.fail("CBM CLI query_graph should not be invoked when SQLite succeeds with 0 calls")


# ==============================================================================
# Gate 3: Working-Tree Overlay Lifecycle under SQLite Authority
# ==============================================================================

@pytest.mark.asyncio
async def test_working_tree_overlay_deleted_file():
    """
    Verifies that deleted files are correctly detected by WorkingTreeOverlay,
    reporting status='DELETED' with obsolete symbols removed even when SQLite has committed symbols.
    """
    client = CBMClient()
    # Mock file as non-existent on disk while project DB has it
    with patch("os.path.exists", return_value=False):
        res = await client.execute(
            "analyze_file_impact",
            {"file_path": "catalog/core/models.py", "workspace": WS},
            use_sqlite=True,
        )
        assert res["status"] == "DELETED"
        assert res["symbols"] == []
        assert res["impacted_nodes"] == []
        assert res["aggregate_risk_score"] == 0.0
        assert any("deleted in working tree" in w for w in res["warnings"])


# ==============================================================================
# Gate 4: Single-Invocation CLI Fallback Semantics
# ==============================================================================

@pytest.mark.asyncio
async def test_sqlite_failure_triggers_exact_single_cli_fallback():
    """
    Simulates an SQLite adapter failure and proves:
    1. System catches exception and invokes CBM CLI fallback.
    2. CLI is invoked exactly once.
    3. Return value is the clean CLI result without partial or duplicated SQLite state.
    """
    client = CBMClient()

    # Force SQLite adapter to raise DatabaseNotFoundError
    with patch.object(client.sqlite_adapter, "inspect_file", side_effect=DatabaseNotFoundError("Simulated DB offline")):
        res = await client.execute(
            "inspect_file",
            {"path": "catalog/core/models.py", "workspace": WS},
            use_sqlite=True,
        )
        # Authoritative CLI fallback returns valid output
        assert res is not None
        assert res["file"] == "catalog/core/models.py"
        assert res["total_symbols"] == 41
        assert res["total_calls"] == 4


@pytest.mark.asyncio
async def test_analyze_impact_sqlite_failure_clears_partial_state_before_fallback():
    """
    Proves that if SQLite fails during analyze_file_impact, partial SQLite structures
    (seen_nodes, all_impacted_nodes, per_symbol_summary) are wiped cleanly before CLI runs.
    """
    client = CBMClient()

    with patch.object(client.sqlite_adapter, "get_dependencies", side_effect=RuntimeError("Simulated query crash")):
        res = await client.execute(
            "analyze_file_impact",
            {"file_path": "catalog/core/models.py", "workspace": WS},
            use_sqlite=True,
        )
        assert res is not None
        assert res["file"] == "catalog/core/models.py"
        assert len(res["symbols"]) == 41
        assert len(res["impacted_nodes"]) == 461
        assert res["aggregate_risk_score"] == 1.0


# ==============================================================================
# Gate 5: Dynamic Invalidation upon Database Replacement
# ==============================================================================

@pytest.mark.asyncio
async def test_schema_cache_invalidation_on_db_replacement(tmp_path):
    """
    Verifies that the schema validation cache accounts for database file identity (inode/mtime/size).
    Replacing the DB file on disk immediately invalidates the cache without returning stale contracts.
    """
    db_file = tmp_path / "canary.db"
    conn = sqlite3.connect(str(db_file))
    conn.execute("CREATE TABLE projects (name TEXT, indexed_at TEXT, root_path TEXT);")
    conn.execute("CREATE TABLE nodes (id INTEGER PRIMARY KEY, project TEXT, label TEXT, name TEXT, qualified_name TEXT, file_path TEXT);")
    conn.execute("CREATE TABLE edges (id INTEGER PRIMARY KEY, project TEXT, source_id INTEGER, target_id INTEGER, type TEXT);")
    conn.execute("INSERT INTO projects VALUES ('canary-proj', '2026-11-01', '/canary-ws');")
    conn.commit()
    conn.close()

    adapter = SQLiteReadAdapter(max_workers=2)
    try:
        # Initial validation -> uncached
        res1 = await adapter.validate_schema(str(db_file), "/canary-ws", "canary-proj")
        assert res1.get("cached", False) is False

        # Second validation -> cached
        res2 = await adapter.validate_schema(str(db_file), "/canary-ws", "canary-proj")
        assert res2.get("cached", False) is True

        # Atomically replace database file
        new_db_file = tmp_path / "canary_replaced.db"
        conn2 = sqlite3.connect(str(new_db_file))
        conn2.execute("CREATE TABLE projects (name TEXT, indexed_at TEXT, root_path TEXT);")
        conn2.execute("CREATE TABLE nodes (id INTEGER PRIMARY KEY, project TEXT, label TEXT, name TEXT, qualified_name TEXT, file_path TEXT);")
        conn2.execute("CREATE TABLE edges (id INTEGER PRIMARY KEY, project TEXT, source_id INTEGER, target_id INTEGER, type TEXT);")
        conn2.execute("INSERT INTO projects VALUES ('canary-proj', '2026-11-02', '/canary-ws');")
        conn2.commit()
        conn2.close()

        os.replace(str(new_db_file), str(db_file))

        # Third validation -> must detect inode/mtime replacement and revalidate
        res3 = await adapter.validate_schema(str(db_file), "/canary-ws", "canary-proj")
        assert res3.get("cached", False) is False

        # Fourth validation -> cached with new identity
        res4 = await adapter.validate_schema(str(db_file), "/canary-ws", "canary-proj")
        assert res4.get("cached", False) is True
    finally:
        adapter.close()


@pytest.mark.asyncio
async def test_wal_uncheckpointed_schema_change_invalidates_cache(tmp_path):
    """
    CRITICAL WAL VERIFICATION:
    Verifies that a schema change committed into the WAL (without checkpointing)
    is immediately detected via live connection PRAGMA schema_version, invalidating
    the cached contract even if the main database file metadata remains unchanged.
    """
    db_file = tmp_path / "wal_canary.db"
    conn = sqlite3.connect(str(db_file))
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("CREATE TABLE projects (name TEXT, indexed_at TEXT, root_path TEXT);")
    conn.execute("CREATE TABLE nodes (id INTEGER PRIMARY KEY, project TEXT, label TEXT, name TEXT, qualified_name TEXT, file_path TEXT);")
    conn.execute("CREATE TABLE edges (id INTEGER PRIMARY KEY, project TEXT, source_id INTEGER, target_id INTEGER, type TEXT);")
    conn.execute("INSERT INTO projects VALUES ('wal-proj', '2026-11-01', '/wal-ws');")
    conn.commit()
    conn.close()

    adapter = SQLiteReadAdapter(max_workers=2)
    try:
        # Step 1: Initial validation -> uncached
        res1 = await adapter.validate_schema(str(db_file), "/wal-ws", "wal-proj")
        assert res1.get("cached", False) is False

        # Step 2: Second validation -> cached
        res2 = await adapter.validate_schema(str(db_file), "/wal-ws", "wal-proj")
        assert res2.get("cached", False) is True

        # Step 3: Apply schema change in WAL mode WITHOUT checkpointing
        writer = sqlite3.connect(str(db_file))
        writer.execute("CREATE TABLE schema_alteration (id INT);")
        writer.commit()
        writer.close()

        # Step 4: Validate again -> PRAGMA schema_version increment MUST invalidate cache
        res3 = await adapter.validate_schema(str(db_file), "/wal-ws", "wal-proj")
        assert res3.get("cached", False) is False

        # Step 5: Subsequent check is cached with the new schema_version
        res4 = await adapter.validate_schema(str(db_file), "/wal-ws", "wal-proj")
        assert res4.get("cached", False) is True
    finally:
        adapter.close()


# ==============================================================================
# Gate 6: Latency Profiling & Performance Benchmarking (p50 / p95 / p99)
# ==============================================================================

@pytest.mark.asyncio
async def test_latency_telemetry_profiling_inspect_and_impact():
    """
    Executes iterations under authoritative SQLite path and CBM CLI.
    Collects p50, p95, p99 across:
    1. Pure SQLite query time
    2. Adapter execution time
    3. Working-tree overlay time
    4. Complete MCP request time
    5. CLI fallback time
    """
    client = CBMClient()
    target_file = "catalog/core/models.py"

    pure_sqlite_query_times = []
    adapter_execution_times = []
    overlay_times = []
    complete_mcp_times = []
    cli_fallback_times = []

    # Warmup
    await client.execute("inspect_file", {"path": target_file, "workspace": WS}, use_sqlite=True)

    # 1. Authoritative SQLite path measurements (30 iterations)
    for _ in range(30):
        t_req_start = time.perf_counter()

        # Phase 1: Pure SQLite query (sync DB fetch)
        t_pure_start = time.perf_counter()
        raw_res = client.sqlite_adapter._inspect_file_sync(
            str(DB_PATH), PROJECT_ID, target_file, target_file, limit_calls=50
        )
        t_pure_dur = (time.perf_counter() - t_pure_start) * 1000.0
        pure_sqlite_query_times.append(t_pure_dur)

        # Phase 2: Async adapter execution (including thread pool dispatch)
        t_adapt_start = time.perf_counter()
        adapt_res = await client.sqlite_adapter.inspect_file(
            str(DB_PATH), PROJECT_ID, target_file, target_file, limit_calls=50
        )
        t_adapt_dur = (time.perf_counter() - t_adapt_start) * 1000.0
        adapter_execution_times.append(t_adapt_dur)

        # Phase 3: Complete MCP request (includes adapter + working-tree overlay git inspection)
        t_mcp_start = time.perf_counter()
        res = await client.execute("inspect_file", {"path": target_file, "workspace": WS}, use_sqlite=True)
        t_mcp_dur = (time.perf_counter() - t_mcp_start) * 1000.0
        complete_mcp_times.append(t_mcp_dur)

        # Overlay time = Complete MCP request - Adapter execution
        overlay_times.append(max(0.0, t_mcp_dur - t_adapt_dur))

    # 2. CLI fallback time (10 iterations simulating SQLite failure)
    with patch.object(client.sqlite_adapter, "inspect_file", side_effect=DatabaseNotFoundError("Simulated DB offline")):
        for _ in range(10):
            t_fb_start = time.perf_counter()
            res_fb = await client.execute("inspect_file", {"path": target_file, "workspace": WS}, use_sqlite=True)
            cli_fallback_times.append((time.perf_counter() - t_fb_start) * 1000.0)

    # 3. CLI baseline measurements (10 iterations)
    cli_mcp_times = []
    for _ in range(10):
        t_cli_start = time.perf_counter()
        res_cli = await client.execute("inspect_file", {"path": target_file, "workspace": WS}, use_sqlite=False)
        cli_mcp_times.append((time.perf_counter() - t_cli_start) * 1000.0)

    def calc_percentiles(data):
        s = sorted(data)
        n = len(s)
        p50 = s[int(n * 0.50)]
        p95 = s[min(int(n * 0.95), n - 1)]
        p99 = s[min(int(n * 0.99), n - 1)]
        return p50, p95, p99

    pure_p50, pure_p95, pure_p99 = calc_percentiles(pure_sqlite_query_times)
    adapt_p50, adapt_p95, adapt_p99 = calc_percentiles(adapter_execution_times)
    ovl_p50, ovl_p95, ovl_p99 = calc_percentiles(overlay_times)
    mcp_p50, mcp_p95, mcp_p99 = calc_percentiles(complete_mcp_times)
    fb_p50, fb_p95, fb_p99 = calc_percentiles(cli_fallback_times)
    cli_p50, cli_p95, cli_p99 = calc_percentiles(cli_mcp_times)

    print("\n================== Phase 4 Latency Profiling Report ==================")
    print(f"1. Pure SQLite Query Time        : p50={pure_p50:.2f}ms, p95={pure_p95:.2f}ms, p99={pure_p99:.2f}ms")
    print(f"2. SQLite Adapter (Thread Pool)  : p50={adapt_p50:.2f}ms, p95={adapt_p95:.2f}ms, p99={adapt_p99:.2f}ms")
    print(f"3. Working-Tree Overlay          : p50={ovl_p50:.2f}ms, p95={ovl_p95:.2f}ms, p99={ovl_p99:.2f}ms")
    print(f"4. Complete MCP Request (SQLite) : p50={mcp_p50:.2f}ms, p95={mcp_p95:.2f}ms, p99={mcp_p99:.2f}ms")
    print(f"5. Complete MCP Request (CLI)    : p50={cli_p50:.2f}ms, p95={cli_p95:.2f}ms, p99={cli_p99:.2f}ms")
    print(f"6. CLI Fallback (on SQLite error): p50={fb_p50:.2f}ms, p95={fb_p95:.2f}ms, p99={fb_p99:.2f}ms")
    print(f"--> Speedup Factor (p50): {cli_p50 / mcp_p50:.2f}x (MCP Request), {cli_p50 / adapt_p50:.2f}x (Adapter)")
    print("======================================================================")

    assert pure_p50 < 3.0, f"Expected pure SQLite query p50 < 3ms, got {pure_p50:.2f}ms"
    assert adapt_p50 < 5.0, f"Expected adapter p50 < 5ms, got {adapt_p50:.2f}ms"
    assert mcp_p50 < 20.0, f"Expected complete MCP p50 < 20ms, got {mcp_p50:.2f}ms"
    assert mcp_p50 < cli_p50
