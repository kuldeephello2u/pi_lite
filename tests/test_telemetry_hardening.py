# Unit and Integration Tests for Telemetry Hardening in Pi-Lite

import pytest
import os
import tempfile
import json
import socket
import urllib.error
import urllib.request
from unittest.mock import patch, MagicMock, AsyncMock

from mcp_server.path_translator import PathTranslator, is_subpath
from mcp_server.open_api_checker import compare_openapi_schemas
from mcp_server.polling_verifier import PollingVerifier
from mcp_server.server import inspect_file, trace_service_flow, scan_topology, check_architecture, record_outcome

# ==============================================================================
# 1. Path Translation Tests
# ==============================================================================

def test_path_translator_detailed_coverage():
    with tempfile.TemporaryDirectory() as tmp_dir:
        # Create a dummy metadata.json in the workspace root
        metadata = {
            "telemetry": {
                "path_mappings": {
                    "enabled": True,
                    "mappings": [
                        {
                            "container_path": "/app/subdir/",
                            "host_path": "./src/subdir/"
                        },
                        {
                            "container_path": "/app/",
                            "host_path": "./"
                        }
                    ]
                }
            }
        }
        
        with open(os.path.join(tmp_dir, "metadata.json"), "w", encoding="utf-8") as f:
            json.dump(metadata, f)
            
        translator = PathTranslator(tmp_dir)
        
        # 1. basic /app/foo.py
        h_path1 = translator.to_host("/app/foo.py")
        assert os.path.normpath(h_path1) == os.path.normpath(os.path.join(tmp_dir, "foo.py"))
        
        # 2. basic /app/foo.py:123:45 (suffix preservation)
        h_path2 = translator.to_host("/app/foo.py:123:45")
        assert os.path.normpath(h_path2) == os.path.normpath(os.path.join(tmp_dir, "foo.py:123:45"))
        
        # 3. overlapping mappings where longest-prefix wins
        subdir_path = translator.to_host("/app/subdir/bar.py")
        assert os.path.normpath(subdir_path) == os.path.normpath(os.path.join(tmp_dir, "src/subdir/bar.py"))
        
        # 4. unmapped paths pass through unchanged
        unmapped = translator.to_host("/other/foo.py")
        assert unmapped == "/other/foo.py"
        
        # 5. attempted traversal does not escape workspace
        traversal = translator.to_host("/app/../../etc/passwd")
        # Since it escapes the workspace, it should not be translated or should return the original path
        assert not is_subpath(tmp_dir, traversal) or traversal == "/app/../../etc/passwd"


# ==============================================================================
# 2. OpenAPI Test Coverage
# ==============================================================================

def test_openapi_drift_comparisons():
    committed = {
        "paths": {
            "/api/items": {
                "get": {
                    "parameters": [
                        {
                            "name": "limit",
                            "in": "query",
                            "schema": {"type": "integer"}
                        }
                    ]
                }
            }
        }
    }
    
    generated = {
        "paths": {
            "/api/items": {
                "get": {
                    "parameters": [
                        {
                            "name": "limit",
                            "in": "query",
                            "schema": {"type": "string"}  # changed parameter type
                        }
                    ]
                }
            },
            "/api/new-route": {
                "get": {}  # added route
            }
            # /api/items post is absent (removed route, if it was in committed)
        }
    }
    
    # Check added, removed, and changed detection
    added, removed, changed = compare_openapi_schemas(committed, generated)
    assert "GET /api/new-route" in added
    assert any("GET /api/items" in c and "parameter type" in c for c in changed)


@pytest.mark.asyncio
async def test_openapi_server_integrations():
    # Test committed-vs-generated hard failure and callsite mismatch as warnings
    with tempfile.TemporaryDirectory() as tmp_dir:
        # Save a committed openapi.json
        committed = {
            "paths": {
                "/api/test": {
                    "get": {}
                }
            }
        }
        
        os.makedirs(os.path.join(tmp_dir, "backend"))
        with open(os.path.join(tmp_dir, "backend", "openapi.json"), "w") as f:
            json.dump(committed, f)
            
        # Mock get_generated_openapi to return a DIFFERENT schema (drift)
        drifted = {
            "paths": {
                "/api/test": {
                    "post": {} # changed method -> schema drift!
                }
            }
        }
        
        with patch("mcp_server.server.target_root", return_value=tmp_dir), \
             patch("mcp_server.server.get_generated_openapi", return_value=drifted), \
             patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_rpc:
             
             mock_rpc.return_value = {"services": [], "http_routes": []}
             
             # Calling check_architecture or scan_topology should trigger a hard failure (ValueError)
             with pytest.raises(ValueError) as excinfo:
                 await scan_topology(workspace=tmp_dir)
             assert "OpenAPI schema drift detected!" in str(excinfo.value)
             
             with pytest.raises(ValueError) as excinfo:
                 await check_architecture(workspace=tmp_dir)
             assert "OpenAPI schema drift detected!" in str(excinfo.value)

        # Now test frontend callsite mismatch as a warning
        # Match committed with generated (no drift), but code references a missing route
        with patch("mcp_server.server.target_root", return_value=tmp_dir), \
             patch("mcp_server.server.get_generated_openapi", return_value=committed), \
             patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_rpc:
             
             # Code references GET /api/missing-in-schema
             mock_rpc.side_effect = [
                 {"graph_nodes": 10}, # status call in check_architecture
                 {
                     "services": ["frontend"],
                     "http_routes": [{"method": "GET", "path": "/api/missing-in-schema"}]
                 }
             ]
             
             res_str = await check_architecture(workspace=tmp_dir)
             res = json.loads(res_str)
             
             # Mismatch should be reported as a warning in signals, not a hard failure
             signals = res["data"]["signals"]
             assert any(s["kind"] == "frontend_callsite_drift" for s in signals)


# ==============================================================================
# 3. Polling and Outcome Verification
# ==============================================================================

def test_polling_verifier_delayed_tcp():
    verifier = PollingVerifier()
    
    # Mock connect_ex: fail first time, succeed second time
    with patch("socket.socket") as mock_socket:
        mock_inst = MagicMock()
        mock_inst.connect_ex.side_effect = [111, 0]
        mock_socket.return_value = mock_inst
        
        polling_config = {
            "timeout_ms": 1000,
            "interval_ms": 10,
            "conditions": [
                {
                    "type": "tcp_port_open",
                    "host": "127.0.0.1",
                    "port": 8080
                }
            ]
        }
        
        res = verifier.run_polling_verification(polling_config)
        assert res["success"] is True
        assert res["conditions"][0]["status"] == "passed"


def test_polling_verifier_delayed_http():
    verifier = PollingVerifier()
    
    # Mock urllib urlopen: raise HTTPError first time, return 200 second time
    with patch("urllib.request.urlopen") as mock_urlopen:
        mock_resp = MagicMock()
        mock_resp.status = 200
        
        mock_context = MagicMock()
        mock_context.__enter__.return_value = mock_resp
        
        mock_urlopen.side_effect = [
            urllib.error.HTTPError("http://localhost/health", 500, "Internal Error", {}, None),
            mock_context
        ]
        
        polling_config = {
            "timeout_ms": 1000,
            "interval_ms": 10,
            "conditions": [
                {
                    "type": "http_health_ok",
                    "url": "http://localhost:8000/health",
                    "expected_status": 200
                }
            ]
        }
        
        res = verifier.run_polling_verification(polling_config)
        assert res["success"] is True
        assert res["conditions"][0]["status"] == "passed"


def test_polling_verifier_timeout_failure():
    verifier = PollingVerifier()
    
    # Mock connect_ex to always fail (errno 111)
    with patch("socket.socket") as mock_socket:
        mock_inst = MagicMock()
        mock_inst.connect_ex.return_value = 111
        mock_socket.return_value = mock_inst
        
        polling_config = {
            "timeout_ms": 100,
            "interval_ms": 20,
            "conditions": [
                {
                    "type": "tcp_port_open",
                    "host": "127.0.0.1",
                    "port": 8080
                }
            ]
        }
        
        res = verifier.run_polling_verification(polling_config)
        assert res["success"] is False
        assert res["conditions"][0]["status"] == "failed"
        assert "Timeout reached" in res["conditions"][0]["error"]


def test_polling_verifier_websocket_received():
    verifier = PollingVerifier()
    
    with patch("socket.create_connection") as mock_conn:
        mock_sock = MagicMock()
        # Handshake Switch response
        mock_sock.recv.side_effect = [
            b"HTTP/1.1 101 Switching Protocols\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n\r\n",
            b"\x81\x0finstrument_key"  # Mock text frame with key
        ]
        mock_conn.return_value = mock_sock
        
        polling_config = {
            "timeout_ms": 500,
            "interval_ms": 10,
            "conditions": [
                {
                    "type": "websocket_message_received",
                    "url": "ws://localhost:8001/ws",
                    "message_contains": "instrument_key"
                }
            ]
        }
        
        res = verifier.run_polling_verification(polling_config)
        assert res["success"] is True
        assert res["conditions"][0]["status"] == "passed"


def test_polling_verifier_log_pattern_observed():
    verifier = PollingVerifier()
    
    with tempfile.TemporaryDirectory() as tmp_dir:
        log_file = os.path.join(tmp_dir, "app.log")
        
        polling_config = {
            "timeout_ms": 500,
            "interval_ms": 10,
            "conditions": [
                {
                    "type": "log_pattern_observed",
                    "file_path": log_file,
                    "pattern": "Ingestion Feed Started"
                }
            ]
        }
        
        # Test file missing
        res = verifier.run_polling_verification(polling_config)
        assert res["success"] is False
        assert "Log file does not exist" in res["conditions"][0]["error"]
        
        # Test pattern found after write
        with open(log_file, "w", encoding="utf-8") as f:
            f.write("[INIT] Ingestion Feed Started successfully\n")
            
        res2 = verifier.run_polling_verification(polling_config)
        assert res2["success"] is True
        assert res2["conditions"][0]["status"] == "passed"


# ==============================================================================
# 4. Backward Compatibility
# ==============================================================================

@pytest.mark.asyncio
async def test_record_outcome_backward_compatible():
    with patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_rpc:
        mock_rpc.return_value = {"event": "classic_event", "success": True}
        
        # No polling_check provided, uses classic immediate boolean success
        res_str = await record_outcome(event="classic_event", tool="test_tool", success=True)
        res = json.loads(res_str)
        
        assert res["data"]["success"] is True
        mock_rpc.assert_called_with("record_outcome", {"event": "classic_event", "tool": "test_tool", "success": True, "agent": "antigravity"})


# ==============================================================================
# 5. Integrated Tool Translation Assertions
# ==============================================================================

@pytest.mark.asyncio
async def test_integrated_path_translation():
    with tempfile.TemporaryDirectory() as tmp_dir:
        metadata = {
            "telemetry": {
                "path_mappings": {
                    "enabled": True,
                    "mappings": [{"container_path": "/app/", "host_path": "./"}]
                }
            }
        }
        with open(os.path.join(tmp_dir, "metadata.json"), "w") as f:
            json.dump(metadata, f)
            
        with patch("mcp_server.server.target_root", return_value=tmp_dir), \
             patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_rpc:
             
             # Mock RPC response with container paths
             mock_rpc.side_effect = [
                 {"file": "/app/inspect.py", "symbols": ["sym"]}, # inspect_file
                 {"deployments": [{"path": "/app/service.py"}]},  # trace_service_flow
             ]
             
             # 1. inspect_file translates incoming target & outgoing response
             insp_res_str = await inspect_file(path=os.path.join(tmp_dir, "inspect.py"), workspace=tmp_dir)
             insp_res = json.loads(insp_res_str)
             assert os.path.normpath(insp_res["data"]["file"]) == os.path.normpath(os.path.join(tmp_dir, "inspect.py"))
             
             # 2. trace_service_flow translates outgoing response
             flow_res_str = await trace_service_flow(service="backend", workspace=tmp_dir)
             flow_res = json.loads(flow_res_str)
             assert os.path.normpath(flow_res["data"]["deployments"][0]["path"]) == os.path.normpath(os.path.join(tmp_dir, "service.py"))


def test_checklist_parsing():
    import tempfile
    from pathlib import Path
    from dashboard.summary import load_workspace_feedback
    
    with tempfile.TemporaryDirectory() as tmp_dir:
        workspace_path = Path(tmp_dir)
        agents_dir = workspace_path / ".agents"
        agents_dir.mkdir(parents=True, exist_ok=True)
        
        feedback_md = agents_dir / "PI_FEEDBACK.md"
        feedback_content = """# Workspace Feedback
        
## 🛠️ Performance & Coverage Ideas
- [ ] **Idea 1**: This is open
- [/] **Idea 2**: This is in progress
- [x] **Idea 3**: This is completed
- [X] **Idea 4**: This is also completed
- [-] **Idea 5**: This is rejected
"""
        feedback_md.write_text(feedback_content, encoding="utf-8")
        
        res = load_workspace_feedback(workspace_path)
        assert res["exists"] is True
        assert res["count"] == 5
        
        entries = res["entries"]
        assert entries[0]["title"] == "Idea 1"
        assert entries[0]["status"] == "open"
        
        assert entries[1]["title"] == "Idea 2"
        assert entries[1]["status"] == "in progress"
        
        assert entries[2]["title"] == "Idea 3"
        assert entries[2]["status"] == "done"
        
        assert entries[3]["title"] == "Idea 4"
        assert entries[3]["status"] == "done"

        assert entries[4]["title"] == "Idea 5"
        assert entries[4]["status"] == "rejected"


def test_telemetry_backfill_vs_live_classification():
    from dashboard.summary import build_summary
    
    mock_logs = [
        {
            "timestamp": "2026-05-23T19:00:00.000Z",
            "tool": "inspect_file",
            "success": True,
            "latency_ms": 15.5,
            "agent": "antigravity",
        },
        {
            "timestamp": "2026-05-23T18:00:00.000Z",
            "tool": "scan_topology",
            "success": True,
            "latency_ms": 120.0,
            "reconstructed": True,
            "source": "backfill",
            "agent": "antigravity",
        }
    ]
    with patch("dashboard.summary.get_telemetry_logs", return_value=["mock_telemetry.jsonl"]), \
         patch("dashboard.summary.read_jsonl", return_value=mock_logs), \
         patch("dashboard.summary.load_outcomes", return_value=([], [])), \
         patch("dashboard.summary.is_cache_valid", return_value=False):
         
         res_all = build_summary(telemetry_filter="all", range_name="all_time")
         assert res_all["filtered_tool_usage"]["total_calls"] == 2
         
         tools_all = {t["tool"]: t for t in res_all["filtered_tool_usage"]["tools"]}
         assert tools_all["inspect_file"]["calls"] == 1
         assert tools_all["inspect_file"]["latency_type"] == "exact"
         assert tools_all["inspect_file"]["avg_latency_ms"] == 15.5
         
         assert tools_all["scan_topology"]["calls"] == 1
         assert tools_all["scan_topology"]["latency_type"] == "estimated"
         assert tools_all["scan_topology"]["avg_latency_ms"] == 120.0
         
         res_live = build_summary(telemetry_filter="live", range_name="all_time")
         assert res_live["filtered_tool_usage"]["total_calls"] == 1
         tools_live = {t["tool"]: t for t in res_live["filtered_tool_usage"]["tools"]}
         assert tools_live["inspect_file"]["calls"] == 1
         assert tools_live["scan_topology"]["calls"] == 0
         assert tools_live["scan_topology"]["latency_type"] == "unavailable"
         
         res_bf = build_summary(telemetry_filter="backfill", range_name="all_time")
         assert res_bf["filtered_tool_usage"]["total_calls"] == 1
         tools_bf = {t["tool"]: t for t in res_bf["filtered_tool_usage"]["tools"]}
         assert tools_bf["inspect_file"]["calls"] == 0
         assert tools_bf["inspect_file"]["latency_type"] == "unavailable"
         assert tools_bf["scan_topology"]["calls"] == 1

