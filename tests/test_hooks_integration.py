import os
import subprocess
import tempfile
import shutil
import pytest
from pathlib import Path

# Resolve Pi-Lite repository paths
HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
PRE_EDIT_SCRIPT = REPO_ROOT / "scripts" / "hooks" / "antigravity_pre_edit.sh"
PRE_COMMIT_SCRIPT = REPO_ROOT / "scripts" / "hooks" / "antigravity_pre_commit.sh"
AFTER_TESTS_SCRIPT = REPO_ROOT / "scripts" / "hooks" / "antigravity_after_tests.sh"
FINISH_SCRIPT = REPO_ROOT / "scripts" / "hooks" / "antigravity_finish_summary.sh"

@pytest.fixture
def mock_workspace():
    """Create a temporary workspace that mirrors the required project folders."""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        
        # Create standard folders
        (tmp_path / "scripts").mkdir()
        (tmp_path / "backend").mkdir()
        (tmp_path / ".pi_lite").mkdir()
        
        # Copy check_architecture_invariants.py so the pre-commit script can find it
        # Actually we will set PI_LITE_HOME to the real REPO_ROOT in env
        yield tmp_path

def test_hooks_exit_zero_in_normal_mode(mock_workspace):
    """Verify that all hooks exit 0 by default when the substrate server is offline/unavailable."""
    env = os.environ.copy()
    env["PI_LITE_ROOT"] = str(mock_workspace)
    env["PI_LITE_SOCKET_PATH"] = str(mock_workspace / "nonexistent.sock") # Ensure socket is down

    # 1. Pre-edit
    proc = subprocess.run(
        ["bash", str(PRE_EDIT_SCRIPT)],
        env=env,
        capture_output=True,
        text=True
    )
    assert proc.returncode == 0
    assert "pre-edit telemetry scan" in proc.stdout

    # 2. Pre-commit
    proc = subprocess.run(
        ["bash", str(PRE_COMMIT_SCRIPT)],
        env=env,
        capture_output=True,
        text=True
    )
    assert proc.returncode == 0
    assert "passive codebase scan" in proc.stdout

    # 3. After-tests
    proc = subprocess.run(
        ["bash", str(AFTER_TESTS_SCRIPT), "--success", "true"],
        env=env,
        capture_output=True,
        text=True
    )
    assert proc.returncode == 0
    assert "Test run telemetry recorded" in proc.stdout

    # 4. Finish summary
    proc = subprocess.run(
        ["bash", str(FINISH_SCRIPT)],
        env=env,
        capture_output=True,
        text=True
    )
    assert proc.returncode == 0
    assert "Written summary report to" in proc.stdout

def test_strict_mode_failures(mock_workspace):
    """Verify that strict mode blocks execution when failures/warnings are active."""
    env = os.environ.copy()
    env["PI_LITE_ROOT"] = str(mock_workspace)
    env["PI_LITE_SOCKET_PATH"] = str(mock_workspace / "nonexistent.sock")
    env["PI_LITE_HOOK_STRICT"] = "true"

    # Inject a stale script pattern in the mock scripts directory
    stale_file = mock_workspace / "scripts" / "historical_data_sync.py"
    stale_file.write_text("db.query('SELECT * FROM historical_candles')")

    # Run Pre-Commit Hook (should exit 1 in strict mode due to stale script warn)
    proc = subprocess.run(
        ["bash", str(PRE_COMMIT_SCRIPT)],
        env=env,
        capture_output=True,
        text=True
    )
    assert proc.returncode == 1
    assert "STRICT MODE FAILURE" in proc.stdout
    assert "legacy_db_table_reference" in proc.stdout

def test_graceful_missing_server(mock_workspace):
    """Verify that when Pi-Lite server or CLI tools are completely missing, pre_edit doesn't crash."""
    env = os.environ.copy()
    env["PI_LITE_ROOT"] = str(mock_workspace)
    env["PI_LITE_SOCKET_PATH"] = str(mock_workspace / "down.sock")

    # Call with a file argument
    proc = subprocess.run(
        ["bash", str(PRE_EDIT_SCRIPT), "nonexistent_file.py"],
        env=env,
        capture_output=True,
        text=True
    )
    assert proc.returncode == 0
    assert "offline mode" in proc.stdout

def test_after_tests_success_parsing(mock_workspace):
    """Verify after-tests script accurately parses success vs failure flags."""
    env = os.environ.copy()
    env["PI_LITE_ROOT"] = str(mock_workspace)
    
    # Check manual --fail arg
    proc = subprocess.run(
        ["bash", str(AFTER_TESTS_SCRIPT), "--fail"],
        env=env,
        capture_output=True,
        text=True
    )
    assert proc.returncode == 0
    assert "Success: false" in proc.stdout

    # Check env var parsing
    env["PI_LITE_TEST_SUCCESS"] = "false"
    proc = subprocess.run(
        ["bash", str(AFTER_TESTS_SCRIPT)],
        env=env,
        capture_output=True,
        text=True
    )
    assert proc.returncode == 0
    assert "Success: false" in proc.stdout

def test_finish_summary_report_generation(mock_workspace):
    """Verify finish_summary script writes a fully structured markdown report."""
    env = os.environ.copy()
    env["PI_LITE_ROOT"] = str(mock_workspace)
    env["PI_LITE_SOCKET_PATH"] = str(mock_workspace / "down.sock")

    # Inject a stale script pattern to ensure it shows in final report
    stale_file = mock_workspace / "scripts" / "historical_sync.py"
    stale_file.write_text("import backend.db.database")

    proc = subprocess.run(
        ["bash", str(FINISH_SCRIPT)],
        env=env,
        capture_output=True,
        text=True
    )
    assert proc.returncode == 0

    report_file = mock_workspace / ".pi_lite" / "reports" / "latest_agent_summary.md"
    assert report_file.exists()

    report_content = report_file.read_text()
    assert "# 🏛 Pi-Lite Task Execution Summary" in report_content
    assert "Workspace Changes" in report_content
    assert "Stale Script & Test Loop Contention Alerts" in report_content
    assert "Architectural Invariant Violations" in report_content
    assert "deprecated_import_pattern" in report_content
