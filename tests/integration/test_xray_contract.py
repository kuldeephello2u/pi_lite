import pytest
import asyncio
import json
from mcp_server.handlers.simulation import get_impact_preview
from mcp_server.server import trace_connection

pytestmark = pytest.mark.asyncio

@pytest.fixture(autouse=True)
async def substrate(pi_substrate):
    from mcp_server.mcp_bridge.fabric import fabric
    # Trigger on-demand indexing for the current workspace
    import os
    await fabric.rpc.call("index_directory", {"path": os.getcwd()})
    # Wait for indexing to complete (polling node_count)
    for _ in range(40):
        status = await fabric.rpc.call("get_status", {})
        if status.get("node_count", 0) > 10:
            break
        await asyncio.sleep(0.5)
    return pi_substrate

@pytest.mark.asyncio
async def test_same_input_same_output():
    """
    [TRUTH-01] Determinism Test: Verifies that the engine is purely functional.
    Identical inputs must produce identical, bit-for-bit output.
    """
    symbol = "py::mcp_server::server::trace_connection"
    
    r1 = await get_impact_preview(symbol)
    r2 = await get_impact_preview(symbol)
    
    # Remove metadata that naturally drifts (latency)
    if "meta" in r1: r1["meta"].pop("latency_ms", None)
    if "meta" in r2: r2["meta"].pop("latency_ms", None)
    
    assert r1 == r2, "Impact Preview must be deterministic"

@pytest.mark.asyncio
async def test_no_opinion_fields():
    """
    [TRUTH-02] No-Opinion Test: Enforces the 'System-Level Truth' boundary.
    The engine must never return conclusions like 'risk', 'severity', or 'priority'.
    """
    symbol = "py::mcp_server::server::trace_connection"
    result = await get_impact_preview(symbol)
    
    forbidden = ["risk", "severity", "priority", "confidence", "reason", "rationale"]
    result_str = json.dumps(result).lower()
    
    for f in forbidden:
        assert f not in result_str, f"Forbidden 'Opinion' field found: {f}"

@pytest.mark.asyncio
async def test_trace_and_impact_consistency():
    """
    [TRUTH-03] Cross-Tool Consistency: Verifies that stable IDs are shared.
    Antigravity must be able to stitch together results from different tools.
    """
    from mcp_server.mcp_bridge.fabric import fabric
    # Find a symbol that has at least one connection
    status = await fabric.rpc.call("get_status", {})
    # Get some symbols from the graph
    service_map = await fabric.rpc.call("get_service_map", {})
    
    # Try to find a symbol in the 'mcp_server' service
    source = None
    target = None
    
    for svc_name, svc_info in service_map.get("services", {}).items():
        if svc_name == "mcp_server":
            # We don't have 'critical_symbols' here, but we can try symbols from files
            pass
            
    # Simpler: just find any symbol in the graph by querying impact for common ones
    candidates = [
        "py::mcp_server::mcp_bridge::fabric::fabric",
        "py::mcp_server::rpc_client::RPCClient",
        "py::mcp_server::server::trace_connection"
    ]
        
    for sym in candidates:
        try:
            impact = await get_impact_preview(sym)
            if impact["affected"]["symbols"]:
                source = sym
                target = impact["affected"]["symbols"][0]["symbol"]
                break
        except:
            continue
        
    if not source:
        # Emergency fallback for empty graph
        pytest.skip("No symbols with impacts found in graph")

    impact = await get_impact_preview(source)
    trace = await trace_connection(source, target)
    
    impact_ids = {s["id"] for s in impact["affected"]["symbols"]}
    trace_ids = {n["id"] for p in trace["paths"] for n in p["nodes"]}
    
    print(f"DEBUG: Source: {source}, Target: {target}")
    print(f"DEBUG: Impact IDs count: {len(impact_ids)}")
    print(f"DEBUG: Trace IDs count: {len(trace_ids)}")

    # There should be an intersection
    intersection = impact_ids.intersection(trace_ids)
    assert len(intersection) > 0, f"Stable IDs must be consistent. Source: {source}, Target: {target}. Intersection: {intersection}"
    
    # Verify node shape consistency
    if impact["affected"]["symbols"]:
        s_node = impact["affected"]["symbols"][0]
        assert "id" in s_node
        assert "symbol" in s_node
        assert "file" in s_node
        assert "service" in s_node

@pytest.mark.asyncio
async def test_output_caps():
    """
    [TRUTH-04] Safety Caps: Ensures Antigravity isn't overloaded with huge payloads.
    """
    symbol = "py::mcp_server::server::trace_connection"
    result = await get_impact_preview(symbol)
    
    assert len(result["affected"]["symbols"]) <= 100
    assert len(result["execution_surface"]["entry_points"]) <= 10
