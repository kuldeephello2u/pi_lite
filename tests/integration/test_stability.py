import pytest
import asyncio
import os
import signal
from mcp_server.server import main_async
from mcp_server.core.runtime.lifecycle import shutdown_controller

@pytest.fixture(autouse=True)
def mock_fabric(monkeypatch):
    class MockRPC:
        async def call(self, method, params, **kwargs):
            if method == "get_revision_id":
                return 123
            return {}
            
    class MockFabric:
        rpc = MockRPC()
        async def ensure_started(self): pass
        def set_lifecycle(self, mgr): pass
        
    import mcp_server.mcp_bridge.fabric as fabric_mod
    monkeypatch.setattr(fabric_mod, "fabric", MockFabric())

@pytest.mark.asyncio
async def test_clean_boot_shutdown_cycle():
    """
    [V22] Stability Test: Verifies that the substrate can boot and shutdown 
    without triggering unhandled exceptions or heartbeat crashes.
    """
    # 1. Start the server in a background task
    server_task = asyncio.create_task(main_async())
    
    # 2. Wait for boot sequence (heuristic 5s)
    await asyncio.sleep(5.0)
    
    # 3. Trigger shutdown
    shutdown_controller.trigger("test_completion")
    
    # 4. Wait for shutdown to finish (timeout 10s)
    try:
        await asyncio.wait_for(server_task, timeout=10.0)
    except asyncio.TimeoutError:
        server_task.cancel()
        # On failure, dump substrate log
        log_path = '/tmp/pi_substrate_default.log'
        if os.path.exists(log_path):
            with open(log_path, 'r') as f:
                print(f"\n--- SUBSTRATE LOG ---\n{f.read()}\n--------------------")
        pytest.fail("Shutdown sequence timed out")
    except Exception as e:
        # On crash, dump substrate log
        log_path = '/tmp/pi_substrate_default.log'
        if os.path.exists(log_path):
            with open(log_path, 'r') as f:
                print(f"\n--- SUBSTRATE LOG ---\n{f.read()}\n--------------------")
        raise e
    
    # 5. Verify no crash markers
    # (If the server crashed, server_task would have raised an exception)
    assert server_task.done()
    
    # Clean up lock if left behind
    lock_path = os.path.expanduser('~/.pi_lite/substrate.lock')
    if os.path.exists(lock_path):
        os.remove(lock_path)
