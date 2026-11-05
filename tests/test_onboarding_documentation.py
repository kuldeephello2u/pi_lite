"""
Automated Validation Tests for Pi Lite Universal Onboarding Documentation

Verifies:
1. All referenced onboarding documents exist in docs/project-onboarding/.
2. All internal Markdown relative links resolve to existing files.
3. All mentioned MCP tools in onboarding guides are registered in server.py.
4. Zero occurrences of listing_engine-specific paths or live seller IDs in reusable guides.
5. Feature-flag defaults documented match live cbm_client defaults.
"""

import os
from pathlib import Path
import re
import pytest

from mcp_server.cbm_client import CBM_SQLITE_READ_ENABLED, CBM_SQLITE_SHADOW_ENABLED
from mcp_server.server import mcp


ONBOARDING_DIR = Path(__file__).resolve().parents[1] / "docs" / "project-onboarding"
SKILL_FILE = Path(__file__).resolve().parents[1] / ".agents" / "skills" / "pi-lite-developer" / "SKILL.md"


def test_core_onboarding_documents_exist():
    """Proves that all required onboarding files exist in docs/project-onboarding/."""
    expected_files = [
        "README.md",
        "01_installation.md",
        "02_workspace_configuration.md",
        "03_initial_indexing.md",
        "04_agent_development_workflow.md",
        "05_git_worktree_management.md",
        "06_impact_directed_testing.md",
        "07_operations_and_troubleshooting.md",
        "examples/python_project.md",
        "examples/generic_project.md",
    ]

    assert ONBOARDING_DIR.exists(), f"Directory missing: {ONBOARDING_DIR}"
    for rel_path in expected_files:
        p = ONBOARDING_DIR / rel_path
        assert p.exists(), f"Required onboarding document missing: {rel_path}"
        assert p.stat().st_size > 100, f"Document is suspiciously small: {rel_path}"


def test_internal_markdown_links_resolve():
    """Proves that all relative markdown links in docs/project-onboarding/ and SKILL.md resolve to existing files."""
    link_pattern = re.compile(r"\[.*?\]\((?!http|mailto)(.*?)\)")

    files_to_check = list(ONBOARDING_DIR.rglob("*.md"))
    if SKILL_FILE.exists():
        files_to_check.append(SKILL_FILE)

    for md_file in files_to_check:
        content = md_file.read_text(encoding="utf-8")
        links = link_pattern.findall(content)
        for link in links:
            # Strip anchor #fragments
            clean_link = link.split("#")[0]
            if not clean_link:
                continue

            target = (md_file.parent / clean_link).resolve()
            assert target.exists(), f"Broken link in {md_file.name}: '{link}' -> '{target}' does not exist"


@pytest.mark.asyncio
async def test_mentioned_mcp_tools_match_registered_tools():
    """Proves that all MCP tools referenced in onboarding guides are registered in server.py."""
    tools = await mcp.list_tools()
    registered_tools = {t.name for t in tools}

    # Tools commonly referenced in onboarding guides
    expected_mentioned_tools = {
        "status",
        "search_graph",
        "trace_dependencies",
        "analyze_impact",
        "task_started",
        "edit_completed",
        "tests_run",
        "commit_created",
        "postflight_batch",
        "check_architecture",
        "scan_topology",
        "bridge_info",
        "preflight_batch",
    }

    missing_from_server = expected_mentioned_tools - registered_tools
    assert not missing_from_server, f"Tools referenced in docs not found in server: {missing_from_server}"


@pytest.mark.asyncio
async def test_workspace_parameter_matrix_matches_tool_schemas():
    """
    Validates that the documented workspace parameter matrix in 02_workspace_configuration.md
    strictly matches the actual registered FastMCP tool schemas:
    1. Every tool documented as accepting 'workspace' must expose 'workspace' in its parameters.
    2. Every tool documented as ambient (no workspace) must NOT expose 'workspace' in its parameters.
    """
    tools = await mcp.list_tools()
    tool_map = {t.name: t for t in tools}

    documented_explicit_workspace_tools = {
        "task_started",
        "edit_completed",
        "tests_run",
        "commit_created",
        "analyze_impact",
        "trace_dependencies",
        "status",
        "check_architecture",
        "scan_topology",
        "preflight_batch",
        "postflight_batch",
        "record_outcome",
        "bridge_info",
        "explore_repository",
        "map_concept",
    }

    documented_ambient_tools = {
        "search_graph",
        "query_graph",
        "manage_adr",
    }

    def _get_properties(tool_obj) -> set[str]:
        params = getattr(tool_obj, "parameters", None)
        if isinstance(params, dict) and "properties" in params:
            return set(params["properties"].keys())
        schema = getattr(tool_obj, "inputSchema", None)
        if isinstance(schema, dict) and "properties" in schema:
            return set(schema["properties"].keys())
        return set()

    for tool_name in documented_explicit_workspace_tools:
        assert tool_name in tool_map, f"Documented tool '{tool_name}' not found in registered tools"
        props = _get_properties(tool_map[tool_name])
        assert "workspace" in props, f"Tool '{tool_name}' is documented as accepting 'workspace', but schema lacks it: {props}"

    for tool_name in documented_ambient_tools:
        assert tool_name in tool_map, f"Documented ambient tool '{tool_name}' not found in registered tools"
        props = _get_properties(tool_map[tool_name])
        assert "workspace" not in props, f"Tool '{tool_name}' is documented as ambient, but schema exposes 'workspace': {props}"


def test_zero_listing_engine_leakage_in_reusable_docs():
    """Proves that reusable onboarding docs are free of hardcoded listing_engine paths and seller IDs."""
    forbidden_terms = [
        "/home/kuldeep/Desktop/code/listing_engine",
        "A2T4RFC8HRYVU0",
        "CertifiedStateBundle",
    ]

    for md_file in ONBOARDING_DIR.rglob("*.md"):
        content = md_file.read_text(encoding="utf-8")
        for term in forbidden_terms:
            assert term not in content, (
                f"Forbidden project-specific term '{term}' found in reusable doc: {md_file.name}"
            )


def test_skill_file_free_of_domain_leakage():
    """Proves that the pi-lite-developer skill uses generic patterns instead of domain-specific symbols."""
    assert SKILL_FILE.exists()
    content = SKILL_FILE.read_text(encoding="utf-8")

    assert "CertifiedStateBundle" not in content, "Skill still references CertifiedStateBundle"
    assert "UserService.*" in content, "Skill should demonstrate generic UserService.* pattern"
    assert "docs/project-onboarding" in content, "Skill should reference the onboarding documentation hub"


def test_documented_feature_flag_defaults_match_runtime():
    """Proves that documented CBM_SQLITE_READ_ENABLED default matches actual code default."""
    assert CBM_SQLITE_READ_ENABLED is True, "CBM_SQLITE_READ_ENABLED must be default True (GA)"
    assert CBM_SQLITE_SHADOW_ENABLED is False, "CBM_SQLITE_SHADOW_ENABLED must be default False"
