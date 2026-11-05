"""Phase 6B Reliability, Determinism, and MCP Contract Tests for Unified Impact Analysis.

Validates:
1. Partial failure resilience and timeout shielding across providers.
2. Deterministic entity reconciliation and byte-for-byte identical output.
3. Separation of confidence vs severity/risk.
4. Bounded cross-layer traversal and resource budgets.
5. End-to-end MCP tool contracts and backward compatibility of analyze_impact.
6. Realistic multi-service e-commerce integration test.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import pytest

from mcp_server.impact import (
    ConfidenceTier,
    ImpactSeverity,
    ImpactedEntity,
    ImpactWarning,
    UnifiedImpactEdge,
    UnifiedImpactQuery,
    UnifiedImpactReport,
    UnifiedImpactEngine,
    ImpactProvider,
    ProviderResult,
    ProviderStatus,
    CodeImpactProvider,
    TopologyImpactProvider,
    DatabaseImpactProvider,
    DocumentationImpactProvider,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "ecommerce_system"


# ==============================================================================
# Helper Mock Providers for Resilience & Timeout Testing
# ==============================================================================

class FailingProvider(ImpactProvider):
    @property
    def name(self) -> str:
        return "failing_mock"

    async def analyze(self, query: UnifiedImpactQuery, context: dict) -> ProviderResult:
        raise RuntimeError("Simulated internal database connection drop")


class SlowTimeoutProvider(ImpactProvider):
    @property
    def name(self) -> str:
        return "slow_mock"

    async def analyze(self, query: UnifiedImpactQuery, context: dict) -> ProviderResult:
        await asyncio.sleep(2.0)
        return ProviderResult(
            entities=[ImpactedEntity(id="slow:entity", entity_type="service", name="slow", path="s.py")]
        )


class PartialDegradedProvider(ImpactProvider):
    @property
    def name(self) -> str:
        return "partial_mock"

    async def analyze(self, query: UnifiedImpactQuery, context: dict) -> ProviderResult:
        return ProviderResult(
            status=ProviderStatus.PARTIAL.value,
            entities=[
                ImpactedEntity(id="partial:entity", entity_type="service", name="partial", path="p.py")
            ],
            warnings=[
                ImpactWarning(code="PARTIAL_CACHE_MISS", message="Incomplete index", severity="warning")
            ],
        )


# ==============================================================================
# 1. Partial-Result Strategy & Timeout Shielding (Requirement A)
# ==============================================================================

@pytest.mark.asyncio
async def test_provider_failure_does_not_destroy_report(tmp_path):
    """
    Proves that when one provider raises a fatal exception, other providers
    succeed, the report is marked as is_partial=True, and structured error warnings appear.
    """
    repo = tmp_path / "repo"
    repo.mkdir()

    engine = UnifiedImpactEngine(providers=[
        CodeImpactProvider(),
        FailingProvider(),
    ])

    query = UnifiedImpactQuery(
        files=["test.py"],
        workspace_root=str(repo),
        provider_timeout_seconds=2.0,
    )
    report = await engine.analyze(query)

    assert report.is_partial is True
    assert "failing_mock" in report.providers_failed
    assert "code" in report.providers_completed
    assert any(w["code"] == "FAILING_MOCK_FAILURE" for w in report.warnings)


@pytest.mark.asyncio
async def test_provider_timeout_shielding(tmp_path):
    """
    Proves that a slow or hanging provider is cleanly cancelled after the timeout budget
    without blocking the engine, returning partial results and timeout warnings.
    """
    repo = tmp_path / "repo"
    repo.mkdir()

    engine = UnifiedImpactEngine(providers=[
        CodeImpactProvider(),
        SlowTimeoutProvider(),
    ])

    query = UnifiedImpactQuery(
        files=["test.py"],
        workspace_root=str(repo),
        provider_timeout_seconds=0.1,  # Strict 100ms timeout
    )
    report = await engine.analyze(query)

    assert report.is_partial is True
    assert "slow_mock" in report.providers_failed
    assert "code" in report.providers_completed
    assert any("timed out" in w["message"].lower() for w in report.warnings)


@pytest.mark.asyncio
async def test_partial_status_preservation(tmp_path):
    """Proves that a provider returning ProviderStatus.PARTIAL marks is_partial=True."""
    repo = tmp_path / "repo"
    repo.mkdir()

    engine = UnifiedImpactEngine(providers=[PartialDegradedProvider()])
    query = UnifiedImpactQuery(files=["test.py"], workspace_root=str(repo))
    report = await engine.analyze(query)

    assert report.is_partial is True
    assert len(report.impacted_services) == 1
    assert any(w["code"] == "PARTIAL_CACHE_MISS" for w in report.warnings)


# ==============================================================================
# 2. Deterministic Entity Reconciliation & Repeated Output (Requirement B)
# ==============================================================================

@pytest.mark.asyncio
async def test_deterministic_entity_reconciliation():
    """
    Proves that two providers contributing the same entity ID reconcile
    deterministically: combined evidence, highest confidence, maximum severity, and minimum hop.
    """
    e1 = ImpactedEntity(
        id="service:billing",
        entity_type="service",
        name="billing",
        path="services/billing/app.py",
        confidence=0.75,
        tier=ConfidenceTier.PROBABLE_SERVICE.value,
        severity=ImpactSeverity.MEDIUM.value,
        evidence="Directory marker match",
        hop_distance=2,
        metadata={"owner": "finance"},
    )

    e2 = ImpactedEntity(
        id="service:billing",
        entity_type="service",
        name="billing",
        path="services/billing/app.py",
        confidence=1.0,
        tier=ConfidenceTier.CONFIRMED_DIRECT.value,
        severity=ImpactSeverity.CRITICAL.value,
        evidence="Docker compose deployment declaration",
        hop_distance=1,
        metadata={"port": 8080},
    )

    engine = UnifiedImpactEngine()
    reconciled = engine._reconcile_entities(e1, e2)

    assert reconciled.id == "service:billing"
    assert reconciled.confidence == 1.0
    assert reconciled.tier == ConfidenceTier.CONFIRMED_DIRECT.value
    assert reconciled.severity == ImpactSeverity.CRITICAL.value
    assert reconciled.hop_distance == 1
    assert "Directory marker match" in reconciled.evidence
    assert "Docker compose deployment declaration" in reconciled.evidence
    assert reconciled.metadata["owner"] == "finance"
    assert reconciled.metadata["port"] == 8080


@pytest.mark.asyncio
async def test_repeated_execution_identical_serialization(tmp_path):
    """
    Proves that executing analyze_unified_impact multiple times against the same workspace
    produces 100% byte-for-byte identical JSON serialization.
    """
    repo = tmp_path / "determ_repo"
    repo.mkdir()
    (repo / "calc.py").write_text("def add(a, b): return a + b\n", encoding="utf-8")
    (repo / "test_calc.py").write_text("from calc import add\ndef test(): assert add(1, 2) == 3\n", encoding="utf-8")

    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["calc.py"],
        symbols=["add"],
        workspace_root=str(repo),
    )

    res1 = await engine.analyze(query)
    res2 = await engine.analyze(query)

    d1 = res1.to_dict()
    d2 = res2.to_dict()

    # Exclude wall-clock duration_ms for comparison
    d1["metrics"]["duration_ms"] = 0.0
    d2["metrics"]["duration_ms"] = 0.0

    json1 = json.dumps(d1, sort_keys=True)
    json2 = json.dumps(d2, sort_keys=True)

    assert json1 == json2


# ==============================================================================
# 3. Confidence vs Severity Independence (Requirement C)
# ==============================================================================

def test_confidence_and_severity_decoupling():
    """
    Proves that confidence (certainty of existence) and severity (significance of impact)
    are treated as orthogonal dimensions and never conflated.
    """
    # Low confidence, but CRITICAL severity (e.g. inferred payment DB write)
    e_critical_inferred = ImpactedEntity(
        id="database_table:payments",
        entity_type="database_table",
        name="payments",
        path="unknown",
        confidence=0.50,
        tier=ConfidenceTier.INFERRED_CONTRACT.value,
        severity=ImpactSeverity.CRITICAL.value,
        evidence="Inferred string lookup in legacy query helper",
    )
    assert e_critical_inferred.confidence == 0.50
    assert e_critical_inferred.severity == "critical"

    # High confidence (1.0), but LOW severity (e.g. unit test)
    e_low_direct = ImpactedEntity(
        id="symbol:test_something",
        entity_type="symbol",
        name="test_something",
        path="tests/test_x.py",
        confidence=1.0,
        tier=ConfidenceTier.CONFIRMED_DIRECT.value,
        severity=ImpactSeverity.LOW.value,
        evidence="Direct AST callsite",
    )
    assert e_low_direct.confidence == 1.0
    assert e_low_direct.severity == "low"


@pytest.mark.asyncio
async def test_risk_assessment_detailed_basis():
    """Proves risk_assessment provides factor breakdowns alongside score and level."""
    engine = UnifiedImpactEngine()
    score, level, basis = engine._calculate_risk_and_assessment(
        callers_count=6,
        tests_count=2,
        routes_count=3,
        databases_count=2,
        critical_count=1,
        high_count=4,
        warnings_count=0,
        is_partial=False,
        truncated=False,
    )
    assert level == "critical"
    assert basis["factors"]["critical_entities"] == 1
    assert basis["factors"]["direct_callers"] == 6
    assert basis["partial_analysis"] is False


# ==============================================================================
# 4. Bounded Cross-Layer Traversal (Requirement D)
# ==============================================================================

@pytest.mark.asyncio
async def test_max_entity_and_edge_truncation(tmp_path):
    """
    Proves that when discovered entities exceed max_entities, the report truncates
    cleanly to budget, marks truncated=True, and issues a RESOURCE_BUDGET_EXCEEDED warning.
    """
    repo = tmp_path / "large_repo"
    repo.mkdir()

    # Generate mock provider returning 100 entities
    class GiantProvider(ImpactProvider):
        @property
        def name(self) -> str:
            return "giant"

        async def analyze(self, query: UnifiedImpactQuery, context: dict) -> ProviderResult:
            ents = [
                ImpactedEntity(
                    id=f"service:svc_{i}",
                    entity_type="service",
                    name=f"svc_{i}",
                    path=f"services/svc_{i}",
                    confidence=1.0,
                    severity=ImpactSeverity.CRITICAL.value if i < 10 else ImpactSeverity.LOW.value,
                )
                for i in range(100)
            ]
            return ProviderResult(entities=ents)

    engine = UnifiedImpactEngine(providers=[GiantProvider()])
    query = UnifiedImpactQuery(
        files=["test.py"],
        workspace_root=str(repo),
        max_entities=25,  # Cap at 25
    )
    report = await engine.analyze(query)

    assert len(report.impacted_services) == 25
    assert report.truncated is True
    assert any(w["code"] == "RESOURCE_BUDGET_EXCEEDED" for w in report.warnings)
    # Critical entities must be preserved in the top 25
    critical_count = sum(1 for s in report.impacted_services if s["severity"] == "critical")
    assert critical_count == 10


# ==============================================================================
# 5. Live MCP Tool Contract & Backward Compatibility (Requirement E)
# ==============================================================================

@pytest.mark.asyncio
async def test_mcp_tool_analyze_unified_impact_symbol_request(tmp_path):
    """Proves analyze_unified_impact succeeds for valid symbol-based query."""
    from mcp_server.server import analyze_unified_impact

    target = tmp_path / "app.py"
    target.write_text("def calculate_total(): pass\n", encoding="utf-8")

    res_raw = await analyze_unified_impact(
        symbols=["calculate_total"],
        workspace=str(tmp_path),
    )
    res = json.loads(res_raw)
    assert "data" in res
    assert "risk_score" in res["data"]
    assert "risk_assessment" in res["data"]
    assert res["meta"]["tool"] == "analyze_unified_impact"


@pytest.mark.asyncio
async def test_mcp_tool_analyze_unified_impact_file_request(tmp_path):
    """Proves analyze_unified_impact succeeds for valid file-based query."""
    from mcp_server.server import analyze_unified_impact

    target = tmp_path / "app.py"
    target.write_text("def ping(): pass\n", encoding="utf-8")

    res_raw = await analyze_unified_impact(
        files=["app.py"],
        workspace=str(tmp_path),
    )
    res = json.loads(res_raw)
    assert "data" in res
    assert "app.py" in res["data"]["target_files"]


@pytest.mark.asyncio
async def test_mcp_tool_backward_compatibility_analyze_impact(tmp_path):
    """
    Proves that the original analyze_impact tool remains completely functional
    and backward-compatible with unchanged contract.
    """
    from mcp_server.server import analyze_impact

    target = tmp_path / "math_ops.py"
    target.write_text("def square(x):\n    return x * x\n", encoding="utf-8")

    res_raw = await analyze_impact(
        symbol="square",
        file=str(target),
        workspace=str(tmp_path),
    )
    res = json.loads(res_raw)
    assert "data" in res
    assert "aggregate_risk_score" in res["data"]
    assert res["meta"]["tool"] == "analyze_impact"


# ==============================================================================
# 6. Realistic E-Commerce Multi-Service Integration Test (Requirement F)
# ==============================================================================

@pytest.mark.asyncio
async def test_ecommerce_multi_service_integration():
    """
    End-to-end integration test against realistic e-commerce fixture:
    - Mutating services/order_service/handler.py (create_order)
    - Verifies discovered order_service boundary (confirmed service)
    - Verifies exposed POST /api/v1/orders route
    - Verifies orders.created broker topic
    - Verifies orders table and customer foreign key
    - Verifies documentation coverage in docs/api.md
    - Verifies hop distances and risk calculation
    """
    assert FIXTURES_DIR.is_dir(), f"Fixture directory not found: {FIXTURES_DIR}"

    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["services/order_service/handler.py"],
        symbols=["create_order"],
        workspace_root=str(FIXTURES_DIR),
        max_depth=3,
    )
    report = await engine.analyze(query)

    # 1. Service boundary discovery: both publisher and downstream consumer services
    service_names = {s["name"] for s in report.impacted_services}
    assert "order_service" in service_names
    assert "payment_service" in service_names

    order_svc = next(s for s in report.impacted_services if s["name"] == "order_service")
    assert order_svc["tier"] == ConfidenceTier.PROBABLE_SERVICE.value
    payment_svc = next(s for s in report.impacted_services if s["name"] == "payment_service")
    assert payment_svc["tier"] == ConfidenceTier.CONFIRMED_TRANSITIVE.value
    assert payment_svc["hop_distance"] == 2

    # 2. Exposed HTTP Route
    routes = {r["name"] for r in report.impacted_routes if r["entity_type"] == "http_route"}
    assert "POST /api/v1/orders" in routes
    route_obj = next(r for r in report.impacted_routes if r["name"] == "POST /api/v1/orders")
    assert route_obj["severity"] == ImpactSeverity.CRITICAL.value
    assert route_obj["confidence"] == 1.0

    # 3. Message Broker Topic
    topics = {t["name"] for t in report.impacted_routes if t["entity_type"] == "topic"}
    assert "orders.created" in topics
    topic_obj = next(t for t in report.impacted_routes if t["name"] == "orders.created")
    assert topic_obj["hop_distance"] == 1
    assert topic_obj["tier"] == ConfidenceTier.CONFIRMED_DIRECT.value

    # 4. Downstream consumer code handler
    assert any("process_payment" in e.get("id", "") or "processor.py" in e.get("path", "") for e in report.graph_edges + report.impacted_routes) or any("processor.py" in str(e) for e in report.impacted_services + report.impacted_databases) or any("processor.py" in str(r) for r in report.graph_edges)

    # 5. Database tables across both services (orders direct, payment_transactions downstream)
    tables = {d["name"] for d in report.impacted_databases if d["entity_type"] == "database_table"}
    assert "orders" in tables
    assert "payment_transactions" in tables
    payment_tbl = next(d for d in report.impacted_databases if d["name"] == "payment_transactions")
    assert payment_tbl["hop_distance"] == 3
    assert payment_tbl["tier"] == ConfidenceTier.CONFIRMED_TRANSITIVE.value

    # 6. Documentation
    doc_paths = {d["path"] for d in report.impacted_docs}
    assert any("api.md" in p for p in doc_paths)

    # 7. Graph Edges connecting publisher -> topic -> consumer -> database
    rel_types = {e["relationship"] for e in report.graph_edges}
    assert "exposes" in rel_types
    assert "publishes_to" in rel_types
    assert "consumes_from" in rel_types
    assert "writes_to" in rel_types
    assert "documents" in rel_types

    edge_triples = {(e["source"], e["target"], e["relationship"]) for e in report.graph_edges}
    assert ("service:payment_service", "topic:orders.created", "consumes_from") in edge_triples
    assert ("service:payment_service", "database_table:payment_transactions", "writes_to") in edge_triples
    assert any(e["relationship"] == "publishes_to" and "orders.created" in e["target"] for e in report.graph_edges)

    # 8. Overall Risk Assessment
    assert report.risk_score >= 0.50
    assert report.risk_level in ("high", "critical")
    assert report.is_partial is False
    assert report.truncated is False


# ==============================================================================
# 7. Reverse Direction Cross-Service Propagation
# ==============================================================================

@pytest.mark.asyncio
async def test_ecommerce_reverse_direction_propagation():
    """
    Proves that mutating consumer code (services/payment_service/processor.py)
    propagates upstream via consumed message topic to identify publisher service.
    """
    assert FIXTURES_DIR.is_dir(), f"Fixture directory not found: {FIXTURES_DIR}"

    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["services/payment_service/processor.py"],
        symbols=["process_payment"],
        workspace_root=str(FIXTURES_DIR),
        max_depth=3,
    )
    report = await engine.analyze(query)

    # 1. Direct enclosing service and database
    service_names = {s["name"] for s in report.impacted_services}
    assert "payment_service" in service_names
    tables = {d["name"] for d in report.impacted_databases if d["entity_type"] == "database_table"}
    assert "payment_transactions" in tables

    # 2. Consumed topic
    topics = {t["name"] for t in report.impacted_routes if t["entity_type"] == "topic"}
    assert "orders.created" in topics

    # 3. Upstream publisher service discovered via reverse pub/sub link
    assert "order_service" in service_names
    order_svc = next(s for s in report.impacted_services if s["name"] == "order_service")
    assert order_svc["tier"] == ConfidenceTier.CONFIRMED_TRANSITIVE.value
    assert order_svc["hop_distance"] == 2

    # 4. Connecting pub/sub edge
    rel_types = {e["relationship"] for e in report.graph_edges}
    assert "publishes_to" in rel_types


# ==============================================================================
# 8. Target Entity Preservation Under Severe Truncation
# ==============================================================================

@pytest.mark.asyncio
async def test_target_entity_preservation_under_severe_truncation(tmp_path):
    """
    Proves that severe entity budget limits never truncate the original target entity (hop 0)
    or critical direct dependencies.
    """
    repo = tmp_path / "trunc_repo"
    repo.mkdir()

    class BigProvider(ImpactProvider):
        @property
        def name(self) -> str:
            return "big_mock"

        async def analyze(self, query: UnifiedImpactQuery, context: dict) -> ProviderResult:
            ents = [
                ImpactedEntity(
                    id="service:target_svc",
                    entity_type="service",
                    name="target_svc",
                    path="main.py",
                    confidence=1.0,
                    severity=ImpactSeverity.LOW.value,
                    hop_distance=0,  # Target
                ),
                ImpactedEntity(
                    id="service:direct_svc",
                    entity_type="service",
                    name="direct_svc",
                    path="main.py",
                    confidence=1.0,
                    severity=ImpactSeverity.HIGH.value,
                    hop_distance=1,  # Direct
                ),
            ]
            # Add 20 transitive entities with critical severity
            for i in range(20):
                ents.append(
                    ImpactedEntity(
                        id=f"table:transitive_{i}",
                        entity_type="database_table",
                        name=f"transitive_{i}",
                        path="unknown.py",
                        confidence=0.5,
                        severity=ImpactSeverity.CRITICAL.value,
                        hop_distance=4,
                    )
                )
            return ProviderResult(entities=ents)

    engine = UnifiedImpactEngine(providers=[BigProvider()])
    query = UnifiedImpactQuery(
        files=["main.py"],
        symbols=["target_func"],
        workspace_root=str(repo),
        max_entities=2,  # Truncate to just 2 entities!
    )
    report = await engine.analyze(query)

    assert report.truncated is True
    assert report.is_partial is True
    # The target entity (hop 0) and direct entity (hop 1) MUST be preserved!
    retained_ids = [e["id"] for e in report.impacted_services + report.impacted_databases] + [
        e.get("id") for e in report.graph_edges
    ]
    # Check that target entity is retained in report
    all_retained = [
        s["id"] for s in report.impacted_services
    ] + [
        d["id"] for d in report.impacted_databases
    ]
    assert "service:target_svc" in all_retained
    assert "service:direct_svc" in all_retained
    assert len(all_retained) == 2


# ==============================================================================
# 9. Phase 6D: Kafka Fan-Out Across Multiple Consumer Services
# ==============================================================================

@pytest.mark.asyncio
async def test_kafka_fan_out_multiple_consumers_and_producers():
    """
    Proves that a single published event fans out to multiple distinct consumer services
    (Payment Service, Notification Service, Analytics Service) across different consumer groups,
    asserts canonical consumes_from relationship directions, and verifies reverse propagation.
    """
    assert FIXTURES_DIR.is_dir()
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["services/order_service/handler.py"],
        symbols=["create_order"],
        workspace_root=str(FIXTURES_DIR),
        max_depth=3,
    )
    report = await engine.analyze(query)

    # 1. All 3 consumer services discovered along with order_service
    service_names = {s["name"] for s in report.impacted_services}
    assert "order_service" in service_names
    assert "payment_service" in service_names
    assert "notification_service" in service_names
    assert "analytics_service" in service_names

    # 2. Canonical consumes_from relationships connecting each consumer service to topic:orders.created
    edge_triples = {(e["source"], e["target"], e["relationship"]) for e in report.graph_edges}
    assert ("service:payment_service", "topic:orders.created", "consumes_from") in edge_triples
    assert ("service:notification_service", "topic:orders.created", "consumes_from") in edge_triples
    assert ("service:analytics_service", "topic:orders.created", "consumes_from") in edge_triples

    # 3. Canonical consumes_from relationships connecting consumer handler functions to topic:orders.created
    assert ("symbol:process_payment@services/payment_service/processor.py", "topic:orders.created", "consumes_from") in edge_triples
    assert ("symbol:send_order_confirmation@services/notification_service/subscriber.py", "topic:orders.created", "consumes_from") in edge_triples
    assert ("symbol:track_order_metric@services/analytics_service/tracker.py", "topic:orders.created", "consumes_from") in edge_triples

    # 4. Reverse propagation from notification_service back to upstream order_service
    rev_query = UnifiedImpactQuery(
        files=["services/notification_service/subscriber.py"],
        symbols=["send_order_confirmation"],
        workspace_root=str(FIXTURES_DIR),
        max_depth=3,
    )
    rev_report = await engine.analyze(rev_query)
    rev_services = {s["name"] for s in rev_report.impacted_services}
    assert "notification_service" in rev_services
    assert "order_service" in rev_services

    # 5. Reverse propagation from analytics_service back to upstream order_service
    rev_query_2 = UnifiedImpactQuery(
        files=["services/analytics_service/tracker.py"],
        symbols=["track_order_metric"],
        workspace_root=str(FIXTURES_DIR),
        max_depth=3,
    )
    rev_report_2 = await engine.analyze(rev_query_2)
    rev_services_2 = {s["name"] for s in rev_report_2.impacted_services}
    assert "analytics_service" in rev_services_2
    assert "order_service" in rev_services_2


# ==============================================================================
# 10. Phase 6D: Database Naming Heuristic Confidence Degradation
# ==============================================================================

def test_database_naming_heuristic_confidence_degradation(tmp_path):
    """
    Validates confidence treatment across database evidence tiers:
    - Explicit __tablename__: direct mapping (1.0, confirmed_direct)
    - Inferred plural without __tablename__: heuristic only (0.50, inferred_contract)
    Proves naming heuristic never creates a confirmed database relationship.
    """
    from mcp_server.topology_scanner import scan_service_topology
    repo = tmp_path / "naming_repo"
    repo.mkdir()

    code = '''
from sqlalchemy import Column, Integer, String
from sqlalchemy.orm import declarative_base

Base = declarative_base()

class Order(Base):
    __tablename__ = "orders"
    id = Column(Integer, primary_key=True)

class Person(Base):
    # No __tablename__ defined: relies on heuristic pluralization
    id = Column(Integer, primary_key=True)
    name = Column(String)
'''
    (repo / "models.py").write_text(code, encoding="utf-8")
    topo = scan_service_topology(str(repo))

    tables = {e["identifier"]: e for e in topo["entities"] if e["entity_type"] == "database_table"}
    assert "orders" in tables
    person_key = "people" if "people" in tables else "persons"
    assert person_key in tables

    # Explicit __tablename__ produces confirmed direct
    orders_table = tables["orders"]
    assert orders_table["confidence"] == 1.0
    assert orders_table["attributes"]["tier"] == "confirmed_direct"
    assert orders_table["attributes"]["evidence_classification"] == "direct_static"
    assert orders_table["attributes"]["is_heuristic"] is False

    # Inferred plural produces heuristic contract
    person_table = tables[person_key]
    assert person_table["confidence"] == 0.50
    assert person_table["attributes"]["tier"] == "inferred_contract"
    assert person_table["attributes"]["evidence_classification"] == "heuristic_plural"
    assert person_table["attributes"]["is_heuristic"] is True

    # Check relationships
    orders_rel = next(r for r in topo["relationships"] if "orders" in r["target_id"])
    assert orders_rel["confidence"] == 1.0
    assert orders_rel["attributes"]["tier"] == "confirmed_direct"

    person_rel = next(r for r in topo["relationships"] if person_key in r["target_id"])
    assert person_rel["confidence"] == 0.50
    assert person_rel["attributes"]["tier"] == "inferred_contract"


# ==============================================================================
# 11. Phase 6D: Direct Dependency Truncation Policy (Direct > max_entities)
# ==============================================================================

@pytest.mark.asyncio
async def test_direct_dependencies_exceed_max_entities_policy(tmp_path):
    """
    Proves explicit policy when direct dependencies exceed max_entities:
    - Target entity (hop 0) is guaranteed preserved.
    - Direct dependencies (hop 1) are retained up to budget.
    - Omitted direct dependencies are reported via DIRECT_DEPENDENCIES_TRUNCATED warning.
    """
    repo = tmp_path / "budget_repo"
    repo.mkdir()

    class OverflowProvider(ImpactProvider):
        @property
        def name(self) -> str:
            return "overflow_mock"

        async def analyze(self, query: UnifiedImpactQuery, context: dict) -> ProviderResult:
            ents = [
                ImpactedEntity(
                    id="service:target_svc",
                    entity_type="service",
                    name="target_svc",
                    path="main.py",
                    confidence=1.0,
                    severity=ImpactSeverity.LOW.value,
                    hop_distance=0,  # Target
                ),
            ]
            # 6 direct dependencies (hop 1) with varying severities
            for i in range(6):
                ents.append(
                    ImpactedEntity(
                        id=f"service:direct_{i}",
                        entity_type="service",
                        name=f"direct_{i}",
                        path=f"service_{i}.py",
                        confidence=1.0,
                        severity=ImpactSeverity.CRITICAL.value if i == 0 else ImpactSeverity.HIGH.value,
                        hop_distance=1,  # Direct
                    )
                )
            return ProviderResult(entities=ents)

    engine = UnifiedImpactEngine(providers=[OverflowProvider()])
    query = UnifiedImpactQuery(
        files=["main.py"],
        symbols=["main"],
        workspace_root=str(repo),
        max_entities=3,  # Budget is 3, but target + direct = 7!
    )
    report = await engine.analyze(query)

    assert report.truncated is True
    assert report.is_partial is True
    assert len(report.impacted_services) == 3

    # Target (hop 0) preserved
    retained_ids = [s["id"] for s in report.impacted_services]
    assert "service:target_svc" in retained_ids
    # Top 2 direct dependencies preserved (highest severity first)
    assert "service:direct_0" in retained_ids

    # Warnings report exactly what was omitted
    warn_codes = {w["code"] for w in report.warnings}
    assert "DIRECT_DEPENDENCIES_TRUNCATED" in warn_codes
    assert "RESOURCE_BUDGET_EXCEEDED" in warn_codes
    trunc_warn = next(w for w in report.warnings if w["code"] == "DIRECT_DEPENDENCIES_TRUNCATED")
    assert "4 direct dependencies were omitted" in trunc_warn["message"]


# ==============================================================================
# 12. Phase 6D: Independent Edge Budget Truncation Policy
# ==============================================================================

@pytest.mark.asyncio
async def test_edge_budget_independent_truncation(tmp_path):
    """
    Proves independent enforcement of max_edges:
    - Retains all entity nodes within max_entities.
    - Limits edges strictly to max_edges.
    - Prioritizes edges where both endpoints are retained.
    - Reports EDGES_BUDGET_EXCEEDED warning with omitted count.
    """
    repo = tmp_path / "edge_budget_repo"
    repo.mkdir()

    class EdgeProvider(ImpactProvider):
        @property
        def name(self) -> str:
            return "edge_mock"

        async def analyze(self, query: UnifiedImpactQuery, context: dict) -> ProviderResult:
            ents = [
                ImpactedEntity(
                    id="service:core",
                    entity_type="service",
                    name="core",
                    path="core.py",
                    confidence=1.0,
                    severity=ImpactSeverity.HIGH.value,
                    hop_distance=0,
                ),
                ImpactedEntity(
                    id="service:dep",
                    entity_type="service",
                    name="dep",
                    path="dep.py",
                    confidence=1.0,
                    severity=ImpactSeverity.HIGH.value,
                    hop_distance=1,
                ),
            ]
            edges = []
            for i in range(8):
                edges.append(
                    UnifiedImpactEdge(
                        source="service:core",
                        target="service:dep",
                        relationship=f"rel_{i}",
                        confidence=1.0,
                        severity=ImpactSeverity.CRITICAL.value if i == 0 else ImpactSeverity.MEDIUM.value,
                        hop_distance=1,
                    )
                )
            return ProviderResult(entities=ents, edges=edges)

    engine = UnifiedImpactEngine(providers=[EdgeProvider()])
    query = UnifiedImpactQuery(
        files=["core.py"],
        symbols=["core"],
        workspace_root=str(repo),
        max_entities=10,  # Generous entity budget
        max_edges=3,       # Strict edge budget: 3 out of 8!
    )
    report = await engine.analyze(query)

    assert report.truncated is True
    assert len(report.graph_edges) == 3
    # Both entities are retained
    assert len(report.impacted_services) == 2

    # Warning reports edge truncation
    warn_codes = {w["code"] for w in report.warnings}
    assert "EDGES_BUDGET_EXCEEDED" in warn_codes
    edge_warn = next(w for w in report.warnings if w["code"] == "EDGES_BUDGET_EXCEEDED")
    assert "5 edge(s) omitted" in edge_warn["message"]
