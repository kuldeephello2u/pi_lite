"""Unit tests for Pi Lite Documentation Impact and Synchronization Engine.
"""
from __future__ import annotations

from pathlib import Path
import pytest

from mcp_server.doc_sync import (
    DocumentationImpactDetector,
    DocumentationConsistencyValidator,
)

PI_LITE_ROOT = Path(__file__).resolve().parents[1]


def test_pi_lite_internal_impact_detection_database_adapters():
    """
    Proves that modifying database adapters in Pi Lite triggers the mandatory
    documentation checklist for database discovery and the universal topology engine.
    """
    detector = DocumentationImpactDetector(str(PI_LITE_ROOT))
    assert detector.is_internal_pi_lite is True

    report = detector.detect_impacted_docs([
        "mcp_server/topology/adapters/data/sql_schema.py",
        "mcp_server/topology/adapters/data/python_orm.py",
    ])

    checklist = report.checklist
    doc_paths = {item.doc_path: item for item in checklist}

    assert "docs/architecture/database_discovery.md" in doc_paths
    assert doc_paths["docs/architecture/database_discovery.md"].priority == "mandatory"
    assert doc_paths["docs/architecture/database_discovery.md"].status == "needs_update"

    assert "docs/architecture/universal_topology_engine.md" in doc_paths
    assert doc_paths["docs/architecture/universal_topology_engine.md"].priority == "mandatory"


def test_pi_lite_internal_impact_detection_core_topology():
    """
    Proves that modifying core topology engine or facade files triggers
    the mandatory checklist for ownership ADR and microservice topology guide.
    """
    detector = DocumentationImpactDetector(str(PI_LITE_ROOT))
    report = detector.detect_impacted_docs([
        "mcp_server/topology/engine.py",
        "mcp_server/topology_scanner.py",
    ])

    doc_paths = {item.doc_path: item.priority for item in report.checklist}
    assert doc_paths.get("docs/architecture/universal_topology_engine.md") == "mandatory"
    assert doc_paths.get("docs/architecture/topology_engine_ownership.md") == "mandatory"
    assert doc_paths.get("docs/microservice_topology.md") == "mandatory"


def test_working_project_impact_detection(tmp_path):
    """
    Proves that when Pi Lite evaluates an external target project,
    modifications to models, routes, or compose files produce project-level documentation suggestions.
    """
    external_repo = tmp_path / "ecommerce_app"
    external_repo.mkdir()
    (external_repo / "README.md").write_text("# E-commerce App\n", encoding="utf-8")

    detector = DocumentationImpactDetector(str(external_repo))
    assert detector.is_internal_pi_lite is False

    report = detector.detect_impacted_docs([
        "models/order.py",
        "api/routes.py",
        "docker-compose.yml",
    ])

    doc_paths = {item.doc_path for item in report.checklist}
    assert "README.md" in doc_paths
    assert "docs/database.md" in doc_paths
    assert "docs/api.md" in doc_paths
    assert "docs/deployment.md" in doc_paths


def test_documentation_link_consistency_validator():
    """
    Proves that all relative markdown links in Pi Lite docs resolve cleanly.
    """
    validator = DocumentationConsistencyValidator(str(PI_LITE_ROOT))
    issues = validator.validate_links(["docs", ".agents/skills"])
    assert issues == [], f"Found broken relative documentation links: {issues}"


@pytest.mark.asyncio
async def test_postflight_batch_documentation_integration():
    """
    Proves that calling postflight_batch evaluates working tree modifications,
    attaching the documentation impact report and surfacing mandatory documentation actions.
    """
    import json
    from unittest.mock import AsyncMock, patch
    from mcp_server.server import postflight_batch
    from mcp_server.working_tree_overlay import GitStatusResult, WorkingTreeFileState

    mock_res = GitStatusResult(
        available=True,
        status_map={
            "mcp_server/topology/adapters/data/sql_schema.py": WorkingTreeFileState(
                rel_path="mcp_server/topology/adapters/data/sql_schema.py",
                abs_path=str(PI_LITE_ROOT / "mcp_server/topology/adapters/data/sql_schema.py"),
                status="MODIFIED",
                is_deleted=False,
            )
        }
    )

    with patch("mcp_server.server.WorkingTreeOverlay.get_git_status_map_async", new_callable=AsyncMock) as mock_status:
        mock_status.return_value = mock_res
        res_raw = await postflight_batch(files_changed=1, tests_passed=True, workspace=str(PI_LITE_ROOT))
        res = json.loads(res_raw)

        assert "data" in res
        data = res["data"]
        assert "documentation" in data
        checklist = data["documentation"]["checklist"]
        doc_paths = {item["doc_path"] for item in checklist}
        assert "docs/architecture/database_discovery.md" in doc_paths

        # Assert mandatory review actions are surfaced to agent
        assert len(res["actions"]) > 0
        assert any("Mandatory documentation review required" in a for a in res["actions"])


@pytest.mark.asyncio
async def test_postflight_batch_no_documentation_impact():
    """
    Scenario 2: Code change has no documentation impact.
    Asserts that modifying unrelated files generates no unnecessary documentation checklist items or actions.
    """
    import json
    from unittest.mock import AsyncMock, patch
    from mcp_server.server import postflight_batch
    from mcp_server.working_tree_overlay import GitStatusResult, WorkingTreeFileState

    mock_res = GitStatusResult(
        available=True,
        status_map={
            "scripts/unrelated_helper.py": WorkingTreeFileState(
                rel_path="scripts/unrelated_helper.py",
                abs_path=str(PI_LITE_ROOT / "scripts/unrelated_helper.py"),
                status="MODIFIED",
                is_deleted=False,
            )
        }
    )

    with patch("mcp_server.server.WorkingTreeOverlay.get_git_status_map_async", new_callable=AsyncMock) as mock_status:
        mock_status.return_value = mock_res
        res_raw = await postflight_batch(files_changed=1, tests_passed=True, workspace=str(PI_LITE_ROOT))
        res = json.loads(res_raw)

        # Assert no mandatory documentation actions were generated
        assert res["actions"] == []
        assert res["data"].get("documentation", {}).get("checklist") == []


@pytest.mark.asyncio
async def test_postflight_batch_mandatory_documentation_resolved():
    """
    Scenario 3: Code change touched code AND updated mandatory documentation in the same batch.
    Asserts that touched docs have status='reviewed' and no mandatory actions are blocked.
    """
    import json
    from unittest.mock import AsyncMock, patch
    from mcp_server.server import postflight_batch
    from mcp_server.working_tree_overlay import GitStatusResult, WorkingTreeFileState

    mock_res = GitStatusResult(
        available=True,
        status_map={
            "mcp_server/topology_scanner.py": WorkingTreeFileState(
                rel_path="mcp_server/topology_scanner.py",
                abs_path=str(PI_LITE_ROOT / "mcp_server/topology_scanner.py"),
                status="MODIFIED",
                is_deleted=False,
            ),
            "docs/microservice_topology.md": WorkingTreeFileState(
                rel_path="docs/microservice_topology.md",
                abs_path=str(PI_LITE_ROOT / "docs/microservice_topology.md"),
                status="MODIFIED",
                is_deleted=False,
            ),
        }
    )

    with patch("mcp_server.server.WorkingTreeOverlay.get_git_status_map_async", new_callable=AsyncMock) as mock_status:
        mock_status.return_value = mock_res
        res_raw = await postflight_batch(files_changed=2, tests_passed=True, workspace=str(PI_LITE_ROOT))
        res = json.loads(res_raw)

        checklist = res["data"]["documentation"]["checklist"]
        microservice_doc = next(item for item in checklist if item["doc_path"] == "docs/microservice_topology.md")
        assert microservice_doc["status"] == "updated_in_batch"
        # Since the mandatory doc was included in the change set, no mandatory action is raised for it
        assert not any("docs/microservice_topology.md" in a for a in res["actions"])


