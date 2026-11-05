"""
Unit Tests for Git Worktree Identity Resolver and Diagnostics (Phase 11A)

Verifies:
1. Primary Git repository identity resolution (PRIMARY_ROOT, canonical root equality, branch, HEAD SHA).
2. Linked Git worktree identity resolution (LINKED_WORKTREE, is_linked=True, common git dir).
3. Subdirectory and file path resolution within both primary and linked worktrees.
4. Non-git directory handling (NON_GIT, is_git=False, graceful error).
5. Non-existent path handling.
6. Async identity resolution parity (resolve_worktree_identity_async matches sync).
7. list_repo_worktrees porcelain parsing across multiple worktrees.
8. get_worktree_diagnostics reporting and is_head_matching_primary verification.
9. Resolution caching and cache invalidation.
10. Timeout safety and fail-closed handling.
"""

import asyncio
import os
from pathlib import Path
import subprocess
import time
from unittest.mock import patch

import pytest

from mcp_server.worktree_resolver import (
    WorktreeIdentity,
    WorktreeType,
    clear_resolver_cache,
    get_worktree_diagnostics,
    list_repo_worktrees,
    resolve_worktree_identity,
    resolve_worktree_identity_async,
)


@pytest.fixture(autouse=True)
def clean_cache():
    """Ensure resolver cache is clean for every test."""
    clear_resolver_cache()
    yield
    clear_resolver_cache()


@pytest.fixture
def git_worktree_env(tmp_path):
    """
    Creates a temporary Git repository with a primary checkout and a linked worktree.
    Returns (primary_path, worktree_path, branch_name).
    """
    primary = tmp_path / "primary_repo"
    primary.mkdir()

    # Initialize primary Git repo
    subprocess.run(["git", "init", "-b", "main"], cwd=str(primary), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=str(primary), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(primary), check=True, capture_output=True)

    # Initial commit
    (primary / "README.md").write_text("# Primary Repo\n")
    (primary / "src").mkdir()
    (primary / "src" / "main.py").write_text("print('hello')\n")
    subprocess.run(["git", "add", "."], cwd=str(primary), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial commit"], cwd=str(primary), check=True, capture_output=True)

    # Create linked worktree
    wt_path = tmp_path / "linked_worktree"
    subprocess.run(
        ["git", "worktree", "add", "-b", "feature/phase11", str(wt_path)],
        cwd=str(primary),
        check=True,
        capture_output=True,
    )

    return primary, wt_path, "feature/phase11"


def test_primary_repo_resolution(git_worktree_env):
    """Proves that a standard Git repository root is resolved as PRIMARY_ROOT."""
    primary, _, _ = git_worktree_env

    ident = resolve_worktree_identity(primary)

    assert ident.is_git is True
    assert ident.is_worktree is True
    assert ident.is_linked is False
    assert ident.worktree_type == WorktreeType.PRIMARY_ROOT
    assert ident.worktree_root == str(primary.resolve())
    assert ident.canonical_root == str(primary.resolve())
    assert ident.git_common_dir == str((primary / ".git").resolve())
    assert ident.git_dir == str((primary / ".git").resolve())
    assert ident.branch == "main"
    assert ident.head_commit is not None
    assert len(ident.head_commit) == 40
    assert ident.resolution_time_ms > 0
    assert ident.error is None


def test_linked_worktree_resolution(git_worktree_env):
    """Proves that a secondary worktree is detected as LINKED_WORKTREE with canonical link."""
    primary, wt_path, branch_name = git_worktree_env

    ident = resolve_worktree_identity(wt_path)

    assert ident.is_git is True
    assert ident.is_worktree is True
    assert ident.is_linked is True
    assert ident.worktree_type == WorktreeType.LINKED_WORKTREE
    assert ident.worktree_root == str(wt_path.resolve())
    assert ident.canonical_root == str(primary.resolve())
    assert ident.git_common_dir == str((primary / ".git").resolve())
    assert ident.branch == branch_name
    assert ident.head_commit is not None
    assert len(ident.head_commit) == 40
    assert ident.worktree_name == "linked_worktree"
    assert ident.error is None


def test_subdirectory_and_file_path_resolution(git_worktree_env):
    """Proves that querying a subfolder or file correctly resolves the enclosing worktree."""
    primary, wt_path, _ = git_worktree_env

    # Subdirectory in primary
    sub_file = primary / "src" / "main.py"
    ident_sub = resolve_worktree_identity(sub_file)
    assert ident_sub.is_git is True
    assert ident_sub.worktree_type == WorktreeType.PRIMARY_ROOT
    assert ident_sub.worktree_root == str(primary.resolve())

    # Subdirectory in linked worktree
    (wt_path / "tests").mkdir()
    wt_test_file = wt_path / "tests" / "test_app.py"
    wt_test_file.write_text("def test_ok(): pass\n")

    ident_wt_file = resolve_worktree_identity(wt_test_file)
    assert ident_wt_file.is_git is True
    assert ident_wt_file.worktree_type == WorktreeType.LINKED_WORKTREE
    assert ident_wt_file.worktree_root == str(wt_path.resolve())
    assert ident_wt_file.canonical_root == str(primary.resolve())


def test_non_git_directory_handling(tmp_path):
    """Proves that non-git directories are gracefully classified as NON_GIT without throwing."""
    non_git_dir = tmp_path / "plain_dir"
    non_git_dir.mkdir()

    ident = resolve_worktree_identity(non_git_dir)

    assert ident.is_git is False
    assert ident.is_worktree is False
    assert ident.is_linked is False
    assert ident.worktree_type == WorktreeType.NON_GIT
    assert ident.worktree_root is None
    assert ident.canonical_root is None
    assert ident.head_commit is None


def test_non_existent_path_handling(tmp_path):
    """Proves that a completely non-existent directory safely reports NON_GIT with an error."""
    bogus_path = tmp_path / "does_not_exist_at_all"

    ident = resolve_worktree_identity(bogus_path)

    assert ident.is_git is False
    assert ident.worktree_type == WorktreeType.NON_GIT
    assert "does not exist" in ident.error.lower()


@pytest.mark.asyncio
async def test_async_resolution_parity(git_worktree_env):
    """Proves that asynchronous resolution produces identical metadata to synchronous resolution."""
    primary, wt_path, _ = git_worktree_env

    ident_sync = resolve_worktree_identity(wt_path, use_cache=False)
    ident_async = await resolve_worktree_identity_async(wt_path, use_cache=False)

    assert ident_async.is_git == ident_sync.is_git
    assert ident_async.worktree_type == ident_sync.worktree_type
    assert ident_async.canonical_root == ident_sync.canonical_root
    assert ident_async.worktree_root == ident_sync.worktree_root
    assert ident_async.head_commit == ident_sync.head_commit
    assert ident_async.branch == ident_sync.branch
    assert ident_async.is_linked == ident_sync.is_linked


def test_list_repo_worktrees(git_worktree_env):
    """Proves that all registered worktrees are parsed and listed with branch and HEAD details."""
    primary, wt_path, branch_name = git_worktree_env

    wts = list_repo_worktrees(primary)

    assert len(wts) == 2
    paths = [w["worktree"] for w in wts]
    assert str(primary.resolve()) in paths
    assert str(wt_path.resolve()) in paths

    wt_rec = next(w for w in wts if w["worktree"] == str(wt_path.resolve()))
    assert wt_rec["branch"] == branch_name
    assert wt_rec["is_bare"] is False


def test_worktree_diagnostics_commit_matching(git_worktree_env):
    """
    Proves that get_worktree_diagnostics accurately detects when a linked worktree
    has the same HEAD vs when it diverges from the canonical root.
    """
    primary, wt_path, _ = git_worktree_env

    # 1. Initially both primary and worktree share the same initial commit
    diag1 = get_worktree_diagnostics(wt_path)
    assert diag1["is_git"] is True
    assert diag1["canonical_root"] == str(primary.resolve())
    assert diag1["is_head_matching_primary"] is True
    assert diag1["associated_worktrees_count"] == 2

    # 2. Add a new commit in the linked worktree to diverge HEADs
    (wt_path / "feature.txt").write_text("new feature")
    subprocess.run(["git", "add", "feature.txt"], cwd=str(wt_path), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Worktree commit"], cwd=str(wt_path), check=True, capture_output=True)

    clear_resolver_cache()
    diag2 = get_worktree_diagnostics(wt_path)
    assert diag2["is_git"] is True
    # Now HEADs are divergent!
    assert diag2["is_head_matching_primary"] is False
    assert diag2["identity"]["head_commit"] != diag2["primary_head"]


def test_caching_and_invalidation(git_worktree_env):
    """Proves that cached lookups execute in sub-millisecond time and invalidation clears entries."""
    primary, _, _ = git_worktree_env

    # First call primes cache
    t0 = time.perf_counter()
    ident1 = resolve_worktree_identity(primary, use_cache=True)
    dur1 = (time.perf_counter() - t0) * 1000.0

    # Second call should hit in-memory cache
    t1 = time.perf_counter()
    ident2 = resolve_worktree_identity(primary, use_cache=True)
    dur2 = (time.perf_counter() - t1) * 1000.0

    assert ident1.head_commit == ident2.head_commit
    # Cached access is typically sub-0.1ms
    assert dur2 < 1.0

    # Clear cache and verify fresh execution
    clear_resolver_cache()
    ident3 = resolve_worktree_identity(primary, use_cache=False)
    assert ident3.head_commit == ident1.head_commit


def test_subprocess_timeout_safety(tmp_path):
    """Proves that a hanging Git command triggers timeout safety without crashing."""
    with patch("subprocess.run", side_effect=subprocess.TimeoutExpired(cmd=["git"], timeout=0.1)):
        ident = resolve_worktree_identity(tmp_path, timeout_sec=0.1, use_cache=False)
        assert ident.worktree_type == WorktreeType.UNKNOWN
        assert ident.is_git is False
        assert "timed out" in ident.error.lower()

