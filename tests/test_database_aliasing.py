"""
Unit and Contract Tests for Phase 11B: Safe Database Aliasing for Matching Indexed Commits

Acceptance Gates Covered:
1. Gate 1: Two worktrees on the same commit safely reuse the primary database.
2. Gate 2: A divergent worktree cannot accidentally use an incompatible graph (fail-closed fallback).
3. Gate 3: Concurrent worktrees never contaminate each other's results (WorkingTreeOverlay isolation).
4. Sidecar metadata integration: Reliable verification of indexed commit SHA.
"""

import asyncio
import os
from pathlib import Path
import sqlite3
import subprocess
import time

import pytest

from mcp_server.cbm_client import CBMClient
from mcp_server.worktree_resolver import (
    DatabaseRoute,
    RouteType,
    clear_resolver_cache,
    get_database_indexed_commit,
    record_database_indexed_commit,
    resolve_database_route,
    resolve_worktree_identity,
)


@pytest.fixture(autouse=True)
def clean_cache():
    """Ensure resolver cache is clean for every test."""
    clear_resolver_cache()
    yield
    clear_resolver_cache()


def _init_dummy_cbm_sqlite_db(db_path: Path, project_id: str, root_path: str):
    """Initializes a minimal compliant CBM SQLite database for testing."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    cursor = conn.cursor()

    cursor.execute("CREATE TABLE projects (name TEXT PRIMARY KEY, indexed_at TEXT, root_path TEXT);")
    cursor.execute("INSERT INTO projects VALUES (?, datetime('now'), ?);", (project_id, os.path.abspath(root_path)))

    cursor.execute("""
        CREATE TABLE nodes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project TEXT NOT NULL,
            label TEXT NOT NULL,
            name TEXT NOT NULL,
            qualified_name TEXT NOT NULL,
            file_path TEXT DEFAULT '',
            start_line INTEGER DEFAULT 0,
            end_line INTEGER DEFAULT 0,
            properties TEXT DEFAULT '{}'
        );
    """)

    cursor.execute("""
        CREATE TABLE edges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project TEXT NOT NULL,
            source_id INTEGER,
            target_id INTEGER,
            type TEXT NOT NULL,
            properties TEXT DEFAULT '{}'
        );
    """)

    # Insert sample committed symbol
    cursor.execute(
        "INSERT INTO nodes (project, label, name, qualified_name, file_path, start_line, end_line) "
        "VALUES (?, 'Function', 'base_func', 'src.main.base_func', 'src/main.py', 1, 5);",
        (project_id,)
    )

    conn.commit()
    conn.close()


@pytest.fixture
def multi_worktree_setup(tmp_path):
    """
    Creates:
    1. Primary repo at commit A with an indexed CBM database.
    2. Worktree 1 at commit A (matching).
    3. Worktree 2 at commit B (divergent).
    """
    cache_dir = tmp_path / "cbm_cache"
    cache_dir.mkdir()

    primary = tmp_path / "repo_primary"
    primary.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=str(primary), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=str(primary), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(primary), check=True, capture_output=True)

    # Commit A
    (primary / "src").mkdir()
    (primary / "src" / "main.py").write_text("def base_func():\n    pass\n")
    subprocess.run(["git", "add", "."], cwd=str(primary), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Commit A"], cwd=str(primary), check=True, capture_output=True)
    proc_a = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(primary), check=True, capture_output=True, text=True)
    commit_a = proc_a.stdout.strip()

    # Create Primary CBM SQLite DB in custom cache
    primary_pid = str(primary.resolve()).replace("/", "-").strip("-")
    primary_db = cache_dir / f"{primary_pid}.db"
    _init_dummy_cbm_sqlite_db(primary_db, primary_pid, str(primary.resolve()))
    record_database_indexed_commit(primary_db, commit_a, str(primary.resolve()), primary_pid)

    # Worktree 1 on Commit A (matching)
    wt1 = tmp_path / "wt1_matching"
    subprocess.run(["git", "worktree", "add", "-b", "branch_a", str(wt1), commit_a], cwd=str(primary), check=True, capture_output=True)

    # Worktree 2 with new Commit B (divergent)
    wt2 = tmp_path / "wt2_divergent"
    subprocess.run(["git", "worktree", "add", "-b", "branch_b", str(wt2), commit_a], cwd=str(primary), check=True, capture_output=True)
    (wt2 / "src" / "main.py").write_text("def base_func():\n    pass\ndef new_divergent_func():\n    pass\n")
    subprocess.run(["git", "add", "."], cwd=str(wt2), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Commit B"], cwd=str(wt2), check=True, capture_output=True)
    proc_b = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(wt2), check=True, capture_output=True, text=True)
    commit_b = proc_b.stdout.strip()

    return {
        "cache_dir": cache_dir,
        "primary": primary,
        "primary_db": primary_db,
        "primary_pid": primary_pid,
        "commit_a": commit_a,
        "commit_b": commit_b,
        "wt1": wt1,
        "wt2": wt2,
    }


def test_gate1_matching_commit_safely_reuses_primary_database(multi_worktree_setup):
    """
    Acceptance Gate 1:
    Demonstrates that Worktree 1 on Commit A safely reuses the primary database
    with RouteType.SHARED_PRIMARY, is_aliased=True, and is_safe=True.
    """
    env = multi_worktree_setup
    route = resolve_database_route(env["wt1"], custom_cache_root=env["cache_dir"])

    assert route.route_type == RouteType.SHARED_PRIMARY
    assert route.is_aliased is True
    assert route.is_safe is True
    assert route.db_path == env["primary_db"]
    assert route.effective_workspace == str(env["primary"].resolve())
    assert route.effective_project_id == env["primary_pid"]
    assert route.indexed_commit == env["commit_a"]
    assert route.divergence_reason is None


def test_gate2_divergent_worktree_cannot_accidentally_use_incompatible_graph(multi_worktree_setup):
    """
    Acceptance Gate 2:
    Demonstrates that Worktree 2 on divergent Commit B strictly refuses to alias
    the primary database, returning RouteType.DIVERGENT_FALLBACK with is_safe=False.
    """
    env = multi_worktree_setup
    route = resolve_database_route(env["wt2"], custom_cache_root=env["cache_dir"])

    assert route.route_type == RouteType.DIVERGENT_FALLBACK
    assert route.is_aliased is False
    assert route.is_safe is False
    assert route.db_path is None
    assert route.divergence_reason is not None
    assert "diverges" in route.divergence_reason.lower()


@pytest.mark.asyncio
async def test_gate3_concurrent_worktrees_never_contaminate_each_other(multi_worktree_setup, monkeypatch):
    """
    Acceptance Gate 3:
    Demonstrates that two concurrent worktrees sharing the primary base database
    maintain absolute isolation. Working-tree changes in Worktree A do not appear
    in Worktree B, and vice-versa.
    """
    env = multi_worktree_setup

    # Create a second matching worktree on Commit A
    wt1_b = env["primary"].parent / "wt1_b_matching"
    subprocess.run(["git", "worktree", "add", "-b", "branch_a_clone", str(wt1_b), env["commit_a"]], cwd=str(env["primary"]), check=True, capture_output=True)

    # In wt1: add uncommitted function alpha()
    (env["wt1"] / "src" / "main.py").write_text("def base_func():\n    pass\ndef alpha_only_in_wt1():\n    pass\n")

    # In wt1_b: add uncommitted function beta()
    (wt1_b / "src" / "main.py").write_text("def base_func():\n    pass\ndef beta_only_in_wt1_b():\n    pass\n")

    client = CBMClient()
    # Point client get_db_path to our test cache_dir
    monkeypatch.setattr(client, "get_db_path", lambda pid: env["cache_dir"] / f"{pid}.db")
    monkeypatch.setattr("mcp_server.cbm_client.resolve_database_route", lambda ws: resolve_database_route(ws, custom_cache_root=env["cache_dir"]))

    # Execute inspect_file on wt1
    res1 = await client.execute("inspect_file", {"path": str(env["wt1"] / "src" / "main.py"), "workspace": str(env["wt1"])}, use_sqlite=True)
    symbols1 = [s["name"] for s in res1.get("symbols_data", [])]

    # Execute inspect_file on wt1_b
    res2 = await client.execute("inspect_file", {"path": str(wt1_b / "src" / "main.py"), "workspace": str(wt1_b)}, use_sqlite=True)
    symbols2 = [s["name"] for s in res2.get("symbols_data", [])]

    # Verification: Both share base_func from the base SQLite DB
    assert "base_func" in symbols1
    assert "base_func" in symbols2

    # Verification: wt1 has alpha, but NOT beta
    assert "alpha_only_in_wt1" in symbols1
    assert "beta_only_in_wt1_b" not in symbols1

    # Verification: wt1_b has beta, but NOT alpha
    assert "beta_only_in_wt1_b" in symbols2
    assert "alpha_only_in_wt1" not in symbols2


def test_sidecar_metadata_roundtrip(tmp_path):
    """Verifies that sidecar metadata records and reads exact commit SHA correctly."""
    db_file = tmp_path / "test.db"
    db_file.write_text("fake db")
    commit_sha = "a" * 40

    sidecar = record_database_indexed_commit(db_file, commit_sha, str(tmp_path), "test-project")
    assert sidecar.exists()

    read_commit = get_database_indexed_commit(db_file)
    assert read_commit == commit_sha
