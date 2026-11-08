"""Unit and integration test suite for Pi Lite Go Semantic Adapter."""
from pathlib import Path
import pytest

from mcp_server.impact.languages.go import (
    GoSemanticAdapter,
    GoASTParser,
    clean_go_type,
    tokenize_go,
    are_go_signatures_compatible,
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
VAL_FIXTURE_ROOT = PI_LITE_ROOT / "tests" / "fixtures" / "phase11_val" / "go"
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


def test_go_signature_compatibility() -> None:
    """Verify Go method signature compatibility checker rejects mismatched parameter or return types."""
    sig1 = {"params": ["string", "[]byte"], "returns": ["error"]}
    sig2 = {"params": ["string", "[]byte"], "returns": ["error"]}
    sig_param_mismatch = {"params": ["string"], "returns": ["error"]}
    sig_type_mismatch = {"params": ["string", "int"], "returns": ["error"]}
    sig_return_mismatch = {"params": ["string", "[]byte"], "returns": ["bool"]}

    assert are_go_signatures_compatible(sig1, sig2) is True
    assert are_go_signatures_compatible(sig1, sig_param_mismatch) is False
    assert are_go_signatures_compatible(sig1, sig_type_mismatch) is False
    assert are_go_signatures_compatible(sig1, sig_return_mismatch) is False


def test_embedded_interface_and_struct_method_promotion() -> None:
    """Verify parsing and method resolution across embedded interfaces and embedded structs."""
    code = """
    package storage

    type Reader interface {
        Read(id string) ([]byte, error)
    }

    type Writer interface {
        Write(id string, data []byte) error
    }

    type ReadWriter interface {
        Reader
        Writer
        Sync() error
    }

    type BaseHelper struct {
        Tag string
    }

    func (b *BaseHelper) Sync() error {
        return nil
    }

    type FileStore struct {
        BaseHelper
    }

    func (f *FileStore) Read(id string) ([]byte, error) {
        return nil, nil
    }

    func (f *FileStore) Write(id string, data []byte) error {
        return nil
    }
    """
    tokens = tokenize_go(code)
    tree = GoASTParser(tokens).parse_file()

    assert "ReadWriter" in tree["interfaces"]
    assert "Reader" in tree["interfaces"]["ReadWriter"]["embedded_interfaces"]
    assert "Writer" in tree["interfaces"]["ReadWriter"]["embedded_interfaces"]

    assert "FileStore" in tree["structs"]
    assert "BaseHelper" in tree["structs"]["FileStore"]["embedded_structs"]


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

    callers = code["direct_callers"]
    assert any("controller.go" in c and "HandleCheckout" in c for c in callers)

    tests = code["tests_affected"]
    assert any("service_test.go" in t and "TestOrderService_ProcessOrder" in t for t in tests)

    edges = report.graph_edges
    indirect_edges = [
        e for e in edges if e["relationship"] == EdgeRelationship.DISPATCHES_INDIRECT.value
    ]
    assert len(indirect_edges) >= 1
    assert any("CompletePayment" in e["source"] for e in indirect_edges)

    impl_edges = [
        e for e in edges
        if e.get("classification") == "interface_implementation"
        or "implicitly satisfies" in e.get("evidence", "")
    ]
    assert len(impl_edges) >= 1
    assert any("OrderProcessor" in e["target"] for e in impl_edges)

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
async def test_go_val_fixture_impact() -> None:
    """Verify Go validation dataset: multiple interface implementations (KafkaSink, FileSink), incompatible signature rejection, and compiler assertions."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["pkg/stream/sink.go"],
        symbols=["PublishEvent"],
        workspace_root=str(VAL_FIXTURE_ROOT),
    )
    report = await engine.analyze(query)
    code = report.impacted_code
    callers = code["direct_callers"]
    tests = code["tests_affected"]
    edges = report.graph_edges

    # Direct callers: OrderProducer::SendOrderEvent and BatchProducer::FlushKafkaBatch
    assert any("order_producer.go" in c and "SendOrderEvent" in c for c in callers)
    assert any("batch_producer.go" in c and "FlushKafkaBatch" in c for c in callers)

    # Integration / unit test coverage
    assert any("sink_test.go" in t and "TestKafkaSink_PublishEvent" in t for t in tests)

    # Indirect interface polymorphic dispatch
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

    # Multiple valid implementations: FileSink and KafkaSink both satisfy EventSink
    impl_edges = [
        e for e in edges if e.get("classification") == "interface_implementation"
    ]
    assert any("FileSink" in e["source"] and "EventSink" in e["target"] for e in impl_edges)
    assert any("KafkaSink" in e["source"] and "EventSink" in e["target"] for e in impl_edges)

    # IncompatibleSink must NOT have an implementation edge
    assert not any("IncompatibleSink" in e["source"] for e in impl_edges)

    # Unlinked candidate callsite segregated to heuristic candidates
    candidates = code["heuristic_candidates"]
    assert any("DynamicPublish" in cand for cand in candidates)

    # Negative controls strictly rejected from callers and call edges
    assert not any("file_sink.go" in c for c in callers)
    assert not any("logger.go" in c for c in callers)
    assert not any("collector.go" in c for c in callers)
    assert not any("incompatible_sink.go" in c for c in callers)


@pytest.mark.asyncio
async def test_go_independent_holdout_docstore() -> None:
    """Verify fresh untouched independent Go semantic holdout: document store domain, embedded interfaces, promoted struct methods, competing implementations, and signature rejection."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["pkg/engine/docstore.go"],
        symbols=["WriteBlock"],
        workspace_root=str(HOLDOUT_FIXTURE_ROOT),
    )
    report = await engine.analyze(query)
    code = report.impacted_code
    callers = code["direct_callers"]
    tests = code["tests_affected"]
    edges = report.graph_edges

    # 1. Direct callers: BackupAgent::BackupSnapshot and IngestClient::IngestDocument
    assert any("backup_agent.go" in c and "BackupSnapshot" in c for c in callers)
    assert any("ingest_client.go" in c and "IngestDocument" in c for c in callers)

    # 2. Test coverage: DocumentStore unit test
    assert any("docstore_test.go" in t and "TestDocumentStore_WriteBlock" in t for t in tests)

    # 3. Indirect interface polymorphic dispatch (2 distinct interfaces: StorageEngine and embedded BlockWriter)
    indirect_edges = [
        e for e in edges if e["relationship"] == EdgeRelationship.DISPATCHES_INDIRECT.value
    ]
    assert len(indirect_edges) == 2
    sources = [e["source"] for e in indirect_edges]
    assert any("coordinator.go" in s and "Replicate" in s for s in sources)
    assert any("syncer.go" in s and "SyncBlock" in s for s in sources)

    # 4. Public package exposure via type alias
    pkg_edges = [e for e in edges if e["relationship"] == EdgeRelationship.EXPOSES_PACKAGE.value]
    assert len(pkg_edges) >= 1
    assert any("public_api.go" in e["source"] for e in pkg_edges)

    # 5. Interface implementation edges: DocumentStore implements both StorageEngine and BlockWriter
    impl_edges = [e for e in edges if e.get("classification") == "interface_implementation"]
    assert any("DocumentStore" in e["source"] and "StorageEngine" in e["target"] for e in impl_edges)
    assert any("DocumentStore" in e["source"] and "BlockWriter" in e["target"] for e in impl_edges)

    # 6. Incompatible signature rejection: AuditTrail and MetricStore must have ZERO implementation edges
    assert not any("AuditTrail" in e["source"] for e in impl_edges)
    assert not any("MetricStore" in e["source"] for e in impl_edges)

    # 7. Negative controls must not appear in callers or direct/indirect edges
    assert not any("memstore.go" in c for c in callers)
    assert not any("audit_trail.go" in c for c in callers)
    assert not any("metric_store.go" in c for c in callers)
    for e in edges:
        if e["relationship"] in ("calls", "dispatches_indirect"):
            assert "memstore.go" not in e["source"]
            assert "audit_trail.go" not in e["source"]
            assert "metric_store.go" not in e["source"]

    # 8. Dynamic reflection segregated to heuristic candidate
    candidates = code["heuristic_candidates"]
    assert any("DynamicWrite" in cand for cand in candidates)


@pytest.mark.asyncio
async def test_go_interface_query_discovers_all_competing_implementations() -> None:
    """Verify querying an interface discovers all valid implementing types (DocumentStore, MemoryStore) while rejecting incompatible signatures (AuditTrail, MetricStore)."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["pkg/engine/interfaces.go"],
        symbols=["WriteBlock"],
        workspace_root=str(HOLDOUT_FIXTURE_ROOT),
    )
    report = await engine.analyze(query)
    impl_edges = [e for e in report.graph_edges if e.get("classification") == "interface_implementation"]

    # Both DocumentStore and MemoryStore satisfy StorageEngine and BlockWriter
    assert any("DocumentStore" in e["source"] and "StorageEngine" in e["target"] for e in impl_edges)
    assert any("DocumentStore" in e["source"] and "BlockWriter" in e["target"] for e in impl_edges)
    assert any("MemoryStore" in e["source"] and "StorageEngine" in e["target"] for e in impl_edges)
    assert any("MemoryStore" in e["source"] and "BlockWriter" in e["target"] for e in impl_edges)

    # Incompatible signatures must NOT implement the interface
    assert not any("AuditTrail" in e["source"] for e in impl_edges)
    assert not any("MetricStore" in e["source"] for e in impl_edges)

