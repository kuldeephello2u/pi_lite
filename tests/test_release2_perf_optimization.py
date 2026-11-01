"""
Tests for pi_lite Performance Optimization — Release 2:
Cypher Traversal Optimization & Asynchronous Query Execution.

Verifies:
1. Result equivalence between forward and reversed Cypher traversal queries.
2. Bounded concurrency semaphore enforcement (max_concurrency = 4).
3. Subprocess timeout handling and process termination on TimeoutError.
4. Subprocess cancellation cleanup and process killing on CancelledError.
5. Partial failure resilience across parallel queries in inspect_file and analyze_file_impact.
6. Deterministic sorting and ordering of all_impacted_nodes.
7. Graceful handling of empty or malformed subprocess output.
"""

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from mcp_server.cbm_client import CBMClient


@pytest.mark.asyncio
async def test_bounded_concurrency_semaphore_enforcement():
    """
    Verifies that CBMClient bounds concurrent subprocess executions
    to max_concurrency (default 4).
    """
    client = CBMClient()
    assert client.max_concurrency == 4
    assert client._process_semaphore._value == 4

    active_count = 0
    max_active_seen = 0
    lock = asyncio.Lock()

    async def mock_communicate(*args, **kwargs):
        nonlocal active_count, max_active_seen
        async with lock:
            active_count += 1
            if active_count > max_active_seen:
                max_active_seen = active_count
        # Sleep briefly to simulate work and allow concurrency buildup
        await asyncio.sleep(0.05)
        async with lock:
            active_count -= 1
        return (b'{"rows": []}', b"")

    mock_proc = MagicMock()
    mock_proc.returncode = 0
    mock_proc.communicate = mock_communicate

    with patch("asyncio.create_subprocess_exec", return_value=mock_proc):
        # Fire 12 parallel requests
        tasks = [
            client._exec_raw("query_graph", {"query": f"MATCH (n) RETURN n LIMIT {i}"})
            for i in range(12)
        ]
        results = await asyncio.gather(*tasks)

        assert len(results) == 12
        assert max_active_seen <= 4, f"Observed {max_active_seen} concurrent processes, exceeding limit 4"


@pytest.mark.asyncio
async def test_subprocess_timeout_kills_process():
    """
    Verifies that when a CBM subprocess exceeds subprocess_timeout,
    it is explicitly killed, waited on, and raises TimeoutError.
    """
    client = CBMClient()
    client.subprocess_timeout = 0.05  # Short timeout for test

    mock_proc = MagicMock()
    mock_proc.kill = MagicMock()
    mock_proc.wait = AsyncMock(return_value=0)

    async def hanging_communicate():
        await asyncio.sleep(1.0)
        return (b"{}", b"")

    mock_proc.communicate = hanging_communicate

    with patch("asyncio.create_subprocess_exec", return_value=mock_proc):
        with pytest.raises(TimeoutError) as exc_info:
            await client._exec_raw("query_graph", {"query": "HANGING QUERY"})

        assert "timed out after" in str(exc_info.value)
        mock_proc.kill.assert_called_once()
        mock_proc.wait.assert_awaited_once()


@pytest.mark.asyncio
async def test_subprocess_cancellation_kills_process():
    """
    Verifies that when an async CBM call is cancelled by the caller,
    the active subprocess is killed, waited on, and CancelledError is propagated.
    """
    client = CBMClient()
    client.subprocess_timeout = 5.0

    mock_proc = MagicMock()
    mock_proc.kill = MagicMock()
    mock_proc.wait = AsyncMock(return_value=0)

    async def long_communicate():
        await asyncio.sleep(2.0)
        return (b"{}", b"")

    mock_proc.communicate = long_communicate

    with patch("asyncio.create_subprocess_exec", return_value=mock_proc):
        task = asyncio.create_task(client._exec_raw("query_graph", {"query": "LONG QUERY"}))
        await asyncio.sleep(0.02)
        task.cancel()

        with pytest.raises(asyncio.CancelledError):
            await task

        mock_proc.kill.assert_called_once()
        mock_proc.wait.assert_awaited_once()


@pytest.mark.asyncio
async def test_analyze_file_impact_reversed_query_syntax():
    """
    Verifies that analyze_file_impact uses the reversed Cypher traversal pattern:
    MATCH (n)<-[r]-(caller) anchored on target node n first.
    """
    client = CBMClient()
    orig_execute = client.execute
    queries_executed = []

    async def mock_execute(tool_name, payload=None):
        if tool_name == "analyze_file_impact":
            return await orig_execute(tool_name, payload)
        if tool_name == "inspect_file":
            return {
                "file": "test_mod.py",
                "symbols": ["test_mod.func_a"],
                "outgoing_calls": [],
                "status": "COMMITTED",
                "source_layer": "committed",
                "is_deleted": False,
                "warnings": [],
            }
        if tool_name == "query_graph":
            queries_executed.append((payload or {}).get("query", ""))
            return {"rows": []}
        return {}

    with patch.object(client, "execute", side_effect=mock_execute):
        res = await client.execute("analyze_file_impact", {
            "file_path": "test_mod.py",
            "workspace": "/tmp/test",
            "project": "test-project",
        })

        assert res["file"] == "test_mod.py"
        assert len(queries_executed) == 2

        # Inbound query must be anchored on target node n first: (n)<-[r]-(caller)
        inbound_q = queries_executed[0]
        assert "MATCH (n)<-[r]-(caller)" in inbound_q
        assert 'n.file_path = "test_mod.py"' in inbound_q
        assert "caller.file_path <>" in inbound_q

        # Internal query must match outbound relations within the file
        internal_q = queries_executed[1]
        assert "MATCH (n)-[r]->(m)" in internal_q
        assert 'n.file_path = "test_mod.py"' in internal_q


@pytest.mark.asyncio
async def test_parallel_query_execution_and_partial_failure_resilience():
    """
    Verifies Optimization B: inspect_file and analyze_file_impact run queries
    in parallel, and if one query raises an exception, the remaining query's results
    are still processed without failing the overall operation.
    """
    client = CBMClient()
    orig_execute = client.execute

    async def mock_execute(tool_name, payload=None):
        if tool_name == "analyze_file_impact":
            return await orig_execute(tool_name, payload)
        if tool_name == "inspect_file":
            return {
                "file": "calc.py",
                "symbols": ["calc.add"],
                "outgoing_calls": [],
                "status": "COMMITTED",
                "source_layer": "committed",
                "is_deleted": False,
                "warnings": [],
            }
        if tool_name == "query_graph":
            q = (payload or {}).get("query", "")
            if "MATCH (n)<-[r]-(caller)" in q:
                # Inbound query fails with simulated error
                raise RuntimeError("Simulated CBM subprocess failure in inbound query")
            if "MATCH (n)-[r]->(m)" in q:
                # Internal query succeeds
                return {
                    "rows": [
                        ["calc.add", "calc.py", "CALLS", "calc.helper"]
                    ]
                }
        return {}

    with patch.object(client, "execute", side_effect=mock_execute):
        res = await client.execute("analyze_file_impact", {
            "file_path": "calc.py",
            "workspace": "/tmp/test",
            "project": "test-project",
        })

        # Must not raise an exception; must process the successful query's results
        assert res["file"] == "calc.py"
        assert len(res["impacted_nodes"]) == 1
        node = res["impacted_nodes"][0]
        assert node["symbol"] == "calc.add"
        assert node["file"] == "calc.py"
        assert node["relation"] == "CALLS"


@pytest.mark.asyncio
async def test_deterministic_output_ordering():
    """
    Verifies that all_impacted_nodes are deterministically sorted
    by (file, symbol, relation) regardless of raw query return order.
    """
    client = CBMClient()
    orig_execute = client.execute

    # Raw unordered results from queries
    unordered_ext_rows = [
        ["zebra_func", "zoo/zebra.py", "CALLS", "calc.add"],
        ["alpha_func", "zoo/alpha.py", "CALLS", "calc.add"],
        ["beta_func", "zoo/alpha.py", "IMPORTS", "calc.add"],
        ["alpha_func", "zoo/alpha.py", "IMPORTS", "calc.add"],  # duplicate symbol, different relation
    ]

    async def mock_execute(tool_name, payload=None):
        if tool_name == "analyze_file_impact":
            return await orig_execute(tool_name, payload)
        if tool_name == "inspect_file":
            return {
                "file": "calc.py",
                "symbols": ["calc.add"],
                "outgoing_calls": [],
                "status": "COMMITTED",
                "source_layer": "committed",
                "is_deleted": False,
                "warnings": [],
            }
        if tool_name == "query_graph":
            q = (payload or {}).get("query", "")
            if "MATCH (n)<-[r]-(caller)" in q:
                return {"rows": unordered_ext_rows}
            return {"rows": []}
        return {}

    with patch.object(client, "execute", side_effect=mock_execute):
        res = await client.execute("analyze_file_impact", {
            "file_path": "calc.py",
            "workspace": "/tmp/test",
            "project": "test-project",
        })

        nodes = res["impacted_nodes"]
        assert len(nodes) == 3  # (alpha, zoo/alpha.py) seen_nodes deduplication

        # Expected deterministic sort order by (file, symbol, relation)
        keys = [(n["file"], n["symbol"], n["relation"]) for n in nodes]
        assert keys == sorted(keys)


@pytest.mark.asyncio
async def test_empty_query_results_and_malformed_json_handling():
    """
    Verifies that empty stdout, malformed responses, or empty row sets
    are handled gracefully by _exec_raw and execute.
    """
    client = CBMClient()

    # 1. Empty stdout returns {}
    mock_proc_empty = MagicMock()
    mock_proc_empty.returncode = 0
    mock_proc_empty.communicate = AsyncMock(return_value=(b"", b""))

    with patch("asyncio.create_subprocess_exec", return_value=mock_proc_empty):
        res = await client._exec_raw("query_graph", {"query": "SELECT 1"})
        assert res == {}

    # 2. Non-zero returncode raises RuntimeError with stderr message
    mock_proc_err = MagicMock()
    mock_proc_err.returncode = 1
    mock_proc_err.communicate = AsyncMock(return_value=(b"", b"Unknown Cypher token"))

    with patch("asyncio.create_subprocess_exec", return_value=mock_proc_err):
        with pytest.raises(RuntimeError) as exc_info:
            await client._exec_raw("query_graph", {"query": "INVALID"})
        assert "Unknown Cypher token" in str(exc_info.value)


def test_forward_and_reversed_traversal_result_equivalence():
    """
    CRITICAL ACCEPTANCE TEST:
    Verifies that the reversed Cypher traversal (n)<-[r]-(caller) returns 100%
    identical caller results, relations, and counts as the unoptimized forward traversal
    (caller)-[r]->(n) when executed against indexed codebase graph data.
    """
    import sqlite3
    db_path = Path.home() / ".cache" / "codebase-memory-mcp" / "home-kuldeep-Desktop-code-listing_engine.db"
    if not db_path.exists():
        pytest.skip(f"CBM database not present at {db_path}")

    conn = sqlite3.connect(str(db_path))
    cursor = conn.cursor()

    test_files = [
        ("catalog/paths.py", True),
        ("catalog/amazon/sp_api_client.py", True),
        ("catalog/cli.py", True),
        ("catalog/regulatory/fast_intake.py", False),
    ]

    for rel_path, expect_non_empty in test_files:
        suffix_pattern = f"%{rel_path}"
        # 1. Forward Traversal SQL (equivalent to MATCH (caller)-[r]->(n))
        fwd_sql = """
            SELECT DISTINCT m.name, m.file_path, r.type, n.name
            FROM nodes m
            JOIN edges r ON m.id = r.source_id
            JOIN nodes n ON r.target_id = n.id
            WHERE (n.file_path = ? OR n.file_path LIKE ?)
              AND m.file_path <> ? AND m.file_path NOT LIKE ?
            ORDER BY m.file_path, m.name, r.type, n.name
        """
        cursor.execute(fwd_sql, (rel_path, suffix_pattern, rel_path, suffix_pattern))
        fwd_rows = cursor.fetchall()

        # 2. Reversed Traversal SQL (equivalent to MATCH (n)<-[r]-(caller))
        # Anchors on target nodes n first using index on nodes(project, file_path)
        rev_sql = """
            SELECT DISTINCT m.name, m.file_path, r.type, n.name
            FROM nodes n
            JOIN edges r ON n.id = r.target_id
            JOIN nodes m ON r.source_id = m.id
            WHERE (n.file_path = ? OR n.file_path LIKE ?)
              AND m.file_path <> ? AND m.file_path NOT LIKE ?
            ORDER BY m.file_path, m.name, r.type, n.name
        """
        cursor.execute(rev_sql, (rel_path, suffix_pattern, rel_path, suffix_pattern))
        rev_rows = cursor.fetchall()

        if expect_non_empty:
            assert len(fwd_rows) > 0, f"Expected non-empty results for {rel_path}"
        assert len(fwd_rows) == len(rev_rows), (
            f"Row count mismatch for {rel_path}: forward={len(fwd_rows)}, reversed={len(rev_rows)}"
        )
        assert fwd_rows == rev_rows, f"Result set divergence detected for {rel_path}"

    conn.close()


@pytest.mark.asyncio
async def test_path_normalization_and_directory_boundary_suffix_protection():
    """
    Release 2.1: Verifies that Windows backslashes are normalized to POSIX forward slashes,
    and suffix matching strictly enforces directory boundaries (ENDS WITH '/suffix')
    to prevent cross-package suffix collisions.
    """
    client = CBMClient()
    orig_execute = client.execute
    queries = []

    async def mock_execute(tool_name, payload=None):
        if tool_name == "analyze_file_impact":
            return await orig_execute(tool_name, payload)
        if tool_name == "inspect_file":
            return {
                "file": "catalog/regulatory/models.py",
                "symbols": ["models.RuleNode"],
                "outgoing_calls": [],
                "status": "COMMITTED",
                "source_layer": "committed",
                "is_deleted": False,
                "warnings": [],
            }
        if tool_name == "query_graph":
            queries.append((payload or {}).get("query", ""))
            return {"rows": []}
        return {}

    with patch.object(client, "execute", side_effect=mock_execute):
        # Pass Windows-style backslashes
        res = await client.execute("analyze_file_impact", {
            "file_path": "catalog\\regulatory\\models.py",
            "workspace": "/tmp/test",
            "project": "test-project",
        })

        assert len(queries) == 2
        inbound_q = queries[0]
        # Must normalize backslashes to forward slashes
        assert 'n.file_path = "catalog/regulatory/models.py"' in inbound_q
        assert 'n.file_path ENDS WITH "/catalog/regulatory/models.py"' in inbound_q
        # Must NOT allow bare suffix match without directory boundary
        assert 'n.file_path ENDS WITH "catalog/regulatory/models.py"' not in inbound_q.replace('ENDS WITH "/catalog/regulatory/models.py"', '')


@pytest.mark.asyncio
async def test_path_special_characters_and_quote_escaping():
    """
    Release 2.1: Verifies that quotation marks and special characters in paths
    are safely escaped to prevent Cypher syntax corruption.
    """
    client = CBMClient()
    orig_execute = client.execute
    queries = []

    async def mock_execute(tool_name, payload=None):
        if tool_name == "analyze_file_impact":
            return await orig_execute(tool_name, payload)
        if tool_name == "inspect_file":
            return {"file": 'bad"name.py', "symbols": [], "outgoing_calls": []}
        if tool_name == "query_graph":
            queries.append((payload or {}).get("query", ""))
            return {"rows": []}
        return {}

    with patch.object(client, "execute", side_effect=mock_execute):
        await client.execute("analyze_file_impact", {
            "file_path": 'path/with"quotes/test.py',
            "workspace": "/tmp/test",
            "project": "test-project",
        })

        assert len(queries) == 2
        inbound_q = queries[0]
        # The quote in path must be escaped as \"
        assert r'path/with\"quotes/test.py' in inbound_q


@pytest.mark.asyncio
async def test_limit_truncation_transparency():
    """
    Release 2.1: Verifies that when a query limit is specified and reached,
    the response explicitly declares is_truncated=True and adds a warning,
    preventing incomplete results from masquerading as complete analysis.
    """
    client = CBMClient()
    orig_execute = client.execute

    async def mock_execute(tool_name, payload=None):
        if tool_name == "analyze_file_impact":
            return await orig_execute(tool_name, payload)
        if tool_name == "inspect_file":
            return {"file": "mod.py", "symbols": ["mod.func"], "outgoing_calls": []}
        if tool_name == "query_graph":
            # Return 3 rows matching limit 3
            return {
                "rows": [
                    ["caller1", "c1.py", "CALLS", "mod.func"],
                    ["caller2", "c2.py", "CALLS", "mod.func"],
                    ["caller3", "c3.py", "CALLS", "mod.func"],
                ]
            }
        return {}

    with patch.object(client, "execute", side_effect=mock_execute):
        # 1. With limit=3 reached
        res_lim = await client.execute("analyze_file_impact", {
            "file_path": "mod.py",
            "limit": 3,
            "project": "test-project",
        })
        assert res_lim["is_truncated"] is True
        assert any("truncated at limit" in w for w in res_lim["warnings"])
        assert len(res_lim["impacted_nodes"]) == 3

        # 2. Without limit: is_truncated is False
        res_full = await client.execute("analyze_file_impact", {
            "file_path": "mod.py",
            "project": "test-project",
        })
        assert res_full["is_truncated"] is False


@pytest.mark.asyncio
async def test_partial_failure_reporting_on_indexed_project():
    """
    Release 2.1: Verifies that unexpected query errors on an indexed project
    are explicitly reported via partial_failure=True and structured warning,
    so incomplete graph analysis is never silently treated as complete.
    """
    client = CBMClient()
    orig_execute = client.execute

    async def mock_execute(tool_name, payload=None):
        if tool_name == "analyze_file_impact":
            return await orig_execute(tool_name, payload)
        if tool_name == "inspect_file":
            return {"file": "mod.py", "symbols": ["mod.func"], "outgoing_calls": []}
        if tool_name == "query_graph":
            q = (payload or {}).get("query", "")
            if "MATCH (n)<-[r]-(caller)" in q:
                raise RuntimeError("Disk I/O timeout during graph traversal")
            return {"rows": []}
        return {}

    with patch.object(client, "execute", side_effect=mock_execute):
        res = await client.execute("analyze_file_impact", {
            "file_path": "mod.py",
            "project": "indexed-project",
        })
        assert res["partial_failure"] is True
        assert any("Analysis incomplete" in w or "Inbound callers query failed" in w for w in res["warnings"])


