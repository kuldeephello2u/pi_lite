import pytest
import os
import tempfile
import json
from unittest.mock import AsyncMock, MagicMock, patch
from mcp_server.server import perform_mcp_validation, validate_mcp_registry

class MockTool:
    def __init__(self, name):
        self.name = name

@pytest.mark.asyncio
async def test_mcp_registry_matching():
    # 1. Setup mock mcp instance with 2 tools
    mock_mcp = MagicMock()
    mock_mcp.list_tools = AsyncMock(return_value=[
        MockTool("inspect_file"),
        MockTool("analyze_impact")
    ])

    # 2. Setup temp directory with matching schemas
    with tempfile.TemporaryDirectory() as temp_dir:
        for tool_name in ["inspect_file", "analyze_impact"]:
            with open(os.path.join(temp_dir, f"{tool_name}.json"), "w") as f:
                json.dump({"name": tool_name}, f)

        # 3. Perform validation
        res = await perform_mcp_validation(mock_mcp, custom_schema_dir=temp_dir)

        # 4. Assert perfectly matching registry
        assert res["status"] == "valid"
        assert res["declared_but_missing_handlers"] == []
        assert res["registered_but_missing_schema"] == []
        assert res["total_declared"] == 2
        assert res["total_registered"] == 2


@pytest.mark.asyncio
async def test_mcp_registry_schema_declares_missing_handler():
    # 1. Setup mock mcp instance with 1 registered tool
    mock_mcp = MagicMock()
    mock_mcp.list_tools = AsyncMock(return_value=[
        MockTool("inspect_file")
    ])

    # 2. Setup temp directory with 2 schemas (one missing handler)
    with tempfile.TemporaryDirectory() as temp_dir:
        for tool_name in ["inspect_file", "analyze_impact"]:
            with open(os.path.join(temp_dir, f"{tool_name}.json"), "w") as f:
                json.dump({"name": tool_name}, f)

        # 3. Perform validation
        res = await perform_mcp_validation(mock_mcp, custom_schema_dir=temp_dir)

        # 4. Assert missing handler finding
        assert res["status"] == "mismatch"
        assert res["declared_but_missing_handlers"] == ["analyze_impact"]
        assert res["registered_but_missing_schema"] == []
        assert res["total_declared"] == 2
        assert res["total_registered"] == 1


@pytest.mark.asyncio
async def test_mcp_registry_handler_missing_schema():
    # 1. Setup mock mcp instance with 2 tools
    mock_mcp = MagicMock()
    mock_mcp.list_tools = AsyncMock(return_value=[
        MockTool("inspect_file"),
        MockTool("analyze_impact")
    ])

    # 2. Setup temp directory with only 1 schema
    with tempfile.TemporaryDirectory() as temp_dir:
        with open(os.path.join(temp_dir, "inspect_file.json"), "w") as f:
            json.dump({"name": "inspect_file"}, f)

        # 3. Perform validation
        res = await perform_mcp_validation(mock_mcp, custom_schema_dir=temp_dir)

        # 4. Assert missing schema finding
        assert res["status"] == "mismatch"
        assert res["declared_but_missing_handlers"] == []
        assert res["registered_but_missing_schema"] == ["analyze_impact"]
        assert res["total_declared"] == 1
        assert res["total_registered"] == 2


@pytest.mark.asyncio
async def test_validate_mcp_registry_tool_integration():
    mock_mcp = MagicMock()
    mock_mcp.list_tools = AsyncMock(return_value=[
        MockTool("inspect_file"),
        MockTool("validate_mcp_registry")  # validate_mcp_registry is excluded from bootstrap mismatch warnings
    ])

    with tempfile.TemporaryDirectory() as temp_dir:
        with open(os.path.join(temp_dir, "inspect_file.json"), "w") as f:
            json.dump({"name": "inspect_file"}, f)

        # Patch the global mcp inside server.py
        with patch("mcp_server.server.mcp", mock_mcp):
            res_str = await validate_mcp_registry(custom_schema_dir=temp_dir)
            
            # Assert it's valid JSON and serializable
            res_dict = json.loads(res_str)
            assert "summary" in res_dict
            assert res_dict["data"]["status"] == "valid"
            assert res_dict["data"]["declared_but_missing_handlers"] == []
            assert res_dict["data"]["registered_but_missing_schema"] == []


@pytest.mark.asyncio
async def test_mcp_startup_stdio_safety():
    # Verify that run_startup_validation executes successfully and performs validation
    with patch("mcp_server.server.perform_mcp_validation", new_callable=AsyncMock) as mock_val:
        mock_val.return_value = {
            "status": "valid",
            "declared_but_missing_handlers": [],
            "registered_but_missing_schema": [],
            "total_declared": 2,
            "total_registered": 2,
            "schema_directory": "/tmp"
        }
        
        from mcp_server.server import run_startup_validation
        await run_startup_validation()
        mock_val.assert_called_once()
