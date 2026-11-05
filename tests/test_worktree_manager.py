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


def test_refuses_active_cwd_cleanup(repo_env):
    """Proves that cleanup refuses to delete a worktree that is currently the active CWD."""
    create_res = create_worktree(repo_env, "feat/active-task")
    assert create_res.success is True
    wt_path = Path(create_res.worktree_path)

    clean_res = safe_remove_worktree(wt_path, active_cwds=[str(wt_path)])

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
    (LOCK_SH) is held on the database lockfile, and verifies that the lockfile inode is preserved.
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

    # Simulate an active external reader holding a shared lock (LOCK_SH)
    reader_fd = os.open(str(lock_file), os.O_RDWR)
    fcntl.flock(reader_fd, fcntl.LOCK_SH)

    try:
        # Attempt cleanup while reader lease is active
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
        # Release reader lease
        fcntl.flock(reader_fd, fcntl.LOCK_UN)
        os.close(reader_fd)

    # Now that the lease is released, cleanup succeeds
    clean_res_after = safe_remove_worktree(
        wt_path,
        target_merge_branch="main",
        require_merged=True,
        custom_cache_root=cache_dir,
    )
    assert clean_res_after.success is True
    assert clean_res_after.disposition == CleanupDisposition.REMOVED
    assert not wt_path.exists()
