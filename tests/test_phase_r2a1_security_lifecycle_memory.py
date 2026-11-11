"""Phase R2A.1 Final Certification Suite: Bounded Memory, Authorization, Lifecycle, and Compatibility."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import tracemalloc

import pytest

from mcp_server.response_presentation import (
    DEFAULT_MAX_SINGLE_SNAPSHOT_BYTES,
    DEFAULT_MAX_SNAPSHOT_BYTES,
    DEFAULT_MAX_SNAPSHOTS,
    EvidenceAccessError,
    EvidenceSnapshotStore,
    build_unified_impact_summary_payload,
)
from mcp_server.semantic_index.fingerprint import capture_source_snapshot
from mcp_server.server import (
    analyze_impact,
    analyze_unified_impact,
    get_impact_evidence,
    mcp,
    scan_topology,
)


def _make_edges(count: int, tag: str = "e") -> list[dict]:
    return [
        {
            "source": f"symbol:caller_{tag}_{i}@src/mod_{i % 10}.py",
            "target": "symbol:target_fn@src/core.py",
            "relationship": "calls" if i % 4 else "dispatches_indirect",
            "confidence": 1.0 if i % 4 else 0.85,
            "tier": "confirmed_direct" if i % 4 else "confirmed_transitive",
            "severity": "medium",
            "evidence": f"Callsite #{i} in {tag}",
            "classification": "direct_call" if i % 4 else "indirect_dispatch",
            "hop_distance": 1,
            "resolution_evidence": "STATIC_RESOLVED",
            "is_conditional": bool(i % 7 == 0),
            "attributes": {"line_number": i + 1, "tag": tag},
        }
        for i in range(count)
    ]


def _make_repo(root: Path, value: int = 1) -> None:
    (root / "src").mkdir(parents=True, exist_ok=True)
    (root / "src" / "core.py").write_text(f"def target_fn(x):\n    return x + {value}\n", encoding="utf-8")
    (root / "src" / "caller.py").write_text(
        "from src.core import target_fn\n"
        "def run_a():\n    return target_fn(1)\n"
        "def run_b():\n    return target_fn(2)\n"
        "def run_c():\n    return target_fn(3)\n",
        encoding="utf-8",
    )


# ---------------------------------------------------------------------------
# Workstream A: Bounded Snapshot Memory & Stress Lifecycle
# ---------------------------------------------------------------------------
def test_workstream_a_single_oversized_snapshot_fails_closed(tmp_path: Path) -> None:
    """Single snapshot exceeding max_single_snapshot_bytes must fail closed without storing into RAM."""
    _make_repo(tmp_path)
    store = EvidenceSnapshotStore(
        max_snapshots=8,
        max_total_bytes=128 * 1024,
        max_single_snapshot_bytes=32 * 1024,
    )
    large_edges = _make_edges(500, "huge")  # ~300+ KB > 32 KB single limit

    report_dict = {
        "target_files": ["src/core.py"],
        "target_symbols": ["target_fn"],
        "graph_edges": large_edges,
        "impacted_code": {"direct_callers": ["src/caller.py::run_a"], "tests_affected": [], "heuristic_candidates": []},
        "warnings": [],
        "unresolved_callsites": [],
        "providers_completed": ["code"],
        "providers_failed": [],
        "answerability": "COMPLETE",
        "risk_score": 0.5,
        "resolution_distribution": {"STATIC_RESOLVED": len(large_edges)},
    }
    data, _ = build_unified_impact_summary_payload(
        report_dict=report_dict,
        summary_text="Huge snapshot",
        workspace_root=str(tmp_path),
        risk_level="medium",
        actions=[],
        verbosity="summary",
        store=store,
    )
    assert data["evidence"]["available"] is False
    assert data["evidence"]["evidence_ref"] is None
    assert data["evidence"]["reason"] == "EVIDENCE_SNAPSHOT_EXCEEDS_MEMORY_BUDGET"
    assert data["provenance"]["durable_pagination_available"] is False
    assert data["provenance"]["freshness"] == "FRESH_LIVE_SNAPSHOT"

    stats = store.get_stats()
    assert stats["snapshot_count"] == 0
    assert stats["total_bytes"] == 0
    assert stats["rejected_oversized_count"] == 1


def test_workstream_a_byte_budget_eviction_retirement_release_and_64_cap(tmp_path: Path) -> None:
    """Verify 64-snapshot + total-byte budgets, retirement heap release, TTL purge, and evicted refs."""
    _make_repo(tmp_path)
    snap_hash = capture_source_snapshot(tmp_path, allow_non_git_walk=True).digest()
    clock = [1000.0]
    store = EvidenceSnapshotStore(
        max_snapshots=DEFAULT_MAX_SNAPSHOTS,
        max_total_bytes=512 * 1024,  # 512 KiB strict cap for stress test
        max_single_snapshot_bytes=128 * 1024,
        ttl_seconds=900.0,
        time_fn=lambda: clock[0],
    )
    refs: list[str] = []
    tracemalloc.start()
    for idx in range(64):
        s = store.create_snapshot(
            workspace_root=str(tmp_path),
            target_files=[f"src/f{idx}.py"],
            target_symbols=[f"sym_{idx}"],
            graph_edges=_make_edges(60, f"batch_{idx}"),
            analysis_mode="LIVE_COLD_AST",
            providers_completed=["code"],
            source_snapshot_hash=snap_hash,
        )
        assert s is not None
        refs.append(s.evidence_ref)
        st = store.get_stats()
        assert st["total_bytes"] <= 512 * 1024
        assert st["snapshot_count"] <= DEFAULT_MAX_SNAPSHOTS
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    final_st = store.get_stats()
    assert final_st["evicted_lru_count"] > 0
    assert final_st["total_bytes"] <= 512 * 1024
    # Oldest evicted reference must fail closed
    with pytest.raises(EvidenceAccessError) as exc_ev:
        store.fetch_page(evidence_ref=refs[0], workspace=str(tmp_path))
    assert exc_ev.value.code == "MISSING_OR_EXPIRED_EVIDENCE"

    # Superseding generation immediately releases retired snapshot bytes
    newest_ref = refs[-1]
    bytes_before_retire = store.get_stats()["total_bytes"]
    assert store.retire_generation(newest_ref, reason="TEST_RETIRE") is True
    bytes_after_retire = store.get_stats()["total_bytes"]
    assert bytes_after_retire < bytes_before_retire
    with pytest.raises(EvidenceAccessError) as exc_ret:
        store.fetch_page(evidence_ref=newest_ref, workspace=str(tmp_path))
    assert exc_ret.value.code == "RETIRED_GENERATION"

    # Advancing past TTL purges all expired bytes
    clock[0] = 2000.0
    s_new = store.create_snapshot(
        workspace_root=str(tmp_path),
        target_files=["src/core.py"],
        target_symbols=["target_fn"],
        graph_edges=_make_edges(10, "fresh"),
        analysis_mode="LIVE_COLD_AST",
        providers_completed=["code"],
        source_snapshot_hash=snap_hash,
    )
    assert s_new is not None
    after_ttl_st = store.get_stats()
    assert after_ttl_st["active_count"] == 1
    assert after_ttl_st["expired_purged_count"] > 0
    assert after_ttl_st["total_bytes"] == s_new.estimated_bytes


def test_workstream_a_64_default_store_retention_memory_measurement(tmp_path: Path) -> None:
    """Measure deep bytes and tracemalloc peak when retaining 64 realistic large snapshots in default budget."""
    _make_repo(tmp_path)
    snap_hash = capture_source_snapshot(tmp_path, allow_non_git_walk=True).digest()
    store = EvidenceSnapshotStore()  # Uses DEFAULT_MAX_SNAPSHOTS=64, DEFAULT_MAX_SNAPSHOT_BYTES=64 MiB
    assert store._max_snapshots == 64
    assert store._max_total_bytes == DEFAULT_MAX_SNAPSHOT_BYTES
    assert store._max_single_snapshot_bytes == DEFAULT_MAX_SINGLE_SNAPSHOT_BYTES

    tracemalloc.start()
    for idx in range(64):
        snap = store.create_snapshot(
            workspace_root=str(tmp_path),
            target_files=[f"src/file_{idx}.py"],
            target_symbols=[f"fn_{idx}"],
            graph_edges=_make_edges(200, f"m64_{idx}"),
            analysis_mode="LIVE_COLD_AST",
            providers_completed=["code"],
            source_snapshot_hash=snap_hash,
        )
        assert snap is not None
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    st = store.get_stats()
    assert st["snapshot_count"] == 64
    assert st["total_bytes"] <= DEFAULT_MAX_SNAPSHOT_BYTES
    assert peak < 40 * 1024 * 1024


def test_workstream_a_concurrent_sessions_bounded(tmp_path: Path) -> None:
    """Multiple concurrent threads writing and paging never breach store capacity or raise races."""
    _make_repo(tmp_path)
    snap_hash = capture_source_snapshot(tmp_path, allow_non_git_walk=True).digest()
    store = EvidenceSnapshotStore(max_snapshots=16, max_total_bytes=4 * 1024 * 1024)
    edges = _make_edges(40, "concurrent")

    def _worker(tid: int) -> None:
        s = store.create_snapshot(
            workspace_root=str(tmp_path),
            target_files=[f"src/w_{tid}.py"],
            target_symbols=["target_fn"],
            graph_edges=edges,
            analysis_mode="LIVE_COLD_AST",
            providers_completed=["code"],
            source_snapshot_hash=snap_hash,
            session_id=f"sess_{tid}",
        )
        assert s is not None
        try:
            page = store.fetch_page(
                evidence_ref=s.evidence_ref,
                page_size=10,
                workspace=str(tmp_path),
                session_id=f"sess_{tid}",
            )
            assert page["page"]["returned"] == 10
        except EvidenceAccessError as e:
            # LRU eviction under heavy concurrency is valid; corruption/mismatch is not
            assert e.code == "MISSING_OR_EXPIRED_EVIDENCE"

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(_worker, range(48)))

    st = store.get_stats()
    assert st["snapshot_count"] <= 16
    assert st["total_bytes"] <= 4 * 1024 * 1024


# ---------------------------------------------------------------------------
# Workstream B: Workspace Authorization & Boundary Hardening
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_workstream_b_workspace_isolation_symlinks_relocation_and_sessions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify symlinks, aliases, omitted workspace, relocation, metadata edits, and session boundaries."""
    ws_a = tmp_path / "ws_a"
    ws_b = tmp_path / "ws_b"
    _make_repo(ws_a, 1)
    _make_repo(ws_b, 2)

    ws_symlink = tmp_path / "ws_a_link"
    os.symlink(ws_a, ws_symlink)

    sum_a = json.loads(
        await analyze_unified_impact(
            files=["src/core.py"],
            symbols=["target_fn"],
            workspace=str(ws_a),
            session_id="session_alpha",
            include_docs=False,
            include_db=False,
            include_topology=False,
            verbosity="summary",
        )
    )
    ev_a = sum_a["data"]["evidence"]["evidence_ref"]
    assert ev_a

    # 1. Valid canonical alias (`ws_a/./src/..`) with matching session succeeds
    alias_path = str(ws_a / "src" / "..")
    ok_page = json.loads(
        await get_impact_evidence(
            evidence_ref=ev_a,
            page_size=2,
            workspace=alias_path,
            session_id="session_alpha",
        )
    )
    assert ok_page["data"]["page"]["returned"] == 2

    # 2. Copied ref with omitted workspace fails closed when active default root != ws_a
    omitted = json.loads(await get_impact_evidence(evidence_ref=ev_a, session_id="session_alpha"))
    assert omitted["data"]["error_code"] == "WORKSPACE_MISMATCH"

    # 3. Cross-workspace replay fails closed
    wrong_ws = json.loads(await get_impact_evidence(evidence_ref=ev_a, workspace=str(ws_b), session_id="session_alpha"))
    assert wrong_ws["data"]["error_code"] == "WORKSPACE_MISMATCH"

    # 4. Different session_id or missing session_id fails closed on session-bound snapshot
    wrong_sess = json.loads(await get_impact_evidence(evidence_ref=ev_a, workspace=str(ws_a), session_id="session_beta"))
    assert wrong_sess["data"]["error_code"] == "SESSION_MISMATCH"
    no_sess = json.loads(await get_impact_evidence(evidence_ref=ev_a, workspace=str(ws_a)))
    assert no_sess["data"]["error_code"] == "SESSION_MISMATCH"

    # 5. Symlinked workspace alias fails closed
    sym_res = json.loads(await get_impact_evidence(evidence_ref=ev_a, workspace=str(ws_symlink), session_id="session_alpha"))
    assert sym_res["data"]["error_code"] == "WORKSPACE_BOUNDARY_VIOLATION"

    # 6. PI_LITE_ALLOWED_ROOT boundary violation fails closed
    monkeypatch.setenv("PI_LITE_ALLOWED_ROOT", str(ws_b))
    outside_res = json.loads(await get_impact_evidence(evidence_ref=ev_a, workspace=str(ws_a), session_id="session_alpha"))
    assert outside_res["data"]["error_code"] == "WORKSPACE_BOUNDARY_VIOLATION"
    monkeypatch.delenv("PI_LITE_ALLOWED_ROOT", raising=False)

    # 7. Workspace metadata change triggers STALE_SOURCE_SNAPSHOT
    (ws_a / "metadata.json").write_text('{"schema_version": "2"}', encoding="utf-8")
    meta_stale = json.loads(await get_impact_evidence(evidence_ref=ev_a, workspace=str(ws_a), session_id="session_alpha"))
    assert meta_stale["data"]["error_code"] == "STALE_SOURCE_SNAPSHOT"

    # 8. Workspace relocation triggers WORKSPACE_UNAVAILABLE on old snapshot
    sum_b = json.loads(
        await analyze_unified_impact(
            files=["src/core.py"],
            symbols=["target_fn"],
            workspace=str(ws_b),
            include_docs=False,
            include_db=False,
            include_topology=False,
            verbosity="summary",
        )
    )
    ev_b = sum_b["data"]["evidence"]["evidence_ref"]
    ws_b_moved = tmp_path / "ws_b_moved"
    shutil.move(str(ws_b), str(ws_b_moved))
    moved_err = json.loads(await get_impact_evidence(evidence_ref=ev_b, workspace=str(ws_b)))
    assert moved_err["data"]["error_code"] == "WORKSPACE_UNAVAILABLE"


# ---------------------------------------------------------------------------
# Workstream C: Process Restart, Repeated Queries & Mid-Pagination Safety
# ---------------------------------------------------------------------------
def test_workstream_c_restart_hmac_invalidation_and_repeated_queries(tmp_path: Path) -> None:
    """Process restart / fresh HMAC key invalidates prior refs and cursors cleanly."""
    _make_repo(tmp_path)
    snap_hash = capture_source_snapshot(tmp_path, allow_non_git_walk=True).digest()
    edges = _make_edges(6, "c")

    store_v1 = EvidenceSnapshotStore()
    s1 = store_v1.create_snapshot(
        workspace_root=str(tmp_path),
        target_files=["src/core.py"],
        target_symbols=["target_fn"],
        graph_edges=edges,
        analysis_mode="LIVE_COLD_AST",
        providers_completed=["code"],
        source_snapshot_hash=snap_hash,
    )
    s2 = store_v1.create_snapshot(
        workspace_root=str(tmp_path),
        target_files=["src/core.py"],
        target_symbols=["target_fn"],
        graph_edges=edges,
        analysis_mode="LIVE_COLD_AST",
        providers_completed=["code"],
        source_snapshot_hash=snap_hash,
    )
    assert s1 is not None and s2 is not None
    # Repeated identical queries without workspace edit stay valid concurrently
    p1 = store_v1.fetch_page(evidence_ref=s1.evidence_ref, page_size=2, workspace=str(tmp_path))
    p2 = store_v1.fetch_page(evidence_ref=s2.evidence_ref, page_size=2, workspace=str(tmp_path))
    assert p1["page"]["returned"] == 2
    assert p2["page"]["returned"] == 2

    # Simulated process restart -> fresh store with new ephemeral HMAC secret
    store_restarted = EvidenceSnapshotStore()
    with pytest.raises(EvidenceAccessError) as exc_missing:
        store_restarted.fetch_page(evidence_ref=s1.evidence_ref, workspace=str(tmp_path))
    assert exc_missing.value.code == "MISSING_OR_EXPIRED_EVIDENCE"

    s_new = store_restarted.create_snapshot(
        workspace_root=str(tmp_path),
        target_files=["src/core.py"],
        target_symbols=["target_fn"],
        graph_edges=edges,
        analysis_mode="LIVE_COLD_AST",
        providers_completed=["code"],
        source_snapshot_hash=snap_hash,
    )
    assert s_new is not None
    # Old HMAC cursor cannot be replayed against restarted store's snapshot
    with pytest.raises(EvidenceAccessError) as exc_cur:
        store_restarted.fetch_page(
            evidence_ref=s_new.evidence_ref,
            cursor=p1["page"]["next_cursor"],
            page_size=2,
            workspace=str(tmp_path),
        )
    assert exc_cur.value.code == "INVALID_OR_TAMPERED_CURSOR"


# ---------------------------------------------------------------------------
# Workstream D: Default Full-Mode Schema & Compatibility Audit
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_workstream_d_default_full_schemas_and_contracts(tmp_path: Path) -> None:
    """Ensure new optional params keep strict schemas and unchanged legacy full responses."""
    _make_repo(tmp_path)
    tools = {t.name: t for t in await mcp.list_tools()}
    for name in ("analyze_unified_impact", "analyze_impact", "scan_topology", "get_impact_evidence"):
        schema = tools[name].to_mcp_tool().inputSchema
        assert schema.get("additionalProperties") is False

    # Verify default parameter values remain 'full' where applicable
    for name in ("analyze_unified_impact", "analyze_impact", "scan_topology"):
        props = tools[name].to_mcp_tool().inputSchema.get("properties", {})
        assert props["verbosity"]["default"] == "full"

    # Full scan_topology compatibility check
    t_def = json.loads(await scan_topology(mode="full", workspace=str(tmp_path)))
    t_full = json.loads(await scan_topology(mode="full", workspace=str(tmp_path), verbosity="full"))
    t_def["meta"].pop("latency_ms", None)
    t_full["meta"].pop("latency_ms", None)
    assert t_def == t_full

