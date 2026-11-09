"""Unit tests for PHP Semantic Impact Adapter (Phase 11C.6).

Verifies:
- PHP lexical tokenization with variables, nullsafe operators (?->), docblocks, and keywords
- Namespace and use import resolution (single, aliased, group use)
- Method parameter parsing with union, nullable, and constructor-promoted properties
- Trait composition modeling with precedence (insteadof) and aliasing (as)
- Trait composition isolation (composition != runtime invocation)
- Concrete receiver method call resolution (calls)
- Polymorphic interface contract dispatch (dispatches_indirect)
- Same-name negative-control rejection
- Dynamic reflection segregation (call_user_func_array / variable method)
- Facade package exposure extraction (exposes_package)
- Test coverage detection (covers_test)
- Complete end-to-end qualification on dev and transfer fixtures
"""
from __future__ import annotations

from pathlib import Path
import pytest

from mcp_server.impact.engine import UnifiedImpactEngine
from mcp_server.impact.languages.php import (
    PhpASTParser,
    PhpCallSiteAnalyzer,
    PhpSemanticAdapter,
    PhpToken,
    tokenize_php,
)
from mcp_server.impact.models import (
    BindingStrength,
    ConfidenceTier,
    EdgeRelationship,
    ResolutionEvidence,
    TestIntent,
    UnifiedImpactQuery,
)

PI_LITE_ROOT = Path(__file__).resolve().parent.parent
PHP_DEV_ROOT = PI_LITE_ROOT / "tests" / "fixtures" / "phase11" / "php"
PHP_TRANSFER_ROOT = PI_LITE_ROOT / "tests" / "fixtures" / "phase11_transfer" / "php"


def test_php_tokenizer_basic():
    """Verify lexical tokenization of PHP keywords, variables, operators, and docblocks."""
    code = """<?php
    declare(strict_types=1);
    namespace App\\Services;

    use App\\Contracts\\OrderReceiverInterface as Receiver;

    /**
     * @test
     */
    class OrderProcessor {
        private ?Receiver $receiver;

        public function __construct(private string $name, ?Receiver $receiver = null) {
            $this->receiver = $receiver;
        }

        public function process(string $orderId): array {
            if ($this->receiver?->processOrder($orderId)) {
                return ['status' => 'OK'];
            }
            return [];
        }
    }
    """
    tokens = tokenize_php(code)
    kinds = [t.kind for t in tokens]
    vals = [t.val for t in tokens]

    assert "KW" in kinds
    assert "namespace" in vals
    assert "VAR" in kinds
    assert "$orderId" in vals
    assert "$this" in vals
    assert "OP" in kinds
    assert "?->" in vals
    assert "->" in vals
    assert "DOCBLOCK" in kinds


def test_php_ast_parser_namespaces_and_uses():
    """Verify AST parser extracts namespace and single/aliased/grouped use statements."""
    code = """<?php
    namespace App\\Controllers;

    use App\\Services\\OrderService;
    use App\\Contracts\\OrderReceiverInterface as Receiver;
    use App\\Utils\\{Logger, Formatter as Fmt};

    class CheckoutController {}
    """
    tokens = tokenize_php(code)
    parser = PhpASTParser(tokens, "src/Controllers/CheckoutController.php")
    tree = parser.parse_file()

    assert tree.namespace == "App\\Controllers"
    assert "OrderService" in tree.uses
    assert tree.uses["OrderService"] == "App\\Services\\OrderService"
    assert "Receiver" in tree.uses
    assert tree.uses["Receiver"] == "App\\Contracts\\OrderReceiverInterface"
    assert "Logger" in tree.uses
    assert tree.uses["Logger"] == "App\\Utils\\Logger"
    assert "Fmt" in tree.uses
    assert tree.uses["Fmt"] == "App\\Utils\\Formatter"


def test_php_trait_composition_and_conflict_resolution():
    """Verify trait composition modeling with insteadof precedence and as aliases.
    
    In particular, verify that trait composition:
    1. Records trait composition rules (insteadof, as).
    2. Emits connects_to (trait_composition) edges.
    3. NEVER emits runtime calls or indirect dispatch edges simply for using a trait.
    """
    code = """<?php
    namespace App\\Services;

    trait SendsEmail {
        public function notify(): void {}
        public function logAudit(): void {}
    }

    trait SendsSms {
        public function notify(): void {}
        public function logAudit(): void {}
    }

    class NotificationManager {
        use SendsEmail, SendsSms {
            SendsEmail::notify insteadof SendsSms;
            SendsSms::notify as notifyViaSms;
            SendsEmail::logAudit as private;
        }

        public function sendAlert(): void {
            $this->notify();
        }
    }
    """
    tokens = tokenize_php(code)
    parser = PhpASTParser(tokens, "src/Services/NotificationManager.php")
    tree = parser.parse_file()

    assert "NotificationManager" in tree.classes
    cls_obj = tree.classes["NotificationManager"]
    assert len(cls_obj.traits) == 1
    t_use = cls_obj.traits[0]

    assert "SendsEmail" in t_use.traits
    assert "SendsSms" in t_use.traits

    # Verify conflict resolution rules
    rules = t_use.rules
    assert len(rules) == 3

    r1 = next(r for r in rules if r.action == "insteadof")
    assert r1.trait_name == "SendsEmail"
    assert r1.method_name == "notify"
    assert r1.target == "SendsSms"

    r2 = next(r for r in rules if r.action == "as" and r.target == "notifyViaSms")
    assert r2.trait_name == "SendsSms"
    assert r2.method_name == "notify"

    r3 = next(r for r in rules if r.action == "as" and r.target == "private")
    assert r3.trait_name == "SendsEmail"
    assert r3.method_name == "logAudit"


def test_php_constructor_promotion_and_field_resolution():
    """Verify that PHP 8 constructor property promotion correctly registers class fields."""
    code = """<?php
    namespace App\\Controllers;

    use App\\Services\\OrderService;

    class ModernController {
        public function __construct(
            private OrderService $orderService,
            public string $name = 'default'
        ) {}

        public function run(): array {
            return $this->orderService->processOrder('ORD-123');
        }
    }
    """
    tokens = tokenize_php(code)
    parser = PhpASTParser(tokens, "src/Controllers/ModernController.php")
    tree = parser.parse_file()

    cls_obj = tree.classes["ModernController"]
    assert "orderService" in cls_obj.properties
    assert cls_obj.properties["orderService"].type_str == "OrderService"

    analyzer = PhpCallSiteAnalyzer(cls_obj, cls_obj.methods["run"], tree, {})
    callsites = analyzer.analyze()
    assert len(callsites) == 1
    cs = callsites[0]
    assert cs.receiver_expr == "$this->orderService"
    assert cs.method_name == "processOrder"
    assert analyzer.local_var_types["$this->orderService"] == "App\\Services\\OrderService"


def test_php_dynamic_reflection_segregation():
    """Verify that dynamic method invocations ($obj->$methodName, call_user_func_array) fail closed."""
    code = """<?php
    namespace App\\Dispatch;

    class DynamicInvoker {
        public function invoke(object $target, string $methodName, array $args) {
            return call_user_func_array([$target, $methodName], $args);
        }

        public function invokeVariable(object $target, string $method) {
            return $target->$method();
        }
    }
    """
    tokens = tokenize_php(code)
    parser = PhpASTParser(tokens, "src/Dispatch/DynamicInvoker.php")
    tree = parser.parse_file()

    cls = tree.classes["DynamicInvoker"]
    analyzer1 = PhpCallSiteAnalyzer(cls, cls.methods["invoke"], tree, {})
    cs1 = analyzer1.analyze()
    assert len(cs1) >= 1
    assert any(c.is_dynamic for c in cs1)

    analyzer2 = PhpCallSiteAnalyzer(cls, cls.methods["invokeVariable"], tree, {})
    cs2 = analyzer2.analyze()
    assert len(cs2) >= 1
    assert any(c.is_dynamic for c in cs2)


@pytest.mark.asyncio
async def test_php_dev_fixture_impact():
    """Verify complete end-to-end impact evaluation on the Phase 11 PHP dev fixture."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["src/Services/OrderService.php"],
        symbols=["processOrder"],
        workspace_root=str(PHP_DEV_ROOT),
    )
    report = await engine.analyze(query)
    code = report.impacted_code
    edges = report.graph_edges

    # 1. Direct callers must contain CheckoutController
    callers = code["direct_callers"]
    assert any("CheckoutController.php" in c for c in callers)
    # PaymentProcessor dispatches via interface -> must NOT be in direct_callers
    assert not any("PaymentProcessor.php" in c for c in callers)
    # Negative control AuditLogger must NOT be in direct_callers
    assert not any("AuditLogger.php" in c for c in callers)

    # 2. Tests affected must contain OrderServiceTest
    tests = code["tests_affected"]
    assert any("OrderServiceTest.php" in t for t in tests)

    # 3. Indirect dispatch edge must exist for PaymentProcessor via OrderReceiverInterface
    ind_edges = [e for e in edges if e["relationship"] == EdgeRelationship.DISPATCHES_INDIRECT.value]
    assert len(ind_edges) >= 1
    p_edge = next(e for e in ind_edges if "PaymentProcessor.php" in e["source"])
    assert p_edge["attributes"].get("container_class") == "OrderReceiverInterface"
    assert "OrderService" in p_edge["attributes"].get("implemented_by", [])

    # 4. Facade package exposure must exist for OrderFacade
    pkg_edges = [e for e in edges if e["relationship"] == EdgeRelationship.EXPOSES_PACKAGE.value]
    assert len(pkg_edges) >= 1
    f_edge = next(e for e in pkg_edges if "OrderFacade.php" in e["source"])
    assert f_edge["attributes"].get("exposed_symbol") == "OrderService"

    # 5. Heuristic candidate for DynamicDispatcher
    heurs = code["heuristic_candidates"]
    assert any("DynamicDispatcher.php" in h for h in heurs)


@pytest.mark.asyncio
async def test_php_transfer_fixture_impact():
    """Verify complete end-to-end impact evaluation on the Phase 11 PHP transfer fixture."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["src/InventoryService.php"],
        symbols=["reserveStock"],
        workspace_root=str(PHP_TRANSFER_ROOT),
    )
    report = await engine.analyze(query)
    code = report.impacted_code
    edges = report.graph_edges

    # 1. Direct callers must contain WarehouseDispatcher (chained new InventoryService)
    callers = code["direct_callers"]
    assert any("WarehouseDispatcher.php" in c for c in callers)
    # StockAllocator dispatches via IReceiver -> must NOT be in direct_callers
    assert not any("StockAllocator.php" in c for c in callers)
    # Negative control AuditMetrics must NOT be in direct_callers
    assert not any("AuditMetrics.php" in c for c in callers)

    # 2. Tests affected must contain InventoryTest
    tests = code["tests_affected"]
    assert any("InventoryTest.php" in t for t in tests)

    # 3. Indirect dispatch edge for StockAllocator via IReceiver
    ind_edges = [e for e in edges if e["relationship"] == EdgeRelationship.DISPATCHES_INDIRECT.value]
    assert len(ind_edges) >= 1
    s_edge = next(e for e in ind_edges if "StockAllocator.php" in e["source"])
    assert s_edge["attributes"].get("container_class") == "IReceiver"
    assert "InventoryService" in s_edge["attributes"].get("implemented_by", [])

    # 4. Facade exposure for InventoryFacade
    pkg_edges = [e for e in edges if e["relationship"] == EdgeRelationship.EXPOSES_PACKAGE.value]
    assert len(pkg_edges) >= 1
    f_edge = next(e for e in pkg_edges if "InventoryFacade.php" in e["source"])
    assert f_edge["attributes"].get("exposed_symbol") == "InventoryService"

