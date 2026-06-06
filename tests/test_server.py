import pytest
import asyncio
from unittest.mock import AsyncMock, patch, MagicMock

from mcp_server.server import inspect_file, analyze_impact, trace_dependencies, check_architecture, status, run_verification, tests_run

@pytest.mark.asyncio
async def test_inspect_file():
    with patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_call:
        mock_call.return_value = {"file": "test.py", "symbols": ["test.py.func"], "outgoing_calls": []}
        res = await inspect_file("test.py")
        assert "test.py.func" in res
        mock_call.assert_called_with("inspect_file", {"path": "test.py", "agent": "antigravity"})

@pytest.mark.asyncio
async def test_analyze_impact():
    with patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_call:
        mock_call.return_value = {"impact": "high"}
        res = await analyze_impact("test.py.func")
        assert "high" in res
        mock_call.assert_called_with("analyze_impact", {"symbol": "test.py.func", "agent": "antigravity"})

@pytest.mark.asyncio
async def test_trace_dependencies():
    with patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_call:
        mock_call.return_value = {"graph": ["test.py.func"], "symbol": "test.py.func"}
        res = await trace_dependencies("test.py.func", 3)
        assert "test.py.func" in res
        mock_call.assert_called_with("query_symbol_graph", {"symbol": "test.py.func", "depth": 3, "agent": "antigravity"})

@pytest.mark.asyncio
async def test_check_architecture():
    with patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_call:
        mock_call.side_effect = [
            {"node_count": 100, "edge_count": 50},
            {"services": [], "http_routes": [], "proto_rpcs": [], "topics": [], "deployments": []}
        ]
        res = await check_architecture()
        assert "100" in res
        assert mock_call.call_count == 2

@pytest.mark.asyncio
async def test_status():
    with patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_call:
        mock_call.return_value = {"node_count": 100, "edge_count": 50}
        res = await status()
        assert "100" in res
        mock_call.assert_called_with("get_operational_stats", {"agent": "antigravity"})


@pytest.mark.asyncio
async def test_analyze_impact_file_not_found():
    with patch("mcp_server.server.os.path.exists", return_value=False):
        res = await analyze_impact("missing_file.py")
        assert "Error: File path not found" in res


@pytest.mark.asyncio
async def test_analyze_impact_file_no_symbols():
    with patch("mcp_server.server.os.path.exists", return_value=True), \
         patch("mcp_server.server.os.path.isfile", return_value=True), \
         patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_call:
        mock_call.return_value = {"file": "empty.py", "symbols": []}
        res = await analyze_impact("empty.py")
        assert "Warning: No symbols found" in res


@pytest.mark.asyncio
async def test_analyze_impact_file_with_symbols():
    with patch("mcp_server.server.os.path.exists", return_value=True), \
         patch("mcp_server.server.os.path.isfile", return_value=True), \
         patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_call:
        
        mock_call.side_effect = [
            {"file": "dummy.py", "symbols": ["dummy.my_func"]},
            {"symbol_id": "dummy.my_func", "risk_score": 0.15, "impacted_nodes": [{"symbol": "other_func", "distance": 1}]},
            {"symbol_id": "my_func", "risk_score": 0.15, "impacted_nodes": [{"symbol": "other_func", "distance": 1}]}
        ]
        
        res = await analyze_impact("dummy.py")
        assert "file" in res
        assert "my_func" in res


@pytest.mark.asyncio
async def test_trace_dependencies_file_with_symbols():
    with patch("mcp_server.server.os.path.exists", return_value=True), \
         patch("mcp_server.server.os.path.isfile", return_value=True), \
         patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_call:
        
        mock_call.side_effect = [
            {"file": "dummy.py", "symbols": ["dummy.my_func"]},
            {"graph": ["dep_q"], "symbol": "dummy.my_func"},
            {"graph": ["dep_s"], "symbol": "my_func"}
        ]
        
        res = await trace_dependencies("dummy.py", 3)
        assert "file" in res
        assert "dep_q" in res
        assert "dep_s" in res


import json
import subprocess

@pytest.mark.asyncio
async def test_run_verification_missing_args():
    res_str = await run_verification(profile=None, commands=None)
    res = json.loads(res_str)
    assert "error" in res["data"]
    assert "Either 'profile' or 'commands' must be supplied." in res["data"]["error"]
    assert res["data"]["overall_status"] == "error"

@pytest.mark.asyncio
async def test_run_verification_unknown_profile():
    res_str = await run_verification(profile="invalid_profile_xyz")
    res = json.loads(res_str)
    assert "error" in res["data"]
    assert "Unknown profile" in res["data"]["error"]
    assert res["data"]["overall_status"] == "error"

@pytest.mark.asyncio
async def test_run_verification_unsafe_command_denied():
    with patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_call:
        mock_call.return_value = {"status": "ok"}
        res_str = await run_verification(commands=["git push"])
        res = json.loads(res_str)
        assert res["data"]["commands_failed"] == 1
        assert res["data"]["overall_status"] == "denied"
        assert res["data"]["results"][0]["status"] == "denied"
        assert "Command denied" in res["data"]["results"][0]["stderr_tail"]

@pytest.mark.asyncio
async def test_run_verification_success():
    with patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_call, \
         patch("mcp_server.server.subprocess.run") as mock_run:
        mock_call.return_value = {"status": "ok"}
        
        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_proc.stdout = "Everything clean"
        mock_proc.stderr = ""
        mock_run.return_value = mock_proc
        
        res_str = await run_verification(commands=["echo hello"])
        res = json.loads(res_str)
        assert res["data"]["commands_passed"] == 1
        assert res["data"]["commands_failed"] == 0
        assert res["data"]["overall_status"] == "passed"
        assert res["data"]["results"][0]["status"] == "passed"
        assert res["data"]["results"][0]["stdout_tail"] == "Everything clean"
        assert res["data"]["telemetry_recorded"] is True

@pytest.mark.asyncio
async def test_run_verification_failed_stops_by_default():
    with patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_call, \
         patch("mcp_server.server.subprocess.run") as mock_run:
        mock_call.return_value = {"status": "ok"}
        
        mock_proc_fail = MagicMock()
        mock_proc_fail.returncode = 1
        mock_proc_fail.stdout = ""
        mock_proc_fail.stderr = "Command failed"
        
        mock_run.return_value = mock_proc_fail
        
        res_str = await run_verification(commands=["cmd1", "cmd2"])
        res = json.loads(res_str)
        assert len(res["data"]["results"]) == 1
        assert res["data"]["commands_failed"] == 1
        assert res["data"]["commands_passed"] == 0
        assert res["data"]["overall_status"] == "failed"
        assert mock_run.call_count == 1

@pytest.mark.asyncio
async def test_run_verification_failed_continues_on_flag():
    with patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_call, \
         patch("mcp_server.server.subprocess.run") as mock_run:
        mock_call.return_value = {"status": "ok"}
        
        mock_proc_fail = MagicMock()
        mock_proc_fail.returncode = 1
        mock_proc_fail.stdout = ""
        mock_proc_fail.stderr = "Command failed"
        
        mock_run.return_value = mock_proc_fail
        
        res_str = await run_verification(commands=["cmd1", "cmd2"], continue_on_failure=True)
        res = json.loads(res_str)
        assert len(res["data"]["results"]) == 2
        assert res["data"]["commands_failed"] == 2
        assert res["data"]["commands_passed"] == 0
        assert mock_run.call_count == 2

@pytest.mark.asyncio
async def test_run_verification_timeout():
    with patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_call, \
         patch("mcp_server.server.subprocess.run") as mock_run:
        mock_call.return_value = {"status": "ok"}
        
        mock_run.side_effect = subprocess.TimeoutExpired(cmd="sleep 10", timeout=5, output=b"partial output", stderr=b"timeout error")
        
        res_str = await run_verification(commands=["sleep 10"], timeout_seconds=5)
        res = json.loads(res_str)
        assert res["data"]["commands_failed"] == 1
        assert res["data"]["overall_status"] == "timeout"
        assert res["data"]["results"][0]["status"] == "timeout"
        assert "partial output" in res["data"]["results"][0]["stdout_tail"]
        assert "timeout error" in res["data"]["results"][0]["stderr_tail"]

@pytest.mark.asyncio
async def test_run_verification_tests_run_unchanged():
    with patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_call:
        mock_call.return_value = {"status": "ok"}
        res_str = await tests_run(success=True)
        res = json.loads(res_str)
        assert "summary" in res
        assert "tests_run" in res["summary"]
        mock_call.assert_called_with("record_outcome", {"event": "tests_run", "tool": None, "success": True, "agent": "antigravity"})
