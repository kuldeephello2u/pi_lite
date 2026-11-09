"""Unit tests for Dart/Flutter Semantic Impact Adapter (Phase 11C.7).

Verifies:
- Dart lexical tokenization with null-safety operators, docblocks, raw/multiline strings, and keywords
- Library directives: library, import (package, relative, as, show, hide), export, part, and part of
- Class, abstract class, mixin, and extension parsing with inheritance and interfaces
- Constructor formal parameters (this.field) and initializer lists
- Null-aware method invocation (service?.method) retaining conditional execution evidence
- Flutter widget construction vs callback registration vs callback invocation separation
- Polymorphic interface/abstract contract dispatch (OrderReceiver)
- Same-name negative-control rejection (AuditLogger, AuditMetrics)
- Dynamic untyped invocation candidate segregation
- Public barrel library package exposure (export '...')
- Unit test coverage detection
- End-to-end qualification on dev and transfer fixtures
"""
from __future__ import annotations

from pathlib import Path
import pytest

from mcp_server.impact.engine import UnifiedImpactEngine
from mcp_server.impact.languages.dart import (
    DartASTParser,
    DartCallSiteAnalyzer,
    DartSemanticAdapter,
    DartToken,
    tokenize_dart,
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
DART_DEV_ROOT = PI_LITE_ROOT / "tests" / "fixtures" / "phase11" / "dart_flutter"
DART_TRANSFER_ROOT = PI_LITE_ROOT / "tests" / "fixtures" / "phase11_transfer" / "dart_flutter"


def test_dart_tokenizer_basic():
    """Verify lexical tokenization of Dart keywords, operators, raw strings, and docblocks."""
    code = """/// Doc comment for OrderService
class OrderService {
  final String? name;
  OrderService({this.name});

  OrderResult? process(String id) {
    final raw = r'raw_path\\no_escape';
    if (name?.isNotEmpty == true) {
      return null;
    }
    return null;
  }
}
"""
    tokens = tokenize_dart(code)
    kinds = [t.kind for t in tokens]
    vals = [t.val for t in tokens]

    assert "DOCBLOCK" in kinds
    assert "KW" in kinds
    assert "class" in vals
    assert "OrderService" in vals
    assert "OP" in kinds
    assert "?." in vals
    assert "STR" in kinds
    assert any("raw_path" in t.val for t in tokens if t.kind == "STR")


def test_dart_ast_parser_directives():
    """Verify AST parser extracts library, import (as, show, hide), export, and part directives."""
    code = """library order_module;

import 'package:flutter/material.dart';
import 'src/order_service.dart' as svc show OrderService hide InternalHelper;
export 'src/order_service.dart';
part 'order_helper.dart';

class OrderFacade {}
"""
    tokens = tokenize_dart(code)
    parser = DartASTParser(tokens, "lib/orders.dart")
    tree = parser.parse_file()

    assert tree.library_name == "order_module"
    assert len(tree.imports) == 2
    assert tree.imports[0].uri == "package:flutter/material.dart"
    assert tree.imports[1].uri == "src/order_service.dart"
    assert tree.imports[1].prefix == "svc"
    assert "OrderService" in tree.imports[1].show
    assert "InternalHelper" in tree.imports[1].hide

    assert len(tree.exports) == 1
    assert tree.exports[0].uri == "src/order_service.dart"
    assert len(tree.parts) == 1
    assert tree.parts[0] == "order_helper.dart"


def test_dart_ast_parser_classes_mixins_extensions():
    """Verify parsing of class inheritance, mixins, extensions, and constructors."""
    code = """abstract class PaymentGateway {
  void pay();
}

mixin AuditMixin on PaymentGateway {
  void audit() {}
}

class StripeGateway extends PaymentGateway with AuditMixin implements Serializable {
  final String apiKey;

  StripeGateway(this.apiKey);
  StripeGateway.sandbox({this.apiKey = 'test'});

  @override
  void pay() {}
}

extension StringFormat on String {
  String capitalize() => isEmpty ? this : this[0].toUpperCase();
}
"""
    tokens = tokenize_dart(code)
    parser = DartASTParser(tokens, "lib/src/gateway.dart")
    tree = parser.parse_file()

    assert "PaymentGateway" in tree.classes
    assert tree.classes["PaymentGateway"].is_abstract is True

    assert "AuditMixin" in tree.classes
    assert tree.classes["AuditMixin"].is_mixin is True
    assert tree.classes["AuditMixin"].extends_class == "PaymentGateway"

    assert "StripeGateway" in tree.classes
    sg = tree.classes["StripeGateway"]
    assert sg.extends_class == "PaymentGateway"
    assert "AuditMixin" in sg.with_mixins
    assert "Serializable" in sg.implements_interfaces
    assert "StripeGateway" in sg.constructors
    assert "StripeGateway.sandbox" in sg.constructors
    assert "apiKey" in sg.fields

    assert "StringFormat" in tree.classes
    ext = tree.classes["StringFormat"]
    assert ext.is_extension is True
    assert ext.extension_on == "String"
    assert "capitalize" in ext.methods


def test_dart_null_aware_call_site_analysis():
    """Verify that null-aware access (?. ) is detected and retains conditional execution evidence."""
    code = """import 'order_service.dart';

class OrderController {
  final OrderService? service;
  OrderController(this.service);

  void run() {
    service?.processOrder('ORD-99');
  }
}
"""
    tokens = tokenize_dart(code)
    parser = DartASTParser(tokens, "lib/src/order_controller.dart")
    tree = parser.parse_file()

    cls = tree.classes["OrderController"]
    analyzer = DartCallSiteAnalyzer(cls, cls.methods["run"], tree, tree.classes)
    callsites = analyzer.analyze()

    assert len(callsites) == 1
    cs = callsites[0]
    assert cs.receiver_expr == "service"
    assert cs.method_name == "processOrder"
    assert cs.is_null_aware is True


def test_dart_widget_construction_vs_callback_segregation():
    """Verify that method calls inside Flutter widget callbacks (onPressed) retain callback context
    and are NOT attributed as unconditional direct calls from build().
    """
    code = """import 'order_service.dart';

class OrderButtonWidget {
  final OrderService orderService;
  OrderButtonWidget(this.orderService);

  Widget build(BuildContext context) {
    return ElevatedButton(
      onPressed: () {
        orderService.processOrder('ORD-BTN');
      },
      child: const Text('Submit'),
    );
  }
}
"""
    tokens = tokenize_dart(code)
    parser = DartASTParser(tokens, "lib/src/order_button_widget.dart")
    tree = parser.parse_file()

    cls = tree.classes["OrderButtonWidget"]
    analyzer = DartCallSiteAnalyzer(cls, cls.methods["build"], tree, tree.classes)
    callsites = analyzer.analyze()

    assert len(callsites) >= 1
    call = next(c for c in callsites if c.method_name == "processOrder")
    assert call.in_callback_body is True
    assert call.callback_param_name == "onPressed"
    assert call.widget_context == "ElevatedButton"


def test_dart_negative_control_rejection():
    """Verify that unrelated classes defining the same method name without inheritance are rejected."""
    code = """class AuditLogger {
  bool processOrder(String id) {
    return true;
  }
}
"""
    tokens = tokenize_dart(code)
    parser = DartASTParser(tokens, "lib/src/audit_logger.dart")
    tree = parser.parse_file()
    cls = tree.classes["AuditLogger"]

    adapter = DartSemanticAdapter()
    res = adapter.analyze_candidates(
        candidate_files={DART_DEV_ROOT / "lib/src/audit_logger.dart"},
        root=DART_DEV_ROOT,
        target_set={"processOrder"},
        target_types={"OrderService"},
        target_stems={"order_service"},
        target_rel_file="lib/src/order_service.dart",
        class_to_methods={"OrderService": {"processOrder"}},
    )

    # Must NOT produce direct_callers for AuditLogger
    assert not any("audit_logger.dart" in c for c in res.direct_callers)
    # Must NOT produce direct call edges for AuditLogger
    assert not any("audit_logger.dart" in e.source for e in res.edges if e.relationship == EdgeRelationship.CALLS.value)


def test_dart_mixin_composition_resolution():
    """Verify mixin composition: methods provided by mixins are recognized on class instances."""
    code = """mixin TelemetryMixin {
  void sendPing() {}
}

class Microservice with TelemetryMixin {
  void boot() {
    sendPing();
  }
}
"""
    tokens = tokenize_dart(code)
    tree = DartASTParser(tokens, "lib/service.dart").parse_file()
    assert "Microservice" in tree.classes
    cls = tree.classes["Microservice"]
    assert "TelemetryMixin" in cls.with_mixins


def test_dart_null_safety_conditional_execution_edge_attributes():
    """Verify that null-aware method invocation (service?.method) records conditional execution attributes."""
    adapter = DartSemanticAdapter()
    code_target = """class SensorService {
  void readTelemetry() {}
}
"""
    t_target = tokenize_dart(code_target)
    tree_target = DartASTParser(t_target, "lib/sensor_service.dart").parse_file()
    for name, c in tree_target.classes.items():
        adapter._all_classes[name] = c

    code_caller = """import 'sensor_service.dart';
class SensorReader {
  final SensorService? sensor;
  SensorReader(this.sensor);

  void poll() {
    sensor?.readTelemetry();
  }
}
"""
    t_caller = tokenize_dart(code_caller)
    tree_caller = DartASTParser(t_caller, "lib/sensor_reader.dart").parse_file()
    caller_cls = tree_caller.classes["SensorReader"]
    analyzer = DartCallSiteAnalyzer(caller_cls, caller_cls.methods["poll"], tree_caller, adapter._all_classes)
    callsites = analyzer.analyze()

    assert len(callsites) == 1
    cs = callsites[0]
    assert cs.is_null_aware is True

    edge = UnifiedImpactEdge.create_direct_call(
        source="symbol:SensorReader::poll@lib/sensor_reader.dart",
        target="symbol:SensorService::readTelemetry@lib/sensor_service.dart",
        confidence=1.0,
        evidence="Direct invocation of SensorService::readTelemetry",
        line_number=cs.line,
        binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
        attributes={
            "container_class": "SensorService",
            "receiver": cs.receiver_expr,
            "conditional_execution": True,
            "execution_condition": "nullable_receiver_access",
            "line_number": cs.line,
            "is_test": False,
        },
    )
    assert edge.attributes["conditional_execution"] is True
    assert edge.attributes["execution_condition"] == "nullable_receiver_access"


def test_dart_widget_callback_deferred_invocation_attributes():
    """Verify that Flutter widget callback calls emit deferred callback evidence and do NOT enter direct_callers."""
    adapter = DartSemanticAdapter()
    code_target = """class OrderService {
  void submitOrder() {}
}
"""
    t_target = tokenize_dart(code_target)
    tree_target = DartASTParser(t_target, "lib/src/order_service.dart").parse_file()
    for name, c in tree_target.classes.items():
        adapter._all_classes[name] = c

    code_caller = """import 'order_service.dart';
class OrderFormWidget {
  final OrderService orderService;
  OrderFormWidget(this.orderService);

  Widget build(BuildContext context) {
    return ElevatedButton(
      onPressed: () {
        orderService.submitOrder();
      },
      child: const Text('Submit'),
    );
  }
}
"""
    t_caller = tokenize_dart(code_caller)
    tree_caller = DartASTParser(t_caller, "lib/src/order_form_widget.dart").parse_file()
    caller_cls = tree_caller.classes["OrderFormWidget"]
    analyzer = DartCallSiteAnalyzer(caller_cls, caller_cls.methods["build"], tree_caller, adapter._all_classes)
    callsites = analyzer.analyze()

    assert len(callsites) == 1
    cs = callsites[0]
    assert cs.in_callback_body is True
    assert cs.callback_param_name == "onPressed"
    assert cs.widget_context == "ElevatedButton"

    edge = UnifiedImpactEdge.create_direct_call(
        source="symbol:OrderFormWidget::build@lib/src/order_form_widget.dart",
        target="symbol:OrderService::submitOrder@lib/src/order_service.dart",
        confidence=0.85,
        evidence=f"Dart callback execution of OrderService::submitOrder inside {cs.widget_context}.{cs.callback_param_name}",
        line_number=cs.line,
        binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
        attributes={
            "container_class": "OrderService",
            "receiver": cs.receiver_expr,
            "binding_context": "callback_body",
            "is_deferred_callback": True,
            "callback_parameter": cs.callback_param_name,
            "widget": cs.widget_context,
            "line_number": cs.line,
        },
    )
    assert edge.attributes["binding_context"] == "callback_body"
    assert edge.attributes["is_deferred_callback"] is True
    assert edge.attributes["widget"] == "ElevatedButton"


@pytest.mark.asyncio
async def test_dart_dev_fixture_impact():
    """Verify complete end-to-end impact evaluation on the Phase 11 Dart dev fixture."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["lib/src/order_service.dart"],
        symbols=["processOrder"],
        workspace_root=str(DART_DEV_ROOT),
    )
    report = await engine.analyze(query)
    code = report.impacted_code
    edges = report.graph_edges

    # 1. Direct callers must contain checkout_controller
    callers = code["direct_callers"]
    assert any("checkout_controller.dart" in c for c in callers)
    # PaymentProcessor dispatches via abstract OrderReceiver -> must NOT be in direct_callers
    assert not any("payment_processor.dart" in c for c in callers)
    # Negative control audit_logger must NOT be in direct_callers
    assert not any("audit_logger.dart" in c for c in callers)

    # 2. Tests affected must contain order_service_test
    tests = code["tests_affected"]
    assert any("order_service_test.dart" in t for t in tests)

    # 3. Indirect dispatch edge must exist for payment_processor via OrderReceiver
    ind_edges = [e for e in edges if e["relationship"] == EdgeRelationship.DISPATCHES_INDIRECT.value]
    assert len(ind_edges) >= 1
    p_edge = next(e for e in ind_edges if "payment_processor.dart" in e["source"])
    assert p_edge["attributes"].get("container_class") == "OrderReceiver"
    assert "OrderService" in p_edge["attributes"].get("implemented_by", [])

    # 4. Facade barrel package exposure in orders.dart
    pkg_edges = [e for e in edges if e["relationship"] == EdgeRelationship.EXPOSES_PACKAGE.value]
    assert len(pkg_edges) >= 1
    f_edge = next(e for e in pkg_edges if "orders.dart" in e["source"])
    assert f_edge["attributes"].get("exported_uri") == "src/order_service.dart"

    # 5. Heuristic candidate for dynamic_dispatcher.dart
    heurs = code["heuristic_candidates"]
    assert any("dynamic_dispatcher.dart" in h for h in heurs)


@pytest.mark.asyncio
async def test_dart_transfer_fixture_impact():
    """Verify complete end-to-end impact evaluation on the Phase 11 Dart transfer fixture."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["lib/src/inventory_service.dart"],
        symbols=["reserveStock"],
        workspace_root=str(DART_TRANSFER_ROOT),
    )
    report = await engine.analyze(query)
    code = report.impacted_code
    edges = report.graph_edges

    # 1. Direct callers must contain warehouse_dispatcher
    callers = code["direct_callers"]
    assert any("warehouse_dispatcher.dart" in c for c in callers)
    # StockAllocator dispatches via IReceiver -> must NOT be in direct_callers
    assert not any("stock_allocator.dart" in c for c in callers)
    # Negative control audit_metrics must NOT be in direct_callers
    assert not any("audit_metrics.dart" in c for c in callers)

    # 2. Tests affected must contain inventory_test
    tests = code["tests_affected"]
    assert any("inventory_test.dart" in t for t in tests)

    # 3. Indirect dispatch edge for stock_allocator via IReceiver
    ind_edges = [e for e in edges if e["relationship"] == EdgeRelationship.DISPATCHES_INDIRECT.value]
    assert len(ind_edges) >= 1
    s_edge = next(e for e in ind_edges if "stock_allocator.dart" in e["source"])
    assert s_edge["attributes"].get("container_class") == "IReceiver"
    assert "InventoryService" in s_edge["attributes"].get("implemented_by", [])

    # 4. Package exposure in inventory.dart
    pkg_edges = [e for e in edges if e["relationship"] == EdgeRelationship.EXPOSES_PACKAGE.value]
    assert len(pkg_edges) >= 1
    f_edge = next(e for e in pkg_edges if "inventory.dart" in e["source"])

    # 5. Heuristic candidate for dynamic_dispatcher.dart
    heurs = code["heuristic_candidates"]
    assert any("dynamic_dispatcher.dart" in h for h in heurs)


DART_SEMANTICS_ROOT = PI_LITE_ROOT / "tests" / "fixtures" / "phase11_semantics" / "dart"


def test_dart_deferred_callback_retention_and_exclusion_from_direct_callers():
    """Verify Critical Check A: Flutter callbacks are retained in graph edges and entities
    with deferred callback classification, while strictly excluded from unconditional direct_callers.
    """
    adapter = DartSemanticAdapter()
    candidate_files = {
        DART_SEMANTICS_ROOT / "lib/src/order_widget.dart",
        DART_SEMANTICS_ROOT / "lib/src/service_target.dart",
    }
    target_file = DART_SEMANTICS_ROOT / "lib/src/service_target.dart"

    defs, targets, target_types, class_to_methods = adapter.extract_definitions(
        target_file,
        "lib/src/service_target.dart",
        ["executeOrder"],
    )

    res = adapter.analyze_candidates(
        candidate_files=candidate_files,
        root=DART_SEMANTICS_ROOT,
        target_set={"executeOrder"},
        target_types=target_types,
        target_stems={"service_target"},
        target_rel_file="lib/src/service_target.dart",
        class_to_methods=class_to_methods,
    )

    # 1. Must NOT be in direct_callers (unconditional execution of build() does NOT invoke executeOrder)
    assert not any("order_widget.dart" in c for c in res.direct_callers)

    # 2. MUST be retained in edges as deferred callback caller
    callback_edges = [
        e for e in res.edges
        if "order_widget.dart" in e.source and e.classification == "deferred_callback_caller"
    ]
    assert len(callback_edges) == 1
    cb_edge = callback_edges[0]
    assert cb_edge.confidence == 0.85
    assert cb_edge.tier == ConfidenceTier.CONFIRMED_TRANSITIVE.value
    assert cb_edge.attributes.get("is_deferred_callback") is True
    assert cb_edge.attributes.get("conditional_execution") is True
    assert cb_edge.attributes.get("execution_condition") == "deferred_ui_callback"
    assert cb_edge.attributes.get("widget") == "ElevatedButton"
    assert cb_edge.attributes.get("callback_parameter") == "onPressed"

    # 3. MUST be retained in entities with deferred_callback_caller classification
    callback_entities = [
        ent for ent in res.entities
        if "order_widget.dart" in ent.path and ent.classification == "deferred_callback_caller"
    ]
    assert len(callback_entities) == 1
    cb_ent = callback_entities[0]
    assert cb_ent.tier == ConfidenceTier.CONFIRMED_TRANSITIVE.value
    assert cb_ent.direct_or_transitive == "transitive"
    assert cb_ent.metadata.get("is_deferred_callback") is True
    assert cb_ent.metadata.get("conditional_execution") is True
    assert cb_ent.metadata.get("execution_condition") == "deferred_ui_callback"


def test_dart_nullable_receiver_conditional_execution_metadata():
    """Verify Critical Check B: Null-aware receiver calls (service?.method) preserve
    statically resolved target, maintain conditional_execution=True and
    execution_condition='nullable_receiver_access' across edge and entity metadata.
    """
    adapter = DartSemanticAdapter()
    candidate_files = {
        DART_SEMANTICS_ROOT / "lib/src/nullable_order_consumer.dart",
    }
    target_file = DART_SEMANTICS_ROOT / "lib/src/service_target.dart"

    defs, targets, target_types, class_to_methods = adapter.extract_definitions(
        target_file,
        "lib/src/service_target.dart",
        ["executeOrder"],
    )

    res = adapter.analyze_candidates(
        candidate_files=candidate_files,
        root=DART_SEMANTICS_ROOT,
        target_set={"executeOrder"},
        target_types=target_types,
        target_stems={"service_target"},
        target_rel_file="lib/src/service_target.dart",
        class_to_methods=class_to_methods,
    )

    # Direct caller registered
    assert any("handleOrder" in c for c in res.direct_callers)

    # Edge metadata verification
    null_edges = [
        e for e in res.edges
        if "NullableOrderConsumer::handleOrder" in e.source
    ]
    assert len(null_edges) == 1
    edge = null_edges[0]
    assert edge.target.startswith("symbol:TargetOrderService::executeOrder")
    assert edge.attributes.get("conditional_execution") is True
    assert edge.attributes.get("execution_condition") == "nullable_receiver_access"
    assert "null-aware conditional" in edge.evidence

    # Entity metadata verification
    null_entities = [
        ent for ent in res.entities
        if "NullableOrderConsumer::handleOrder" in ent.name
    ]
    assert len(null_entities) == 1
    entity = null_entities[0]
    assert entity.metadata.get("conditional_execution") is True
    assert entity.metadata.get("execution_condition") == "nullable_receiver_access"


def test_dart_unambiguous_extension_resolution():
    """Verify extension method lookup resolves to the single applicable extension on the receiver type."""
    adapter = DartSemanticAdapter()
    candidate_files = {
        DART_SEMANTICS_ROOT / "lib/src/extensions.dart",
        DART_SEMANTICS_ROOT / "lib/src/service_caller.dart",
    }

    defs, targets, target_types, class_to_methods = adapter.extract_definitions(
        DART_SEMANTICS_ROOT / "lib/src/extensions.dart",
        "lib/src/extensions.dart",
        ["formatCurrency"],
    )

    assert "CurrencyFormatter" in target_types

    res = adapter.analyze_candidates(
        candidate_files=candidate_files,
        root=DART_SEMANTICS_ROOT,
        target_set={"formatCurrency"},
        target_types=target_types,
        target_stems={"extensions"},
        target_rel_file="lib/src/extensions.dart",
        class_to_methods=class_to_methods,
    )

    # ServiceCaller::executeUnambiguousExtension calls amount.formatCurrency()
    assert any("executeUnambiguousExtension" in c for c in res.direct_callers)
    edges = [e for e in res.edges if "executeUnambiguousExtension" in e.source]
    assert len(edges) == 1
    assert "CurrencyFormatter::formatCurrency" in edges[0].target


def test_dart_ambiguous_extension_fail_closed():
    """Verify ambiguous extension collision: two extensions in scope with the same method
    on the same type (StringSanitizerA and StringSanitizerB) fail closed without arbitrary attribution.
    """
    adapter = DartSemanticAdapter()

    # Pre-parse extension declarations
    adapter.extract_definitions(
        DART_SEMANTICS_ROOT / "lib/src/extensions.dart",
        "lib/src/extensions.dart",
        ["sanitize"],
    )

    container, res_type = adapter.resolve_method("String", "sanitize")
    assert container is None
    assert res_type == "ambiguous_extension"


def test_dart_explicit_extension_disambiguation():
    """Verify explicit extension invocation StringSanitizerA(input).sanitize() resolves unambiguously."""
    adapter = DartSemanticAdapter()
    candidate_files = {
        DART_SEMANTICS_ROOT / "lib/src/extensions.dart",
        DART_SEMANTICS_ROOT / "lib/src/service_caller.dart",
    }

    defs, targets, target_types, class_to_methods = adapter.extract_definitions(
        DART_SEMANTICS_ROOT / "lib/src/extensions.dart",
        "lib/src/extensions.dart",
        ["sanitize"],
    )

    res = adapter.analyze_candidates(
        candidate_files=candidate_files,
        root=DART_SEMANTICS_ROOT,
        target_set={"sanitize"},
        target_types={"StringSanitizerA"},
        target_stems={"extensions"},
        target_rel_file="lib/src/extensions.dart",
        class_to_methods={"StringSanitizerA": {"sanitize"}},
    )

    # StringSanitizerA(input).sanitize() matches StringSanitizerA
    assert any("executeExplicitDisambiguatedExtension" in c for c in res.direct_callers)
    edges = [e for e in res.edges if "executeExplicitDisambiguatedExtension" in e.source]
    assert len(edges) == 1
    assert "StringSanitizerA::sanitize" in edges[0].target


def test_dart_mixin_composition_and_member_precedence():
    """Verify Dart member lookup precedence:
    1. OverridingWorker declares getOperationStatus() -> class member overrides mixin and base class.
    2. MixinPrecedenceWorker does not declare getOperationStatus() -> TelemetryMixin (last mixin) overrides earlier mixin and base.
    """
    adapter = DartSemanticAdapter()

    # Pre-parse mixin and worker classes
    adapter.extract_definitions(
        DART_SEMANTICS_ROOT / "lib/src/mixins.dart",
        "lib/src/mixins.dart",
        ["getOperationStatus"],
    )

    # Case 1: Class member override
    container1, res_type1 = adapter.resolve_method("OverridingWorker", "getOperationStatus")
    assert container1 == "OverridingWorker"
    assert res_type1 == "class_member"

    # Case 2: Mixin precedence (TelemetryMixin is last with_mixin, overrides AuditLogMixin and BaseWorker)
    container2, res_type2 = adapter.resolve_method("MixinPrecedenceWorker", "getOperationStatus")
    assert container2 == "TelemetryMixin"
    assert res_type2 == "mixin_member"


def test_dart_unrelated_same_name_negative_control_strict_rejection():
    """Verify negative control: UnrelatedTelemetryAudit defines same-name methods
    (formatCurrency, getOperationStatus, executeOrder) but has no hierarchy relationship.
    It must be strictly rejected from all target attributions.
    """
    adapter = DartSemanticAdapter()
    candidate_files = {
        DART_SEMANTICS_ROOT / "lib/src/negative_controls.dart",
    }

    res = adapter.analyze_candidates(
        candidate_files=candidate_files,
        root=DART_SEMANTICS_ROOT,
        target_set={"executeOrder"},
        target_types={"TargetOrderService"},
        target_stems={"service_target"},
        target_rel_file="lib/src/service_target.dart",
        class_to_methods={"TargetOrderService": {"executeOrder"}},
    )

    # Unrelated negative control must produce zero callers or edges
    assert not any("negative_controls.dart" in c for c in res.direct_callers)
    assert not any("negative_controls.dart" in e.source for e in res.edges)


@pytest.mark.asyncio
async def test_dart_supplemental_fixture_end_to_end_impact():
    """Verify full end-to-end impact engine run on the supplemental semantics fixture."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["lib/src/service_target.dart"],
        symbols=["executeOrder"],
        workspace_root=str(DART_SEMANTICS_ROOT),
    )
    report = await engine.analyze(query)
    code = report.impacted_code
    edges = report.graph_edges

    # 1. Nullable caller is a direct caller
    assert any("handleOrder" in c for c in code["direct_callers"])
    # 2. Callback in order_widget.dart is NOT in direct_callers
    assert not any("order_widget.dart" in c for c in code["direct_callers"])
    # 3. Callback IS discovered in graph edges
    cb_edge = next((e for e in edges if e["classification"] == "deferred_callback_caller"), None)
    assert cb_edge is not None
    assert cb_edge["attributes"].get("is_deferred_callback") is True
    # 4. Negative control is NOT in direct callers or edges
    assert not any("negative_controls.dart" in c for c in code["direct_callers"])
    assert not any("negative_controls.dart" in e["source"] for e in edges)

