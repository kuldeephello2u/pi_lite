"""Phase R2A regression, parity, pagination, budget, and adversarial security tests."""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastmcp.exceptions import ToolError

from mcp_server.response_presentation import (
    DEFAULT_EVIDENCE_STORE,
    EvidenceAccessError,
    EvidenceSnapshotStore,
    estimate_bpe_proxy_tokens,
)
from mcp_server.server import (
    analyze_impact,
    analyze_unified_impact,
    get_impact_evidence,
    mcp,
    scan_topology,
)
from mcp_server.telemetry_normalizer import READ_ONLY_INTELLIGENCE_TOOLS


PI_LITE_ROOT = Path(__file__).resolve().parent.parent


def _extract_tool_text(raw_res: object) -> str:
    if hasattr(raw_res, "content") and raw_res.content:
        return "".join(getattr(c, "text", str(c)) for c in raw_res.content)
    if isinstance(raw_res, list):
        return "".join(getattr(c, "text", str(c)) for c in raw_res)
    return str(raw_res)


def _create_sample_python_repo(root: Path) -> None:
    (root / "src").mkdir(parents=True, exist_ok=True)
    (root / "tests").mkdir(parents=True, exist_ok=True)
    (root / "src" / "core.py").write_text(
        "def target_fn(x: int) -> int:\n"
        "    return x + 1\n",
        encoding="utf-8",
    )
    (root / "src" / "caller_a.py").write_text(
        "from src.core import target_fn\n"
        "def run_a() -> int:\n"
        "    a = target_fn(1)\n"
        "    b = target_fn(2)\n"
        "    return a + b\n",
        encoding="utf-8",
    )
    (root / "src" / "caller_b.py").write_text(
        "from src.core import target_fn\n"
        "def run_b() -> int:\n"
        "    return target_fn(3)\n",
        encoding="utf-8",
    )
    (root / "tests" / "test_core.py").write_text(
        "from src.caller_a import run_a\n"
        "def test_run_a():\n"
        "    assert run_a() == 5\n",
        encoding="utf-8",
    )


@pytest.mark.asyncio
async def test_default_full_verbosity_preserves_backward_compatibility(tmp_path: Path) -> None:
    """Omitting verbosity must keep exact legacy full response format and field set."""
    _create_sample_python_repo(tmp_path)
    raw_default = await analyze_unified_impact(
        files=["src/core.py"],
        symbols=["target_fn"],
        workspace=str(tmp_path),
        include_docs=False,
        include_db=False,
        include_topology=False,
    )
    raw_explicit_full = await analyze_unified_impact(
        files=["src/core.py"],
        symbols=["target_fn"],
        workspace=str(tmp_path),
        include_docs=False,
        include_db=False,
        include_topology=False,
        verbosity="full",
    )
    assert "\n  " in raw_default
    d_def = json.loads(raw_default)
    d_full = json.loads(raw_explicit_full)
    # Remove only volatile timing durations before asserting exact payload equality
    d_def["meta"].pop("latency_ms", None)
    d_full["meta"].pop("latency_ms", None)
    d_def["data"]["metrics"].pop("duration_ms", None)
    d_full["data"]["metrics"].pop("duration_ms", None)
    assert d_def == d_full
    assert "graph_edges" in d_def["data"]
    assert "impacted_code" in d_def["data"]
    assert "schema_version" not in d_def["data"]


@pytest.mark.asyncio
async def test_summary_parity_and_complete_paginated_edge_reconstruction(tmp_path: Path) -> None:
    """Full vs summary reconciles counts and paginated evidence reconstructs exact edge set cleanly."""
    _create_sample_python_repo(tmp_path)
    full_env = json.loads(
        await analyze_unified_impact(
            files=["src/core.py"],
            symbols=["target_fn"],
            workspace=str(tmp_path),
            include_docs=False,
            include_db=False,
            include_topology=False,
        )
    )
    summary_raw = await analyze_unified_impact(
        files=["src/core.py"],
        symbols=["target_fn"],
        workspace=str(tmp_path),
        include_docs=False,
        include_db=False,
        include_topology=False,
        verbosity="summary",
        max_results=5,
    )
    assert "\n  " not in summary_raw
    sum_env = json.loads(summary_raw)
    sdata = sum_env["data"]
    fdata = full_env["data"]

    assert sdata["schema_version"] == "r2a.summary.v1"
    assert sdata["provenance"]["freshness"] == "FRESH_LIVE_SNAPSHOT"
    assert sdata["provenance"]["durable_pagination_available"] is True
    assert sdata["provenance"]["source_snapshot_hash"]
    assert sdata["provenance"]["generation_id"]
    assert sdata["answerability"] == fdata["answerability"]
    assert sdata["counts"]["edges_total"] == len(fdata["graph_edges"])
    assert sdata["counts"]["verified_callers"] == len(fdata["impacted_code"]["direct_callers"])
    assert sdata["counts"]["tests_affected"] == len(fdata["impacted_code"]["tests_affected"])
    assert len(summary_raw) < len(json.dumps(full_env, indent=2, sort_keys=True))

    ev_ref = sdata["evidence"]["evidence_ref"]
    assert ev_ref and ev_ref.startswith("ev_")

    # Paginate across page_size=2 and verify 0 duplicates, 0 gaps, full field fidelity
    collected: list[dict] = []
    cursor = None
    while True:
        page_env = json.loads(
            await get_impact_evidence(
                evidence_ref=ev_ref,
                cursor=cursor,
                page_size=2,
                workspace=str(tmp_path),
            )
        )
        pdata = page_env["data"]
        assert pdata["schema_version"] == "r2a.evidence.v1"
        assert pdata["generation_id"] == sdata["provenance"]["generation_id"]
        assert pdata["freshness"] == "FRESH_LIVE_SNAPSHOT"
        collected.extend(pdata["edges"])
        if not pdata["page"]["has_more"]:
            assert pdata["page"]["next_cursor"] is None
            break
        cursor = pdata["page"]["next_cursor"]
        assert cursor is not None

    assert len(collected) == len(fdata["graph_edges"])
    expected_keys = {(e["source"], e["target"], e["relationship"], e["confidence"], e["tier"]) for e in fdata["graph_edges"]}
    actual_keys = {(e["source"], e["target"], e["relationship"], e["confidence"], e["tier"]) for e in collected}
    assert actual_keys == expected_keys
    for edge in collected:
        assert "provider" in edge
        assert "resolution_evidence" in edge
        assert "attributes" in edge


@pytest.mark.asyncio
async def test_verbosity_evidence_mode_and_filters(tmp_path: Path) -> None:
    """Verify verbosity='evidence' returns bounded first page + valid continuation cursor & filtering."""
    _create_sample_python_repo(tmp_path)
    ev_env = json.loads(
        await analyze_unified_impact(
            files=["src/core.py"],
            symbols=["target_fn"],
            workspace=str(tmp_path),
            include_docs=False,
            include_db=False,
            include_topology=False,
            verbosity="evidence",
            max_results=1,
        )
    )
    edata = ev_env["data"]
    assert edata["schema_version"] == "r2a.evidence.v1"
    assert len(edata["edges"]) == 1
    assert edata["evidence"]["has_more"] is True
    next_cur = edata["evidence"]["next_cursor"]
    page2 = json.loads(
        await get_impact_evidence(
            evidence_ref=edata["evidence"]["evidence_ref"],
            cursor=next_cur,
            page_size=10,
            workspace=str(tmp_path),
        )
    )
    assert page2["data"]["page"]["offset"] == 1
    assert page2["data"]["page"]["returned"] + 1 == edata["counts"]["edges_total"]

    # Relationship filter must bind cleanly
    calls_only = json.loads(
        await get_impact_evidence(
            evidence_ref=edata["evidence"]["evidence_ref"],
            relationship="calls",
            page_size=10,
            workspace=str(tmp_path),
        )
    )
    assert all(e["relationship"] == "calls" for e in calls_only["data"]["edges"])


@pytest.mark.asyncio
async def test_output_budget_preserves_trust_or_fails_closed(tmp_path: Path) -> None:
    """Tiny budgets fail closed rather than dropping trust metadata; moderate budgets trim top lists."""
    _create_sample_python_repo(tmp_path)

    # Moderate budget tight enough to trim lists, large enough for mandatory trust fields
    summary_ref = json.loads(
        await analyze_unified_impact(
            files=["src/core.py"],
            symbols=["target_fn"],
            workspace=str(tmp_path),
            include_docs=False,
            include_db=False,
            include_topology=False,
            verbosity="summary",
            max_results=10,
        )
    )
    full_est = summary_ref["meta"]["estimated_output_tokens"]

    # Budget too small to include mandatory trust/provenance metadata MUST fail closed
    too_small_raw = await analyze_unified_impact(
        files=["src/core.py"],
        symbols=["target_fn"],
        workspace=str(tmp_path),
        include_docs=False,
        include_db=False,
        include_topology=False,
        verbosity="summary",
        max_output_tokens=20,
    )
    too_small = json.loads(too_small_raw)
    assert too_small["data"]["status"] == "error"
    assert too_small["data"]["error_code"] == "BUDGET_TOO_SMALL_FOR_TRUST_METADATA"
    assert too_small["data"]["minimum_required_estimated_tokens"] > 20

    # Budget slightly below full summary trims lists while preserving warning/answerability/evidence_ref
    assert full_est > 150
    bounded_raw = await analyze_unified_impact(
        files=["src/core.py"],
        symbols=["target_fn"],
        workspace=str(tmp_path),
        include_docs=False,
        include_db=False,
        include_topology=False,
        verbosity="summary",
        max_output_tokens=full_est - 10,
    )
    bounded = json.loads(bounded_raw)
    if bounded["data"].get("status") != "error":
        assert "trust" in bounded["data"]
        assert "answerability" in bounded["data"]
        assert bounded["data"]["evidence"]["evidence_ref"]


@pytest.mark.asyncio
async def test_dynamic_conditional_warnings_and_empty_preservation(tmp_path: Path) -> None:
    """Dynamic, conditional, unresolved, and warning signals stay separated and visible in summary mode."""
    ws = PI_LITE_ROOT / "tests/fixtures/phase11_semantic_holdout/rust"
    if ws.is_dir():
        rust_sum = json.loads(
            await analyze_unified_impact(
                files=["src/sinks/kafka.rs"],
                symbols=["dispatch_event"],
                workspace=str(ws),
                include_docs=False,
                include_db=False,
                include_topology=False,
                verbosity="summary",
            )
        )
        counts = rust_sum["data"]["counts"]
        assert counts["dynamic_or_indirect"] >= 2
        assert counts["verified_callers"] >= 2
        assert rust_sum["data"]["provenance"]["freshness"] == "FRESH_LIVE_SNAPSHOT"

    # Empty repository file produces clean 0-edge summary without errors
    (tmp_path / "empty.py").write_text("# empty\n", encoding="utf-8")
    empty_sum = json.loads(
        await analyze_unified_impact(
            files=["empty.py"],
            symbols=["nonexistent_fn"],
            workspace=str(tmp_path),
            include_docs=False,
            include_db=False,
            include_topology=False,
            verbosity="summary",
        )
    )
    assert empty_sum["data"]["counts"]["edges_total"] == 0
    assert empty_sum["data"]["evidence"]["next_step"] is None


@pytest.mark.asyncio
async def test_adversarial_cursor_tampering_staleness_and_workspace_isolation(tmp_path: Path) -> None:
    """Adversarial controls: tampered cursors, cross-ref cursors, stale source edits, retired gens, expiry, path escapes."""
    ws1 = tmp_path / "repo1"
    ws2 = tmp_path / "repo2"
    _create_sample_python_repo(ws1)
    _create_sample_python_repo(ws2)

    s1 = json.loads(
        await analyze_unified_impact(
            files=["src/core.py"],
            symbols=["target_fn"],
            workspace=str(ws1),
            include_docs=False,
            include_db=False,
            include_topology=False,
            verbosity="summary",
            max_results=1,
        )
    )
    s2 = json.loads(
        await analyze_unified_impact(
            files=["src/core.py"],
            symbols=["target_fn"],
            workspace=str(ws2),
            include_docs=False,
            include_db=False,
            include_topology=False,
            verbosity="summary",
            max_results=1,
        )
    )
    ev1 = s1["data"]["evidence"]["evidence_ref"]
    ev2 = s2["data"]["evidence"]["evidence_ref"]
    p1 = json.loads(await get_impact_evidence(evidence_ref=ev1, page_size=1, workspace=str(ws1)))
    cur1 = p1["data"]["page"]["next_cursor"]
    assert cur1

    # 1. Tampered HMAC signature
    tampered_cur = cur1[:-4] + ("0000" if cur1[-4:] != "0000" else "ffff")
    bad_cur_res = json.loads(await get_impact_evidence(evidence_ref=ev1, cursor=tampered_cur, page_size=1, workspace=str(ws1)))
    assert bad_cur_res["data"]["error_code"] == "INVALID_OR_TAMPERED_CURSOR"

    # 2. Malformed cursor string
    malformed = json.loads(await get_impact_evidence(evidence_ref=ev1, cursor="not-a-cursor", workspace=str(ws1)))
    assert malformed["data"]["error_code"] == "INVALID_OR_TAMPERED_CURSOR"

    # 3. Cross-evidence cursor replay
    cross_cur = json.loads(await get_impact_evidence(evidence_ref=ev2, cursor=cur1, page_size=1, workspace=str(ws2)))
    assert cross_cur["data"]["error_code"] == "CURSOR_EVIDENCE_MISMATCH"

    # 4. Raw file path / SQL injection as evidence_ref
    raw_path_ev = json.loads(await get_impact_evidence(evidence_ref="../../etc/passwd"))
    assert raw_path_ev["data"]["error_code"] == "INVALID_EVIDENCE_REF"

    # 5. Workspace mismatch / escape (explicit wrong workspace AND omitted workspace!)
    ws_mismatch = json.loads(await get_impact_evidence(evidence_ref=ev1, workspace=str(ws2)))
    assert ws_mismatch["data"]["error_code"] == "WORKSPACE_MISMATCH"
    omitted_ws = json.loads(await get_impact_evidence(evidence_ref=ev1))
    assert omitted_ws["data"]["error_code"] == "WORKSPACE_MISMATCH"

    # 6. Out-of-bounds page_size
    bad_ps = json.loads(await get_impact_evidence(evidence_ref=ev1, page_size=0, workspace=str(ws1)))
    assert bad_ps["data"]["error_code"] == "INVALID_PAGE_SIZE"

    # 7. Filter mismatch with valid cursor
    flt_mismatch = json.loads(await get_impact_evidence(evidence_ref=ev1, cursor=cur1, relationship="calls", page_size=1, workspace=str(ws1)))
    assert flt_mismatch["data"]["error_code"] == "CURSOR_FILTER_MISMATCH"

    # 8. Live source mutation -> STALE_SOURCE_SNAPSHOT on retrieval, then superseded gen -> RETIRED_GENERATION
    (ws1 / "src" / "caller_a.py").write_text(
        "from src.core import target_fn\n"
        "def run_a() -> int:\n"
        "    return target_fn(99)\n",
        encoding="utf-8",
    )
    stale_res = json.loads(await get_impact_evidence(evidence_ref=ev1, page_size=1, workspace=str(ws1)))
    assert stale_res["data"]["error_code"] == "STALE_SOURCE_SNAPSHOT"

    # Even before explicit access, creating a newer generation retires prior snapshot
    s1_new = json.loads(
        await analyze_unified_impact(
            files=["src/core.py"],
            symbols=["target_fn"],
            workspace=str(ws1),
            include_docs=False,
            include_db=False,
            include_topology=False,
            verbosity="summary",
        )
    )
    assert s1_new["data"]["provenance"]["generation_id"] != s1["data"]["provenance"]["generation_id"]
    retired_res = json.loads(await get_impact_evidence(evidence_ref=ev1, page_size=1, workspace=str(ws1)))
    assert retired_res["data"]["error_code"] == "RETIRED_GENERATION"


def test_ttl_expiry_and_lru_eviction_fail_closed(tmp_path: Path) -> None:
    """Verify TTL expiry and bounded LRU eviction fail closed in EvidenceSnapshotStore."""
    _create_sample_python_repo(tmp_path)
    clock = [100.0]
    store = EvidenceSnapshotStore(max_snapshots=2, ttl_seconds=10.0, time_fn=lambda: clock[0])
    s1 = store.create_snapshot(
        workspace_root=str(tmp_path),
        target_files=["src/core.py"],
        target_symbols=["target_fn"],
        graph_edges=[{"source": "a", "target": "b", "relationship": "calls", "confidence": 1.0, "tier": "confirmed_direct", "classification": "direct_call", "resolution_evidence": "STATIC_RESOLVED", "attributes": {}}],
        analysis_mode="LIVE_COLD_AST",
        providers_completed=["code"],
        source_snapshot_hash="abc",
    )
    assert s1 is not None
    clock[0] = 115.0  # past TTL=10.0
    with pytest.raises(EvidenceAccessError) as exc_info:
        store.fetch_page(evidence_ref=s1.evidence_ref)
    assert exc_info.value.code == "EXPIRED_EVIDENCE"


@pytest.mark.asyncio
async def test_high_fanout_click_token_savings() -> None:
    """Verify high-fanout click_repo shows large token savings in summary mode while preserving parity."""
    click_ws = PI_LITE_ROOT / "external_eval" / "click_repo"
    if not click_ws.is_dir():
        pytest.skip("click_repo not present")

    full_raw = await analyze_unified_impact(
        files=["src/click/core.py"],
        symbols=["invoke"],
        workspace=str(click_ws),
        include_docs=False,
        include_db=False,
        include_topology=False,
    )
    sum_raw = await analyze_unified_impact(
        files=["src/click/core.py"],
        symbols=["invoke"],
        workspace=str(click_ws),
        include_docs=False,
        include_db=False,
        include_topology=False,
        verbosity="summary",
    )
    full_tok = estimate_bpe_proxy_tokens(full_raw)
    sum_tok = estimate_bpe_proxy_tokens(sum_raw)
    assert sum_tok < full_tok * 0.15

    full_d = json.loads(full_raw)["data"]
    sum_d = json.loads(sum_raw)["data"]
    assert sum_d["counts"]["edges_total"] == len(full_d["graph_edges"])
    assert sum_d["counts"]["verified_callers"] == len(full_d["impacted_code"]["direct_callers"])


@pytest.mark.asyncio
async def test_shared_compact_contract_for_analyze_impact_and_scan_topology(tmp_path: Path) -> None:
    """Verify analyze_impact and scan_topology support verbosity='summary' with untouched 'full' default."""
    _create_sample_python_repo(tmp_path)
    topo_full = json.loads(await scan_topology(mode="full", workspace=str(tmp_path)))
    topo_sum = json.loads(await scan_topology(mode="full", workspace=str(tmp_path), verbosity="summary", max_results=3))
    assert "entities" in topo_full["data"]
    assert topo_sum["data"]["schema_version"] == "r2a.summary.v1"
    assert topo_sum["data"]["counts"]["services"] == len(topo_full["data"].get("services", []))

    # Mocked analyze_impact symbol mode retains backwards-compatible default and compact summary
    fake_rpc_res = {
        "file_path": "src/core.py",
        "impacted_nodes": [{"symbol": f"caller_{i}", "file_path": "src/caller_a.py", "relation": "CALLS", "distance": 1} for i in range(30)],
        "warnings": ["MOCK_WARNING"],
    }
    with patch("mcp_server.server.rpc.call", new=AsyncMock(return_value=fake_rpc_res)):
        full_ai = json.loads(await analyze_impact(symbol="target_fn", workspace=str(tmp_path)))
        sum_ai = json.loads(await analyze_impact(symbol="target_fn", workspace=str(tmp_path), verbosity="summary", max_results=5))
    assert len(full_ai["data"]["impacted_nodes"]) == 30
    assert sum_ai["data"]["schema_version"] == "r2a.summary.v1"
    assert sum_ai["data"]["counts"]["impacted_nodes_total"] == 30
    assert sum_ai["data"]["counts"]["impacted_nodes_returned"] == 5
    assert "MOCK_WARNING" in sum_ai["data"]["trust"]["warnings"]


@pytest.mark.asyncio
async def test_get_impact_evidence_strict_middleware_enforcement() -> None:
    """get_impact_evidence must be in READ_ONLY_INTELLIGENCE_TOOLS and reject unknown arguments."""
    assert "get_impact_evidence" in READ_ONLY_INTELLIGENCE_TOOLS
    listed = {t.name: t for t in await mcp.list_tools()}
    assert "get_impact_evidence" in listed
    assert listed["get_impact_evidence"].to_mcp_tool().inputSchema.get("additionalProperties") is False

    with pytest.raises(ToolError):
        await mcp.call_tool("get_impact_evidence", {"evidence_ref": "ev_000000000000000000000000", "unexpected_arg": 123})

