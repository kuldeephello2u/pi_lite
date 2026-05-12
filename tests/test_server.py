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
        mock_call.assert_called_with("inspect_file", {"path": "test.py"})

@pytest.mark.asyncio
async def test_analyze_impact():
    with patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_call:
        mock_call.return_value = {"impact": "high"}
        res = await analyze_impact("test.py.func")
        assert "high" in res
        mock_call.assert_called_with("analyze_impact", {"symbol": "test.py.func"})

@pytest.mark.asyncio
async def test_trace_dependencies():
    with patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_call:
        mock_call.return_value = {"graph": ["test.py.func"], "symbol": "test.py.func"}
        res = await trace_dependencies("test.py.func", 3)
        assert "test.py.func" in res
        mock_call.assert_called_with("query_symbol_graph", {"symbol": "test.py.func", "depth": 3})

@pytest.mark.asyncio
async def test_check_architecture():
    with patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_call:
        mock_call.return_value = {"node_count": 100}
        res = await check_architecture()
        assert "100" in res
        mock_call.assert_called_with("get_operational_stats", {})

@pytest.mark.asyncio
async def test_status():
    with patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_call:
        mock_call.return_value = {"node_count": 100, "edge_count": 50}
        res = await status()
        assert "100" in res
        mock_call.assert_called_with("get_operational_stats", {})
