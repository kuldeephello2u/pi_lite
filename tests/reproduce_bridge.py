import asyncio
import logging
import traceback
from mcp_server.handlers.perception import perceive_raw
from mcp_server.handlers.simulation import simulate_change_raw, get_impact_preview
from mcp_server.handlers.memory import self_healing_raw
from mcp_server.handlers.system import get_codebase_xray_raw, map_service_dependencies_raw
from mcp_server.mcp_bridge.fabric import fabric

logging.basicConfig(level=logging.INFO)

async def reproduce():
    # Setup fabric to use the test socket
    socket_path = "/tmp/pi_lite_sensitive_test.sock"
    fabric.rpc.socket_path = socket_path
    await fabric.ensure_started()
    
    from mcp_server.core.xray.hot_cache import hot_cache
    hot_cache.add_fix("py::repro::repro", {
        "fix_summary": "Test Fix",
        "suggested_patch": [{"line": 1, "content": "print('hello')"}],
        "issue_type": "unknown"
    })
    
    test_file = "repro.py"
    with open(test_file, "w") as f:
        f.write("def repro():\n    return 42\n")
    
    print("\n--- Testing X-Ray ---")
    try:
        await get_codebase_xray_raw()
        print("✅ get_codebase_xray_raw OK")
    except Exception:
        traceback.print_exc()

    print("\n--- Testing Service Map ---")
    try:
        await map_service_dependencies_raw()
        print("✅ map_service_dependencies_raw OK")
    except Exception:
        traceback.print_exc()

    print("\n--- Testing Impact ---")
    try:
        await get_impact_preview("py::repro::repro")
        print("✅ get_impact_preview OK")
    except Exception:
        traceback.print_exc()

    print("\n--- Testing Self-Healing ---")
    try:
        await self_healing_raw("py::repro::repro")
        print("✅ self_healing_raw OK")
    except Exception:
        traceback.print_exc()

    print("\n--- Testing Perception ---")
    try:
        await perceive_raw(test_file, "def repro():\n    return 42\n")
        print("✅ perceive_raw OK")
    except Exception:
        traceback.print_exc()

if __name__ == "__main__":
    asyncio.run(reproduce())
