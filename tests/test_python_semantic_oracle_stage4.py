"""Regression tests for Python Stage 4 semantic correctness remediation in CodeImpactProvider."""
from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import patch

import pytest

from mcp_server.impact.engine import UnifiedImpactEngine
from mcp_server.impact.models import (
    BindingStrength,
    ConfidenceTier,
    EdgeRelationship,
    ResolutionEvidence,
    UnifiedImpactQuery,
)
from mcp_server.impact.providers.base import ProviderStatus
from mcp_server.impact.providers.code import CodeImpactProvider, _AST_CACHE


def _analyze_py(root: Path, rel_file: str, symbol: str) -> object:
    _AST_CACHE.clear()
    return asyncio.run(
        UnifiedImpactEngine(providers=[CodeImpactProvider()]).analyze(
            UnifiedImpactQuery(
                workspace_root=str(root),
                files=[rel_file],
                symbols=[symbol],
                include_docs=False,
                include_db=False,
                include_topology=False,
            )
        )
    )


def test_python_stage4_direct_crossfile_alias_protocol_and_getattr_semantics(tmp_path: Path) -> None:
    """Verify independent Python semantic expectations across direct, cross-file, alias, protocol, and getattr."""
    ws = tmp_path / "py_semantics_ws"
    (ws / "pkg").mkdir(parents=True)
    (ws / "pkg" / "__init__.py").write_text("from .engine import BillingEngine\n", encoding="utf-8")
    (ws / "pkg" / "engine.py").write_text(
        "class BillingEngine:\n"
        "    def charge(self, amount: int) -> int:\n"
        "        return amount\n",
        encoding="utf-8",
    )
    (ws / "pkg" / "cross_caller.py").write_text(
        "from pkg.engine import BillingEngine\n\n"
        "def run_checkout(amt: int) -> int:\n"
        "    eng = BillingEngine()\n"
        "    return eng.charge(amt)\n",
        encoding="utf-8",
    )
    (ws / "pkg" / "alias_caller.py").write_text(
        "from pkg.engine import BillingEngine\n\n"
        "def invoke_via_alias(amt: int) -> int:\n"
        "    eng = BillingEngine()\n"
        "    fn = eng.charge\n"
        "    return fn(amt)\n",
        encoding="utf-8",
    )
    (ws / "pkg" / "protocol_caller.py").write_text(
        "from typing import Protocol\n\n"
        "class ICharger(Protocol):\n"
        "    def charge(self, amount: int) -> int: ...\n\n"
        "class OrderAdapter:\n"
        "    def __init__(self, backend: ICharger) -> None:\n"
        "        self.backend = backend\n"
        "    def dispatch(self, amt: int) -> int:\n"
        "        return self.backend.charge(amt)\n",
        encoding="utf-8",
    )
    (ws / "pkg" / "dynamic_getattr.py").write_text(
        "def dyn_attr(target, method_name: str, amt: int):\n"
        "    return getattr(target, method_name)(amt)\n\n"
        "def unlinked_literal_attr(target, amt: int):\n"
        "    return getattr(target, 'charge')(amt)\n",
        encoding="utf-8",
    )
    (ws / "pkg" / "negative_unrelated.py").write_text(
        "class Battery:\n"
        "    def charge(self, watts: int) -> int:\n"
        "        return watts\n\n"
        "def top_up(b: Battery) -> int:\n"
        "    return b.charge(50)\n",
        encoding="utf-8",
    )

    rep = _analyze_py(ws, "pkg/engine.py", "charge")
    by_src = {e["source"]: e for e in rep.graph_edges}

    # 1. Cross-file direct caller -> CALLS, CONFIRMED_DIRECT, STATIC_RESOLVED, EXACT_AST_SYMBOL
    direct_edge = by_src["symbol:run_checkout@pkg/cross_caller.py"]
    assert direct_edge["relationship"] == EdgeRelationship.CALLS.value
    assert direct_edge["tier"] == ConfidenceTier.CONFIRMED_DIRECT.value
    assert direct_edge["resolution_evidence"] == ResolutionEvidence.STATIC_RESOLVED.value
    assert direct_edge["attributes"]["binding_strength"] == BindingStrength.EXACT_AST_SYMBOL.value

    # 2. Callable alias (tracked AST reference / attribute usage) -> STATIC_RESOLVED, CALLS
    alias_edge = by_src["symbol:invoke_via_alias@pkg/alias_caller.py"]
    assert alias_edge["relationship"] == EdgeRelationship.CALLS.value
    assert alias_edge["resolution_evidence"] == ResolutionEvidence.STATIC_RESOLVED.value

    # 3. Protocol / indirect dispatch -> DISPATCHES_INDIRECT, CONFIRMED_TRANSITIVE, RECEIVER_TYPE_RESOLVED
    proto_edge = by_src["symbol:OrderAdapter.dispatch@pkg/protocol_caller.py"]
    assert proto_edge["relationship"] == EdgeRelationship.DISPATCHES_INDIRECT.value
    assert proto_edge["tier"] == ConfidenceTier.CONFIRMED_TRANSITIVE.value
    assert proto_edge["attributes"]["binding_strength"] == BindingStrength.RECEIVER_TYPE_RESOLVED.value

    # 4. Unlinked getattr literal & dynamic getattr -> BOTH preserved as CONNECTS_TO with UNBOUND strength
    lit_edge = by_src["symbol:unlinked_literal_attr@pkg/dynamic_getattr.py"]
    assert lit_edge["relationship"] == EdgeRelationship.CONNECTS_TO.value
    assert lit_edge["tier"] == ConfidenceTier.INFERRED_CONTRACT.value
    assert lit_edge["resolution_evidence"] == ResolutionEvidence.HEURISTIC_TEXTUAL.value
    assert lit_edge["attributes"]["binding_strength"] == BindingStrength.UNBOUND.value

    dyn_edge = by_src["symbol:dyn_attr@pkg/dynamic_getattr.py"]
    assert dyn_edge["relationship"] == EdgeRelationship.CONNECTS_TO.value
    assert dyn_edge["tier"] == ConfidenceTier.UNRESOLVED.value
    assert dyn_edge["resolution_evidence"] == ResolutionEvidence.UNKNOWN.value
    assert dyn_edge["confidence"] == pytest.approx(0.20)
    assert dyn_edge["attributes"]["binding_strength"] == BindingStrength.UNBOUND.value
    assert rep.answerability == "PARTIAL_DYNAMIC_GAP"
    assert any(w["code"] == "DYNAMIC_GETATTR_GAP" for w in rep.warnings)

    # 5. Unlinked same-name receiver stays segregated from verified direct_callers
    assert "pkg/negative_unrelated.py::top_up" not in rep.impacted_code["direct_callers"]
    assert by_src["symbol:top_up@pkg/negative_unrelated.py"]["relationship"] == EdgeRelationship.CONNECTS_TO.value


def test_python_stage4_tainted_alias_and_multi_item_same_file_preservation(tmp_path: Path) -> None:
    """Verify reassigned/tainted aliases and multiple heuristic/dynamic entries in one file never abort siblings."""
    ws = tmp_path / "py_taint_ws"
    ws.mkdir(parents=True)
    (ws / "app.py").write_text("def handle(x):\n    return x\n", encoding="utf-8")
    (ws / "multi.py").write_text(
        "def first_unlinked():\n    return svc_a.handle(1)\n\n"
        "def second_unlinked():\n    return svc_b.handle(2)\n\n"
        "def third_dynamic(obj, name):\n    return getattr(obj, name)(3)\n\n"
        "def fourth_tainted(flag):\n"
        "    fn = handle\n"
        "    if flag:\n"
        "        fn = other\n"
        "    return fn(4)\n",
        encoding="utf-8",
    )

    rep = _analyze_py(ws, "app.py", "handle")
    edges_by_src = {e["source"]: e for e in rep.graph_edges}
    for fn_name in ("first_unlinked", "second_unlinked", "third_dynamic", "fourth_tainted"):
        src_id = f"symbol:{fn_name}@multi.py"
        assert src_id in edges_by_src
        assert edges_by_src[src_id]["relationship"] == EdgeRelationship.CONNECTS_TO.value
        assert edges_by_src[src_id]["attributes"]["binding_strength"] == BindingStrength.UNBOUND.value

    assert rep.answerability == "PARTIAL_DYNAMIC_GAP"
    assert any(w["code"] == "ALIAS_REASSIGNMENT_GAP" for w in rep.warnings)
    assert any(w["code"] == "DYNAMIC_GETATTR_GAP" for w in rep.warnings)


def test_python_stage4_syntax_error_warns_partial_and_internal_bug_fails_without_partial_mutation(
    tmp_path: Path,
) -> None:
    """SyntaxError marks PARTIAL with AST_PARSE_WARNING; unexpected Stage 4 error surfaces FAILED atomically."""
    ws = tmp_path / "py_errors_ws"
    ws.mkdir(parents=True)
    (ws / "svc.py").write_text("def target_fn():\n    return 1\n", encoding="utf-8")
    (ws / "good_caller.py").write_text(
        "from svc import target_fn\n\ndef call_good():\n    return target_fn()\n",
        encoding="utf-8",
    )
    (ws / "broken_syntax.py").write_text(
        "from svc import target_fn\n\ndef broken(:\n    target_fn()\n",
        encoding="utf-8",
    )

    rep = _analyze_py(ws, "svc.py", "target_fn")
    assert rep.is_partial is True
    assert any(w["code"] == "AST_PARSE_WARNING" and "broken_syntax.py" in w["message"] for w in rep.warnings)
    assert any(e["source"] == "symbol:call_good@good_caller.py" and e["relationship"] == "calls" for e in rep.graph_edges)

    # Now verify programming error inside Stage 4 is NOT swallowed silently and causes ProviderStatus.FAILED
    clean_ws = tmp_path / "py_bug_fail_closed"
    clean_ws.mkdir(parents=True)
    (clean_ws / "svc.py").write_text("def target_fn():\n    return 1\n", encoding="utf-8")
    (clean_ws / "caller.py").write_text(
        "from svc import target_fn\n\ndef call_one():\n    return target_fn()\n",
        encoding="utf-8",
    )
    _AST_CACHE.clear()
    with patch("mcp_server.impact.providers.code.UnifiedImpactEdge.create_direct_call", side_effect=AttributeError("simulated internal enum error")):
        res = asyncio.run(
            CodeImpactProvider().analyze(
                UnifiedImpactQuery(workspace_root=str(clean_ws), files=["svc.py"], symbols=["target_fn"]),
                {},
            )
        )
    assert res.status == ProviderStatus.FAILED.value
    assert any(w.code == "CODE_PROVIDER_FAILURE" for w in res.warnings)
    assert "caller.py::call_one" not in res.metadata["direct_callers"]
    assert not any(e.path == "caller.py" for e in res.entities)
    assert not any("caller.py" in ed.source for ed in res.edges)


def test_python_phase11_transfer_and_click_invoke_recovery() -> None:
    """Verify real recovery on Phase 11 Transfer Python and pallets/click invoke without losing negative controls."""
    repo_root = Path(__file__).resolve().parent.parent

    # 1. Phase 11 Transfer Python (`src/dynamic_stock_dispatcher.py::invoke` now emits CONNECTS_TO)
    t_root = repo_root / "tests" / "fixtures" / "phase11_transfer" / "python"
    t_rep = _analyze_py(t_root, "src/inventory_service.py", "reserve_stock")
    assert len(t_rep.graph_edges) == 6
    dyn_edges = [e for e in t_rep.graph_edges if "dynamic_stock_dispatcher.py" in e["source"]]
    assert len(dyn_edges) == 1
    assert dyn_edges[0]["relationship"] == EdgeRelationship.CONNECTS_TO.value
    assert dyn_edges[0]["attributes"]["binding_strength"] == BindingStrength.UNBOUND.value
    assert not any("audit_metrics.py" in c for c in t_rep.impacted_code["direct_callers"])

    # 2. pallets/click (`src/click/core.py::invoke`) recovers previously dropped unlinked test & dynamic edges
    c_root = repo_root / "external_eval" / "click_repo"
    if c_root.is_dir():
        c_rep = _analyze_py(c_root, "src/click/core.py", "invoke")
        assert len(c_rep.graph_edges) == 208
        connect_edges = [e for e in c_rep.graph_edges if e["relationship"] == EdgeRelationship.CONNECTS_TO.value]
        assert len(connect_edges) == 180
        assert any("src/click/testing.py" in e["source"] and e["classification"] == "dynamic_dispatch_edge" for e in connect_edges)
        assert not any("tests/test_shell_completion.py" in c for c in c_rep.impacted_code["direct_callers"])

