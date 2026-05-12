import pytest
import asyncio
from mcp_server.handlers.system import map_service_dependencies_raw
from mcp_server.mcp_bridge.fabric import fabric

@pytest.mark.asyncio
async def test_service_map_unification(pi_substrate):
    """
    [V2.0] Service Map Unification: Verifies that service mapping
    uses the new topology dialect.
    """
    # 1. Index
    import os
    await fabric.rpc.call("index_directory", {"path": os.getcwd()})
    for _ in range(40):
        status = await fabric.rpc.call("get_status", {})
        if status.get("node_count", 0) > 10:
            break
        await asyncio.sleep(0.5)

    # 2. Get Service Map
    result = await map_service_dependencies_raw()
    
    # Check new shape
    assert "services" in result
    assert "connections" in result
    assert "meta" in result
    
    # Verify connections refer to services found in 'services' list
    svc_names = {s["name"] for s in result["services"]}
    for conn in result["connections"]:
        assert conn["from"] in svc_names
        assert conn["to"] in svc_names
        
    print(f"\u2705 Service Map Unified: {len(svc_names)} services, {len(result['connections'])} connections.")
