import pytest
import uuid
import os
import subprocess
import asyncio
import time
from mcp_server.mcp_bridge.fabric import fabric

@pytest.fixture(autouse=True)
def reset_fabric():
    """Reset the global fabric singleton to a clean state before each test."""
    fabric._started = False
    fabric._connected = False
    fabric.lifecycle = None
    if hasattr(fabric, "rpc") and fabric.rpc:
        fabric.rpc.socket_path = None
        fabric.rpc.clients = []
    yield

@pytest.fixture
def socket_path():
    return f"/tmp/pi_lite_pipeline_{uuid.uuid4().hex}.sock"

@pytest.fixture
async def pi_substrate(socket_path):
    server_bin = os.path.join(os.getcwd(), "rust_core/target/release/pi_server")
    lock_path = f"/tmp/pi_lite_pipeline_{uuid.uuid4().hex}.lock"
    log_path = f"/tmp/pi_lite_pipeline_{uuid.uuid4().hex}.log"
    
    if os.path.exists(socket_path):
        os.remove(socket_path)
    
    log_file = open(log_path, 'w')
    env = os.environ.copy()
    # Ensure no inheritance of control pipes from other tests
    for key in ["PI_LITE_CONTROL_FD", "PI_LITE_READY_FD", "PI_LITE_PARENT_PID", "PI_LITE_DETACH"]:
        env.pop(key, None)
        
    proc = subprocess.Popen([server_bin, "--socket", socket_path, "--lock", lock_path], stdout=log_file, stderr=subprocess.STDOUT, env=env)
    
    for i in range(100):
        if os.path.exists(socket_path):
            await asyncio.sleep(1.0) # Give it a bit more time to bind
            break
        if proc.poll() is not None:
            raise RuntimeError(f"Server failed to start (code {proc.returncode})")
        await asyncio.sleep(0.1)
    else:
        proc.terminate()
        raise RuntimeError("Server timed out starting")
    
    # We need to ensure the fabric uses this socket
    from mcp_server.mcp_bridge.fabric import fabric
    from mcp_server.mcp_bridge.pool import FabricRPCPool
    
    fabric.rpc = FabricRPCPool(socket_path, size=4)
    fabric._started = True
    fabric._connected = True
    fabric.lifecycle = None # Ensure no auto-start
    
    await fabric.rpc.connect()
    if hasattr(fabric, "batcher") and fabric.batcher:
        await fabric.batcher.start()
    
    yield fabric
    
    if hasattr(fabric, "rpc") and fabric.rpc:
        await fabric.rpc.close()
    proc.terminate()
    log_file.close()
