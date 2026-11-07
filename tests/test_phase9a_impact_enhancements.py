"""Comprehensive regression and verification tests for Phase 9A Semantic Intelligence enhancements.

Tests cover:
1. Exact literal argument matching filters out mismatched callers.
2. Variable-based dynamic dispatch preserves callers with ResolutionEvidence.UNKNOWN and tier=UNRESOLVED.
3. Dynamic getattr reflection triggers ImpactWarning(code="DYNAMIC_GETATTR_GAP").
4. Local alias tracking resolves unshadowed, untainted assignments (e.g. rpc.call = cbm.execute).
5. False contract-producer attribution: shared key in unrelated module classified as HEURISTIC_TEXTUAL, never STATIC_RESOLVED.
6. Shared contract-key names: distinguishes unrelated heuristic matches from verified consumer-linked producers.
7. Alias reassignment: reassigned alias prevents false STATIC_RESOLVED resolution and emits ALIAS_REASSIGNMENT_GAP.
8. Unknown dynamic targets and parameter shadowing.
9. Backward-compatible requests without argument_filter.
10. Consumer backward compatibility: all existing Phase 8 fields and types are preserved.
"""
from __future__ import annotations

import json
from pathlib import Path
import pytest

from mcp_server.impact import (
    ConfidenceTier,
    ImpactSeverity,
    ImpactedEntity,
    ImpactWarning,
    ResolutionEvidence,
    UnifiedImpactEdge,
    UnifiedImpactEngine,
    UnifiedImpactQuery,
    UnifiedImpactReport,
    CodeImpactProvider,
)


@pytest.mark.asyncio
async def test_literal_argument_matching_filters_mismatches(tmp_path):
    """Proves that argument_filter retains exact matching callers and filters out callers with different literals."""
    repo = tmp_path / "arg_test_repo"
    repo.mkdir()

    # Target file defining execute
    target = repo / "client.py"
    target.write_text(
        "class Client:\n"
        "    def execute(self, tool_name, payload=None):\n"
        "        pass\n",
        encoding="utf-8",
    )

    # Caller 1: matching literal
    caller_match = repo / "service_a.py"
    caller_match.write_text(
        "from client import Client\n"
        "def run_order():\n"
        "    c = Client()\n"
        "    c.execute('record_outcome', {'status': 'ok'})\n",
        encoding="utf-8",
    )

    # Caller 2: non-matching literal
    caller_mismatch = repo / "service_b.py"
    caller_mismatch.write_text(
        "from client import Client\n"
        "def run_diff():\n"
        "    c = Client()\n"
        "    c.execute('diff_files', {'path': 'a'})\n",
        encoding="utf-8",
    )

    query = UnifiedImpactQuery(
        files=["client.py"],
        symbols=["execute"],
        argument_filter="record_outcome",
        workspace_root=str(repo),
        include_db=False,
        include_topology=False,
        include_docs=False,
    )
    engine = UnifiedImpactEngine()
    report = await engine.analyze(query)

    direct_callers = report.impacted_code["direct_callers"]
    assert any("service_a.py" in c for c in direct_callers)
    assert not any("service_b.py" in c for c in direct_callers)

    matched_entity = next(e for e in report.graph_edges if "service_a.py" in e["source"])
    assert matched_entity["resolution_evidence"] == ResolutionEvidence.STATIC_RESOLVED.value
    assert report.answerability == "COMPLETE"
    assert report.resolution_distribution[ResolutionEvidence.STATIC_RESOLVED.value] >= 1


@pytest.mark.asyncio
async def test_dynamic_variable_dispatch_preserves_recall(tmp_path):
    """Proves that callers passing a variable to execute() are NOT silently dropped.
    
    Instead, they are preserved as dynamic_dispatch_candidate with ResolutionEvidence.UNKNOWN
    and tier=UNRESOLVED, triggering PARTIAL_DYNAMIC_GAP answerability.
    """
    repo = tmp_path / "dynamic_test_repo"
    repo.mkdir()

    target = repo / "engine.py"
    target.write_text(
        "def dispatch(command, args):\n"
        "    pass\n",
        encoding="utf-8",
    )

    dynamic_caller = repo / "invoker.py"
    dynamic_caller.write_text(
        "from engine import dispatch\n"
        "def invoke_dynamic(cmd_name):\n"
        "    dispatch(cmd_name, {'key': 1})\n",
        encoding="utf-8",
    )

    query = UnifiedImpactQuery(
        files=["engine.py"],
        symbols=["dispatch"],
        argument_filter="critical_op",
        workspace_root=str(repo),
        include_db=False,
        include_topology=False,
        include_docs=False,
    )
    engine = UnifiedImpactEngine()
    report = await engine.analyze(query)

    assert any("invoker.py" in c for c in report.impacted_code["direct_callers"])
    assert len(report.unresolved_callsites) >= 1
    assert report.unresolved_callsites[0]["file"] == "invoker.py"
    assert "Dynamic parameter" in report.unresolved_callsites[0]["reason"]

    assert report.resolution_distribution[ResolutionEvidence.UNKNOWN.value] >= 1
    assert report.answerability == "PARTIAL_DYNAMIC_GAP"
    assert report.is_partial is True
    assert any(w["code"] == "DYNAMIC_DISPATCH_GAP" for w in report.warnings)


@pytest.mark.asyncio
async def test_getattr_reflection_gap_detection(tmp_path):
    """Proves that dynamic reflection via getattr() emits DYNAMIC_GETATTR_GAP warning and unresolved callsite."""
    repo = tmp_path / "getattr_test_repo"
    repo.mkdir()

    target = repo / "ops.py"
    target.write_text(
        "class Ops:\n"
        "    def sync(self):\n"
        "        pass\n",
        encoding="utf-8",
    )

    reflection_caller = repo / "plugin_loader.py"
    reflection_caller.write_text(
        "from ops import Ops\n"
        "def load_and_run(op_name):\n"
        "    o = Ops()\n"
        "    fn = getattr(o, op_name)\n"
        "    fn()\n",
        encoding="utf-8",
    )

    query = UnifiedImpactQuery(
        files=["ops.py"],
        symbols=["sync"],
        argument_filter="sync",
        workspace_root=str(repo),
        include_db=False,
        include_topology=False,
        include_docs=False,
    )
    engine = UnifiedImpactEngine()
    report = await engine.analyze(query)

    assert any(w["code"] == "DYNAMIC_GETATTR_GAP" for w in report.warnings)
    assert any(u["symbol"] == "getattr" for u in report.unresolved_callsites)
    assert report.answerability == "PARTIAL_DYNAMIC_GAP"


@pytest.mark.asyncio
async def test_alias_tracking_resolves_aliased_calls(tmp_path):
    """Proves that untainted aliasing patterns (e.g. rpc.call = cbm.execute) are tracked and resolved."""
    repo = tmp_path / "alias_test_repo"
    repo.mkdir()

    target = repo / "cbm_client.py"
    target.write_text(
        "class CBMClient:\n"
        "    def execute(self, tool, payload=None):\n"
        "        pass\n",
        encoding="utf-8",
    )

    aliased_caller = repo / "server.py"
    aliased_caller.write_text(
        "from cbm_client import CBMClient\n"
        "cbm = CBMClient()\n"
        "class RPC:\n"
        "    pass\n"
        "rpc = RPC()\n"
        "rpc.call = cbm.execute\n"
        "def handle_outcome():\n"
        "    rpc.call('record_outcome', {'ok': True})\n",
        encoding="utf-8",
    )

    query = UnifiedImpactQuery(
        files=["cbm_client.py"],
        symbols=["execute"],
        argument_filter="record_outcome",
        workspace_root=str(repo),
        include_db=False,
        include_topology=False,
        include_docs=False,
    )
    engine = UnifiedImpactEngine()
    report = await engine.analyze(query)

    assert any("server.py" in c for c in report.impacted_code["direct_callers"])
    assert report.answerability == "COMPLETE"
    assert report.resolution_distribution[ResolutionEvidence.STATIC_RESOLVED.value] >= 1


@pytest.mark.asyncio
async def test_false_contract_producer_attribution_unrelated_module(tmp_path):
    """Proves that an unrelated module sharing a contract key (e.g. 'event_id') is NEVER classified as STATIC_RESOLVED.
    
    Instead, it must be classified as HEURISTIC_TEXTUAL with low confidence (0.45) and tier=INFERRED_CONTRACT.
    """
    repo = tmp_path / "contract_false_test_repo"
    repo.mkdir()

    target = repo / "db.py"
    target.write_text(
        "def _ensure_telemetry_db():\n"
        "    pass\n",
        encoding="utf-8",
    )

    # Unrelated calendar module that happens to have a dictionary with 'event_id'
    unrelated = repo / "calendar_sync.py"
    unrelated.write_text(
        "def sync_meeting(cal_id):\n"
        "    meeting = {'event_id': cal_id, 'attendees': ['alice@corp.com']}\n"
        "    return meeting\n",
        encoding="utf-8",
    )

    query = UnifiedImpactQuery(
        files=["db.py"],
        symbols=["_ensure_telemetry_db"],
        correlation={"contract_key": "event_id"},
        workspace_root=str(repo),
        include_db=False,
        include_topology=False,
        include_docs=False,
    )
    engine = UnifiedImpactEngine()
    report = await engine.analyze(query)

    # Must NOT have any STATIC_RESOLVED edge for calendar_sync
    cal_edges = [e for e in report.graph_edges if "calendar_sync.py" in e["source"]]
    assert len(cal_edges) >= 1
    for edge in cal_edges:
        assert edge["resolution_evidence"] == ResolutionEvidence.HEURISTIC_TEXTUAL.value
        assert edge["confidence"] < 0.50
        assert edge["tier"] == ConfidenceTier.INFERRED_CONTRACT.value
        assert edge["classification"] == "heuristic_contract_edge"


@pytest.mark.asyncio
async def test_shared_contract_key_names_distinguishes_verified_from_unrelated(tmp_path):
    """Proves that shared contract keys correctly distinguish verified consumer-linked producers from unrelated candidates."""
    repo = tmp_path / "shared_contract_repo"
    repo.mkdir()

    target = repo / "telemetry_receiver.py"
    target.write_text(
        "def ingest_event(payload):\n"
        "    eid = payload['event_id']\n",
        encoding="utf-8",
    )

    # Module 1: True producer that imports the receiver
    true_producer = repo / "telemetry_sender.py"
    true_producer.write_text(
        "from telemetry_receiver import ingest_event\n"
        "def send():\n"
        "    ingest_event({'event_id': 'uuid-123'})\n",
        encoding="utf-8",
    )

    # Module 2: Unrelated module using 'event_id' for something else
    unrelated = repo / "billing_invoice.py"
    unrelated.write_text(
        "def record_billing_event(invoice_id):\n"
        "    return {'event_id': invoice_id, 'amount': 99}\n",
        encoding="utf-8",
    )

    query = UnifiedImpactQuery(
        files=["telemetry_receiver.py"],
        symbols=["ingest_event"],
        correlation={"contract_key": "event_id"},
        workspace_root=str(repo),
        include_db=False,
        include_topology=False,
        include_docs=False,
    )
    engine = UnifiedImpactEngine()
    report = await engine.analyze(query)

    # True producer must be STATIC_RESOLVED
    sender_edge = next(e for e in report.graph_edges if "telemetry_sender.py" in e["source"])
    assert sender_edge["resolution_evidence"] == ResolutionEvidence.STATIC_RESOLVED.value
    assert sender_edge["confidence"] >= 0.85

    # Unrelated billing module must be HEURISTIC_TEXTUAL
    billing_edge = next(e for e in report.graph_edges if "billing_invoice.py" in e["source"])
    assert billing_edge["resolution_evidence"] == ResolutionEvidence.HEURISTIC_TEXTUAL.value
    assert billing_edge["confidence"] < 0.50


@pytest.mark.asyncio
async def test_alias_reassignment_prevents_false_static_resolution(tmp_path):
    """Proves that reassigning an alias (e.g. rpc.call = mock) prevents false STATIC_RESOLVED claims."""
    repo = tmp_path / "reassigned_alias_repo"
    repo.mkdir()

    target = repo / "client.py"
    target.write_text(
        "class Client:\n"
        "    def execute(self, tool, payload=None):\n"
        "        pass\n",
        encoding="utf-8",
    )

    # Module where alias is reassigned to something else
    reassigned_caller = repo / "test_driver.py"
    reassigned_caller.write_text(
        "from client import Client\n"
        "cbm = Client()\n"
        "class RPC:\n"
        "    pass\n"
        "rpc = RPC()\n"
        "rpc.call = cbm.execute\n"
        "def run_test():\n"
        "    rpc.call = lambda *a, **k: None\n"  # Reassignment!
        "    rpc.call('record_outcome', {'ok': True})\n",
        encoding="utf-8",
    )

    query = UnifiedImpactQuery(
        files=["client.py"],
        symbols=["execute"],
        argument_filter="record_outcome",
        workspace_root=str(repo),
        include_db=False,
        include_topology=False,
        include_docs=False,
    )
    engine = UnifiedImpactEngine()
    report = await engine.analyze(query)

    # Reassigned alias must trigger ALIAS_REASSIGNMENT_GAP warning
    assert any(w["code"] == "ALIAS_REASSIGNMENT_GAP" for w in report.warnings)
    # Must be recorded in unresolved callsites
    assert any("reassigned" in u["reason"] for u in report.unresolved_callsites)
    assert report.answerability == "PARTIAL_DYNAMIC_GAP"
    # Must NOT have STATIC_RESOLVED edge for the reassigned call
    for edge in report.graph_edges:
        if "test_driver.py" in edge["source"] and "record_outcome" in edge.get("evidence", ""):
            assert edge["resolution_evidence"] == ResolutionEvidence.UNKNOWN.value


@pytest.mark.asyncio
async def test_unknown_dynamic_targets_and_shadowing(tmp_path):
    """Proves that local function parameter shadowing an alias object is treated as dynamic / unknown."""
    repo = tmp_path / "shadowing_repo"
    repo.mkdir()

    target = repo / "client.py"
    target.write_text(
        "class Client:\n"
        "    def execute(self, tool, payload=None):\n"
        "        pass\n",
        encoding="utf-8",
    )

    caller = repo / "delegator.py"
    caller.write_text(
        "from client import Client\n"
        "cbm = Client()\n"
        "class RPC:\n"
        "    pass\n"
        "rpc = RPC()\n"
        "rpc.call = cbm.execute\n"
        "def handle_dynamic_rpc(rpc):\n"  # 'rpc' shadows module-level alias!
        "    rpc.call('record_outcome')\n",
        encoding="utf-8",
    )

    query = UnifiedImpactQuery(
        files=["client.py"],
        symbols=["execute"],
        argument_filter="record_outcome",
        workspace_root=str(repo),
        include_db=False,
        include_topology=False,
        include_docs=False,
    )
    engine = UnifiedImpactEngine()
    report = await engine.analyze(query)

    # Parameter shadowing must make object identity ambiguous
    assert any(w["code"] == "ALIAS_REASSIGNMENT_GAP" for w in report.warnings)
    assert report.answerability == "PARTIAL_DYNAMIC_GAP"


@pytest.mark.asyncio
async def test_backward_compatible_requests_without_argument_filter(tmp_path):
    """Proves that queries without argument_filter remain 100% backward compatible."""
    repo = tmp_path / "compat_test_repo"
    repo.mkdir()

    target = repo / "calculator.py"
    target.write_text(
        "def compute(a, b):\n"
        "    return a + b\n",
        encoding="utf-8",
    )

    caller = repo / "main.py"
    caller.write_text(
        "from calculator import compute\n"
        "def run():\n"
        "    return compute(1, 2)\n",
        encoding="utf-8",
    )

    query = UnifiedImpactQuery(
        files=["calculator.py"],
        symbols=["compute"],
        argument_filter=None,  # No argument filter
        workspace_root=str(repo),
        include_db=False,
        include_topology=False,
        include_docs=False,
    )
    engine = UnifiedImpactEngine()
    report = await engine.analyze(query)

    assert any("main.py" in c for c in report.impacted_code["direct_callers"])
    assert report.answerability == "COMPLETE"
    assert report.resolution_distribution[ResolutionEvidence.STATIC_RESOLVED.value] >= 1
    assert report.is_partial is False


def test_consumer_backward_compatibility():
    """Proves that all existing Phase 8 fields and types are preserved and backward compatible."""
    report = UnifiedImpactReport(
        target_files=["models.py"],
        target_symbols=["get_item"],
        risk_score=0.35,
        risk_level="medium",
        summary="Test report",
    )
    d = report.to_dict()

    # Existing Phase 8 keys
    assert "target_files" in d
    assert "target_symbols" in d
    assert "impacted_services" in d
    assert "impacted_routes" in d
    assert "impacted_databases" in d
    assert "impacted_code" in d
    assert "impacted_docs" in d
    assert "graph_edges" in d
    assert "warnings" in d
    assert "risk_score" in d
    assert "risk_level" in d
    assert "risk_assessment" in d
    assert "summary" in d
    assert "is_partial" in d
    assert "truncated" in d

    # Phase 9A new keys
    assert "answerability" in d
    assert d["answerability"] == "COMPLETE"
    assert "unresolved_callsites" in d
    assert isinstance(d["unresolved_callsites"], list)
    assert "resolution_distribution" in d
    assert isinstance(d["resolution_distribution"], dict)

    # Serialization check
    json_str = json.dumps(d)
    assert "COMPLETE" in json_str
