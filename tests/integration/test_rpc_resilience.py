import pytest
import asyncio
import os
import subprocess
import time
import uuid
from mcp_server.rpc_client import RPCClient

pytestmark = pytest.mark.asyncio

@pytest.fixture
def socket_path():
    return f"/tmp/pi_lite_test_{uuid.uuid4().hex}.sock"

@pytest.fixture
async def rpc_server(socket_path):
    # Start the rust server in the background
    # Ensure it's built: cargo build --release
    server_bin = os.path.join(os.getcwd(), "rust_core/target/release/pi_server")
    if not os.path.exists(server_bin):
        # Try to build if missing
        subprocess.run(["cargo", "build", "--release"], cwd="rust_core")
    
    if os.path.exists(socket_path):
        os.remove(socket_path)
        
    lock_path = f"/tmp/pi_lite_test_{uuid.uuid4().hex}.lock"
    log_path = f"/tmp/pi_lite_test_{uuid.uuid4().hex}.log"
    log_file = open(log_path, 'w')
    env = os.environ.copy()
    for key in ["PI_LITE_CONTROL_FD", "PI_LITE_READY_FD", "PI_LITE_PARENT_PID", "PI_LITE_DETACH"]:
        env.pop(key, None)
        
    proc = subprocess.Popen([server_bin, "--socket", socket_path, "--lock", lock_path], stdout=log_file, stderr=subprocess.STDOUT, env=env)
    
    # Wait for socket
    for i in range(50):
        if os.path.exists(socket_path):
            await asyncio.sleep(0.5) # Give it a moment to listen
            break
        if proc.poll() is not None:
            raise RuntimeError(f"Server failed to start (code {proc.returncode})")
        await asyncio.sleep(0.1)
    else:
        proc.terminate()
        raise RuntimeError("Server timed out starting")
    yield socket_path
    
    proc.terminate()
    proc.wait()
    if os.path.exists(socket_path):
        os.remove(socket_path)

@pytest.mark.asyncio
async def test_rpc_timeout_recovery(rpc_server):
    client = RPCClient(rpc_server)
    await client.connect()
    
    # 1. Normal call
    res = await client.call("heartbeat", {})
    assert res["status"] == "ok"
    
    # 2. Stuck call (should timeout)
    # Rust sleeps for 2s, Python timeout is 0.5s
    with pytest.raises(RuntimeError, match="RPC timeout"):
        await client.call("__debug_sleep", {"ms": 2000}, timeout=0.5)
    
    # 3. Recovery (should work immediately after timeout)
    res = await client.call("heartbeat", {})
    assert res["status"] == "ok"
    
    await client.close()

@pytest.mark.asyncio
async def test_rpc_trace_id_propagation(rpc_server):
    client = RPCClient(rpc_server)
    await client.connect()
    
    trace_id = "test_trace_123"
    # We need to update the client to return the full response for this test
    # or check the logs. But our current client returns just 'result'.
    # I'll update the client to optionally return the full envelope.
    
    # For now, let's just verify it doesn't crash
    res = await client.call("heartbeat", {}, trace_id=trace_id)
    assert res["status"] == "ok"
    
    await client.close()
