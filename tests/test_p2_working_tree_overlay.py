"""
Tests for P2 — Working-Tree Symbol Graph Overlay in Pi Lite.

Verifies:
- Discovery of untracked Python modules (symbols discovered without commit)
- Working-tree modifications replacing stale committed symbols
- Staged vs Staged & Modified layer distinctions
- Deleted files having obsolete symbols removed from the effective graph
- Renamed files
- Excluded paths, .piignore, and symlink escape defenses
- Explicit parse error reporting on invalid syntax (no silent fallback)
- Integration with analyze_impact and trace_dependencies
"""

import os
import subprocess
import tempfile
from pathlib import Path
import pytest
from unittest.mock import AsyncMock, patch

from mcp_server.working_tree_overlay import WorkingTreeOverlay, WorkingTreeFileState
from mcp_server.cbm_client import CBMClient
from mcp_server.server import analyze_impact, trace_dependencies


@pytest.fixture
def temp_git_repo():
    """Creates a temporary initialized git repository."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        repo_path = Path(tmp_dir).resolve()
        subprocess.run(["git", "init"], cwd=str(repo_path), check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "Test User"], cwd=str(repo_path), check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(repo_path), check=True, capture_output=True)
        
        # Initial commit
        initial_file = repo_path / "README.md"
        initial_file.write_text("# Test Repo\n", encoding="utf-8")
        subprocess.run(["git", "add", "README.md"], cwd=str(repo_path), check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "Initial commit"], cwd=str(repo_path), check=True, capture_output=True)

        yield repo_path


# ==============================================================================
# 1. Unit Tests for WorkingTreeOverlay
# ==============================================================================

def test_untracked_module_symbol_discovery(temp_git_repo):
    """
    CRITICAL ACCEPTANCE TEST 1:
    A brand new Python module created without committing must have its symbols discovered.
    """
    overlay = WorkingTreeOverlay(temp_git_repo)
    new_module = temp_git_repo / "new_service.py"
    new_module.write_text(
        "class OrderService:\n"
        "    def create_order(self):\n"
        "        pass\n"
        "    async def cancel_order(self):\n"
        "        pass\n\n"
        "def helper_func():\n"
        "    pass\n",
        encoding="utf-8"
    )

    res = overlay.get_effective_file_analysis("new_service.py")
    assert res["status"] == "UNTRACKED"
    assert res["source_layer"] == "working_tree"
    assert res["is_deleted"] is False

    sym_names = [s["name"] for s in res["symbols"]]
    assert "OrderService" in sym_names
    assert "OrderService.create_order" in sym_names
    assert "OrderService.cancel_order" in sym_names
    assert "helper_func" in sym_names


def test_modified_module_replaces_stale_committed_symbols(temp_git_repo):
    """
    CRITICAL ACCEPTANCE TEST 2:
    Modifying an existing module causes working-tree symbols to replace committed symbols.
    """
    # 1. Commit baseline version with func_v1
    mod_path = temp_git_repo / "payment.py"
    mod_path.write_text("def process_payment_v1():\n    pass\n", encoding="utf-8")
    subprocess.run(["git", "add", "payment.py"], cwd=str(temp_git_repo), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Add payment v1"], cwd=str(temp_git_repo), check=True, capture_output=True)

    # 2. Modify in working tree: replace with func_v2
    mod_path.write_text("def process_payment_v2():\n    pass\n", encoding="utf-8")

    overlay = WorkingTreeOverlay(temp_git_repo)
    # Stale CBM symbols passed as committed baseline
    res = overlay.get_effective_file_analysis("payment.py", cbm_symbols=["payment.process_payment_v1"])

    assert res["status"] == "MODIFIED"
    assert res["source_layer"] == "working_tree"
    sym_names = [s["name"] for s in res["symbols"]]
    assert "process_payment_v2" in sym_names
    assert "process_payment_v1" not in sym_names  # Stale committed symbol MUST be replaced!


def test_staged_and_staged_modified_distinctions(temp_git_repo):
    """Verifies layered distinction between STAGED and STAGED_AND_MODIFIED files."""
    mod_path = temp_git_repo / "calc.py"
    mod_path.write_text("def calc_add(): pass\n", encoding="utf-8")
    subprocess.run(["git", "add", "calc.py"], cwd=str(temp_git_repo), check=True, capture_output=True)

    overlay = WorkingTreeOverlay(temp_git_repo)
    # File is staged
    res_staged = overlay.get_effective_file_analysis("calc.py")
    assert res_staged["status"] == "STAGED"
    assert res_staged["source_layer"] == "staged"

    # Modify it again in working tree
    mod_path.write_text("def calc_add(): pass\ndef calc_sub(): pass\n", encoding="utf-8")
    res_staged_mod = overlay.get_effective_file_analysis("calc.py")
    assert res_staged_mod["status"] == "STAGED_AND_MODIFIED"
    assert res_staged_mod["source_layer"] == "working_tree"
    syms = [s["name"] for s in res_staged_mod["symbols"]]
    assert "calc_add" in syms
    assert "calc_sub" in syms


def test_deleted_module_removes_obsolete_symbols(temp_git_repo):
    """
    CRITICAL ACCEPTANCE TEST 3:
    Deleting a module causes its old symbols to be removed from the effective graph.
    """
    # 1. Commit module
    mod_path = temp_git_repo / "obsolete.py"
    mod_path.write_text("def old_legacy_function(): pass\n", encoding="utf-8")
    subprocess.run(["git", "add", "obsolete.py"], cwd=str(temp_git_repo), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Add obsolete"], cwd=str(temp_git_repo), check=True, capture_output=True)

    # 2. Delete from disk
    mod_path.unlink()

    overlay = WorkingTreeOverlay(temp_git_repo)
    res = overlay.get_effective_file_analysis("obsolete.py", cbm_symbols=["obsolete.old_legacy_function"])
    assert res["status"] == "DELETED"
    assert res["is_deleted"] is True
    assert res["symbols"] == []  # Obsolete symbols removed from effective graph!


def test_renamed_module(temp_git_repo):
    """Verifies that renamed files in git status are recognized."""
    mod_path = temp_git_repo / "orig_name.py"
    mod_path.write_text("def renamed_fn(): pass\n", encoding="utf-8")
    subprocess.run(["git", "add", "orig_name.py"], cwd=str(temp_git_repo), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Commit orig"], cwd=str(temp_git_repo), check=True, capture_output=True)

    subprocess.run(["git", "mv", "orig_name.py", "new_name.py"], cwd=str(temp_git_repo), check=True, capture_output=True)
    overlay = WorkingTreeOverlay(temp_git_repo)
    res = overlay.get_effective_file_analysis("new_name.py")
    assert res["status"] in ("STAGED", "RENAMED")
    syms = [s["name"] for s in res["symbols"]]
    assert "renamed_fn" in syms


def test_path_safety_and_symlink_escape_rejection(temp_git_repo):
    """Verifies that symlinks pointing outside the repository root are rejected."""
    overlay = WorkingTreeOverlay(temp_git_repo)

    # Standard exclusions
    assert overlay.is_path_safe_and_eligible(temp_git_repo / ".venv" / "lib.py")[0] is False
    assert overlay.is_path_safe_and_eligible(temp_git_repo / "__pycache__" / "file.pyc")[0] is False

    # External symlink escape
    with tempfile.TemporaryDirectory() as outside_dir:
        outside_file = Path(outside_dir) / "secret.py"
        outside_file.write_text("def secret(): pass\n")
        
        symlink_path = temp_git_repo / "escaped_symlink.py"
        os.symlink(str(outside_file), str(symlink_path))

        safe, reason = overlay.is_path_safe_and_eligible(symlink_path)
        assert safe is False
        assert "Symlink escape" in reason


def test_piignore_exclusion(temp_git_repo):
    """Verifies that patterns declared in .piignore are excluded."""
    piignore = temp_git_repo / ".piignore"
    piignore.write_text("scratch/\nignored_tool.py\n", encoding="utf-8")

    overlay = WorkingTreeOverlay(temp_git_repo)
    assert overlay.is_path_safe_and_eligible(temp_git_repo / "scratch" / "test.py")[0] is False
    assert overlay.is_path_safe_and_eligible(temp_git_repo / "ignored_tool.py")[0] is False
    assert overlay.is_path_safe_and_eligible(temp_git_repo / "allowed.py")[0] is True


def test_parse_failure_reports_explicit_error(temp_git_repo):
    """Verifies that invalid syntax fails closed with explicit parse_error."""
    broken_file = temp_git_repo / "syntax_error.py"
    broken_file.write_text("def invalid_syntax(:\n    pass\n", encoding="utf-8")

    overlay = WorkingTreeOverlay(temp_git_repo)
    res = overlay.get_effective_file_analysis("syntax_error.py")
    assert res["symbols"] == []
    assert res["parse_error"] is not None
    assert "SyntaxError" in res["parse_error"]


# ==============================================================================
# 2. Integration Tests with CBMClient and MCP Tools
# ==============================================================================

@pytest.mark.asyncio
async def test_cbm_client_inspect_untracked_module(temp_git_repo):
    """Verifies that CBMClient.inspect_file discovers symbols in an untracked file."""
    untracked = temp_git_repo / "untracked_helper.py"
    untracked.write_text("def do_something_useful():\n    return 42\n", encoding="utf-8")

    client = CBMClient()
    # Mock query_graph to simulate CBM returning nothing for unindexed repo
    with patch.object(client, "execute", wraps=client.execute) as mock_exec:
        res = await client.execute("inspect_file", {
            "path": str(untracked),
            "workspace": str(temp_git_repo),
            "project": "test-project"
        })
        assert "untracked_helper.do_something_useful" in res["symbols"]
        assert res["status"] == "UNTRACKED"
        assert res["source_layer"] == "working_tree"


@pytest.mark.asyncio
async def test_cbm_client_analyze_file_impact_untracked_module(temp_git_repo):
    """
    Verifies that analyze_file_impact populates per_symbol_summary for an untracked module,
    preventing the 'No symbols were indexed or found' warning.
    """
    untracked = temp_git_repo / "untracked_calc.py"
    untracked.write_text("def multiply(a, b):\n    return a * b\n", encoding="utf-8")

    client = CBMClient()
    res = await client.execute("analyze_file_impact", {
        "file_path": str(untracked),
        "workspace": str(temp_git_repo),
        "project": "test-project"
    })
    assert len(res["symbols"]) >= 1
    assert "untracked_calc.multiply" in res["per_symbol_summary"]
    assert res["status"] == "UNTRACKED"
    assert res["source_layer"] == "working_tree"
    assert res["warnings"] == []


@pytest.mark.asyncio
async def test_cbm_client_analyze_file_impact_deleted_module(temp_git_repo):
    """Verifies that analyze_file_impact recognizes deleted files and removes obsolete symbols."""
    # File does not exist on disk
    deleted_path = temp_git_repo / "non_existent.py"

    client = CBMClient()
    res = await client.execute("analyze_file_impact", {
        "file_path": str(deleted_path),
        "workspace": str(temp_git_repo),
        "project": "test-project"
    })
    assert res["status"] == "DELETED"
    assert res["symbols"] == []
    assert res["per_symbol_summary"] == {}
    assert "deleted in working tree" in res["warnings"][0]

