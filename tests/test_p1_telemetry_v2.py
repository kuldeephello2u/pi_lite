"""
Tests for P1 — Structured tests_run Telemetry v2 in Pi Lite.

Validates:
- Legacy backward compatibility
- Structured v2 events
- Optional field handling
- Non-negative metric validations
- Coverage percentage bounds
- Exit code handling
- Test failure vs telemetry recording separation
- Telemetry persistence failure handling
- Event serialization/deserialization & historical event compatibility
- FastMCP tool interface contract
"""

import json
import os
import tempfile
import pytest
from unittest.mock import AsyncMock, patch, mock_open

from mcp_server.server import tests_run, mcp
from mcp_server.cbm_client import CBMClient
from mcp_server.telemetry_events import TestsRunEvent


# ==============================================================================
# 1. Event Model & Validation Unit Tests
# ==============================================================================

def test_tests_run_event_defaults():
    event = TestsRunEvent()
    event.validate()
    assert event.event == "tests_run"
    assert event.schema_version == "2"
    assert event.provenance == "agent_reported"
    assert event.test_success is True


def test_tests_run_event_valid_structured():
    event = TestsRunEvent(
        task_id="phase-5-0",
        framework="pytest",
        command="pytest tests/ -q",
        passed=337,
        failed=0,
        errors=0,
        skipped=0,
        duration_ms=99010.5,
        exit_code=0,
        suites=["tests/test_sample.py"],
        coverage_pct=95.5,
        schema_version="2",
    )
    event.validate()
    d = event.to_dict()
    assert d["passed"] == 337
    assert d["coverage_pct"] == 95.5
    assert d["exit_code"] == 0
    assert d["test_success"] is True


@pytest.mark.parametrize("field_name,invalid_val", [
    ("passed", -1),
    ("passed", -10),
    ("failed", -1),
    ("errors", -1),
    ("skipped", -1),
    ("duration_ms", -0.01),
    ("coverage_pct", -0.1),
    ("coverage_pct", 100.1),
    ("coverage_pct", 150.0),
    ("exit_code", "not-an-int"),
    ("suites", "not-a-list"),
    ("suites", [123]),
    ("schema_version", "3"),
    ("schema_version", "invalid"),
])
def test_tests_run_event_validation_invariants(field_name, invalid_val):
    kwargs = {field_name: invalid_val}
    event = TestsRunEvent(**kwargs)
    with pytest.raises(ValueError) as exc:
        event.validate()
    assert field_name in str(exc.value) or "schema_version" in str(exc.value)


def test_test_success_determination_failures():
    # If failed > 0, test_success must be False
    e1 = TestsRunEvent(failed=2, passed=10, exit_code=0)
    assert e1.determine_test_success() is False

    # If errors > 0, test_success must be False
    e2 = TestsRunEvent(errors=1, passed=10, exit_code=0)
    assert e2.determine_test_success() is False

    # If non-zero exit code, test_success must be False
    e3 = TestsRunEvent(exit_code=1, passed=10)
    assert e3.determine_test_success() is False

    # If reported_success is False, test_success must be False
    e4 = TestsRunEvent(passed=10, exit_code=0)
    assert e4.determine_test_success(reported_success=False) is False

    # Clean run with exit_code 0
    e5 = TestsRunEvent(passed=10, failed=0, errors=0, exit_code=0)
    assert e5.determine_test_success(reported_success=True) is True


def test_serialization_and_historical_compatibility():
    # Historical v1 record (no schema_version, no structured metrics)
    v1_raw = {
        "event": "tests_run",
        "tool": None,
        "success": True,
        "agent": "antigravity",
        "task_id": "legacy-task",
        "workspace": "/app",
        "intent": "Run unit tests"
    }
    v1_event = TestsRunEvent.from_dict(v1_raw)
    assert v1_event.schema_version == "1"
    assert v1_event.test_success is True
    assert v1_event.passed is None
    assert v1_event.failed is None
    v1_dict = v1_event.to_dict()
    assert "passed" not in v1_dict
    assert v1_dict["schema_version"] == "1"

    # v2 record round-trip
    v2_raw = {
        "event": "tests_run",
        "schema_version": "2",
        "framework": "pytest",
        "command": "pytest",
        "passed": 42,
        "failed": 0,
        "errors": 0,
        "skipped": 2,
        "duration_ms": 1234.5,
        "exit_code": 0,
        "suites": ["test_a.py", "test_b.py"],
        "coverage_pct": 88.0,
        "test_success": True,
        "provenance": "agent_reported",
        "agent": "antigravity",
        "task_id": "phase-5",
    }
    v2_event = TestsRunEvent.from_dict(v2_raw)
    assert v2_event.passed == 42
    assert v2_event.skipped == 2
    assert v2_event.coverage_pct == 88.0
    assert v2_event.to_dict(exclude_none=True) == v2_raw


# ==============================================================================
# 2. Server & MCP Contract Tests
# ==============================================================================

@pytest.mark.asyncio
async def test_tests_run_legacy_call_backward_compatible():
    """Verifies that calling tests_run with legacy arguments produces the exact expected RPC call."""
    with patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_rpc:
        mock_rpc.return_value = {"status": "recorded"}
        res_str = await tests_run(success=True, agent="antigravity", task_id="t1", intent="legacy")
        res = json.loads(res_str)
        assert res["summary"].startswith("Recorded agent event: tests_run")
        # Legacy call must NOT inject v2 fields
        mock_rpc.assert_called_with("record_outcome", {
            "event": "tests_run",
            "tool": None,
            "success": True,
            "agent": "antigravity",
            "task_id": "t1",
            "intent": "legacy"
        })


@pytest.mark.asyncio
async def test_tests_run_v2_structured_success():
    """Verifies that calling tests_run with v2 structured arguments forwards them to record_outcome."""
    with patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_rpc:
        mock_rpc.return_value = {"status": "recorded"}
        res_str = await tests_run(
            framework="pytest",
            command="pytest tests/ -q",
            passed=100,
            failed=0,
            errors=0,
            skipped=2,
            duration_ms=4500.0,
            exit_code=0,
            suites=["tests/test_one.py"],
            coverage_pct=92.5,
            task_id="task-p1",
            agent="antigravity",
            workspace="/tmp/ws"
        )
        res = json.loads(res_str)
        assert "tests_run" in res["summary"]
        mock_rpc.assert_called_with("record_outcome", {
            "event": "tests_run",
            "tool": None,
            "success": True,
            "agent": "antigravity",
            "task_id": "task-p1",
            "workspace": "/tmp/ws",
            "schema_version": "2",
            "test_success": True,
            "provenance": "agent_reported",
            "framework": "pytest",
            "command": "pytest tests/ -q",
            "passed": 100,
            "failed": 0,
            "errors": 0,
            "skipped": 2,
            "duration_ms": 4500.0,
            "exit_code": 0,
            "suites": ["tests/test_one.py"],
            "coverage_pct": 92.5,
        })


@pytest.mark.asyncio
async def test_tests_run_v2_failing_tests_outcome_separation():
    """
    CRITICAL INVARIANT:
    Verifies that when tests fail (failed > 0 or exit_code != 0), test_success is False,
    even though the telemetry recording itself succeeds.
    """
    with patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_rpc:
        mock_rpc.return_value = {"status": "recorded"}
        res_str = await tests_run(
            framework="pytest",
            passed=90,
            failed=5,
            exit_code=1,
            task_id="task-fail",
            success=True # Agent passed success=True, but metrics show test failure
        )
        res = json.loads(res_str)
        assert "tests_run" in res["summary"]
        # In RPC params: success and test_success must be False because tests failed
        mock_rpc.assert_called_with("record_outcome", {
            "event": "tests_run",
            "tool": None,
            "success": False,
            "agent": "antigravity",
            "task_id": "task-fail",
            "schema_version": "2",
            "test_success": False,
            "provenance": "agent_reported",
            "framework": "pytest",
            "passed": 90,
            "failed": 5,
            "exit_code": 1,
        })


@pytest.mark.asyncio
async def test_tests_run_v2_validation_error_envelope():
    """Verifies that invalid metric values return a validation error envelope without calling RPC."""
    with patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_rpc:
        res_str = await tests_run(passed=-10)
        res = json.loads(res_str)
        assert res["data"]["status"] == "validation_error"
        assert "non-negative" in res["data"]["error"]
        assert res["insight"]["risk"] == "high"
        mock_rpc.assert_not_called()


@pytest.mark.asyncio
async def test_cbm_client_telemetry_persistence_failure():
    """Verifies that CBMClient explicitly reports failure if telemetry file writing fails."""
    client = CBMClient()
    with patch("builtins.open", side_effect=OSError("Disk write error")):
        res = await client.execute("record_outcome", {"event": "tests_run", "success": True})
        assert res["status"] == "failed"
        assert "Failed to write telemetry" in res["error"]
        assert res["success"] is False


@pytest.mark.asyncio
async def test_cbm_client_receiver_side_idempotent_deduplication(tmp_path):
    """Verifies that replaying the exact same event_id + payload returns existing receipt without appending."""
    db_file = tmp_path / "telemetry_events.db"
    log_dir = tmp_path / "logs"
    client = CBMClient(telemetry_db_path=db_file, log_dir=log_dir)
    payload = {
        "event_id": "dedup-uuid-100",
        "event": "tests_run",
        "passed": 42,
        "failed": 0,
        "success": True,
    }

    # First emission
    res1 = await client.execute("record_outcome", payload)
    assert res1["status"] == "recorded"
    assert res1["event_id"] == "dedup-uuid-100"
    assert "idempotent_replay" not in res1

    # Second emission (idempotent replay)
    res2 = await client.execute("record_outcome", payload)
    assert res2["status"] == "recorded"
    assert res2["event_id"] == "dedup-uuid-100"
    assert res2["idempotent_replay"] is True

    # Verify telemetry.log contains only 1 entry
    log_file = log_dir / "telemetry.log"
    assert log_file.exists()
    lines = [json.loads(line) for line in log_file.read_text().strip().split("\n") if line]
    assert len(lines) == 1
    assert lines[0]["event_id"] == "dedup-uuid-100"


@pytest.mark.asyncio
async def test_cbm_client_receiver_side_integrity_conflict_rejection(tmp_path):
    """Verifies that sending the same event_id with a conflicting payload is rejected as an integrity violation."""
    db_file = tmp_path / "telemetry_events.db"
    log_dir = tmp_path / "logs"
    client = CBMClient(telemetry_db_path=db_file, log_dir=log_dir)
    payload1 = {
        "event_id": "conflict-uuid-200",
        "event": "tests_run",
        "passed": 10,
        "failed": 0,
    }
    payload2 = {
        "event_id": "conflict-uuid-200",
        "event": "tests_run",
        "passed": 999,  # Conflicting data
        "failed": 5,
    }

    # Initial registration
    res1 = await client.execute("record_outcome", payload1)
    assert res1["status"] == "recorded"

    # Conflicting submission
    res2 = await client.execute("record_outcome", payload2)
    assert res2["status"] == "rejected"
    assert res2["success"] is False
    assert "Integrity conflict" in res2["error"]
    assert "conflict-uuid-200" in res2["error"]


@pytest.mark.asyncio
async def test_cbm_client_receiver_side_restart_recovery(tmp_path):
    """Verifies durable SQLite deduplication survives receiver process restarts."""
    db_file = tmp_path / "telemetry_events.db"
    log_dir = tmp_path / "logs"

    # Process 1: instantiate CBMClient, record event
    client1 = CBMClient(telemetry_db_path=db_file, log_dir=log_dir)
    payload = {
        "event_id": "restart-uuid-300",
        "event": "tests_run",
        "passed": 15,
        "failed": 0,
        "success": True,
    }
    res1 = await client1.execute("record_outcome", payload)
    assert res1["status"] == "recorded"
    assert res1["event_id"] == "restart-uuid-300"
    assert "idempotent_replay" not in res1

    # Simulate process termination: destroy client1
    del client1

    # Process 2: instantiate a brand new CBMClient pointing to same durable storage
    client2 = CBMClient(telemetry_db_path=db_file, log_dir=log_dir)

    # Sender retries identical event after receiver restart
    res2 = await client2.execute("record_outcome", payload)
    assert res2["status"] == "recorded"
    assert res2["event_id"] == "restart-uuid-300"
    assert res2["idempotent_replay"] is True

    # Verify telemetry.log still has only 1 entry (no duplicate appended on restart replay)
    log_file = log_dir / "telemetry.log"
    lines = [json.loads(line) for line in log_file.read_text().strip().split("\n") if line]
    assert len(lines) == 1
    assert lines[0]["event_id"] == "restart-uuid-300"

    # Sender attempts to reuse event_id with conflicting payload after restart
    conflicting_payload = {
        "event_id": "restart-uuid-300",
        "event": "tests_run",
        "passed": 999,
        "failed": 10,
    }
    res3 = await client2.execute("record_outcome", conflicting_payload)
    assert res3["status"] == "rejected"
    assert res3["success"] is False
    assert "Integrity conflict" in res3["error"]
