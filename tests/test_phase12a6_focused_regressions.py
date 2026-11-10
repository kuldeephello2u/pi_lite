"""tests/test_phase12a6_focused_regressions.py: Focused regressions for Phase 12A.6 Wave 3 remediations.

Verifies:
1. JavaScript: Express router closure delegation, prototype/receiver aliases, CommonJS re-exports,
   and dynamic receiver uncertainty preservation.
2. PHP: Same-file $this-> method calls, true Logger::addRecord callers, and strict self-call recursion guards.
3. Kotlin: Calls within top-level property initializers (String.encodeUtf8) and container resolution.
4. Confidence-tier contract: Top-level is_conditional serialization and downstream consumption guards.
"""
from __future__ import annotations

from pathlib import Path
import pytest

from mcp_server.impact.languages.javascript import (
    JavaScriptSemanticAdapter,
    JavaScriptASTParser,
    tokenize_js,
)
from mcp_server.impact.languages.php import (
    PhpSemanticAdapter,
    PhpASTParser,
    tokenize_php,
)
from mcp_server.impact.languages.kotlin import (
    KotlinSemanticAdapter,
    KotlinASTParser,
    tokenize_kotlin,
)
from mcp_server.impact.models import (
    ConfidenceTier,
    EdgeRelationship,
    ImpactSeverity,
    ResolutionEvidence,
    UnifiedImpactEdge,
)


def test_javascript_closure_delegation_and_prototype_aliases(tmp_path: Path):
    """Verify JavaScript adapter extracts closure-delegated router calls and property aliases."""
    js = JavaScriptSemanticAdapter()

    # 1. Router definition with closure delegation
    router_code = '''
var proto = module.exports = function(options) {
  function router(req, res, next) {
    router.handle(req, res, next);
  }
  return router;
};

proto.handle = function handle(req, res, out) {
  return true;
};
'''
    router_file = tmp_path / "router" / "index.js"
    router_file.parent.mkdir(parents=True)
    router_file.write_text(router_code, encoding="utf-8")

    entities, targets, target_types, methods_map = js.extract_definitions(
        router_file, "router/index.js", ["handle"]
    )
    assert "handle" in targets
    assert "proto" in target_types
    assert "Router" in target_types

    res = js.analyze_candidates(
        {router_file},
        tmp_path,
        {"handle"},
        target_types,
        {"index", "router", "Router"},
        "router/index.js",
        methods_map,
    )

    # Verify closure caller
    router_callers = [e for e in res.edges if "router" in e.source and e.relationship == "calls"]
    assert len(router_callers) >= 1, "Expected router closure delegation call edge"
    assert router_callers[0].target in (
        "symbol:proto::handle@router/index.js",
        "symbol:router::handle@router/index.js",
        "symbol:Router::handle@router/index.js",
    )

    # 2. Negative control: Unrelated dynamic receiver must not link
    unrelated_code = '''
function foo(handler) {
  handler.handle(1, 2, 3);
}
'''
    unrelated_file = tmp_path / "unrelated.js"
    unrelated_file.write_text(unrelated_code, encoding="utf-8")
    res_unrelated = js.analyze_candidates(
        {unrelated_file},
        tmp_path,
        {"handle"},
        target_types,
        {"index", "router", "Router"},
        "router/index.js",
        methods_map,
    )
    assert len(res_unrelated.direct_callers) == 0, "Unrelated dynamic receiver must not be direct caller"


def test_php_same_file_this_calls_and_self_recursion_guard(tmp_path: Path):
    """Verify PHP adapter recovers $this->method() callers while preventing self-call recursion."""
    php = PhpSemanticAdapter()

    logger_code = '''<?php
namespace Monolog;

class Logger {
    public function addRecord(int $level, string $message): bool {
        // Must not self-call recursion
        return true;
    }

    public function log(int $level, string $message): bool {
        return $this->addRecord($level, $message);
    }

    public function info(string $message): bool {
        return $this->addRecord(200, $message);
    }
}
'''
    logger_file = tmp_path / "src" / "Logger.php"
    logger_file.parent.mkdir(parents=True)
    logger_file.write_text(logger_code, encoding="utf-8")

    entities, targets, target_types, methods_map = php.extract_definitions(
        logger_file, "src/Logger.php", ["addRecord"]
    )
    assert "addRecord" in targets
    assert "Logger" in target_types

    res = php.analyze_candidates(
        {logger_file},
        tmp_path,
        {"addRecord"},
        target_types,
        {"Logger"},
        "src/Logger.php",
        methods_map,
    )

    # Must contain log and info
    callers = res.direct_callers
    assert any("Logger::log" in c for c in callers), "Expected Logger::log to be a direct caller"
    assert any("Logger::info" in c for c in callers), "Expected Logger::info to be a direct caller"

    # Must NOT contain addRecord calling itself
    assert not any("Logger::addRecord" in c for c in callers), "Must not produce self-call recursion on addRecord"


def test_kotlin_top_level_property_initializers(tmp_path: Path):
    """Verify Kotlin adapter extracts direct calls within top-level property initializers."""
    kt = KotlinSemanticAdapter()

    base64_code = '''package okio

import okio.ByteString.Companion.encodeUtf8

internal val BASE64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/".encodeUtf8()
'''
    base64_file = tmp_path / "Base64.kt"
    base64_file.write_text(base64_code, encoding="utf-8")

    res = kt.analyze_candidates(
        {base64_file},
        tmp_path,
        {"encodeUtf8"},
        {"ByteString"},
        {"ByteString"},
        "ByteString.kt",
        {},
    )

    assert len(res.direct_callers) >= 1
    assert any("BASE64" in c for c in res.direct_callers)
    prop_edges = [e for e in res.edges if "BASE64" in e.source and e.relationship == "calls"]
    assert len(prop_edges) >= 1
    assert prop_edges[0].attributes.get("is_property_initializer") is True


def test_confidence_tier_is_conditional_serialization():
    """Verify is_conditional is serialized directly into dictionary representation."""
    edge = UnifiedImpactEdge(
        source="symbol:foo@src/lib.rs",
        target="symbol:bar@src/lib.rs",
        relationship=EdgeRelationship.CALLS.value,
        confidence=0.70,
        tier=ConfidenceTier.CONFIRMED_TRANSITIVE.value,
        severity=ImpactSeverity.LOW.value,
        classification="conditional_compilation_candidate",
        attributes={"is_conditional": True},
    )

    assert edge.is_conditional is True
    serialized = edge.to_dict()
    assert "is_conditional" in serialized
    assert serialized["is_conditional"] is True

    # Non-conditional edge
    direct_edge = UnifiedImpactEdge.create_direct_call(
        source="symbol:caller@src/app.py",
        target="symbol:callee@src/app.py",
    )
    assert direct_edge.is_conditional is False
    assert direct_edge.to_dict()["is_conditional"] is False
