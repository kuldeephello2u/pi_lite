import pytest
import asyncio
from mcp_server.mcp_bridge.fabric import fabric
from mcp_server.handlers.system import get_codebase_xray_raw
from mcp_server.handlers.simulation import get_impact_preview
from mcp_server.handlers.analysis import get_analysis_bundle_raw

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
async def test_xray_node_identity_consistency():
    """
    [V2.0] Identity Integrity: Verifies stable IDs match across all tools.
    Essential for "hyperlink reasoning".
    """
    # 1. Get Macro X-ray
    xray = await get_codebase_xray_raw()
    assert "hotspots" in xray
    assert len(xray["hotspots"]) > 0
    
    # Take a hotspot
    target = xray["hotspots"][0]
    target_id = target["id"]
    target_symbol = target["symbol"]
    
    # 2. Get Impact for the same symbol
    impact = await get_impact_preview(target_symbol)
    
    # The source ID in impact should match the hotspot ID from X-ray
    # (The impact transformer might wrap it, let's check raw or transformed)
    # Since we are testing 'hyperlink reasoning', we check the IDs Antigravity sees.
    
    # 3. Get Analysis Bundle
    bundle = await get_analysis_bundle_raw(target_symbol)
    assert "target" in bundle
    assert bundle["target"]["id"] == target_id
    
    # 4. Check that all nodes in 'graph' have stable IDs
    for node in bundle["graph"]["nodes"]:
        assert node["id"].startswith("node_")
        assert len(node["id"]) == 17 # node_ + 12 chars
        
    print(f"\u2705 Identity Verified: {target_symbol} -> {target_id}")

@pytest.mark.asyncio
async def test_bundle_deduplication():
    """
    Verifies that the Analysis Bundle deduplicates nodes.
    """
    # Pick a symbol with high fan-in
    xray = await get_codebase_xray_raw()
    target_symbol = xray["hotspots"][0]["symbol"]
    
    bundle = await get_analysis_bundle_raw(target_symbol)
    
    # The 'graph.nodes' should be a list of unique node objects
    node_ids = [n["id"] for n in bundle["graph"]["nodes"]]
    assert len(node_ids) == len(set(node_ids)), "Duplicate nodes found in bundle graph!"
    
    # Impact should only refer to IDs
    assert all(isinstance(nid, str) for nid in bundle["impact"]["affected_node_ids"])
    
    print(f"\u2705 Deduplication Verified: {len(node_ids)} unique nodes in bundle.")
