"""Stage H2 PoC: End-to-end MCP analyze_unified_impact + Clang18->SCIP->Reconciler tests."""
from __future__ import annotations

import asyncio
import json
import os
import resource
import shutil
import time
from pathlib import Path

import pytest

from mcp_server import server as mcp_server_mod
from mcp_server.impact.providers.scip_evidence import (
    build_clang18_scip_db,
    is_scip_evidence_enabled,
)

SEALED_CORPUS = (
    Path(__file__).resolve().parents[1]
    / "tests"
    / "fixtures"
    / "fix_cpp_xray"
    / "sealed_audit_cpp17_corpus"
)


def test_default_off_flag_preserves_native(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PI_LITE_SCIP_ENABLED", raising=False)
    assert is_scip_evidence_enabled() is False

    ws = tmp_path / "ws_native"
    shutil.copytree(SEALED_CORPUS, ws)
    raw = asyncio.run(
        mcp_server_mod.analyze_unified_impact(
            files=["include/dsp_pipeline.hpp"],
            symbols=["process_frame"],
            workspace=str(ws),
            include_docs=False,
            include_db=False,
            include_topology=False,
        )
    )
    payload = json.loads(raw)
    data = payload.get("data") or payload
    assert "scip_reconciliation" not in (data.get("metrics") or {})


def test_mcp_analyze_unified_impact_hybrid_demotes_namespace_collision_and_falls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ws_hybrid"
    shutil.copytree(SEALED_CORPUS, ws)
    scip_db = ws / ".pi_lite" / "scip_bridge.db"

    # 1. Missing DB fallback when enabled
    monkeypatch.setenv("PI_LITE_SCIP_ENABLED", "1")
    monkeypatch.setenv("PI_LITE_SCIP_DB_PATH", str(scip_db))
    missing_raw = asyncio.run(
        mcp_server_mod.analyze_unified_impact(
            files=["include/dsp_pipeline.hpp"],
            symbols=["process_frame"],
            workspace=str(ws),
            include_docs=False,
            include_db=False,
            include_topology=False,
        )
    )
    missing_data = json.loads(missing_raw)["data"]
    assert missing_data["metrics"]["scip_reconciliation"]["status"] == "UNAVAILABLE"
    assert missing_data["metrics"]["scip_reconciliation"]["fallback_honesty"]["scip_verified"] is False
    assert missing_data["metrics"]["scip_reconciliation"]["fallback_honesty"]["native_heuristics_unverified"] is True

    # 2. Build Clang18->SCIP DB into disposable .pi_lite/scip_bridge.db
    build_res = build_clang18_scip_db(
        ws, db_path=scip_db, extra_defines=("ENABLE_EXPERIMENTAL_AUDIT",)
    )
    assert build_res["status"] == "OK", build_res

    # 3. End-to-end MCP call on process_frame -> dispatch_decoy_filter MUST be demoted
    t_cold0 = time.perf_counter()
    hybrid_raw = asyncio.run(
        mcp_server_mod.analyze_unified_impact(
            files=["include/dsp_pipeline.hpp"],
            symbols=["process_frame"],
            workspace=str(ws),
            include_docs=False,
            include_db=False,
            include_topology=False,
        )
    )
    cold_ms = (time.perf_counter() - t_cold0) * 1000.0
    hybrid_data = json.loads(hybrid_raw)["data"]
    rec = hybrid_data["metrics"]["scip_reconciliation"]
    assert rec["status"] == "OK"
    assert rec["conflicts_demoted"] >= 1
    assert all("dispatch_decoy_filter" not in c for c in hybrid_data["impacted_code"]["direct_callers"])
    decoy_edges = [e for e in hybrid_data["graph_edges"] if "dispatch_decoy_filter" in e["source"]]
    assert decoy_edges and decoy_edges[0]["tier"] == "unresolved"
    assert decoy_edges[0]["classification"] == "conflicting_namespace_or_symbol"

    # 4. Warm query timing & apply_gain recall check
    t_warm0 = time.perf_counter()
    gain_raw = asyncio.run(
        mcp_server_mod.analyze_unified_impact(
            files=["include/dsp_pipeline.hpp"],
            symbols=["apply_gain"],
            workspace=str(ws),
            include_docs=False,
            include_db=False,
            include_topology=False,
        )
    )
    warm_ms = (time.perf_counter() - t_warm0) * 1000.0
    gain_data = json.loads(gain_raw)["data"]
    assert any("test_biquad_smoke" in t for t in gain_data["impacted_code"]["tests_affected"])
    assert any("run_aliased_pipeline" in c for c in gain_data["impacted_code"]["direct_callers"])
    assert cold_ms > 0 and warm_ms > 0

    # 5. Stale source edit -> fail-closed NATIVE_ONLY_SCIP_STALE fallback
    cpp_src = ws / "src" / "polymorphism_and_callbacks.cpp"
    cpp_src.write_text(cpp_src.read_text(encoding="utf-8") + "\n// stale edit\n", encoding="utf-8")
    stale_raw = asyncio.run(
        mcp_server_mod.analyze_unified_impact(
            files=["include/dsp_pipeline.hpp"],
            symbols=["process_frame"],
            workspace=str(ws),
            include_docs=False,
            include_db=False,
            include_topology=False,
        )
    )
    stale_data = json.loads(stale_raw)["data"]
    assert stale_data["metrics"]["scip_reconciliation"]["fallback"] == "NATIVE_ONLY_SCIP_STALE"
    assert stale_data["metrics"]["scip_reconciliation"]["fallback_honesty"]["scip_verified"] is False

    # 6. Corrupt DB -> fail-closed CORRUPT_FALLBACK
    scip_db.write_bytes(b"NOT_A_SQLITE_DB" * 32)
    corrupt_raw = asyncio.run(
        mcp_server_mod.analyze_unified_impact(
            files=["include/dsp_pipeline.hpp"],
            symbols=["process_frame"],
            workspace=str(ws),
            include_docs=False,
            include_db=False,
            include_topology=False,
        )
    )
    corrupt_data = json.loads(corrupt_raw)["data"]
    assert corrupt_data["metrics"]["scip_reconciliation"]["status"] == "CORRUPT_FALLBACK"
    assert corrupt_data["metrics"]["scip_reconciliation"]["fallback_honesty"]["scip_verified"] is False
    assert resource.getrusage(resource.RUSAGE_SELF).ru_maxrss > 0


def test_real_mcp_stdio_protocol_interop(tmp_path: Path) -> None:
    """Spawn an isolated Pi Lite MCP stdio server and call analyze_unified_impact over JSON-RPC."""
    import sys
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    ws = tmp_path / "ws_stdio"
    shutil.copytree(SEALED_CORPUS, ws)
    scip_db = ws / ".pi_lite" / "scip_bridge.db"
    build_res = build_clang18_scip_db(
        ws, db_path=scip_db, extra_defines=("ENABLE_EXPERIMENTAL_AUDIT",)
    )
    assert build_res["status"] == "OK"

    repo_root = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env["PI_LITE_ROOT"] = str(ws)
    env["PI_LITE_SCIP_ENABLED"] = "1"
    env["PI_LITE_SCIP_DB_PATH"] = str(scip_db)
    env["PYTHONPATH"] = str(repo_root)

    async def _run_client() -> dict:
        server_params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "mcp_server.server"],
            env=env,
            cwd=str(repo_root),
        )
        async with stdio_client(server_params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(
                    "analyze_unified_impact",
                    arguments={
                        "files": ["include/dsp_pipeline.hpp"],
                        "symbols": ["process_frame"],
                        "workspace": str(ws),
                        "include_docs": False,
                        "include_db": False,
                        "include_topology": False,
                    },
                )
                text = result.content[0].text
                return json.loads(text)

    payload = asyncio.run(_run_client())
    data = payload["data"]
    rec = data["metrics"]["scip_reconciliation"]
    assert rec["status"] == "OK"
    assert rec["provider"] == "pi-lite-clang18-ast-bridge"
    assert rec["conflicts_demoted"] == 1
    assert all("dispatch_decoy_filter" not in c for c in data["impacted_code"]["direct_callers"])
    assert any("dispatch_virtual_filter" in e["source"] for e in data["graph_edges"])
    assert any("dispatch_concrete_filter" in e["source"] for e in data["graph_edges"])


def test_stage_h2_2_scip_clang_adapter_and_symbol_leaf(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from mcp_server.impact.providers.scip_evidence import (
        _find_scip_clang,
        _symbol_leaf,
        build_scip_clang_db,
    )

    assert _symbol_leaf("cxx . . $ telemetry/FileSink#write_record(9c546c94e5fcce4e).") == "write_record"
    assert _symbol_leaf("cxx . . $ telemetry/emit_event().") == "emit_event"
    assert _symbol_leaf("file:src/codec.cpp") == ""

    ws = tmp_path / "ws_scip_clang"
    shutil.copytree(SEALED_CORPUS, ws)
    missing = build_scip_clang_db(ws)
    assert missing["status"] == "MISSING_COMPILE_DB"

    if not _find_scip_clang():
        pytest.skip("scip-clang binary not installed")

    compdb = [
        {
            "directory": str(ws),
            "file": str(cpp),
            "arguments": [
                "clang++",
                "-std=c++17",
                "-I",
                str(ws / "include"),
                "-D",
                "ENABLE_EXPERIMENTAL_AUDIT",
                "-c",
                str(cpp),
            ],
        }
        for cpp in sorted(ws.rglob("*.cpp"))
    ]
    cc_path = ws / "compile_commands.json"
    cc_path.write_text(json.dumps(compdb, indent=2), encoding="utf-8")
    scip_db = ws / ".pi_lite" / "scip_bridge.db"
    res = build_scip_clang_db(ws, compdb_path=cc_path, db_path=scip_db)
    assert res["status"] == "OK", res
    assert res["provider"] == "scip-clang"
    assert res["provenance_completeness"] == "PARTIAL_NO_DOC_TEXT"

    monkeypatch.setenv("PI_LITE_SCIP_ENABLED", "1")
    monkeypatch.setenv("PI_LITE_SCIP_DB_PATH", str(scip_db))
    raw = asyncio.run(
        mcp_server_mod.analyze_unified_impact(
            files=["include/dsp_pipeline.hpp"],
            symbols=["process_frame"],
            workspace=str(ws),
            include_docs=False,
            include_db=False,
            include_topology=False,
        )
    )
    data = json.loads(raw)["data"]
    rec = data["metrics"]["scip_reconciliation"]
    assert rec["status"] == "OK"
    assert rec["provider"] == "scip-clang"
    assert rec["conflicts_demoted"] == 1
    assert all("dispatch_decoy_filter" not in c for c in data["impacted_code"]["direct_callers"])
    assert any("dispatch_concrete_filter" in c for c in data["impacted_code"]["direct_callers"])

    cpp_src = ws / "src" / "polymorphism_and_callbacks.cpp"
    cpp_src.write_text(cpp_src.read_text(encoding="utf-8") + "\n// stale\n", encoding="utf-8")
    stale_raw = asyncio.run(
        mcp_server_mod.analyze_unified_impact(
            files=["include/dsp_pipeline.hpp"],
            symbols=["process_frame"],
            workspace=str(ws),
            include_docs=False,
            include_db=False,
            include_topology=False,
        )
    )
    stale_rec = json.loads(stale_raw)["data"]["metrics"]["scip_reconciliation"]
    assert stale_rec["status"] == "REJECTED_STALE"
    assert stale_rec["fallback"] == "NATIVE_ONLY_SCIP_STALE"


def test_stage_h2_4_build_config_freshness_invalidation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mcp_server.impact.providers.scip_evidence import _find_scip_clang, build_scip_clang_db

    if not _find_scip_clang():
        pytest.skip("scip-clang binary not installed")

    ws = tmp_path / "ws_cfg"
    shutil.copytree(SEALED_CORPUS, ws)

    def _write_compdb(extra_flags: list[str]) -> Path:
        entries = [
            {
                "directory": str(ws),
                "file": str(cpp),
                "arguments": [
                    "clang++",
                    "-std=c++17",
                    "-I",
                    str(ws / "include"),
                    *extra_flags,
                    "-c",
                    str(cpp),
                ],
            }
            for cpp in sorted(ws.rglob("*.cpp"))
        ]
        cc = ws / "compile_commands.json"
        cc.write_text(json.dumps(entries, indent=2), encoding="utf-8")
        return cc

    cc_path = _write_compdb(["-D", "ENABLE_EXPERIMENTAL_AUDIT"])
    scip_db = ws / ".pi_lite" / "scip_bridge.db"
    res = build_scip_clang_db(ws, compdb_path=cc_path, db_path=scip_db)
    assert res["status"] == "OK" and res.get("build_config_sha256")

    monkeypatch.setenv("PI_LITE_SCIP_ENABLED", "1")
    monkeypatch.setenv("PI_LITE_SCIP_DB_PATH", str(scip_db))

    # 1. Repeated queries with unchanged config -> OK
    for _ in range(2):
        ok_raw = asyncio.run(
            mcp_server_mod.analyze_unified_impact(
                files=["include/dsp_pipeline.hpp"],
                symbols=["process_frame"],
                workspace=str(ws),
                include_docs=False,
                include_db=False,
                include_topology=False,
            )
        )
        ok_rec = json.loads(ok_raw)["data"]["metrics"]["scip_reconciliation"]
        assert ok_rec["status"] == "OK"
        assert ok_rec["conflicts_demoted"] == 1

    # 2. Macro flag (-D) change -> REJECTED_BUILD_CONFIG_STALE
    _write_compdb(["-D", "DIFFERENT_MACRO_FLAG"])
    macro_raw = asyncio.run(
        mcp_server_mod.analyze_unified_impact(
            files=["include/dsp_pipeline.hpp"],
            symbols=["process_frame"],
            workspace=str(ws),
            include_docs=False,
            include_db=False,
            include_topology=False,
        )
    )
    macro_rec = json.loads(macro_raw)["data"]["metrics"]["scip_reconciliation"]
    assert macro_rec["status"] == "REJECTED_BUILD_CONFIG_STALE"
    assert macro_rec["fallback"] == "NATIVE_ONLY_BUILD_CONFIG_STALE"
    assert macro_rec["fallback_honesty"]["scip_verified"] is False

    # 3. Restore, then test include-path (-I) change
    _write_compdb(["-D", "ENABLE_EXPERIMENTAL_AUDIT"])
    assert json.loads(
        asyncio.run(
            mcp_server_mod.analyze_unified_impact(
                files=["include/dsp_pipeline.hpp"],
                symbols=["process_frame"],
                workspace=str(ws),
                include_docs=False,
                include_db=False,
                include_topology=False,
            )
        )
    )["data"]["metrics"]["scip_reconciliation"]["status"] == "OK"

    _write_compdb(["-D", "ENABLE_EXPERIMENTAL_AUDIT", "-I", str(ws / "alt_include")])
    inc_rec = json.loads(
        asyncio.run(
            mcp_server_mod.analyze_unified_impact(
                files=["include/dsp_pipeline.hpp"],
                symbols=["process_frame"],
                workspace=str(ws),
                include_docs=False,
                include_db=False,
                include_topology=False,
            )
        )
    )["data"]["metrics"]["scip_reconciliation"]
    assert inc_rec["status"] == "REJECTED_BUILD_CONFIG_STALE"

    # 4. Restore, then test compiler version change
    _write_compdb(["-D", "ENABLE_EXPERIMENTAL_AUDIT"])
    monkeypatch.setenv("PI_LITE_COMPILER_VERSION_OVERRIDE", "0.4.2-different")
    comp_rec = json.loads(
        asyncio.run(
            mcp_server_mod.analyze_unified_impact(
                files=["include/dsp_pipeline.hpp"],
                symbols=["process_frame"],
                workspace=str(ws),
                include_docs=False,
                include_db=False,
                include_topology=False,
            )
        )
    )["data"]["metrics"]["scip_reconciliation"]
    assert comp_rec["status"] == "REJECTED_BUILD_CONFIG_STALE"
    monkeypatch.delenv("PI_LITE_COMPILER_VERSION_OVERRIDE", raising=False)

    # 5. Compilation database deletion -> REJECTED_BUILD_CONFIG_STALE
    cc_path.unlink()
    del_rec = json.loads(
        asyncio.run(
            mcp_server_mod.analyze_unified_impact(
                files=["include/dsp_pipeline.hpp"],
                symbols=["process_frame"],
                workspace=str(ws),
                include_docs=False,
                include_db=False,
                include_topology=False,
            )
        )
    )["data"]["metrics"]["scip_reconciliation"]
    assert del_rec["status"] == "REJECTED_BUILD_CONFIG_STALE"


def test_stage_h2_4_cbm_fallback_safety(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import sqlite3
    import mcp_server.semantic_index.scip_importer as importer_mod
    from mcp_server.semantic_index.fingerprint import capture_source_snapshot
    from mcp_server.semantic_index.scip_codec import (
        ScipDocument,
        ScipIndex,
        ScipMetadata,
        ScipOccurrence,
        ScipRange,
        ScipSymbolInformation,
        ScipSymbolRole,
        encode_scip_index,
    )
    from mcp_server.semantic_index.scip_importer import ScipBridgeStore, ScipBundleImporter

    ws = tmp_path / "ws_cbm"
    ws.mkdir()
    src_file = ws / "sample.cpp"
    src_file.write_text(
        "void target() {}\n"
        "void caller_a() { target(); }\n"
        "void caller_b() { target(); }\n",
        encoding="utf-8",
    )
    snap = capture_source_snapshot(ws, allow_non_git_walk=True)
    idx = ScipIndex(
        metadata=ScipMetadata(version=0, tool_name="scip-clang", tool_version="0.4.1", project_root=ws.as_uri()),
        documents=(
            ScipDocument(
                relative_path="sample.cpp",
                language="cpp",
                occurrences=(
                    ScipOccurrence(symbol="cxx . . $ target().", range=ScipRange(0, 5, 0, 11), symbol_roles=ScipSymbolRole.DEFINITION),
                    ScipOccurrence(symbol="cxx . . $ caller_a().", range=ScipRange(1, 5, 1, 13), symbol_roles=ScipSymbolRole.DEFINITION),
                    ScipOccurrence(symbol="cxx . . $ caller_b().", range=ScipRange(2, 5, 2, 13), symbol_roles=ScipSymbolRole.DEFINITION),
                    ScipOccurrence(symbol="cxx . . $ target().", range=ScipRange(1, 18, 1, 24), symbol_roles=0),
                ),
                symbols=(
                    ScipSymbolInformation(symbol="cxx . . $ target().", display_name="target", kind=12),
                    ScipSymbolInformation(symbol="cxx . . $ caller_a().", display_name="caller_a", kind=12),
                    ScipSymbolInformation(symbol="cxx . . $ caller_b().", display_name="caller_b", kind=12),
                ),
                has_text=False,
            ),
        ),
    )
    raw = encode_scip_index(idx)

    # 1. Missing CBM binary -> retains file-level provenance, never fabricates enclosing function
    monkeypatch.setattr(importer_mod, "_find_cbm_binary", lambda: None)
    db_missing = tmp_path / "missing_cbm.db"
    m1 = ScipBundleImporter(ScipBridgeStore(db_missing)).import_scip_bytes(
        ws, raw, expected_snapshot=snap, require_complete_provenance=False, require_project_root=True, require_authoritative_source=True
    )
    assert m1.enclosing_mapped_count == 0
    with sqlite3.connect(db_missing) as conn:
        srcs = [r[0] for r in conn.execute("SELECT src_symbol FROM scip_edges WHERE dst_name='target'").fetchall()]
        assert srcs == ["file:sample.cpp"]

    # 2. Ambiguous CBM body spanning 2 callable definitions -> refuses to guess enclosing function
    monkeypatch.setattr(importer_mod, "_find_cbm_binary", lambda: "/fake/cbm")
    monkeypatch.setattr(importer_mod, "_resolve_enclosing_bodies_via_cbm", lambda _root: {"sample.cpp": [(1, 2)]})
    db_ambig = tmp_path / "ambig_cbm.db"
    m2 = ScipBundleImporter(ScipBridgeStore(db_ambig)).import_scip_bytes(
        ws, raw, expected_snapshot=snap, require_complete_provenance=False, require_project_root=True, require_authoritative_source=True
    )
    assert m2.enclosing_mapped_count == 0
    with sqlite3.connect(db_ambig) as conn:
        srcs = [r[0] for r in conn.execute("SELECT src_symbol FROM scip_edges WHERE dst_name='target'").fetchall()]
        assert srcs == ["file:sample.cpp"]


def test_stage_h2_4_mcp_stdio_scip_clang_and_fallback(tmp_path: Path) -> None:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from mcp_server.impact.providers.scip_evidence import _find_scip_clang, build_scip_clang_db

    if not _find_scip_clang():
        pytest.skip("scip-clang binary not installed")

    ws = tmp_path / "ws_stdio_h24"
    shutil.copytree(SEALED_CORPUS, ws)
    compdb = [
        {
            "directory": str(ws),
            "file": str(cpp),
            "arguments": ["clang++", "-std=c++17", "-I", str(ws / "include"), "-D", "ENABLE_EXPERIMENTAL_AUDIT", "-c", str(cpp)],
        }
        for cpp in sorted(ws.rglob("*.cpp"))
    ]
    cc_path = ws / "compile_commands.json"
    cc_path.write_text(json.dumps(compdb, indent=2), encoding="utf-8")
    scip_db = ws / ".pi_lite" / "scip_bridge.db"
    assert build_scip_clang_db(ws, compdb_path=cc_path, db_path=scip_db)["status"] == "OK"

    repo_root = Path(__file__).resolve().parent.parent

    async def _call(scip_enabled: str) -> dict:
        env = dict(os.environ)
        env["PI_LITE_SCIP_ENABLED"] = scip_enabled
        env["PI_LITE_SCIP_DB_PATH"] = str(scip_db)
        params = StdioServerParameters(command=os.sys.executable, args=["-m", "mcp_server.server"], env=env, cwd=str(repo_root))
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                res = await s.call_tool(
                    "analyze_unified_impact",
                    arguments={
                        "files": ["include/dsp_pipeline.hpp"],
                        "symbols": ["process_frame"],
                        "workspace": str(ws),
                        "include_docs": False,
                        "include_db": False,
                        "include_topology": False,
                    },
                )
                return json.loads(res.content[0].text)["data"]

    # Default off
    off_data = asyncio.run(_call("0"))
    assert off_data["metrics"].get("scip_reconciliation") is None

    # Enabled with scip-clang
    on_data = asyncio.run(_call("1"))
    assert on_data["metrics"]["scip_reconciliation"]["status"] == "OK"
    assert on_data["metrics"]["scip_reconciliation"]["provider"] == "scip-clang"
    assert on_data["metrics"]["scip_reconciliation"]["conflicts_demoted"] == 1
    assert all("dispatch_decoy_filter" not in c for c in on_data["impacted_code"]["direct_callers"])

    # Mutate compile_commands.json -> REJECTED_BUILD_CONFIG_STALE over stdio MCP
    compdb[0]["arguments"].append("-DEXTRA_MUTATION")
    cc_path.write_text(json.dumps(compdb, indent=2), encoding="utf-8")
    stale_data = asyncio.run(_call("1"))
    assert stale_data["metrics"]["scip_reconciliation"]["status"] == "REJECTED_BUILD_CONFIG_STALE"
    assert stale_data["metrics"]["scip_reconciliation"]["fallback_honesty"]["scip_verified"] is False

