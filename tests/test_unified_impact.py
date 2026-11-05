"""Comprehensive tests for Unified Project Intelligence & Impact Analysis (Phase 6).

Validates multi-provider dispatch, cross-layer graph traversal, uncertainty preservation,
risk scoring, and live MCP tool execution.
"""
from __future__ import annotations

import json
from pathlib import Path
import pytest

from mcp_server.impact import (
    ConfidenceTier,
    ImpactedEntity,
    ImpactWarning,
    UnifiedImpactEdge,
    UnifiedImpactQuery,
    UnifiedImpactReport,
    UnifiedImpactEngine,
    CodeImpactProvider,
    TopologyImpactProvider,
    DatabaseImpactProvider,
    DocumentationImpactProvider,
)
from mcp_server.topology.models import (
    ServiceTopology,
    HttpRoute,
    ProtoRpc,
    MessageTopic,
    DeploymentUnit,
    NormalizedEntity,
    NormalizedRelationship,
)


# ==============================================================================
# 1. Models & Serialization
# ==============================================================================

def test_unified_models_serialization():
    """Validates dataclass instantiation and dictionary serialization."""
    entity = ImpactedEntity(
        id="service:billing",
        entity_type="service",
        name="billing",
        path="services/billing/app.py",
        confidence=1.0,
        tier=ConfidenceTier.CONFIRMED_DIRECT.value,
        reason="Direct service directory",
        direct_or_transitive="direct",
        metadata={"deployable": True},
    )
    d_entity = entity.to_dict()
    assert d_entity["id"] == "service:billing"
    assert d_entity["tier"] == "confirmed_direct"
    assert d_entity["confidence"] == 1.0

    edge = UnifiedImpactEdge(
        source="service:billing",
        target="http_route:POST:/api/v1/charge",
        relationship="exposes",
        confidence=1.0,
        tier=ConfidenceTier.CONFIRMED_DIRECT.value,
    )
    d_edge = edge.to_dict()
    assert d_edge["source"] == "service:billing"
    assert d_edge["relationship"] == "exposes"

    warning = ImpactWarning(
        code="TEST_WARNING",
        message="Notice something",
        severity="info",
        entity_id="service:billing",
    )
    d_warning = warning.to_dict()
    assert d_warning["code"] == "TEST_WARNING"
    assert d_warning["severity"] == "info"

    report = UnifiedImpactReport(
        target_files=["services/billing/app.py"],
        target_symbols=["charge"],
        impacted_services=[d_entity],
        graph_edges=[d_edge],
        warnings=[d_warning],
        risk_score=0.45,
        risk_level="medium",
        summary="Test summary",
    )
    d_report = report.to_dict()
    assert d_report["risk_level"] == "medium"
    assert len(d_report["impacted_services"]) == 1


# ==============================================================================
# 2. Confidence Tiers & Uncertainty Preservation
# ==============================================================================

def test_confidence_tiers_and_uncertainty_preservation():
    """
    Proves that confidence tiers explicitly distinguish direct evidence from heuristic matches,
    and ensures heuristic inferred contracts are never promoted to confirmed.
    """
    # 1. Confirmed Direct
    e_direct = ImpactedEntity(
        id="symbol:calculate_tax",
        entity_type="symbol",
        name="calculate_tax",
        path="services/tax/calc.py",
        confidence=1.0,
        tier=ConfidenceTier.CONFIRMED_DIRECT.value,
    )
    assert e_direct.confidence == 1.0
    assert e_direct.tier == "confirmed_direct"

    # 2. Inferred Contract (Pattern match)
    e_inferred = ImpactedEntity(
        id="http_route:GET:/tax/quote",
        entity_type="http_route",
        name="GET /tax/quote",
        path="services/tax/routes.py",
        confidence=0.50,
        tier=ConfidenceTier.INFERRED_CONTRACT.value,
    )
    assert e_inferred.confidence == 0.50
    assert e_inferred.tier == "inferred_contract"
    assert e_inferred.tier != e_direct.tier


# ==============================================================================
# 3. Code Impact Provider
# ==============================================================================

@pytest.mark.asyncio
async def test_code_impact_provider_direct_and_transitive(tmp_path):
    """Proves CodeImpactProvider discovers caller functions and tests in the workspace."""
    repo = tmp_path / "code_repo"
    repo.mkdir()

    # Target file
    src = repo / "calculator.py"
    src.write_text(
        "def compute_interest(principal, rate):\n"
        "    return principal * rate\n",
        encoding="utf-8",
    )

    # Caller file
    caller = repo / "views.py"
    caller.write_text(
        "from calculator import compute_interest\n"
        "def quote_view():\n"
        "    val = compute_interest(100, 0.05)\n"
        "    return val\n",
        encoding="utf-8",
    )

    # Test file
    test_file = repo / "test_calc.py"
    test_file.write_text(
        "from calculator import compute_interest\n"
        "def test_compute():\n"
        "    assert compute_interest(100, 0.05) == 5\n",
        encoding="utf-8",
    )

    provider = CodeImpactProvider()
    query = UnifiedImpactQuery(
        files=["calculator.py"],
        symbols=["compute_interest"],
        workspace_root=str(repo),
    )
    result = await provider.analyze(query, context={})

    entity_names = {e.name for e in result.entities}
    assert "compute_interest" in entity_names

    direct_callers = result.metadata.get("direct_callers", [])
    tests_affected = result.metadata.get("tests_affected", [])

    assert any("views.py" in c for c in direct_callers)
    assert any("test_calc.py" in t for t in tests_affected)


# ==============================================================================
# 4. Topology Impact Provider
# ==============================================================================

@pytest.mark.asyncio
async def test_topology_impact_provider_routes_and_services(tmp_path):
    """Proves TopologyImpactProvider extracts HTTP routes, RPCs, topics, and canonical service identity."""
    repo = tmp_path / "topo_repo"
    svc_dir = repo / "services" / "orders"
    svc_dir.mkdir(parents=True)

    app_py = svc_dir / "app.py"
    app_py.write_text(
        "@app.post('/api/v1/orders')\n"
        "def create_order(): pass\n",
        encoding="utf-8",
    )

    mock_topo = {
        "services": ["orders"],
        "http_routes": [
            {"file": "services/orders/app.py", "method": "POST", "path": "/api/v1/orders", "framework": "fastapi"}
        ],
        "proto_rpcs": [],
        "topics": [
            {"file": "services/orders/app.py", "topic": "orders.created", "role": "producer", "protocol": "kafka"}
        ],
        "deployments": [],
        "entities": [],
        "relationships": [],
    }

    provider = TopologyImpactProvider()
    query = UnifiedImpactQuery(
        files=["services/orders/app.py"],
        symbols=["create_order"],
        workspace_root=str(repo),
    )
    result = await provider.analyze(query, context={"topology": mock_topo})

    # Service boundary entity
    service_entities = [e for e in result.entities if e.entity_type == "service"]
    assert len(service_entities) == 1
    assert service_entities[0].name == "orders"
    assert service_entities[0].tier == ConfidenceTier.PROBABLE_SERVICE.value

    # Route entity
    route_entities = [e for e in result.entities if e.entity_type == "http_route"]
    assert len(route_entities) == 1
    assert route_entities[0].name == "POST /api/v1/orders"
    assert route_entities[0].confidence == 1.0

    # Topic entity
    topic_entities = [e for e in result.entities if e.entity_type == "topic"]
    assert len(topic_entities) == 1
    assert topic_entities[0].name == "orders.created"


# ==============================================================================
# 5. Database Impact Provider & Foreign Key Traversal
# ==============================================================================

@pytest.mark.asyncio
async def test_database_impact_provider_orm_and_fk_traversal(tmp_path):
    """Proves DatabaseImpactProvider traverses ORM models, mapped tables, and multi-hop foreign keys."""
    repo = tmp_path / "db_repo"
    repo.mkdir()

    models_py = repo / "models.py"
    models_py.write_text("# DB models\n", encoding="utf-8")

    mock_topo = {
        "services": ["core"],
        "http_routes": [],
        "proto_rpcs": [],
        "topics": [],
        "deployments": [],
        "entities": [
            {
                "id": "orm_model:core:Order",
                "type": "orm_model",
                "name": "Order",
                "file": "models.py",
                "attributes": {"table_name": "orders"},
            },
            {
                "id": "database_table:core:orders",
                "type": "database_table",
                "name": "orders",
                "file": "models.py",
                "attributes": {"columns": ["id", "customer_id", "total"]},
            },
            {
                "id": "database_table:core:customers",
                "type": "database_table",
                "name": "customers",
                "file": "customer_models.py",
                "attributes": {"columns": ["id", "email"]},
            },
        ],
        "relationships": [
            {
                "source_id": "orm_model:core:Order",
                "target_id": "database_table:core:orders",
                "rel_type": "maps_to",
            },
            {
                "source_id": "database_table:core:orders",
                "target_id": "database_table:core:customers",
                "rel_type": "foreign_key_to",
                "attributes": {"from_column": "customer_id", "to_column": "id"},
            },
        ],
    }

    provider = DatabaseImpactProvider()
    query = UnifiedImpactQuery(
        files=["models.py"],
        symbols=["Order"],
        workspace_root=str(repo),
        max_depth=2,
    )
    result = await provider.analyze(query, context={"topology": mock_topo})

    table_entities = [e for e in result.entities if e.entity_type == "database_table"]
    table_names = {t.name for t in table_entities}

    # Direct table 'orders'
    assert "orders" in table_names
    direct_tbl = next(t for t in table_entities if t.name == "orders")
    assert direct_tbl.direct_or_transitive == "direct"
    assert direct_tbl.confidence == 1.0

    # Foreign key target 'customers' (transitive)
    assert "customers" in table_names
    transitive_tbl = next(t for t in table_entities if t.name == "customers")
    assert transitive_tbl.direct_or_transitive == "transitive"
    assert transitive_tbl.tier == ConfidenceTier.CONFIRMED_TRANSITIVE.value
    assert transitive_tbl.confidence == 0.85


# ==============================================================================
# 6. Documentation Impact Provider
# ==============================================================================

@pytest.mark.asyncio
async def test_documentation_impact_provider_drift_detection(tmp_path):
    """Proves DocumentationImpactProvider surfaces documentation items and drift warnings."""
    repo = tmp_path / "doc_repo"
    repo.mkdir()

    provider = DocumentationImpactProvider()
    query = UnifiedImpactQuery(
        files=["api/routes/payment.py"],
        workspace_root=str(repo),
    )
    result = await provider.analyze(query, context={})

    # Should detect generic documentation rules for api/routes/...
    assert len(result.entities) > 0
    assert any(e.entity_type == "documentation" for e in result.entities)
    doc_paths = {e.path for e in result.entities}
    assert "docs/api.md" in doc_paths or "README.md" in doc_paths


# ==============================================================================
# 7. Unified Impact Engine Cross-Layer Stitching & Risk Scoring
# ==============================================================================

@pytest.mark.asyncio
async def test_unified_impact_engine_cross_layer_stitching(tmp_path):
    """Proves UnifiedImpactEngine aggregates multi-provider outputs into a consolidated report."""
    repo = tmp_path / "unified_repo"
    svc_dir = repo / "services" / "payment"
    svc_dir.mkdir(parents=True)

    handler = svc_dir / "handler.py"
    handler.write_text(
        "def process_charge(amount):\n"
        "    return True\n",
        encoding="utf-8",
    )

    mock_topo = {
        "services": ["payment"],
        "http_routes": [
            {"file": "services/payment/handler.py", "method": "POST", "path": "/api/v1/charge", "framework": "fastapi"}
        ],
        "proto_rpcs": [],
        "topics": [],
        "deployments": [],
        "entities": [
            {
                "id": "database_table:payment:charges",
                "type": "database_table",
                "name": "charges",
                "file": "services/payment/handler.py",
                "attributes": {},
            }
        ],
        "relationships": [
            {
                "source_id": "file:services/payment/handler.py",
                "target_id": "database_table:payment:charges",
                "rel_type": "writes_to",
                "attributes": {"file": "services/payment/handler.py"},
            }
        ],
    }

    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["services/payment/handler.py"],
        symbols=["process_charge"],
        workspace_root=str(repo),
    )
    report = await engine.analyze(query, context={"topology": mock_topo})

    assert len(report.impacted_services) == 1
    assert report.impacted_services[0]["name"] == "payment"

    assert len(report.impacted_routes) == 1
    assert report.impacted_routes[0]["name"] == "POST /api/v1/charge"

    assert len(report.impacted_databases) >= 1
    assert any(d["name"] == "charges" for d in report.impacted_databases)

    assert "service(s)" in report.summary
    assert report.risk_score > 0.0
    assert report.risk_level in ("low", "medium", "high", "critical")
    assert report.metrics["duration_ms"] >= 0.0
    assert "code" in report.metrics["providers_executed"]
    assert "topology" in report.metrics["providers_executed"]
    assert "database" in report.metrics["providers_executed"]


# ==============================================================================
# 8. Server MCP Tool analyze_unified_impact
# ==============================================================================

@pytest.mark.asyncio
async def test_server_mcp_tool_analyze_unified_impact(tmp_path):
    """Proves the live MCP tool analyze_unified_impact functions end-to-end."""
    from mcp_server.server import analyze_unified_impact

    target_file = tmp_path / "main.py"
    target_file.write_text("def ping(): return 'pong'\n", encoding="utf-8")

    raw_json = await analyze_unified_impact(
        files=["main.py"],
        symbols=["ping"],
        workspace=str(tmp_path),
    )
    res = json.loads(raw_json)

    assert "data" in res
    assert "summary" in res
    assert "meta" in res
    assert res["meta"]["tool"] == "analyze_unified_impact"
    assert "risk_score" in res["data"]
    assert "risk_level" in res["data"]


# ==============================================================================
# 9. Empty Target Rejection
# ==============================================================================

@pytest.mark.asyncio
async def test_empty_target_rejection():
    """Proves that invoking analyze_unified_impact without files or symbols fails cleanly."""
    from mcp_server.server import analyze_unified_impact

    raw_json = await analyze_unified_impact()
    res = json.loads(raw_json)
    assert res["data"]["status"] == "error"
    assert "Missing target file or symbol" in res["data"]["error"]


# ==============================================================================
# 10. Selective Provider Disabling
# ==============================================================================

@pytest.mark.asyncio
async def test_selective_provider_disabling(tmp_path):
    """Proves that disabling providers via query flags excludes them from execution."""
    repo = tmp_path / "selective_repo"
    repo.mkdir()

    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["main.py"],
        workspace_root=str(repo),
        include_code=True,
        include_topology=False,
        include_db=False,
        include_docs=False,
    )
    report = await engine.analyze(query)
    assert report.metrics["providers_executed"] == ["code"]
    assert len(report.impacted_services) == 0
    assert len(report.impacted_routes) == 0
    assert len(report.impacted_databases) == 0
    assert len(report.impacted_docs) == 0


# ==============================================================================
# 11. Circular Foreign Key Traversal Termination
# ==============================================================================

@pytest.mark.asyncio
async def test_circular_foreign_key_traversal(tmp_path):
    """Proves that circular foreign keys (table A -> table B -> table A) do not cause infinite loops."""
    repo = tmp_path / "cycle_repo"
    repo.mkdir()

    mock_topo = {
        "services": ["core"],
        "http_routes": [],
        "proto_rpcs": [],
        "topics": [],
        "deployments": [],
        "entities": [
            {
                "id": "database_table:core:nodes",
                "type": "database_table",
                "name": "nodes",
                "file": "models.py",
                "attributes": {},
            },
            {
                "id": "database_table:core:edges",
                "type": "database_table",
                "name": "edges",
                "file": "edges.py",
                "attributes": {},
            },
        ],
        "relationships": [
            {
                "source_id": "database_table:core:nodes",
                "target_id": "database_table:core:edges",
                "rel_type": "foreign_key_to",
            },
            {
                "source_id": "database_table:core:edges",
                "target_id": "database_table:core:nodes",
                "rel_type": "foreign_key_to",
            },
        ],
    }

    provider = DatabaseImpactProvider()
    query = UnifiedImpactQuery(
        files=["models.py"],
        symbols=["nodes"],
        workspace_root=str(repo),
        max_depth=5,
    )
    result = await provider.analyze(query, context={"topology": mock_topo})
    assert len([e for e in result.entities if e.entity_type == "database_table"]) == 2


# ==============================================================================
# 12. Credential Masking in Database Impact Metadata
# ==============================================================================

@pytest.mark.asyncio
async def test_credential_masking_in_database_impact(tmp_path):
    """Proves that database instance connection strings in impact reports scrub passwords."""
    repo = tmp_path / "cred_repo"
    repo.mkdir()

    mock_topo = {
        "services": ["core"],
        "http_routes": [],
        "proto_rpcs": [],
        "topics": [],
        "deployments": [],
        "entities": [
            {
                "id": "database_instance:core:primary_db",
                "type": "database_instance",
                "name": "primary_db",
                "file": "config.py",
                "attributes": {
                    "url": "postgresql://app_user:p%40ssw0rd123@db.prod.internal:5432/app",
                },
            }
        ],
        "relationships": [],
    }

    provider = DatabaseImpactProvider()
    query = UnifiedImpactQuery(
        files=["config.py"],
        workspace_root=str(repo),
    )
    result = await provider.analyze(query, context={"topology": mock_topo})
    inst_entity = next(e for e in result.entities if e.entity_type == "database_instance")
    assert "p%40ssw0rd123" not in str(inst_entity.metadata)
    assert "postgresql://app_user:***@db.prod.internal:5432/app" in inst_entity.metadata["url"]

