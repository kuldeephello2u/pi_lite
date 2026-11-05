"""
Git Worktree Identity Resolver and Diagnostics for Pi Lite (Phase 11A)

Provides deterministic, sub-millisecond detection and diagnostics of Git worktree
identities across primary repositories, secondary linked worktrees, and non-git paths.

Enforces Phase 11 safety rules:
- Authoritative identification of canonical Git common directory vs active worktree root.
- Verification of active HEAD commit SHA and branch name.
- Structural distinction between PRIMARY_ROOT and LINKED_WORKTREE.
- Bounded asynchronous and synchronous execution preventing session hangs.
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass
from enum import Enum
import logging
import os
from pathlib import Path
import subprocess
import time
from typing import Any, Dict, List, Optional, Tuple, Union

logger = logging.getLogger("pi_lite.worktree_resolver")

_RESOLVER_CACHE: Dict[str, Tuple[float, "WorktreeIdentity"]] = {}
_CACHE_TTL_SECONDS = 2.0


class WorktreeType(str, Enum):
    """Structural type of a Git workspace or worktree."""
    PRIMARY_ROOT = "primary_root"
    LINKED_WORKTREE = "linked_worktree"
    NON_GIT = "non_git"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class WorktreeIdentity:
    """Immutable identity and metadata of a Git worktree."""
    path: str
    worktree_root: Optional[str]
    git_common_dir: Optional[str]
    git_dir: Optional[str]
    canonical_root: Optional[str]
    head_commit: Optional[str]
    branch: Optional[str]
    worktree_type: WorktreeType
    is_git: bool
    is_worktree: bool
    is_linked: bool
    worktree_name: Optional[str]
    resolution_time_ms: float
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        """Convert identity to JSON-serializable dictionary."""
        d = asdict(self)
        d["worktree_type"] = self.worktree_type.value
        return d


def clear_resolver_cache() -> None:
    """Clear in-memory identity resolution cache."""
    global _RESOLVER_CACHE
    _RESOLVER_CACHE.clear()


def _get_target_dir(target_path: Union[str, Path]) -> str:
    """Resolve target path to an existing directory for git -C execution."""
    p = os.path.abspath(os.path.expanduser(str(target_path)))
    if os.path.isdir(p):
        return p
    parent = os.path.dirname(p)
    return parent if os.path.isdir(parent) else p


def resolve_worktree_identity(
    target_path: Union[str, Path],
    timeout_sec: float = 2.0,
    use_cache: bool = True,
) -> WorktreeIdentity:
    """
    Synchronously resolve Git worktree identity for a target file or directory.

    Guarantees bounded execution within timeout_sec and returns a well-formed
    WorktreeIdentity regardless of git status or filesystem anomalies.
    """
    t_start = time.perf_counter()
    norm_path = os.path.abspath(os.path.expanduser(str(target_path)))

    if use_cache:
        cached = _RESOLVER_CACHE.get(norm_path)
        if cached:
            ts, identity = cached
            if (time.time() - ts) < _CACHE_TTL_SECONDS:
                return identity

    cmd_dir = _get_target_dir(norm_path)

    # Fast-path check: if target path does not exist, return NON_GIT with error
    if not os.path.exists(norm_path):
        elapsed = (time.perf_counter() - t_start) * 1000.0
        ident = WorktreeIdentity(
            path=norm_path,
            worktree_root=None,
            git_common_dir=None,
            git_dir=None,
            canonical_root=None,
            head_commit=None,
            branch=None,
            worktree_type=WorktreeType.NON_GIT,
            is_git=False,
            is_worktree=False,
            is_linked=False,
            worktree_name=None,
            resolution_time_ms=elapsed,
            error=f"Path does not exist: {norm_path}",
        )
        if use_cache:
            _RESOLVER_CACHE[norm_path] = (time.time(), ident)
        return ident

    if not os.path.exists(cmd_dir):
        elapsed = (time.perf_counter() - t_start) * 1000.0
        ident = WorktreeIdentity(
            path=norm_path,
            worktree_root=None,
            git_common_dir=None,
            git_dir=None,
            canonical_root=None,
            head_commit=None,
            branch=None,
            worktree_type=WorktreeType.NON_GIT,
            is_git=False,
            is_worktree=False,
            is_linked=False,
            worktree_name=None,
            resolution_time_ms=elapsed,
            error=f"Directory does not exist: {cmd_dir}",
        )
        if use_cache:
            _RESOLVER_CACHE[norm_path] = (time.time(), ident)
        return ident

    # Query git rev-parse with all needed attributes in a single roundtrip
    cmd = [
        "git",
        "-C",
        cmd_dir,
        "rev-parse",
        "--show-toplevel",
        "--git-common-dir",
        "--git-dir",
        "HEAD",
        "--abbrev-ref",
        "HEAD",
    ]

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
        elapsed = (time.perf_counter() - t_start) * 1000.0
        return WorktreeIdentity(
            path=norm_path,
            worktree_root=None,
            git_common_dir=None,
            git_dir=None,
            canonical_root=None,
            head_commit=None,
            branch=None,
            worktree_type=WorktreeType.UNKNOWN,
            is_git=False,
            is_worktree=False,
            is_linked=False,
            worktree_name=None,
            resolution_time_ms=elapsed,
            error=f"Git command timed out after {timeout_sec}s",
        )
    except Exception as exc:
        elapsed = (time.perf_counter() - t_start) * 1000.0
        return WorktreeIdentity(
            path=norm_path,
            worktree_root=None,
            git_common_dir=None,
            git_dir=None,
            canonical_root=None,
            head_commit=None,
            branch=None,
            worktree_type=WorktreeType.UNKNOWN,
            is_git=False,
            is_worktree=False,
            is_linked=False,
            worktree_name=None,
            resolution_time_ms=elapsed,
            error=str(exc),
        )

    elapsed = (time.perf_counter() - t_start) * 1000.0

    if proc.returncode != 0:
        err = proc.stderr.strip()
        ident = WorktreeIdentity(
            path=norm_path,
            worktree_root=None,
            git_common_dir=None,
            git_dir=None,
            canonical_root=None,
            head_commit=None,
            branch=None,
            worktree_type=WorktreeType.NON_GIT,
            is_git=False,
            is_worktree=False,
            is_linked=False,
            worktree_name=None,
            resolution_time_ms=elapsed,
            error=err if "not a git repository" not in err.lower() else None,
        )
        if use_cache:
            _RESOLVER_CACHE[norm_path] = (time.time(), ident)
        return ident

    lines = proc.stdout.strip().splitlines()
    if len(lines) < 4:
        ident = WorktreeIdentity(
            path=norm_path,
            worktree_root=None,
            git_common_dir=None,
            git_dir=None,
            canonical_root=None,
            head_commit=None,
            branch=None,
            worktree_type=WorktreeType.UNKNOWN,
            is_git=True,
            is_worktree=False,
            is_linked=False,
            worktree_name=None,
            resolution_time_ms=elapsed,
            error=f"Unexpected git rev-parse output format: {lines}",
        )
        return ident

    wt_root = os.path.normpath(lines[0].strip())
    raw_common_dir = lines[1].strip()
    raw_git_dir = lines[2].strip()
    head_sha = lines[3].strip()
    branch_ref = lines[4].strip() if len(lines) > 4 else None

    # Normalize git_common_dir and git_dir relative to cmd_dir (cwd of git execution) if needed
    if os.path.isabs(raw_common_dir):
        git_common_dir = os.path.normpath(raw_common_dir)
    else:
        git_common_dir = os.path.normpath(os.path.join(cmd_dir, raw_common_dir))

    if os.path.isabs(raw_git_dir):
        git_dir = os.path.normpath(raw_git_dir)
    else:
        git_dir = os.path.normpath(os.path.join(cmd_dir, raw_git_dir))

    # Derive canonical_root from git_common_dir
    # In standard Git, git_common_dir is <canonical_root>/.git
    if os.path.basename(git_common_dir) == ".git":
        canonical_root = os.path.dirname(git_common_dir)
    else:
        canonical_root = wt_root

    # Determine worktree type: linked worktree vs primary root
    dot_git = os.path.join(wt_root, ".git")
    is_linked = os.path.isfile(dot_git) or (git_dir != git_common_dir)

    worktree_type = WorktreeType.LINKED_WORKTREE if is_linked else WorktreeType.PRIMARY_ROOT
    branch = None if (branch_ref == "HEAD" or not branch_ref) else branch_ref
    wt_name = os.path.basename(wt_root)

    ident = WorktreeIdentity(
        path=norm_path,
        worktree_root=wt_root,
        git_common_dir=git_common_dir,
        git_dir=git_dir,
        canonical_root=canonical_root,
        head_commit=head_sha,
        branch=branch,
        worktree_type=worktree_type,
        is_git=True,
        is_worktree=True,
        is_linked=is_linked,
        worktree_name=wt_name,
        resolution_time_ms=elapsed,
        error=None,
    )

    if use_cache:
        _RESOLVER_CACHE[norm_path] = (time.time(), ident)

    return ident


async def resolve_worktree_identity_async(
    target_path: Union[str, Path],
    timeout_sec: float = 2.0,
    use_cache: bool = True,
) -> WorktreeIdentity:
    """
    Asynchronously resolve Git worktree identity using non-blocking subprocess execution.
    """
    t_start = time.perf_counter()
    norm_path = os.path.abspath(os.path.expanduser(str(target_path)))

    if use_cache:
        cached = _RESOLVER_CACHE.get(norm_path)
        if cached:
            ts, identity = cached
            if (time.time() - ts) < _CACHE_TTL_SECONDS:
                return identity

    cmd_dir = _get_target_dir(norm_path)

    if not os.path.exists(norm_path):
        elapsed = (time.perf_counter() - t_start) * 1000.0
        ident = WorktreeIdentity(
            path=norm_path,
            worktree_root=None,
            git_common_dir=None,
            git_dir=None,
            canonical_root=None,
            head_commit=None,
            branch=None,
            worktree_type=WorktreeType.NON_GIT,
            is_git=False,
            is_worktree=False,
            is_linked=False,
            worktree_name=None,
            resolution_time_ms=elapsed,
            error=f"Path does not exist: {norm_path}",
        )
        if use_cache:
            _RESOLVER_CACHE[norm_path] = (time.time(), ident)
        return ident

    if not os.path.exists(cmd_dir):
        elapsed = (time.perf_counter() - t_start) * 1000.0
        ident = WorktreeIdentity(
            path=norm_path,
            worktree_root=None,
            git_common_dir=None,
            git_dir=None,
            canonical_root=None,
            head_commit=None,
            branch=None,
            worktree_type=WorktreeType.NON_GIT,
            is_git=False,
            is_worktree=False,
            is_linked=False,
            worktree_name=None,
            resolution_time_ms=elapsed,
            error=f"Directory does not exist: {cmd_dir}",
        )
        if use_cache:
            _RESOLVER_CACHE[norm_path] = (time.time(), ident)
        return ident

    cmd = [
        "git",
        "-C",
        cmd_dir,
        "rev-parse",
        "--show-toplevel",
        "--git-common-dir",
        "--git-dir",
        "HEAD",
        "--abbrev-ref",
        "HEAD",
    ]

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout_bytes, stderr_bytes = await asyncio.wait_for(
                proc.communicate(),
                timeout=timeout_sec,
            )
        except asyncio.TimeoutError:
            try:
                proc.kill()
                await proc.wait()
            except Exception:
                pass
            elapsed = (time.perf_counter() - t_start) * 1000.0
            return WorktreeIdentity(
                path=norm_path,
                worktree_root=None,
                git_common_dir=None,
                git_dir=None,
                canonical_root=None,
                head_commit=None,
                branch=None,
                worktree_type=WorktreeType.UNKNOWN,
                is_git=False,
                is_worktree=False,
                is_linked=False,
                worktree_name=None,
                resolution_time_ms=elapsed,
                error=f"Git command timed out after {timeout_sec}s",
            )
    except Exception as exc:
        elapsed = (time.perf_counter() - t_start) * 1000.0
        return WorktreeIdentity(
            path=norm_path,
            worktree_root=None,
            git_common_dir=None,
            git_dir=None,
            canonical_root=None,
            head_commit=None,
            branch=None,
            worktree_type=WorktreeType.UNKNOWN,
            is_git=False,
            is_worktree=False,
            is_linked=False,
            worktree_name=None,
            resolution_time_ms=elapsed,
            error=str(exc),
        )

    elapsed = (time.perf_counter() - t_start) * 1000.0
    stdout = stdout_bytes.decode("utf-8", errors="replace")
    stderr = stderr_bytes.decode("utf-8", errors="replace")

    if proc.returncode != 0:
        err = stderr.strip()
        ident = WorktreeIdentity(
            path=norm_path,
            worktree_root=None,
            git_common_dir=None,
            git_dir=None,
            canonical_root=None,
            head_commit=None,
            branch=None,
            worktree_type=WorktreeType.NON_GIT,
            is_git=False,
            is_worktree=False,
            is_linked=False,
            worktree_name=None,
            resolution_time_ms=elapsed,
            error=err if "not a git repository" not in err.lower() else None,
        )
        if use_cache:
            _RESOLVER_CACHE[norm_path] = (time.time(), ident)
        return ident

    lines = stdout.strip().splitlines()
    if len(lines) < 4:
        return WorktreeIdentity(
            path=norm_path,
            worktree_root=None,
            git_common_dir=None,
            git_dir=None,
            canonical_root=None,
            head_commit=None,
            branch=None,
            worktree_type=WorktreeType.UNKNOWN,
            is_git=True,
            is_worktree=False,
            is_linked=False,
            worktree_name=None,
            resolution_time_ms=elapsed,
            error=f"Unexpected git rev-parse output format: {lines}",
        )

    wt_root = os.path.normpath(lines[0].strip())
    raw_common_dir = lines[1].strip()
    raw_git_dir = lines[2].strip()
    head_sha = lines[3].strip()
    branch_ref = lines[4].strip() if len(lines) > 4 else None

    # Normalize git_common_dir and git_dir relative to cmd_dir (cwd of git execution) if needed
    if os.path.isabs(raw_common_dir):
        git_common_dir = os.path.normpath(raw_common_dir)
    else:
        git_common_dir = os.path.normpath(os.path.join(cmd_dir, raw_common_dir))

    if os.path.isabs(raw_git_dir):
        git_dir = os.path.normpath(raw_git_dir)
    else:
        git_dir = os.path.normpath(os.path.join(cmd_dir, raw_git_dir))

    if os.path.basename(git_common_dir) == ".git":
        canonical_root = os.path.dirname(git_common_dir)
    else:
        canonical_root = wt_root

    dot_git = os.path.join(wt_root, ".git")
    is_linked = os.path.isfile(dot_git) or (git_dir != git_common_dir)

    worktree_type = WorktreeType.LINKED_WORKTREE if is_linked else WorktreeType.PRIMARY_ROOT
    branch = None if (branch_ref == "HEAD" or not branch_ref) else branch_ref
    wt_name = os.path.basename(wt_root)

    ident = WorktreeIdentity(
        path=norm_path,
        worktree_root=wt_root,
        git_common_dir=git_common_dir,
        git_dir=git_dir,
        canonical_root=canonical_root,
        head_commit=head_sha,
        branch=branch,
        worktree_type=worktree_type,
        is_git=True,
        is_worktree=True,
        is_linked=is_linked,
        worktree_name=wt_name,
        resolution_time_ms=elapsed,
        error=None,
    )

    if use_cache:
        _RESOLVER_CACHE[norm_path] = (time.time(), ident)

    return ident


def list_repo_worktrees(
    repo_or_worktree_path: Union[str, Path],
    timeout_sec: float = 3.0,
) -> List[Dict[str, Any]]:
    """
    List all Git worktrees registered with the repository using git worktree list --porcelain.
    """
    cmd_dir = _get_target_dir(repo_or_worktree_path)
    if not os.path.exists(cmd_dir):
        return []

    cmd = ["git", "-C", cmd_dir, "worktree", "list", "--porcelain"]
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
    except Exception as exc:
        logger.warning("Failed to list git worktrees in %s: %s", cmd_dir, exc)
        return []

    if proc.returncode != 0:
        return []

    worktrees: List[Dict[str, Any]] = []
    current_wt: Dict[str, Any] = {}

    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            if current_wt.get("worktree"):
                worktrees.append(current_wt)
                current_wt = {}
            continue

        parts = line.split(" ", 1)
        key = parts[0]
        val = parts[1] if len(parts) > 1 else ""

        if key == "worktree":
            if current_wt.get("worktree"):
                worktrees.append(current_wt)
            current_wt = {"worktree": os.path.normpath(val), "is_bare": False, "is_locked": False, "is_prunable": False}
        elif key == "bare":
            current_wt["is_bare"] = True
        elif key == "HEAD":
            current_wt["head"] = val
        elif key == "branch":
            # Strip refs/heads/ prefix
            current_wt["branch"] = val.replace("refs/heads/", "")
        elif key == "detached":
            current_wt["branch"] = None
            current_wt["is_detached"] = True
        elif key == "locked":
            current_wt["is_locked"] = True
            current_wt["lock_reason"] = val
        elif key == "prunable":
            current_wt["is_prunable"] = True
            current_wt["prune_reason"] = val

    if current_wt.get("worktree"):
        worktrees.append(current_wt)

    return worktrees


def get_worktree_diagnostics(target_path: Union[str, Path]) -> Dict[str, Any]:
    """
    Generate comprehensive worktree identity diagnostics for a given path.

    Includes active identity, canonical root, list of all associated worktrees,
    and whether active HEAD matches the canonical root's HEAD.
    """
    ident = resolve_worktree_identity(target_path)
    if not ident.is_git:
        return {
            "is_git": False,
            "target_path": str(target_path),
            "error": ident.error or "Not a Git repository",
            "identity": ident.to_dict(),
        }

    all_wts = list_repo_worktrees(ident.worktree_root or str(target_path))

    # Identify primary worktree entry
    primary_entry = None
    for wt in all_wts:
        if ident.canonical_root and os.path.normpath(wt["worktree"]) == os.path.normpath(ident.canonical_root):
            primary_entry = wt
            break

    primary_head = primary_entry.get("head") if primary_entry else None
    is_head_matching_primary = (
        bool(ident.head_commit and primary_head and ident.head_commit == primary_head)
    )

    return {
        "is_git": True,
        "target_path": str(target_path),
        "identity": ident.to_dict(),
        "canonical_root": ident.canonical_root,
        "primary_head": primary_head,
        "is_head_matching_primary": is_head_matching_primary,
        "associated_worktrees_count": len(all_wts),
        "associated_worktrees": all_wts,
    }


class RouteType(str, Enum):
    """Routing disposition for CBM SQLite database access."""
    DIRECT = "direct"
    SHARED_PRIMARY = "shared_primary"
    DIVERGENT_FALLBACK = "divergent_fallback"
    NON_GIT = "non_git"


@dataclass(frozen=True)
class DatabaseRoute:
    """Resolved routing target for CBM database operations."""
    route_type: RouteType
    target_workspace: str
    target_project_id: str
    effective_workspace: str
    effective_project_id: str
    db_path: Optional[Path]
    is_aliased: bool
    is_safe: bool
    worktree_identity: WorktreeIdentity
    canonical_identity: Optional[WorktreeIdentity]
    indexed_commit: Optional[str]
    divergence_reason: Optional[str] = None
    resolution_time_ms: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        """Convert DatabaseRoute to JSON-serializable dictionary."""
        d = asdict(self)
        d["route_type"] = self.route_type.value
        d["db_path"] = str(self.db_path) if self.db_path else None
        d["worktree_identity"] = self.worktree_identity.to_dict()
        d["canonical_identity"] = self.canonical_identity.to_dict() if self.canonical_identity else None
        return d


def get_sidecar_path(db_path: Union[str, Path]) -> Path:
    """Returns sidecar metadata path for a CBM database."""
    p = Path(db_path).resolve()
    return p.with_name(f"{p.name}.meta.json")


def get_database_indexed_commit(db_path: Union[str, Path]) -> Optional[str]:
    """Reads recorded indexed commit from database sidecar metadata if available."""
    sidecar = get_sidecar_path(db_path)
    if not sidecar.exists():
        return None
    try:
        import json
        data = json.loads(sidecar.read_text(encoding="utf-8"))
        return data.get("indexed_commit") or data.get("commit_sha")
    except Exception as exc:
        logger.debug("Failed to read sidecar %s: %s", sidecar, exc)
        return None


def record_database_indexed_commit(
    db_path: Union[str, Path],
    commit_sha: str,
    root_path: str,
    project_id: Optional[str] = None,
) -> Path:
    """Atomically writes sidecar metadata recording the exact commit indexed by CBM."""
    import json
    sidecar = get_sidecar_path(db_path)
    sidecar.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "project_id": project_id or Path(db_path).stem,
        "root_path": os.path.abspath(root_path),
        "indexed_commit": commit_sha,
        "indexed_at": time.time(),
    }
    tmp_path = sidecar.with_name(f"{sidecar.name}.tmp.{time.time_ns()}")
    tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    os.replace(str(tmp_path), str(sidecar))
    return sidecar


def get_cbm_cache_db_path(project_id: str) -> Path:
    """Returns standard CBM SQLite database path for a project ID."""
    return Path.home() / ".cache" / "codebase-memory-mcp" / f"{project_id}.db"


def resolve_database_route(
    target_path_or_ws: Union[str, Path],
    timeout_sec: float = 2.0,
    custom_cache_root: Optional[Union[str, Path]] = None,
) -> DatabaseRoute:
    """
    Deterministically resolves the safe CBM SQLite database route for a workspace or file.

    Enforces Phase 11 Invariants:
    1. Direct Route: If the target workspace has its own valid SQLite database, routes directly.
    2. Shared Primary: If the target is a linked worktree whose HEAD exactly matches the canonical
       repository's HEAD or indexed commit, routes to the primary database with is_aliased=True.
    3. Divergent Fallback: If the worktree HEAD diverges from the primary HEAD / indexed commit,
       strictly refuses to alias and returns DIVERGENT_FALLBACK so caller uses CLI or independent index.
    4. Non-Git: If not in a git repo, routes directly if a DB exists.
    """
    t_start = time.perf_counter()
    ident = resolve_worktree_identity(target_path_or_ws, timeout_sec=timeout_sec)

    target_ws = ident.worktree_root or os.path.abspath(str(target_path_or_ws))
    target_project_id = str(target_ws).replace("/", "-").strip("-")

    def _db_for(pid: str) -> Path:
        if custom_cache_root:
            return Path(custom_cache_root) / f"{pid}.db"
        return get_cbm_cache_db_path(pid)

    own_db = _db_for(target_project_id)

    # 1. Non-git workspace
    if not ident.is_git:
        elapsed = (time.perf_counter() - t_start) * 1000.0
        return DatabaseRoute(
            route_type=RouteType.NON_GIT,
            target_workspace=target_ws,
            target_project_id=target_project_id,
            effective_workspace=target_ws,
            effective_project_id=target_project_id,
            db_path=own_db if own_db.exists() else None,
            is_aliased=False,
            is_safe=own_db.exists(),
            worktree_identity=ident,
            canonical_identity=None,
            indexed_commit=None,
            divergence_reason=None if own_db.exists() else "No indexed database found for non-git path",
            resolution_time_ms=elapsed,
        )

    # 2. Primary root repository
    if not ident.is_linked:
        elapsed = (time.perf_counter() - t_start) * 1000.0
        db_exists = own_db.exists()
        indexed_commit = get_database_indexed_commit(own_db) if db_exists else None
        return DatabaseRoute(
            route_type=RouteType.DIRECT,
            target_workspace=target_ws,
            target_project_id=target_project_id,
            effective_workspace=target_ws,
            effective_project_id=target_project_id,
            db_path=own_db if db_exists else None,
            is_aliased=False,
            is_safe=db_exists,
            worktree_identity=ident,
            canonical_identity=ident,
            indexed_commit=indexed_commit,
            divergence_reason=None if db_exists else f"Primary database not found at {own_db}",
            resolution_time_ms=elapsed,
        )

    # 3. Linked worktree
    # If the worktree has its own dedicated database, use it directly
    if own_db.exists():
        elapsed = (time.perf_counter() - t_start) * 1000.0
        indexed_commit = get_database_indexed_commit(own_db)
        return DatabaseRoute(
            route_type=RouteType.DIRECT,
            target_workspace=target_ws,
            target_project_id=target_project_id,
            effective_workspace=target_ws,
            effective_project_id=target_project_id,
            db_path=own_db,
            is_aliased=False,
            is_safe=True,
            worktree_identity=ident,
            canonical_identity=None,
            indexed_commit=indexed_commit,
            divergence_reason=None,
            resolution_time_ms=elapsed,
        )

    # Worktree has no dedicated DB -> Evaluate safe aliasing against canonical primary repository
    canonical_root = ident.canonical_root or target_ws
    canonical_project_id = str(canonical_root).replace("/", "-").strip("-")
    canonical_db = _db_for(canonical_project_id)

    if not canonical_db.exists():
        elapsed = (time.perf_counter() - t_start) * 1000.0
        return DatabaseRoute(
            route_type=RouteType.DIVERGENT_FALLBACK,
            target_workspace=target_ws,
            target_project_id=target_project_id,
            effective_workspace=target_ws,
            effective_project_id=target_project_id,
            db_path=None,
            is_aliased=False,
            is_safe=False,
            worktree_identity=ident,
            canonical_identity=None,
            indexed_commit=None,
            divergence_reason=f"Canonical database does not exist at {canonical_db}",
            resolution_time_ms=elapsed,
        )

    canon_ident = resolve_worktree_identity(canonical_root, timeout_sec=timeout_sec)
    indexed_commit = get_database_indexed_commit(canonical_db)
    reference_commit = indexed_commit or canon_ident.head_commit

    # Verification: Does the worktree HEAD match the primary indexed commit?
    wt_head = ident.head_commit
    if wt_head and reference_commit and wt_head == reference_commit:
        elapsed = (time.perf_counter() - t_start) * 1000.0
        return DatabaseRoute(
            route_type=RouteType.SHARED_PRIMARY,
            target_workspace=target_ws,
            target_project_id=target_project_id,
            effective_workspace=canonical_root,
            effective_project_id=canonical_project_id,
            db_path=canonical_db,
            is_aliased=True,
            is_safe=True,
            worktree_identity=ident,
            canonical_identity=canon_ident,
            indexed_commit=reference_commit,
            divergence_reason=None,
            resolution_time_ms=elapsed,
        )

    # Divergent commits -> MUST NOT alias! Fail closed to fallback
    elapsed = (time.perf_counter() - t_start) * 1000.0
    ref_short = reference_commit[:8] if reference_commit else "unknown"
    wt_short = wt_head[:8] if wt_head else "unknown"
    return DatabaseRoute(
        route_type=RouteType.DIVERGENT_FALLBACK,
        target_workspace=target_ws,
        target_project_id=target_project_id,
        effective_workspace=target_ws,
        effective_project_id=target_project_id,
        db_path=None,
        is_aliased=False,
        is_safe=False,
        worktree_identity=ident,
        canonical_identity=canon_ident,
        indexed_commit=indexed_commit,
        divergence_reason=f"Worktree HEAD ({wt_short}) diverges from canonical reference commit ({ref_short})",
        resolution_time_ms=elapsed,
    )
