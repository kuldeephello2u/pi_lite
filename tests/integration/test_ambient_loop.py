import pytest
import asyncio
import os
import json
import time
from mcp_server.handlers.perception import perceive_raw
from mcp_server.core.xray.advisory import build_perception_response

@pytest.mark.asyncio
async def test_perceive_unified_response(mock_fabric):
    # Setup: Mock impact and healing results
    # (In a real test we'd use the fabric, but we'll mock the raw results for the aggregator test)
    
    file_path = "auth.py"
    content = "def validate_token(token):\n    return True"
    
    # Simulate perceive_raw
    # Note: we need to mock extract_best_symbol or just use what it returns
    res_raw = await perceive_raw(file_path, content)
    
    assert "symbol" in res_raw
    assert "impact_raw" in res_raw
    assert "healing_raw" in res_raw
    
    # Build response
    resp = build_perception_response(res_raw)
    
    assert resp["summary"].startswith("Perception:")
    assert "impact" in resp["data"]
    assert "self_healing" in resp["data"]
    assert "decision" in resp["data"]

@pytest.fixture
def mock_fabric(monkeypatch):
    class MockRPC:
        async def call(self, method, params, **kwargs):
            if method == "get_metrics":
                return {"cpu_usage": 10, "indexing": {"in_progress": False}}
            if method == "analyze_impact_v2":
                return {
                    "node_count": 100,
                    "incoming": [{"symbol": "user::login", "probability": 0.8, "dependents": 5, "path_len": 1}],
                    "outgoing": [],
                    "risk_score": 2.5,
                    "risk_probability": 0.4,
                    "confidence_score": 0.9,
                    "blast_radius": 0.05
                }
            if method == "get_trace":
                return ["auth::validate_token"]
            if method == "get_similar_fixes":
                return [{"fix_summary": "Add null check", "symbol_id": "auth::validate_token", "timestamp": 123, "id": "1"}]
            return {}
            
    class MockFabric:
        def __init__(self):
            self.rpc = MockRPC()
            
        async def get_version(self):
            return 123
            
        async def ensure_started(self):
            pass
            
    mock_instance = MockFabric()
    monkeypatch.setattr("mcp_server.handlers.perception.fabric", mock_instance)
    monkeypatch.setattr("mcp_server.handlers.simulation.fabric", mock_instance)
    monkeypatch.setattr("mcp_server.handlers.memory.fabric", mock_instance)
    return mock_instance
