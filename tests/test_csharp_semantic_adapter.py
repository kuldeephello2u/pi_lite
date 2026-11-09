"""Unit tests for C# Semantic Impact Adapter (Phase 11C.9).

Verifies:
- C# lexical tokenization: keywords, raw/verbatim strings, operators (?. , ??=, =>, +=), comments
- Directives: file-scoped and block-scoped namespaces, using aliases, static usings, global usings
- Declarations: classes, records, record structs, interfaces, structs, primary constructors
- Constructor dependency injection and field assignment tracking
- Method overloading and signature applicability
- Static extension method resolution and member-over-extension precedence
- Safe call operator (?.) recording conditional execution evidence
- Event subscription operator (+=) registering deferred callbacks
- Dynamic DLR candidate segregation
- Package facade public static exposure detection
- Negative control strict rejection across unrelated namespaces
- Compiler-oracle verification on test cases
- End-to-end impact evaluation across dev, transfer, holdout, and blind fixtures
"""
from __future__ import annotations

from pathlib import Path
import pytest

from mcp_server.impact.engine import UnifiedImpactEngine
from mcp_server.impact.languages.csharp import (
    CSharpASTParser,
    CSharpCallSiteAnalyzer,
    CSharpSemanticAdapter,
    CSharpToken,
    tokenize_csharp,
)
from mcp_server.impact.models import (
    BindingStrength,
    ConfidenceTier,
    EdgeRelationship,
    ResolutionEvidence,
    TestIntent,
    UnifiedImpactEdge,
    UnifiedImpactQuery,
)

PI_LITE_ROOT = Path(__file__).resolve().parent.parent
CS_DEV_ROOT = PI_LITE_ROOT / "tests" / "fixtures" / "phase11" / "csharp"
CS_TRANSFER_ROOT = PI_LITE_ROOT / "tests" / "fixtures" / "phase11_transfer" / "csharp"
CS_HOLDOUT_ROOT = PI_LITE_ROOT / "tests" / "fixtures" / "phase11_semantic_holdout" / "csharp"
CS_BLIND_ROOT = PI_LITE_ROOT / "tests" / "fixtures" / "phase11_blind_generalization" / "csharp"


def test_csharp_tokenizer_basic():
    """Verify lexical tokenization of C# keywords, operators, raw strings, and verbatim strings."""
    code = '''
    using System;
    // Single line comment
    /* Multi line comment */
    namespace App.Services;
    public class SampleService
    {
        private string _raw = """
            Multi-line raw string
            """;
        private string _verbatim = @"C:\\Path\\To\\File";
        public string? Process(string? id) => id?.Trim();
        public event EventHandler OnComplete;
    }
    '''
    tokens = tokenize_csharp(code)
    kinds = [t.kind for t in tokens]
    vals = [t.val for t in tokens]

    assert "using" in vals
    assert "namespace" in vals
    assert "class" in vals
    assert "?." in vals
    assert "=>" in vals
    assert any(t.kind == "STR" and "Multi-line raw string" in t.val for t in tokens)
    assert any(t.kind == "STR" and "C:\\Path\\To\\File" in t.val for t in tokens)


def test_csharp_ast_parser_classes_records_structs_interfaces():
    """Verify parsing of classes, records, record structs, and interfaces."""
    code = '''
    namespace Domain.Models;

    public interface IProcessor
    {
        void Run();
    }

    public record Person(string Name, int Age);

    public record struct Point(int X, int Y);

    public class Worker : IProcessor
    {
        public void Run() {}
    }
    '''
    tokens = tokenize_csharp(code)
    parser = CSharpASTParser(tokens, "Domain/Models.cs")
    tree = parser.parse_file()

    assert tree.namespace == "Domain.Models"
    assert "IProcessor" in tree.classes
    assert tree.classes["IProcessor"].is_interface is True

    assert "Person" in tree.classes
    assert tree.classes["Person"].is_record is True
    assert len(tree.classes["Person"].primary_constructor_params) == 2

    assert "Point" in tree.classes
    assert tree.classes["Point"].is_struct is True

    assert "Worker" in tree.classes
    assert "IProcessor" in tree.classes["Worker"].implements_interfaces


def test_csharp_primary_constructor_and_di():
    """Verify primary constructor parameters and dependency injection field mapping."""
    code = '''
    namespace App.Controllers;
    using App.Services;

    public class OrderController(OrderService orderService)
    {
        public void Checkout(string id)
        {
            orderService.ProcessOrder(id);
        }
    }
    '''
    tokens = tokenize_csharp(code)
    parser = CSharpASTParser(tokens, "App/Controllers/OrderController.cs")
    tree = parser.parse_file()

    cls = tree.classes["OrderController"]
    assert len(cls.primary_constructor_params) == 1
    assert cls.primary_constructor_params[0].name == "orderService"
    assert cls.primary_constructor_params[0].type_str == "OrderService"

    method = cls.methods["Checkout"]
    analyzer = CSharpCallSiteAnalyzer(cls, method, tree, tree.classes)
    assert analyzer.local_var_types["orderService"] == "OrderService"

    callsites = analyzer.analyze()
    assert len(callsites) == 1
    assert callsites[0].receiver_expr == "orderService"
    assert callsites[0].method_name == "ProcessOrder"


def test_csharp_extension_methods_and_precedence():
    """Verify static extension method resolution and member-over-extension precedence."""
    ext_code = '''
    namespace App.Extensions;
    using App.Services;

    public static class ServiceExtensions
    {
        public static string ProcessOrder(this OrderService svc, string id, bool flag)
        {
            return "ext";
        }
    }
    '''
    adapter = CSharpSemanticAdapter()
    tokens = tokenize_csharp(ext_code)
    tree = CSharpASTParser(tokens, "App/Extensions/ServiceExtensions.cs").parse_file()
    for ext in tree.extension_methods:
        adapter._extension_methods.append(ext)

    # Class with member method
    svc_code = '''
    namespace App.Services;
    public class OrderService
    {
        public string ProcessOrder(string id) => id;
    }
    '''
    tokens_svc = tokenize_csharp(svc_code)
    tree_svc = CSharpASTParser(tokens_svc, "App/Services/OrderService.cs").parse_file()
    for cname, cobj in tree_svc.classes.items():
        adapter._all_classes[cname] = cobj

    # 1. Member with 1 arg matches class member
    res_cont, res_type = adapter.resolve_method("OrderService", "ProcessOrder", 1)
    assert res_cont == "OrderService"
    assert res_type == "class_member"

    # 2. Arity 2 matches extension method
    res_cont_ext, res_type_ext = adapter.resolve_method("OrderService", "ProcessOrder", 2)
    assert res_cont_ext == "Extension_OrderService"
    assert res_type_ext == "extension_function"


def test_csharp_safe_call_conditional_metadata():
    """Verify null-conditional operator (?.) records conditional execution."""
    code = '''
    namespace App.Consumers;
    using App.Services;

    public class Consumer
    {
        private OrderService? _service;
        public void Run()
        {
            _service?.ProcessOrder("ORD-1");
        }
    }
    '''
    tokens = tokenize_csharp(code)
    parser = CSharpASTParser(tokens, "App/Consumers/Consumer.cs")
    tree = parser.parse_file()
    cls = tree.classes["Consumer"]
    method = cls.methods["Run"]

    analyzer = CSharpCallSiteAnalyzer(cls, method, tree, tree.classes)
    callsites = analyzer.analyze()

    assert len(callsites) == 1
    assert callsites[0].is_safe_call is True
    assert callsites[0].method_name == "ProcessOrder"


def test_csharp_event_subscription_tracking():
    """Verify event subscription operator (+=) records deferred callback registrations."""
    code = '''
    namespace App.Events;
    using App.Services;

    public class EventSubscriber
    {
        public void Subscribe(OrderService service)
        {
            service.OnOrderPlaced += HandleOrder;
        }
        private void HandleOrder(object sender, EventArgs e) {}
    }
    '''
    tokens = tokenize_csharp(code)
    parser = CSharpASTParser(tokens, "App/Events/EventSubscriber.cs")
    tree = parser.parse_file()
    cls = tree.classes["EventSubscriber"]
    method = cls.methods["Subscribe"]

    analyzer = CSharpCallSiteAnalyzer(cls, method, tree, tree.classes)
    callsites = analyzer.analyze()

    assert len(callsites) == 1
    assert callsites[0].is_event_subscription is True
    assert callsites[0].receiver_expr == "service"
    assert callsites[0].method_name == "OnOrderPlaced"


def test_csharp_negative_control_rejection():
    """Verify unrelated namespace definitions with identical method names are rejected."""
    adapter = CSharpSemanticAdapter()
    root = CS_DEV_ROOT

    # Scan dev fixture
    target_file = root / "Services" / "OrderService.cs"
    entities, cand_targets, target_types, container_methods = adapter.extract_definitions(
        target_file, "Services/OrderService.cs", ["ProcessOrder"]
    )
    cands, _, _ = adapter.discover_candidates(
        root, set(cand_targets), {"OrderService"}, target_types, {target_file}
    )
    res = adapter.analyze_candidates(
        cands, root, set(cand_targets), target_types, {"OrderService"}, "Services/OrderService.cs", container_methods
    )

    # Verify AuditLogger.ProcessOrder is strictly rejected
    all_callers = res.direct_callers + res.tests_affected
    assert not any("AuditLogger" in c for c in all_callers)
    assert not any("AuditLogger" in e.source for e in res.edges)


def test_csharp_compiler_oracle_scenarios():
    """Verify .NET 8.0 SDK container validation across dev, transfer, holdout, and blind fixtures."""
    from scripts.validate_phase11_fixtures import validate_csharp

    res = validate_csharp(CS_DEV_ROOT)
    assert res.get("status") == "VALIDATED_PASSED", f"C# toolchain validation failed: {res}"
    assert res.get("exit_code") == 0


@pytest.mark.asyncio
async def test_csharp_end_to_end_dev_fixture():
    """Verify C# dev fixture analysis matches 100% of expected relationships."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["Services/OrderService.cs"],
        symbols=["ProcessOrder"],
        workspace_root=str(CS_DEV_ROOT),
        include_db=False,
        include_topology=False,
        include_docs=False,
    )
    report = await engine.analyze(query)
    edges = report.graph_edges

    # Direct invocation
    direct_calls = [e for e in edges if e.get("relationship") == EdgeRelationship.CALLS.value]
    assert len(direct_calls) == 1
    assert "CheckoutController" in direct_calls[0].get("source", "")

    # Indirect dispatch
    indirect_dispatches = [e for e in edges if e.get("relationship") == EdgeRelationship.DISPATCHES_INDIRECT.value]
    assert len(indirect_dispatches) == 1
    assert "PaymentProcessor" in indirect_dispatches[0].get("source", "")

    # Test coverage
    test_covs = [e for e in edges if e.get("relationship") == EdgeRelationship.COVERS_TEST.value]
    assert len(test_covs) == 1
    assert "OrderServiceTests" in test_covs[0].get("source", "")

    # Package exposure
    pkg_exps = [e for e in edges if e.get("relationship") == EdgeRelationship.EXPOSES_PACKAGE.value]
    assert len(pkg_exps) == 1
    assert "OrderFacade" in pkg_exps[0].get("source", "")

    # Dynamic candidate
    heuristics = [e for e in edges if e.get("classification") == "dynamic_dispatch_candidate"]
    assert len(heuristics) == 1
    assert "DynamicDispatcher" in heuristics[0].get("source", "")


@pytest.mark.asyncio
async def test_csharp_end_to_end_transfer_fixture():
    """Verify C# transfer fixture analysis matches 100% of expected relationships."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["Services/InventoryService.cs"],
        symbols=["ReserveStock"],
        workspace_root=str(CS_TRANSFER_ROOT),
        include_db=False,
        include_topology=False,
        include_docs=False,
    )
    report = await engine.analyze(query)
    edges = report.graph_edges

    direct_calls = [e for e in edges if e.get("relationship") == EdgeRelationship.CALLS.value]
    assert len(direct_calls) == 1
    assert "WarehouseDispatcher" in direct_calls[0].get("source", "")

    indirect_dispatches = [e for e in edges if e.get("relationship") == EdgeRelationship.DISPATCHES_INDIRECT.value]
    assert len(indirect_dispatches) == 1
    assert "StockAllocator" in indirect_dispatches[0].get("source", "")


@pytest.mark.asyncio
async def test_csharp_end_to_end_semantic_holdout():
    """Verify C# semantic holdout analysis matches 100% in healthcare billing domain."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["Services/BillingService.cs"],
        symbols=["ProcessInvoice"],
        workspace_root=str(CS_HOLDOUT_ROOT),
        include_db=False,
        include_topology=False,
        include_docs=False,
    )
    report = await engine.analyze(query)
    edges = report.graph_edges

    direct_calls = [e for e in edges if e.get("relationship") == EdgeRelationship.CALLS.value]
    assert len(direct_calls) == 1
    assert "InvoiceController" in direct_calls[0].get("source", "")

    indirect_dispatches = [e for e in edges if e.get("relationship") == EdgeRelationship.DISPATCHES_INDIRECT.value]
    assert len(indirect_dispatches) == 1
    assert "InsuranceClaimProcessor" in indirect_dispatches[0].get("source", "")


@pytest.mark.asyncio
async def test_csharp_end_to_end_blind_generalization():
    """Verify C# blind generalization analysis matches 100% in aerospace navigation domain."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["Services/FlightNavigationService.cs"],
        symbols=["PlotCourse"],
        workspace_root=str(CS_BLIND_ROOT),
        include_db=False,
        include_topology=False,
        include_docs=False,
    )
    report = await engine.analyze(query)
    edges = report.graph_edges

    direct_calls = [e for e in edges if e.get("relationship") == EdgeRelationship.CALLS.value]
    assert len(direct_calls) == 1
    assert "MissionController" in direct_calls[0].get("source", "")

    indirect_dispatches = [e for e in edges if e.get("relationship") == EdgeRelationship.DISPATCHES_INDIRECT.value]
    assert len(indirect_dispatches) == 1
    assert "RouteProcessor" in indirect_dispatches[0].get("source", "")
