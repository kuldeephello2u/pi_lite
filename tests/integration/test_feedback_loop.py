import pytest
import asyncio
from mcp_server.handlers.feedback import record_feedback_raw, record_outcome_raw

@pytest.mark.asyncio
async def test_submit_override(mock_fabric):
    res = await record_feedback_raw(
        rule_id="no_cycles",
        original_decision="BLOCK",
        note="Legitimate architectural transition"
    )
    assert res["status"] == "recorded"
    assert mock_fabric.rpc.last_call["method"] == "record_feedback"
    assert mock_fabric.rpc.last_call["params"]["rule_id"] == "no_cycles"

@pytest.mark.asyncio
async def test_submit_outcome_success(mock_fabric):
    res = await record_outcome_raw(
        rule_id="no_cycles",
        success=True,
        rationale="Build passed after fix"
    )
    assert res["status"] == "processed"
    assert mock_fabric.rpc.last_call["method"] == "record_outcome"
    assert mock_fabric.rpc.last_call["params"]["success"] is True

@pytest.mark.asyncio
async def test_submit_outcome_failure(mock_fabric):
    res = await record_outcome_raw(
        rule_id="blast_radius_gate",
        success=False,
        rationale="Build failed in core.rs",
        failing_files=["src/core.rs"]
    )
    assert res["status"] == "processed"
    assert mock_fabric.rpc.last_call["params"]["success"] is False
    assert "src/core.rs" in mock_fabric.rpc.last_call["params"]["failing_files"]

@pytest.fixture
def mock_fabric(monkeypatch):
    class MockRPC:
        def __init__(self):
            self.last_call = None
            
        async def call(self, method, params, **kwargs):
            self.last_call = {"method": method, "params": params}
            if method == "record_feedback":
                return {"status": "recorded"}
            if method == "record_outcome":
                return {"status": "processed"}
            return {}
            
    class MockFabric:
        rpc = MockRPC()
        
    from mcp_server.handlers import feedback
    monkeypatch.setattr(feedback, "fabric", MockFabric())
    return MockFabric()
