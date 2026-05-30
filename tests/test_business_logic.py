import os
import yaml
import pytest
from unittest.mock import AsyncMock, patch

from mcp_server.business_logic_registry import BusinessLogicRegistry
from mcp_server.server import inspect_file, analyze_impact

@pytest.fixture
def temp_workspace(tmp_path):
    # Set up a mock project workspace
    workspace = tmp_path / "my_project"
    workspace.mkdir()
    
    # Create subdirs
    pi_lite_dir = workspace / ".pi_lite"
    pi_lite_dir.mkdir()
    
    # Create some dummy project files
    backend_dir = workspace / "backend"
    backend_dir.mkdir()
    mps_file = backend_dir / "mps.py"
    mps_file.write_text("def test(): pass")
    
    # Create a basic openapi.json
    openapi = {
        "paths": {
            "/api/v1/mps": {
                "get": {
                    "responses": {}
                }
            }
        }
    }
    openapi_file = backend_dir / "openapi.json"
    with open(openapi_file, "w") as f:
        import json
        json.dump(openapi, f)
        
    return workspace

def test_valid_registry_loads(temp_workspace):
    yaml_content = {
        "version": "1.0.0",
        "project": "test_app",
        "concepts": [
            {
                "title": "MPS Detection",
                "status": "active",
                "risk": "high",
                "description": "Calculates Market Pressure Shift",
                "files": ["backend/mps.py"],
                "routes": ["GET /api/v1/mps"],
                "schemas": ["MpsShift"],
                "invariants": ["CE/PE balance"],
                "required_checks": ["pytest backend/mps.py"],
                "failure_modes": ["div by zero"],
                "related_concepts": ["Greeks"]
            }
        ]
    }
    
    config_path = temp_workspace / ".pi_lite" / "business_logic.yaml"
    with open(config_path, "w") as f:
        yaml.dump(yaml_content, f)
        
    registry = BusinessLogicRegistry(str(temp_workspace))
    assert registry.version == "1.0.0"
    assert registry.project == "test_app"
    assert len(registry.concepts) == 1
    
    concept = registry.concepts[0]
    assert concept["title"] == "MPS Detection"
    assert concept["risk"] == "high"
    assert concept["status"] == "active"
    assert concept["files"] == ["backend/mps.py"]
    assert concept["routes"] == ["GET /api/v1/mps"]

def test_invalid_registry_fails_gracefully(temp_workspace):
    # Write invalid/malformed YAML
    config_path = temp_workspace / ".pi_lite" / "business_logic.yaml"
    config_path.write_text("invalid_yaml: [ : unmatched brackets")
    
    # Should not raise exception
    registry = BusinessLogicRegistry(str(temp_workspace))
    assert registry.concepts == []
    
    # Check scan_business_logic works on empty registry
    res = registry.scan_business_logic()
    assert res["concepts"] == []
    assert res["warnings"] == []

def test_file_to_concept_mapping(temp_workspace):
    yaml_content = {
        "concepts": {
            "MPS": {
                "title": "MPS Detection",
                "files": ["backend/mps.py", "backend/planes/compute/workers/fetcher.py"]
            }
        }
    }
    config_path = temp_workspace / ".pi_lite" / "business_logic.yaml"
    with open(config_path, "w") as f:
        yaml.dump(yaml_content, f)
        
    registry = BusinessLogicRegistry(str(temp_workspace))
    
    # Test exact match
    affected = registry.get_affected_concepts("backend/mps.py")
    assert len(affected) == 1
    assert affected[0]["title"] == "MPS Detection"
    
    # Test absolute path resolution match
    abs_path = os.path.join(temp_workspace, "backend", "mps.py")
    affected_abs = registry.get_affected_concepts(abs_path)
    assert len(affected_abs) == 1
    
    # Test partial/suffix match
    affected_suffix = registry.get_affected_concepts("fetcher.py")
    assert len(affected_suffix) == 1
    
    # Test non-matching file
    affected_none = registry.get_affected_concepts("non_existent.py")
    assert len(affected_none) == 0

def test_route_to_concept_mapping(temp_workspace):
    yaml_content = {
        "concepts": [
            {
                "title": "MPS Route",
                "routes": ["GET /api/v1/mps", "/api/v1/other"]
            }
        ]
    }
    config_path = temp_workspace / ".pi_lite" / "business_logic.yaml"
    with open(config_path, "w") as f:
        yaml.dump(yaml_content, f)
        
    registry = BusinessLogicRegistry(str(temp_workspace))
    res = registry.scan_business_logic()
    
    # GET /api/v1/mps is in openapi.json (staged in temp_workspace), so no warning for it
    # /api/v1/other is NOT in openapi.json, so it should trigger a warning
    warnings = res["warnings"]
    assert any("mapped route missing from OpenAPI: '/api/v1/other'" in w for w in warnings)
    assert not any("GET /api/v1/mps" in w for w in warnings)

def test_missing_file_warning(temp_workspace):
    yaml_content = {
        "concepts": [
            {
                "title": "Missing File Concept",
                "files": ["backend/nonexistent.py"]
            }
        ]
    }
    config_path = temp_workspace / ".pi_lite" / "business_logic.yaml"
    with open(config_path, "w") as f:
        yaml.dump(yaml_content, f)
        
    registry = BusinessLogicRegistry(str(temp_workspace))
    res = registry.scan_business_logic()
    assert any("mapped file missing: 'backend/nonexistent.py'" in w for w in res["warnings"])

@pytest.mark.asyncio
async def test_inspect_file_concept_output(temp_workspace):
    yaml_content = {
        "concepts": [
            {
                "title": "MPS Detection",
                "files": ["backend/mps.py"]
            }
        ]
    }
    config_path = temp_workspace / ".pi_lite" / "business_logic.yaml"
    with open(config_path, "w") as f:
        yaml.dump(yaml_content, f)
        
    with patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_call:
        mock_call.return_value = {"file": "backend/mps.py", "symbols": [], "outgoing_calls": []}
        
        # Call inspect_file
        import json
        res_str = await inspect_file("backend/mps.py", workspace=str(temp_workspace))
        res = json.loads(res_str)
        
        assert "affected_business_concepts" in res["data"]
        assert len(res["data"]["affected_business_concepts"]) == 1
        assert res["data"]["affected_business_concepts"][0]["title"] == "MPS Detection"

@pytest.mark.asyncio
async def test_analyze_impact_concept_output(temp_workspace):
    yaml_content = {
        "concepts": [
            {
                "title": "MPS Detection",
                "files": ["backend/mps.py"]
            }
        ]
    }
    config_path = temp_workspace / ".pi_lite" / "business_logic.yaml"
    with open(config_path, "w") as f:
        yaml.dump(yaml_content, f)
        
    with patch("mcp_server.server.rpc.call", new_callable=AsyncMock) as mock_call:
        mock_call.return_value = {
            "symbol_id": "test_symbol",
            "risk_score": 0.5,
            "impacted_nodes": [
                {"symbol": "test_symbol", "file_path": "backend/mps.py", "distance": 1, "weight": 1.0}
            ]
        }
        
        # Call analyze_impact
        import json
        res_str = await analyze_impact("test_symbol", workspace=str(temp_workspace))
        res = json.loads(res_str)
        
        assert "affected_business_concepts" in res["data"]
        assert len(res["data"]["affected_business_concepts"]) == 1
        assert res["data"]["affected_business_concepts"][0]["title"] == "MPS Detection"

def test_no_registry_fallback_preserves_behavior(temp_workspace):
    # No yaml file is written
    registry = BusinessLogicRegistry(str(temp_workspace))
    assert registry.concepts == []
    assert registry.scan_business_logic()["concepts"] == []
    assert registry.scan_business_logic()["warnings"] == []

def test_governance_fields_and_validation(temp_workspace):
    yaml_content = {
        "concepts": [
            {
                "title": "Gov Concept",
                "owner": "backend",
                "maturity": "stable",
                "last_reviewed": "2026-05-10",
                "telemetry_required": True,
                "concept_tags": ["compute", "greeks"],
                "files": ["backend/mps.py"]
            },
            {
                "title": "Invalid Gov Concept",
                "owner": "invalid_owner",
                "maturity": "invalid_maturity",
                "last_reviewed": "invalid_date",
                "files": ["backend/mps.py"]
            }
        ]
    }
    config_path = temp_workspace / ".pi_lite" / "business_logic.yaml"
    with open(config_path, "w") as f:
        yaml.dump(yaml_content, f)
        
    registry = BusinessLogicRegistry(str(temp_workspace))
    assert len(registry.concepts) == 2
    c1 = registry.concepts[0]
    assert c1["owner"] == "backend"
    assert c1["maturity"] == "stable"
    assert c1["last_reviewed"] == "2026-05-10"
    assert c1["telemetry_required"] is True
    assert c1["concept_tags"] == ["compute", "greeks"]
    
    res = registry.scan_business_logic()
    warnings = res["warnings"]
    
    # Ownership and maturity validation warnings
    assert any("ownership validation warning: owner 'invalid_owner'" in w for w in warnings)
    assert any("governance warning: maturity 'invalid_maturity'" in w for w in warnings)
    
    # Stale last_reviewed validation warning
    assert any("governance: concept 'Invalid Gov Concept' review is stale" in w for w in warnings)

def test_registry_health_engine(temp_workspace):
    # Setup files: total critical files in temp_workspace: backend/mps.py + frontend/lib/main.dart
    frontend_dir = temp_workspace / "frontend" / "lib"
    frontend_dir.mkdir(parents=True)
    main_dart = frontend_dir / "main.dart"
    main_dart.write_text("void main() {}")
    
    yaml_content = {
        "concepts": [
            {
                "title": "MPS Detection",
                "owner": "backend",
                "maturity": "stable",
                "last_reviewed": "2026-05-10",
                "files": ["backend/mps.py"]
            },
            {
                "title": "Orphan Concept",
                "owner": "shared",
                "maturity": "experimental",
                "last_reviewed": "2026-05-20",
                "files": []
            }
        ]
    }
    config_path = temp_workspace / ".pi_lite" / "business_logic.yaml"
    with open(config_path, "w") as f:
        yaml.dump(yaml_content, f)
        
    registry = BusinessLogicRegistry(str(temp_workspace))
    res = registry.scan_business_logic()
    health = res["health"]
    
    # Assert coverage
    # Total critical files: backend/mps.py, frontend/lib/main.dart (2 files)
    # Mapped: backend/mps.py (1 file)
    # Coverage: 50.0%
    assert health["coverage"]["percentage"] == 50.0
    assert health["coverage"]["total_critical_files"] == 2
    assert health["coverage"]["mapped_critical_files"] == 1
    assert "frontend/lib/main.dart" in health["coverage"]["unmapped_critical_files"]
    
    # Assert stale/orphan
    assert "Orphan Concept" in health["orphan_concepts"]
    assert any("dead concept detection: concept 'Orphan Concept'" in w for w in res["warnings"])


def test_drift_classification_states(temp_workspace):
    # Setup standard active concept mapping backend/mps.py
    yaml_content = {
        "version": "1.0.0",
        "project": "test_app",
        "concepts": [
            {
                "title": "MPS Detection",
                "owner": "backend",
                "maturity": "stable",
                "last_reviewed": "2026-05-10",
                "files": ["backend/mps.py"]
            }
        ]
    }
    config_path = temp_workspace / ".pi_lite" / "business_logic.yaml"
    with open(config_path, "w") as f:
        yaml.dump(yaml_content, f)
        
    registry = BusinessLogicRegistry(str(temp_workspace))
    
    # 1. Clean Tree Test
    with patch.object(registry, "get_git_status_classification") as mock_status, \
         patch.object(registry, "get_unpushed_committed_files") as mock_committed:
         
        mock_status.return_value = {"all": [], "staged": [], "unstaged": [], "untracked": []}
        mock_committed.return_value = []
        
        res = registry.scan_business_logic()
        assert res["drift_state"]["state"] == "clean"
        assert res["drift_state"]["severity"] == "info"
        assert res["warnings"] == []
        
    # 2. Unstaged Edit Test (Workspace WIP)
    # Changed file backend/mps.py is in unstaged edits
    with patch.object(registry, "get_git_status_classification") as mock_status, \
         patch.object(registry, "get_unpushed_committed_files") as mock_committed:
         
        mock_status.return_value = {
            "all": ["backend/mps.py"],
            "staged": [],
            "unstaged": ["backend/mps.py"],
            "untracked": []
        }
        mock_committed.return_value = []
        
        res = registry.scan_business_logic()
        assert res["drift_state"]["state"] == "workspace_wip"
        assert res["drift_state"]["severity"] == "info"
        # Untouched drift warning is suppressed for unstaged changes
        assert not any("drift warning" in w for w in res["warnings"])
        
    # 3. Staged Unmapped File Test (Drift)
    # Staged critical file backend/new_feature.py is not mapped to any concept
    with patch.object(registry, "get_git_status_classification") as mock_status, \
         patch.object(registry, "get_unpushed_committed_files") as mock_committed:
         
        mock_status.return_value = {
            "all": ["backend/new_feature.py"],
            "staged": ["backend/new_feature.py"],
            "unstaged": [],
            "untracked": []
        }
        mock_committed.return_value = []
        
        res = registry.scan_business_logic()
        assert res["drift_state"]["state"] == "drift"
        assert res["drift_state"]["severity"] == "warning"
        # Severe warning raised for staged unmapped file
        assert any("changed critical file not mapped to any concept" in w for w in res["warnings"])


def test_get_git_status_classification_porcelain(temp_workspace):
    registry = BusinessLogicRegistry(str(temp_workspace))
    
    porcelain_output = (
        "A  staged_file.py\n"          # staged (idx="A", wt=" ")
        " M unstaged_file.py\n"        # unstaged (idx=" ", wt="M")
        "?? untracked_file.py\n"       # untracked (idx="?", wt="?")
        "MM both_staged_unstaged.py\n" # staged + unstaged (idx="M", wt="M")
    )
    
    class MockCompletedProcess:
        def __init__(self, stdout, returncode=0):
            self.stdout = stdout
            self.returncode = returncode
            self.stderr = ""
            
    with patch("subprocess.run") as mock_run:
        mock_run.return_value = MockCompletedProcess(porcelain_output)
        
        result = registry.get_git_status_classification()
        
        assert "staged_file.py" in result["staged"]
        assert "staged_file.py" not in result["unstaged"]
        
        assert "unstaged_file.py" in result["unstaged"]
        assert "unstaged_file.py" not in result["staged"]
        
        assert "untracked_file.py" in result["untracked"]
        assert "untracked_file.py" in result["unstaged"]
        assert "untracked_file.py" not in result["staged"]
        
        assert "both_staged_unstaged.py" in result["staged"]
        assert "both_staged_unstaged.py" in result["unstaged"]
        
        assert set(result["all"]) == {
            "staged_file.py",
            "unstaged_file.py",
            "untracked_file.py",
            "both_staged_unstaged.py"
        }


def test_get_unpushed_committed_files_dynamic_upstream(temp_workspace):
    registry = BusinessLogicRegistry(str(temp_workspace))
    
    class MockCompletedProcess:
        def __init__(self, stdout, returncode=0):
            self.stdout = stdout
            self.returncode = returncode
            self.stderr = ""
            
    def side_effect(args, **kwargs):
        if "rev-parse" in args and "@{u}" in args:
            return MockCompletedProcess("origin/feature-branch\n", returncode=0)
        elif "diff" in args and "origin/feature-branch..HEAD" in args:
            return MockCompletedProcess("file1.py\nfile2.py\n", returncode=0)
        return MockCompletedProcess("", returncode=1)
        
    with patch("subprocess.run", side_effect=side_effect) as mock_run:
        result = registry.get_unpushed_committed_files()
        assert result == ["file1.py", "file2.py"]
        # Ensure it attempted to get @{u}
        mock_run.assert_any_call(
            ["git", "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"],
            cwd=str(temp_workspace),
            capture_output=True,
            text=True
        )


def test_get_unpushed_committed_files_origin_main_fallback(temp_workspace):
    registry = BusinessLogicRegistry(str(temp_workspace))
    
    class MockCompletedProcess:
        def __init__(self, stdout, returncode=0):
            self.stdout = stdout
            self.returncode = returncode
            self.stderr = ""
            
    def side_effect(args, **kwargs):
        if "rev-parse" in args and "@{u}" in args:
            # upstream not configured
            return MockCompletedProcess("", returncode=128)
        elif "rev-parse" in args and "origin/main" in args:
            # origin/main exists
            return MockCompletedProcess("origin/main\n", returncode=0)
        elif "diff" in args and "origin/main..HEAD" in args:
            return MockCompletedProcess("file3.py\n", returncode=0)
        return MockCompletedProcess("", returncode=1)
        
    with patch("subprocess.run", side_effect=side_effect) as mock_run:
        result = registry.get_unpushed_committed_files()
        assert result == ["file3.py"]


def test_get_unpushed_committed_files_no_upstream_safe(temp_workspace):
    registry = BusinessLogicRegistry(str(temp_workspace))
    
    class MockCompletedProcess:
        def __init__(self, stdout, returncode=0):
            self.stdout = stdout
            self.returncode = returncode
            self.stderr = ""
            
    def side_effect(args, **kwargs):
        # both rev-parse calls fail (no upstream, no origin/main)
        return MockCompletedProcess("", returncode=128)
        
    with patch("subprocess.run", side_effect=side_effect) as mock_run:
        result = registry.get_unpushed_committed_files()
        assert result == []


def test_scan_business_logic_routes_present(temp_workspace):
    yaml_content = {
        "version": "1.0.0",
        "project": "test_app",
        "concepts": [
            {
                "title": "Concept A",
                "status": "active",
                "risk": "medium",
                "description": "Concept A description",
                "files": ["backend/mps.py"],
                "routes": ["GET /api/v1/a"],
                "schemas": [],
                "invariants": [],
                "required_checks": [],
                "failure_modes": [],
                "last_reviewed": "2026-05-23",
                "telemetry_required": False,
                "maturity": "stable",
                "owner": "backend"
            },
            {
                "title": "Concept B",
                "status": "active",
                "risk": "low",
                "description": "Concept B description",
                "files": ["backend/mps.py"],
                "routes": ["POST /api/v1/b"],
                "schemas": [],
                "invariants": [],
                "required_checks": [],
                "failure_modes": [],
                "last_reviewed": "2026-05-23",
                "telemetry_required": False,
                "maturity": "stable",
                "owner": "backend"
            }
        ]
    }
    config_path = temp_workspace / ".pi_lite" / "business_logic.yaml"
    with open(config_path, "w") as f:
        yaml.dump(yaml_content, f)
        
    registry = BusinessLogicRegistry(str(temp_workspace))
    
    with patch.object(registry, "get_openapi_routes") as mock_openapi, \
         patch.object(registry, "get_git_status_classification") as mock_status, \
         patch.object(registry, "get_unpushed_committed_files") as mock_committed:
         
        mock_openapi.return_value = {"GET /api/v1/a", "POST /api/v1/b"}
        mock_status.return_value = {"all": [], "staged": [], "unstaged": [], "untracked": []}
        mock_committed.return_value = []
        
        res = registry.scan_business_logic()
        
        assert res["health"]["drift"]["missing_routes_count"] == 0
        assert not any("mapped route missing from OpenAPI" in w for w in res["warnings"])


def test_scan_business_logic_route_absent(temp_workspace):
    yaml_content = {
        "version": "1.0.0",
        "project": "test_app",
        "concepts": [
            {
                "title": "Concept A",
                "status": "active",
                "risk": "medium",
                "description": "Concept A description",
                "files": ["backend/mps.py"],
                "routes": ["GET /api/v1/a"],
                "schemas": [],
                "invariants": [],
                "required_checks": [],
                "failure_modes": [],
                "last_reviewed": "2026-05-23",
                "telemetry_required": False,
                "maturity": "stable",
                "owner": "backend"
            }
        ]
    }
    config_path = temp_workspace / ".pi_lite" / "business_logic.yaml"
    with open(config_path, "w") as f:
        yaml.dump(yaml_content, f)
        
    registry = BusinessLogicRegistry(str(temp_workspace))
    
    with patch.object(registry, "get_openapi_routes") as mock_openapi, \
         patch.object(registry, "get_git_status_classification") as mock_status, \
         patch.object(registry, "get_unpushed_committed_files") as mock_committed:
         
        # Mapped GET /api/v1/a is absent, only POST /api/v1/b is present
        mock_openapi.return_value = {"POST /api/v1/b"}
        mock_status.return_value = {"all": [], "staged": [], "unstaged": [], "untracked": []}
        mock_committed.return_value = []
        
        res = registry.scan_business_logic()
        
        assert res["health"]["drift"]["missing_routes_count"] == 1
        assert any("mapped route missing from OpenAPI: 'GET /api/v1/a' in concept 'Concept A'" in w for w in res["warnings"])




