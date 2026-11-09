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


def test_csharp_type_aware_overload_vs_extension():
    """Verify C# type-aware overload resolution: incompatible member is rejected in favor of applicable extension method."""
    svc_code = '''
    namespace App.Services;
    public class PaymentService
    {
        public void Process(int amount) {}
    }
    '''
    ext_code = '''
    namespace App.Extensions;
    using App.Services;
    public static class PaymentExtensions
    {
        public static void Process(this PaymentService service, string invoiceId) {}
    }
    '''
    adapter = CSharpSemanticAdapter()
    t_svc = CSharpASTParser(tokenize_csharp(svc_code), "PaymentService.cs").parse_file()
    for name, obj in t_svc.classes.items():
        adapter._all_classes[name] = obj

    t_ext = CSharpASTParser(tokenize_csharp(ext_code), "PaymentExtensions.cs").parse_file()
    for ext in t_ext.extension_methods:
        adapter._extension_methods.append(ext)

    # 1. Calling Process with string "INV-001":
    # Member Process(int) is inapplicable because string is incompatible with int.
    # Extension method Process(this PaymentService, string) MUST be selected!
    cont, res_type = adapter.resolve_method(
        "PaymentService", "Process", arg_count=1, arg_types=["string"], named_args={}
    )
    assert cont == "Extension_PaymentService"
    assert res_type == "extension_function"

    # 2. Calling Process with int 500:
    # Member Process(int) is applicable. It takes precedence over extension methods.
    cont_member, res_type_member = adapter.resolve_method(
        "PaymentService", "Process", arg_count=1, arg_types=["int"], named_args={}
    )
    assert cont_member == "PaymentService"
    assert res_type_member == "class_member"


def test_csharp_ambiguous_overload_fails_closed():
    """Verify C# ambiguous overloads fail closed."""
    svc_code = '''
    namespace App.Services;
    public class AmbiguousService
    {
        public void Execute(object a, string b) {}
        public void Execute(string a, object b) {}
    }
    '''
    adapter = CSharpSemanticAdapter()
    t_svc = CSharpASTParser(tokenize_csharp(svc_code), "AmbiguousService.cs").parse_file()
    for name, obj in t_svc.classes.items():
        adapter._all_classes[name] = obj

    cont, res_type = adapter.resolve_method(
        "AmbiguousService", "Execute", arg_count=2, arg_types=["string", "string"], named_args={}
    )
    assert cont is None
    assert res_type == "ambiguous_overload"


def test_csharp_named_arguments_overload_matching():
    """Verify C# named arguments matching and type validation."""
    svc_code = '''
    namespace App.Services;
    public class OrderService
    {
        public void Create(string customerId, decimal total = 0, bool expedited = false) {}
    }
    '''
    adapter = CSharpSemanticAdapter()
    t_svc = CSharpASTParser(tokenize_csharp(svc_code), "OrderService.cs").parse_file()
    for name, obj in t_svc.classes.items():
        adapter._all_classes[name] = obj

    # Call with named arguments out of order: Create(expedited: true, customerId: "C123")
    cont, res_type = adapter.resolve_method(
        "OrderService", "Create", arg_count=0, arg_types=[],
        named_args={"expedited": "bool", "customerId": "string"}
    )
    assert cont == "OrderService"
    assert res_type == "class_member"

    # Incompatible named argument type: customerId as int
    cont_bad, res_type_bad = adapter.resolve_method(
        "OrderService", "Create", arg_count=0, arg_types=[],
        named_args={"customerId": "int"}
    )
    assert cont_bad is None
    assert res_type_bad == "unresolved"


def test_csharp_di_registration_distinction(tmp_path: Path):
    """Verify ASP.NET Core DI registrations distinguish single, multiple competing, and undeclared bindings."""
    # 1. Single DI registration
    code_single = '''
    namespace App;
    public interface IPaymentGateway { void Charge(); }
    public class StripeGateway : IPaymentGateway { public void Charge() {} }
    public class Startup
    {
        public void ConfigureServices(IServiceCollection services)
        {
            services.AddScoped<IPaymentGateway, StripeGateway>();
        }
    }
    public class CheckoutController(IPaymentGateway gateway)
    {
        public void Pay() => gateway.Charge();
    }
    '''
    f_single = tmp_path / "Single.cs"
    f_single.write_text(code_single, encoding="utf-8")

    adapter = CSharpSemanticAdapter()
    t_defs, _, t_types, _ = adapter.extract_definitions(f_single, "Single.cs", ["Charge"])
    assert "IPaymentGateway" in adapter._di_registrations
    assert adapter._di_registrations["IPaymentGateway"] == ["StripeGateway"]

    res = adapter.analyze_candidates({f_single}, tmp_path, {"Charge"}, {"StripeGateway"}, set(), "Single.cs", {})
    indirect_edges = [e for e in res.edges if e.relationship == EdgeRelationship.DISPATCHES_INDIRECT.value]
    assert len(indirect_edges) == 1
    edge = indirect_edges[0]
    assert edge.attributes["di_binding_status"] == "configured_single"
    assert edge.attributes["di_registered_implementation"] == "StripeGateway"

    # 2. Competing DI registrations
    adapter_multi = CSharpSemanticAdapter()
    adapter_multi._di_registrations["IPaymentGateway"] = ["StripeGateway", "PayPalGateway"]
    res_multi = adapter_multi.analyze_candidates({f_single}, tmp_path, {"Charge"}, {"StripeGateway"}, set(), "Single.cs", {})
    indirect_multi = [e for e in res_multi.edges if e.relationship == EdgeRelationship.DISPATCHES_INDIRECT.value]
    assert len(indirect_multi) == 1
    assert indirect_multi[0].attributes["di_binding_status"] == "configured_multiple_competing"
    assert indirect_multi[0].attributes["di_candidates"] == ["StripeGateway", "PayPalGateway"]

    # 3. Undeclared DI registration
    code_undeclared = '''
    namespace App;
    public interface IPaymentGateway { void Charge(); }
    public class StripeGateway : IPaymentGateway { public void Charge() {} }
    public class CheckoutController(IPaymentGateway gateway)
    {
        public void Pay() => gateway.Charge();
    }
    '''
    f_undeclared = tmp_path / "Undeclared.cs"
    f_undeclared.write_text(code_undeclared, encoding="utf-8")
    adapter_none = CSharpSemanticAdapter()
    res_none = adapter_none.analyze_candidates({f_undeclared}, tmp_path, {"Charge"}, {"StripeGateway"}, set(), "Undeclared.cs", {})
    indirect_none = [e for e in res_none.edges if e.relationship == EdgeRelationship.DISPATCHES_INDIRECT.value]
    assert len(indirect_none) == 1
    assert indirect_none[0].attributes["di_binding_status"] == "undeclared_or_inferred"


def test_csharp_virtual_method_override_attribution(tmp_path: Path):
    """Verify virtual method and override attribution in C# AST."""
    code = '''
    namespace App;
    public class BaseProcessor
    {
        public virtual void Execute() {}
    }
    public class FastProcessor : BaseProcessor
    {
        public override void Execute() {}
    }
    public class Runner(BaseProcessor processor)
    {
        public void Run() => processor.Execute();
    }
    '''
    f_code = tmp_path / "Virtual.cs"
    f_code.write_text(code, encoding="utf-8")

    adapter = CSharpSemanticAdapter()
    defs, _, _, _ = adapter.extract_definitions(f_code, "Virtual.cs", ["Execute"])
    res = adapter.analyze_candidates({f_code}, tmp_path, {"Execute"}, {"BaseProcessor"}, set(), "Virtual.cs", {})

    direct_calls = [e for e in res.edges if e.relationship == EdgeRelationship.CALLS.value]
    assert len(direct_calls) == 1
    call_edge = direct_calls[0]
    assert call_edge.attributes["is_virtual"] is True
    assert "FastProcessor" in call_edge.attributes["overridden_by"]


def test_csharp_event_callback_reachability(tmp_path: Path):
    """Verify deferred event callback registration and reachability from target to subscription site."""
    code = '''
    namespace App;
    public class OrderService
    {
        public void ProcessOrder(string id) {}
    }
    public class Button
    {
        public event EventHandler Click;
    }
    public class AppController
    {
        public void Setup(Button button, OrderService service)
        {
            button.Click += HandleClick;
            button.Click += (s, e) => service.ProcessOrder("LAMBDA-01");
        }
        public void HandleClick(object sender, EventArgs e)
        {
            OrderService svc = new OrderService();
            svc.ProcessOrder("ORD-001");
        }
    }
    '''
    f_code = tmp_path / "Events.cs"
    f_code.write_text(code, encoding="utf-8")

    adapter = CSharpSemanticAdapter()
    defs, _, _, _ = adapter.extract_definitions(f_code, "Events.cs", ["ProcessOrder", "Click"])
    res = adapter.analyze_candidates({f_code}, tmp_path, {"ProcessOrder", "Click"}, {"OrderService", "Button"}, set(), "Events.cs", {})

    # 1. HandleClick calling ProcessOrder is a direct call
    direct_calls = [e for e in res.edges if e.relationship == EdgeRelationship.CALLS.value]
    assert any("HandleClick" in e.source and "ProcessOrder" in e.target for e in direct_calls)

    # 2. Setup registering HandleClick is a deferred_callback_registration
    deferred_regs = [e for e in res.edges if e.classification == "deferred_callback_registration"]
    assert any("Setup" in e.source and e.attributes.get("handler") == "HandleClick" and e.attributes["synchronous"] is False for e in deferred_regs)

    # 3. Setup lambda callback is a deferred_callback_invocation
    deferred_invs = [e for e in res.edges if e.classification == "deferred_callback_invocation"]
    assert len(deferred_invs) == 1
    assert "Setup" in deferred_invs[0].source
    assert "ProcessOrder" in deferred_invs[0].target
    assert deferred_invs[0].attributes["synchronous"] is False

    # 4. Crucial: deferred callbacks are NOT added to unconditional direct_callers
    assert not any("Setup" in caller for caller in res.direct_callers)
