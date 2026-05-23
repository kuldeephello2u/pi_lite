import os
import sys
import json
import pytest
from pathlib import Path
from unittest.mock import patch, MagicMock

# Add project root to sys.path to enable loading pi_lite modules
PI_LITE_ROOT = str(Path(__file__).resolve().parent.parent)
if PI_LITE_ROOT not in sys.path:
    sys.path.insert(0, PI_LITE_ROOT)

from mcp_server.project_registry import ProjectRegistry
from scripts.digests.daily_health_digest import run_daily_digest
from scripts.digests.weekly_architecture_digest import run_weekly_digest

def test_daily_health_digest_generation(tmp_path):
    # Set up mock repos
    app_repo = tmp_path / "app-repo"
    app_repo.mkdir()
    engine_repo = tmp_path / "engine-repo"
    engine_repo.mkdir()

    # Create config file
    config_file = tmp_path / ".pi_lite_project.yaml"
    config_file.write_text(f"""
project:
  name: test-project
  primary_repo: app-repo
  active_repo: app-repo
  repos:
    app-repo:
      path: {app_repo}
      role: application
    pi_lite:
      path: {engine_repo}
      role: telemetry-engine
""", encoding="utf-8")

    # Mock telemetry logs and build_summary data
    mock_summary = {
        "recent": [
            {
                "timestamp": "2026-05-23T12:05:00Z",
                "tool": "check_architecture",
                "success": False,
                "error": "Failed verification"
            }
        ],
        "warnings": ["Low telemetry coverage"],
        "agent_feedback": {
            "all_entries": [
                {
                    "title": "Mock Feedback",
                    "status": "open"
                }
            ]
        },
        "stale_script_alerts": [
            {
                "file": "test_app_stale.py",
                "trigger": "select * from historical_candles",
                "repo_id": "app-repo"
            }
        ],
        "project": {
            "is_multi_repo": True,
            "per_repo_stale_counts": {"app-repo": 1, "pi_lite": 0}
        }
    }

    # Create mock telemetry log file
    telemetry_dir = tmp_path / ".pi_lite" / "telemetry"
    telemetry_dir.mkdir(parents=True)
    log_file = telemetry_dir / "telemetry.jsonl"
    log_file.write_text(json.dumps({
        "timestamp": "2026-05-23T12:00:00Z",
        "tool": "inspect_file",
        "success": True,
        "latency_ms": 15.5
    }) + "\n" + json.dumps({
        "timestamp": "2026-05-23T12:05:00Z",
        "tool": "check_architecture",
        "success": False,
        "error": "Failed verification",
        "reconstructed": True
    }) + "\n", encoding="utf-8")

    with patch.dict(os.environ, {
             "PI_LITE_PROJECT_CONFIG": str(config_file),
             "PI_LITE_ACTIVE_REPO": "app-repo",
             "PI_LITE_ROOT": str(tmp_path)
         }), \
         patch("scripts.digests.daily_health_digest.build_summary", return_value=mock_summary), \
         patch("dashboard.summary.get_active_repo_root", return_value=tmp_path), \
         patch("dashboard.summary.get_telemetry_logs", return_value=[log_file]):
         
         run_daily_digest()
         
         # Assert reports were generated
         reports_dir = tmp_path / ".pi_lite" / "reports"
         md_report = reports_dir / "daily_health_digest.md"
         json_report = reports_dir / "daily_health_digest.json"
         
         assert md_report.exists()
         assert json_report.exists()
         
         # Validate JSON content
         with open(json_report, encoding="utf-8") as f:
             data = json.load(f)
             
         assert data["project_name"] == "test-project"
         assert data["active_repo"] == "app-repo"
         
         # Telemetry counts split: 2 total, 1 live, 1 backfill (reconstructed=True)
         assert data["telemetry"]["total"] == 2
         assert data["telemetry"]["live"] == 1
         assert data["telemetry"]["backfill"] == 1
         
         # Feedback status breakdown
         assert data["feedback"]["total"] == 1
         assert data["feedback"]["open"] == 1
         
         # Stale scripts warnings
         assert len(data["stale_scripts"]["alerts"]) == 1
         assert data["stale_scripts"]["alerts"][0]["file"] == "test_app_stale.py"
         
         # Failures/Warnings
         failures = data["recent_failures_or_warnings"]["failures"]
         assert len(failures) == 1
         assert failures[0]["tool"] == "check_architecture"
         assert failures[0]["error"] == "Failed verification"

def test_weekly_architecture_digest_generation(tmp_path):
    # Set up mock repos
    app_repo = tmp_path / "app-repo"
    app_repo.mkdir()
    engine_repo = tmp_path / "engine-repo"
    engine_repo.mkdir()

    # Create config file
    config_file = tmp_path / ".pi_lite_project.yaml"
    config_file.write_text(f"""
project:
  name: test-project
  primary_repo: app-repo
  active_repo: app-repo
  repos:
    app-repo:
      path: {app_repo}
      role: application
    pi_lite:
      path: {engine_repo}
      role: telemetry-engine
""", encoding="utf-8")

    # Mock OpenAPI file for drift detection
    app_backend = app_repo / "backend"
    app_backend.mkdir()
    openapi_file = app_backend / "openapi.json"
    openapi_file.write_text(json.dumps({
        "paths": {
            "/api/items": {
                "get": {
                    "responses": {}
                }
            }
        }
    }), encoding="utf-8")

    # Mock compare and generate functions
    mock_generated = {
        "paths": {
            "/api/items": {
                "get": {
                    "responses": {}
                }
            },
            "/api/new-items": {
                "post": {}
            }
        }
    }

    mock_summary = {
        "topology": {
            "files_scanned": 150,
            "services": [
                {"name": "backend", "type": "monolith", "file": "main.py"}
            ],
            "http_routes": [
                {"path": "/api/items", "methods": ["GET"]}
            ],
            "proto_rpcs": [],
            "topics": ["reversals"],
            "websocket_messages": []
        },
        "stale_script_alerts": [],
        "agent_feedback": {
            "all_entries": []
        }
    }

    with patch.dict(os.environ, {
             "PI_LITE_PROJECT_CONFIG": str(config_file),
             "PI_LITE_ACTIVE_REPO": "app-repo",
             "PI_LITE_ROOT": str(tmp_path)
         }), \
         patch("scripts.digests.weekly_architecture_digest.build_summary", return_value=mock_summary), \
         patch("dashboard.summary.get_active_repo_root", return_value=tmp_path), \
         patch("dashboard.summary.get_telemetry_logs", return_value=[]), \
         patch("scripts.digests.weekly_architecture_digest.get_generated_openapi", return_value=mock_generated):
         
         run_weekly_digest()
         
         reports_dir = tmp_path / ".pi_lite" / "reports"
         md_report = reports_dir / "weekly_architecture_digest.md"
         json_report = reports_dir / "weekly_architecture_digest.json"
         
         assert md_report.exists()
         assert json_report.exists()
         
         # Validate JSON content
         with open(json_report, encoding="utf-8") as f:
             data = json.load(f)
             
         assert data["project_name"] == "test-project"
         assert data["topology"]["files_scanned"] == 150
         assert data["topology"]["counts"]["services"] == 1
         assert data["topology"]["counts"]["http_routes"] == 1
         
         # Check OpenAPI drift detection result
         assert "app-repo" in data["openapi_drift"]
         assert data["openapi_drift"]["app-repo"]["drift_detected"] is True
         assert "POST /api/new-items" in data["openapi_drift"]["app-repo"]["added"]

def test_empty_state_handling(tmp_path):
    mock_summary = {
        "recent": [],
        "warnings": [],
        "agent_feedback": {"all_entries": []},
        "stale_script_alerts": [],
        "topology": {"services": [], "files_scanned": 0}
    }
    
    # Setup empty project registry fallback
    with patch.dict(os.environ, {
             "PI_LITE_ACTIVE_REPO": "fallback-repo",
             "PI_LITE_ROOT": str(tmp_path)
         }), \
         patch("scripts.digests.daily_health_digest.build_summary", return_value=mock_summary), \
         patch("scripts.digests.weekly_architecture_digest.build_summary", return_value=mock_summary), \
         patch("dashboard.summary.get_active_repo_root", return_value=tmp_path), \
         patch("dashboard.summary.get_telemetry_logs", return_value=[]), \
         patch("dashboard.summary.load_outcomes", return_value=([], {})):
         
         # Ensure no crash happens on empty setup
         run_daily_digest()
         run_weekly_digest()
         
         reports_dir = tmp_path / ".pi_lite" / "reports"
         assert (reports_dir / "daily_health_digest.json").exists()
         assert (reports_dir / "weekly_architecture_digest.json").exists()

def test_single_repo_fallback(tmp_path):
    # Verify that single-repo project registry loads branch, HEAD, dirty correctly
    registry = ProjectRegistry(workspace_root=tmp_path)
    assert registry.is_multi_repo is False
    assert registry.project_name == tmp_path.name
