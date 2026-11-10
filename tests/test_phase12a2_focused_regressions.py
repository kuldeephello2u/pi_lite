"""test_phase12a2_focused_regressions.py: Focused regression suite verifying Phase 12A.2 semantic remediations.

Verifies:
1. Python: Same-file production callers vs recursive self-calls without duplicate edges.
2. Java: Static factory calls vs genuine reflection classification.
3. TypeScript: Multiline abstract classes, wildcard re-exports, and target type resolution.
4. C++: Generalized definition-grounded macro resolution, context isolation, failing closed on unresolved macros, and virtual dispatch.
5. Adjudication ledger verification: Confirms source evidence for adjudicated manifest records.
"""
from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path
import pytest

from mcp_server.impact.engine import UnifiedImpactEngine
from mcp_server.impact.models import UnifiedImpactQuery, EdgeRelationship
from mcp_server.impact.languages.cpp import tokenize_cpp, CppASTParser, CppSemanticAdapter
from mcp_server.impact.languages.java import JavaSemanticAdapter
from mcp_server.impact.languages.typescript import TypeScriptSemanticAdapter

PI_LITE_ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# 1. Python Regressions
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_python_same_file_caller_vs_recursive_self_call_distinct(tmp_path: Path) -> None:
    """Verify that same-file production callers are discovered while recursive self-calls are filtered out."""
    svc_code = '''
class BaseService:
    def process(self, item):
        pass

class OrderProcessor(BaseService):
    def process(self, item):
        # Recursive self-call on self must NOT create self-edge
        if item.get("recurse"):
            return self.process(item["sub"])
        return item["value"]

class OrderCoordinator:
    def __init__(self, processor: OrderProcessor):
        self.processor = processor

    def process(self, item):
        # Same-file production caller to OrderProcessor.process
        return self.processor.process(item)
'''
    svc_file = tmp_path / "order_service.py"
    svc_file.write_text(svc_code, encoding="utf-8")

    engine = UnifiedImpactEngine()
    query = UnifiedImpactQuery(
        files=["order_service.py"],
        symbols=["process"],
        workspace_root=str(tmp_path),
        include_db=False,
        include_topology=False,
    )
    report = await engine.analyze(query)
    edges = report.graph_edges

    call_edges = [e for e in edges if e.get("relationship") == EdgeRelationship.CALLS.value]

    # Coordinator calling Processor must exist
    coord_calls = [e for e in call_edges if "OrderCoordinator.process" in e["source"]]
    assert len(coord_calls) == 1, "Expected exactly 1 same-file caller from OrderCoordinator"
    assert "symbol:process@order_service.py" in coord_calls[0]["target"]

    # Processor calling itself recursively must NOT exist
    self_calls = [e for e in call_edges if "OrderProcessor.process" in e["source"]]
    assert len(self_calls) == 0, f"Spurious recursive self-call was not filtered: {self_calls}"

    # No duplicate edges for the same caller
    sources = [e["source"] for e in call_edges]
    assert len(sources) == len(set(sources)), f"Duplicate caller edges detected: {sources}"


# ---------------------------------------------------------------------------
# 2. Java Regressions
# ---------------------------------------------------------------------------

def test_java_static_factory_vs_genuine_reflection(tmp_path: Path) -> None:
    """Verify that static factory calls resolve to direct_call (1.0) while reflection stays conservative (0.4)."""
    method_spec = tmp_path / "MethodSpec.java"
    method_spec.write_text("""
package com.squareup.javapoet;
public class MethodSpec {
    public static Builder methodBuilder(String name) {
        return new Builder(name);
    }
    public static class Builder {
        Builder(String name) {}
    }
}
""", encoding="utf-8")

    consumer = tmp_path / "Consumer.java"
    consumer.write_text("""
package com.squareup.javapoet;
import java.lang.reflect.Method;
public class Consumer {
    public void buildNormal() {
        MethodSpec.Builder b = MethodSpec.methodBuilder("run");
    }
    public void invokeReflect(Method m, Object target) throws Exception {
        m.invoke(target);
    }
}
""", encoding="utf-8")

    adapter = JavaSemanticAdapter()
    entities, targets, types, cm = adapter.extract_definitions(method_spec, "MethodSpec.java", ["methodBuilder"])
    cands, _, _ = adapter.discover_candidates(tmp_path, set(targets), set(), types, {method_spec})
    res = adapter.analyze_candidates(cands, tmp_path, set(targets), types, set(), "MethodSpec.java", cm)

    direct_calls = [e for e in res.edges if e.relationship == "calls" and e.confidence == 1.0]
    assert len(direct_calls) == 1
    assert "Consumer::buildNormal" in direct_calls[0].source
    assert direct_calls[0].classification == "direct_call"

    reflection_candidates = [e for e in res.edges if e.relationship == "connects_to" and e.confidence == 0.4]
    assert len(reflection_candidates) == 1
    assert "Consumer::invokeReflect" in reflection_candidates[0].source
    assert reflection_candidates[0].classification == "dynamic_reflection_candidate"


# ---------------------------------------------------------------------------
# 3. TypeScript Regressions
# ---------------------------------------------------------------------------

def test_typescript_multiline_abstract_class_and_wildcard_export(tmp_path: Path) -> None:
    """Verify multiline abstract class declarations and wildcard re-exports."""
    parser_ts = tmp_path / "parser.ts"
    parser_ts.write_text("""
export abstract class BaseParser<
    TOutput,
    TInput = unknown
> {
    abstract parse(data: TInput): TOutput;
}

export class ConcreteParser extends BaseParser<string, unknown> {
    parse(data: unknown): string {
        return String(data);
    }
}

export class UnrelatedClass {
    parse(data: any): void {}
}
""", encoding="utf-8")

    barrel_ts = tmp_path / "index.ts"
    barrel_ts.write_text("""
export * from "./parser";
""", encoding="utf-8")

    caller_ts = tmp_path / "caller.ts"
    caller_ts.write_text("""
import { ConcreteParser } from "./parser";
export function execute(parser: ConcreteParser) {
    return parser.parse("data");
}
""", encoding="utf-8")

    adapter = TypeScriptSemanticAdapter()
    entities, targets, types, cm = adapter.extract_definitions(parser_ts, "parser.ts", ["parse"])

    # 1. BaseParser extracted from multiline abstract class
    ent_names = [e.name for e in entities if e.entity_type == "symbol"]
    assert "BaseParser::parse" in ent_names
    assert "ConcreteParser::parse" in ent_names

    # 2. Package exposure extracted from wildcard barrel
    ex_ents, ex_edges = adapter.extract_package_exposures(tmp_path, [parser_ts], targets, types, {"parser"})
    assert any("index.ts" in e.source for e in ex_edges)

    # 3. Candidate caller links to target hierarchy
    cands, _, _ = adapter.discover_candidates(tmp_path, set(targets), set(), types, {parser_ts})
    res = adapter.analyze_candidates(cands, tmp_path, set(targets), types, set(), "parser.ts", cm)
    calls = [e for e in res.edges if e.relationship == "calls"]
    assert any("caller.ts" in e.source for e in calls)


# ---------------------------------------------------------------------------
# 4. C++ Macro Generalization & Resolution Regressions
# ---------------------------------------------------------------------------

def test_cpp_macro_differently_named_namespace() -> None:
    """Verify macro namespace resolution with custom identifiers and namespaces."""
    code = """
#define CORE_LIB_BEGIN namespace corelib {
#define CORE_LIB_END }

CORE_LIB_BEGIN
void initializeCore() {}
CORE_LIB_END
"""
    tokens = tokenize_cpp(code)
    parser = CppASTParser(tokens, "core.cpp")
    tree = parser.parse_file()

    assert len(tree.free_functions) == 1
    fn = tree.free_functions[0]
    assert fn.name == "initializeCore"
    assert fn.qualified_name == "corelib::initializeCore"


def test_cpp_macro_same_identifier_different_context_isolation() -> None:
    """Verify that the same macro identifier expands correctly according to local context."""
    code_a = """
#define MODULE_NS namespace module_a {
MODULE_NS
void execute() {}
}
"""
    code_b = """
#define MODULE_NS namespace module_b {
MODULE_NS
void execute() {}
}
"""
    tree_a = CppASTParser(tokenize_cpp(code_a), "a.cpp").parse_file()
    tree_b = CppASTParser(tokenize_cpp(code_b), "b.cpp").parse_file()

    assert tree_a.free_functions[0].qualified_name == "module_a::execute"
    assert tree_b.free_functions[0].qualified_name == "module_b::execute"


def test_cpp_macro_unresolved_fails_closed() -> None:
    """Verify that an undefined macro fails closed without opening synthetic namespaces."""
    code = """
UNKNOWN_MACRO_IDENTIFIER
void standaloneFunction() {}
"""
    tokens = tokenize_cpp(code)
    parser = CppASTParser(tokens, "standalone.cpp")
    tree = parser.parse_file()

    assert len(tree.free_functions) == 1
    fn = tree.free_functions[0]
    assert fn.qualified_name == "standaloneFunction"
    assert tree.namespace == ""


def test_cpp_macro_included_header_resolution(tmp_path: Path) -> None:
    """Verify that macro namespace definitions in included headers are resolved dynamically without hardcoding."""
    inc_dir = tmp_path / "include" / "mylib"
    inc_dir.mkdir(parents=True)

    header = inc_dir / "common.h"
    header.write_text("""
#ifndef MYLIB_COMMON_H
#define MYLIB_COMMON_H
#define MYLIB_OPEN namespace mylib {
#define MYLIB_CLOSE }
#endif
""", encoding="utf-8")

    src = tmp_path / "src" / "compute.cpp"
    src.parent.mkdir(parents=True)
    src.write_text("""
#include "mylib/common.h"
MYLIB_OPEN
void compute() {}
MYLIB_CLOSE
""", encoding="utf-8")

    adapter = CppSemanticAdapter()
    entities, targets, types, cm = adapter.extract_definitions(src, "src/compute.cpp", ["compute"])
    # Free function must be mapped to mylib::compute
    assert any("mylib::compute" in ent.id for ent in entities)


# ---------------------------------------------------------------------------
# 5. Adjudication Ledger Integrity & Source Evidence Verification
# ---------------------------------------------------------------------------

def test_adjudication_ledger_integrity() -> None:
    """Verify that the adjudication ledger exists and accurately describes verified source evidence."""
    ledger_path = PI_LITE_ROOT / "docs" / "architecture" / "phase12" / "phase12a_manifest_adjudication_ledger.json"
    assert ledger_path.is_file(), f"Adjudication ledger missing: {ledger_path}"

    with open(ledger_path, "r", encoding="utf-8") as f:
        ledger = json.load(f)

    assert ledger["milestone"].startswith("Phase 12A.2")
    summary = ledger["adjudication_summary"]
    assert summary["total_records_reviewed"] == 21
    assert summary["valid_records_confirmed"] == 19
    assert summary["invalid_expectations_adjudicated"] == 2

    records = {r["repository"]: r for r in ledger["adjudicated_records"]}
    assert "square/javapoet" in records
    assert "colinhacks/zod" in records

    # JavaPoet source check
    javapoet_src = PI_LITE_ROOT / "external_eval/javapoet_repo/src/main/java/com/squareup/javapoet/TypeSpec.java"
    assert javapoet_src.is_file()
    jp_text = javapoet_src.read_text(encoding="utf-8")
    assert "public Builder addMethod(MethodSpec methodSpec)" in jp_text
    assert "methodSpecs.add(methodSpec);" in jp_text

    # Zod source check
    zod_src = PI_LITE_ROOT / "external_eval/zod_repo/src/types.ts"
    assert zod_src.is_file()
    zod_text = zod_src.read_text(encoding="utf-8")
    assert "const result = this.safeParse(data, params);" in zod_text

