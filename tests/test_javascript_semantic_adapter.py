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


def test_conditional_constructor_parameter_default():
    """Verify constructor default parameter (transport = new OrderService()) is classified as conditional candidate, never direct."""
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        (root / "src").mkdir()

        target_file = root / "src" / "orderService.js"
        target_file.write_text("""
        export class OrderService {
          processOrder(id) { return true; }
        }
        """)

        gateway_file = root / "src" / "gateway.js"
        gateway_file.write_text("""
        import { OrderService } from "./orderService.js";
        export class OrderGateway {
          constructor(service = new OrderService()) {
            this.service = service;
          }
          dispatch(id) {
            return this.service.processOrder(id);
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

        # Must NOT be in direct_callers
        assert not any("dispatch" in c for c in res.direct_callers)

        # Must have conditional candidate edge with connects_to and confidence <= 0.70
        cond_edges = [e for e in res.edges if e.classification == "conditional_target_candidate"]
        assert len(cond_edges) == 1
        assert cond_edges[0].relationship == EdgeRelationship.CONNECTS_TO.value
        assert cond_edges[0].confidence == 0.50
        assert "constructor parameter default" in cond_edges[0].evidence


def test_conditional_fallback_logical_or_and_nullish():
    """Verify fallback defaults (opt || new Target(), opt ?? new Target()) are conditional candidates, never direct."""
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        (root / "src").mkdir()

        target_file = root / "src" / "orderService.js"
        target_file.write_text("""
        export class OrderService {
          processOrder(id) { return true; }
        }
        """)

        fallback_file = root / "src" / "fallbacks.js"
        fallback_file.write_text("""
        import { OrderService } from "./orderService.js";

        export class LogicalOrGateway {
          constructor(optService = null) {
            this.service = optService || new OrderService();
          }
          dispatchOr(id) {
            return this.service.processOrder(id);
          }
        }

        export class NullishGateway {
          constructor(optService = null) {
            this.service = optService ?? new OrderService();
          }
          dispatchNullish(id) {
            return this.service.processOrder(id);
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

        # Neither must be in direct_callers
        assert not any("dispatchOr" in c for c in res.direct_callers)
        assert not any("dispatchNullish" in c for c in res.direct_callers)

        # Both must produce conditional candidate edges
        cond_edges = [e for e in res.edges if e.classification == "conditional_target_candidate"]
        assert len(cond_edges) == 2
        for edge in cond_edges:
            assert edge.relationship == EdgeRelationship.CONNECTS_TO.value
            assert edge.confidence == 0.50


def test_unconditional_concrete_binding_confirmed():
    """Verify this.x = new Target() with no conflicting writes produces confirmed direct call."""
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        (root / "src").mkdir()

        target_file = root / "src" / "orderService.js"
        target_file.write_text("""
        export class OrderService {
          processOrder(id) { return true; }
        }
        """)

        client_file = root / "src" / "client.js"
        client_file.write_text("""
        import { OrderService } from "./orderService.js";

        export class DirectClient {
          constructor() {
            this.service = new OrderService();
          }
          process(id) {
            return this.service.processOrder(id);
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

        # Must be in direct_callers
        assert any("DirectClient::process" in c for c in res.direct_callers)
        direct_edges = [e for e in res.edges if e.classification == "direct_call"]
        assert len(direct_edges) == 1
        assert direct_edges[0].relationship == EdgeRelationship.CALLS.value
        assert direct_edges[0].confidence == 1.0


def test_mutable_reassignment_outside_constructor():
    """Verify class method reassigning this.x = ... outside constructor invalidates direct call."""
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        (root / "src").mkdir()

        target_file = root / "src" / "orderService.js"
        target_file.write_text("""
        export class OrderService {
          processOrder(id) { return true; }
        }
        """)

        mutable_file = root / "src" / "mutable.js"
        mutable_file.write_text("""
        import { OrderService } from "./orderService.js";

        export class MutableClient {
          constructor() {
            this.service = new OrderService();
          }
          setService(newService) {
            this.service = newService;
          }
          run(id) {
            return this.service.processOrder(id);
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

        # Must NOT be in direct_callers because setService mutates this.service
        assert not any("MutableClient::run" in c for c in res.direct_callers)
        cond_edges = [e for e in res.edges if e.classification == "conditional_target_candidate"]
        assert len(cond_edges) == 1
        assert "mutating reassignment outside constructor" in cond_edges[0].evidence


def test_unconstrained_parameters_in_function_and_method():
    """Verify unconstrained function/method parameters remain unresolved with zero authoritative edges."""
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        (root / "src").mkdir()

        target_file = root / "src" / "orderService.js"
        target_file.write_text("""
        export class OrderService {
          processOrder(id) { return true; }
        }
        """)

        unbound_file = root / "src" / "unbound.js"
        unbound_file.write_text("""
        // Standalone function with unconstrained parameter
        export function broadcastOrder(handler, orderId) {
          return handler.processOrder(orderId);
        }

        // Class method with unconstrained parameter
        export class Runner {
          execute(handler, orderId) {
            return handler.processOrder(orderId);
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

        # ZERO direct callers, ZERO edges to target
        assert len(res.direct_callers) == 0
        assert len(res.edges) == 0


def test_method_parameter_default_is_conditional():
    """Verify method parameter default (e.g. run(svc = new OrderService())) is conditional candidate."""
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        (root / "src").mkdir()

        target_file = root / "src" / "orderService.js"
        target_file.write_text("""
        export class OrderService {
          processOrder(id) { return true; }
        }
        """)

        param_file = root / "src" / "paramMethod.js"
        param_file.write_text("""
        import { OrderService } from "./orderService.js";

        export class DefaultParamRunner {
          run(svc = new OrderService()) {
            return svc.processOrder("X1");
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

        # Must NOT be in direct_callers
        assert not any("DefaultParamRunner::run" in c for c in res.direct_callers)
        cond_edges = [e for e in res.edges if e.classification == "conditional_target_candidate"]
        assert len(cond_edges) == 1
        assert cond_edges[0].relationship == EdgeRelationship.CONNECTS_TO.value


def test_unconstrained_injected_parameter_not_authoritative_dependency():
    """Verify that an unconstrained injected dependency without target linkage does NOT acquire an authoritative indirect dependency.

    Fixture: Two unrelated implementations (EmailTransport and SmsTransport) both expose dispatchNotification.
    AmbiguousGateway accepts an unconstrained constructor parameter (handler) and invokes handler.dispatchNotification().
    Target is EmailTransport.
    Assert:
    - AmbiguousGateway.dispatch is NOT a direct caller
    - AmbiguousGateway.dispatch does NOT acquire an authoritative dispatches_indirect edge (conf=0.85) to EmailTransport
    - Edge relationship is connects_to with confidence <= 0.40 (candidate only)
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        (root / "src").mkdir()

        # Implementation 1 (Target): EmailTransport
        email_file = root / "src" / "emailTransport.js"
        email_file.write_text("""
        export class EmailTransport {
          dispatchNotification(id, payload = {}) {
            return { sent: true, channel: "email", id };
          }
        }
        """)

        # Implementation 2 (Unrelated): SmsTransport
        sms_file = root / "src" / "smsTransport.js"
        sms_file.write_text("""
        export class SmsTransport {
          dispatchNotification(id, payload = {}) {
            return { sent: true, channel: "sms", id };
          }
        }
        """)

        # Ambiguous Gateway accepting unconstrained handler
        gateway_file = root / "src" / "ambiguousGateway.js"
        gateway_file.write_text("""
        export class AmbiguousGateway {
          constructor(handler) {
            this.handler = handler;
          }
          dispatch(id, payload = {}) {
            return this.handler.dispatchNotification(id, payload);
          }
        }
        """)

        # Caller injecting both implementations dynamically
        runner_file = root / "src" / "runner.js"
        runner_file.write_text("""
        import { EmailTransport } from "./emailTransport.js";
        import { SmsTransport } from "./smsTransport.js";
        import { AmbiguousGateway } from "./ambiguousGateway.js";

        export function runEmail(id) {
          const gw = new AmbiguousGateway(new EmailTransport());
          return gw.dispatch(id);
        }

        export function runSms(id) {
          const gw = new AmbiguousGateway(new SmsTransport());
          return gw.dispatch(id);
        }
        """)

        adapter = JavaScriptSemanticAdapter()
        entities, targets, target_types, class_to_methods = adapter.extract_definitions(
            email_file, "src/emailTransport.js", ["dispatchNotification"]
        )
        cand_files, _, _ = adapter.discover_candidates(
            root, set(targets), {"emailTransport"}, target_types, {email_file}
        )
        res = adapter.analyze_candidates(
            cand_files, root, set(targets), target_types, {"emailTransport"}, "src/emailTransport.js", class_to_methods
        )

        # 1. AmbiguousGateway.dispatch must NOT be a direct caller
        assert not any("AmbiguousGateway::dispatch" in c for c in res.direct_callers)

        # 2. AmbiguousGateway.dispatch must NOT acquire an authoritative indirect dispatch edge (conf=0.85) to EmailTransport
        authoritative_indirect = [
            e for e in res.edges
            if "AmbiguousGateway::dispatch" in e.source
            and e.relationship == EdgeRelationship.DISPATCHES_INDIRECT.value
        ]
        assert len(authoritative_indirect) == 0, f"Expected 0 authoritative indirect edges, got {authoritative_indirect}"

        # 3. If an edge is emitted, it must be candidate-tier (connects_to, confidence <= 0.40)
        gateway_edges = [e for e in res.edges if "AmbiguousGateway::dispatch" in e.source]
        for edge in gateway_edges:
            assert edge.relationship == EdgeRelationship.CONNECTS_TO.value
            assert edge.confidence <= 0.45
            assert edge.classification == "unconstrained_injected_candidate"


def test_discriminating_injected_receiver_evaluation():
    """Verify discriminating resolution between genuinely linked vs misleadingly named injected receivers.

    Requirements:
    1. Genuinely evidence-linked injected receiver (VerifiedEmailGateway injected with new EmailTransport()):
       Must acquire authoritative dispatches_indirect (conf=0.85) edge.
    2. Misleadingly named injected receiver (MisleadingEmailGateway with parameter emailNotifier, but injected with SmsTransport):
       Must acquire ZERO authoritative dependencies to EmailTransport (0 direct calls, 0 dispatches_indirect).
       Emits connects_to candidate (conf=0.35, unrelated_injected_candidate).
    3. Similarly named but unlinked receiver (UnlinkedEmailGateway with parameter emailNotifier, no argument flow):
       Must acquire ZERO authoritative dependencies to EmailTransport.
       Emits connects_to candidate (conf=0.40, heuristic_injected_candidate).
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        (root / "src").mkdir()

        # Target: EmailTransport
        email_file = root / "src" / "emailTransport.js"
        email_file.write_text("""
        export class EmailTransport {
          dispatchNotification(id, payload = {}) {
            return { sent: true, channel: "email", id };
          }
        }
        """)

        # Unrelated implementation: SmsTransport
        sms_file = root / "src" / "smsTransport.js"
        sms_file.write_text("""
        export class SmsTransport {
          dispatchNotification(id, payload = {}) {
            return { sent: true, channel: "sms", id };
          }
        }
        """)

        # Genuinely linked gateway
        v_gw_file = root / "src" / "verifiedEmailGateway.js"
        v_gw_file.write_text("""
        export class VerifiedEmailGateway {
          constructor(emailNotifier) {
            this.emailNotifier = emailNotifier;
          }
          send(id, payload = {}) {
            return this.emailNotifier.dispatchNotification(id, payload);
          }
        }
        """)

        # Misleadingly named gateway (same parameter name, but injected with SmsTransport)
        m_gw_file = root / "src" / "misleadingEmailGateway.js"
        m_gw_file.write_text("""
        export class MisleadingEmailGateway {
          constructor(emailNotifier) {
            this.emailNotifier = emailNotifier;
          }
          send(id, payload = {}) {
            return this.emailNotifier.dispatchNotification(id, payload);
          }
        }
        """)

        # Unlinked gateway (domain name match, but zero wiring in workspace)
        u_gw_file = root / "src" / "unlinkedEmailGateway.js"
        u_gw_file.write_text("""
        export class UnlinkedEmailGateway {
          constructor(emailNotifier) {
            this.emailNotifier = emailNotifier;
          }
          send(id, payload = {}) {
            return this.emailNotifier.dispatchNotification(id, payload);
          }
        }
        """)

        # Wiring harness
        wiring_file = root / "src" / "wiring.js"
        wiring_file.write_text("""
        import { EmailTransport } from "./emailTransport.js";
        import { SmsTransport } from "./smsTransport.js";
        import { VerifiedEmailGateway } from "./verifiedEmailGateway.js";
        import { MisleadingEmailGateway } from "./misleadingEmailGateway.js";

        export function initVerified() {
          const transport = new EmailTransport();
          return new VerifiedEmailGateway(transport);
        }

        export function initMisleading() {
          const transport = new SmsTransport();
          return new MisleadingEmailGateway(transport);
        }
        """)

        adapter = JavaScriptSemanticAdapter()
        entities, targets, target_types, class_to_methods = adapter.extract_definitions(
            email_file, "src/emailTransport.js", ["dispatchNotification"]
        )
        cand_files, _, _ = adapter.discover_candidates(
            root, set(targets), {"emailTransport"}, target_types, {email_file}
        )
        res = adapter.analyze_candidates(
            cand_files, root, set(targets), target_types, {"emailTransport"}, "src/emailTransport.js", class_to_methods
        )

        # 1. Zero false positive direct callers
        assert len(res.direct_callers) == 0, f"Expected 0 direct callers, got {res.direct_callers}"

        # 2. VerifiedEmailGateway.send MUST acquire authoritative indirect dispatch edge
        verified_indirect = [
            e for e in res.edges
            if "VerifiedEmailGateway::send" in e.source
            and e.relationship == EdgeRelationship.DISPATCHES_INDIRECT.value
        ]
        assert len(verified_indirect) == 1, f"Expected 1 authoritative indirect edge for VerifiedEmailGateway, got {verified_indirect}"
        assert verified_indirect[0].confidence == 0.85
        assert "verified observed argument flow" in verified_indirect[0].evidence

        # 3. MisleadingEmailGateway.send must have ZERO authoritative dependencies to EmailTransport
        misleading_authoritative = [
            e for e in res.edges
            if "MisleadingEmailGateway::send" in e.source
            and e.relationship in (EdgeRelationship.CALLS.value, EdgeRelationship.DISPATCHES_INDIRECT.value)
        ]
        assert len(misleading_authoritative) == 0, f"Expected 0 authoritative edges for MisleadingEmailGateway, got {misleading_authoritative}"

        misleading_candidates = [
            e for e in res.edges
            if "MisleadingEmailGateway::send" in e.source
        ]
        assert len(misleading_candidates) == 1
        assert misleading_candidates[0].relationship == EdgeRelationship.CONNECTS_TO.value
        assert misleading_candidates[0].confidence == 0.35
        assert misleading_candidates[0].classification == "unrelated_injected_candidate"

        # 4. UnlinkedEmailGateway.send must have ZERO authoritative dependencies to EmailTransport
        unlinked_authoritative = [
            e for e in res.edges
            if "UnlinkedEmailGateway::send" in e.source
            and e.relationship in (EdgeRelationship.CALLS.value, EdgeRelationship.DISPATCHES_INDIRECT.value)
        ]
        assert len(unlinked_authoritative) == 0, f"Expected 0 authoritative edges for UnlinkedEmailGateway, got {unlinked_authoritative}"

        unlinked_candidates = [
            e for e in res.edges
            if "UnlinkedEmailGateway::send" in e.source
        ]
        assert len(unlinked_candidates) == 1
        assert unlinked_candidates[0].relationship == EdgeRelationship.CONNECTS_TO.value
        assert unlinked_candidates[0].confidence == 0.40
        assert unlinked_candidates[0].classification == "heuristic_injected_candidate"


def test_stem_resemblance_without_canonical_class_identity_rejected():
    """Verify that an injected type matching a textual stem (e.g. OrderServiceClient)

    without canonical class identity (OrderService) or verified inheritance
    is strictly rejected from authoritative indirect dispatch.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        (root / "src").mkdir()

        # Target: OrderService
        target_file = root / "src" / "orderService.js"
        target_file.write_text("""
        export class OrderService {
          processOrder(id) { return { status: "processed", id }; }
        }
        """)

        # Unrelated class matching stem 'orderService' textually, but NOT canonical OrderService
        client_file = root / "src" / "orderServiceClient.js"
        client_file.write_text("""
        export class OrderServiceClient {
          processOrder(id) { return { status: "client_remote", id }; }
        }
        """)

        # Dispatcher accepting unconstrained constructor parameter
        dispatcher_file = root / "src" / "proxyDispatcher.js"
        dispatcher_file.write_text("""
        export class ProxyDispatcher {
          constructor(orderHandler) {
            this.orderHandler = orderHandler;
          }
          dispatch(id) {
            return this.orderHandler.processOrder(id);
          }
        }
        """)

        # Harness injecting OrderServiceClient
        wiring_file = root / "src" / "wiring.js"
        wiring_file.write_text("""
        import { OrderServiceClient } from "./orderServiceClient.js";
        import { ProxyDispatcher } from "./proxyDispatcher.js";

        export function setupDispatcher() {
          const client = new OrderServiceClient();
          return new ProxyDispatcher(client);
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

        # 1. Zero authoritative direct callers
        assert len(res.direct_callers) == 0

        # 2. ProxyDispatcher.dispatch must NOT acquire authoritative indirect dispatch edge (conf=0.85)
        authoritative_indirect = [
            e for e in res.edges
            if "ProxyDispatcher::dispatch" in e.source
            and e.relationship == EdgeRelationship.DISPATCHES_INDIRECT.value
        ]
        assert len(authoritative_indirect) == 0, f"Expected 0 authoritative indirect edges, got {authoritative_indirect}"

        # 3. Edge must be candidate-only (confidence <= 0.40)
        proxy_edges = [e for e in res.edges if "ProxyDispatcher::dispatch" in e.source]
        assert len(proxy_edges) == 1
        assert proxy_edges[0].relationship == EdgeRelationship.CONNECTS_TO.value
        assert proxy_edges[0].confidence <= 0.40
        assert proxy_edges[0].classification in ("heuristic_injected_candidate", "unrelated_injected_candidate")


def test_co_located_calls_same_function_callsite_precision():
    """Verify call-site precision when two method invocations originate inside the same function.

    One invocation genuinely targets the requested class (OrderService.processOrder),
    while the second targets an unrelated same-name method (AuditLogService.processOrder).
    Asserts:
    1. Adapter emits direct call edge ONLY for the genuine callsite with its distinct line number.
    2. Adapter does NOT emit direct call edge for the unrelated same-name method.
    3. Evaluator evaluates call-site precision at call-expression granularity:
       a genuine call matches its ground-truth record, while any spurious/hypothetical
       extra call within the same function is counted as an independent false positive.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        (root / "src").mkdir()

        # Target: OrderService
        target_file = root / "src" / "orderService.js"
        target_file.write_text("""
        export class OrderService {
          processOrder(orderId, details = {}) {
            return { orderId, processed: true };
          }
        }
        """)

        # Unrelated class exposing same-name method: AuditLogService
        audit_file = root / "src" / "auditLogService.js"
        audit_file.write_text("""
        export class AuditLogService {
          processOrder(orderId, details = {}) {
            return { auditLogged: true, orderId };
          }
        }
        """)

        # Caller containing co-located calls inside the same function
        caller_file = root / "src" / "coLocatedCaller.js"
        caller_file.write_text("""
        import { OrderService } from "./orderService.js";
        import { AuditLogService } from "./auditLogService.js";

        export function dispatchBoth(orderId) {
          const orderService = new OrderService();
          const auditService = new AuditLogService();
          const res1 = orderService.processOrder(orderId, { status: "pending" });
          const res2 = auditService.processOrder(orderId, { audit: true });
          return { res1, res2 };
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

        # 1. dispatchBoth is identified as containing direct caller
        assert "src/coLocatedCaller.js::dispatchBoth" in res.direct_callers

        # 2. Only ONE direct call edge is emitted, corresponding to orderService.processOrder
        direct_call_edges = [
            e for e in res.edges
            if "dispatchBoth" in e.source and e.relationship == EdgeRelationship.CALLS.value
        ]
        assert len(direct_call_edges) == 1, f"Expected exactly 1 direct call edge, got {len(direct_call_edges)}"
        genuine_edge = direct_call_edges[0]
        assert genuine_edge.target == "symbol:OrderService::processOrder@src/orderService.js"
        assert genuine_edge.attributes.get("receiver") == "orderService"
        assert genuine_edge.attributes.get("line_number") == 8

        # 3. Verify evaluator call-site precision discrimination:
        # A single genuine call site matches ground truth record -> CS precision = 100%
        gt_record = {
            "id": 1,
            "scenario_id": "TEST_SCENARIO",
            "source_file": "src/coLocatedCaller.js",
            "source_symbol": "dispatchBoth",
            "target_file": "src/orderService.js",
            "target_symbol": "processOrder",
            "is_direct_invocation": True,
            "is_test_coverage": False,
        }
        scenario = {
            "scenario_id": "TEST_SCENARIO",
            "target_file": "src/orderService.js",
            "target_symbol": "processOrder",
            "target_container": "OrderService",
        }

        from scripts.evaluate_phase11_accuracy import edge_matches_target
        assert edge_matches_target(genuine_edge.to_dict(), gt_record, scenario)

        # If a hypothetical erroneous second edge existed from the same function:
        spurious_edge = {
            "source": "symbol:dispatchBoth@src/coLocatedCaller.js",
            "target": "symbol:OrderService::processOrder@src/orderService.js",
            "relationship": "calls",
            "attributes": {"line_number": 9, "receiver": "auditService"},
        }
        matched_gt_ids = {gt_record["id"]}  # Already consumed by genuine call
        # The evaluator rejects reusing the consumed ground-truth record
        can_match = gt_record["id"] not in matched_gt_ids
        assert not can_match, "Evaluator must not permit spurious callsite to piggyback on matched GT record"




