"""Unit and integration test suite for Pi Lite Go Semantic Adapter."""
from pathlib import Path
import pytest

from mcp_server.impact.languages.go import (
    GoSemanticAdapter,
    GoASTParser,
    clean_go_type,
    tokenize_go,
)
from mcp_server.impact.models import (
    BindingStrength,
    EdgeRelationship,
    UnifiedImpactQuery,
)
from mcp_server.impact.engine import UnifiedImpactEngine

PI_LITE_ROOT = Path(__file__).resolve().parent.parent
DEV_FIXTURE_ROOT = PI_LITE_ROOT / "tests" / "fixtures" / "phase11" / "go"
TRANSFER_FIXTURE_ROOT = PI_LITE_ROOT / "tests" / "fixtures" / "phase11_transfer" / "go"
HOLDOUT_FIXTURE_ROOT = PI_LITE_ROOT / "tests" / "fixtures" / "phase11_semantic_holdout" / "go"


def test_go_tokenizer_and_clean_type() -> None:
    """Verify Go tokenizer handling of pointers, raw strings, comments, and clean_go_type."""
    code = """
    // Package test comment
    package service
    type Config struct {
        Raw `json:"raw_data"`
    }
    func (s *OrderService) Process(id string) error {
        /* block comment */
        return nil
    }
    """
    tokens = tokenize_go(code)
    kinds = [t.kind for t in tokens]
    assert "IDENT" in kinds
    assert "SYM" in kinds

    # Test clean_go_type
    assert clean_go_type("*OrderService") == ("OrderService", True)
    assert clean_go_type("OrderService") == ("OrderService", False)
    assert clean_go_type("*orders.OrderService") == ("OrderService", True)
    assert clean_go_type("orders.OrderService") == ("OrderService", False)
    assert clean_go_type("[]*orders.OrderService") == ("OrderService", True)
    assert clean_go_type("&orders.OrderService") == ("OrderService", True)


def test_go_ast_parser_structs_interfaces_methods() -> None:
    """Verify recursive-descent parsing of Go structs, interfaces, methods, and aliases."""
    code = """
    package orders

    type OrderProcessor interface {
        ProcessOrder(id string) (string, error)
    }

    type OrderService struct {
        Name string
    }

    func (s *OrderService) ProcessOrder(id string) (string, error) {
        return id, nil
    }

    func (s OrderService) GetName() string {
        return s.Name
    }

    func NewOrderService() *OrderService {
        return &OrderService{Name: "default"}
    }

    type PublicService = OrderService
    """
    tokens = tokenize_go(code)
    parser = GoASTParser(tokens)
    tree = parser.parse_file()

    assert "OrderProcessor" in tree["interfaces"]
    assert "ProcessOrder" in tree["interfaces"]["OrderProcessor"]["methods"]

    assert "OrderService" in tree["structs"]
    assert "Name" in tree["structs"]["OrderService"]["fields"]

    assert len(tree["methods"]) == 2
    ptr_m = next(m for m in tree["methods"] if m["name"] == "ProcessOrder")
    assert ptr_m["receiver"]["is_pointer"] is True
    assert ptr_m["receiver"]["clean_type"] == "OrderService"

    val_m = next(m for m in tree["methods"] if m["name"] == "GetName")
    assert val_m["receiver"]["is_pointer"] is False
    assert val_m["receiver"]["clean_type"] == "OrderService"

    assert len(tree["functions"]) == 1
    assert tree["functions"][0]["name"] == "NewOrderService"

    assert "PublicService" in tree["type_aliases"]


@pytest.mark.asyncio
async def test_go_dev_fixture_impact() -> None:
    """Verify end-to-end impact resolution on Go development fixture."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["pkg/orders/service.go"],
        symbols=["ProcessOrder"],
        workspace_root=str(DEV_FIXTURE_ROOT),
    )
    report = await engine.analyze(query)
    code = report.impacted_code

    # Direct callers must contain checkout controller
    callers = code["direct_callers"]
    assert any("controller.go" in c and "HandleCheckout" in c for c in callers)

    # Tests affected must contain unit test
    tests = code["tests_affected"]
    assert any("service_test.go" in t and "TestOrderService_ProcessOrder" in t for t in tests)

    # Interface polymorphic dispatch edge must exist
    edges = report.graph_edges
    indirect_edges = [
        e for e in edges if e["relationship"] == EdgeRelationship.DISPATCHES_INDIRECT.value
    ]
    assert len(indirect_edges) >= 1
    assert any("CompletePayment" in e["source"] for e in indirect_edges)

    # Implicit interface satisfaction edge must exist
    impl_edges = [
        e for e in edges
        if e.get("classification") == "interface_implementation"
        or "implicitly satisfies" in e.get("evidence", "")
    ]
    assert len(impl_edges) >= 1
    assert any("OrderProcessor" in e["target"] for e in impl_edges)

    # Package exposure via facade type alias
    pkg_edges = [
        e for e in edges if e["relationship"] == EdgeRelationship.EXPOSES_PACKAGE.value
    ]
    assert len(pkg_edges) >= 1
    assert any("facade.go" in e["source"] for e in pkg_edges)

    # Negative control AuditLogger must be completely rejected
    assert not any("audit" in c.lower() for c in callers)
    assert not any("audit" in t.lower() for t in tests)
    assert not any("audit" in e["source"].lower() for e in edges if e["relationship"] in ("calls", "dispatches_indirect"))


@pytest.mark.asyncio
async def test_go_transfer_fixture_impact() -> None:
    """Verify generalization across different identifiers in transfer fixture."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["pkg/inventory/service.go"],
        symbols=["ReserveStock"],
        workspace_root=str(TRANSFER_FIXTURE_ROOT),
    )
    report = await engine.analyze(query)
    code = report.impacted_code

    callers = code["direct_callers"]
    assert any("dispatcher.go" in c and "AllocateItems" in c for c in callers)

    tests = code["tests_affected"]
    assert any("service_test.go" in t and "TestReserveStock" in t for t in tests)

    edges = report.graph_edges
    indirect_edges = [
        e for e in edges if e["relationship"] == EdgeRelationship.DISPATCHES_INDIRECT.value
    ]
    assert len(indirect_edges) >= 1
    assert any("allocator.go" in e["source"] and "Dispatch" in e["source"] for e in indirect_edges)

    # Negative control must be rejected
    assert not any("audit" in c.lower() for c in callers)


@pytest.mark.asyncio
async def test_interface_vs_concrete_target_binding_go() -> None:
    """Verify Go interface contract dispatch is distinguished from concrete struct calls."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["pkg/orders/service.go"],
        symbols=["ProcessOrder"],
        workspace_root=str(DEV_FIXTURE_ROOT),
    )
    report = await engine.analyze(query)
    edges = report.graph_edges

    direct_calls = [e for e in edges if e["relationship"] == EdgeRelationship.CALLS.value]
    indirect_calls = [e for e in edges if e["relationship"] == EdgeRelationship.DISPATCHES_INDIRECT.value]

    # Direct call must target the concrete struct
    assert any("OrderService::ProcessOrder" in e["target"] for e in direct_calls)

    # Indirect dispatch must target the interface contract
    assert any("OrderProcessor::ProcessOrder" in e["target"] for e in indirect_calls)

    # Direct callers list must not contain indirect callers
    callers = report.impacted_code["direct_callers"]
    assert not any("CompletePayment" in c for c in callers)


@pytest.mark.asyncio
async def test_fresh_independent_go_semantic_holdout() -> None:
    """Verify fresh independent Go semantic holdout: stream broker domain, implicit interface satisfaction, multiple negative controls, reflection segregation."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["pkg/stream/sink.go"],
        symbols=["PublishEvent"],
        workspace_root=str(HOLDOUT_FIXTURE_ROOT),
    )
    report = await engine.analyze(query)
    code = report.impacted_code
    callers = code["direct_callers"]
    tests = code["tests_affected"]
    edges = report.graph_edges

    # 1. Direct callers: OrderProducer::SendOrderEvent and BatchProducer::FlushKafkaBatch
    assert any("order_producer.go" in c and "SendOrderEvent" in c for c in callers)
    assert any("batch_producer.go" in c and "FlushKafkaBatch" in c for c in callers)

    # 2. Integration / unit test coverage
    assert any("sink_test.go" in t and "TestKafkaSink_PublishEvent" in t for t in tests)

    # 3. Indirect interface polymorphic dispatch
    indirect_edges = [
        e for e in edges if e["relationship"] == EdgeRelationship.DISPATCHES_INDIRECT.value
    ]
    assert len(indirect_edges) == 2
    sources = [e["source"] for e in indirect_edges]
    assert any("broadcaster.go" in s and "Broadcast" in s for s in sources)
    assert any("event_router.go" in s and "RouteEvent" in s for s in sources)

    # Direct callers list must not contain indirect interface dispatchers
    assert not any("broadcaster.go" in c for c in callers)
    assert not any("event_router.go" in c for c in callers)

    # 4. Unlinked candidate callsite segregated to heuristic candidates with confidence=0.35
    candidates = code["heuristic_candidates"]
    assert any("DynamicPublish" in cand for cand in candidates)

    # 5. Negative controls: FileSink, AuditLogger, MetricCollector must all be strictly rejected
    assert not any("file_sink.go" in c for c in callers)
    assert not any("logger.go" in c for c in callers)
    assert not any("collector.go" in c for c in callers)
    for e in edges:
        if e["relationship"] in ("calls", "dispatches_indirect"):
            assert "file_sink.go" not in e["source"]
            assert "logger.go" not in e["source"]
            assert "collector.go" not in e["source"]

