import pytest
import asyncio
from unittest.mock import AsyncMock, patch, MagicMock

from mcp_server.server import (
    inspect_file,
    analyze_impact,
    trace_dependencies,
    check_architecture,
    status,
    run_verification,
    tests_run,
    suggest_verification_plan,
    scan_topology,
    trace_service_flow,
)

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
        mock_call.return_value = {
            "file": "empty.py",
            "file_key": "empty.py",
            "symbols": [],
            "aggregate_risk_score": 0.0,
            "impacted_nodes": [],
            "per_symbol_summary": {},
            "warnings": ["No symbols were indexed or found in empty.py."]
        }
        res = await analyze_impact("empty.py")
        assert "Warning: No symbols found" in res


@pytest.mark.asyncio
async def test_analyze_impact_file_with_symbols():
    with patch("mcp_server.server.os.path.exists", return_value=True), \
         patch("mcp_server.server.os.path.isfile", return_value=True), \
         patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_call:
        
        mock_call.side_effect = [
            RuntimeError("Unknown method"),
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
            RuntimeError("Unknown method"),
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


@pytest.mark.asyncio
async def test_suggest_verification_plan_missing_objective():
    res_str = await suggest_verification_plan(objective="", targets=[])
    res = json.loads(res_str)
    assert "Error" in res["summary"]
    assert "Objective must be supplied" in res["data"]["error"]

@pytest.mark.asyncio
async def test_suggest_verification_plan_v2_frontend_target():
    res_str = await suggest_verification_plan(
        objective="Fix UI bug",
        targets=["frontend/lib/widgets/v2/v2_readonly_strike_row.dart"]
    )
    res = json.loads(res_str)
    assert "frontend_v2" in res["data"]["detected_categories"]
    assert "option_chain_frontend" in res["data"]["recommended_profiles"]
    assert any(x["command_or_profile"] == 'run_verification(profile="option_chain_frontend")' for x in res["data"]["automated_checks"])
    assert any("FLT-SEMANTICS" in x["check"] for x in res["data"]["manual_checks"])
    assert any("fltSemanticsCount" in x["check"] for x in res["data"]["manual_checks"])
    assert any("FLT-SEMANTICS-PLACEHOLDER" in x["check"] for x in res["data"]["manual_checks"])

@pytest.mark.asyncio
async def test_suggest_verification_plan_mcp_server_target():
    res_str = await suggest_verification_plan(
        objective="Add feature",
        targets=["mcp_server/server.py"]
    )
    res = json.loads(res_str)
    assert "mcp/pi_lite" in res["data"]["detected_categories"]
    assert "pi_lite_core" in res["data"]["recommended_profiles"]
    assert not any("FLT-SEMANTICS" in x["check"] for x in res["data"]["manual_checks"])

@pytest.mark.asyncio
async def test_suggest_verification_plan_backend_target():
    res_str = await suggest_verification_plan(
        objective="Refactor compute logic",
        targets=["backend/planes/compute/transformer.py"]
    )
    res = json.loads(res_str)
    assert "backend" in res["data"]["detected_categories"]
    assert "python_unit" in res["data"]["recommended_profiles"]

@pytest.mark.asyncio
async def test_suggest_verification_plan_docs_only_target():
    res_str = await suggest_verification_plan(
        objective="Update readme",
        targets=["docs/experience/agent-feedback-log.md"]
    )
    res = json.loads(res_str)
    assert "docs-only" in res["data"]["detected_categories"]
    assert len(res["data"]["recommended_profiles"]) == 0
    assert len(res["data"]["automated_checks"]) == 0
    assert not any("FLT-SEMANTICS" in x["check"] for x in res["data"]["manual_checks"])

@pytest.mark.asyncio
async def test_suggest_verification_plan_mixed_docs_and_code():
    res_str = await suggest_verification_plan(
        objective="Update docs and backend",
        targets=["docs/experience/agent-feedback-log.md", "backend/main.py"]
    )
    res = json.loads(res_str)
    assert "docs-only" not in res["data"]["detected_categories"]
    assert "backend" in res["data"]["detected_categories"]

@pytest.mark.asyncio
async def test_suggest_verification_plan_multiple_targets_deduplication():
    res_str = await suggest_verification_plan(
        objective="Tweak widgets",
        targets=["frontend/lib/widgets/v2/w1.dart", "frontend/lib/widgets/v2/w2.dart"]
    )
    res = json.loads(res_str)
    assert res["data"]["detected_categories"] == ["frontend_v2"]
    assert len(res["data"]["automated_checks"]) == 1
    checks = [x["check"] for x in res["data"]["manual_checks"]]
    assert len(checks) == len(set(checks))

@pytest.mark.asyncio
async def test_suggest_verification_plan_unknown_target():
    res_str = await suggest_verification_plan(
        objective="Unknown work",
        targets=["some_unknown_file.xyz"]
    )
    res = json.loads(res_str)
    assert "generic" in res["data"]["detected_categories"]
    assert len(res["data"]["recommended_profiles"]) == 0
    assert any("Verify overall application launches" in x["check"] for x in res["data"]["manual_checks"])


@pytest.mark.asyncio
async def test_suggest_verification_plan_frontend_semantics():
    res_str = await suggest_verification_plan(
        objective="Add custom table cell",
        targets=["frontend/lib/widgets/table/strike_cell.dart"]
    )
    res = json.loads(res_str)
    assert "frontend" in res["data"]["detected_categories"]
    assert any("FLT-SEMANTICS" in x["check"] for x in res["data"]["manual_checks"])
    assert any("fltSemanticsCount" in x["check"] for x in res["data"]["manual_checks"])

@pytest.mark.asyncio
async def test_suggest_verification_plan_chart_semantics():
    res_str = await suggest_verification_plan(
        objective="Fix chart drawing",
        targets=["frontend/assets/chart/lightweight_charts.js"]
    )
    res = json.loads(res_str)
    assert "chart" in res["data"]["detected_categories"]
    assert any("FLT-SEMANTICS" in x["check"] for x in res["data"]["manual_checks"])
    assert any("fltSemanticsCount" in x["check"] for x in res["data"]["manual_checks"])


@pytest.mark.asyncio
async def test_trace_file_dependencies_native_success():
    with patch("mcp_server.server.os.path.exists", return_value=True), \
         patch("mcp_server.server.os.path.isfile", return_value=True), \
         patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_call:
        
        mock_call.return_value = {
            "file": "dummy.py",
            "file_key": "dummy.py",
            "symbols_analyzed": ["dummy.my_func"],
            "per_symbol_dependency_traces": {
                "dummy.my_func": ["dep.a"]
            },
            "union_dependencies": ["dep.a"],
            "warnings": []
        }
        
        res_str = await trace_dependencies("dummy.py", 3)
        import json
        res = json.loads(res_str)
        assert "summary" in res
        data = res["data"]
        assert data["per_symbol_dependency_traces"] == {"my_func": ["dep.a"]}
        assert data["union_dependencies"] == ["dep.a"]
        mock_call.assert_called_once()
        args, kwargs = mock_call.call_args
        assert args[0] == "trace_file_dependencies"

@pytest.mark.asyncio
async def test_trace_file_dependencies_native_fallback():
    with patch("mcp_server.server.os.path.exists", return_value=True), \
         patch("mcp_server.server.os.path.isfile", return_value=True), \
         patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_call:
        
        mock_call.side_effect = [
            RuntimeError("Unknown method"),
            {"file": "dummy.py", "symbols": ["dummy.my_func"]},
            {"graph": ["dep_q"], "symbol": "dummy.my_func"},
            {"graph": ["dep_s"], "symbol": "my_func"}
        ]
        
        res_str = await trace_dependencies("dummy.py", 3)
        import json
        res = json.loads(res_str)
        assert "summary" in res
        data = res["data"]
        assert data["per_symbol_dependency_traces"] == {"my_func": ["dep_q", "dep_s"]}
        assert mock_call.call_count == 4

@pytest.mark.asyncio
async def test_analyze_file_impact_native_success():
    with patch("mcp_server.server.os.path.exists", return_value=True), \
         patch("mcp_server.server.os.path.isfile", return_value=True), \
         patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_call:
        
        mock_call.return_value = {
            "file": "dummy.py",
            "file_key": "dummy.py",
            "aggregate_risk_score": 0.15,
            "impacted_nodes": [{"symbol": "other_func", "file_path": "other.py", "distance": 1, "weight": 1.0}],
            "per_symbol_summary": {
                "dummy.my_func": {"qualified_id": "dummy.my_func", "impacted_count": 1, "risk_score": 0.15}
            },
            "symbols": ["dummy.my_func"],
            "warnings": []
        }
        
        res_str = await analyze_impact("dummy.py")
        import json
        res = json.loads(res_str)
        assert "summary" in res
        data = res["data"]
        assert data["per_symbol_summary"] == {"my_func": {"qualified_id": "dummy.my_func", "impacted_count": 1, "risk_score": 0.15}}
        assert data["aggregate_risk_score"] == 0.15
        mock_call.assert_called_once()
        args, kwargs = mock_call.call_args
        assert args[0] == "analyze_file_impact"

@pytest.mark.asyncio
async def test_analyze_file_impact_native_fallback():
    with patch("mcp_server.server.os.path.exists", return_value=True), \
         patch("mcp_server.server.os.path.isfile", return_value=True), \
         patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_call:
        
        mock_call.side_effect = [
            RuntimeError("Unknown method"),
            {"file": "dummy.py", "symbols": ["dummy.my_func"]},
            {"symbol_id": "dummy.my_func", "risk_score": 0.15, "impacted_nodes": [{"symbol": "other_func", "distance": 1}]},
            {"symbol_id": "my_func", "risk_score": 0.15, "impacted_nodes": [{"symbol": "other_func", "distance": 1}]}
        ]
        
        res_str = await analyze_impact("dummy.py")
        import json
        res = json.loads(res_str)
        assert "summary" in res
        data = res["data"]
        assert data["per_symbol_summary"] == {"my_func": {"qualified_id": "dummy.my_func", "impacted_count": 1, "risk_score": 0.15}}
        assert mock_call.call_count == 4


@pytest.mark.asyncio
async def test_explore_repository_missing_api_key():
    from mcp_server.server import explore_repository
    with patch.dict("os.environ", {}, clear=True), patch("pathlib.Path.exists", return_value=False):
        res_str = await explore_repository(query="find the db connection logic")
        res = json.loads(res_str)
        assert "Error" in res["summary"]
        assert "Missing API key" in res["data"]["error"]



@pytest.mark.asyncio
async def test_explore_repository_success():
    from mcp_server.server import explore_repository
    import json
    
    mock_plan = json.dumps({
        "reasoning": "Search for db configuration",
        "grep_patterns": ["DATABASE_URL"],
        "files_to_read": [{"path": "backend/db/engine.py", "start_line": 1, "end_line": 10}]
    })
    mock_synthesis = "| File Path | Line Range | Description |\n|---|---|---|\n| backend/db/engine.py | 1-10 | DB configuration |"
    
    mock_walk = [
        ("/workspace", ["backend"], ["README.md"]),
        ("/workspace/backend", ["db"], []),
        ("/workspace/backend/db", [], ["engine.py"])
    ]
    
    # Create a mock file context manager
    mock_file = MagicMock()
    mock_file.__enter__.return_value = ["DATABASE_URL=postgresql://..."]
    mock_file.__exit__.return_value = False
    
    mock_response_1 = MagicMock()
    mock_response_1.__enter__.return_value = mock_response_1
    mock_response_1.read.return_value = json.dumps({
        "choices": [{"message": {"content": mock_plan}}]
    }).encode("utf-8")
    
    mock_response_2 = MagicMock()
    mock_response_2.__enter__.return_value = mock_response_2
    mock_response_2.read.return_value = json.dumps({
        "choices": [{"message": {"content": mock_synthesis}}]
    }).encode("utf-8")
    
    with patch.dict("os.environ", {"GROQ_API_KEY": "test-key"}), \
         patch("urllib.request.urlopen") as mock_urlopen, \
         patch("os.walk", return_value=mock_walk), \
         patch("os.path.exists", return_value=True), \
         patch("builtins.open", return_value=mock_file):
         
        mock_urlopen.side_effect = [mock_response_1, mock_response_2]
        
        res_str = await explore_repository(query="find the db connection logic", workspace="/workspace")
        res = json.loads(res_str)
        assert res["data"]["status"] == "success"
        assert mock_synthesis in res["data"]["result"]


@pytest.mark.asyncio
async def test_scan_topology_live_mcp_integration(tmp_path):
    """
    Proves that the live scan_topology MCP tool handler invokes the Universal Topology Engine,
    supports full and cached modes, and returns normalized entities in a standard envelope.
    """
    target = tmp_path / "live_mcp_repo"
    target.mkdir()

    app_code = """
from fastapi import FastAPI
app = FastAPI()

@app.get("/api/v1/health")
def health():
    producer.send("health-checks", {"status": "ok"})
    return {"status": "ok"}
"""
    (target / "app.py").write_text(app_code, encoding="utf-8")

    # 1. Full Mode Execution
    res_raw = await scan_topology(workspace=str(target), mode="full")
    res = json.loads(res_raw)

    assert "summary" in res
    assert "data" in res
    assert res["meta"]["tool"] == "scan_topology"
    assert res["meta"]["source"] == "universal_topology_engine"
    assert res["meta"]["mode"] == "full"

    data = res["data"]
    routes = data.get("http_routes", [])
    assert any(r["path"] == "/api/v1/health" for r in routes)

    topics = data.get("topics", [])
    assert any(t["topic"] == "health-checks" for t in topics)

    assert "entities" in data
    assert "relationships" in data

    # 2. Cached Mode Execution
    res_cached_raw = await scan_topology(workspace=str(target), mode="cached")
    res_cached = json.loads(res_cached_raw)
    assert res_cached["meta"]["mode"] == "cached"
    assert len(res_cached["data"]["http_routes"]) == len(routes)


@pytest.mark.asyncio
async def test_trace_service_flow_live_mcp_integration(tmp_path):
    """
    Proves that the live trace_service_flow MCP tool handler filters discovered
    topology objects by service identity using the Universal Topology Engine.
    """
    target = tmp_path / "service_flow_repo"
    services_dir = target / "services" / "orders"
    services_dir.mkdir(parents=True)

    (services_dir / "app.py").write_text('@app.post("/orders")\ndef create(): pass\n', encoding="utf-8")

    res_raw = await trace_service_flow(service="orders", workspace=str(target))
    res = json.loads(res_raw)

    assert res["meta"]["tool"] == "trace_service_flow"
    assert res["meta"]["source"] == "universal_topology_engine"

    data = res["data"]
    assert data["service"] == "orders"
    assert len(data["http_routes"]) >= 1
    assert data["http_routes"][0]["path"] == "/orders"



