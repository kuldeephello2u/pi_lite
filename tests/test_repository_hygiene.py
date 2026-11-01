import os
import json
import yaml
import pytest
from pathlib import Path
from mcp_server.repository_hygiene_expert import RepositoryHygieneExpert

def test_repository_hygiene_scanning(tmp_path):
    # Set up mock workspace structures
    agents_dir = tmp_path / ".agents"
    agents_dir.mkdir()

    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()

    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()

    # 1. Create a BUSINESS_LOGIC.yaml with required checks and routes
    business_logic_yaml = """
version: 1.0.0
project: test-project

concepts:
  - title: Concept A
    required_checks:
      - PYTHONPATH=. pytest tests/test_concept_a.py
      - PYTHONPATH=. pytest tests/test_missing.py
    routes:
      - GET /api/v1/concept-a
      - GET /api/v1/drifted-route
"""
    with open(agents_dir / "BUSINESS_LOGIC.yaml", "w", encoding="utf-8") as f:
        f.write(business_logic_yaml)

    # 2. Create openapi.json defining only one route (creating drift for the other)
    openapi_json = {
        "paths": {
            "/api/v1/concept-a": {
                "get": {
                    "responses": {"200": {"description": "OK"}}
                }
            }
        }
    }
    with open(docs_dir / "openapi.json", "w", encoding="utf-8") as f:
        json.dump(openapi_json, f)

    # 3. Create test files under tests/
    # - tests/test_concept_a.py (exists and mapped)
    # - tests/test_orphaned.py (exists but NOT mapped)
    # Note: tests/test_missing.py does NOT exist (should trigger orphaned check)
    with open(tests_dir / "test_concept_a.py", "w", encoding="utf-8") as f:
        f.write("def test_a(): pass\n")

    with open(tests_dir / "test_orphaned.py", "w", encoding="utf-8") as f:
        f.write("def test_orphaned(): pass\n")

    # 4. Create a Python file in backend/ with a stale import
    backend_dir = tmp_path / "backend"
    backend_dir.mkdir()
    
    with open(backend_dir / "service.py", "w", encoding="utf-8") as f:
        f.write("from backend.core" + ".core.transformer import transform_records\n")

    # Execute scan
    expert = RepositoryHygieneExpert(str(tmp_path))
    res = expert.scan_hygiene()

    # Verify summary
    summary = res["summary"]
    assert summary["severity"] == "warning"
    assert summary["findings_total"] == 4  # 1 import, 1 check, 1 route drift, 1 orphaned test

    findings = res["findings"]
    finding_types = {f["type"] for f in findings}
    assert "broken_import" in finding_types
    assert "orphaned_check" in finding_types
    assert "route_drift" in finding_types
    assert "orphaned_test" in finding_types

    # Specific assertions
    broken_imports = [f for f in findings if f["type"] == "broken_import"]
    assert len(broken_imports) == 1
    assert broken_imports[0]["import"] == "backend.core.core.transformer"
    assert broken_imports[0]["suggestion"] == "backend.planes.compute.transformer"

    orphaned_checks = [f for f in findings if f["type"] == "orphaned_check"]
    assert len(orphaned_checks) == 1
    assert orphaned_checks[0]["metadata"]["missing_file"] == "tests/test_missing.py"

    route_drifts = [f for f in findings if f["type"] == "route_drift"]
    assert len(route_drifts) == 1
    assert route_drifts[0]["metadata"]["route"] == "GET /api/v1/drifted-route"

    orphaned_tests = [f for f in findings if f["type"] == "orphaned_test"]
    assert len(orphaned_tests) == 1
    assert orphaned_tests[0]["file"] == "tests/test_orphaned.py"


@pytest.mark.anyio
async def test_scan_repository_hygiene_tool(tmp_path):
    from mcp_server.server import scan_repository_hygiene

    agents_dir = tmp_path / ".agents"
    agents_dir.mkdir()
    
    # Write empty BUSINESS_LOGIC.yaml to prevent file read errors
    with open(agents_dir / "BUSINESS_LOGIC.yaml", "w", encoding="utf-8") as f:
        f.write("version: 1.0.0\nconcepts:\n  - title: Dummy\n    tests: []\n")

    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()

    # Create one orphaned test
    with open(tests_dir / "test_orphaned.py", "w", encoding="utf-8") as f:
        f.write("def test(): pass\n")

    # Run mcp tool scan_repository_hygiene
    res_str = await scan_repository_hygiene(workspace=str(tmp_path))
    res = json.loads(res_str)

    assert "Hygiene scan completed" in res["summary"]
    data = res["data"]
    assert data["summary"]["findings_total"] == 1
    assert data["findings"][0]["type"] == "orphaned_test"


def test_build_summary_hygiene_integration(tmp_path):
    from unittest.mock import patch
    from dashboard.summary import build_summary

    # Mock get_active_repo_root to return our temporary path
    with patch("dashboard.summary.get_active_repo_root", return_value=tmp_path), \
         patch("dashboard.summary.get_telemetry_logs", return_value=[]), \
         patch("dashboard.summary.load_outcomes", return_value=([], {})):
         
         # Write empty BUSINESS_LOGIC.yaml to prevent file read errors
         agents_dir = tmp_path / ".agents"
         agents_dir.mkdir()
         with open(agents_dir / "BUSINESS_LOGIC.yaml", "w", encoding="utf-8") as f:
             f.write("version: 1.0.0\nconcepts:\n  - title: Dummy\n    tests: []\n")

         tests_dir = tmp_path / "tests"
         tests_dir.mkdir()
         
         # Create one orphaned test
         with open(tests_dir / "test_orphaned.py", "w", encoding="utf-8") as f:
             f.write("def test(): pass\n")
         
         summary = build_summary(range_name="all_time")
         
         # Verify it added hygiene data
         assert "hygiene" in summary
         assert summary["hygiene"]["summary"]["findings_total"] == 1
         assert summary["hygiene"]["findings"][0]["type"] == "orphaned_test"
         
         # Verify it appended hygiene warnings
         warnings = summary.get("warnings", [])
         has_hygiene_warning = any("HYGIENE: [ORPHANED_TEST]" in w for w in warnings)
         assert has_hygiene_warning is True
