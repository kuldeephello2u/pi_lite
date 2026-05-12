import pytest
import asyncio
import os
import subprocess
import time
import statistics
from mcp_server.rpc_client import RPCClient

@pytest.fixture
def socket_path():
    import uuid
    return f"/tmp/pi_lite_degrad_{uuid.uuid4().hex}.sock"

@pytest.fixture
async def rpc_server(socket_path):
    server_bin = os.path.join(os.getcwd(), "rust_core/target/release/pi_server")
    if os.path.exists(socket_path):
        os.remove(socket_path)
        
    import uuid
    lock_path = f"/tmp/pi_lite_degrad_{uuid.uuid4().hex}.lock"
    log_path = f"/tmp/pi_lite_degrad_{uuid.uuid4().hex}.log"
    log_file = open(log_path, 'w')
    env = os.environ.copy()
    for key in ["PI_LITE_CONTROL_FD", "PI_LITE_READY_FD", "PI_LITE_PARENT_PID", "PI_LITE_DETACH"]:
        env.pop(key, None)
        
    proc = subprocess.Popen([server_bin, "--socket", socket_path, "--lock", lock_path], stdout=log_file, stderr=subprocess.STDOUT, env=env)
    
    for _ in range(50):
        if os.path.exists(socket_path):
            await asyncio.sleep(0.5)
            break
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
async def test_slow_degradation_stability(rpc_server):
    client = RPCClient(rpc_server)
    await client.connect()
    
    latencies = []
    
    # 1. Warm-up
    await client.call("heartbeat", {})
    
    # 2. Sequential mixed workload (100 requests)
    for i in range(100):
        start = time.time()
        
        if i % 3 == 0:
            # Record a fix
            await client.call("record_fix", {
                "id": f"degrad_fix_{i}",
                "symbol_id": f"sym_{i % 10}", # Cycle through 10 symbols
                "problem_pattern": "test",
                "fix_summary": "test",
                "files_changed": [],
                "embedding": [0.1] * 128,
                "timestamp": int(time.time()),
                "success": True
            })
        elif i % 3 == 1:
            # Query similar fixes
            await client.call("get_similar_fixes", {"symbol_id": f"sym_{i % 10}"})
        else:
            # Simulation (lightweight)
            await client.call("simulate_change", {"files": {"test.rs": "fn main() {}"}})
            
        latencies.append((time.time() - start) * 1000)
    
    # 3. Analyze results
    avg_latency = statistics.mean(latencies)
    p95_latency = statistics.quantiles(latencies, n=20)[18] # 95th percentile
    
    print(f"\n[STABILITY_REPORT] Requests: 100")
    print(f"[STABILITY_REPORT] Avg Latency: {avg_latency:.2f}ms")
    print(f"[STABILITY_REPORT] P95 Latency: {p95_latency:.2f}ms")
    
    # Latency should not explode. We expect it to remain stable under this light load.
    # We'll set a generous threshold to account for env noise but look for catastrophic drift.
    assert avg_latency < 100, f"Average latency too high: {avg_latency:.2f}ms"
    
    # 4. Verify memory bounds
    # Check one of the symbols that had many fixes
    fixes = await client.call("get_similar_fixes", {"symbol_id": "sym_0"})
    # Each symbol got roughly 100/3/10 = 3-4 fixes. 
    # But let's verify that the total memory didn't leak or crash.
    assert len(fixes) > 0
    
    await client.close()
