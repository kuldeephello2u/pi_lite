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

