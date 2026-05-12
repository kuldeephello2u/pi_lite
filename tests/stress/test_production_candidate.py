import asyncio
import os
import sys
import time
import json
import uuid

sys.path.insert(0, '.')
os.environ.setdefault('PROJECT_ROOT', os.path.abspath('.'))

async def run_test():
    from mcp_server.mcp_bridge.fabric import fabric
    from mcp_server.handlers.perception import perceive_raw
    from mcp_server.handlers.policy import submit_outcome_raw
    
    # 1. Ensure connected
    # We use the default agent socket as started by LifecycleManager
    h = '71e06dd8ed39'
    fabric.rpc.socket_path = f'/run/user/1000/pi_lite_default_{h}.sock'
    await fabric.rpc.connect()
    
    print("--- PHASE 1: Edit & Re-index (Drift Test) ---")
    test_file = os.path.abspath('mcp_server/handlers/memory.py')
    with open(test_file, 'r') as f:
        original_content = f.read()
    
    # Add a dummy function to trigger symbol change
    new_func_name = f"drift_test_{uuid.uuid4().hex[:8]}"
    modified_content = original_content + f"\n\ndef {new_func_name}(): pass\n"
    
    with open(test_file, 'w') as f:
        f.write(modified_content)
    
    try:
        print(f"Indexing after edit (added {new_func_name})...")
        await fabric.rpc.call('index_file', {'path': test_file})
        
        # Verify symbol exists
        sym_id = f"py::mcp_server::handlers::memory::{new_func_name}"
        trace = await fabric.rpc.call('get_trace', {'symbol_id': sym_id, 'max_depth': 1})
        if sym_id in str(trace):
            print(f"✅ Symbol drift verified: {new_func_name} found in graph.")
        else:
            print(f"❌ Symbol drift FAILED: {new_func_name} NOT found in graph.")
            print(f"   Trace result: {trace}")
    finally:
        # Restore
        with open(test_file, 'w') as f:
            f.write(original_content)
        await fabric.rpc.call('index_file', {'path': test_file})
        print("Restored original file.")

    print("\n--- PHASE 2: Concurrency Burst (Latency Test) ---")
    start_time = time.time()
    tasks = [perceive_raw(file_path='mcp_server/handlers/memory.py') for _ in range(10)]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    duration = time.time() - start_time
    
    successes = [r for r in results if isinstance(r, dict) and 'symbol' in r]
    avg_latency = (duration / 10) * 1000
    print(f"Burst Results: {len(successes)}/10 successful.")
    print(f"Total Duration: {duration:.2f}s (Avg Latency: {avg_latency:.2f}ms)")
    
    if len(successes) < 10:
        print("❌ Concurrency check FAILED.")
        for i, r in enumerate(results):
            if isinstance(r, Exception):
                print(f"  Error in task {i}: {r}")
    else:
        print("✅ Concurrency check passed.")

    print("\n--- PHASE 3: End-to-End Feedback Loop ---")
    rule_id = f"test_rule_{uuid.uuid4().hex[:8]}"
    print(f"Recording outcome for {rule_id}...")
    outcome = await submit_outcome_raw(
        rule_id=rule_id,
        success=True,
        rationale="Stress test success",
        changed_files=[test_file]
    )
    print(f"Outcome recorded: {outcome.get('status', 'ok')}")
    
    # Verify it can be recalled (cold-start patterns vs memory)
    # This ensures the WAL -> Memory -> Suggestion pipeline is active
    print("Verifying suggestion pipeline...")
    perception = await perceive_raw(file_path=test_file, context="TypeError")
    if perception.get('healing_raw'):
        print("✅ End-to-End Loop verified: Suggestions generated.")
    else:
        print("❌ End-to-End Loop FAILED: No suggestions returned.")

if __name__ == '__main__':
    asyncio.run(run_test())
