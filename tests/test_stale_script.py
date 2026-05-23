import os
import shutil
import pytest
from pathlib import Path
from unittest.mock import patch, MagicMock
from mcp_server.stale_script_expert import StaleScriptExpert
from dashboard.summary import build_summary

def test_stale_script_expert_scanning(tmp_path):
    # Set up mock workspace
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()

    # 1. Script with legacy db reference
    legacy_script = scripts_dir / "legacy_seed.py"
    legacy_script.write_text("""
import asyncpg
# Should trigger legacy_db_table_reference
query = "SELECT * FROM historical_candles"
""", encoding="utf-8")

    # 2. Script with deprecated import
    dep_script = scripts_dir / "dep_import.py"
    dep_script.write_text("""
# Should trigger deprecated_import_pattern
from backend.db.database import get_db
""", encoding="utf-8")

    # 3. Script with TestClient + asyncpg
    loop_collision_script = scripts_dir / "test_collision.py"
    loop_collision_script.write_text("""
from fastapi.testclient import TestClient
import asyncpg
import asyncio

def test_loop():
    client = TestClient(app)
    # Should trigger in_process_test_loop_collision
    asyncio.run(some_func())
""", encoding="utf-8")

    # 4. Clean, valid script
    clean_script = scripts_dir / "clean_worker.py"
    clean_script.write_text("""
import sys
print("A perfectly clean script")
""", encoding="utf-8")

    expert = StaleScriptExpert(str(tmp_path))
    warnings = expert.scan_scripts()

    assert len(warnings) == 5

    warning_types = {w.rule_id for w in warnings}
    assert "legacy_db_table_reference" in warning_types
    assert "deprecated_import_pattern" in warning_types
    assert "in_process_test_loop_collision" in warning_types

    # Verify that clean_worker.py triggered nothing
    for w in warnings:
        assert "clean_worker.py" not in w.filepath


@pytest.mark.anyio
async def test_scan_stale_scripts_tool(tmp_path):
    from mcp_server.server import scan_stale_scripts
    
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    
    stale_script = scripts_dir / "stale.py"
    stale_script.write_text("select * from historical_candles", encoding="utf-8")
    
    # Run mcp tool scan_stale_scripts
    res_str = await scan_stale_scripts(workspace=str(tmp_path))
    import json
    res = json.loads(res_str)
    
    assert "stale script/test warnings found" in res["summary"]
    data = res["data"]
    assert len(data) == 1
    assert data[0]["rule_id"] == "legacy_db_table_reference"


def test_build_summary_passive_scan_integration(tmp_path):
    # Mock get_active_repo_root to return our temporary path
    with patch("dashboard.summary.get_active_repo_root", return_value=tmp_path), \
         patch("dashboard.summary.get_telemetry_logs", return_value=[]), \
         patch("dashboard.summary.load_outcomes", return_value=([], {})):
         
         # Write a stale script in temporary workspace root
         scripts_dir = tmp_path / "scripts"
         scripts_dir.mkdir()
         stale_script = scripts_dir / "stale.py"
         stale_script.write_text("select * from historical_candles", encoding="utf-8")
         
         summary = build_summary(range_name="all_time")
         
         # Assert that stale_script_alerts contains the scanned alert
         alerts = summary.get("stale_script_alerts", [])
         assert len(alerts) == 1
         assert alerts[0]["rule_id"] == "legacy_db_table_reference"
         
         # Verify it added warnings
         warnings = summary.get("warnings", [])
         has_stale_warning = any("STALE SCRIPTS" in w for w in warnings)
         assert has_stale_warning is True


def test_stale_script_expert_suppression(tmp_path):
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()

    # 1. Test line-level suppression
    line_sup_script = scripts_dir / "line_sup.py"
    line_sup_script.write_text("""
# This line should not trigger because of line ignore
query = "SELECT * FROM historical_candles"  # pi-lite: ignore legacy_db_table_reference
# This line should trigger
query2 = "SELECT * FROM historical_candles"
""", encoding="utf-8")

    # 2. Test file-level suppression
    file_sup_script = scripts_dir / "file_sup.py"
    file_sup_script.write_text("""
# pi-lite: ignore-file legacy_db_table_reference
query = "SELECT * FROM historical_candles"
from backend.db.database import get_db
""", encoding="utf-8")

    # 3. Test absolute file ignore
    all_sup_script = scripts_dir / "all_sup.py"
    all_sup_script.write_text("""
# pi-lite: ignore-file
query = "SELECT * FROM historical_candles"
from backend.db.database import get_db
""", encoding="utf-8")

    expert = StaleScriptExpert(str(tmp_path))
    warnings = expert.scan_scripts()

    # Verify that:
    # - line_sup.py triggers only 1 warning (query2)
    # - file_sup.py triggers only deprecated_import_pattern (legacy_db_table_reference is ignored)
    # - all_sup.py triggers 0 warnings
    
    line_sup_warnings = [w for w in warnings if "line_sup.py" in w.filepath]
    assert len(line_sup_warnings) == 1
    assert line_sup_warnings[0].line_number == 5

    file_sup_warnings = [w for w in warnings if "file_sup.py" in w.filepath]
    assert len(file_sup_warnings) == 1
    assert file_sup_warnings[0].rule_id == "deprecated_import_pattern"

    all_sup_warnings = [w for w in warnings if "all_sup.py" in w.filepath]
    assert len(all_sup_warnings) == 0

