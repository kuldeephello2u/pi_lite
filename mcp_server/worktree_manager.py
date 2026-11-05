"""
Clean Automatic Worktree Lifecycle Manager for Pi Lite (Phase 11C)

Enforces non-destructive, fail-closed lifecycle management for ephemeral Git worktrees:
1. Structured location: Isolates ephemeral worktrees in a dedicated hidden `.worktrees/` directory.
2. Hygiene checks: Automatically manages `.git/info/exclude` to keep top-level git clean.
3. Fail-closed safety: Refuses deletion if dirty, active, unmerged, or held by a reader lease.
4. Non-force operations: Prohibits `git worktree remove --force` or `git branch -D`.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
import fcntl
import logging
import os
from pathlib import Path
import re
import subprocess
import time
from typing import Any, Dict, List, Optional, Union

from mcp_server.cbm_sqlite import get_generation_lock_path
from mcp_server.worktree_resolver import (
    WorktreeIdentity,
    WorktreeType,
    clear_resolver_cache,
    resolve_database_route,
    resolve_worktree_identity,
)

logger = logging.getLogger("pi_lite.worktree_manager")


class CleanupDisposition(str, Enum):
    """Result disposition of a worktree cleanup attempt."""
    REMOVED = "removed"
    REFUSED_ACTIVE_CWD = "refused_active_cwd"
    REFUSED_DIRTY_WORKTREE = "refused_dirty_worktree"
    REFUSED_UNMERGED_BRANCH = "refused_unmerged_branch"
    REFUSED_ACTIVE_LEASE = "refused_active_lease"
    REFUSED_NOT_A_WORKTREE = "refused_not_a_worktree"
    ERROR = "error"


@dataclass(frozen=True)
class WorktreeCreateResult:
    """Result of creating an ephemeral worktree."""
    success: bool
    worktree_path: str
    branch_name: str
    head_commit: Optional[str]
    canonical_root: str
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class WorktreeCleanupResult:
    """Result of attempting to safely clean up an ephemeral worktree."""
    success: bool
    disposition: CleanupDisposition
    worktree_path: str
    branch_name: Optional[str]
    reason: Optional[str] = None
    dirty_files: List[str] = None
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["disposition"] = self.disposition.value
        return d


def ensure_worktree_ignored(canonical_root: Union[str, Path]) -> bool:
    """
    Ensures .worktrees/ is excluded from git tracking via .git/info/exclude.
    Prevents workspace clutter without dirtying tracked .gitignore files.
    """
    canon = Path(canonical_root).resolve()
    exclude_file = canon / ".git" / "info" / "exclude"
    if not exclude_file.parent.exists():
        return False

    pattern = ".worktrees/"
    try:
        content = exclude_file.read_text(encoding="utf-8") if exclude_file.exists() else ""
        if pattern not in content.splitlines():
            with open(exclude_file, "a", encoding="utf-8") as f:
                if content and not content.endswith("\n"):
                    f.write("\n")
                f.write(f"{pattern}\n")
            logger.info("Added %s to %s", pattern, exclude_file)
        return True
    except Exception as exc:
        logger.warning("Failed to update exclude file %s: %s", exclude_file, exc)
        return False


def sanitize_branch_slug(branch_name: str) -> str:
    """Converts a branch name into a safe directory name."""
    slug = re.sub(r"[^a-zA-Z0-9_\-\.]", "-", branch_name)
    return slug.strip("-")


def create_worktree(
    repo_path: Union[str, Path],
    branch_name: str,
    base_ref: Optional[str] = None,
    worktree_dir: Optional[Union[str, Path]] = None,
    timeout_sec: float = 10.0,
) -> WorktreeCreateResult:
    """
    Safely creates an ephemeral feature worktree in <canonical_root>/.worktrees/<slug>.
    """
    ident = resolve_worktree_identity(repo_path)
    if not ident.is_git or not ident.canonical_root:
        return WorktreeCreateResult(
            success=False,
            worktree_path="",
            branch_name=branch_name,
            head_commit=None,
            canonical_root=str(repo_path),
            error=f"Not a valid Git repository: {repo_path}",
        )

    canonical_root = Path(ident.canonical_root).resolve()
    ensure_worktree_ignored(canonical_root)

    slug = sanitize_branch_slug(branch_name)
    if worktree_dir:
        target_path = Path(worktree_dir).resolve()
    else:
        target_path = canonical_root / ".worktrees" / slug

    if target_path.exists():
        return WorktreeCreateResult(
            success=False,
            worktree_path=str(target_path),
            branch_name=branch_name,
            head_commit=None,
            canonical_root=str(canonical_root),
            error=f"Target worktree path already exists: {target_path}",
        )

    target_path.parent.mkdir(parents=True, exist_ok=True)

    # Check if branch already exists
    proc_check = subprocess.run(
        ["git", "-C", str(canonical_root), "rev-parse", "--verify", f"refs/heads/{branch_name}"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    branch_exists = (proc_check.returncode == 0)

    if branch_exists:
        cmd = ["git", "-C", str(canonical_root), "worktree", "add", str(target_path), branch_name]
    else:
        base = base_ref or "HEAD"
        cmd = ["git", "-C", str(canonical_root), "worktree", "add", "-b", branch_name, str(target_path), base]

    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return WorktreeCreateResult(
            success=False,
            worktree_path=str(target_path),
            branch_name=branch_name,
            head_commit=None,
            canonical_root=str(canonical_root),
            error=f"git worktree add timed out after {timeout_sec}s",
        )
    except Exception as exc:
        return WorktreeCreateResult(
            success=False,
            worktree_path=str(target_path),
            branch_name=branch_name,
            head_commit=None,
            canonical_root=str(canonical_root),
            error=str(exc),
        )

    if proc.returncode != 0:
        return WorktreeCreateResult(
            success=False,
            worktree_path=str(target_path),
            branch_name=branch_name,
            head_commit=None,
            canonical_root=str(canonical_root),
            error=proc.stderr.strip() or proc.stdout.strip(),
        )

    clear_resolver_cache()
    wt_ident = resolve_worktree_identity(target_path)
    return WorktreeCreateResult(
        success=True,
        worktree_path=str(target_path),
        branch_name=branch_name,
        head_commit=wt_ident.head_commit,
        canonical_root=str(canonical_root),
        error=None,
    )


def safe_remove_worktree(
    worktree_path: Union[str, Path],
    target_merge_branch: Optional[str] = "main",
    require_merged: bool = True,
    active_cwds: Optional[List[str]] = None,
    delete_branch: bool = True,
    timeout_sec: float = 10.0,
    custom_cache_root: Optional[Union[str, Path]] = None,
) -> WorktreeCleanupResult:
    """
    Safely cleans up an ephemeral worktree with strict fail-closed safety checks.

    Safety Invariants:
    1. Prohibits force deletion (`--force` is strictly forbidden).
    2. Refuses deletion if worktree matches current process CWD or any explicitly supplied active_cwds (including child paths).
    3. Refuses deletion if tracked or untracked changes exist in the worktree.
    4. Refuses deletion if branch is unmerged into target_merge_branch.
    5. Refuses deletion if a reader lease or lockfile is active on the database.
    """
    wt_p = Path(worktree_path).resolve()
    wt_str = str(wt_p)

    # Always use live uncached identity for lifecycle decisions
    ident = resolve_worktree_identity(wt_p, use_cache=False)
    if not ident.is_git or not ident.is_linked:
        return WorktreeCleanupResult(
            success=False,
            disposition=CleanupDisposition.REFUSED_NOT_A_WORKTREE,
            worktree_path=wt_str,
            branch_name=ident.branch,
            reason=f"Path is not a secondary linked Git worktree: {wt_str}",
        )

    canonical_root = Path(ident.canonical_root).resolve()

    # Rule 1: Active CWD Check
    curr_cwd = Path(os.getcwd()).resolve()
    prohibited_cwds = [curr_cwd]
    if active_cwds:
        prohibited_cwds.extend([Path(p).resolve() for p in active_cwds])

    for act in prohibited_cwds:
        if wt_p == act or wt_p in act.parents:
            return WorktreeCleanupResult(
                success=False,
                disposition=CleanupDisposition.REFUSED_ACTIVE_CWD,
                worktree_path=wt_str,
                branch_name=ident.branch,
                reason=f"Worktree is currently in active use by process CWD ({act})",
            )

    # Rule 2: Dirty Status Check
    proc_st = subprocess.run(
        ["git", "-C", wt_str, "status", "--porcelain=v1", "-uall"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if proc_st.returncode != 0:
        return WorktreeCleanupResult(
            success=False,
            disposition=CleanupDisposition.ERROR,
            worktree_path=wt_str,
            branch_name=ident.branch,
            error=f"git status failed: {proc_st.stderr.strip()}",
        )

    dirty_lines = [line.strip() for line in proc_st.stdout.splitlines() if line.strip()]
    if dirty_lines:
        return WorktreeCleanupResult(
            success=False,
            disposition=CleanupDisposition.REFUSED_DIRTY_WORKTREE,
            worktree_path=wt_str,
            branch_name=ident.branch,
            reason=f"Worktree has {len(dirty_lines)} uncommitted changes; refusing non-destructive cleanup",
            dirty_files=dirty_lines,
        )

    # Rule 3: Merge Status Check
    if require_merged and target_merge_branch and ident.branch:
        # Check if HEAD is an ancestor of target_merge_branch
        proc_anc = subprocess.run(
            ["git", "-C", str(canonical_root), "merge-base", "--is-ancestor", ident.head_commit or "HEAD", target_merge_branch],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        if proc_anc.returncode != 0:
            return WorktreeCleanupResult(
                success=False,
                disposition=CleanupDisposition.REFUSED_UNMERGED_BRANCH,
                worktree_path=wt_str,
                branch_name=ident.branch,
                reason=f"Branch '{ident.branch}' is not merged into '{target_merge_branch}'; unmerged work must be preserved",
            )

    # Rule 4: Active Reader Lease & Lockfile Safety
    # Check effective database route and dedicated worktree database lockfiles
    pid = wt_str.replace("/", "-").strip("-")
    candidate_db_paths: List[Path] = []
    if custom_cache_root:
        candidate_db_paths.append(Path(custom_cache_root) / f"{pid}.db")
    else:
        candidate_db_paths.append(Path.home() / ".cache" / "codebase-memory-mcp" / f"{pid}.db")

    route = resolve_database_route(wt_p, custom_cache_root=custom_cache_root)
    if route.db_path:
        candidate_db_paths.append(Path(route.db_path))

    seen_paths = set()
    unique_candidates: List[Path] = []
    for p in candidate_db_paths:
        norm = os.path.normpath(str(p))
        if norm not in seen_paths:
            seen_paths.add(norm)
            unique_candidates.append(Path(norm))

    acquired_locks: List[tuple[int, Path]] = []
    try:
        # Open/create stable lock files and acquire non-blocking EXCLUSIVE locks
        for db_path in unique_candidates:
            lock_file = get_generation_lock_path(db_path)
            lock_file.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(str(lock_file), os.O_CREAT | os.O_RDWR)
            try:
                # Fails with BlockingIOError if any process holds LOCK_SH (reader lease) or LOCK_EX
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired_locks.append((fd, lock_file))
            except (OSError, BlockingIOError):
                os.close(fd)
                return WorktreeCleanupResult(
                    success=False,
                    disposition=CleanupDisposition.REFUSED_ACTIVE_LEASE,
                    worktree_path=wt_str,
                    branch_name=ident.branch,
                    reason=f"Active reader lease or lock held on generation lockfile: {lock_file}",
                )

        # Safe removal (Never use --force!) held strictly under the exclusive locks above
        proc_rm = subprocess.run(
            ["git", "-C", str(canonical_root), "worktree", "remove", wt_str],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        if proc_rm.returncode != 0:
            return WorktreeCleanupResult(
                success=False,
                disposition=CleanupDisposition.ERROR,
                worktree_path=wt_str,
                branch_name=ident.branch,
                error=f"git worktree remove failed: {proc_rm.stderr.strip()}",
            )

        # Prune worktree metadata in .git
        subprocess.run(["git", "-C", str(canonical_root), "worktree", "prune"], check=False)

        # Delete branch if requested and fully merged (-d only, never -D!)
        branch_deleted = False
        if delete_branch and ident.branch:
            proc_del = subprocess.run(
                ["git", "-C", str(canonical_root), "branch", "-d", ident.branch],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            branch_deleted = (proc_del.returncode == 0)

        clear_resolver_cache()

        return WorktreeCleanupResult(
            success=True,
            disposition=CleanupDisposition.REMOVED,
            worktree_path=wt_str,
            branch_name=ident.branch,
            reason=f"Worktree removed cleanly; branch {'deleted' if branch_deleted else 'retained'}",
        )
    finally:
        # Release all exclusive locks and close descriptors only AFTER worktree removal completes
        for fd, lock_file in acquired_locks:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(fd)
            except OSError:
                pass
