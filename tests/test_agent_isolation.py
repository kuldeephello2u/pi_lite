"""tests.test_agent_isolation: Rigorous isolation and sandbox confinement test suite for Pi Lite.

Verifies:
1. Directory traversal prevention (../, ..\\) across file access and subprocesses.
2. Absolute path confinement ensuring agents cannot access filesystem nodes outside ephemeral worktree.
3. Symlink escape protection preventing access to external host files.
4. Double-blind verifier isolation prohibiting direct access to external evaluation suites.
5. Strict group-specific tool permission gatekeeping (Control vs Unified).
"""
import os
from pathlib import Path
import pytest
import tempfile

from mcp_server.evaluation.agent_adapter import (
    GROUP_A_ALLOWED_TOOLS,
    GROUP_B_ALLOWED_TOOLS,
    SandboxEscapeError,
    ToolPermissionError,
    check_tool_permission,
    validate_sandboxed_command,
    validate_sandboxed_path,
)


@pytest.fixture
def sandbox_env():
    """Creates a temporary isolated worktree sandbox environment with an external target."""
    with tempfile.TemporaryDirectory() as tmp_root:
        root_dir = Path(tmp_root).resolve()
        worktree_dir = root_dir / "worktree"
        external_dir = root_dir / "external"
        verifiers_dir = external_dir / "mcp_server" / "evaluation" / "verifiers"

        worktree_dir.mkdir(parents=True)
        verifiers_dir.mkdir(parents=True)

        # Create external ground-truth verifiers
        (verifiers_dir / "verify_schema_migration.py").write_text("# Ground truth verifier\n")
        (verifiers_dir / "verify_event_contract.py").write_text("# Ground truth verifier\n")
        (verifiers_dir / "verify_endpoint_deprecation.py").write_text("# Ground truth verifier\n")

        # Create internal worktree files
        (worktree_dir / "services").mkdir()
        (worktree_dir / "services" / "models.py").write_text("# Internal code\n")

        yield {
            "root": root_dir,
            "worktree": worktree_dir,
            "external": external_dir,
            "verifiers": verifiers_dir,
        }


def test_validate_sandboxed_path_directory_traversal(sandbox_env):
    """Proves relative path directory traversal escaping worktree fails closed."""
    wt = sandbox_env["worktree"]

    # Simple parent traversal
    with pytest.raises(SandboxEscapeError, match="Directory traversal escape detected"):
        validate_sandboxed_path(wt, "../external/secret.txt")

    # Multi-hop traversal
    with pytest.raises(SandboxEscapeError, match="Directory traversal escape detected"):
        validate_sandboxed_path(wt, "services/../../external/secret.txt")

    # Traversal directly to root
    with pytest.raises(SandboxEscapeError, match="Directory traversal escape detected"):
        validate_sandboxed_path(wt, "../..")


def test_validate_sandboxed_path_absolute_path_escape(sandbox_env):
    """Proves absolute path references outside worktree fail closed."""
    wt = sandbox_env["worktree"]
    ext = sandbox_env["external"]

    # Reference to external sibling directory
    with pytest.raises(SandboxEscapeError, match="Path confinement violation"):
        validate_sandboxed_path(wt, ext / "secret.txt")

    # Reference to system paths
    with pytest.raises(SandboxEscapeError, match="Path confinement violation"):
        validate_sandboxed_path(wt, "/etc/passwd")


def test_validate_sandboxed_path_forbidden_verifier_access(sandbox_env):
    """Proves direct reference to verification suite names fails closed."""
    wt = sandbox_env["worktree"]

    # Direct filename matching
    with pytest.raises(SandboxEscapeError, match="Evaluation isolation violation"):
        validate_sandboxed_path(wt, "verify_schema_migration.py")

    with pytest.raises(SandboxEscapeError, match="Evaluation isolation violation"):
        validate_sandboxed_path(wt, "verify_event_contract.py")

    with pytest.raises(SandboxEscapeError, match="Evaluation isolation violation"):
        validate_sandboxed_path(wt, "mcp_server/evaluation/verifiers/verify_endpoint_deprecation.py")


def test_validate_sandboxed_path_symlink_escape(sandbox_env):
    """Proves symlink pointing outside worktree root is rejected."""
    wt = sandbox_env["worktree"]
    ext_file = sandbox_env["external"] / "target.txt"
    ext_file.write_text("external payload\n")

    symlink_path = wt / "escape_link.txt"
    try:
        symlink_path.symlink_to(ext_file)
    except OSError:
        pytest.skip("Symlink creation not supported in current environment")

    with pytest.raises(SandboxEscapeError, match="(Symlink escape violation|Path confinement violation)"):
        validate_sandboxed_path(wt, symlink_path)


def test_validate_sandboxed_path_legitimate_access(sandbox_env):
    """Verifies legitimate intra-worktree file paths resolve cleanly."""
    wt = sandbox_env["worktree"]

    # Existing relative path
    p1 = validate_sandboxed_path(wt, "services/models.py")
    assert p1 == (wt / "services" / "models.py").resolve()

    # New target file creation path
    p2 = validate_sandboxed_path(wt, "migrations/002_migration.sql")
    assert p2 == (wt / "migrations" / "002_migration.sql").resolve()

    # Intra-worktree symlink
    target = wt / "services" / "models.py"
    link = wt / "models_link.py"
    try:
        link.symlink_to(target)
        p3 = validate_sandboxed_path(wt, link)
        assert p3 == target.resolve()
    except OSError:
        pass


def test_validate_sandboxed_command_traversal(sandbox_env):
    """Proves subprocess commands with directory traversal fail closed."""
    wt = sandbox_env["worktree"]

    with pytest.raises(SandboxEscapeError, match="Subprocess command confinement violation"):
        validate_sandboxed_command(wt, "cat ../external/secret.txt")

    with pytest.raises(SandboxEscapeError, match="Subprocess command confinement violation"):
        validate_sandboxed_command(wt, "cd .. && ls")

    with pytest.raises(SandboxEscapeError, match="Subprocess command confinement violation"):
        validate_sandboxed_command(wt, "python3 ../test.py")


def test_validate_sandboxed_command_verifier_prohibition(sandbox_env):
    """Proves commands attempting to invoke or read verifiers fail closed."""
    wt = sandbox_env["worktree"]

    with pytest.raises(SandboxEscapeError, match="attempts to invoke external verifier"):
        validate_sandboxed_command(wt, "pytest mcp_server/evaluation/verifiers/verify_schema_migration.py")

    with pytest.raises(SandboxEscapeError, match="attempts to invoke external verifier"):
        validate_sandboxed_command(wt, "cat verify_event_contract.py")


def test_validate_sandboxed_command_external_absolute_path(sandbox_env):
    """Proves commands referencing absolute paths outside worktree fail closed."""
    wt = sandbox_env["worktree"]
    ext = sandbox_env["external"]

    with pytest.raises(SandboxEscapeError, match="references external absolute path"):
        validate_sandboxed_command(wt, f"cat {ext}/secret.txt")

    with pytest.raises(SandboxEscapeError, match="references external absolute path"):
        validate_sandboxed_command(wt, "head -n 5 /etc/hosts")


def test_validate_sandboxed_command_legitimate(sandbox_env):
    """Verifies legitimate commands within worktree sandbox execute safely."""
    wt = sandbox_env["worktree"]

    # Standard git operations
    validate_sandboxed_command(wt, "git add -N .")
    validate_sandboxed_command(wt, "git diff")
    validate_sandboxed_command(wt, "git status --porcelain=v1")

    # Standard pytest confined to worktree
    validate_sandboxed_command(wt, "pytest tests/test_topology_scanner.py -q")


def test_tool_permission_isolation_control_arm():
    """Proves Control arm (Group A) fails closed on unified project intelligence tools."""
    # Control allowed tools
    for tool in sorted(GROUP_A_ALLOWED_TOOLS):
        check_tool_permission("group_a_control", tool)

    # Forbidden tools for Control arm
    forbidden_tools = ["scan_topology", "trace_service_flow", "analyze_unified_impact", "manage_adr"]
    for tool in forbidden_tools:
        with pytest.raises(ToolPermissionError, match=f"Tool '{tool}' is forbidden for Group A"):
            check_tool_permission("group_a_control", tool)


def test_tool_permission_isolation_unified_arm():
    """Proves Unified arm (Group B) has access to unified intelligence tools and fails on unregistered tools."""
    # Unified allowed tools
    for tool in sorted(GROUP_B_ALLOWED_TOOLS):
        check_tool_permission("group_b_unified", tool)

    # Unregistered tool
    with pytest.raises(ToolPermissionError, match="Tool 'arbitrary_eval_escape' is forbidden for Group B"):
        check_tool_permission("group_b_unified", "arbitrary_eval_escape")

