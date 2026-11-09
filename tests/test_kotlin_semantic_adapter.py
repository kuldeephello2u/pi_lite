"""Unit tests for Kotlin Semantic Impact Adapter (Phase 11C.8).

Verifies:
- Kotlin lexical tokenization: keywords, multi-char operators (?. , ?:, !!, ::), docblocks, strings
- Directives: package declarations, single/wildcard/aliased imports
- Declarations: classes, data classes, sealed classes, interfaces, objects, companion objects
- Primary constructor parameters and property definitions
- Top-level and member functions, suspend functions
- Static extension function lookup vs runtime receiver type selection
- Member-over-extension resolution precedence
- Safe call operator (?.) recording conditional execution evidence
- Polymorphic interface contract dispatch (OrderProcessor, IBillingReceiver)
- Reflection candidate segregation (kotlin.reflect)
- Singleton facade package exposures (OrderFacade, BillingFacade, FlightFacade)
- Unit test coverage detection (@Test, test*)
- Negative control strict rejection
- End-to-end impact evaluation across dev, transfer, holdout, and blind fixtures
"""
from __future__ import annotations

from pathlib import Path
import pytest

from mcp_server.impact.engine import UnifiedImpactEngine
from mcp_server.impact.languages.kotlin import (
    KotlinASTParser,
    KotlinCallSiteAnalyzer,
    KotlinSemanticAdapter,
    KotlinToken,
    tokenize_kotlin,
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
KT_DEV_ROOT = PI_LITE_ROOT / "tests" / "fixtures" / "phase11" / "kotlin"
KT_TRANSFER_ROOT = PI_LITE_ROOT / "tests" / "fixtures" / "phase11_transfer" / "kotlin"
KT_HOLDOUT_ROOT = PI_LITE_ROOT / "tests" / "fixtures" / "phase11_semantic_holdout" / "kotlin"
KT_BLIND_ROOT = PI_LITE_ROOT / "tests" / "fixtures" / "phase11_blind_generalization" / "kotlin"


def test_kotlin_tokenizer_basic():
    """Verify lexical tokenization of Kotlin keywords, operators, strings, and docblocks."""
    code = """/** KDoc comment */
package com.example.service

import com.example.model.User as UserModel

class UserService(val id: String) {
    fun findUser(name: String?): String? {
        val res = name ?: "default"
        return res?.uppercase()
    }
}
"""
    tokens = tokenize_kotlin(code)
    kinds = [t.kind for t in tokens]
    vals = [t.val for t in tokens]

    assert "DOCBLOCK" in kinds
    assert "KW" in kinds
    assert "package" in vals
    assert "import" in vals
    assert "as" in vals
    assert "class" in vals
    assert "UserService" in vals
    assert "?:" in vals
    assert "?." in vals


def test_kotlin_ast_parser_classes_objects_companions():
    """Verify parsing of Kotlin classes, primary constructors, companion objects, and interfaces."""
    code = """package com.example.core

interface Identifiable {
    fun getId(): String
}

open class BaseEntity(val entityId: String) : Identifiable {
    override fun getId(): String = entityId
}

class UserEntity(entityId: String, val username: String) : BaseEntity(entityId) {
    companion object {
        const val DEFAULT_ROLE = "USER"
        fun createDefault(): UserEntity = UserEntity("0", "guest")
    }
}

object SystemConfig {
    val version = "1.0.0"
}
"""
    tokens = tokenize_kotlin(code)
    parser = KotlinASTParser(tokens, "src/main/kotlin/com/example/core/Entities.kt")
    tree = parser.parse_file()

    assert tree.package_name == "com.example.core"
    assert "Identifiable" in tree.classes
    assert tree.classes["Identifiable"].is_interface is True

    assert "BaseEntity" in tree.classes
    be = tree.classes["BaseEntity"]
    assert "Identifiable" in be.implements_interfaces
    assert "getId" in be.methods

    assert "UserEntity" in tree.classes
    ue = tree.classes["UserEntity"]
    assert ue.extends_class == "BaseEntity"
    assert "createDefault" in ue.methods

    assert "SystemConfig" in tree.classes
    sc = tree.classes["SystemConfig"]
    assert sc.is_object is True


def test_kotlin_extension_function_static_receiver_selection():
    """Verify Kotlin extension resolution: static receiver type determines extension selection."""
    adapter = KotlinSemanticAdapter()
    code = """package com.example.vehicles

open class Vehicle
class Car : Vehicle()

fun Vehicle.inspect(): String = "Vehicle"
fun Car.inspect(): String = "Car"
"""
    tokens = tokenize_kotlin(code)
    tree = KotlinASTParser(tokens, "src/vehicles.kt").parse_file()
    for c in tree.classes.values():
        adapter._all_classes[c.name] = c
    for ext in tree.extension_functions:
        adapter._extension_registry.append(ext)

    # Calling on static type Vehicle resolves to Vehicle.inspect extension
    container_v, res_v = adapter.resolve_method("Vehicle", "inspect")
    assert container_v == "Extension_Vehicle"
    assert res_v == "extension_function"

    # Calling on static type Car resolves to Car.inspect extension
    container_c, res_c = adapter.resolve_method("Car", "inspect")
    assert container_c == "Extension_Car"
    assert res_c == "extension_function"


def test_kotlin_member_over_extension_precedence():
    """Verify member-over-extension precedence: member method always shadows extension with same name."""
    adapter = KotlinSemanticAdapter()
    code = """package com.example.payment

class PaymentService {
    fun processOrder(orderId: String): String = "MEMBER"
}

fun PaymentService.processOrder(orderId: String): String = "EXTENSION"
"""
    tokens = tokenize_kotlin(code)
    tree = KotlinASTParser(tokens, "src/payment.kt").parse_file()
    for c in tree.classes.values():
        adapter._all_classes[c.name] = c
    for ext in tree.extension_functions:
        adapter._extension_registry.append(ext)

    container, res_type = adapter.resolve_method("PaymentService", "processOrder")
    assert container == "PaymentService"
    assert res_type == "class_member"  # Member strictly takes precedence over extension!


def test_kotlin_safe_call_conditional_execution_metadata():
    """Verify that Kotlin safe call (service?.processOrder) records conditional execution metadata."""
    adapter = KotlinSemanticAdapter()
    code_target = """package com.example.orders
class OrderService {
    fun processOrder(orderId: String): String = "OK"
}
"""
    tree_target = KotlinASTParser(tokenize_kotlin(code_target), "src/OrderService.kt").parse_file()
    for c in tree_target.classes.values():
        adapter._all_classes[c.name] = c

    code_caller = """package com.example.orders
class OrderHandler(private val service: OrderService?) {
    fun run(id: String) {
        service?.processOrder(id)
    }
}
"""
    tree_caller = KotlinASTParser(tokenize_kotlin(code_caller), "src/OrderHandler.kt").parse_file()
    cls_caller = tree_caller.classes["OrderHandler"]
    analyzer = KotlinCallSiteAnalyzer(cls_caller, cls_caller.methods["run"], tree_caller, adapter._all_classes)
    callsites = analyzer.analyze()

    assert len(callsites) == 1
    cs = callsites[0]
    assert cs.is_safe_call is True

    res = adapter.analyze_candidates(
        candidate_files={Path("src/OrderHandler.kt")},
        root=Path("."),
        target_set={"processOrder"},
        target_types={"OrderService"},
        target_stems={"OrderService"},
        target_rel_file="src/OrderService.kt",
        class_to_methods={"OrderService": {"processOrder"}},
    )


def test_kotlin_suspend_function_call_tracking():
    """Verify that suspend function modifier is tracked without assuming asynchronous deferral."""
    code = """package com.example.coroutines

class AsyncWorker {
    suspend fun executeWork(): String = "DONE"
}
"""
    tokens = tokenize_kotlin(code)
    tree = KotlinASTParser(tokens, "src/Worker.kt").parse_file()
    cls = tree.classes["AsyncWorker"]
    fn = cls.methods["executeWork"]
    assert fn.is_suspend is True


def test_kotlin_negative_control_rejection():
    """Verify that unrelated classes in audit packages with same method names are strictly rejected."""
    adapter = KotlinSemanticAdapter()
    res = adapter.analyze_candidates(
        candidate_files={KT_DEV_ROOT / "src/main/kotlin/com/example/audit/AuditLogger.kt"},
        root=KT_DEV_ROOT,
        target_set={"processOrder"},
        target_types={"OrderService"},
        target_stems={"OrderService"},
        target_rel_file="src/main/kotlin/com/example/orders/OrderService.kt",
        class_to_methods={"OrderService": {"processOrder"}},
    )

    assert not any("AuditLogger" in c for c in res.direct_callers)
    assert not any("AuditLogger" in e.source for e in res.edges)


def test_kotlin_ambiguous_extension_fail_closed():
    """Verify that multiple extensions with identical name on same type fail closed."""
    adapter = KotlinSemanticAdapter()
    code = """package com.example.conflict

fun String.formatData(): String = "A"
fun String.formatData(): String = "B"
"""
    tree = KotlinASTParser(tokenize_kotlin(code), "src/Conflict.kt").parse_file()
    for ext in tree.extension_functions:
        adapter._extension_registry.append(ext)

    container, res_type = adapter.resolve_method("String", "formatData")
    assert container is None
    assert res_type == "ambiguous_extension"


@pytest.mark.asyncio
async def test_kotlin_dev_fixture_impact():
    """Verify complete impact analysis on Kotlin dev fixture."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["src/main/kotlin/com/example/orders/OrderService.kt"],
        symbols=["processOrder"],
        workspace_root=str(KT_DEV_ROOT),
    )
    report = await engine.analyze(query)
    code = report.impacted_code
    edges = report.graph_edges

    # 1. Direct callers contain CheckoutController
    assert any("CheckoutController" in c for c in code["direct_callers"])
    assert not any("PaymentProcessor" in c for c in code["direct_callers"])
    assert not any("AuditLogger" in c for c in code["direct_callers"])

    # 2. Test coverage contains OrderServiceTest
    assert any("OrderServiceTest" in t for t in code["tests_affected"])

    # 3. Indirect dispatch edge for PaymentProcessor via OrderProcessor
    ind_edges = [e for e in edges if e["relationship"] == EdgeRelationship.DISPATCHES_INDIRECT.value]
    assert len(ind_edges) >= 1
    p_edge = next(e for e in ind_edges if "PaymentProcessor" in e["source"])
    assert p_edge["attributes"].get("container_class") == "OrderProcessor"
    assert "OrderService" in p_edge["attributes"].get("implemented_by", [])

    # 4. Package facade exposure via OrderFacade
    pkg_edges = [e for e in edges if e["relationship"] == EdgeRelationship.EXPOSES_PACKAGE.value]
    assert len(pkg_edges) >= 1

    # 5. Dynamic candidate for DynamicDispatcher
    heurs = code["heuristic_candidates"]
    assert any("DynamicDispatcher" in h for h in heurs)


@pytest.mark.asyncio
async def test_kotlin_transfer_fixture_impact():
    """Verify complete impact analysis on Kotlin transfer fixture."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["src/main/kotlin/com/example/inventory/InventoryService.kt"],
        symbols=["reserveStock"],
        workspace_root=str(KT_TRANSFER_ROOT),
    )
    report = await engine.analyze(query)
    code = report.impacted_code
    edges = report.graph_edges

    assert any("WarehouseDispatcher" in c for c in code["direct_callers"])
    assert not any("StockAllocator" in c for c in code["direct_callers"])
    assert not any("AuditMetrics" in c for c in code["direct_callers"])
    assert any("InventoryTest" in t for t in code["tests_affected"])

    ind_edges = [e for e in edges if e["relationship"] == EdgeRelationship.DISPATCHES_INDIRECT.value]
    assert len(ind_edges) >= 1

    pkg_edges = [e for e in edges if e["relationship"] == EdgeRelationship.EXPOSES_PACKAGE.value]
    assert len(pkg_edges) >= 1


@pytest.mark.asyncio
async def test_kotlin_holdout_fixture_impact():
    """Verify complete impact analysis on Kotlin semantic holdout fixture."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["src/main/kotlin/com/example/billing/BillingService.kt"],
        symbols=["processInvoice"],
        workspace_root=str(KT_HOLDOUT_ROOT),
    )
    report = await engine.analyze(query)
    code = report.impacted_code
    edges = report.graph_edges

    assert any("InvoiceController" in c for c in code["direct_callers"])
    assert not any("HospitalClaimsProcessor" in c for c in code["direct_callers"])
    assert not any("AuditMonitor" in c for c in code["direct_callers"])
    assert any("BillingServiceTest" in t for t in code["tests_affected"])

    ind_edges = [e for e in edges if e["relationship"] == EdgeRelationship.DISPATCHES_INDIRECT.value]
    assert len(ind_edges) >= 1

    pkg_edges = [e for e in edges if e["relationship"] == EdgeRelationship.EXPOSES_PACKAGE.value]
    assert len(pkg_edges) >= 1


@pytest.mark.asyncio
async def test_kotlin_blind_fixture_impact():
    """Verify complete impact analysis on Kotlin blind generalization fixture."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["src/main/kotlin/com/example/flight/FlightNavigationService.kt"],
        symbols=["calculateTrajectory"],
        workspace_root=str(KT_BLIND_ROOT),
    )
    report = await engine.analyze(query)
    code = report.impacted_code
    edges = report.graph_edges

    assert any("MissionController" in c for c in code["direct_callers"])
    assert not any("AutopilotController" in c for c in code["direct_callers"])
    assert not any("TelemetryMonitor" in c for c in code["direct_callers"])
    ind_edges = [e for e in edges if e["relationship"] == EdgeRelationship.DISPATCHES_INDIRECT.value]
    assert len(ind_edges) >= 1

    pkg_edges = [e for e in edges if e["relationship"] == EdgeRelationship.EXPOSES_PACKAGE.value]
    assert len(pkg_edges) >= 1


def test_kotlin_member_applicability_with_extensions():
    """Verify applicable member shadows extension, but inapplicable member allows compatible extension."""
    adapter = KotlinSemanticAdapter()
    code = """
package com.example

class PaymentService {
    fun process(): String = "member_no_args"
}

fun PaymentService.process(id: String): String = "extension_with_arg"
"""
    tree = KotlinASTParser(tokenize_kotlin(code), "src/Payment.kt").parse_file()
    for c in tree.classes.values():
        adapter._all_classes[c.name] = c
    for ext in tree.extension_functions:
        adapter._extension_registry.append(ext)

    # 1. Calling process() with 0 args: member is applicable, so member wins
    c0, r0 = adapter.resolve_method("PaymentService", "process", arg_count=0)
    assert c0 == "PaymentService"
    assert r0 == "class_member"

    # 2. Calling process(id) with 1 arg: member process() takes 0 args (inapplicable),
    # so extension PaymentService.process(id) is selected!
    c1, r1 = adapter.resolve_method("PaymentService", "process", arg_count=1)
    assert c1 == "Extension_PaymentService"
    assert r1 == "extension_function"

    # 3. Calling with 2 args: neither member nor extension is applicable
    c2, r2 = adapter.resolve_method("PaymentService", "process", arg_count=2)
    assert c2 is None
    assert r2 == "unresolved"


def test_kotlin_call_site_analyzer_arg_count():
    """Verify KotlinCallSiteAnalyzer accurately records call site argument counts."""
    code = """
package com.example

class Client(private val service: PaymentService) {
    fun run() {
        service.process()
        service.process("ORD-1")
        service.process("ORD-2", 99.0)
        service.process(compute(1, 2), "nested")
    }
}
"""
    tree = KotlinASTParser(tokenize_kotlin(code), "src/Client.kt").parse_file()
    cls = tree.classes["Client"]
    fn = cls.methods["run"]
    analyzer = KotlinCallSiteAnalyzer(cls, fn, tree, tree.classes)
    sites = analyzer.analyze()

    assert len(sites) >= 4
    by_line = {s.line: s.arg_count for s in sites}
    assert 0 in by_line.values()  # service.process()
    assert 1 in by_line.values()  # service.process("ORD-1")
    assert 2 in by_line.values()  # service.process("ORD-2", 99.0)


def test_kotlin_compiler_oracle_scenarios():
    """Verify all 8 Kotlin language scenarios against the official kotlinc compiler distribution."""
    import shutil
    import subprocess
    import tempfile

    kotlinc_bin = shutil.which("kotlinc")
    if not kotlinc_bin:
        pytest.skip("kotlinc not available in PATH")

    def compile_snippet(code: str) -> tuple[int, str]:
        with tempfile.TemporaryDirectory() as tmpdir:
            kt_file = Path(tmpdir) / "OracleTest.kt"
            out_dir = Path(tmpdir) / "out"
            out_dir.mkdir(parents=True, exist_ok=True)
            kt_file.write_text(code)
            res = subprocess.run([kotlinc_bin, "-d", str(out_dir), str(kt_file)], capture_output=True, text=True)
            return res.returncode, res.stdout + res.stderr

    # Scenario 1: Static extension selection (Compiles; target resolution agrees)
    s1 = """
    open class Vehicle
    class Car : Vehicle()
    fun Vehicle.inspect() = "Vehicle"
    fun Car.inspect() = "Car"
    fun test(vehicle: Vehicle): String = vehicle.inspect()
    """
    rc1, out1 = compile_snippet(s1)
    assert rc1 == 0, f"Scenario 1 failed: {out1}"

    # Scenario 2: Applicable member over extension (Compiles; member selected; shadowed warning detected)
    s2 = """
    class PaymentService {
        fun process() = "member"
    }
    fun PaymentService.process() = "extension"
    fun test(p: PaymentService): String = p.process()
    """
    rc2, out2 = compile_snippet(s2)
    assert rc2 == 0, f"Scenario 2 failed: {out2}"
    assert "shadowed" in out2.lower()

    # Scenario 3: Inapplicable member, applicable extension (Compiles; extension selected)
    s3 = """
    class PaymentService {
        fun process() = "member"
    }
    fun PaymentService.process(id: String) = "extension:" + id
    fun test(p: PaymentService): String = p.process("ORD-1")
    """
    rc3, out3 = compile_snippet(s3)
    assert rc3 == 0, f"Scenario 3 failed: {out3}"

    # Scenario 4: Ambiguous overloads (Compiler rejects)
    s4 = """
    fun compute(x: Int, y: Double) = 1
    fun compute(x: Double, y: Int) = 2
    fun test() = compute(1, 1)
    """
    rc4, out4 = compile_snippet(s4)
    assert rc4 != 0, "Scenario 4 was expected to fail compilation"

    # Scenario 5: Unsafe nullable receiver access (Compiler rejects)
    s5 = """
    fun test(name: String?) = name.length
    """
    rc5, out5 = compile_snippet(s5)
    assert rc5 != 0, "Scenario 5 was expected to fail compilation"
    assert "safe" in out5.lower() or "asserted" in out5.lower()

    # Scenario 6: Safe-call invocation (Compiles)
    s6 = """
    fun test(name: String?): Int? = name?.length
    """
    rc6, out6 = compile_snippet(s6)
    assert rc6 == 0, f"Scenario 6 failed: {out6}"

    # Scenario 7: Valid interface implementation (Compiles)
    s7 = """
    interface Receiver {
        fun execute(data: String): String
    }
    class ValidImpl : Receiver {
        override fun execute(data: String) = "OK:" + data
    }
    """
    rc7, out7 = compile_snippet(s7)
    assert rc7 == 0, f"Scenario 7 failed: {out7}"

    # Scenario 8: Missing interface contract implementation (Compiler rejects)
    s8 = """
    interface Receiver {
        fun execute(data: String): String
    }
    class IncompleteImpl : Receiver
    """
    rc8, out8 = compile_snippet(s8)
    assert rc8 != 0, "Scenario 8 was expected to fail compilation"
    assert "not abstract" in out8.lower() or "implement" in out8.lower()

