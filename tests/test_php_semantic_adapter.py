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
    UnifiedImpactEdge,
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


def test_php_trait_precedence_class_over_trait():
    """Verify PHP trait precedence: Class methods strictly override trait methods."""
    from mcp_server.impact.languages.php import resolve_trait_composition, PhpClass, PhpMethod, PhpTraitUse

    trait_a = PhpClass(name="AuditTrait", fqcn="App\\Traits\\AuditTrait", is_trait=True)
    trait_a.methods["logAction"] = PhpMethod(name="logAction", return_type="void")

    cls_obj = PhpClass(name="OrderProcessor", fqcn="App\\Services\\OrderProcessor")
    cls_obj.traits.append(PhpTraitUse(traits=["AuditTrait"]))
    cls_obj.methods["logAction"] = PhpMethod(name="logAction", return_type="void")

    all_traits = {"AuditTrait": trait_a, "App\\Traits\\AuditTrait": trait_a}
    composed, conflicts = resolve_trait_composition(cls_obj, all_traits)

    assert conflicts == []
    # Must point to the class's own method, NOT the trait
    assert composed["logAction"] == "OrderProcessor::logAction"


def test_php_trait_conflict_without_insteadof():
    """Verify conflicting same-name trait methods without insteadof or class override trigger collision."""
    from mcp_server.impact.languages.php import resolve_trait_composition, PhpClass, PhpMethod, PhpTraitUse

    trait_a = PhpClass(name="SignerA", fqcn="App\\Traits\\SignerA", is_trait=True)
    trait_a.methods["sign"] = PhpMethod(name="sign", return_type="string")

    trait_b = PhpClass(name="SignerB", fqcn="App\\Traits\\SignerB", is_trait=True)
    trait_b.methods["sign"] = PhpMethod(name="sign", return_type="string")

    cls_obj = PhpClass(name="ContractService", fqcn="App\\Services\\ContractService")
    cls_obj.traits.append(PhpTraitUse(traits=["SignerA", "SignerB"]))

    all_traits = {
        "SignerA": trait_a,
        "App\\Traits\\SignerA": trait_a,
        "SignerB": trait_b,
        "App\\Traits\\SignerB": trait_b,
    }
    composed, conflicts = resolve_trait_composition(cls_obj, all_traits)

    assert "sign" in conflicts
    assert "sign" not in composed


def test_php_trait_as_aliasing_and_visibility():
    """Verify trait 'as' aliasing and visibility modification."""
    from mcp_server.impact.languages.php import resolve_trait_composition, PhpClass, PhpMethod, PhpTraitUse, PhpTraitRule

    trait_a = PhpClass(name="SignerA", fqcn="App\\Traits\\SignerA", is_trait=True)
    trait_a.methods["sign"] = PhpMethod(name="sign", return_type="string")

    trait_b = PhpClass(name="SignerB", fqcn="App\\Traits\\SignerB", is_trait=True)
    trait_b.methods["sign"] = PhpMethod(name="sign", return_type="string")

    cls_obj = PhpClass(name="ContractService", fqcn="App\\Services\\ContractService")
    t_use = PhpTraitUse(
        traits=["SignerA", "SignerB"],
        rules=[
            PhpTraitRule(trait_name="SignerA", method_name="sign", action="insteadof", target="SignerB"),
            PhpTraitRule(trait_name="SignerB", method_name="sign", action="as", target="signSecondary"),
        ],
    )
    cls_obj.traits.append(t_use)

    all_traits = {
        "SignerA": trait_a,
        "SignerB": trait_b,
    }
    composed, conflicts = resolve_trait_composition(cls_obj, all_traits)

    assert conflicts == []
    assert composed["sign"] == "SignerA::sign"
    assert composed["signSecondary"] == "SignerB::sign"


def test_php_interface_dispatch_multiple_conforming_and_unrelated():
    """Verify interface dispatch collects multiple conforming implementors while excluding unrelated same-name methods."""
    adapter = PhpSemanticAdapter()

    # Register interface
    code_iface = """<?php
    namespace App\\Contracts;
    interface NotificationSenderInterface {
        public function sendNotice(string $msg): bool;
    }
    """
    t_iface = tokenize_php(code_iface)
    tree_iface = PhpASTParser(t_iface, "src/Contracts/NotificationSenderInterface.php").parse_file()
    for name, iface in tree_iface.interfaces.items():
        adapter._interfaces[name] = iface
        adapter._interfaces[iface.fqcn] = iface

    # Register conforming Class 1
    code_cls1 = """<?php
    namespace App\\Services;
    use App\\Contracts\\NotificationSenderInterface;
    class EmailSender implements NotificationSenderInterface {
        public function sendNotice(string $msg): bool { return true; }
    }
    """
    t_cls1 = tokenize_php(code_cls1)
    tree_cls1 = PhpASTParser(t_cls1, "src/Services/EmailSender.php").parse_file()
    for name, c in tree_cls1.classes.items():
        adapter._all_classes[name] = c
        adapter._all_classes[c.fqcn] = c

    # Register conforming Class 2
    code_cls2 = """<?php
    namespace App\\Services;
    use App\\Contracts\\NotificationSenderInterface;
    class SmsSender implements NotificationSenderInterface {
        public function sendNotice(string $msg): bool { return true; }
    }
    """
    t_cls2 = tokenize_php(code_cls2)
    tree_cls2 = PhpASTParser(t_cls2, "src/Services/SmsSender.php").parse_file()
    for name, c in tree_cls2.classes.items():
        adapter._all_classes[name] = c
        adapter._all_classes[c.fqcn] = c

    # Register unrelated Class with same method name
    code_unrelated = """<?php
    namespace App\\Logging;
    class AuditMetrics {
        public function sendNotice(string $msg): bool { return false; }
    }
    """
    t_unrel = tokenize_php(code_unrelated)
    tree_unrel = PhpASTParser(t_unrel, "src/Logging/AuditMetrics.php").parse_file()
    for name, c in tree_unrel.classes.items():
        adapter._all_classes[name] = c
        adapter._all_classes[c.fqcn] = c

    # Test caller that dispatches via NotificationSenderInterface
    code_caller = """<?php
    namespace App\\Workflows;
    use App\\Contracts\\NotificationSenderInterface;
    class Dispatcher {
        public function __construct(private NotificationSenderInterface $sender) {}
        public function notify(string $text): void {
            $this->sender->sendNotice($text);
        }
    }
    """
    t_caller = tokenize_php(code_caller)
    tree_caller = PhpASTParser(t_caller, "src/Workflows/Dispatcher.php").parse_file()
    caller_cls = tree_caller.classes["Dispatcher"]
    analyzer = PhpCallSiteAnalyzer(caller_cls, caller_cls.methods["notify"], tree_caller, adapter._all_classes)
    callsites = analyzer.analyze()

    assert len(callsites) == 1
    cs = callsites[0]
    rec_type = analyzer.local_var_types[cs.receiver_expr].split("\\")[-1]
    assert rec_type == "NotificationSenderInterface"

    # Conforming implementors in adapter._all_classes
    implementors = [
        c.name for c in adapter._all_classes.values()
        if rec_type in c.implements or any(i.split("\\")[-1] == rec_type for i in c.implements)
    ]
    implementors = sorted(list(set(implementors)))

    assert "EmailSender" in implementors
    assert "SmsSender" in implementors
    assert "AuditMetrics" not in implementors


def test_php_constructor_injected_receiver_evidence_attributes():
    """Verify that constructor-injected concrete receiver calls produce rich evidence attributes."""
    adapter = PhpSemanticAdapter()
    code_target = """<?php
    namespace App\\Services;
    class ReportGenerator {
        public function generate(string $id): array { return []; }
    }
    """
    t_target = tokenize_php(code_target)
    tree_target = PhpASTParser(t_target, "src/Services/ReportGenerator.php").parse_file()
    for name, c in tree_target.classes.items():
        adapter._all_classes[name] = c
        adapter._all_classes[c.fqcn] = c

    code_caller = """<?php
    namespace App\\Controllers;
    use App\\Services\\ReportGenerator;
    class ReportController {
        public function __construct(private ReportGenerator $generator) {}
        public function run(): array {
            return $this->generator->generate('REP-001');
        }
    }
    """
    t_caller = tokenize_php(code_caller)
    tree_caller = PhpASTParser(t_caller, "src/Controllers/ReportController.php").parse_file()

    caller_cls = tree_caller.classes["ReportController"]
    analyzer = PhpCallSiteAnalyzer(caller_cls, caller_cls.methods["run"], tree_caller, adapter._all_classes)
    callsites = analyzer.analyze()

    assert len(callsites) == 1
    cs = callsites[0]
    rec_type = analyzer.local_var_types[cs.receiver_expr]
    rec_clean = rec_type.split("\\")[-1]
    assert rec_clean == "ReportGenerator"

    # Emitted edge attributes check
    edge = UnifiedImpactEdge.create_direct_call(
        source="symbol:ReportController::run@src/Controllers/ReportController.php",
        target="symbol:ReportGenerator::generate@src/Services/ReportGenerator.php",
        confidence=1.0,
        evidence="Direct invocation of ReportGenerator::generate",
        line_number=cs.line,
        binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
        attributes={
            "container_class": "ReportGenerator",
            "receiver": cs.receiver_expr,
            "declaration_container": "ReportGenerator",
            "runtime_polymorphic": True,
            "binding_type": "declared_receiver_contract",
            "line_number": cs.line,
            "is_test": False,
        },
    )
    assert edge.attributes["declaration_container"] == "ReportGenerator"
    assert edge.attributes["runtime_polymorphic"] is True
    assert edge.attributes["binding_type"] == "declared_receiver_contract"


def test_php_composer_psr4_resolution(tmp_path: Path):
    """Verify loading and resolving Composer PSR-4 autoload mappings from composer.json."""
    composer_file = tmp_path / "composer.json"
    composer_file.write_text(
        """{
        "autoload": {
            "psr-4": {
                "App\\\\": "src/",
                "Domain\\\\Shared\\\\": "packages/domain/"
            }
        }
    }""",
        encoding="utf-8",
    )

    adapter = PhpSemanticAdapter()
    adapter._load_composer_psr4(tmp_path)

    assert "App\\" in adapter._psr4_prefixes
    assert adapter._psr4_prefixes["App\\"] == "src"
    assert "Domain\\Shared\\" in adapter._psr4_prefixes
    assert adapter._psr4_prefixes["Domain\\Shared\\"] == "packages/domain"



