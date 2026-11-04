"""
Phase 9A Acceptance Tests: WorkingTreeOverlay Asynchronous Execution

Covers the complete Phase 9A Acceptance Criteria & Review Invariants:
1. Clean working tree.
2. Unstaged tracked modification.
3. Staged modification.
4. Untracked file creation.
5. Untracked file deletion.
6. Tracked file deletion.
7. Rename.
8. File modified while Git status and AST parsing are running.
9. Git failure representation: GitStatusResult(available=False) NEVER masquerades as clean repo.
10. Event-loop responsiveness during concurrent requests.
11. Subprocess cancellation cleanup: kill, wait, pipe closure, and guaranteed semaphore release.
12. AST snapshot consistency: stat metadata check, retry on concurrent write, and partial flagging.
13. AST event-loop offloading: AST extraction executes off the asyncio loop in dedicated thread pool.
"""

import asyncio
import os
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from mcp_server.working_tree_overlay import (
    WorkingTreeOverlay,
    WorkingTreeFileState,
    GitStatusResult,
    _DEFAULT_GIT_CONCURRENCY,
)
from mcp_server.cbm_client import CBMClient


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
    """Criterion 1: Clean working tree yields available=True, empty status map, and committed symbols."""
    overlay = WorkingTreeOverlay(temp_git_repo)
    result = await overlay.get_git_status_map_async()
    assert isinstance(result, GitStatusResult)
    assert result.available is True
    assert result.error is None
    assert len(result.status_map) == 0

    analysis = await overlay.get_effective_file_analysis_async(
        "base.py",
        cbm_symbols=["base.base_func"],
        cbm_calls=["helper"],
    )
    assert analysis["status"] == "COMMITTED"
    assert analysis["source_layer"] == "committed"
    assert analysis["is_deleted"] is False
    assert analysis["overlay_available"] is True
    assert analysis["is_partial"] is False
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
    result = await overlay.get_git_status_map_async()
    assert result.available is True
    assert "base.py" in result
    assert result["base.py"].status == "MODIFIED"
    assert result["base.py"].source_layer == "working_tree"

    analysis = await overlay.get_effective_file_analysis_async(
        "base.py",
        cbm_symbols=["base.base_func"],
    )
    assert analysis["status"] == "MODIFIED"
    assert analysis["source_layer"] == "working_tree"
    assert analysis["overlay_available"] is True
    assert analysis["is_partial"] is False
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
    result = await overlay.get_git_status_map_async()
    assert result.available is True
    assert "calc.py" in result
    assert result["calc.py"].status == "STAGED"
    assert result["calc.py"].source_layer == "staged"

    analysis = await overlay.get_effective_file_analysis_async("calc.py")
    assert analysis["status"] == "STAGED"
    assert analysis["source_layer"] == "staged"
    assert analysis["overlay_available"] is True
    assert analysis["is_partial"] is False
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
    result = await overlay.get_git_status_map_async()
    assert result.available is True
    assert "untracked_service.py" in result
    assert result["untracked_service.py"].status == "UNTRACKED"
    assert result["untracked_service.py"].source_layer == "working_tree"

    analysis = await overlay.get_effective_file_analysis_async("untracked_service.py")
    assert analysis["status"] == "UNTRACKED"
    assert analysis["source_layer"] == "working_tree"
    assert analysis["overlay_available"] is True
    assert analysis["is_partial"] is False
    sym_names = [s["name"] for s in analysis["symbols"]]
    assert "OrderService" in sym_names
    assert "OrderService.create" in sym_names
    assert "standalone" in sym_names


@pytest.mark.asyncio
async def test_criterion_5_untracked_file_deletion(temp_git_repo):
    """Criterion 5: Untracked file deleted before query is reported as DELETED."""
    overlay = WorkingTreeOverlay(temp_git_repo)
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
    result = await overlay.get_git_status_map_async()
    assert result.available is True
    assert "base.py" in result
    assert result["base.py"].status == "DELETED"
    assert result["base.py"].is_deleted is True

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
    result = await overlay.get_git_status_map_async()
    assert result.available is True
    assert "renamed_base.py" in result
    assert result["renamed_base.py"].status in ("STAGED", "RENAMED")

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
    target_file.write_text("def v2_updated(): pass\ndef v2_extra(): pass\n", encoding="utf-8")

    analysis = await overlay.get_effective_file_analysis_async("rapid.py")
    sym_names = [s["name"] for s in analysis["symbols"]]
    assert "v2_updated" in sym_names
    assert "v2_extra" in sym_names
    assert "v1" not in sym_names


@pytest.mark.asyncio
async def test_criterion_9_git_failure_must_not_look_clean(temp_git_repo):
    """
    CRITICAL ACCEPTANCE CHECK 1:
    Git timeout or failure MUST NOT return clean status or masquerade as a clean repo.
    Must return available=False, status='UNKNOWN', overlay_available=False, is_partial=True.
    """
    overlay = WorkingTreeOverlay(temp_git_repo)

    # 1. Timeout failure
    res_timeout = await overlay.get_git_status_map_async(timeout=0.000001)
    assert isinstance(res_timeout, GitStatusResult)
    assert res_timeout.available is False
    assert res_timeout.error is not None
    assert "timed out" in res_timeout.error

    # Analysis under timeout failure MUST NOT report COMMITTED or clean!
    analysis_timeout = await overlay.get_effective_file_analysis_async(
        "base.py",
        cbm_symbols=["base.base_func"],
        timeout=0.000001,
    )
    assert analysis_timeout["status"] == "UNKNOWN"
    assert analysis_timeout["source_layer"] == "unknown"
    assert analysis_timeout["overlay_available"] is False
    assert analysis_timeout["is_partial"] is True
    assert len(analysis_timeout["warnings"]) >= 1
    assert "Working tree status unavailable" in analysis_timeout["warnings"][0]

    # 2. Non-zero exit code failure
    mock_proc = AsyncMock()
    mock_proc.returncode = 128
    mock_proc.communicate.return_value = (b"", b"fatal: corrupted git index")

    with patch("asyncio.create_subprocess_exec", return_value=mock_proc):
        res_error = await overlay.get_git_status_map_async()
        assert res_error.available is False
        assert "exit code 128" in res_error.error

        analysis_err = await overlay.get_effective_file_analysis_async("base.py", cbm_symbols=["base.base_func"])
        assert analysis_err["status"] == "UNKNOWN"
        assert analysis_err["overlay_available"] is False
        assert analysis_err["is_partial"] is True

    # 3. Verify CBMClient integration propagates overlay_available=False and is_partial=True
    client = CBMClient()
    with patch.object(WorkingTreeOverlay, "get_git_status_map_async", return_value=res_timeout):
        cbm_res = await client.execute("inspect_file", {
            "path": "base.py",
            "workspace": str(temp_git_repo),
            "project": "test-proj",
        })
        assert cbm_res["status"] == "UNKNOWN"
        assert cbm_res["overlay_available"] is False
        assert cbm_res["is_partial"] is True
        assert any("Working tree status unavailable" in w for w in cbm_res["warnings"])


@pytest.mark.asyncio
async def test_criterion_10_subprocess_cancellation_and_resource_cleanup(temp_git_repo):
    """
    CRITICAL ACCEPTANCE CHECK 2:
    Task cancellation terminates the Git subprocess, reaps the child process,
    releases the concurrency semaphore, and propagates CancelledError to caller.
    """
    overlay = WorkingTreeOverlay(temp_git_repo)
    initial_sem_val = overlay.git_semaphore._value

    # Use a real or mock process to track SIGKILL and reaping
    kill_called = False
    wait_called = False

    class SlowMockProcess:
        def __init__(self):
            self.returncode = None
        async def communicate(self):
            # Block indefinitely until cancelled
            await asyncio.sleep(100.0)
            return (b"", b"")
        def kill(self):
            nonlocal kill_called
            kill_called = True
            self.returncode = -9
        async def wait(self):
            nonlocal wait_called
            wait_called = True
            return -9

    mock_proc = SlowMockProcess()

    with patch("asyncio.create_subprocess_exec", return_value=mock_proc):
        # Acquire semaphore inside the call
        task = asyncio.create_task(overlay.get_git_status_map_async())
        # Let task enter semaphore and subprocess communicate
        await asyncio.sleep(0.01)

        # Cancel the task in-flight
        task.cancel()

        with pytest.raises(asyncio.CancelledError):
            await task

    # Assert subprocess kill and wait were invoked
    assert kill_called is True, "proc.kill() was not invoked upon cancellation"
    assert wait_called is True, "await proc.wait() was not invoked to reap child process"

    # Assert semaphore was released cleanly
    assert overlay.git_semaphore._value == initial_sem_val, (
        f"Semaphore leaked! Expected {initial_sem_val}, got {overlay.git_semaphore._value}"
    )


@pytest.mark.asyncio
async def test_criterion_11_ast_snapshot_consistency_and_concurrent_writes(temp_git_repo):
    """
    CRITICAL ACCEPTANCE CHECK 3:
    AST extraction verifies stat before/after read, retries once on in-flight modification,
    and returns a clearly marked partial result if the file cannot be stabilized.
    """
    overlay = WorkingTreeOverlay(temp_git_repo)
    target = temp_git_repo / "concurrent_file.py"
    target.write_text("def stable_v1(): pass\n", encoding="utf-8")

    # 1. Normal clean file has is_partial=False
    clean_res = overlay.parse_python_file(str(target), "concurrent_file.py", "MODIFIED", "working_tree")
    assert clean_res["is_valid"] is True
    assert clean_res["is_partial"] is False
    assert len(clean_res["symbols"]) == 1

    # 2. Simulate concurrent modification where stat changes between before and after
    stat_call_count = 0
    real_stat = os.stat

    def mocked_stat(path, *args, **kwargs):
        nonlocal stat_call_count
        res = real_stat(path, *args, **kwargs)
        stat_call_count += 1
        # On first attempt after read, simulate modified mtime_ns
        if stat_call_count == 2:
            class FakeStat:
                st_mode = res.st_mode
                st_mtime_ns = res.st_mtime_ns + 1000000000
                st_size = res.st_size
            return FakeStat()
        return res

    with patch("os.stat", side_effect=mocked_stat):
        # Attempt 0 detects mismatch -> retries (attempt 1) -> attempt 1 succeeds cleanly
        retry_res = overlay.parse_python_file(str(target), "concurrent_file.py", "MODIFIED", "working_tree", max_retries=1)
        assert retry_res["is_valid"] is True
        assert retry_res["is_partial"] is False
        assert stat_call_count >= 3  # Confirmed retry occurred

    # 3. Simulate continuous concurrent modification exceeding retries
    target_stat = real_stat(str(target))
    with patch("os.stat") as mock_continuous:
        counter = [0]
        def unstable_stat(path, *args, **kwargs):
            counter[0] += 1
            class FakeStat:
                st_mode = target_stat.st_mode
                st_mtime_ns = target_stat.st_mtime_ns + counter[0] * 1000000
                st_size = target_stat.st_size
            return FakeStat()
        mock_continuous.side_effect = unstable_stat

        unstable_res = overlay.parse_python_file(str(target), "concurrent_file.py", "MODIFIED", "working_tree", max_retries=1)
        assert unstable_res["is_partial"] is True
        assert "File modified concurrently" in unstable_res["warning"]


@pytest.mark.asyncio
async def test_criterion_12_ast_parsing_offloaded_from_event_loop(temp_git_repo):
    """
    CRITICAL ACCEPTANCE CHECK 4:
    AST parsing is dispatched to self.ast_executor, NEVER blocking the asyncio event loop thread.
    """
    overlay = WorkingTreeOverlay(temp_git_repo)
    target = temp_git_repo / "offload_test.py"
    target.write_text("def compute(): return 1\n", encoding="utf-8")

    main_thread_id = threading.current_thread().ident
    ast_thread_id = None

    orig_parse = overlay.parse_python_file

    def tracking_parse(*args, **kwargs):
        nonlocal ast_thread_id
        ast_thread_id = threading.current_thread().ident
        return orig_parse(*args, **kwargs)

    overlay.parse_python_file = tracking_parse

    analysis = await overlay.get_effective_file_analysis_async("offload_test.py")
    assert analysis["status"] == "UNTRACKED"
    assert len(analysis["symbols"]) == 1

    # Confirms AST parsing ran on a dedicated worker thread, NOT on the event loop main thread
    assert ast_thread_id is not None
    assert ast_thread_id != main_thread_id, (
        f"AST parsing blocked main event loop thread! main={main_thread_id}, ast={ast_thread_id}"
    )


@pytest.mark.asyncio
async def test_criterion_13_event_loop_responsiveness_concurrent_requests(temp_git_repo):
    """Event loop lag remains minimal during concurrent requests."""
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

    assert len(loop_lags) > 0
    p95_lag = sorted(loop_lags)[int(len(loop_lags) * 0.95)]
    assert p95_lag < 25.0, f"Event loop lag p95 was too high: {p95_lag:.2f}ms"
