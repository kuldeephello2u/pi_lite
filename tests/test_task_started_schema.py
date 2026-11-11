"""
Tests for task_started schema compatibility and validation (Issue 1).

Validates:
- Explicit optional parameters: mode and category
- Validation for supported modes: DEV, LISTING, REVIEW
- Normalization (case-insensitive, whitespace-trimmed)
- Rejection of invalid modes
- Full backward compatibility with existing legacy callers
- Telemetry event payload propagation
"""

import json
import pytest
from unittest.mock import AsyncMock, patch

from mcp_server.server import task_started, SUPPORTED_MODES


@pytest.mark.asyncio
async def test_task_started_legacy_caller():
    with patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_rpc:
        mock_rpc.return_value = {"status": "recorded", "event": "task_started"}
        
        # Legacy call with objective only
        raw_res = await task_started(objective="Run audit")
        res = json.loads(raw_res)
        assert res["insight"]["risk"] == "low"
        
        # Verify RPC call payload
        mock_rpc.assert_called_once()
        call_params = mock_rpc.call_args[0][1]
        assert call_params["event"] == "task_started"
        assert call_params["intent"] == "Run audit"
        assert call_params["agent"] == "antigravity"
        assert "mode" not in call_params
        assert "category" not in call_params


@pytest.mark.asyncio
async def test_task_started_with_mode_and_category():
    with patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_rpc:
        mock_rpc.return_value = {"status": "recorded", "event": "task_started"}
        
        raw_res = await task_started(
            intent="Fix issue 1",
            agent="antigravity",
            task_id="task-101",
            workspace="/home/user/repo",
            mode="DEV",
            category="dev",
        )
        res = json.loads(raw_res)
        assert "Recorded agent event: task_started" in res["summary"]
        
        call_params = mock_rpc.call_args[0][1]
        assert call_params["intent"] == "Fix issue 1"
        assert call_params["task_id"] == "task-101"
        assert call_params["workspace"] == "/home/user/repo"
        assert call_params["mode"] == "DEV"
        assert call_params["category"] == "dev"


@pytest.mark.asyncio
async def test_task_started_all_supported_modes():
    for valid_mode in ["DEV", "LISTING", "REVIEW"]:
        with patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_rpc:
            mock_rpc.return_value = {"status": "recorded"}
            await task_started(intent="Test mode", mode=valid_mode)
            call_params = mock_rpc.call_args[0][1]
            assert call_params["mode"] == valid_mode


@pytest.mark.asyncio
async def test_task_started_mode_normalization():
    # Lowercase with whitespace should be normalized to uppercase
    with patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_rpc:
        mock_rpc.return_value = {"status": "recorded"}
        await task_started(intent="Test normalization", mode="  dev  ")
        call_params = mock_rpc.call_args[0][1]
        assert call_params["mode"] == "DEV"


@pytest.mark.asyncio
async def test_task_started_invalid_mode_rejected():
    with pytest.raises(ValueError) as excinfo:
        await task_started(intent="Test invalid", mode="INVALID_MODE")
    assert "Invalid mode 'INVALID_MODE'" in str(excinfo.value)
    assert "DEV" in str(excinfo.value)
    assert "LISTING" in str(excinfo.value)
    assert "REVIEW" in str(excinfo.value)


@pytest.mark.asyncio
async def test_task_started_schema_file_invariants(tmp_path):
    """Verify advertised & exported task_started schema from repository MCP server without live host state."""
    from mcp_server.server import mcp
    from mcp_server.telemetry_normalizer import export_advertised_tool_schemas

    exported = await export_advertised_tool_schemas(mcp, tmp_path / "schemas")
    schema_path = tmp_path / "schemas" / "task_started.json"
    assert schema_path.exists()
    data = json.loads(schema_path.read_text(encoding="utf-8"))
    assert data == exported["task_started"]

    params = data["parameters"]
    # Schema elasticity enables additionalProperties matching runtime TelemetryNormalizationMiddleware
    assert params["additionalProperties"] is True
    assert "mode" in params["properties"]
    assert "category" in params["properties"]
    assert "intent" in params["properties"]
    assert "agent" in params["properties"]
    assert "extra_telemetry" in params["properties"]
