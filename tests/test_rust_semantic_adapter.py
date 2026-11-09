"""Unit and integration test suite for Pi Lite Rust Semantic Adapter."""
from pathlib import Path
import pytest

from mcp_server.impact.languages.rust import (
    RustSemanticAdapter,
    RustASTParser,
    clean_rust_type,
    resolve_receiver_type,
    tokenize_rust,
)
from mcp_server.impact.models import (
    BindingStrength,
    EdgeRelationship,
    UnifiedImpactQuery,
)
from mcp_server.impact.engine import UnifiedImpactEngine

PI_LITE_ROOT = Path(__file__).resolve().parent.parent
DEV_FIXTURE_ROOT = PI_LITE_ROOT / "tests" / "fixtures" / "phase11" / "rust"
TRANSFER_FIXTURE_ROOT = PI_LITE_ROOT / "tests" / "fixtures" / "phase11_transfer" / "rust"
VAL_FIXTURE_ROOT = PI_LITE_ROOT / "tests" / "fixtures" / "phase11_val" / "rust"
HOLDOUT_FIXTURE_ROOT = PI_LITE_ROOT / "tests" / "fixtures" / "phase11_semantic_holdout" / "rust"


def test_rust_tokenizer_and_clean_type() -> None:
    """Verify tokenizer handling of lifetimes, raw strings, attributes, and type cleaner."""
    code = """
    #[inline]
    pub struct Coordinator<'a, S: StorageEngine> {
        engine: &'a mut S,
        boxed: Box<dyn StorageEngine>,
    }
    """
    tokens = tokenize_rust(code)
    kinds = [t.kind for t in tokens]
    assert "ATTR" in kinds
    assert "LIFETIME" in kinds
    assert "IDENT" in kinds

    # Test clean_rust_type
    assert clean_rust_type("&'a mut MemoryEngine") == ("MemoryEngine", False)
    assert clean_rust_type("&mut dyn StorageEngine") == ("StorageEngine", True)
    assert clean_rust_type("Box<dyn StorageEngine>") == ("StorageEngine", True)
    assert clean_rust_type("&mut S") == ("S", False)
    assert clean_rust_type("OrderService") == ("OrderService", False)


def test_rust_ast_parser_items() -> None:
    """Verify recursive-descent parsing of structs, traits, impls, and functions."""
    code = """
    pub trait Processor {
        fn process(&self, id: &str) -> bool;
    }
    pub struct Service {
        pub name: String,
    }
    impl Processor for Service {
        fn process(&self, id: &str) -> bool { true }
    }
    impl Service {
        pub fn new() -> Self { Self { name: "test".to_string() } }
    }
    """
    tokens = tokenize_rust(code)
    parser = RustASTParser(tokens)
    tree = parser.parse_file()

    assert "Service" in tree["structs"]
    assert "Processor" in tree["traits"]
    assert len(tree["impls"]) == 2

    trait_impl = next(i for i in tree["impls"] if i["trait_name"] == "Processor")
    assert trait_impl["struct_name"] == "Service"
    assert len(trait_impl["methods"]) == 1
    assert trait_impl["methods"][0]["name"] == "process"


@pytest.mark.asyncio
async def test_rust_dev_fixture_impact() -> None:
    """Verify end-to-end impact resolution on Rust development fixture."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["src/order_service.rs"],
        symbols=["process_order"],
        workspace_root=str(DEV_FIXTURE_ROOT),
    )
    report = await engine.analyze(query)
    code = report.impacted_code

    # Direct callers must contain checkout controller; trait impl forwarder must NOT be attributed as direct caller
    callers = code["direct_callers"]
    assert any("checkout_controller.rs" in c for c in callers)
    assert not any("payment_processor.rs" in c for c in callers)

    # Tests affected must contain integration test
    tests = code["tests_affected"]
    assert any("test_order_service.rs" in t for t in tests)

    # Dynamic trait object polymorphic dispatch edge must exist
    edges = report.graph_edges
    indirect_edges = [
        e for e in edges if e["relationship"] == EdgeRelationship.DISPATCHES_INDIRECT.value
    ]
    assert len(indirect_edges) >= 1
    assert any("PaymentProcessor" in e["source"] for e in indirect_edges)

    # Negative control AuditLogger must be completely rejected
    assert not any("audit_logger.rs" in c for c in callers)
    assert not any("audit_logger.rs" in t for t in tests)
    assert not any("audit_logger.rs" in e["source"] for e in edges if e["relationship"] in ("calls", "dispatches_indirect"))


@pytest.mark.asyncio
async def test_rust_transfer_fixture_impact() -> None:
    """Verify generalization across different identifiers in transfer validation fixture."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["src/inventory_service.rs"],
        symbols=["reserve_stock"],
        workspace_root=str(TRANSFER_FIXTURE_ROOT),
    )
    report = await engine.analyze(query)
    code = report.impacted_code

    callers = code["direct_callers"]
    assert any("warehouse_dispatcher.rs" in c for c in callers)
    assert not any("stock_allocator.rs" in c for c in callers)

    # Negative control AuditMetricsStore must be rejected
    assert not any("audit_metrics.rs" in c for c in callers)


@pytest.mark.asyncio
async def test_rust_semantic_val_impact() -> None:
    """Verify complex semantic patterns on reclassified validation dataset: generic bounds, dynamic trait objects, macros, and negative controls."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["src/engine/storage.rs"],
        symbols=["flush_buffer"],
        workspace_root=str(VAL_FIXTURE_ROOT),
    )
    report = await engine.analyze(query)
    code = report.impacted_code

    # Direct caller: DatabaseSync::sync_now
    callers = code["direct_callers"]
    assert any("sync.rs" in c and "sync_now" in c for c in callers)

    # Indirect dispatches: sync_dyn (&mut dyn StorageEngine) and sync_generic (<S: StorageEngine>)
    edges = report.graph_edges
    indirect_edges = [
        e for e in edges if e["relationship"] == EdgeRelationship.DISPATCHES_INDIRECT.value
    ]
    assert len(indirect_edges) >= 2
    sources = [e["source"] for e in indirect_edges]
    assert any("sync_dyn" in s for s in sources)
    assert any("sync_generic" in s for s in sources)

    # Neither dynamic trait object nor generic dispatch should be classified as verified direct callers
    assert not any("sync_dyn" in c for c in callers)
    assert not any("sync_generic" in c for c in callers)

    # Macro candidate: flush_storage! must be segregated to candidates
    candidates = code["heuristic_candidates"]
    assert any("flush_storage" in cand for cand in candidates)

    # Negative controls NetworkSocket and FileWriter must be strictly rejected
    assert not any("socket.rs" in c for c in callers)
    assert not any("file.rs" in c for c in callers)
    assert not any("socket.rs" in e["source"] for e in edges if e["relationship"] in ("calls", "dispatches_indirect"))
    assert not any("file.rs" in e["source"] for e in edges if e["relationship"] in ("calls", "dispatches_indirect"))


@pytest.mark.asyncio
async def test_fresh_independent_rust_semantic_holdout() -> None:
    """Verify fresh independent Rust semantic holdout: qualified syntax, dynamic trait objects, macros, and multiple negative controls."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["src/sinks/kafka.rs"],
        symbols=["dispatch_event"],
        workspace_root=str(HOLDOUT_FIXTURE_ROOT),
    )
    report = await engine.analyze(query)
    code = report.impacted_code
    callers = code["direct_callers"]
    tests = code["tests_affected"]
    edges = report.graph_edges

    # 1. Direct callers: OrderDispatcher::send_order_event and BatchDispatcher::flush_kafka_batch (<KafkaSink as MessageSink>::dispatch_event)
    assert any("order.rs" in c and "send_order_event" in c for c in callers)
    assert any("batch.rs" in c and "flush_kafka_batch" in c for c in callers)

    # 2. Integration test coverage
    assert any("test_kafka_pipeline.rs" in t for t in tests)

    # 3. Dynamic trait object dispatch & Generic trait bound dispatch
    indirect_edges = [
        e for e in edges if e["relationship"] == EdgeRelationship.DISPATCHES_INDIRECT.value
    ]
    assert len(indirect_edges) == 2
    assert any("router.rs" in e["source"] and "route_event" in e["source"] for e in indirect_edges)
    assert any("broadcast.rs" in e["source"] and "broadcast" in e["source"] for e in indirect_edges)
    assert not any("router.rs" in c for c in callers)
    assert not any("broadcast.rs" in c for c in callers)

    # 4. Macro candidate: emit_sink_event! segregated with confidence=0.45
    candidates = code["heuristic_candidates"]
    assert any("emit_sink_event" in cand for cand in candidates)

    # 5. Negative controls: FileDispatcher, AuditLogger, MetricCollector all strictly rejected
    assert not any("file_sync.rs" in c for c in callers)
    assert not any("logger.rs" in c for c in callers)
    assert not any("collector.rs" in c for c in callers)
    for e in edges:
        if e["relationship"] in ("calls", "dispatches_indirect"):
            assert "file_sync.rs" not in e["source"]
            assert "logger.rs" not in e["source"]
            assert "collector.rs" not in e["source"]


def test_rust_method_level_generics_ast_parser() -> None:
    """Verify that method-level generic bounds on impl methods are preserved and merged with impl bounds."""
    code = """
    pub trait DataSink {
        fn write_record(&mut self, rec: &str) -> bool;
    }

    pub struct RecordPipeline;

    impl RecordPipeline {
        pub fn ingest<S: DataSink>(sink: &mut S, item: &str) -> bool {
            sink.write_record(item)
        }
    }
    """
    tokens = tokenize_rust(code)
    tree = RustASTParser(tokens).parse_file()
    assert len(tree["impls"]) == 1
    imp = tree["impls"][0]
    assert len(imp["methods"]) == 1
    method = imp["methods"][0]
    assert method["name"] == "ingest"
    assert method["generics"] == {"S": "DataSink"}
    assert method["params"]["sink"] == "&mut S"


@pytest.mark.asyncio
async def test_trait_vs_concrete_target_binding() -> None:
    """Verify semantic distinction between concrete calls, trait dispatch, and typed implementation relationships."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["src/sinks/kafka.rs"],
        symbols=["dispatch_event"],
        workspace_root=str(HOLDOUT_FIXTURE_ROOT),
    )
    report = await engine.analyze(query)
    edges = report.graph_edges

    # Item 1: Generic trait bound dispatch -> target is MessageSink::dispatch_event (trait method)
    broadcast_edges = [
        e for e in edges
        if "broadcast.rs" in e["source"] and e["relationship"] == EdgeRelationship.DISPATCHES_INDIRECT.value
    ]
    assert len(broadcast_edges) == 1
    assert "symbol:MessageSink::dispatch_event" in broadcast_edges[0]["target"]
    assert "KafkaSink::dispatch_event" not in broadcast_edges[0]["target"]
    assert broadcast_edges[0]["attributes"].get("container_class") == "MessageSink"

    # Item 2: Dynamic trait object dispatch -> target is MessageSink::dispatch_event (trait method)
    router_edges = [
        e for e in edges
        if "router.rs" in e["source"] and e["relationship"] == EdgeRelationship.DISPATCHES_INDIRECT.value
    ]
    assert len(router_edges) == 1
    assert "symbol:MessageSink::dispatch_event" in router_edges[0]["target"]
    assert "KafkaSink::dispatch_event" not in router_edges[0]["target"]
    assert router_edges[0]["attributes"].get("container_class") == "MessageSink"

    # Item 3: Inherent concrete receiver call -> resolves to KafkaSink::dispatch_event
    order_edges = [
        e for e in edges
        if "order.rs" in e["source"] and e["relationship"] == EdgeRelationship.CALLS.value
    ]
    assert len(order_edges) == 1
    assert "symbol:KafkaSink::dispatch_event" in order_edges[0]["target"]
    assert order_edges[0]["attributes"].get("container_class") == "KafkaSink"

    # Item 4: Fully qualified call <KafkaSink as MessageSink>::dispatch_event -> resolves to KafkaSink::dispatch_event
    batch_edges = [
        e for e in edges
        if "batch.rs" in e["source"] and e["relationship"] == EdgeRelationship.CALLS.value
    ]
    assert len(batch_edges) == 1
    assert "symbol:KafkaSink::dispatch_event" in batch_edges[0]["target"]
    assert batch_edges[0]["attributes"].get("container_class") == "KafkaSink"

    # Item 5: Typed implementation relationships distinguish KafkaSink and FileSink
    impl_edges = [
        e for e in edges
        if e.get("classification") == "trait_implementation"
        and e["relationship"] == EdgeRelationship.CONNECTS_TO.value
    ]
    assert len(impl_edges) >= 2
    # KafkaSink impl edge
    kafka_impl = next(e for e in impl_edges if "KafkaSink" in e["source"])
    assert "symbol:KafkaSink::dispatch_event@src/sinks/kafka.rs" in kafka_impl["source"]
    assert "symbol:MessageSink::dispatch_event@src/sinks/kafka.rs" in kafka_impl["target"]
    assert kafka_impl["attributes"]["implementing_struct"] == "KafkaSink"
    assert kafka_impl["attributes"]["implemented_trait"] == "MessageSink"

    # FileSink impl edge
    file_impl = next(e for e in impl_edges if "FileSink" in e["source"])
    assert "symbol:FileSink::dispatch_event@src/sinks/file.rs" in file_impl["source"]
    assert "symbol:MessageSink::dispatch_event@src/sinks/kafka.rs" in file_impl["target"]
    assert file_impl["attributes"]["implementing_struct"] == "FileSink"
    assert file_impl["attributes"]["implemented_trait"] == "MessageSink"


