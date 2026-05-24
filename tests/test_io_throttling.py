import os
import sys
import json
import time
import socket
import asyncio
import pytest
import subprocess
import shutil
from pathlib import Path

# Add project root to path
PI_LITE_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PI_LITE_ROOT))

from mcp_server.rpc_client import RpcClient
from dashboard.summary import topology_from_reports, build_topology_summary, REPORTS, EMPTY_TOPOLOGY

# 1. Test dashboard compatibility unit tests
def test_dashboard_compatibility(tmp_path):
    # Setup temporary reports directories
    reports_dir = tmp_path / "reports"
    reports_dir.mkdir()
    
    # Mock REPORTS paths
    original_reports = dict(REPORTS)
    REPORTS["status"] = [reports_dir / "latest_status.json"]
    REPORTS["topology"] = [reports_dir / "topology_full.json"]
    
    try:
        # Case A: Neither exists
        raw_reports = {
            "status": None,
            "topology": None
        }
        res = topology_from_reports(raw_reports)
        assert res["files_scanned"] == 0
        
        # Case B: Only legacy latest_status.json exists with topology
        status_data = {
            "node_count": 10,
            "edge_count": 5,
            "topology": {
                "files_scanned": 42,
                "http_routes": [{"method": "GET", "path": "/api/v1"}],
                "client_calls": [],
                "websocket_messages": []
            }
        }
        with open(reports_dir / "latest_status.json", "w") as f:
            json.dump(status_data, f)
            
        raw_reports["status"] = status_data
        res = topology_from_reports(raw_reports)
        assert res["files_scanned"] == 42
        assert len(res["http_routes"]) == 1
        
        # Case C: Both exist, topology_full.json should take priority
        topology_data = {
            "topology": {
                "files_scanned": 99,
                "http_routes": [{"method": "POST", "path": "/api/v2"}],
                "client_calls": [],
                "websocket_messages": []
            },
            "version": 2
        }
        with open(reports_dir / "topology_full.json", "w") as f:
            json.dump(topology_data, f)
            
        raw_reports["topology"] = topology_data
        res = topology_from_reports(raw_reports)
        assert res["files_scanned"] == 99
        assert len(res["http_routes"]) == 1
        assert res["http_routes"][0]["path"] == "/api/v2"
        
    finally:
        # Restore REPORTS
        REPORTS.clear()
        REPORTS.update(original_reports)


# Helper to check if binary has the new features
def get_substrate_binary():
    for mode in ["debug", "release"]:
        bin_path = PI_LITE_ROOT / "rust_core" / "target" / mode / "pi_server"
        if bin_path.exists():
            return bin_path
    return None


async def check_binary_supported(bin_path, tmp_path):
    # Start the binary briefly on a temporary socket and check if it returns metrics
    sock_path = tmp_path / "test_probe.sock"
    data_dir = tmp_path / "data"
    data_dir.mkdir(exist_ok=True)
    
    proc = None
    try:
        proc = subprocess.Popen(
            [str(bin_path), "--root", str(tmp_path), "--data-dir", str(data_dir), "--socket", str(sock_path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE
        )
        
        # Wait for socket to appear
        for _ in range(30):
            if sock_path.exists():
                break
            await asyncio.sleep(0.1)
        else:
            return False
            
        # Connect and call status
        client = RpcClient(str(sock_path))
        try:
            await client.connect()
            res = await client.call("status")
            return "metrics" in res
        except Exception:
            return False
        finally:
            await client.close()
    except Exception:
        return False
    finally:
        if proc:
            proc.terminate()
            proc.wait()


@pytest.mark.asyncio
async def test_live_substrate_throttling(tmp_path):
    bin_path = get_substrate_binary()
    if not bin_path:
        pytest.skip("pi_server binary not found")
        
    if not await check_binary_supported(bin_path, tmp_path):
        pytest.skip("pi_server binary does not support new status metrics (compile the new Rust core first)")
        
    # Full integration test on live server
    sock_path = tmp_path / "test.sock"
    data_dir = tmp_path / "data"
    data_dir.mkdir(exist_ok=True)
    
    # Create a dummy python file in root to trigger watch / index
    root_dir = tmp_path / "root"
    root_dir.mkdir()
    dummy_file = root_dir / "app.py"
    dummy_file.write_text("def index():\n    pass\n")
    
    proc = subprocess.Popen(
        [str(bin_path), "--root", str(root_dir), "--data-dir", str(data_dir), "--socket", str(sock_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE
    )
    
    try:
        # Wait for socket
        for _ in range(50):
            if sock_path.exists():
                break
            await asyncio.sleep(0.1)
        else:
            raise RuntimeError("Server socket did not appear")
            
        client = RpcClient(str(sock_path))
        await client.connect()
        
        # Verify both latest_status.json and topology_full.json are written on startup
        reports_dir = data_dir / "reports"
        status_path = reports_dir / "latest_status.json"
        topology_path = reports_dir / "topology_full.json"
        
        for _ in range(50):
            if status_path.exists() and topology_path.exists():
                break
            await asyncio.sleep(0.1)
        else:
            raise RuntimeError("Startup reports not written")
            
        # Check files remain valid JSON after atomic writes
        with open(status_path) as f:
            status_json = json.load(f)
            assert "metrics" in status_json
            startup_exports = status_json["metrics"]["status_exports_total"]
            
        with open(topology_path) as f:
            topo_json = json.load(f)
            assert "topology" in topo_json
            
        # 100 repeated status calls should NOT trigger more exports (throttled)
        for _ in range(100):
            res = await client.call("status")
            assert "metrics" in res
            
        # Check that metrics show zero skipped throttle since it wasn't dirty, or checked correctly
        with open(status_path) as f:
            status_json = json.load(f)
            # The status exports should not have increased from 100 calls
            assert status_json["metrics"]["status_exports_total"] <= startup_exports + 2
            
        # Test explicit export RPC forces write
        res = await client.call("export_status", {"target": "both"})
        assert res["status"] == "ok"
        
        # Verify export count increased
        with open(status_path) as f:
            status_json = json.load(f)
            forced_exports = status_json["metrics"]["status_exports_total"]
            assert forced_exports > startup_exports
            
    finally:
        proc.terminate()
        proc.wait()
