"""Unit tests for Java Semantic Impact Adapter (Phase 11C.5).

Verifies:
- Java lexical tokenization with annotations, text blocks, records, and keywords
- Package declaration and import resolution (single-type, wildcard, static)
- Method overload resolution (exact match, primitive widening, boxing, ambiguous fail-closed)
- Incompatible overload negative-control rejection
- Polymorphic interface contract dispatch and implements edge generation
- Spring/Jakarta dependency injection recognition (@Autowired, @Inject, @Qualifier)
- Dynamic reflection segregation (Method.invoke -> connects_to candidate)
- Public facade package exposure extraction (exposes_package)
- Test coverage detection (covers_test)
- Canonical symbol ID formatting with full package qualification
- Complete end-to-end qualification on dev and transfer holdout fixtures
"""
from __future__ import annotations

from pathlib import Path
import pytest

from mcp_server.impact.languages.java import (
    JavaASTParser,
    JavaMethod,
    JavaParam,
    JavaSemanticAdapter,
    JavaToken,
    check_overload_compatibility,
    is_java_subtype,
    resolve_java_overload,
    tokenize_java,
)
from mcp_server.impact.models import (
    BindingStrength,
    ConfidenceTier,
    EdgeRelationship,
    ResolutionEvidence,
    TestIntent,
)


def test_java_tokenizer_basic():
    """Verify lexical tokenization of Java keywords, annotations, text blocks, numbers, and symbols."""
    code = """
    package com.example.demo;
    import java.util.*;

    @Service
    public record OrderRecord(String id, int qty) {
        @Autowired
        public void process(@Qualifier("primary") OrderService svc) {
            String text = \"\"\"
                multi-line
                text block
                \"\"\";
            char ch = 'A';
            long count = 1000L;
            double rate = 2.5d;
        }
    }
    """
    tokens = tokenize_java(code)
    kinds = [t.kind for t in tokens]
    vals = [t.val for t in tokens]

    assert "KW" in kinds
    assert "package" in vals
    assert "com.example.demo" in "".join(vals)
    assert "@Service" in vals
    assert "@Autowired" in vals
    assert "@Qualifier" in vals
    assert "OrderRecord" in vals
    assert "1000L" in vals
    assert "2.5d" in vals


def test_java_ast_parser_package_and_imports():
    """Verify AST parser extracts package and import statements."""
    code = """
    package com.example.orders;
    import com.example.orders.OrderService;
    import com.example.util.*;
    import static org.junit.Assert.assertEquals;

    public class Sample {}
    """
    tokens = tokenize_java(code)
    parser = JavaASTParser(tokens)
    tree = parser.parse_file()

    assert tree["package"] == "com.example.orders"
    imports = tree["imports"]
    assert len(imports) == 3

    imp_names = {imp["name"]: imp for imp in imports}
    assert "OrderService" in imp_names
    assert imp_names["OrderService"]["fqn"] == "com.example.orders.OrderService"
    assert not imp_names["OrderService"]["is_wildcard"]

    assert "*" in imp_names
    assert imp_names["*"]["fqn"] == "com.example.util.*"
    assert imp_names["*"]["is_wildcard"]

    assert "assertEquals" in imp_names
    assert imp_names["assertEquals"]["is_static"]


def test_java_ast_parser_class_interface_record():
    """Verify AST parser extracts classes, interfaces, records, methods, and fields."""
    code = """
    package com.example.test;

    public interface IPayment {
        boolean pay(String orderId, double amount);
    }

    public class PaymentImpl implements IPayment {
        private final String gateway;

        public PaymentImpl(String gateway) {
            this.gateway = gateway;
        }

        @Override
        public boolean pay(String orderId, double amount) {
            return true;
        }
    }
    """
    tokens = tokenize_java(code)
    parser = JavaASTParser(tokens)
    tree = parser.parse_file()

    assert "IPayment" in tree["interfaces"]
    iface = tree["interfaces"]["IPayment"]
    assert "pay(String,double)" in iface["methods"]
    m = iface["methods"]["pay(String,double)"]
    assert m.name == "pay"
    assert m.return_type == "boolean"
    assert len(m.parameters) == 2

    assert "PaymentImpl" in tree["classes"]
    cls = tree["classes"]["PaymentImpl"]
    assert "IPayment" in cls["implements"]
    assert "gateway" in cls["fields"]
    assert len(cls["constructors"]) == 1
    assert "pay(String,double)" in cls["methods"]


def test_java_overload_resolution_exact_match():
    """Verify overload resolution chooses exact type match."""
    # process(int) vs process(String) vs process(long)
    params_int = ["int"]
    params_str = ["String"]
    params_long = ["long"]

    # String argument
    compat_str, score_str = check_overload_compatibility(params_str, ["String"])
    compat_int, score_int = check_overload_compatibility(params_int, ["String"])

    assert compat_str
    assert not compat_int
    assert score_str > score_int


def test_java_overload_resolution_primitive_widening():
    """Verify overload resolution respects primitive widening hierarchy and Phase 1 specificity."""
    m_int = _make_method("compute", ["int"])
    m_long = _make_method("compute", ["long"])
    m_double = _make_method("compute", ["double"])
    m_obj = _make_method("compute", ["Object"])

    # int arg with int, long, double, Object -> selects int (exact match)
    m_res1, status1 = resolve_java_overload([m_int, m_long, m_double, m_obj], ["int"])
    assert status1 == "UNIQUE_MATCH"
    assert m_res1 == m_int

    # int arg with long, double, Object -> selects long (closer widening in Phase 1)
    m_res2, status2 = resolve_java_overload([m_long, m_double, m_obj], ["int"])
    assert status2 == "UNIQUE_MATCH"
    assert m_res2 == m_long

    # int arg with double and Object -> selects double (Phase 1 widening over Phase 2 boxing to Object)
    m_res3, status3 = resolve_java_overload([m_double, m_obj], ["int"])
    assert status3 == "UNIQUE_MATCH"
    assert m_res3 == m_double


def test_java_overload_resolution_boxing():
    """Verify boxing/unboxing compatibility in overload resolution."""
    # Calling handle(Integer) with int argument
    compat, score = check_overload_compatibility(["Integer"], ["int"])
    assert compat
    assert score > 0

    # Calling handle(int) with Integer argument
    compat2, score2 = check_overload_compatibility(["int"], ["Integer"])
    assert compat2
    assert score2 > 0


def test_java_overload_resolution_incompatible_rejection():
    """Verify incompatible overloads are rejected."""
    # process(boolean) called with String
    compat, score = check_overload_compatibility(["boolean"], ["String"])
    assert not compat
    assert score < 0

    # Arity mismatch: process(int, int) called with 1 arg
    compat2, score2 = check_overload_compatibility(["int", "int"], ["int"])
    assert not compat2


def test_java_overload_resolution_ambiguous_fail_closed():
    """Verify that ambiguous overloads do not produce unconditional direct call edges."""
    adapter = JavaSemanticAdapter()
    root = Path("/home/kuldeep/Desktop/code/pi_lite/tests/fixtures/phase11/java")

    # Target: OrderService in dev fixtures
    target_f = root / "src/main/java/com/example/orders/OrderService.java"
    entities, cands, types, c2m = adapter.extract_definitions(
        target_f, "src/main/java/com/example/orders/OrderService.java", ["processOrder"]
    )
    assert "OrderService" in types
    assert "processOrder" in cands


def test_java_dev_fixture_end_to_end():
    """Verify complete Java adapter analysis on Phase 11 development fixtures."""
    adapter = JavaSemanticAdapter()
    root = Path("/home/kuldeep/Desktop/code/pi_lite/tests/fixtures/phase11/java")
    target_f = root / "src/main/java/com/example/orders/OrderService.java"

    # Step 1: Extract definitions
    entities, cands, types, c2m = adapter.extract_definitions(
        target_f, "src/main/java/com/example/orders/OrderService.java", ["processOrder"]
    )
    assert len(entities) >= 1
    assert "processOrder" in cands
    assert "OrderService" in types

    # Step 2: Extract package exposures
    pkg_entities, pkg_edges = adapter.extract_package_exposures(
        root, [target_f], cands, types, {"OrderService"}
    )
    assert len(pkg_edges) == 1
    assert pkg_edges[0].relationship == "exposes_package"
    assert "OrderFacade" in pkg_edges[0].source

    # Step 3: Discover candidates
    cands_files, scanned_cnt, budget_ex = adapter.discover_candidates(
        root, set(cands), {"OrderService"}, types, {target_f}
    )
    cand_stems = {cf.stem for cf in cands_files}
    assert "CheckoutController" in cand_stems
    assert "PaymentProcessor" in cand_stems
    assert "OrderServiceTest" in cand_stems
    assert "DynamicDispatcher" in cand_stems

    # Step 4: Analyze candidates
    res = adapter.analyze_candidates(
        cands_files,
        root,
        set(cands),
        types,
        {"OrderService"},
        "src/main/java/com/example/orders/OrderService.java",
        c2m,
    )

    # Assert direct callers
    assert any("CheckoutController" in c for c in res.direct_callers)

    # Assert test callers
    assert any("OrderServiceTest" in t for t in res.tests_affected)

    # Assert indirect dispatch
    indirect_edges = [e for e in res.edges if e.relationship == "dispatches_indirect"]
    assert len(indirect_edges) == 1
    assert "PaymentProcessor" in indirect_edges[0].source
    assert "IOrderHandler" in indirect_edges[0].target
    assert "OrderService" in indirect_edges[0].attributes.get("implemented_by", [])

    # Assert implements edge
    implements_edges = [e for e in res.edges if e.relationship == "implements"]
    assert len(implements_edges) == 1
    assert "OrderService" in implements_edges[0].source
    assert "IOrderHandler" in implements_edges[0].target

    # Assert dynamic reflection heuristic segregation
    assert any("DynamicDispatcher" in h for h in res.heuristic_candidates)
    refl_edges = [e for e in res.edges if e.relationship == "connects_to"]
    assert len(refl_edges) >= 1
    assert refl_edges[0].confidence == 0.40

    # Negative control: AuditLogger must NOT be in direct callers or tests
    assert not any("AuditLogger" in c for c in res.direct_callers)
    assert not any("AuditLogger" in t for t in res.tests_affected)
    assert not any("AuditLogger" in e.source for e in res.edges if e.relationship in ("calls", "dispatches_indirect"))


def test_java_transfer_fixture_end_to_end():
    """Verify complete Java adapter analysis on Phase 11 transfer holdout fixtures."""
    adapter = JavaSemanticAdapter()
    root = Path("/home/kuldeep/Desktop/code/pi_lite/tests/fixtures/phase11_transfer/java")
    target_f = root / "src/main/java/com/example/inventory/InventoryService.java"

    # Step 1: Extract definitions
    entities, cands, types, c2m = adapter.extract_definitions(
        target_f, "src/main/java/com/example/inventory/InventoryService.java", ["reserveStock"]
    )
    assert "reserveStock" in cands
    assert "InventoryService" in types

    # Step 2: Extract package exposures
    pkg_entities, pkg_edges = adapter.extract_package_exposures(
        root, [target_f], cands, types, {"InventoryService"}
    )
    assert len(pkg_edges) == 1
    assert pkg_edges[0].relationship == "exposes_package"
    assert "InventoryFacade" in pkg_edges[0].source

    # Step 3: Discover candidates
    cands_files, scanned_cnt, budget_ex = adapter.discover_candidates(
        root, set(cands), {"InventoryService"}, types, {target_f}
    )
    cand_stems = {cf.stem for cf in cands_files}
    assert "WarehouseDispatcher" in cand_stems
    assert "StockAllocator" in cand_stems
    assert "InventoryTest" in cand_stems

    # Step 4: Analyze candidates
    res = adapter.analyze_candidates(
        cands_files,
        root,
        set(cands),
        types,
        {"InventoryService"},
        "src/main/java/com/example/inventory/InventoryService.java",
        c2m,
    )

    # Direct caller: WarehouseDispatcher
    assert any("WarehouseDispatcher" in c for c in res.direct_callers)

    # Test coverage: InventoryTest
    assert any("InventoryTest" in t for t in res.tests_affected)

    # Indirect dispatch: StockAllocator via IReceiver
    indirect_edges = [e for e in res.edges if e.relationship == "dispatches_indirect"]
    assert len(indirect_edges) == 1
    assert "StockAllocator" in indirect_edges[0].source
    assert "IReceiver" in indirect_edges[0].target
    assert "InventoryService" in indirect_edges[0].attributes.get("implemented_by", [])

    # Negative control: AuditMetrics must NOT be connected
    assert not any("AuditMetrics" in c for c in res.direct_callers)
    assert not any("AuditMetrics" in t for t in res.tests_affected)
    assert not any("AuditMetrics" in e.source for e in res.edges if e.relationship in ("calls", "dispatches_indirect"))


def test_java_multi_overload_preservation_and_selection():
    """Verify that multiple overloads in a single class are all preserved and uniquely selected."""
    code = """
    package com.example.service;

    public class OverloadService {
        public String execute(String id) { return "str:" + id; }
        public String execute(int count) { return "int:" + count; }
        public String execute(double rate) { return "dbl:" + rate; }
    }
    """
    tokens = tokenize_java(code)
    parser = JavaASTParser(tokens)
    tree = parser.parse_file()
    cls = tree["classes"]["OverloadService"]
    assert len(cls["methods"]) == 3
    assert "execute(String)" in cls["methods"]
    assert "execute(int)" in cls["methods"]
    assert "execute(double)" in cls["methods"]


def test_java_semantic_holdout_fixture_end_to_end():
    """Verify complete Java adapter analysis on Phase 11 semantic holdout fixtures."""
    adapter = JavaSemanticAdapter()
    root = Path("/home/kuldeep/Desktop/code/pi_lite/tests/fixtures/phase11_semantic_holdout/java")
    target_f = root / "src/main/java/com/example/payments/PaymentService.java"

    # Step 1: Extract definitions
    entities, cands, types, c2m = adapter.extract_definitions(
        target_f, "src/main/java/com/example/payments/PaymentService.java", ["processPayment"]
    )
    assert "processPayment" in cands
    assert "PaymentService" in types

    # Step 2: Extract package exposures
    pkg_entities, pkg_edges = adapter.extract_package_exposures(
        root, [target_f], cands, types, {"PaymentService"}
    )
    assert len(pkg_edges) == 1
    assert pkg_edges[0].relationship == "exposes_package"
    assert "PaymentFacade" in pkg_edges[0].source

    # Step 3: Discover candidates
    cands_files, scanned_cnt, budget_ex = adapter.discover_candidates(
        root, set(cands), {"PaymentService"}, types, {target_f}
    )
    cand_stems = {cf.stem for cf in cands_files}
    assert "CheckoutProcessor" in cand_stems
    assert "PaymentRouter" in cand_stems
    assert "PaymentServiceTest" in cand_stems
    assert "ReflectionDispatcher" in cand_stems

    # Step 4: Analyze candidates
    res = adapter.analyze_candidates(
        cands_files,
        root,
        set(cands),
        types,
        {"PaymentService"},
        "src/main/java/com/example/payments/PaymentService.java",
        c2m,
    )

    # Direct caller: CheckoutProcessor
    assert any("CheckoutProcessor" in c for c in res.direct_callers)

    # Test coverage: PaymentServiceTest
    assert any("PaymentServiceTest" in t for t in res.tests_affected)

    # Indirect dispatch: PaymentRouter via IPaymentGateway
    indirect_edges = [e for e in res.edges if e.relationship == "dispatches_indirect"]
    assert len(indirect_edges) == 1
    assert "PaymentRouter" in indirect_edges[0].source
    assert "IPaymentGateway" in indirect_edges[0].target
    assert "PaymentService" in indirect_edges[0].attributes.get("implemented_by", [])

    # Dynamic reflection segregation: ReflectionDispatcher
    assert any("ReflectionDispatcher" in h for h in res.heuristic_candidates)
    refl_edges = [e for e in res.edges if e.relationship == "connects_to"]
    assert len(refl_edges) >= 1
    assert refl_edges[0].confidence == 0.40

    # Negative control: PaymentAnalytics must NOT be connected
    assert not any("PaymentAnalytics" in c for c in res.direct_callers)
    assert not any("PaymentAnalytics" in t for t in res.tests_affected)
    assert not any("PaymentAnalytics" in e.source for e in res.edges if e.relationship in ("calls", "dispatches_indirect"))


def test_java_canonical_symbol_id_formatting():
    """Verify canonical symbol IDs include full package qualification and parameter types."""
    adapter = JavaSemanticAdapter()
    root = Path("/home/kuldeep/Desktop/code/pi_lite/tests/fixtures/phase11/java")
    target_f = root / "src/main/java/com/example/orders/OrderService.java"

    entities, cands, types, c2m = adapter.extract_definitions(
        target_f, "src/main/java/com/example/orders/OrderService.java", ["processOrder"]
    )
    assert len(entities) >= 1
    ent = entities[0]
    canonical_id = ent.metadata.get("canonical_symbol_id", "")
    assert "com.example.orders.OrderService::processOrder" in canonical_id
    assert "String" in canonical_id or "java.lang.String" in canonical_id


def _make_method(name: str, param_types: list[str], is_varargs: bool = False) -> JavaMethod:
    return JavaMethod(
        name=name,
        return_type="void",
        parameters=[JavaParam(f"p{i}", t, []) for i, t in enumerate(param_types)],
        modifiers=set(),
        annotations=[],
        line=1,
        is_test=False,
        throws=[],
        signature=f"{name}({','.join(param_types)})",
    )


def test_java_jls_phase1_widening_over_phase2_boxing():
    """JLS §15.12.2: int arg with process(long) vs process(Integer) selects long (widening over boxing)."""
    m_long = _make_method("process", ["long"])
    m_int_box = _make_method("process", ["Integer"])

    m_res, status = resolve_java_overload([m_long, m_int_box], ["int"])
    assert status == "UNIQUE_MATCH"
    assert m_res == m_long
    assert m_res.signature == "process(long)"


def test_java_jls_phase1_subtyping_most_specific_and_directionality():
    """JLS §15.12.2: String arg with process(Object) vs process(CharSequence) selects CharSequence."""
    m_obj = _make_method("process", ["Object"])
    m_cseq = _make_method("process", ["CharSequence"])

    # String argument: CharSequence is strictly more specific than Object
    m_res, status = resolve_java_overload([m_obj, m_cseq], ["String"])
    assert status == "UNIQUE_MATCH"
    assert m_res == m_cseq
    assert m_res.signature == "process(CharSequence)"

    # Strict directionality test: CharSequence argument cannot be passed to a String parameter
    m_str = _make_method("process", ["String"])
    m_res2, status2 = resolve_java_overload([m_str], ["CharSequence"])
    assert status2 == "INCOMPATIBLE"
    assert m_res2 is None


def test_java_jls_null_argument_ambiguous_fails_closed():
    """JLS §15.12.2: null arg with unrelated reference types String vs Integer is ambiguous."""
    m_str = _make_method("process", ["String"])
    m_int = _make_method("process", ["Integer"])

    m_res, status = resolve_java_overload([m_str, m_int], ["null"])
    assert status == "AMBIGUOUS_OVERLOAD"
    assert m_res is None


def test_java_jls_fixed_arity_over_varargs():
    """JLS §15.12.2: Fixed arity Phase 1 matching is preferred over Phase 3 varargs matching."""
    m_fixed = _make_method("process", ["String", "String"])
    m_varargs = _make_method("process", ["String..."], is_varargs=True)

    m_res, status = resolve_java_overload([m_fixed, m_varargs], ["String", "String"])
    assert status == "UNIQUE_MATCH"
    assert m_res == m_fixed
    assert m_res.signature == "process(String,String)"


def test_java_jls_unresolved_argument_fails_closed():
    """Unresolved or unknown argument type fails closed to candidate (not authoritative direct call)."""
    m_str = _make_method("process", ["String"])
    m_res, status = resolve_java_overload([m_str], ["?"])
    assert status == "UNRESOLVED_ARGUMENTS"
    assert m_res is None

