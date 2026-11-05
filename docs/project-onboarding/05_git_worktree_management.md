# 05. Git Worktree Management & Database Safety

Git worktrees (`git worktree add`) allow developers and AI agents to work on multiple feature branches simultaneously in isolated directories while sharing a single underlying Git repository.

This document describes how Pi Lite manages worktree lifecycles, and explains the critical safety invariants governing database sharing between worktrees.

---

## 1. Worktree Directory Architecture

To prevent desktop and repository clutter, Pi Lite establishes a standardized hidden directory for all ephemeral worktrees:

```
my-project/
├── .git/                     # Canonical Git repository & common directory
├── .worktrees/               # Dedicated ephemeral worktree hub (excluded from Git)
│   ├── feature-auth-revamp/  # Worktree 1 (linked to branch feat/auth-revamp)
│   ├── fix-session-timeout/  # Worktree 2 (linked to branch fix/timeout)
│   └── perf-cache-tuning/    # Worktree 3 (linked to branch perf/cache)
├── app/
└── tests/
```

### Git Exclusion Guarantee
Ephemeral worktrees must never be accidentally tracked by the primary repository. Pi Lite ensures `.worktrees/` is added to `<canonical_root>/.git/info/exclude` upon worktree creation, keeping the working tree clean without modifying the tracked `.gitignore` file.

---

## 2. Crucial Distinction: Working-Tree Overlay vs. Divergent Branch

Understanding this distinction is the cornerstone of Pi Lite's multi-worktree architecture:

```mermaid
flowchart TD
    subgraph CommitMatching["Scenario A: Same Commit (Shared DB Allowed)"]
        A1["Primary Repo (Commit A)"]
        A2["Worktree 1 (Commit A + local unstaged diffs)"]
        A1 -.->|"Shares Base DB"| DB1["my-project.db (Commit A)"]
        A2 -.->|"Shares Base DB + Applies WorkingTreeOverlay"| DB1
    end

    subgraph DivergentBranch["Scenario B: Different Commit (Shared DB FORBIDDEN)"]
        B1["Primary Repo (Commit A)"]
        B2["Worktree 2 (Commit B - 15 commits ahead)"]
        B1 -.->|"Valid"| DB2["my-project.db (Commit A)"]
        B2 x-.-x|"REJECTED (Divergent fallback to CLI)"| DB2
    end
```

### Uncommitted Working-Tree Overlay
When Worktree 1 is on the **same commit** as the primary repository, their underlying committed codebase is 100% identical. Any unstaged or staged edits in Worktree 1 represent active working-tree modifications. `WorkingTreeOverlay` analyzes those local file diffs and layers them dynamically over the base graph. This is completely safe and typically operates in $<70$ ms (observed benchmark).

### Divergent Committed Branch
When Worktree 2 is on a **different commit** (e.g. branched weeks ago, rebased, or ahead by multiple commits), dozens of functions and modules may have been committed, refactored, or renamed. `WorkingTreeOverlay` only analyzes uncommitted diffs relative to `HEAD`; it does **not** recalculate differences between Commit A and Commit B. Blindly reusing the primary database for Worktree 2 would return a stale, corrupted code graph.

> [!WARNING]
> **The Git Common-Directory Trap: `.git` Sharing is NOT Sufficient**
> While all Git worktrees share the canonical `.git` common directory, **sharing `.git` does NOT authorize database sharing**.
> - If Worktree 2 is on branch `feat/branch-b` at commit `B`, while the primary SQLite database was compiled at commit `A`:
>   - `WorkingTreeOverlay` only parses working-tree diffs against `HEAD` (commit `B`).
>   - It does **not** evaluate the committed delta between `A` and `B`.
>   - Reusing database `A` for commit `B` yields corrupted AST queries and hallucinated callers.
> - **The Invariant**: Pi Lite requires an exact commit match: `worktree_head_sha == indexed_commit_sha`. If the commits differ, Pi Lite immediately classifies the route as `RouteType.DIVERGENT_FALLBACK` and falls back to independent CBM CLI execution, prioritizing graph correctness over speed.

---

## 3. The Commit-Matching Invariant (`RouteType`)

Pi Lite enforces the commit-matching safety invariant via `resolve_database_route()`:

| Disposition | Condition | Engine Action | Latency |
|---|---|---|:---:|
| **`RouteType.DIRECT`** | Workspace has its own indexed SQLite database | Queries local SQLite database directly | ~1.1 ms p50 (observed) |
| **`RouteType.SHARED_PRIMARY`** | Worktree `HEAD` SHA matches primary repository's indexed commit | Reuses primary SQLite database; applies local `WorkingTreeOverlay` | $<70$ ms (observed) |
| **`RouteType.DIVERGENT_FALLBACK`** | Worktree `HEAD` SHA differs from primary indexed commit | **Strictly refuses to alias**; falls back safely to CBM CLI | ~1.4 s |
| **`RouteType.NON_GIT`** | Directory is not part of a Git repository | Direct query if DB exists; otherwise CLI fallback | Variable |

---

## 4. Worktree Lifecycle Commands

### Creating an Ephemeral Worktree
Use the `worktree_manager` module to create an isolated worktree:

```python
from mcp_server.worktree_manager import create_worktree

result = create_worktree(
    repo_path="/path/to/my-project",
    branch_name="feat/token-revocation",
    base_ref="main"
)
# Creates worktree at: /path/to/my-project/.worktrees/feat-token-revocation
print("Created worktree at:", result.worktree_path)
```

---

## 5. Non-Destructive Fail-Closed Cleanup Rules

Pi Lite strictly forbids force-deletion (`git worktree remove --force` and `git branch -D` are prohibited).

When `safe_remove_worktree()` is called, it evaluates four safety checks before removing any folder:

1. **Active CWD Rule**:
   Refuses removal (`REFUSED_ACTIVE_CWD`) if the worktree matches the current process working directory or any explicitly supplied active worktree directories (`active_cwds`).
2. **Dirty Status Rule**:
   Runs `git status --porcelain`. If any uncommitted, staged, or untracked changes exist, refuses removal (`REFUSED_DIRTY_WORKTREE`) to ensure valuable work is never deleted.
3. **Unmerged Branch Rule**:
   Checks `git merge-base --is-ancestor HEAD <target_branch>`. If the branch has commits that have not been merged into `main`, refuses removal (`REFUSED_UNMERGED_BRANCH`) so unmerged work is preserved.
4. **Active Reader Lease Rule**:
   Attempts a non-blocking exclusive lock (`fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)`) against generation lock files for the database route. If active reader leases (`LOCK_SH`) or writer locks are held, refuses removal (`REFUSED_ACTIVE_LEASE`) while strictly preserving lockfile inodes.
5. **Clean Removal (Outcome)**:
   Only when all 4 safety checks pass will Pi Lite remove the worktree folder and safely delete the fully merged branch (`git branch -d`).

```python
from mcp_server.worktree_manager import safe_remove_worktree

result = safe_remove_worktree(
    worktree_path="/path/to/my-project/.worktrees/feat-token-revocation",
    target_merge_branch="main",
    require_merged=True
)

if not result.success:
    print(f"Cleanup refused: {result.disposition.value} - {result.reason}")
```

Proceed to **[06. Impact-Directed Testing](06_impact_directed_testing.md)**.
