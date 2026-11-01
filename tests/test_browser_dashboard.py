import os
import sys
import json
import pytest
from pathlib import Path
from unittest.mock import patch, MagicMock

# Add project root and dashboard subdirectory to sys.path to enable loading dashboard modules
PI_LITE_ROOT = str(Path(__file__).resolve().parent.parent)
DASHBOARD_PATH = str(Path(PI_LITE_ROOT) / "dashboard")
if PI_LITE_ROOT not in sys.path:
    sys.path.insert(0, PI_LITE_ROOT)
if DASHBOARD_PATH not in sys.path:
    sys.path.insert(0, DASHBOARD_PATH)

from dashboard.server import topology_readiness

def test_topology_readiness_states():
    # Test topology_readiness logic with various mocked summary shapes
    summary_empty = {}
    readiness_empty = topology_readiness(summary_empty)
    assert readiness_empty["ready"] is False
    assert readiness_empty["state"] == "not_scanned"

    summary_error = {"reports": {"status": {"error": "Substrate failed"}}}
    readiness_error = topology_readiness(summary_error)
    assert readiness_error["ready"] is False
    assert readiness_error["state"] == "error"

    summary_no_files = {
        "reports": {"status": {"_path": "path", "topology": {}}},
        "topology": {"files_scanned": 0}
    }
    readiness_no_files = topology_readiness(summary_no_files)
    assert readiness_no_files["ready"] is False
    assert readiness_no_files["state"] == "empty"

    summary_ready = {
        "reports": {"status": {"_path": "path", "topology": {}}},
        "topology": {"files_scanned": 12, "http_routes": [], "client_calls": [], "file_facts_count": 5}
    }
    readiness_ready = topology_readiness(summary_ready)
    assert readiness_ready["ready"] is True
    assert readiness_ready["state"] == "ready"
    assert readiness_ready["files_scanned"] == 12

def test_api_summary_route_live_smoke():
    # If the dashboard server is running locally, we hit it to smoke test it.
    # Otherwise, we gracefully bypass or verify mock.
    import urllib.request
    import urllib.error
    
    port = os.environ.get("PI_LITE_DASHBOARD_PORT", "8766")
    url = f"http://localhost:{port}/api/summary"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Pi-Lite-Test/1.0"})
        with urllib.request.urlopen(req, timeout=2) as response:
            assert response.status == 200
            data = json.loads(response.read().decode("utf-8"))
            assert "project" in data
            assert "tool_usage" in data
            assert "agent_feedback" in data
            assert "stale_script_alerts" in data
    except (urllib.error.URLError, TimeoutError):
        # Gracefully skip if server is not running in CI/CD pipeline
        pytest.skip("Local dashboard server is not running, skipping live smoke probe.")
