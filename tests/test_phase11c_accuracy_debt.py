"""Focused regression test suite for Phase 11C Python and Rust accuracy debt remediation."""
from pathlib import Path
import pytest

from mcp_server.impact.engine import UnifiedImpactEngine
from mcp_server.impact.models import (
    EdgeRelationship,
    UnifiedImpactQuery,
)

PI_LITE_ROOT = Path(__file__).resolve().parent.parent
PY_DEV_ROOT = PI_LITE_ROOT / "tests" / "fixtures" / "phase11" / "python"
PY_TRANSFER_ROOT = PI_LITE_ROOT / "tests" / "fixtures" / "phase11_transfer" / "python"
PY_HOLDOUT_ROOT = PI_LITE_ROOT / "tests" / "fixtures" / "phase11_semantic_holdout" / "python"
RS_DEV_ROOT = PI_LITE_ROOT / "tests" / "fixtures" / "phase11" / "rust"
RS_TRANSFER_ROOT = PI_LITE_ROOT / "tests" / "fixtures" / "phase11_transfer" / "rust"
RS_HOLDOUT_ROOT = PI_LITE_ROOT / "tests" / "fixtures" / "phase11_semantic_holdout" / "rust"


@pytest.mark.asyncio
async def test_python_direct_caller_vs_indirect_dispatch_demotion() -> None:
    """Verify that Python protocol invocations are classified as indirect dispatch and NOT direct callers."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["src/order_service.py"],
        symbols=["process_order"],
        workspace_root=str(PY_DEV_ROOT),
    )
    report = await engine.analyze(query)
    code = report.impacted_code
    edges = report.graph_edges

    callers = code["direct_callers"]
    # 1. CheckoutController calls OrderService directly -> must be in direct callers
    assert any("checkout_controller.py" in c for c in callers)
    # 2. PaymentProcessor dispatches via IOrderReceiver Protocol -> must NOT be in direct callers
    assert not any("payment_processor.py" in c for c in callers)

    # 3. Indirect dispatch edge must exist from PaymentProcessor with implementor metadata
    indirect_edges = [
        e for e in edges if e["relationship"] == EdgeRelationship.DISPATCHES_INDIRECT.value
    ]
    assert len(indirect_edges) >= 1
    pp_edge = next(e for e in indirect_edges if "payment_processor.py" in e["source"])
    assert pp_edge["attributes"].get("implemented_by") == ["OrderService"]
    assert any("order_service.py" in f for f in pp_edge["attributes"].get("implemented_by_files", []))

    # 4. Direct calls edge must exist for CheckoutController
    call_edges = [
        e for e in edges if e["relationship"] == EdgeRelationship.CALLS.value
    ]
    assert any("checkout_controller.py" in e["source"] for e in call_edges)


@pytest.mark.asyncio
async def test_python_transfer_protocol_indirect_dispatch() -> None:
    """Verify that Python transfer fixture correctly distinguishes concrete call from Protocol dispatch."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["src/inventory_service.py"],
        symbols=["reserve_stock"],
        workspace_root=str(PY_TRANSFER_ROOT),
    )
    report = await engine.analyze(query)
    code = report.impacted_code
    edges = report.graph_edges

    callers = code["direct_callers"]
    assert any("warehouse_dispatcher.py" in c for c in callers)
    assert not any("stock_allocator.py" in c for c in callers)

    indirect_edges = [
        e for e in edges if e["relationship"] == EdgeRelationship.DISPATCHES_INDIRECT.value
    ]
    assert any("stock_allocator.py" in e["source"] for e in indirect_edges)


@pytest.mark.asyncio
async def test_rust_trait_forwarder_demotion_and_indirect_metadata() -> None:
    """Verify that Rust trait forwarder is not a direct caller and indirect dispatch has implementor metadata."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["src/order_service.rs"],
        symbols=["process_order"],
        workspace_root=str(RS_DEV_ROOT),
    )
    report = await engine.analyze(query)
    code = report.impacted_code
    edges = report.graph_edges

    callers = code["direct_callers"]
    # 1. CheckoutController is the genuine direct caller
    assert any("checkout_controller.rs" in c for c in callers)
    # 2. Trait forwarder in payment_processor.rs must NOT be in direct callers
    assert not any("payment_processor.rs" in c for c in callers)

    # 3. Exactly one production direct call edge (CheckoutController)
    call_edges = [
        e for e in edges
        if e["relationship"] == EdgeRelationship.CALLS.value
        and not e.get("attributes", {}).get("is_test")
    ]
    assert len(call_edges) == 1
    assert "checkout_controller.rs" in call_edges[0]["source"]

    # 4. Trait object indirect dispatch edge must exist with accurate implemented_by metadata
    indirect_edges = [
        e for e in edges if e["relationship"] == EdgeRelationship.DISPATCHES_INDIRECT.value
    ]
    assert len(indirect_edges) >= 1
    pp_edge = next(e for e in indirect_edges if "payment_processor.rs" in e["source"])
    assert "OrderService" in pp_edge["attributes"].get("implemented_by", [])
    assert any("order_service.rs" in f for f in pp_edge["attributes"].get("implemented_by_files", []))


@pytest.mark.asyncio
async def test_rust_transfer_trait_forwarder_demotion() -> None:
    """Verify that Rust transfer fixture demotes trait forwarder and resolves indirect dispatch."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["src/inventory_service.rs"],
        symbols=["reserve_stock"],
        workspace_root=str(RS_TRANSFER_ROOT),
    )
    report = await engine.analyze(query)
    code = report.impacted_code
    edges = report.graph_edges

    callers = code["direct_callers"]
    assert any("warehouse_dispatcher.rs" in c for c in callers)
    assert not any("stock_allocator.rs" in c for c in callers)

    indirect_edges = [
        e for e in edges if e["relationship"] == EdgeRelationship.DISPATCHES_INDIRECT.value
    ]
    assert any("stock_allocator.rs" in e["source"] for e in indirect_edges)


@pytest.mark.asyncio
async def test_python_holdout_concrete_vs_polymorphic_dispatch() -> None:
    """Verify that Python holdout fixture cleanly separates concrete caller from polymorphic dispatch."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["src/security/alerts/email.py"],
        symbols=["dispatch_alert"],
        workspace_root=str(PY_HOLDOUT_ROOT),
    )
    report = await engine.analyze(query)
    code = report.impacted_code
    edges = report.graph_edges

    callers = code["direct_callers"]
    assert any("incident_manager.py::report_critical_incident" in c for c in callers)
    assert not any("broadcast_to_backends" in c for c in callers)
    assert not any("logger.py" in c for c in callers)
    assert not any("script.py" in c for c in callers)

    indirect_edges = [
        e for e in edges if e["relationship"] == EdgeRelationship.DISPATCHES_INDIRECT.value
    ]
    assert len(indirect_edges) >= 1
    assert any("broadcast_to_backends" in e["source"] for e in indirect_edges)


@pytest.mark.asyncio
async def test_rust_holdout_trait_forwarder_and_dispatch() -> None:
    """Verify that Rust holdout fixture correctly handles trait forwarders and indirect dispatches."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["src/sinks/kafka.rs"],
        symbols=["dispatch_event"],
        workspace_root=str(RS_HOLDOUT_ROOT),
    )
    report = await engine.analyze(query)
    code = report.impacted_code
    edges = report.graph_edges

    callers = code["direct_callers"]
    # Direct callers should not include negative controls
    assert not any("metrics_sink.rs" in c for c in callers)
    assert not any("audit_relay.rs" in c for c in callers)

    indirect_edges = [
        e for e in edges if e["relationship"] == EdgeRelationship.DISPATCHES_INDIRECT.value
    ]
    assert len(indirect_edges) >= 1

