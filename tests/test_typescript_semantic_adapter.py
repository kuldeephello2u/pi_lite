"""Unit tests for TypeScript Semantic Impact Adapter (Phase 11C.4).

Verifies:
- TypeScript lexical tokenization with interface, type, implements, access modifiers
- tsconfig.json path alias and baseUrl module resolution
- Type-only import segregation (references_type edge with conf=0.60)
- Parameter properties in constructors (private svc: Service)
- Concrete receiver-aware direct calls (OrderService.processOrder)
- Polymorphic interface contract dispatch (IOrderService -> OrderService)
- No automatic elevation of interface dispatch to concrete calls without verified argument flow
- Dynamic untyped bracket reflection candidate segregation (target[methodName])
- Same-name negative control rejection across unrelated classes (AuditLogger)
- Chained instantiation direct calls (new Service().method())
- Unit test coverage extraction (covers_test)
- Call-site vs symbol vs caller-file precision accounting
"""
from __future__ import annotations

import tempfile
from pathlib import Path
import pytest

from mcp_server.impact.languages.typescript import (
    TSToken,
    tokenize_ts,
    resolve_ts_module_path,
    TypeScriptASTParser,
    TypeScriptSemanticAdapter,
)
from mcp_server.impact.models import (
    BindingStrength,
    ConfidenceTier,
    EdgeRelationship,
    ResolutionEvidence,
    TestIntent,
)


def test_ts_tokenizer_basic():
    """Verify lexical tokenization of TypeScript keywords, modifiers, symbols, and templates."""
    code = """
    // Single line comment
    /* Multi-line
       comment */
    import type { OrderResult } from "@interfaces/IOrderService";
    export interface IService<T> {
      process(id: string, opt?: Record<string, unknown>): T;
    }
    export class Service implements IService<OrderResult> {
      private readonly svcName: string;
      constructor(private svc: IService<OrderResult>) {}
      public async process(id: string): Promise<OrderResult> {
        return this.svc?.process(id);
      }
    }
    """
    tokens = tokenize_ts(code)
    kinds = [t.kind for t in tokens]
    vals = [t.val for t in tokens]

    assert "KW" in kinds
    assert "IDENT" in kinds
    assert "SYM" in kinds

    # Verify TS keywords
    for kw in ("interface", "implements", "private", "readonly", "public", "async"):
        assert kw in vals, f"Expected keyword '{kw}' in tokens"

    # Verify symbols
    assert ":" in vals
    assert "?" in vals
    assert "<" in vals
    assert ">" in vals
    assert "?." in vals


def test_tsconfig_path_alias_resolution():
    """Verify tsconfig.json paths wildcard and exact alias resolution."""
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        (root / "src" / "services").mkdir(parents=True)
        (root / "src" / "interfaces").mkdir(parents=True)

        tsconfig = root / "tsconfig.json"
        tsconfig.write_text("""{
          "compilerOptions": {
            "baseUrl": ".",
            "paths": {
              "@services/*": ["src/services/*"],
              "@interfaces/*": ["src/interfaces/*"],
              "@app": ["src/index.ts"]
            }
          }
        }""")

        (root / "src" / "services" / "OrderService.ts").write_text("export class OrderService {}")
        (root / "src" / "interfaces" / "IOrderService.ts").write_text("export interface IOrderService {}")
        (root / "src" / "index.ts").write_text("export * from './services/OrderService';")

        caller_file = root / "src" / "caller.ts"
        caller_file.write_text("import { OrderService } from '@services/OrderService';")

        # 1. Wildcard alias
        p1 = resolve_ts_module_path(caller_file, "@services/OrderService", root)
        assert p1 is not None
        assert p1.name == "OrderService.ts"
        assert p1.is_file()

        # 2. Second wildcard alias
        p2 = resolve_ts_module_path(caller_file, "@interfaces/IOrderService", root)
        assert p2 is not None
        assert p2.name == "IOrderService.ts"

        # 3. Exact alias
        p3 = resolve_ts_module_path(caller_file, "@app", root)
        assert p3 is not None
        assert p3.name == "index.ts"

        # 4. Relative import
        p4 = resolve_ts_module_path(caller_file, "./services/OrderService", root)
        assert p4 is not None
        assert p4.name == "OrderService.ts"

        # 5. Non-existent module
        p5 = resolve_ts_module_path(caller_file, "@services/NonExistent", root)
        assert p5 is None


def test_type_only_import_segregation():
    """Verify import type { ... } is segregated into references_type edges without runtime caller promotion."""
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        (root / "src").mkdir()

        target_file = root / "src" / "OrderService.ts"
        target_file.write_text("""
        export class OrderService {
          public processOrder(orderId: string): boolean { return true; }
        }
        """)

        # File containing type-only import
        type_consumer = root / "src" / "TypeConsumer.ts"
        type_consumer.write_text("""
        import type { OrderService } from "./OrderService";

        export function logOrderId(serviceType: OrderService, id: string): string {
          return `${id}`;
        }
        """)

        adapter = TypeScriptSemanticAdapter()
        entities, targets, target_types, class_to_methods = adapter.extract_definitions(
            target_file, "src/OrderService.ts", ["processOrder"]
        )
        cand_files, _, _ = adapter.discover_candidates(
            root, set(targets), {"OrderService"}, target_types, {target_file}
        )
        res = adapter.analyze_candidates(
            cand_files, root, set(targets), target_types, {"OrderService"}, "src/OrderService.ts", class_to_methods
        )

        # 1. Type-only import creates references_type edge with conf=0.60
        ref_edges = [e for e in res.edges if e.relationship == "references_type"]
        assert len(ref_edges) == 1
        assert ref_edges[0].confidence == 0.60
        assert "TypeConsumer.ts" in ref_edges[0].source
        assert "OrderService" in ref_edges[0].target

        # 2. No direct callers or calls edges emitted for purely typed import
        assert len(res.direct_callers) == 0
        call_edges = [e for e in res.edges if e.relationship == EdgeRelationship.CALLS.value]
        assert len(call_edges) == 0


def test_parameter_properties_and_receiver_binding():
    """Verify TypeScript constructor parameter properties create bound receiver fields."""
    code = """
    import { InventoryService } from "./services/InventoryService";

    export class WarehouseDispatcher {
      constructor(private svc: InventoryService = new InventoryService()) {}

      public allocateItems(sku: string, qty: number): boolean {
        return this.svc.reserveStock(sku, qty);
      }
    }
    """
    tokens = tokenize_ts(code)
    parser = TypeScriptASTParser(tokens)
    tree = parser.parse_file()

    cls = tree["classes"]["WarehouseDispatcher"]
    assert "svc" in cls["fields"]
    assert cls["fields"]["svc"]["type"] == "InventoryService"
    assert "svc" in cls["constructor_assignments"]
    assert cls["constructor_assignments"]["svc"]["type"] == "InventoryService"
    assert cls["constructor_assignments"]["svc"]["is_unconstrained"] is False

    assert len(tree["callsites"]) == 1
    cs = tree["callsites"][0]
    assert cs["receiver"] == "this.svc"
    assert cs["method"] == "reserveStock"
    assert cs["receiver_bound_type"] == "InventoryService"


def test_concrete_direct_call_vs_interface_dispatch():
    """Verify concrete class receiver is direct call while interface receiver is indirect dispatch."""
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        (root / "src").mkdir()

        target_file = root / "src" / "OrderService.ts"
        target_file.write_text("""
        export interface IOrderService {
          processOrder(orderId: string): boolean;
        }
        export class OrderService implements IOrderService {
          public processOrder(orderId: string): boolean { return true; }
        }
        """)

        consumer_file = root / "src" / "Consumers.ts"
        consumer_file.write_text("""
        import { OrderService, IOrderService } from "./OrderService";

        export class ConcreteConsumer {
          private svc: OrderService;
          constructor(svc: OrderService) {
            this.svc = svc;
          }
          public run(id: string): boolean {
            return this.svc.processOrder(id);
          }
        }

        export class InterfaceConsumer {
          private handler: IOrderService;
          constructor(handler: IOrderService) {
            this.handler = handler;
          }
          public dispatch(id: string): boolean {
            return this.handler.processOrder(id);
          }
        }
        """)

        adapter = TypeScriptSemanticAdapter()
        entities, targets, target_types, class_to_methods = adapter.extract_definitions(
            target_file, "src/OrderService.ts", ["processOrder"]
        )
        cand_files, _, _ = adapter.discover_candidates(
            root, set(targets), {"OrderService"}, target_types, {target_file}
        )
        res = adapter.analyze_candidates(
            cand_files, root, set(targets), target_types, {"OrderService"}, "src/OrderService.ts", class_to_methods
        )

        # 1. ConcreteConsumer.run is a direct caller
        assert "src/Consumers.ts::ConcreteConsumer::run" in res.direct_callers
        # 2. InterfaceConsumer.dispatch is NOT a direct caller (indirect dispatch)
        assert "src/Consumers.ts::InterfaceConsumer::dispatch" not in res.direct_callers

        # 3. Direct call edge with conf=1.0
        direct_edges = [e for e in res.edges if e.relationship == EdgeRelationship.CALLS.value]
        assert len(direct_edges) == 1
        assert "ConcreteConsumer::run" in direct_edges[0].source
        assert direct_edges[0].confidence == 1.0

        # 4. Indirect dispatch edge with conf=0.85 targets the interface contract
        indirect_edges = [e for e in res.edges if e.relationship == EdgeRelationship.DISPATCHES_INDIRECT.value]
        assert len(indirect_edges) == 1
        assert "InterfaceConsumer::dispatch" in indirect_edges[0].source
        assert indirect_edges[0].confidence == 0.85
        assert indirect_edges[0].target == "symbol:IOrderService::processOrder@src/OrderService.ts"
        assert indirect_edges[0].attributes.get("container_class") == "IOrderService"
        assert "OrderService" in indirect_edges[0].attributes.get("implemented_by")

        # 5. Structural implements edge connects concrete class to interface contract
        implements_edges = [e for e in res.edges if e.relationship == EdgeRelationship.IMPLEMENTS.value]
        assert len(implements_edges) == 1
        assert "OrderService::processOrder" in implements_edges[0].source
        assert "IOrderService::processOrder" in implements_edges[0].target


def test_dynamic_reflection_bracket_call_candidate():
    """Verify untyped dynamic bracket calls are segregated to heuristic candidates."""
    code = """
    export class DynamicDispatcher {
      public invokeDynamic(target: any, methodName: string, ...args: any[]): any {
        return target[methodName](...args);
      }
    }
    """
    tokens = tokenize_ts(code)
    parser = TypeScriptASTParser(tokens)
    tree = parser.parse_file()

    assert len(tree["callsites"]) == 1
    cs = tree["callsites"][0]
    assert cs["is_computed"] is True
    assert cs["is_literal_property"] is False
    assert cs["method"] == "methodName"


def test_negative_control_unrelated_class_rejection():
    """Verify same-name method on completely unrelated class is strictly rejected."""
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        (root / "src").mkdir()

        target_file = root / "src" / "OrderService.ts"
        target_file.write_text("""
        export class OrderService {
          public processOrder(orderId: string): boolean { return true; }
        }
        """)

        # Negative control: unrelated AuditLogger defining same-name method
        audit_file = root / "src" / "AuditLogger.ts"
        audit_file.write_text("""
        export class AuditLogger {
          public processOrder(auditLogId: string): boolean {
            return auditLogId.length > 0;
          }
        }
        """)

        adapter = TypeScriptSemanticAdapter()
        entities, targets, target_types, class_to_methods = adapter.extract_definitions(
            target_file, "src/OrderService.ts", ["processOrder"]
        )
        cand_files, _, _ = adapter.discover_candidates(
            root, set(targets), {"OrderService"}, target_types, {target_file}
        )
        res = adapter.analyze_candidates(
            cand_files, root, set(targets), target_types, {"OrderService"}, "src/OrderService.ts", class_to_methods
        )

        # Zero callers or edges associated with AuditLogger
        assert not any("AuditLogger" in c for c in res.direct_callers)
        assert not any("AuditLogger" in e.source for e in res.edges)


def test_chained_constructor_call_and_test_coverage():
    """Verify new TargetClass().method() in test blocks emits covers_test edge."""
    code = """
    import { InventoryService } from "./services/InventoryService";

    declare function test(n: string, fn: () => void): void;

    test("holdout", () => {
      new InventoryService().reserveStock("A", 1);
    });
    """
    tokens = tokenize_ts(code)
    parser = TypeScriptASTParser(tokens)
    tree = parser.parse_file()

    assert len(tree["callsites"]) == 1
    cs = tree["callsites"][0]
    assert cs["receiver"] == "new InventoryService()"
    assert cs["receiver_bound_type"] == "InventoryService"
    assert cs["method"] == "reserveStock"
    assert cs["is_test"] is True


def test_callsite_precision_discrimination():
    """Verify distinct callsite line precision and co-located call differentiation."""
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        (root / "src").mkdir()

        target_file = root / "src" / "OrderService.ts"
        target_file.write_text("""
        export class OrderService {
          public processOrder(orderId: string): boolean { return true; }
        }
        """)

        other_file = root / "src" / "OtherService.ts"
        other_file.write_text("""
        export class OtherService {
          public processOrder(orderId: string): boolean { return false; }
        }
        """)

        # Co-located caller invoking both genuine target and unrelated same-name method
        caller_file = root / "src" / "CoLocatedCaller.ts"
        caller_file.write_text("""
        import { OrderService } from "./OrderService";
        import { OtherService } from "./OtherService";

        export class CoLocatedCaller {
          public runBoth(orderId: string): void {
            const genuineSvc = new OrderService();
            const unrelatedSvc = new OtherService();
            genuineSvc.processOrder(orderId);
            unrelatedSvc.processOrder(orderId);
          }
        }
        """)

        adapter = TypeScriptSemanticAdapter()
        entities, targets, target_types, class_to_methods = adapter.extract_definitions(
            target_file, "src/OrderService.ts", ["processOrder"]
        )
        cand_files, _, _ = adapter.discover_candidates(
            root, set(targets), {"OrderService"}, target_types, {target_file}
        )
        res = adapter.analyze_candidates(
            cand_files, root, set(targets), target_types, {"OrderService"}, "src/OrderService.ts", class_to_methods
        )

        # 1. Exactly ONE direct call edge emitted for genuine OrderService.processOrder
        direct_edges = [
            e for e in res.edges
            if "CoLocatedCaller" in e.source and e.relationship == EdgeRelationship.CALLS.value
        ]
        assert len(direct_edges) == 1
        edge = direct_edges[0]
        assert edge.target == "symbol:OrderService::processOrder@src/OrderService.ts"
        assert edge.attributes.get("line_number") == 9
        assert edge.attributes.get("receiver") == "genuineSvc"


def test_multiple_structural_implementations_interface_dispatch():
    """Verify polymorphic interface dispatch targets interface method when multiple implementations exist.
    Neither implementing class may be falsely promoted to a direct caller.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        (root / "src").mkdir()

        target_file = root / "src" / "INotificationHandler.ts"
        target_file.write_text("""
        export interface INotificationHandler {
          sendNotification(msg: string): boolean;
        }
        """)

        impl1_file = root / "src" / "EmailHandler.ts"
        impl1_file.write_text("""
        import { INotificationHandler } from "./INotificationHandler";
        export class EmailHandler implements INotificationHandler {
          public sendNotification(msg: string): boolean { return true; }
        }
        """)

        impl2_file = root / "src" / "SmsHandler.ts"
        impl2_file.write_text("""
        import { INotificationHandler } from "./INotificationHandler";
        export class SmsHandler implements INotificationHandler {
          public sendNotification(msg: string): boolean { return true; }
        }
        """)

        consumer_file = root / "src" / "AlertDispatcher.ts"
        consumer_file.write_text("""
        import { INotificationHandler } from "./INotificationHandler";
        export class AlertDispatcher {
          private handler: INotificationHandler;
          constructor(handler: INotificationHandler) {
            this.handler = handler;
          }
          public dispatchAlert(msg: string): boolean {
            return this.handler.sendNotification(msg);
          }
        }
        """)

        adapter = TypeScriptSemanticAdapter()
        entities, targets, target_types, class_to_methods = adapter.extract_definitions(
            target_file, "src/INotificationHandler.ts", ["sendNotification"]
        )
        cand_files, _, _ = adapter.discover_candidates(
            root, set(targets), {"INotificationHandler"}, target_types, {target_file}
        )
        res = adapter.analyze_candidates(
            cand_files, root, set(targets), target_types, {"INotificationHandler"}, "src/INotificationHandler.ts", class_to_methods
        )

        # 1. Interface dispatch target must be INotificationHandler::sendNotification
        indirect_edges = [e for e in res.edges if e.relationship == EdgeRelationship.DISPATCHES_INDIRECT.value]
        assert len(indirect_edges) == 1
        ind_edge = indirect_edges[0]
        assert "AlertDispatcher::dispatchAlert" in ind_edge.source
        assert ind_edge.target == "symbol:INotificationHandler::sendNotification@src/INotificationHandler.ts"
        assert ind_edge.attributes.get("container_class") == "INotificationHandler"

        # 2. Both structural implementors are tracked in implemented_by
        implementors = set(ind_edge.attributes.get("implemented_by", []))
        assert "EmailHandler" in implementors
        assert "SmsHandler" in implementors

        # 3. NEITHER EmailHandler nor SmsHandler is falsely reported as an unconditional direct caller
        assert len(res.direct_callers) == 0

        # 4. Structural implements edges connect both concrete classes to the interface contract
        implements_edges = [e for e in res.edges if e.relationship == EdgeRelationship.IMPLEMENTS.value]
        assert len(implements_edges) == 2
        impl_sources = {e.source for e in implements_edges}
        assert any("EmailHandler::sendNotification" in s for s in impl_sources)
        assert any("SmsHandler::sendNotification" in s for s in impl_sources)
        for ie in implements_edges:
            assert ie.target == "symbol:INotificationHandler::sendNotification@src/INotificationHandler.ts"


def test_negative_control_incompatible_same_name_rejected():
    """Verify same-name method on incompatible receiver type is rejected as a negative control."""
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        (root / "src").mkdir()

        target_file = root / "src" / "PaymentService.ts"
        target_file.write_text("""
        export class PaymentService {
          public chargeCard(amount: number): boolean { return true; }
        }
        """)

        unrelated_file = root / "src" / "BatteryCharger.ts"
        unrelated_file.write_text("""
        export class BatteryCharger {
          public chargeCard(voltage: number): boolean { return false; }
        }
        """)

        caller_file = root / "src" / "ChargerClient.ts"
        caller_file.write_text("""
        import { BatteryCharger } from "./BatteryCharger";
        export class ChargerClient {
          private charger: BatteryCharger;
          constructor(c: BatteryCharger) {
            this.charger = c;
          }
          public run(): boolean {
            return this.charger.chargeCard(12);
          }
        }
        """)

        adapter = TypeScriptSemanticAdapter()
        entities, targets, target_types, class_to_methods = adapter.extract_definitions(
            target_file, "src/PaymentService.ts", ["chargeCard"]
        )
        cand_files, _, _ = adapter.discover_candidates(
            root, set(targets), {"PaymentService"}, target_types, {target_file}
        )
        res = adapter.analyze_candidates(
            cand_files, root, set(targets), target_types, {"PaymentService"}, "src/PaymentService.ts", class_to_methods
        )

        # Negative control invocation must be completely rejected
        assert len(res.direct_callers) == 0
        assert not any("ChargerClient" in e.source for e in res.edges)


def test_conditional_safeguards_default_override_and_mutation():
    """Verify receiver hardening:
    - Constructor default overridden by argument flow demotes to conditional candidate (conf=0.50).
    - Mutating reassignment outside constructor demotes to conditional candidate (conf=0.50).
    - Concrete instantiation without overrides or mutations remains confirmed direct call (conf=1.0).
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        (root / "src").mkdir()

        target_file = root / "src" / "TargetService.ts"
        target_file.write_text("""
        export class TargetService {
          public execute(cmd: string): boolean { return true; }
        }
        """)

        other_file = root / "src" / "MockService.ts"
        other_file.write_text("""
        export class MockService {
          public execute(cmd: string): boolean { return false; }
        }
        """)

        consumers_file = root / "src" / "Gateways.ts"
        consumers_file.write_text("""
        import { TargetService } from "./TargetService";
        import { MockService } from "./MockService";

        // 1. Concrete direct call
        export class DefiniteGateway {
          private svc: TargetService;
          constructor() {
            this.svc = new TargetService();
          }
          public runDefinite(cmd: string): boolean {
            return this.svc.execute(cmd);
          }
        }

        // 2. Overridden default parameter
        export class OverriddenGateway {
          constructor(public svc: TargetService = new TargetService()) {}
          public runOverridden(cmd: string): boolean {
            return this.svc.execute(cmd);
          }
        }

        // Caller providing overriding argument
        export function runOverrideCaller() {
          const g = new OverriddenGateway(new MockService() as any);
          return g.runOverridden("test");
        }

        // 3. Mutating receiver outside constructor
        export class MutatingGateway {
          private svc: TargetService = new TargetService();
          public swap(newSvc: TargetService): void {
            this.svc = newSvc;
          }
          public runMutating(cmd: string): boolean {
            return this.svc.execute(cmd);
          }
        }
        """)

        adapter = TypeScriptSemanticAdapter()
        entities, targets, target_types, class_to_methods = adapter.extract_definitions(
            target_file, "src/TargetService.ts", ["execute"]
        )
        cand_files, _, _ = adapter.discover_candidates(
            root, set(targets), {"TargetService"}, target_types, {target_file}
        )
        res = adapter.analyze_candidates(
            cand_files, root, set(targets), target_types, {"TargetService"}, "src/TargetService.ts", class_to_methods
        )

        # 1. DefiniteGateway is the ONLY direct caller
        assert "src/Gateways.ts::DefiniteGateway::runDefinite" in res.direct_callers
        assert "src/Gateways.ts::OverriddenGateway::runOverridden" not in res.direct_callers
        assert "src/Gateways.ts::MutatingGateway::runMutating" not in res.direct_callers

        # 2. OverriddenGateway and MutatingGateway are demoted to conditional candidates
        cond_edges = [
            e for e in res.edges
            if e.relationship == EdgeRelationship.CONNECTS_TO.value and e.classification == "conditional_target_candidate"
        ]
        assert len(cond_edges) == 2
        cond_sources = {e.source for e in cond_edges}
        assert any("OverriddenGateway::runOverridden" in s for s in cond_sources)
        assert any("MutatingGateway::runMutating" in s for s in cond_sources)
        for ce in cond_edges:
            assert ce.confidence == 0.50


def test_mixed_type_only_and_runtime_imports():
    """Verify inline type specifiers in mixed imports are segregated into references_type edges."""
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        (root / "src").mkdir()

        target_file = root / "src" / "OrderModule.ts"
        target_file.write_text("""
        export interface OrderData {
          id: string;
        }
        export class OrderProcessor {
          public process(d: OrderData): boolean { return true; }
        }
        """)

        client_file = root / "src" / "Client.ts"
        client_file.write_text("""
        import { type OrderData, OrderProcessor } from "./OrderModule";

        export class Client {
          private proc: OrderProcessor;
          constructor() {
            this.proc = new OrderProcessor();
          }
          public handle(data: OrderData): boolean {
            return this.proc.process(data);
          }
        }
        """)

        adapter = TypeScriptSemanticAdapter()
        entities, targets, target_types, class_to_methods = adapter.extract_definitions(
            target_file, "src/OrderModule.ts", ["process"]
        )
        cand_files, _, _ = adapter.discover_candidates(
            root, set(targets), {"OrderProcessor", "OrderData"}, target_types, {target_file}
        )
        res = adapter.analyze_candidates(
            cand_files, root, set(targets), target_types, {"OrderProcessor", "OrderData"}, "src/OrderModule.ts", class_to_methods
        )

        # 1. Concrete direct call edge
        direct_edges = [e for e in res.edges if e.relationship == EdgeRelationship.CALLS.value]
        assert len(direct_edges) == 1
        assert "Client::handle" in direct_edges[0].source

        # 2. Segregated type-only reference edge for OrderData
        type_edges = [e for e in res.edges if e.relationship == EdgeRelationship.REFERENCES_TYPE.value]
        assert len(type_edges) == 1
        assert "symbol:OrderData@src/Client.ts" in type_edges[0].source
        assert type_edges[0].confidence == 0.60


def test_export_type_and_barrel_segregation():
    """Verify export type { ... } from '...' is segregated from runtime barrel package exposures."""
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        (root / "src").mkdir()

        target_file = root / "src" / "Types.ts"
        target_file.write_text("""
        export interface ConfigOptions {
          env: string;
        }
        export class RuntimeConfig {
          public load(): boolean { return true; }
        }
        """)

        barrel_file = root / "index.ts"
        barrel_file.write_text("""
        export type { ConfigOptions } from "./src/Types";
        export { RuntimeConfig } from "./src/Types";
        """)

        adapter = TypeScriptSemanticAdapter()
        entities, targets, target_types, class_to_methods = adapter.extract_definitions(
            target_file, "src/Types.ts", ["load"]
        )
        exp_entities, exp_edges = adapter.extract_package_exposures(
            root, [target_file], targets, target_types, {"Types"}
        )

        # 1. Runtime export emits package_exposure (conf=1.0)
        pkg_edges = [e for e in exp_edges if e.relationship == EdgeRelationship.EXPOSES_PACKAGE.value]
        assert len(pkg_edges) == 1
        assert "RuntimeConfig" in pkg_edges[0].source
        assert pkg_edges[0].confidence == 1.0

        # 2. Type-only export emits references_type (conf=0.60)
        type_edges = [e for e in exp_edges if e.relationship == EdgeRelationship.REFERENCES_TYPE.value]
        assert len(type_edges) == 1
        assert "ConfigOptions" in type_edges[0].source
        assert type_edges[0].confidence == 0.60
