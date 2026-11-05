"""
Unit and Contract Tests for Phase 11D: Impact-Directed Test Selection Engine

Acceptance Gate Covered:
Gate 6: Impact-directed test selection does not omit known affected tests.
"""

from pathlib import Path
import pytest

from mcp_server.test_selector import (
    SelectedTestPlan,
    SelectionConfidence,
    find_direct_test_files,
    resolve_impact_directed_tests,
)


@pytest.fixture
def mock_repo_tree(tmp_path):
    """Creates a realistic repository structure with modules and tests."""
    repo = tmp_path / "repo"
    repo.mkdir()

    # Create catalog structure
    (repo / "catalog" / "regulatory").mkdir(parents=True)
    (repo / "catalog" / "regulatory" / "certified_state.py").write_text("class CertifiedStateBundle: pass\n")
    (repo / "catalog" / "regulatory" / "orphan_module.py").write_text("def orphan(): pass\n")
    (repo / "catalog" / "web").mkdir(parents=True)
    (repo / "catalog" / "web" / "operator_console.py").write_text("def run_console(): pass\n")

    # Create tests
    tests_dir = repo / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_certified_state.py").write_text("def test_cs(): pass\n")
    (tests_dir / "test_operator_console.py").write_text("def test_op(): pass\n")
    (tests_dir / "test_universal_agent_os_e2e.py").write_text("def test_e2e(): pass\n")
    (tests_dir / "test_variation_merge_preflight.py").write_text("def test_preflight(): pass\n")

    return repo


def test_gate6_high_confidence_direct_and_integration_selection(mock_repo_tree):
    """
    Acceptance Gate 6:
    Proves that modifying catalog/regulatory/certified_state.py resolves HIGH confidence,
    including the direct test (test_certified_state.py) AND domain integration tests,
    with zero omission of known affected tests.
    """
    repo = mock_repo_tree
    target = "catalog/regulatory/certified_state.py"

    impact_data = {
        "symbols_analyzed": ["CertifiedStateBundle", "validate_signature"],
        "impacted_nodes": [
            {"file_path": "catalog/web/operator_console.py", "relation": "CALLS"},
            {"file_path": "tests/test_variation_merge_preflight.py", "relation": "TESTS"},
        ],
    }

    plan = resolve_impact_directed_tests(target, impact_data=impact_data, repo_root=repo)

    assert plan.confidence == SelectionConfidence.HIGH
    # Directly associated test MUST NOT be omitted
    assert "tests/test_certified_state.py" in plan.direct_tests
    assert "tests/test_certified_state.py" in plan.selected_test_files

    # Graph-impacted test MUST NOT be omitted
    assert "tests/test_variation_merge_preflight.py" in plan.selected_test_files

    # Impacted caller's test MUST NOT be omitted
    assert "tests/test_operator_console.py" in plan.selected_test_files

    # Integration test MUST NOT be omitted
    assert "tests/test_universal_agent_os_e2e.py" in plan.selected_test_files

    # Verify pytest command is well-formed
    assert "pytest" in plan.pytest_command
    assert "tests/test_certified_state.py" in plan.pytest_command


def test_gate6_medium_confidence_dependency_derived_selection(mock_repo_tree):
    """
    Proves that modifying an un-tested module (orphan_module.py) with downstream
    callers resolves MEDIUM confidence and includes the caller's test suite.
    """
    repo = mock_repo_tree
    target = "catalog/regulatory/orphan_module.py"

    impact_data = {
        "symbols_analyzed": ["orphan"],
        "impacted_nodes": [
            {"file_path": "catalog/web/operator_console.py", "relation": "CALLS"},
        ],
    }

    plan = resolve_impact_directed_tests(target, impact_data=impact_data, repo_root=repo)

    assert plan.confidence == SelectionConfidence.MEDIUM
    assert len(plan.direct_tests) == 0
    # Downstream caller's test is included
    assert "tests/test_operator_console.py" in plan.selected_test_files


def test_gate6_low_confidence_fallback_broad_testing(mock_repo_tree):
    """
    Proves that a completely isolated or unindexed file falls back to LOW confidence
    and triggers broader repository testing without silently skipping.
    """
    repo = mock_repo_tree
    target = "catalog/unknown_module.py"

    plan = resolve_impact_directed_tests(target, impact_data=None, repo_root=repo)

    assert plan.confidence == SelectionConfidence.LOW
    assert plan.selected_test_files == ["tests/"]
    assert "tests/" in plan.pytest_command
