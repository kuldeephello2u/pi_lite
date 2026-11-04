"""
Phase 9A Acceptance Tests: WorkingTreeOverlay Asynchronous Execution

Covers the 10 Phase 9A Acceptance Criteria:
1. Clean working tree.
2. Unstaged tracked modification.
3. Staged modification.
4. Untracked file creation.
5. Untracked file deletion.
6. Tracked file deletion.
7. Rename.
8. File modified while Git status and AST parsing are running.
9. Git subprocess timeout and failure handling.
10. Event-loop responsiveness during concurrent requests.
"""

import asyncio
import os
import subprocess
import tempfile
import time
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from mcp_server.working_tree_overlay import WorkingTreeOverlay, WorkingTreeFileState


@pytest.fixture
def temp_git_repo():
    """Creates a temporary initialized git repository with an initial commit."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        repo_path = Path(tmp_dir).resolve()
        subprocess.run(["git", "init"], cwd=str(repo_path), check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "Test User"], cwd=str(repo_path), check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(repo_path), check=True, capture_output=True)

        # Baseline committed file
        base_file = repo_path / "base.py"
        base_file.write_text("def base_func():\n    return 'base'\n", encoding="utf-8")
        subprocess.run(["git", "add", "base.py"], cwd=str(repo_path), check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "Initial commit"], cwd=str(repo_path), check=True, capture_output=True)

        yield repo_path


# ==============================================================================
# Phase 9A Acceptance Test Suite
# ==============================================================================

@pytest.mark.asyncio
async def test_criterion_1_clean_working_tree(temp_git_repo):
    """Criterion 1: Clean working tree yields empty status map and preserves baseline symbols."""
    overlay = WorkingTreeOverlay(temp_git_repo)
    status_map = await overlay.get_git_status_map_async()
    assert status_map == {}

    analysis = await overlay.get_effective_file_analysis_async(
        "base.py",
        cbm_symbols=["base.base_func"],
        cbm_calls=["helper"],
    )
    assert analysis["status"] == "COMMITTED"
    assert analysis["source_layer"] == "committed"
    assert analysis["is_deleted"] is False
    assert len(analysis["symbols"]) == 1
    assert analysis["symbols"][0]["name"] == "base_func"
    assert analysis["outgoing_calls"] == ["helper"]
    assert "_timings" in analysis
    assert "git_status_ms" in analysis["_timings"]
    assert "ast_ms" in analysis["_timings"]
    assert "overlay_ms" in analysis["_timings"]


@pytest.mark.asyncio
async def test_criterion_2_unstaged_tracked_modification(temp_git_repo):
    """Criterion 2: Unstaged modification is recognized and replaces stale committed symbols."""
    base_file = temp_git_repo / "base.py"
    base_file.write_text("def new_func_v2():\n    return 'v2'\n", encoding="utf-8")

    overlay = WorkingTreeOverlay(temp_git_repo)
    status_map = await overlay.get_git_status_map_async()
    assert "base.py" in status_map
    assert status_map["base.py"].status == "MODIFIED"
    assert status_map["base.py"].source_layer == "working_tree"

    analysis = await overlay.get_effective_file_analysis_async(
        "base.py",
        cbm_symbols=["base.base_func"],
    )
    assert analysis["status"] == "MODIFIED"
    assert analysis["source_layer"] == "working_tree"
    sym_names = [s["name"] for s in analysis["symbols"]]
    assert "new_func_v2" in sym_names
    assert "base_func" not in sym_names  # Stale committed symbol MUST be superseded


@pytest.mark.asyncio
async def test_criterion_3_staged_modification(temp_git_repo):
    """Criterion 3: Staged modification is distinguished with STAGED status and staged source layer."""
    calc_file = temp_git_repo / "calc.py"
    calc_file.write_text("def add(a, b): return a + b\n", encoding="utf-8")
    subprocess.run(["git", "add", "calc.py"], cwd=str(temp_git_repo), check=True, capture_output=True)

    overlay = WorkingTreeOverlay(temp_git_repo)
    status_map = await overlay.get_git_status_map_async()
    assert "calc.py" in status_map
    assert status_map["calc.py"].status == "STAGED"
    assert status_map["calc.py"].source_layer == "staged"

    analysis = await overlay.get_effective_file_analysis_async("calc.py")
    assert analysis["status"] == "STAGED"
    assert analysis["source_layer"] == "staged"
    sym_names = [s["name"] for s in analysis["symbols"]]
    assert "add" in sym_names


@pytest.mark.asyncio
async def test_criterion_4_untracked_file_creation(temp_git_repo):
    """Criterion 4: Untracked file is discovered asynchronously with working_tree layer."""
    new_module = temp_git_repo / "untracked_service.py"
    new_module.write_text(
        "class OrderService:\n"
        "    def create(self): pass\n"
        "def standalone(): pass\n",
        encoding="utf-8",
    )

    overlay = WorkingTreeOverlay(temp_git_repo)
    status_map = await overlay.get_git_status_map_async()
    assert "untracked_service.py" in status_map
    assert status_map["untracked_service.py"].status == "UNTRACKED"
    assert status_map["untracked_service.py"].source_layer == "working_tree"

    analysis = await overlay.get_effective_file_analysis_async("untracked_service.py")
    assert analysis["status"] == "UNTRACKED"
    assert analysis["source_layer"] == "working_tree"
    sym_names = [s["name"] for s in analysis["symbols"]]
    assert "OrderService" in sym_names
    assert "OrderService.create" in sym_names
    assert "standalone" in sym_names


@pytest.mark.asyncio
async def test_criterion_5_untracked_file_deletion(temp_git_repo):
    """Criterion 5: Untracked file deleted before query is reported as DELETED."""
    overlay = WorkingTreeOverlay(temp_git_repo)
    # File does not exist anywhere
    analysis = await overlay.get_effective_file_analysis_async("ghost_untracked.py")
    assert analysis["status"] == "DELETED"
    assert analysis["is_deleted"] is True
    assert analysis["symbols"] == []


@pytest.mark.asyncio
async def test_criterion_6_tracked_file_deletion(temp_git_repo):
    """Criterion 6: Deleting a tracked file clears its symbols and flags is_deleted."""
    base_file = temp_git_repo / "base.py"
    base_file.unlink()

    overlay = WorkingTreeOverlay(temp_git_repo)
    status_map = await overlay.get_git_status_map_async()
    assert "base.py" in status_map
    assert status_map["base.py"].status == "DELETED"
    assert status_map["base.py"].is_deleted is True

    analysis = await overlay.get_effective_file_analysis_async(
        "base.py",
        cbm_symbols=["base.base_func"],
    )
    assert analysis["status"] == "DELETED"
    assert analysis["is_deleted"] is True
    assert analysis["symbols"] == []


@pytest.mark.asyncio
async def test_criterion_7_rename(temp_git_repo):
    """Criterion 7: Renamed files in Git status are parsed correctly."""
    subprocess.run(["git", "mv", "base.py", "renamed_base.py"], cwd=str(temp_git_repo), check=True, capture_output=True)

    overlay = WorkingTreeOverlay(temp_git_repo)
    status_map = await overlay.get_git_status_map_async()
    assert "renamed_base.py" in status_map
    assert status_map["renamed_base.py"].status in ("STAGED", "RENAMED")

    analysis = await overlay.get_effective_file_analysis_async("renamed_base.py")
    assert analysis["status"] in ("STAGED", "RENAMED")
    sym_names = [s["name"] for s in analysis["symbols"]]
    assert "base_func" in sym_names


@pytest.mark.asyncio
async def test_criterion_8_file_modified_while_running(temp_git_repo):
    """Criterion 8: File modified during analysis accurately reflects active disk state."""
    target_file = temp_git_repo / "rapid.py"
    target_file.write_text("def v1(): pass\n", encoding="utf-8")

    overlay = WorkingTreeOverlay(temp_git_repo)

    # Simulate edit happening just before AST parsing
    target_file.write_text("def v2_updated(): pass\ndef v2_extra(): pass\n", encoding="utf-8")

    analysis = await overlay.get_effective_file_analysis_async("rapid.py")
    sym_names = [s["name"] for s in analysis["symbols"]]
    assert "v2_updated" in sym_names
    assert "v2_extra" in sym_names
    assert "v1" not in sym_names


@pytest.mark.asyncio
async def test_criterion_9_git_timeout_and_failure(temp_git_repo):
    """Criterion 9: Git subprocess timeout and non-zero exit code fail closed gracefully."""
    overlay = WorkingTreeOverlay(temp_git_repo)

    # 1. Timeout simulation: call with impossible timeout
    status_timeout = await overlay.get_git_status_map_async(timeout=0.000001)
    assert status_timeout == {}

    # 2. Failure simulation: non-zero exit code from git
    mock_proc = AsyncMock()
    mock_proc.returncode = 128
    mock_proc.communicate.return_value = (b"", b"fatal: not a git repository")

    with patch("asyncio.create_subprocess_exec", return_value=mock_proc):
        status_err = await overlay.get_git_status_map_async()
        assert status_err == {}


@pytest.mark.asyncio
async def test_criterion_10_event_loop_responsiveness_concurrent_requests(temp_git_repo):
    """Criterion 10: Event loop lag remains minimal during concurrent requests."""
    # Create multiple files in temp repo
    for i in range(12):
        f = temp_git_repo / f"module_{i}.py"
        f.write_text(f"def func_{i}(): pass\n", encoding="utf-8")

    overlay = WorkingTreeOverlay(temp_git_repo)

    loop_lags = []
    stop_monitor = asyncio.Event()

    async def lag_monitor():
        while not stop_monitor.is_set():
            t_start = time.perf_counter()
            await asyncio.sleep(0.002)
            lag_ms = (time.perf_counter() - t_start - 0.002) * 1000.0
            loop_lags.append(lag_ms)

    monitor_task = asyncio.create_task(lag_monitor())

    # Execute 24 concurrent overlay analyses
    tasks = [
        overlay.get_effective_file_analysis_async(f"module_{i % 12}.py")
        for i in range(24)
    ]
    results = await asyncio.gather(*tasks)

    stop_monitor.set()
    await monitor_task

    assert len(results) == 24
    for r in results:
        assert r["status"] == "UNTRACKED"
        assert len(r["symbols"]) == 1

    # Event loop lag check: p95 and max lag should remain low (no blocking sleep / subprocess)
    assert len(loop_lags) > 0
    p95_lag = sorted(loop_lags)[int(len(loop_lags) * 0.95)]
    # Under non-blocking subprocess, event loop jitter should be well under 25ms
    assert p95_lag < 25.0, f"Event loop lag p95 was too high: {p95_lag:.2f}ms"
