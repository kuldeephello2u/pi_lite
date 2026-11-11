"""tests.test_telemetry_ergonomics: Rigorous verification of schema elasticity, argument aliasing, and automated runner hooks.

Verifies:
1. record_outcome elasticity: outcome, status, category, details aliases and arbitrary kwargs absorption.
2. edit_completed elasticity: file_path, files, file_paths aliases and arbitrary kwargs absorption.
3. task_started elasticity: title, name, task, description aliases and arbitrary kwargs absorption.
4. tests_run elasticity: test_results dict unpacking and details absorption.
5. additionalProperties: True set across all tools in mcp.list_tools().
6. Automated CLI runner (pi_lite.runner) with pytest hook integration.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import subprocess
import sys
import pytest

from mcp_server.server import (
    edit_completed as tool_edit_completed,
    mcp,
    record_outcome as tool_record_outcome,
    task_started as tool_task_started,
    tests_run as tool_tests_run,
)


@pytest.mark.asyncio
async def test_record_outcome_aliases_and_unrecognized_kwargs():
    """Verify record_outcome accepts outcome, status, category, details, and arbitrary kwargs without failing."""
    # 1. Calling with outcome="SUCCESS", category="bugfix", details="fixed schema"
    raw_res1 = await mcp.call_tool("record_outcome", {
        "outcome": "SUCCESS",
        "category": "bugfix",
        "details": "fixed schema",
        "arbitrary_custom_field": "custom_value_123",
    })
    res1 = json.loads(raw_res1.content[0].text)
    assert res1["summary"] == "Recorded agent event: bugfix (Success: True)"
    data1 = res1["data"].get("data", res1["data"])
    assert data1["event"] == "bugfix"
    assert data1["success"] is True
    assert data1["arbitrary_custom_field"] == "custom_value_123"
    assert data1["details"] == "fixed schema"

    # 2. Calling with status="FAILURE", category="database_migration"
    raw_res2 = await mcp.call_tool("record_outcome", {
        "status": "FAILURE",
        "category": "database_migration",
        "error_trace": "table not found",
    })
    res2 = json.loads(raw_res2.content[0].text)
    assert res2["summary"] == "Recorded agent event: database_migration (Success: False)"
    data2 = res2["data"].get("data", res2["data"])
    assert data2["event"] == "database_migration"
    assert data2["success"] is False
    assert data2["error_trace"] == "table not found"

    # 3. Calling with bare outcome="PASSED"
    raw_res3 = await mcp.call_tool("record_outcome", {"outcome": "PASSED"})
    res3 = json.loads(raw_res3.content[0].text)
    assert res3["summary"] == "Recorded agent event: task_completed (Success: True)"
    data3 = res3["data"].get("data", res3["data"])
    assert data3["success"] is True


@pytest.mark.asyncio
async def test_edit_completed_aliases_and_unrecognized_kwargs():
    """Verify edit_completed accepts file_path, files, and arbitrary kwargs."""
    # 1. Single file_path
    raw_res1 = await mcp.call_tool("edit_completed", {
        "file_path": "mcp_server/server.py",
        "intent": "refactor ergonomics",
        "editor": "antigravity",
    })
    res1 = json.loads(raw_res1.content[0].text)
    data1 = res1["data"].get("data", res1["data"])
    assert data1["event"] == "edit_completed"
    assert data1["files_changed"] == 1
    assert data1["file_path"] == "mcp_server/server.py"
    assert data1["editor"] == "antigravity"

    # 2. Multiple files list
    raw_res2 = await mcp.call_tool("edit_completed", {
        "files": ["file1.py", "file2.py", "file3.py"],
        "unrecognized_flag": True,
    })
    res2 = json.loads(raw_res2.content[0].text)
    data2 = res2["data"].get("data", res2["data"])
    assert data2["files_changed"] == 3
    assert data2["files"] == ["file1.py", "file2.py", "file3.py"]
    assert data2["unrecognized_flag"] is True


@pytest.mark.asyncio
async def test_task_started_aliases():
    """Verify task_started accepts title, name, task, and arbitrary kwargs."""
    raw_res = await mcp.call_tool("task_started", {
        "title": "Implement Ergonomics Upgrade",
        "mode": "DEV",
        "category": "feature",
        "custom_metadata": {"priority": "P0"},
    })
    res = json.loads(raw_res.content[0].text)
    data = res["data"].get("data", res["data"])
    assert data["event"] == "task_started"
    assert data["intent"] == "Implement Ergonomics Upgrade"
    assert data["mode"] == "DEV"
    assert data["category"] == "feature"
    assert data["custom_metadata"] == {"priority": "P0"}


@pytest.mark.asyncio
async def test_tests_run_aliases_and_unpacking():
    """Verify tests_run unpacks test_results dict and captures details."""
    raw_res = await mcp.call_tool("tests_run", {
        "test_results": {
            "passed": 42,
            "failed": 0,
            "duration_ms": 150.5,
            "exit_code": 0,
            "suites": ["tests/test_one.py", "tests/test_two.py"],
        },
        "details": "Full test pass with pytest",
        "extra_info": "ci_build_88",
    })
    res = json.loads(raw_res.content[0].text)
    data = res["data"].get("data", res["data"])
    assert data["event"] == "tests_run"
    assert data["passed"] == 42
    assert data["failed"] == 0
    assert data["duration_ms"] == 150.5
    assert data["exit_code"] == 0
    assert data["details"] == "Full test pass with pytest"
    assert data["extra_info"] == "ci_build_88"


@pytest.mark.asyncio
async def test_schema_properties_telemetry_vs_non_telemetry(tmp_path):
    """Verify repository MCP advertised/exported schemas: telemetry allows extra properties, non-telemetry forbids them."""
    from mcp_server.telemetry_normalizer import (
        TELEMETRY_TOOLS,
        export_advertised_tool_schemas,
    )

    schema_dir = tmp_path / "exported_schemas"
    exported_first = await export_advertised_tool_schemas(mcp, schema_dir)
    schema_files = sorted(schema_dir.glob("*.json"))
    assert len(schema_files) >= 20

    # Verify list_tools() and to_mcp_tool().inputSchema match runtime normalization policy
    listed_tools = await mcp.list_tools()
    listed_by_name = {t.name: t for t in listed_tools}
    assert TELEMETRY_TOOLS.issubset(set(listed_by_name.keys()))

    for s_file in schema_files:
        tool_name = s_file.stem
        data = json.loads(s_file.read_text(encoding="utf-8"))
        params = data.get("parameters", {})
        mcp_tool_schema = listed_by_name[tool_name].to_mcp_tool().inputSchema
        assert params == mcp_tool_schema
        if tool_name in TELEMETRY_TOOLS:
            assert params.get("additionalProperties") is True, f"Telemetry tool '{tool_name}' must have additionalProperties: True"
            assert "extra_telemetry" in params.get("properties", {}), f"Telemetry tool '{tool_name}' must declare extra_telemetry"
        else:
            assert params.get("additionalProperties") is False, f"Non-telemetry tool '{tool_name}' must have additionalProperties: False"

    # Restart / re-instantiation determinism check: second export is byte-for-byte identical
    schema_dir_2 = tmp_path / "exported_schemas_restart"
    exported_second = await export_advertised_tool_schemas(mcp, schema_dir_2)
    assert exported_first == exported_second


@pytest.mark.asyncio
async def test_batch_telemetry_tools_preserve_extra_kwargs(tmp_path):
    """Verify preflight_batch and postflight_batch advertise and preserve extra telemetry kwargs."""
    from unittest.mock import AsyncMock, patch

    with (
        patch("mcp_server.server._record_helper", new_callable=AsyncMock) as mock_rec,
        patch("mcp_server.server.cbm.reindex_incremental", new_callable=AsyncMock) as mock_reindex,
    ):
        mock_rec.return_value = "{}"
        mock_reindex.return_value = {}
        await mcp.call_tool("postflight_batch", {
            "files_changed": 2,
            "tests_passed": True,
            "workspace": str(tmp_path),
            "intent": "verify batch extra",
            "custom_tag": "batch_v2",
        })
        assert mock_rec.call_count == 4
        for call in mock_rec.call_args_list:
            assert call.kwargs.get("extra_telemetry") == {"custom_tag": "batch_v2"}

        mock_rec.reset_mock()
        await mcp.call_tool("preflight_batch", {
            "objective": "check preflight extra",
            "targets": [],
            "workspace": str(tmp_path),
            "custom_preflight_meta": 42,
        })
        mock_rec.assert_called_once()
        assert mock_rec.call_args.kwargs.get("extra_telemetry") == {"custom_preflight_meta": 42}
        mock_reindex.assert_awaited_once()


def test_pi_lite_runner_cli_integration(tmp_path):
    """Verify python3 -m pi_lite.runner executes pytest and writes telemetry to ledger."""
    repo_root = Path(__file__).resolve().parents[1]
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pi_lite.runner",
            "pytest",
            "tests/test_agent_isolation.py",
            "-q",
        ],
        cwd=str(repo_root),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert proc.returncode == 0, f"Runner failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    assert "11 passed" in proc.stdout

    # Verify ledger record
    log_file = repo_root / ".pi_lite" / "telemetry" / "tests_run.jsonl"
    assert log_file.exists(), f"Expected ledger file {log_file} to exist"

    lines = log_file.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) > 0
    last_record = json.loads(lines[-1])
    assert last_record["event"] == "tests_run"
    assert last_record["passed"] == 11
    assert last_record["failed"] == 0
    assert last_record["exit_code"] == 0
    assert "tests/test_agent_isolation.py" in last_record["suites"]
    assert last_record["provenance"] == "pytest_hook_automated"
