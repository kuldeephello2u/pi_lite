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

        # 4. Indirect dispatch edge with conf=0.85
        indirect_edges = [e for e in res.edges if e.relationship == EdgeRelationship.DISPATCHES_INDIRECT.value]
        assert len(indirect_edges) == 1
        assert "InterfaceConsumer::dispatch" in indirect_edges[0].source
        assert indirect_edges[0].confidence == 0.85
        assert indirect_edges[0].attributes.get("container_class") == "OrderService"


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
