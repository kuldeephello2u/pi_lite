import os
import json
import yaml
import pytest
from pathlib import Path
from mcp_server.mission_control import MissionControl

def test_mission_control_briefing(tmp_path):
    # Set up mock workspace
    agents_dir = tmp_path / ".agents"
    agents_dir.mkdir()

    # Write a mock KNOWLEDGE_PACKS.yaml
    kpacks_yaml = """
knowledge_packs:
  - concept: Real-Time Broadcast
    files:
      - backend/planes/delivery/ws_routes.py
    contracts:
      - docs/binary_contract_schema.json
    tests:
      - backend/tests/test_binary_contract.py
    verify:
      - pytest backend/tests/test_binary_contract.py
    invariants:
      - Debounce updates
"""
    with open(agents_dir / "KNOWLEDGE_PACKS.yaml", "w", encoding="utf-8") as f:
        f.write(kpacks_yaml)

    # Instantiate and prepare mission
    mc = MissionControl(str(tmp_path))
    res = mc.prepare_mission("Modify websocket payload to broadcast live ticks")

    assert res["objective"] == "Modify websocket payload to broadcast live ticks"
    assert res["concept"] == "Real-Time Broadcast"
    assert res["risk_level"] == "HIGH"
    assert "backend/planes/delivery/ws_routes.py" in res["read_first"]
    assert "docs/binary_contract_schema.json" in res["contracts"]
    assert "backend/tests/test_binary_contract.py" in res["tests"]
    assert "pytest backend/tests/test_binary_contract.py" in res["verify"]
    assert "Debounce updates" in res["invariants"]
    
    # readiness is evaluated as well
    assert "score" in res["readiness"]
    assert "verdict" in res["readiness"]

    # Match General Exploration if no keywords match
    res_general = mc.prepare_mission("Do some random refactoring")
    assert res_general["concept"] == "General Exploration"
    assert res_general["read_first"] == []


@pytest.mark.anyio
async def test_prepare_agent_mission_tool(tmp_path):
    from mcp_server.server import prepare_agent_mission

    # Write mock empty config to satisfy dependency reads
    agents_dir = tmp_path / ".agents"
    agents_dir.mkdir()
    
    with open(agents_dir / "BUSINESS_LOGIC.yaml", "w") as f:
        f.write("version: 1.0.0\nconcepts: []\n")
    with open(agents_dir / "KNOWLEDGE_PACKS.yaml", "w") as f:
        f.write("knowledge_packs: []\n")

    res_str = await prepare_agent_mission(
        objective="Modify websocket payload",
        workspace=str(tmp_path)
    )
    res = json.loads(res_str)

    assert "Mission compiled" in res["summary"]
    data = res["data"]
    assert data["objective"] == "Modify websocket payload"
    assert data["concept"] == "Real-Time Broadcast"
    assert data["risk_level"] == "HIGH"
