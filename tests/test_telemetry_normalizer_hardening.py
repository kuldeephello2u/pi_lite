"""tests.test_telemetry_normalizer_hardening: Rigorous verification of telemetry hardening requirements.

Verifies:
1. Alias conflict rejection (fail-closed).
2. Malformed payloads and size boundaries on extra_telemetry (>50 keys, >64KB).
3. Strict rejection of unknown arguments on non-telemetry read-only intelligence tools.
4. Strict rejection of unknown arguments on state-changing execution tools.
5. Pytest interruption simulation (exitstatus=2 / SIGINT).
6. Pytest collection failure simulation (exitstatus=4).
7. Socket transport timeout / failure engaging local JSONL fallback without raising.
8. Transport deduplication: successful socket emission avoids double-writing to JSONL.
9. Concurrency: safe file append with flock preventing corrupted JSONL records.
"""
from __future__ import annotations

import asyncio
from concurrent.futures import ProcessPoolExecutor
import json
import os
from pathlib import Path
import tempfile
import time
from unittest.mock import MagicMock, patch
import pytest

from fastmcp.exceptions import ToolError
from mcp_server.pytest_hook import (
    emit_test_telemetry_sync,
    pytest_terminal_summary,
)
from mcp_server.server import mcp
from mcp_server.telemetry_normalizer import (
    MAX_EXTRA_METADATA_BYTES,
    MAX_EXTRA_METADATA_KEYS,
    READ_ONLY_INTELLIGENCE_TOOLS,
    STATE_CHANGING_EXECUTION_TOOLS,
    TELEMETRY_TOOLS,
    normalize_tool_arguments,
)


# ----------------------------------------------------------------------
# 1. Alias Conflict Tests (Fail-Closed)
# ----------------------------------------------------------------------

@pytest.mark.asyncio
async def test_task_started_alias_conflict_rejection():
    """Verify task_started rejects conflicting intent and title values."""
    with pytest.raises(ToolError) as exc_info:
        await mcp.call_tool("task_started", {
            "intent": "Primary Intent",
            "title": "Conflicting Title",
        })
    assert "Alias conflict for tool 'task_started'" in str(exc_info.value)
    assert "intent" in str(exc_info.value)


@pytest.mark.asyncio
async def test_task_started_multiple_alias_conflict_rejection():
    """Verify task_started rejects two conflicting aliases for the same canonical field."""
    with pytest.raises(ToolError) as exc_info:
        await mcp.call_tool("task_started", {
            "title": "Title Alpha",
            "name": "Name Beta",
        })
    assert "Alias conflict for tool 'task_started'" in str(exc_info.value)


@pytest.mark.asyncio
async def test_record_outcome_conflict_outcome_vs_success():
    """Verify record_outcome rejects outcome='SUCCESS' when success=False."""
    with pytest.raises(ToolError) as exc_info:
        await mcp.call_tool("record_outcome", {
            "outcome": "SUCCESS",
            "success": False,
        })
    assert "Alias conflict for tool 'record_outcome'" in str(exc_info.value)
    assert "cannot specify outcome='SUCCESS' with conflicting success=False" in str(exc_info.value)


@pytest.mark.asyncio
async def test_record_outcome_conflict_category_vs_event():
    """Verify record_outcome rejects differing category and event values."""
    with pytest.raises(ToolError) as exc_info:
        await mcp.call_tool("record_outcome", {
            "category": "database_migration",
            "event": "system_upgrade",
        })
    assert "Alias conflict for tool 'record_outcome'" in str(exc_info.value)
    assert "conflicting category='database_migration' and event='system_upgrade'" in str(exc_info.value)


@pytest.mark.asyncio
async def test_edit_completed_conflict_file_path_vs_files():
    """Verify edit_completed rejects conflicting file_path and files."""
    with pytest.raises(ToolError) as exc_info:
        await mcp.call_tool("edit_completed", {
            "file_path": "order_service/models.py",
            "files": ["order_service/views.py", "order_service/routes.py"],
        })
    assert "Alias conflict for tool 'edit_completed'" in str(exc_info.value)


@pytest.mark.asyncio
async def test_tests_run_conflict_top_level_vs_test_results():
    """Verify tests_run rejects conflicting top-level passed vs test_results.passed."""
    with pytest.raises(ToolError) as exc_info:
        await mcp.call_tool("tests_run", {
            "passed": 10,
            "test_results": {"passed": 5},
        })
    assert "Alias conflict for tool 'tests_run'" in str(exc_info.value)


# ----------------------------------------------------------------------
# 2. Malformed Payloads & Size Boundaries on extra_telemetry
# ----------------------------------------------------------------------

@pytest.mark.asyncio
async def test_extra_telemetry_key_count_boundary():
    """Verify extra_telemetry rejects more than 50 arbitrary keys."""
    too_many_keys = {f"custom_key_{i}": f"val_{i}" for i in range(MAX_EXTRA_METADATA_KEYS + 5)}
    with pytest.raises(ToolError) as exc_info:
        await mcp.call_tool("record_outcome", {
            "outcome": "SUCCESS",
            **too_many_keys,
        })
    assert "extra_telemetry exceeded maximum key count" in str(exc_info.value)


@pytest.mark.asyncio
async def test_extra_telemetry_payload_size_boundary():
    """Verify extra_telemetry rejects payloads larger than 64KB."""
    large_payload = {"large_blob": "x" * (MAX_EXTRA_METADATA_BYTES + 1024)}
    with pytest.raises(ToolError) as exc_info:
        await mcp.call_tool("record_outcome", {
            "outcome": "SUCCESS",
            **large_payload,
        })
    assert "payload exceeds size limit" in str(exc_info.value)


# ----------------------------------------------------------------------
# 3. Strict Rejection of Unknown Arguments on Non-Telemetry Tools
# ----------------------------------------------------------------------

@pytest.mark.asyncio
async def test_read_only_tools_reject_unknown_arguments():
    """Verify read-only intelligence tools strictly reject unknown arguments."""
    for tool_name in ["analyze_impact", "trace_dependencies", "check_architecture"]:
        with pytest.raises(ToolError) as exc_info:
            await mcp.call_tool(tool_name, {
                "file": "foo.py" if tool_name == "analyze_impact" else None,
                "symbol": "Bar" if tool_name == "trace_dependencies" else None,
                "workspace": "/tmp",
                "force": True,
                "arbitrary_mode": "readonly",
            })
        err_msg = str(exc_info.value)
        assert f"Tool '{tool_name}' strictly rejects unknown arguments" in err_msg


@pytest.mark.asyncio
async def test_unrelated_mcp_tool_strictly_rejects_arbitrary_kwargs():
    """Regression test: verifies unrelated non-telemetry MCP tools (query_graph, scan_topology)
    strictly reject unexpected or arbitrary kwargs at the middleware boundary.
    """
    for tool_name, valid_args in [
        ("query_graph", {"query": "MATCH (n) RETURN n"}),
        ("scan_topology", {"root_path": "/tmp", "mode": "cached"}),
    ]:
        payload = dict(valid_args)
        payload["unexpected_injected_argument"] = "arbitrary_value_123"
        payload["silent_bypass_attempt"] = True

        with pytest.raises(ToolError) as exc_info:
            await mcp.call_tool(tool_name, payload)

        err_msg = str(exc_info.value)
        assert f"Tool '{tool_name}' strictly rejects unknown arguments" in err_msg
        assert "unexpected_injected_argument" in err_msg
        assert "silent_bypass_attempt" in err_msg


@pytest.mark.asyncio
async def test_state_changing_tools_reject_unknown_arguments():
    """Verify state-changing execution tools (e.g. manage_adr) strictly reject unknown arguments."""
    with pytest.raises(ToolError) as exc_info:
        await mcp.call_tool("manage_adr", {
            "action": "list",
            "dry_run": True,
            "extra_param": 123,
        })
    err_msg = str(exc_info.value)
    assert "Tool 'manage_adr' strictly rejects unknown arguments" in err_msg


def test_unclassified_tool_defaults_to_strict_rejection():
    """Verify any unclassified or newly registered tool strictly rejects unknown arguments by default."""
    with pytest.raises(ValueError) as exc_info:
        normalize_tool_arguments(
            tool_name="future_unclassified_intelligence_tool",
            arguments={"query": "active", "unexpected_option": True},
            known_parameters={"query"},
        )
    err_msg = str(exc_info.value)
    assert "Tool 'future_unclassified_intelligence_tool' strictly rejects unknown arguments" in err_msg


# ----------------------------------------------------------------------
# 4. Pytest Hook: Interruption and Collection Failures
# ----------------------------------------------------------------------

def test_pytest_hook_interruption_handling(tmp_path):
    """Verify pytest interruption (exitstatus=2) records interrupted: True without error."""
    mock_terminal = MagicMock()
    mock_terminal.stats = {
        "passed": [MagicMock(nodeid="tests/test_one.py::test_a", when="call")],
        "failed": [],
        "error": [],
        "skipped": [],
    }
    mock_config = MagicMock()
    mock_config.rootpath = str(tmp_path)

    # Simulate exitstatus=2 (INTERRUPTED)
    pytest_terminal_summary(mock_terminal, exitstatus=2, config=mock_config)

    ledger_file = tmp_path / ".pi_lite" / "telemetry" / "tests_run.jsonl"
    assert ledger_file.exists()
    record = json.loads(ledger_file.read_text(encoding="utf-8").strip().splitlines()[-1])
    assert record["interrupted"] is True
    assert record["exit_code"] == 2
    assert record["failure_category"] == "interrupted"
    assert record["success"] is False
    assert record["passed"] == 1


def test_pytest_hook_collection_failure_handling(tmp_path):
    """Verify pytest collection failure (exitstatus=1 or 2 with collect phase error) records collection_failure."""
    mock_terminal = MagicMock()
    mock_error_report = MagicMock(nodeid="tests/test_syntax_error.py", when="collect", failed=True)
    mock_terminal.stats = {
        "passed": [],
        "failed": [],
        "error": [mock_error_report],
        "skipped": [],
    }
    mock_config = MagicMock()
    mock_config.rootpath = str(tmp_path)

    # Simulate exitstatus=2 with collection error
    pytest_terminal_summary(mock_terminal, exitstatus=2, config=mock_config)

    ledger_file = tmp_path / ".pi_lite" / "telemetry" / "tests_run.jsonl"
    assert ledger_file.exists()
    record = json.loads(ledger_file.read_text(encoding="utf-8").strip().splitlines()[-1])
    assert record["exit_code"] == 2
    assert record["success"] is False
    assert record["errors"] == 1
    assert record["collection_errors"] is True
    assert record["failure_category"] == "collection_failure"


# ----------------------------------------------------------------------
# 5. Socket Failure & Deduplication Invariant
# ----------------------------------------------------------------------

def test_socket_failure_engages_fallback_without_raising(tmp_path):
    """Verify socket failure seamlessly falls back to JSONL ledger without raising exceptions."""
    payload = {
        "event": "tests_run",
        "passed": 5,
        "failed": 0,
        "exit_code": 0,
    }
    with patch("mcp_server.pytest_hook.DEFAULT_SOCKET_PATHS", ["/tmp/non_existent_mock.sock"]):
        success = emit_test_telemetry_sync(payload, tmp_path)
        assert success is True

    ledger_file = tmp_path / ".pi_lite" / "telemetry" / "tests_run.jsonl"
    assert ledger_file.exists()
    lines = ledger_file.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert "event_id" in record
    assert "timestamp" in record
    assert record["passed"] == 5


def test_socket_success_prevents_duplicate_fallback(tmp_path):
    """Verify that when socket dispatch succeeds with durable ACK, local JSONL fallback is NOT written."""
    import struct
    payload = {
        "event": "tests_run",
        "passed": 12,
        "failed": 0,
        "exit_code": 0,
    }

    mock_socket = MagicMock()
    mock_socket.__enter__.return_value = mock_socket
    # Return 4 bytes length prefix followed by valid ACK json
    ack_bytes = json.dumps({"status": "recorded", "success": True}).encode("utf-8")
    mock_socket.recv.side_effect = [struct.pack(">I", len(ack_bytes)), ack_bytes]

    with patch("socket.socket", return_value=mock_socket), \
         patch("os.path.exists", return_value=True):
        success = emit_test_telemetry_sync(payload, tmp_path)
        assert success is True

    # Ledger file must NOT be written when socket receives durable ACK
    ledger_file = tmp_path / ".pi_lite" / "telemetry" / "tests_run.jsonl"
    assert not ledger_file.exists(), "Fallback ledger must not be written when socket succeeds with ACK"


def test_socket_missing_or_error_ack_engages_fallback(tmp_path):
    """Verify that if socket receiver accepts data but returns an error or no ACK, fallback ledger is written."""
    import struct
    payload = {
        "event": "tests_run",
        "passed": 8,
        "failed": 1,
        "exit_code": 1,
    }

    mock_socket = MagicMock()
    mock_socket.__enter__.return_value = mock_socket
    # Receiver returns an error payload
    err_bytes = json.dumps({"status": "error", "message": "disk full"}).encode("utf-8")
    mock_socket.recv.side_effect = [struct.pack(">I", len(err_bytes)), err_bytes]

    with patch("socket.socket", return_value=mock_socket), \
         patch("os.path.exists", return_value=True):
        success = emit_test_telemetry_sync(payload, tmp_path)
        assert success is True

    # Since socket receiver reported error, fallback ledger MUST be written to avoid event loss
    ledger_file = tmp_path / ".pi_lite" / "telemetry" / "tests_run.jsonl"
    assert ledger_file.exists(), "Fallback ledger must be written when socket receiver fails to ACK persistence"
    record = json.loads(ledger_file.read_text(encoding="utf-8").strip().splitlines()[-1])
    assert record["passed"] == 8


def test_socket_event_id_mismatch_engages_fallback(tmp_path):
    """Verify that if socket receiver acknowledges a different event_id, fallback ledger is written."""
    import struct
    payload = {
        "event_id": "expected-uuid-1111",
        "event": "tests_run",
        "passed": 15,
        "failed": 0,
        "exit_code": 0,
    }

    mock_socket = MagicMock()
    mock_socket.__enter__.return_value = mock_socket
    # Receiver returns an ACK for a different event_id
    mismatched_ack = json.dumps({"status": "recorded", "event_id": "different-uuid-9999"}).encode("utf-8")
    mock_socket.recv.side_effect = [struct.pack(">I", len(mismatched_ack)), mismatched_ack]

    with patch("socket.socket", return_value=mock_socket), \
         patch("os.path.exists", return_value=True):
        success = emit_test_telemetry_sync(payload, tmp_path)
        assert success is True

    # Fallback ledger must be written because event_id did not match
    ledger_file = tmp_path / ".pi_lite" / "telemetry" / "tests_run.jsonl"
    assert ledger_file.exists(), "Fallback ledger must be written when acknowledged event_id does not match"
    record = json.loads(ledger_file.read_text(encoding="utf-8").strip().splitlines()[-1])
    assert record["event_id"] == "expected-uuid-1111"
    assert record["passed"] == 15


# ----------------------------------------------------------------------
# 6. Concurrency & Flock Integrity
# ----------------------------------------------------------------------

def _append_worker(args):
    worker_id, workspace_path, count = args
    ws = Path(workspace_path)
    for i in range(count):
        payload = {
            "worker_id": worker_id,
            "iteration": i,
            "data": f"payload_{worker_id}_{i}",
        }
        emit_test_telemetry_sync(payload, ws)
    return True


def test_concurrent_flock_ledger_integrity(tmp_path):
    """Verify concurrent writes using flock produce valid, uncorrupted JSONL records."""
    num_workers = 4
    records_per_worker = 25
    tasks = [(i, str(tmp_path), records_per_worker) for i in range(num_workers)]

    with patch("mcp_server.pytest_hook.DEFAULT_SOCKET_PATHS", []):
        with ProcessPoolExecutor(max_workers=num_workers) as executor:
            results = list(executor.map(_append_worker, tasks))

    assert all(results)

    ledger_file = tmp_path / ".pi_lite" / "telemetry" / "tests_run.jsonl"
    assert ledger_file.exists()

    lines = ledger_file.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == num_workers * records_per_worker

    # Verify every line parses as valid JSON with UUID event_id and timestamp
    for line in lines:
        rec = json.loads(line)
        assert "event_id" in rec
        assert "timestamp" in rec
        assert "worker_id" in rec

