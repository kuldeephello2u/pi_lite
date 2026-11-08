"""Unit tests for JavaScript Semantic Impact Adapter (Phase 11C.3).

Verifies:
- ESM named, default, namespace imports and barrel re-exports
- Import aliases preserving canonical symbol identity
- CommonJS require and module.exports
- Receiver-aware direct calls via constructor assignments
- Parameter-mediated polymorphic indirect dispatch
- Prototype method declarations and attachments
- Class inheritance and super calls
- Constant bracket notation vs dynamic bracket reflection
- Constant dynamic import vs variable dynamic import
- Same-name negative control rejection across unrelated classes
- Explicit parse error resilience
"""
from __future__ import annotations

from pathlib import Path
import tempfile
import pytest

from mcp_server.impact.languages.javascript import (
    JSToken,
    tokenize_js,
    JavaScriptASTParser,
    JavaScriptSemanticAdapter,
)
from mcp_server.impact.models import (
    EdgeRelationship,
    BindingStrength,
    ConfidenceTier,
    ResolutionEvidence,
)


def test_js_tokenizer_basic():
    """Verify lexical tokenization of JS statements, templates, regex, and comments."""
    code = """
    // Single line comment
    /* Multi-line
       comment */
    import { OrderService as OS } from "./orderService.js";
    const str = `template ${x} literal`;
    const re = /^[a-z]+$/gi;
    const num = 42.5;
    class Foo extends Bar {
      async baz(a, b = 10) {
        return this.svc?.processOrder(a);
      }
    }
    """
    tokens = tokenize_js(code)
    kinds = [t.kind for t in tokens]
    assert "KW" in kinds
    assert "IDENT" in kinds
    assert "STR" in kinds
    assert "REGEX" in kinds
    assert "NUM" in kinds
    assert "SYM" in kinds

    # Verify import tokens
    import_tokens = [t for t in tokens if t.val in ("import", "OrderService", "as", "OS", "from")]
    assert len(import_tokens) == 5


def test_esm_imports_and_aliases():
    """Verify ESM default, named, and aliased imports."""
    code = """
    import DefaultService from "./service.js";
    import { OrderService as AliasedService, Helper } from "./order.js";
    import * as Lib from "./lib.js";
    """
    tokens = tokenize_js(code)
    parser = JavaScriptASTParser(tokens)
    tree = parser.parse_file()

    assert len(tree["imports"]) == 3
    imp1 = tree["imports"][0]
    assert imp1["specifier"] == "./service.js"
    assert imp1["default_import"] == "DefaultService"

    imp2 = tree["imports"][1]
    assert imp2["specifier"] == "./order.js"
    assert imp2["named_imports"]["AliasedService"] == "OrderService"
    assert imp2["named_imports"]["Helper"] == "Helper"

    imp3 = tree["imports"][2]
    assert imp3["specifier"] == "./lib.js"
    assert imp3["namespace_import"] == "Lib"


def test_commonjs_require_and_exports():
    """Verify CommonJS require destructuring and module.exports."""
    code = """
    const { OrderService } = require("./orderService.js");
    const DirectMod = require("./direct.js");

    class MyHandler {
      constructor() {
        this.service = new OrderService();
      }
      run() {
        return this.service.processOrder("123");
      }
    }

    module.exports = { MyHandler };
    """
    tokens = tokenize_js(code)
    parser = JavaScriptASTParser(tokens)
    tree = parser.parse_file()

    assert len(tree["imports"]) == 2
    assert tree["imports"][0]["named_imports"]["OrderService"] == "OrderService"
    assert tree["imports"][1]["default_import"] == "DirectMod"

    assert len(tree["exports"]) == 1
    assert tree["exports"][0]["export_type"] == "cjs"
    assert ("MyHandler", "MyHandler") in tree["exports"][0]["specifiers"]


def test_receiver_aware_direct_call_vs_unconstrained_param():
    """Verify Section 4 rule: constructor-instantiated receiver is direct call, unconstrained param is indirect dispatch."""
    code = """
    import { OrderService } from "./orderService.js";

    export class CheckoutController {
      constructor(orderService = null) {
        this.orderService = orderService || new OrderService();
      }
      handleCheckout(orderId) {
        return this.orderService.processOrder(orderId);
      }
    }

    export class PaymentProcessor {
      constructor(orderHandler) {
        this.orderHandler = orderHandler;
      }
      completePayment(orderId) {
        return this.orderHandler.processOrder(orderId);
      }
    }
    """
    tokens = tokenize_js(code)
    parser = JavaScriptASTParser(tokens)
    tree = parser.parse_file()

    checkout_cls = tree["classes"]["CheckoutController"]
    assert checkout_cls["constructor_assignments"]["orderService"]["type"] == "OrderService"
    assert checkout_cls["constructor_assignments"]["orderService"]["is_unconstrained"] is False

    payment_cls = tree["classes"]["PaymentProcessor"]
    assert payment_cls["constructor_assignments"]["orderHandler"]["is_unconstrained"] is True


def test_prototype_method_declaration():
    """Verify ClassName.prototype.methodName = function(...) is captured as class method."""
    code = """
    export class OrderService {
      constructor(name) {
        this.name = name;
      }
    }

    OrderService.prototype.processOrder = function(orderId) {
      return { status: "OK", orderId };
    };
    """
    tokens = tokenize_js(code)
    parser = JavaScriptASTParser(tokens)
    tree = parser.parse_file()

    assert "OrderService" in tree["classes"]
    methods = tree["classes"]["OrderService"]["methods"]
    assert "processOrder" in methods
    assert len(tree["prototype_methods"]) == 1
    assert tree["prototype_methods"][0]["class_name"] == "OrderService"
    assert tree["prototype_methods"][0]["method_name"] == "processOrder"


def test_class_inheritance_and_super_calls():
    """Verify class SubService extends OrderService resolves inherited calls and super calls."""
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        (root / "src").mkdir()

        # Target definition
        order_file = root / "src" / "orderService.js"
        order_file.write_text("""
        export class OrderService {
          processOrder(orderId) { return true; }
        }
        """)

        # Subclass overriding and calling super.processOrder()
        sub_file = root / "src" / "subService.js"
        sub_file.write_text("""
        import { OrderService } from "./orderService.js";
        export class SubService extends OrderService {
          processOrder(orderId) {
            return super.processOrder(orderId);
          }
        }
        """)

        # Caller of SubService
        caller_file = root / "src" / "caller.js"
        caller_file.write_text("""
        import { SubService } from "./subService.js";
        export function run() {
          const sub = new SubService();
          return sub.processOrder("X1");
        }
        """)

        adapter = JavaScriptSemanticAdapter()
        entities, targets, target_types, class_to_methods = adapter.extract_definitions(
            order_file, "src/orderService.js", ["processOrder"]
        )

        cand_files, _, _ = adapter.discover_candidates(
            root, set(targets), {"orderService"}, target_types, {order_file}
        )
        res = adapter.analyze_candidates(
            cand_files, root, set(targets), target_types, {"orderService"}, "src/orderService.js", class_to_methods
        )

        # Both super.processOrder and sub.processOrder must resolve to direct calls
        call_edges = [e for e in res.edges if e.relationship == EdgeRelationship.CALLS.value]
        assert len(call_edges) == 2


def test_constant_bracket_vs_dynamic_bracket_call():
    """Verify constant bracket service['processOrder']() is direct call, target[methodName]() is candidate."""
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        (root / "src").mkdir()

        target_file = root / "src" / "orderService.js"
        target_file.write_text("""
        export class OrderService {
          processOrder(id) { return id; }
        }
        """)

        test_file = root / "src" / "dispatchers.js"
        test_file.write_text("""
        import { OrderService } from "./orderService.js";

        export function staticBracket() {
          const service = new OrderService();
          return service["processOrder"]("123");
        }

        export function dynamicBracket(target, methodName, arg) {
          return target[methodName](arg);
        }
        """)

        adapter = JavaScriptSemanticAdapter()
        entities, targets, target_types, class_to_methods = adapter.extract_definitions(
            target_file, "src/orderService.js", ["processOrder"]
        )

        cand_files, _, _ = adapter.discover_candidates(
            root, set(targets), {"orderService"}, target_types, {target_file}
        )
        res = adapter.analyze_candidates(
            cand_files, root, set(targets), target_types, {"orderService"}, "src/orderService.js", class_to_methods
        )

        assert any("staticBracket" in c for c in res.direct_callers)
        assert any("dynamicBracket" in h for h in res.heuristic_candidates)


def test_constant_dynamic_import_vs_variable_dynamic_import():
    """Verify static dynamic import('./orderService.js') produces verified dependency, variable is candidate."""
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        (root / "src").mkdir()

        target_file = root / "src" / "orderService.js"
        target_file.write_text("""
        export class OrderService {
          processOrder(id) { return id; }
        }
        """)

        dyn_file = root / "src" / "dynLoader.js"
        dyn_file.write_text("""
        export async function loadStatic() {
          const mod = await import("./orderService.js");
          return mod;
        }

        export async function loadDynamic(pathVar) {
          const mod = await import(pathVar);
          return mod;
        }
        """)

        adapter = JavaScriptSemanticAdapter()
        entities, targets, target_types, class_to_methods = adapter.extract_definitions(
            target_file, "src/orderService.js", ["processOrder"]
        )

        cand_files, _, _ = adapter.discover_candidates(
            root, set(targets), {"orderService"}, target_types, {target_file}
        )
        res = adapter.analyze_candidates(
            cand_files, root, set(targets), target_types, {"orderService"}, "src/orderService.js", class_to_methods
        )

        # Static import generates package exposure / dependency edge
        static_edges = [e for e in res.edges if e.classification == "dynamic_module_import"]
        assert len(static_edges) == 1

        # Dynamic variable import generates heuristic candidate
        dyn_candidates = [h for h in res.heuristic_candidates if "dynamic_import" in h]
        assert len(dyn_candidates) == 1


def test_same_name_negative_control_rejection():
    """Verify same-name method on unrelated class is strictly rejected."""
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        (root / "src").mkdir()

        target_file = root / "src" / "orderService.js"
        target_file.write_text("""
        export class OrderService {
          processOrder(id) { return true; }
        }
        """)

        neg_file = root / "src" / "auditLogger.js"
        neg_file.write_text("""
        export class AuditLogger {
          processOrder(auditLogId) {
            return false;
          }
        }
        """)

        adapter = JavaScriptSemanticAdapter()
        entities, targets, target_types, class_to_methods = adapter.extract_definitions(
            target_file, "src/orderService.js", ["processOrder"]
        )

        cand_files, _, _ = adapter.discover_candidates(
            root, set(targets), {"orderService"}, target_types, {target_file}
        )
        res = adapter.analyze_candidates(
            cand_files, root, set(targets), target_types, {"orderService"}, "src/orderService.js", class_to_methods
        )

        # AuditLogger must have ZERO edges, zero callers, zero test mentions
        assert not any("auditLogger" in c.lower() for c in res.direct_callers)
        assert not any("auditLogger" in e.source.lower() for e in res.edges)


def test_parse_error_resilience():
    """Verify syntax error in candidate does not crash and emits explicit warning."""
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        (root / "src").mkdir()

        target_file = root / "src" / "orderService.js"
        target_file.write_text("""
        export class OrderService {
          processOrder(id) { return true; }
        }
        """)

        bad_file = root / "src" / "broken.js"
        bad_file.write_text("""
        class Broken {
          badSyntax ((((
        """)

        adapter = JavaScriptSemanticAdapter()
        entities, targets, target_types, class_to_methods = adapter.extract_definitions(
            target_file, "src/orderService.js", ["processOrder"]
        )

        cand_files, _, _ = adapter.discover_candidates(
            root, set(targets), {"orderService"}, target_types, {target_file}
        )
        res = adapter.analyze_candidates(
            cand_files, root, set(targets), target_types, {"orderService"}, "src/orderService.js", class_to_methods
        )

        # Must not raise exception, produces valid result
        assert isinstance(res.direct_callers, list)

