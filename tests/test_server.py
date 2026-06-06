import pytest
import asyncio
from unittest.mock import AsyncMock, patch

from mcp_server.server import inspect_file, analyze_impact, trace_dependencies, check_architecture, status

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
