import pytest
import json
from unittest.mock import AsyncMock, patch
from mcp_server.server import preflight_batch

@pytest.mark.asyncio
async def test_preflight_batch_single_target_ok():
    with patch("mcp_server.server.os.path.exists", return_value=True), \
         patch("mcp_server.server.os.path.isfile", return_value=True), \
         patch("mcp_server.server.analyze_impact", new_callable=AsyncMock) as mock_impact, \
         patch("mcp_server.server.trace_dependencies", new_callable=AsyncMock) as mock_deps, \
         patch("mcp_server.verification_plan.generate_verification_plan", new_callable=AsyncMock) as mock_vplan:
         
        # Mocking the Python primitives which return JSON strings
        mock_impact.return_value = json.dumps({
            "data": {
                "file": "test.py",
                "aggregate_risk_score": 0.15,
                "impacted_nodes": [],
                "per_symbol_summary": {},
                "warnings": []
            }
        })
        mock_deps.return_value = json.dumps({
            "data": {
                "file": "test.py",
                "symbols_analyzed": [],
                "per_symbol_dependency_traces": {},
                "union_dependencies": [],
                "warnings": []
            }
        })
        
        mock_vplan.return_value = {"automated_checks": [], "manual_checks": [], "detected_categories": ["generic"]}

        res_str = await preflight_batch(
            objective="test preflight",
            targets=["test.py"],
            workspace="/app",
            include_impact=True,
            include_dependencies=True,
            include_verification_plan=True
        )
        
        res = json.loads(res_str)
        data = res["data"]
        assert data["status"] == "ok"
        assert data["objective"] == "test preflight"
        assert len(data["targets"]) == 1
        assert data["targets"][0]["path"] == "test.py"
        assert data["targets"][0]["exists"] is True
        assert data["targets"][0]["impact"] is not None
        assert data["targets"][0]["dependencies"] is not None
        assert data["verification_plan"] is not None

@pytest.mark.asyncio
async def test_preflight_batch_multiple_targets_preserve_order():
    with patch("mcp_server.server.os.path.exists", return_value=True), \
         patch("mcp_server.server.os.path.isfile", return_value=True), \
         patch("mcp_server.server.analyze_impact", new_callable=AsyncMock) as mock_impact, \
         patch("mcp_server.server.trace_dependencies", new_callable=AsyncMock) as mock_deps:
         
        mock_impact.side_effect = [
            json.dumps({"data": {"file": "a.py", "aggregate_risk_score": 0.0, "impacted_nodes": [], "per_symbol_summary": {}}}),
            json.dumps({"data": {"file": "b.py", "aggregate_risk_score": 0.0, "impacted_nodes": [], "per_symbol_summary": {}}})
        ]
        mock_deps.side_effect = [
            json.dumps({"data": {"file": "a.py", "symbols_analyzed": [], "per_symbol_dependency_traces": {}, "union_dependencies": []}}),
            json.dumps({"data": {"file": "b.py", "symbols_analyzed": [], "per_symbol_dependency_traces": {}, "union_dependencies": []}})
        ]

        res_str = await preflight_batch(
            objective="multi target",
            targets=["a.py", "b.py"],
            workspace="/app",
            include_verification_plan=False
        )
        res = json.loads(res_str)
        data = res["data"]
        assert len(data["targets"]) == 2
        assert data["targets"][0]["path"] == "a.py"
        assert data["targets"][1]["path"] == "b.py"

@pytest.mark.asyncio
async def test_preflight_batch_include_flags():
    with patch("mcp_server.server.os.path.exists", return_value=True), \
         patch("mcp_server.server.os.path.isfile", return_value=True), \
         patch("mcp_server.server.analyze_impact", new_callable=AsyncMock) as mock_impact, \
         patch("mcp_server.server.trace_dependencies", new_callable=AsyncMock) as mock_deps:
         
        mock_deps.return_value = json.dumps({"data": {"file": "test.py", "symbols_analyzed": [], "per_symbol_dependency_traces": {}, "union_dependencies": []}})

        res_str = await preflight_batch(
            objective="toggles",
            targets=["test.py"],
            workspace="/app",
            include_impact=False,
            include_dependencies=True,
            include_verification_plan=False
        )
        res = json.loads(res_str)
        data = res["data"]
        assert data["targets"][0]["impact"] is None
        assert data["targets"][0]["dependencies"] is not None
        assert data["verification_plan"] is None
        mock_impact.assert_not_called()

@pytest.mark.asyncio
async def test_preflight_batch_missing_file_partial_error():
    with patch("mcp_server.server.os.path.exists", return_value=False), \
         patch("mcp_server.server.analyze_impact", new_callable=AsyncMock) as mock_impact, \
         patch("mcp_server.server.trace_dependencies", new_callable=AsyncMock) as mock_deps:
         
        res_str = await preflight_batch(
            objective="missing file",
            targets=["missing.py"],
            workspace="/app",
            include_verification_plan=False
        )
        res = json.loads(res_str)
        data = res["data"]
        assert data["status"] == "ok"
        assert data["targets"][0]["exists"] is False
        assert len(data["targets"][0]["warnings"]) > 0
        assert data["targets"][0]["impact"] is None
        assert data["targets"][0]["dependencies"] is None
        mock_impact.assert_not_called()
        mock_deps.assert_not_called()

@pytest.mark.asyncio
async def test_preflight_batch_partial_target_failure_no_block():
    with patch("mcp_server.server.os.path.exists", return_value=True), \
         patch("mcp_server.server.os.path.isfile", return_value=True), \
         patch("mcp_server.server.analyze_impact", new_callable=AsyncMock) as mock_impact, \
         patch("mcp_server.server.trace_dependencies", new_callable=AsyncMock) as mock_deps:
         
        mock_impact.side_effect = [
            json.dumps({"data": {"file": "good.py", "aggregate_risk_score": 0.0, "impacted_nodes": [], "per_symbol_summary": {}}}),
            RuntimeError("Impact analysis error")
        ]
        mock_deps.side_effect = [
            json.dumps({"data": {"file": "good.py", "symbols_analyzed": [], "per_symbol_dependency_traces": {}, "union_dependencies": []}}),
            RuntimeError("Dependency trace error")
        ]

        res_str = await preflight_batch(
            objective="partial fail",
            targets=["good.py", "bad.py"],
            workspace="/app",
            include_verification_plan=False
        )
        res = json.loads(res_str)
        data = res["data"]
        assert data["status"] == "ok"
        assert len(data["targets"]) == 2
        assert data["targets"][0]["path"] == "good.py"
        assert data["targets"][0]["impact"] is not None
        assert data["targets"][1]["path"] == "bad.py"
        assert data["targets"][1]["impact"] is None
        assert len(data["targets"][1]["errors"]) > 0

@pytest.mark.asyncio
async def test_preflight_batch_determinism():
    with patch("mcp_server.server.os.path.exists", return_value=True), \
         patch("mcp_server.server.os.path.isfile", return_value=True), \
         patch("mcp_server.server.analyze_impact", new_callable=AsyncMock) as mock_impact, \
         patch("mcp_server.server.trace_dependencies", new_callable=AsyncMock) as mock_deps:
         
        mock_impact.side_effect = [
            json.dumps({"data": {"file": "a.py", "aggregate_risk_score": 0.0, "impacted_nodes": [], "per_symbol_summary": {}}}),
            json.dumps({"data": {"file": "a.py", "aggregate_risk_score": 0.0, "impacted_nodes": [], "per_symbol_summary": {}}})
        ]
        mock_deps.side_effect = [
            json.dumps({"data": {"file": "a.py", "symbols_analyzed": [], "per_symbol_dependency_traces": {}, "union_dependencies": []}}),
            json.dumps({"data": {"file": "a.py", "symbols_analyzed": [], "per_symbol_dependency_traces": {}, "union_dependencies": []}})
        ]

        res_str_1 = await preflight_batch(
            objective="det",
            targets=["a.py"],
            workspace="/app",
            include_verification_plan=False
        )
        res_str_2 = await preflight_batch(
            objective="det",
            targets=["a.py"],
            workspace="/app",
            include_verification_plan=False
        )
        
        res_data_1 = json.loads(res_str_1)
        res_data_2 = json.loads(res_str_2)
        
        res_data_1["data"]["metadata"].pop("duration_ms", None)
        res_data_2["data"]["metadata"].pop("duration_ms", None)
        res_data_1["meta"].pop("latency_ms", None)
        res_data_2["meta"].pop("latency_ms", None)
        
        assert res_data_1 == res_data_2

@pytest.mark.asyncio
async def test_tool_registry_exposes_preflight_batch():
    from mcp_server.server import mcp
    tools = await mcp.list_tools()
    tool_names = [t.name for t in tools]
    assert "preflight_batch" in tool_names

@pytest.mark.asyncio
async def test_preflight_batch_with_file_paths_alias():
    with patch("mcp_server.server.os.path.exists", return_value=True), \
         patch("mcp_server.server.os.path.isfile", return_value=True), \
         patch("mcp_server.server.analyze_impact", new_callable=AsyncMock) as mock_impact, \
         patch("mcp_server.server.trace_dependencies", new_callable=AsyncMock) as mock_deps, \
         patch("mcp_server.verification_plan.generate_verification_plan", new_callable=AsyncMock) as mock_vplan:

        mock_impact.return_value = json.dumps({"data": {"file": "mod.py", "aggregate_risk_score": 0.05, "impacted_nodes": [], "per_symbol_summary": {}}})
        mock_deps.return_value = json.dumps({"data": {"file": "mod.py", "symbols_analyzed": [], "per_symbol_dependency_traces": {}, "union_dependencies": []}})
        mock_vplan.return_value = {"automated_checks": [], "manual_checks": [], "detected_categories": []}

        res_str = await preflight_batch(
            objective="test file_paths alias",
            file_paths=["mod.py"],
            workspace="/app",
            include_verification_plan=True
        )

        res = json.loads(res_str)
        assert res["summary"] == "Preflight batch completed for 1 targets."
        data = res["data"]
        assert len(data["targets"]) == 1
        assert data["targets"][0]["path"] == "mod.py"
