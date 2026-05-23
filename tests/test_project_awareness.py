import os
import pytest
from pathlib import Path
from unittest.mock import patch, MagicMock
from mcp_server.project_registry import ProjectRegistry
from dashboard.summary import load_all_agent_feedback, build_summary

def test_project_registry_multi_repo_load(tmp_path):
    # Create two mock repos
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
    engine-repo:
      path: {engine_repo}
      role: telemetry-engine
""", encoding="utf-8")

    with patch.dict(os.environ, {"PI_LITE_PROJECT_CONFIG": str(config_file)}):
        registry = ProjectRegistry(workspace_root=tmp_path)
    
    assert registry.is_multi_repo is True
    assert registry.project_name == "test-project"
    assert registry.primary_repo == "app-repo"
    assert "app-repo" in registry.repos
    assert "engine-repo" in registry.repos
    assert registry.repos["app-repo"]["role"] == "application"
    assert registry.repos["engine-repo"]["role"] == "telemetry-engine"


def test_project_registry_single_repo_fallback(tmp_path):
    # No config file is present in tmp_path
    registry = ProjectRegistry(workspace_root=tmp_path)
    
    assert registry.is_multi_repo is False
    assert registry.project_name == tmp_path.name
    assert registry.primary_repo == tmp_path.name
    assert tmp_path.name in registry.repos
    assert registry.repos[tmp_path.name]["path"] == tmp_path


def test_feedback_aggregation_multi_repo(tmp_path):
    # Set up mock repos
    app_repo = tmp_path / "app-repo"
    app_repo.mkdir()
    engine_repo = tmp_path / "engine-repo"
    engine_repo.mkdir()

    # App repo feedback file (Table format)
    app_agents = app_repo / ".agents"
    app_agents.mkdir()
    app_feedback = app_agents / "PI_FEEDBACK.md"
    app_feedback.write_text("""
# PI Agent Feedback Checklists

| Date | Agent | Limitation / Issue Found | Context (File/Task) | Suggested Optimization |
| :--- | :--- | :--- | :--- | :--- |
| 2026-05-23 | antigravity | App Repo Bug | test-task | requires optimize |
""", encoding="utf-8")

    # Engine repo experience log file (Section format)
    engine_docs = engine_repo / "docs" / "experience"
    engine_docs.mkdir(parents=True)
    engine_feedback = engine_docs / "agent-feedback-log.md"
    engine_feedback.write_text("""
# Agent Experience & Feedback Log

## 2026-05-23 — option-chain-app — Engine Repo Leak
**Category**: memory
**Severity**: high
**Status**: open
**Source**: pi_lite
**Summary**: Engine Repo Leak
**Suggestion**: requires leak fix
""", encoding="utf-8")

    # Configure multi-repo project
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

    # Mock ProjectRegistry instantiating in summary.py
    with patch.dict(os.environ, {"PI_LITE_PROJECT_CONFIG": str(config_file)}):
        mock_registry = ProjectRegistry(workspace_root=tmp_path)
    
    with patch("mcp_server.project_registry.ProjectRegistry", return_value=mock_registry):
        feedback = load_all_agent_feedback(str(tmp_path))
        
        assert feedback["total_count"] == 2
        assert len(feedback["all_entries"]) == 2
        
        # Verify repo_id and role tags
        entries_dict = {e["title"]: e for e in feedback["all_entries"]}
        
        assert "Workspace Limitation: App Repo Bug..." in entries_dict
        assert entries_dict["Workspace Limitation: App Repo Bug..."]["repo_id"] == "app-repo"
        assert entries_dict["Workspace Limitation: App Repo Bug..."]["repo_role"] == "application"
        
        assert "Engine Repo Leak" in entries_dict
        assert entries_dict["Engine Repo Leak"]["repo_id"] == "pi_lite"
        assert entries_dict["Engine Repo Leak"]["repo_role"] == "telemetry-engine"


def test_build_summary_multi_repo(tmp_path):
    # Set up mock repos
    app_repo = tmp_path / "app-repo"
    app_repo.mkdir()
    engine_repo = tmp_path / "engine-repo"
    engine_repo.mkdir()

    # App repo stale script
    app_scripts = app_repo / "scripts"
    app_scripts.mkdir()
    app_stale = app_scripts / "test_app_stale.py"
    app_stale.write_text("select * from historical_candles", encoding="utf-8")

    # Engine repo stale script
    engine_scripts = engine_repo / "scripts"
    engine_scripts.mkdir()
    engine_stale = engine_scripts / "test_engine_stale.py"
    engine_stale.write_text("from backend.db.database import get_db", encoding="utf-8")

    # Configure multi-repo project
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
    engine-repo:
      path: {engine_repo}
      role: telemetry-engine
""", encoding="utf-8")

    with patch.dict(os.environ, {"PI_LITE_PROJECT_CONFIG": str(config_file)}):
        mock_registry = ProjectRegistry(workspace_root=tmp_path)

    with patch("dashboard.summary.get_active_repo_root", return_value=tmp_path), \
         patch("mcp_server.project_registry.ProjectRegistry", return_value=mock_registry), \
         patch("dashboard.summary.get_telemetry_logs", return_value=[]), \
         patch("dashboard.summary.load_outcomes", return_value=([], {})):
         
         summary = build_summary(range_name="all_time")
         
         # Verify stale script alerts are aggregated across repos and tagged
         alerts = summary.get("stale_script_alerts", [])
         assert len(alerts) == 2
         
         alert_repos = {a["repo_id"] for a in alerts}
         assert "app-repo" in alert_repos
         assert "engine-repo" in alert_repos

         # Verify project metadata counts in response
         project_meta = summary.get("project", {})
         assert project_meta.get("is_multi_repo") is True
         assert project_meta.get("per_repo_stale_counts", {}).get("app-repo") == 1
         assert project_meta.get("per_repo_stale_counts", {}).get("engine-repo") == 1
