import os
import json
import yaml
import pytest
from pathlib import Path
from mcp_server.agent_readiness_advisor import AgentReadinessAdvisor

def test_agent_readiness_scanning(tmp_path):
    # 1. Empty workspace should have 0% scores
    advisor = AgentReadinessAdvisor(str(tmp_path))
    res = advisor.scan_readiness()
    
    assert res["summary"]["readiness_score"] == 0
    assert res["summary"]["verdict"] == "UNPREPARED"
    assert res["readiness"]["context_coverage"] == 0
    assert res["readiness"]["knowledge_coverage"] == 0
    assert res["readiness"]["contract_coverage"] == 0
    assert res["readiness"]["verification_coverage"] == 0

    # 2. Setup partial files
    # Context (40%): AGENTS.md, Makefile
    with open(tmp_path / "AGENTS.md", "w") as f: f.write("")
    with open(tmp_path / "Makefile", "w") as f: f.write("")

    # Knowledge (50%): BUSINESS_LOGIC.yaml
    agents_dir = tmp_path / ".agents"
    agents_dir.mkdir()
    
    business_logic_yaml = """
version: 1.0.0
concepts:
  - title: Concept A
    required_checks:
      - pytest tests/test_a.py
"""
    with open(agents_dir / "BUSINESS_LOGIC.yaml", "w") as f:
        f.write(business_logic_yaml)

    # Contracts (50%): docs/openapi.json
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    with open(docs_dir / "openapi.json", "w") as f: f.write("{}")

    # Verification (33%): mypy.ini (no tests dir or check files)
    with open(tmp_path / "mypy.ini", "w") as f: f.write("")

    res2 = advisor.scan_readiness()
    assert res2["readiness"]["context_coverage"] == 40
    assert res2["readiness"]["knowledge_coverage"] == 50
    assert res2["readiness"]["contract_coverage"] == 50
    # mypy.ini (33%) + tests missing (0%) + required check file test_a.py missing (0% of 34% -> 0%)
    assert res2["readiness"]["verification_coverage"] == 33
    
    # average: (40 + 50 + 50 + 33) / 4 = 173 / 4 = 43.25 -> 43%
    assert res2["summary"]["readiness_score"] == 43
    assert res2["summary"]["verdict"] == "UNPREPARED"

    # 3. Complete all verification requirements
    # Create test dir and files (33%)
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    with open(tests_dir / "test_a.py", "w") as f: f.write("")

    # Now tests dir is populated (33%), required check test_a.py exists (34%) -> total verification = 100%
    res3 = advisor.scan_readiness()
    assert res3["readiness"]["verification_coverage"] == 100
    
    # average: (40 + 50 + 50 + 100) / 4 = 240 / 4 = 60%
    assert res3["summary"]["readiness_score"] == 60
    assert res3["summary"]["verdict"] == "VULNERABLE"


@pytest.mark.anyio
async def test_scan_agent_readiness_tool(tmp_path):
    from mcp_server.server import scan_agent_readiness

    # Create enough files to get a reasonable readiness verdict
    with open(tmp_path / "AGENTS.md", "w") as f: f.write("")
    with open(tmp_path / "Makefile", "w") as f: f.write("")
    
    agents_dir = tmp_path / ".agents"
    agents_dir.mkdir()
    with open(agents_dir / "BUSINESS_LOGIC.yaml", "w") as f:
        f.write("version: 1.0.0\nconcepts: []\n")

    res_str = await scan_agent_readiness(workspace=str(tmp_path))
    res = json.loads(res_str)

    assert "Agent readiness scan completed" in res["summary"]
    data = res["data"]
    assert "readiness_score" in data["summary"]
    assert "verdict" in data["summary"]
    assert "context_coverage" in data["readiness"]
