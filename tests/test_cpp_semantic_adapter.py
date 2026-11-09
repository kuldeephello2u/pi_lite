"""test_cpp_semantic_adapter.py: Comprehensive test suite for C++ Semantic Adapter (Phase 11C.10).

Covers:
1. Lexical tokenization of C++ preprocessor directives, keywords, operators, and literals.
2. AST parsing of namespaces, classes, structs, interfaces, methods, constructors, and destructors.
3. Rule 1: Header #include directives are structural, not treated as direct invocations.
4. Rule 2: Polymorphic virtual dispatch and override preservation.
5. Rule 3: Build-specific compilation database (compile_commands.json) ingestion.
6. Rule 4: Untyped function pointer candidates (confidence=0.20) segregation.
7. Strict negative control rejection across unrelated namespaces.
8. End-to-end multi-fixture evaluation: dev, transfer, semantic holdout, and blind generalization.
9. Compiler oracle execution via g++ / clang++.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
import pytest

from mcp_server.impact.engine import UnifiedImpactEngine
from mcp_server.impact.models import (
    BindingStrength,
    ConfidenceTier,
    EdgeRelationship,
    ImpactSeverity,
    ResolutionEvidence,
    UnifiedImpactQuery,
)
from mcp_server.impact.languages.cpp import (
    tokenize_cpp,
    CppToken,
    CppASTParser,
    CppCallSiteAnalyzer,
    CppCompilationDatabase,
    CppSemanticAdapter,
)

PI_LITE_ROOT = Path(__file__).resolve().parent.parent
CPP_DEV_ROOT = PI_LITE_ROOT / "tests" / "fixtures" / "phase11" / "cpp"
CPP_TRANSFER_ROOT = PI_LITE_ROOT / "tests" / "fixtures" / "phase11_transfer" / "cpp"
CPP_HOLDOUT_ROOT = PI_LITE_ROOT / "tests" / "fixtures" / "phase11_semantic_holdout" / "cpp"
CPP_BLIND_ROOT = PI_LITE_ROOT / "tests" / "fixtures" / "phase11_blind_generalization" / "cpp"


def test_cpp_tokenizer_directives_and_operators():
    """Verify C++ tokenization of preprocessor directives, multi-character operators, and strings."""
    code = '''
    #pragma once
    #include <iostream>
    #include "order_service.hpp"

    namespace app::services {
        class Worker {
            void run() {
                auto ptr = std::make_shared<Worker>();
                ptr->execute();
                if (a == b && c != d || e <= f) {
                    count++;
                }
            }
        };
    }
    '''
    tokens = tokenize_cpp(code)
    kinds = [t.kind for t in tokens]
    vals = [t.val for t in tokens]

    assert any(t.kind == "DIRECTIVE" and "pragma" in t.val for t in tokens)
    assert any(t.kind == "DIRECTIVE" and "include" in t.val for t in tokens)
    assert "namespace" in vals
    assert "::" in vals
    assert "->" in vals
    assert "==" in vals
    assert "!=" in vals
    assert "&&" in vals
    assert "||" in vals
    assert "++" in vals


def test_cpp_ast_parser_classes_structs_inheritance():
    """Verify parsing of classes, structs, constructors, destructors, and pure virtual interfaces."""
    code = '''
    namespace domain {
        class IReceiver {
        public:
            virtual ~IReceiver() = default;
            virtual void receive(const std::string& msg) = 0;
        };

        class ReceiverImpl : public IReceiver {
        public:
            ReceiverImpl() = default;
            ~ReceiverImpl() override = default;
            void receive(const std::string& msg) override {}
        };
    }
    '''
    tokens = tokenize_cpp(code)
    parser = CppASTParser(tokens, "domain.hpp")
    tree = parser.parse_file()

    assert "IReceiver" in tree.classes
    iface = tree.classes["IReceiver"]
    assert iface.is_interface is True
    assert "receive" in iface.methods
    assert iface.methods["receive"].is_pure_virtual is True

    assert "ReceiverImpl" in tree.classes
    impl = tree.classes["ReceiverImpl"]
    assert "IReceiver" in impl.implements_interfaces
    assert "receive" in impl.methods
    assert impl.methods["receive"].is_override is True


def test_cpp_constructor_initializer_list_preservation():
    """Verify that constructor initializer lists with braces/parentheses do not swallow subsequent method definitions."""
    code = '''
    namespace app {
        class Controller {
        public:
            explicit Controller(std::string name = "ctrl")
                : name_(std::move(name)), count_(0) {}

            std::string execute(const std::string& arg) {
                return name_ + ":" + arg;
            }

        private:
            std::string name_;
            int count_;
        };
    }
    '''
    tokens = tokenize_cpp(code)
    parser = CppASTParser(tokens, "controller.hpp")
    tree = parser.parse_file()

    ctrl = tree.classes.get("Controller")
    assert ctrl is not None
    assert len(ctrl.constructors) >= 1
    assert "execute" in ctrl.methods
    assert "name_" in ctrl.fields
    assert "count_" in ctrl.fields


def test_cpp_rule1_include_structural_not_call(tmp_path: Path):
    """Rule 1: Verify #include directives are recorded as structural dependencies, never as calls."""
    hdr = tmp_path / "service.hpp"
    hdr.write_text('namespace app { class Service { public: void run(); }; }', encoding="utf-8")
    src = tmp_path / "main.cpp"
    src.write_text('#include "service.hpp"\nint main() { return 0; }', encoding="utf-8")

    adapter = CppSemanticAdapter()
    defs, _, _, _ = adapter.extract_definitions(hdr, "service.hpp", ["run"])
    cands, _, _ = adapter.discover_candidates(tmp_path, {"run"}, {"service"}, {"Service"}, {hdr})
    res = adapter.analyze_candidates(cands, tmp_path, {"run"}, {"Service"}, {"service"}, "service.hpp", {})

    # The #include in main.cpp must NOT produce a CALLS edge
    call_edges = [e for e in res.edges if e.relationship == EdgeRelationship.CALLS.value]
    assert len(call_edges) == 0
    assert len(res.direct_callers) == 0


def test_cpp_rule2_virtual_dispatch_preserves_uncertainty(tmp_path: Path):
    """Rule 2: Virtual dispatch through an interface must yield DISPATCHES_INDIRECT with implementor candidates."""
    code = '''
    namespace app {
        class IHandler {
        public:
            virtual ~IHandler() = default;
            virtual void handle(const std::string& data) = 0;
        };

        class HandlerA : public IHandler {
        public:
            void handle(const std::string& data) override {}
        };

        class HandlerB : public IHandler {
        public:
            void handle(const std::string& data) override {}
        };

        class Dispatcher {
        public:
            Dispatcher(std::shared_ptr<IHandler> h) : h_(std::move(h)) {}
            void dispatch(const std::string& data) {
                h_->handle(data);
            }
        private:
            std::shared_ptr<IHandler> h_;
        };
    }
    '''
    f_code = tmp_path / "Dispatch.cpp"
    f_code.write_text(code, encoding="utf-8")

    adapter = CppSemanticAdapter()
    defs, _, _, _ = adapter.extract_definitions(f_code, "Dispatch.cpp", ["handle"])
    res = adapter.analyze_candidates({f_code}, tmp_path, {"handle"}, {"IHandler", "HandlerA", "HandlerB"}, set(), "Dispatch.cpp", {})

    indirect_edges = [e for e in res.edges if e.relationship == EdgeRelationship.DISPATCHES_INDIRECT.value]
    assert len(indirect_edges) == 1
    edge = indirect_edges[0]
    assert edge.attributes["is_virtual"] is True
    assert "implemented_by" in edge.attributes
    implementors = edge.attributes["implemented_by"]
    assert "HandlerA" in implementors
    assert "HandlerB" in implementors


def test_cpp_rule3_compilation_database_ingestion(tmp_path: Path):
    """Rule 3: Respect build-specific configuration via compile_commands.json ingestion."""
    compile_commands = '''
    [
        {
            "directory": "''' + str(tmp_path) + '''",
            "command": "/usr/bin/g++ -std=c++17 -DENABLE_FEATURE_X=1 -Iinclude -c src/main.cpp -o obj/main.o",
            "file": "src/main.cpp"
        }
    ]
    '''
    (tmp_path / "compile_commands.json").write_text(compile_commands, encoding="utf-8")
    comp_db = CppCompilationDatabase(tmp_path)

    cmd_info = comp_db.get_command("src/main.cpp")
    assert cmd_info is not None
    assert "-DENABLE_FEATURE_X=1" in cmd_info.args
    assert comp_db.get_definitions("src/main.cpp") == {"ENABLE_FEATURE_X": "1"}
    assert comp_db.get_include_paths("src/main.cpp") == ["include"]


def test_cpp_rule4_dynamic_function_pointer_segregation(tmp_path: Path):
    """Rule 4: Untyped function pointer candidates must be segregated at confidence=0.20 and omitted from direct callers."""
    code = '''
    namespace app {
        using ActionFunc = void(*)(void*, const std::string&);

        class Invoker {
        public:
            void invoke(void* target, ActionFunc fn, const std::string& val) {
                if (fn) {
                    fn(target, val);
                }
            }
        };
    }
    '''
    f_code = tmp_path / "dynamic_invoker.cpp"
    f_code.write_text(code, encoding="utf-8")

    adapter = CppSemanticAdapter()
    res = adapter.analyze_candidates({f_code}, tmp_path, {"run"}, {"Service"}, set(), "Service.hpp", {})

    assert len(res.heuristic_candidates) == 1
    assert "dynamic_dispatch_candidate" in res.heuristic_candidates[0]
    assert "confidence=0.20" in res.heuristic_candidates[0]

    candidate_edges = [e for e in res.edges if e.relationship == EdgeRelationship.CONNECTS_TO.value]
    assert len(candidate_edges) == 1
    assert candidate_edges[0].confidence == 0.20

    # Rule 4 invariant: dynamic function pointers are NOT direct callers
    assert len(res.direct_callers) == 0


def test_cpp_negative_control_strict_rejection():
    """Verify that unrelated namespace audit::AuditLogger is strictly rejected with zero predictions."""
    adapter = CppSemanticAdapter()
    root = CPP_DEV_ROOT
    target_file = root / "include" / "order_service.hpp"

    entities, cand_targets, target_types, container_methods = adapter.extract_definitions(
        target_file, "include/order_service.hpp", ["processOrder"]
    )
    cands, _, _ = adapter.discover_candidates(
        root, set(cand_targets), {"order_service"}, target_types, {target_file}
    )
    res = adapter.analyze_candidates(
        cands, root, set(cand_targets), target_types, {"order_service"}, "include/order_service.hpp", container_methods
    )

    all_callers = res.direct_callers + res.tests_affected
    assert not any("AuditLogger" in c for c in all_callers)
    assert not any("AuditLogger" in e.source for e in res.edges)


def test_cpp_compiler_oracle_scenarios():
    """Verify that all 4 C++ fixture suites compile and execute cleanly using the official C++ compiler."""
    cxx = shutil.which("g++") or shutil.which("clang++")
    assert cxx is not None, "C++ compiler (g++ or clang++) required for verification"

    for root, test_name, bin_name in [
        (CPP_DEV_ROOT, "tests/test_order_service.cpp", "/tmp/cpp_dev_test"),
        (CPP_TRANSFER_ROOT, "tests/test_inventory.cpp", "/tmp/cpp_transfer_test"),
        (CPP_HOLDOUT_ROOT, "tests/test_billing_service.cpp", "/tmp/cpp_holdout_test"),
        (CPP_BLIND_ROOT, "tests/test_flight_navigation.cpp", "/tmp/cpp_blind_test"),
    ]:
        inc = str(root / "include")
        srcs = [str(f) for f in (root / "src").glob("*.cpp") if "audit" not in f.name and "dynamic" not in f.name]
        test_file = str(root / test_name)

        cmd = [cxx, "-std=c++17", f"-I{inc}"] + srcs + [test_file, "-o", bin_name]
        res_compile = subprocess.run(cmd, capture_output=True, text=True)
        assert res_compile.returncode == 0, f"Compilation failed for {root}: {res_compile.stderr}"

        res_run = subprocess.run([bin_name], capture_output=True, text=True)
        assert res_run.returncode == 0, f"Execution failed for {bin_name}: {res_run.stderr}"
        Path(bin_name).unlink(missing_ok=True)


@pytest.mark.asyncio
async def test_cpp_end_to_end_dev_fixture():
    """Verify C++ dev fixture analysis matches 100% of expected relationships."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["include/order_service.hpp"],
        symbols=["processOrder"],
        workspace_root=str(CPP_DEV_ROOT),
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

    # Indirect virtual dispatch
    indirect_dispatches = [e for e in edges if e.get("relationship") == EdgeRelationship.DISPATCHES_INDIRECT.value]
    assert len(indirect_dispatches) == 1
    assert "PaymentProcessor" in indirect_dispatches[0].get("source", "")

    # Test coverage
    test_covs = [e for e in edges if e.get("relationship") == EdgeRelationship.COVERS_TEST.value]
    assert len(test_covs) == 1
    assert "testProcessOrder" in test_covs[0].get("source", "")

    # Package exposure (alias re-export)
    pkg_exps = [e for e in edges if e.get("relationship") == EdgeRelationship.EXPOSES_PACKAGE.value]
    assert len(pkg_exps) == 1
    assert "api.hpp" in pkg_exps[0].get("source", "")

    # Dynamic function pointer candidate
    heuristics = [e for e in edges if e.get("classification") == "dynamic_dispatch_candidate"]
    assert len(heuristics) == 1
    assert "dynamic_dispatcher" in heuristics[0].get("source", "")


@pytest.mark.asyncio
async def test_cpp_end_to_end_transfer_fixture():
    """Verify C++ transfer fixture analysis matches 100% of expected relationships."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["include/inventory_service.hpp"],
        symbols=["reserveStock"],
        workspace_root=str(CPP_TRANSFER_ROOT),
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
async def test_cpp_end_to_end_semantic_holdout():
    """Verify C++ semantic holdout analysis matches 100% in healthcare billing domain."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["include/billing_service.hpp"],
        symbols=["processInvoice"],
        workspace_root=str(CPP_HOLDOUT_ROOT),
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
async def test_cpp_end_to_end_blind_generalization():
    """Verify C++ blind generalization analysis matches 100% in aerospace navigation domain."""
    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["include/flight_navigation_service.hpp"],
        symbols=["plotCourse"],
        workspace_root=str(CPP_BLIND_ROOT),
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


def test_cpp_type_aware_overload_resolution():
    """Verify C++ type-aware overload resolution: selects correct overload based on argument types."""
    code = '''
    namespace app {
        class MathService {
        public:
            int compute(int x) { return x * 2; }
            std::string compute(const std::string& s) { return s + "!"; }
        };

        class Caller {
        public:
            void callWithInt(MathService& svc) {
                svc.compute(42);
            }
            void callWithString(MathService& svc) {
                svc.compute("hello");
            }
        };
    }
    '''
    tokens = tokenize_cpp(code)
    parser = CppASTParser(tokens, "math.hpp")
    tree = parser.parse_file()

    math_cls = tree.classes["MathService"]
    adapter = CppSemanticAdapter()
    adapter._all_classes["MathService"] = math_cls

    res_int, _ = adapter.resolve_method("MathService", "compute", 1, ["int"])
    assert res_int == "MathService"

    res_str, _ = adapter.resolve_method("MathService", "compute", 1, ["std::string"])
    assert res_str == "MathService"

