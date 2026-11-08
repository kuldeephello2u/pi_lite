"""Tests for Phase 10B/10D backward-compatible typed impact edge representation."""
import pytest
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


@pytest.mark.asyncio
async def test_code_impact_provider_presentation_invariants_and_typed_edges(tmp_path):
    """Verifies that CodeImpactProvider:
    1. Preserves verified calls in direct_callers.
    2. Isolates unlinked heuristic calls in heuristic_candidates.
    3. Detects negative invariant tests as covers_test with negative_assertion intent.
    4. Detects package __init__.py exposure as exposes_package and declares_method.
    5. Detects indirect dispatch as dispatches_indirect.
    """
    pkg_dir = tmp_path / "pkg"
    pkg_dir.mkdir()
    init_file = pkg_dir / "__init__.py"
    target_file = pkg_dir / "target.py"
    test_file = tmp_path / "tests" / "test_target.py"
    (tmp_path / "tests").mkdir()
    heuristic_file = tmp_path / "other" / "unlinked.py"
    (tmp_path / "other").mkdir()
    indirect_file = tmp_path / "pkg" / "adapter.py"

    target_file.write_text(
        "class ServiceWorker:\n"
        "    def execute_task(self):\n"
        "        return True\n"
    )
    init_file.write_text(
        "from pkg.target import ServiceWorker\n"
        "__all__ = ['ServiceWorker']\n"
    )
    test_file.write_text(
        "from pkg.target import ServiceWorker\n"
        "class TestPreflight:\n"
        "    '''execute_task must not be called during preflight dry run.'''\n"
        "    def test_dry(self):\n"
        "        pass\n"
    )
    heuristic_file.write_text(
        "def unrelated_job(worker):\n"
        "    worker.execute_task()\n"
    )
    indirect_file.write_text(
        "from pkg.target import ServiceWorker\n"
        "class TaskAdapter:\n"
        "    def __init__(self):\n"
        "        self.worker = ServiceWorker()\n"
        "    def run(self):\n"
        "        return self.worker.execute_task()\n"
    )

    from mcp_server.impact.providers.code import CodeImpactProvider
    from mcp_server.impact.models import UnifiedImpactQuery

    provider = CodeImpactProvider()
    query = UnifiedImpactQuery(
        files=["pkg/target.py"],
        symbols=["execute_task"],
        workspace_root=str(tmp_path),
        include_db=False,
        include_topology=False,
        include_docs=False,
    )
    res = await provider.analyze(query, {})
    meta = res.metadata

    # 1. Unlinked candidate must not appear in direct_callers
    assert not any("unlinked.py" in c for c in meta["direct_callers"])
    assert any("unlinked.py" in c for c in meta["heuristic_candidates"])

    # 2. Negative invariant test must not appear in direct_callers or tests_affected
    assert not any("test_target.py" in c for c in meta["direct_callers"])
    assert not any("test_target.py" in c for c in meta["tests_affected"])
    assert any("test_target.py" in c for c in meta["invariant_tests"])

    # 3. Edges must contain covers_test with negative_assertion
    inv_edges = [e for e in res.edges if e.relationship == "covers_test" and e.attributes.get("test_intent") == "negative_assertion"]
    assert len(inv_edges) == 1
    assert "test_target.py" in inv_edges[0].source

    # 4. Edges must contain exposes_package and declares_method for __init__.py
    pkg_edges = [e for e in res.edges if e.relationship == "exposes_package"]
    assert len(pkg_edges) == 1
    assert "pkg/__init__.py" in pkg_edges[0].source
    assert pkg_edges[0].attributes["exposed_symbol"] == "ServiceWorker"

    decl_edges = [e for e in res.edges if e.relationship == "declares_method"]
    assert len(decl_edges) == 1
    assert "ServiceWorker" in decl_edges[0].source
    assert "execute_task" in decl_edges[0].target

    # 5. Indirect dispatch edge
    ind_edges = [e for e in res.edges if e.relationship == "dispatches_indirect"]
    assert len(ind_edges) == 1
    assert "adapter.py" in ind_edges[0].source


@pytest.mark.asyncio
async def test_invariant_test_evidence_taxonomy_levels(tmp_path):
    """Verifies the three-tier evidence qualification taxonomy for test invariants:
    1. Method mentioned in docstring -> candidate_test_relationship (HEURISTIC_TEXTUAL, confidence 0.50).
    2. Docstring invariant intent + underlying mock assertion -> candidate_invariant_test (HEURISTIC_TEXTUAL, confidence 0.70).
    3. Direct mock of target asserted not called -> verified_negative_invariant_test (STATIC_RESOLVED, confidence 0.90).
    """
    pkg_dir = tmp_path / "pkg"
    pkg_dir.mkdir()
    target_file = pkg_dir / "service.py"
    target_file.write_text(
        "class OrderService:\n"
        "    def cancel_order(self, order_id):\n"
        "        pass\n"
    )

    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()

    # Level 1: Mentioned in docstring only
    l1_file = tests_dir / "test_docstring_only.py"
    l1_file.write_text(
        "from pkg.service import OrderService\n"
        "class TestDocumentation:\n"
        "    '''cancel_order is tested for boundary conditions.'''\n"
        "    def test_doc(self):\n"
        "        assert True\n"
    )

    # Level 2: Invariant intent + underlying mock assertion
    l2_file = tests_dir / "test_invariant_underlying.py"
    l2_file.write_text(
        "from pkg.service import OrderService\n"
        "class TestPreflightInvariant:\n"
        "    '''cancel_order must not be called during dry run.'''\n"
        "    def test_dry_run(self):\n"
        "        mock_api_client.delete_endpoint.assert_not_called()\n"
    )

    # Level 3: Direct mock assertion of target
    l3_file = tests_dir / "test_invariant_direct.py"
    l3_file.write_text(
        "from pkg.service import OrderService\n"
        "def test_direct_cancel_guard():\n"
        "    mock_cancel_order.assert_not_called()\n"
    )

    from mcp_server.impact.providers.code import CodeImpactProvider
    from mcp_server.impact.models import UnifiedImpactQuery

    provider = CodeImpactProvider()
    query = UnifiedImpactQuery(
        files=["pkg/service.py"],
        symbols=["cancel_order"],
        workspace_root=str(tmp_path),
        include_db=False,
        include_topology=False,
        include_docs=False,
    )
    res = await provider.analyze(query, {})

    # Check edges
    covers_edges = [e for e in res.edges if e.relationship == "covers_test"]
    assert len(covers_edges) == 3

    # Check Level 1 edge
    e1 = next(e for e in covers_edges if "test_docstring_only.py" in e.source)
    assert e1.classification == "candidate_test_relationship"
    assert e1.resolution_evidence == "HEURISTIC_TEXTUAL"
    assert e1.confidence == 0.50
    assert e1.tier == "inferred_contract"

    # Check Level 2 edge
    e2 = next(e for e in covers_edges if "test_invariant_underlying.py" in e.source)
    assert e2.classification == "candidate_invariant_test"
    assert e2.resolution_evidence == "HEURISTIC_TEXTUAL"
    assert e2.confidence == 0.70
    assert e2.tier == "inferred_contract"
    assert e2.attributes["test_intent"] == "negative_assertion"

    # Check Level 3 edge
    e3 = next(e for e in covers_edges if "test_invariant_direct.py" in e.source)
    assert e3.classification == "verified_negative_invariant_test"
    assert e3.resolution_evidence == "STATIC_RESOLVED"
    assert e3.confidence == 0.90
    assert e3.tier == "confirmed_direct"
    assert e3.attributes["test_intent"] == "negative_assertion"

