"""Tests for Phase 10B backward-compatible typed impact edge representation."""
from mcp_server.impact.models import (
    BindingStrength,
    ConfidenceTier,
    EdgeRelationship,
    ImpactSeverity,
    ResolutionEvidence,
    TestIntent,
    UnifiedImpactEdge,
)


def test_edge_relationship_enum_values_and_compatibility():
    """Confirms that EdgeRelationship enums string-compare identically to raw legacy string values."""
    assert EdgeRelationship.CALLS == "calls"
    assert EdgeRelationship.EXPOSES == "exposes"
    assert EdgeRelationship.READS_FROM == "reads_from"
    assert EdgeRelationship.WRITES_TO == "writes_to"

    # New typed relations
    assert EdgeRelationship.CALLS_DIRECT == "calls_direct"
    assert EdgeRelationship.DISPATCHES_INDIRECT == "dispatches_indirect"
    assert EdgeRelationship.COVERS_TEST == "covers_test"
    assert EdgeRelationship.EXPOSES_PACKAGE == "exposes_package"
    assert EdgeRelationship.DECLARES_METHOD == "declares_method"


def test_legacy_edge_instantiation_backward_compatibility():
    """Proves that legacy code instantiating UnifiedImpactEdge with raw strings remains 100% compatible."""
    edge = UnifiedImpactEdge(
        source="service:billing",
        target="http_route:POST:/api/v1/charge",
        relationship="exposes",
        confidence=1.0,
        tier=ConfidenceTier.CONFIRMED_DIRECT.value,
    )
    d = edge.to_dict()

    assert d["source"] == "service:billing"
    assert d["target"] == "http_route:POST:/api/v1/charge"
    assert d["relationship"] == "exposes"
    assert d["confidence"] == 1.0
    assert d["tier"] == "confirmed_direct"
    assert d["attributes"] == {}


def test_create_direct_call_factory():
    """Tests create_direct_call factory method with exact AST symbol binding."""
    edge = UnifiedImpactEdge.create_direct_call(
        source="catalog/cli.py",
        target="catalog/amazon/submission.py::execute_live_submission",
        confidence=1.0,
        evidence="cli.py:340 Call(execute_live_submission)",
        line_number=340,
        binding=BindingStrength.EXACT_AST_SYMBOL.value,
    )
    d = edge.to_dict()

    assert d["relationship"] == "calls"  # Preserves legacy 'calls' for direct syntax callers
    assert d["classification"] == "direct_call"
    assert d["confidence"] == 1.0
    assert d["tier"] == "confirmed_direct"
    assert d["attributes"]["binding_strength"] == "exact_ast_symbol"
    assert d["attributes"]["line_number"] == 340


def test_create_indirect_dispatch_factory():
    """Tests create_indirect_dispatch factory method with container receiver binding."""
    edge = UnifiedImpactEdge.create_indirect_dispatch(
        source="catalog/reconciliation/refresh_adapter.py",
        target="catalog/reconciliation/reconciler.py::reconcile",
        confidence=0.85,
        evidence="reconciler.reconcile() called on injected instance",
        container_class="ListingStatusReconciler",
        line_number=115,
        binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
    )
    d = edge.to_dict()

    assert d["relationship"] == "dispatches_indirect"
    assert d["classification"] == "indirect_dispatch"
    assert d["confidence"] == 0.85
    assert d["tier"] == "confirmed_transitive"
    assert d["attributes"]["container_class"] == "ListingStatusReconciler"
    assert d["attributes"]["binding_strength"] == "receiver_type_resolved"
    assert d["attributes"]["line_number"] == 115


def test_create_test_coverage_factory_negative_assertion():
    """Tests create_test_coverage factory method for negative-assertion invariant test."""
    edge = UnifiedImpactEdge.create_test_coverage(
        source="tests/legacy_phase11c/test_phase11c3_qualification.py",
        target="catalog/amazon/submission.py::execute_live_submission",
        test_intent=TestIntent.NEGATIVE_ASSERTION.value,
        execution_observed=False,
        confidence=0.90,
        evidence="Docstring and mock inspection asserts execute_live_submission is not called in dry run",
        line_number=303,
    )
    d = edge.to_dict()

    assert d["relationship"] == "covers_test"
    assert d["classification"] == "test_coverage"
    assert d["attributes"]["test_intent"] == "negative_assertion"
    assert d["attributes"]["execution_observed"] is False
    assert d["attributes"]["line_number"] == 303


def test_create_package_exposure_and_method_declaration_chain():
    """Tests two-hop exposure: Package -> EXPOSES_PACKAGE -> Class -> DECLARES_METHOD -> Method."""
    edge_pkg = UnifiedImpactEdge.create_package_exposure(
        source="catalog/reconciliation/__init__.py",
        target="catalog/reconciliation/reconciler.py::ListingStatusReconciler",
        exposed_symbol="ListingStatusReconciler",
        confidence=1.0,
        evidence="__all__ exports ListingStatusReconciler",
        line_number=55,
    )
    d_pkg = edge_pkg.to_dict()
    assert d_pkg["relationship"] == "exposes_package"
    assert d_pkg["source"] == "catalog/reconciliation/__init__.py"
    assert d_pkg["target"] == "catalog/reconciliation/reconciler.py::ListingStatusReconciler"
    assert d_pkg["attributes"]["exposed_symbol"] == "ListingStatusReconciler"

    edge_decl = UnifiedImpactEdge.create_method_declaration(
        container_class="catalog/reconciliation/reconciler.py::ListingStatusReconciler",
        method="catalog/reconciliation/reconciler.py::reconcile",
        confidence=1.0,
        line_number=82,
    )
    d_decl = edge_decl.to_dict()
    assert d_decl["relationship"] == "declares_method"
    assert d_decl["source"] == "catalog/reconciliation/reconciler.py::ListingStatusReconciler"
    assert d_decl["target"] == "catalog/reconciliation/reconciler.py::reconcile"


def test_create_test_coverage_default_execution_observed_is_none():
    """Verifies that static analysis creates test coverage with execution_observed=None by default."""
    edge = UnifiedImpactEdge.create_test_coverage(
        source="tests/test_example.py",
        target="example.py::func",
        test_intent=TestIntent.DIRECT_EXECUTION.value,
        line_number=10,
    )
    d = edge.to_dict()
    assert d["attributes"]["execution_observed"] is None
    assert d["attributes"]["test_intent"] == "direct_execution"


def test_typed_edge_json_and_mcp_serialization():
    """Confirms that edges serialize cleanly to standard JSON for MCP tool results without enum leaking."""
    import json

    edge = UnifiedImpactEdge.create_direct_call(
        source="catalog/cli.py",
        target="catalog/amazon/submission.py::execute_live_submission",
        confidence=1.0,
        evidence="cli.py:340",
        line_number=340,
        binding=BindingStrength.EXACT_AST_SYMBOL.value,
    )
    d = edge.to_dict()
    json_str = json.dumps(d)
    parsed = json.loads(json_str)

    assert isinstance(parsed["relationship"], str)
    assert parsed["relationship"] == "calls"
    assert parsed["attributes"]["binding_strength"] == "exact_ast_symbol"


def test_typed_edge_unknown_relationship_compatibility():
    """Confirms that unexpected or unknown relationship strings do not crash Edge parsing or serialization."""
    edge = UnifiedImpactEdge(
        source="unknown_a",
        target="unknown_b",
        relationship="custom_external_plugin_relation",
        confidence=0.5,
    )
    d = edge.to_dict()
    assert d["relationship"] == "custom_external_plugin_relation"
