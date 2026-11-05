"""
Unit and Contract Tests for Phase 11C: Clean Automatic Worktree Lifecycle

Acceptance Gates Covered:
1. Gate 4: Worktree cleanup strictly refuses to destroy unmerged or dirty work.
2. Refuses deletion of active CWD worktree.
3. Successfully removes clean, merged worktrees without using --force.
4. Ensures .worktrees/ is excluded via .git/info/exclude.
"""

import fcntl
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch
import pytest

from mcp_server.cbm_sqlite import get_generation_lock_path
from mcp_server.worktree_manager import (
    CleanupDisposition,
    create_worktree,
    ensure_worktree_ignored,
    safe_remove_worktree,
)
from mcp_server.worktree_resolver import clear_resolver_cache, resolve_worktree_identity


@pytest.fixture(autouse=True)
def clean_cache():
    clear_resolver_cache()
    yield
    clear_resolver_cache()


@pytest.fixture
def repo_env(tmp_path):
    """Initializes a clean primary repository on main."""
    repo = tmp_path / "main_repo"
    repo.mkdir()

    subprocess.run(["git", "init", "-b", "main"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(repo), check=True, capture_output=True)

    (repo / "README.md").write_text("# Main\n")
    subprocess.run(["git", "add", "."], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial commit"], cwd=str(repo), check=True, capture_output=True)

    return repo


def test_worktree_creation_in_hidden_dir(repo_env):
    """Proves that worktrees are created in <repo>/.worktrees/<slug> and excluded from git."""
    res = create_worktree(repo_env, "feat/user-auth")

    assert res.success is True
    assert ".worktrees" in res.worktree_path
    assert Path(res.worktree_path).exists()
    assert res.branch_name == "feat/user-auth"

    # Verify .git/info/exclude contains .worktrees/
    exclude_file = repo_env / ".git" / "info" / "exclude"
    assert exclude_file.exists()
    assert ".worktrees/" in exclude_file.read_text()


def test_gate4_refuses_dirty_worktree_cleanup(repo_env):
    """
    Acceptance Gate 4 (Part A):
    Proves that cleanup strictly refuses to delete a worktree with uncommitted changes.
    """
    create_res = create_worktree(repo_env, "feat/dirty-task")
    assert create_res.success is True
    wt_path = Path(create_res.worktree_path)

    # Add an uncommitted untracked file
    (wt_path / "scratch.py").write_text("# Scratch work")

    clean_res = safe_remove_worktree(wt_path, require_merged=False)

    assert clean_res.success is False
    assert clean_res.disposition == CleanupDisposition.REFUSED_DIRTY_WORKTREE
    assert wt_path.exists()  # Worktree was NOT deleted!
    assert (wt_path / "scratch.py").exists()  # Uncommitted work was preserved!


def test_gate4_refuses_unmerged_branch_cleanup(repo_env):
    """
    Acceptance Gate 4 (Part B):
    Proves that cleanup strictly refuses to delete a worktree whose branch is not merged into main.
    """
    create_res = create_worktree(repo_env, "feat/unmerged-work")
    assert create_res.success is True
    wt_path = Path(create_res.worktree_path)

    # Commit valuable work that is NOT yet merged to main
    (wt_path / "feature.py").write_text("def feature(): return 42\n")
    subprocess.run(["git", "add", "."], cwd=str(wt_path), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Valuable feature"], cwd=str(wt_path), check=True, capture_output=True)

    clean_res = safe_remove_worktree(wt_path, target_merge_branch="main", require_merged=True)

    assert clean_res.success is False
    assert clean_res.disposition == CleanupDisposition.REFUSED_UNMERGED_BRANCH
    assert wt_path.exists()  # Worktree was preserved!
    assert "not merged" in clean_res.reason.lower()


def test_refuses_process_cwd_cleanup(repo_env, monkeypatch):
    """Proves that cleanup refuses to delete a worktree that is the current process os.getcwd()."""
    create_res = create_worktree(repo_env, "feat/active-cwd-task")
    assert create_res.success is True
    wt_path = Path(create_res.worktree_path)

    monkeypatch.chdir(wt_path)
    clean_res = safe_remove_worktree(wt_path)

    assert clean_res.success is False
    assert clean_res.disposition == CleanupDisposition.REFUSED_ACTIVE_CWD
    assert wt_path.exists()


def test_refuses_explicit_active_cwds_and_nested_path_cleanup(repo_env):
    """
    Proves that cleanup refuses removal when the worktree or a nested child path
    inside it is explicitly passed via active_cwds.
    """
    create_res = create_worktree(repo_env, "feat/active-explicit-task")
    assert create_res.success is True
    wt_path = Path(create_res.worktree_path)
    nested_dir = wt_path / "src" / "deep"
    nested_dir.mkdir(parents=True, exist_ok=True)

    clean_res = safe_remove_worktree(wt_path, active_cwds=[str(nested_dir)])

    assert clean_res.success is False
    assert clean_res.disposition == CleanupDisposition.REFUSED_ACTIVE_CWD
    assert wt_path.exists()


def test_clean_removal_when_merged_and_clean(repo_env):
    """
    Proves that once a branch is merged into main and clean, safe_remove_worktree
    successfully removes the worktree and deletes the merged branch without force.
    """
    create_res = create_worktree(repo_env, "feat/merged-task")
    assert create_res.success is True
    wt_path = Path(create_res.worktree_path)

    # Commit work
    (wt_path / "clean.py").write_text("x = 1\n")
    subprocess.run(["git", "add", "."], cwd=str(wt_path), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Add clean"], cwd=str(wt_path), check=True, capture_output=True)

    # Merge into main
    subprocess.run(["git", "merge", "feat/merged-task"], cwd=str(repo_env), check=True, capture_output=True)

    # Clean up
    clean_res = safe_remove_worktree(wt_path, target_merge_branch="main", require_merged=True)

    assert clean_res.success is True
    assert clean_res.disposition == CleanupDisposition.REMOVED
    assert not wt_path.exists()  # Safely removed!

    # Verify branch was safely deleted
    proc_br = subprocess.run(["git", "branch", "--list", "feat/merged-task"], cwd=str(repo_env), capture_output=True, text=True)
    assert "feat/merged-task" not in proc_br.stdout


def test_refuses_cleanup_when_active_reader_lease_exists(repo_env, tmp_path):
    """
    Acceptance Gate 5:
    Proves that cleanup strictly refuses to delete a worktree if an active reader lease
    (LOCK_SH) is held on the database lockfile by an independent OS subprocess,
    and verifies that the lockfile inode is preserved.
    """
    create_res = create_worktree(repo_env, "feat/lease-task")
    assert create_res.success is True
    wt_path = Path(create_res.worktree_path)

    # Commit clean work and merge to main
    (wt_path / "app.py").write_text("def app(): pass\n")
    subprocess.run(["git", "add", "."], cwd=str(wt_path), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Add app"], cwd=str(wt_path), check=True, capture_output=True)
    subprocess.run(["git", "merge", "feat/lease-task"], cwd=str(repo_env), check=True, capture_output=True)

    # Set up a dedicated custom cache root and database with lockfile
    cache_dir = tmp_path / "cbm_cache"
    cache_dir.mkdir()
    pid = str(wt_path).replace("/", "-").strip("-")
    db_path = cache_dir / f"{pid}.db"
    db_path.write_text("sqlite db placeholder")
    lock_file = get_generation_lock_path(db_path)
    lock_file.write_text("lock placeholder")
    initial_inode = lock_file.stat().st_ino

    # Spawn an independent external OS subprocess to hold LOCK_SH
    sub_code = (
        "import fcntl, os, sys\n"
        "lock_path = sys.argv[1]\n"
        "fd = os.open(lock_path, os.O_RDWR)\n"
        "fcntl.flock(fd, fcntl.LOCK_SH)\n"
        "sys.stdout.write('LOCKED\\n')\n"
        "sys.stdout.flush()\n"
        "sys.stdin.readline()\n"
        "fcntl.flock(fd, fcntl.LOCK_UN)\n"
        "os.close(fd)\n"
        "sys.stdout.write('UNLOCKED\\n')\n"
        "sys.stdout.flush()\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", sub_code, str(lock_file)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )

    try:
        # Wait for the external process to confirm it acquired the shared lock
        ack = proc.stdout.readline().strip()
        assert ack == "LOCKED", f"Subprocess failed to lock: {proc.stderr.read()}"

        # Attempt cleanup while external reader lease is active
        clean_res = safe_remove_worktree(
            wt_path,
            target_merge_branch="main",
            require_merged=True,
            custom_cache_root=cache_dir,
        )

        assert clean_res.success is False
        assert clean_res.disposition == CleanupDisposition.REFUSED_ACTIVE_LEASE
        assert "Active reader lease or lock held" in clean_res.reason
        assert wt_path.exists()  # Worktree was NOT deleted

        # Inode stability invariant: lockfile was NOT deleted or replaced
        assert lock_file.exists()
        assert lock_file.stat().st_ino == initial_inode
    finally:
        # Signal external reader to release lock and exit
        if proc.poll() is None:
            proc.stdin.write("RELEASE\n")
            proc.stdin.flush()
            proc.stdout.readline()
            proc.wait(timeout=5)

    # Now that the external reader lease is released, cleanup succeeds
    clean_res_after = safe_remove_worktree(
        wt_path,
        target_merge_branch="main",
        require_merged=True,
        custom_cache_root=cache_dir,
    )
    assert clean_res_after.success is True
    assert clean_res_after.disposition == CleanupDisposition.REMOVED
    assert not wt_path.exists()


def test_exclusive_lock_held_throughout_worktree_removal(repo_env, tmp_path):
    """
    Proves that safe_remove_worktree holds the exclusive non-blocking lock
    throughout the entire worktree removal process, closing any TOCTOU race window.
    """
    create_res = create_worktree(repo_env, "feat/race-proof-task")
    assert create_res.success is True
    wt_path = Path(create_res.worktree_path)

    # Commit clean work and merge to main
    (wt_path / "race_test.py").write_text("data = 1\n")
    subprocess.run(["git", "add", "."], cwd=str(wt_path), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Add race test"], cwd=str(wt_path), check=True, capture_output=True)
    subprocess.run(["git", "merge", "feat/race-proof-task"], cwd=str(repo_env), check=True, capture_output=True)

    cache_dir = tmp_path / "cbm_cache"
    cache_dir.mkdir()
    pid = str(wt_path).replace("/", "-").strip("-")
    db_path = cache_dir / f"{pid}.db"
    db_path.write_text("sqlite db placeholder")
    lock_file = get_generation_lock_path(db_path)
    lock_file.write_text("lock placeholder")

    lock_verified_during_removal = False
    orig_run = subprocess.run

    def mock_subprocess_run(cmd, *args, **kwargs):
        nonlocal lock_verified_during_removal
        # Intercept git worktree remove execution to check that exclusive lock is held right now
        if isinstance(cmd, list) and "worktree" in cmd and "remove" in cmd:
            test_fd = os.open(str(lock_file), os.O_RDWR)
            try:
                # If exclusive lock is properly held, acquiring shared lock non-blocking MUST fail
                fcntl.flock(test_fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
                assert False, "Expected LOCK_SH to fail because safe_remove_worktree must hold LOCK_EX during removal!"
            except (OSError, BlockingIOError):
                lock_verified_during_removal = True
            finally:
                os.close(test_fd)
        return orig_run(cmd, *args, **kwargs)

    with patch("subprocess.run", side_effect=mock_subprocess_run):
        clean_res = safe_remove_worktree(
            wt_path,
            target_merge_branch="main",
            require_merged=True,
            custom_cache_root=cache_dir,
        )

    assert clean_res.success is True
    assert clean_res.disposition == CleanupDisposition.REMOVED
    assert lock_verified_during_removal is True, "Exclusive lock was NOT held during git worktree remove execution!"
    assert not wt_path.exists()
