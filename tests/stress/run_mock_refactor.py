import asyncio
import os
from mcp_server.handlers.perception import perceive_raw
from mcp_server.mcp_bridge.fabric import fabric

async def main():
    print("🚀 Starting Mock Refactor Test...")
    # Point to the active default sockets
    fabric.rpc.socket_path = "/run/user/1000/pi_lite_default_71e06dd8ed39.sock"
    fabric.stream.socket_path = "/run/user/1000/pi_lite_default_71e06dd8ed39_stream.sock"
    await fabric.ensure_started()
    
    file_path = "mock_polyglot/core.rs"
    print(f"🔍 Perceiving {file_path}...")
    result = await perceive_raw(file_path=file_path, context="Overflow risk")
    
    print("\n✅ Perception Complete!")
    print(f"Trace ID: {result['trace_id']}")
    print(f"Symbol: {result['symbol']}")
    print(f"Latency: {result['meta']['latency_ms']:.2f}ms")
    
    # Record a mock outcome
    from mcp_server.handlers.policy import submit_outcome_raw
    print("\n📝 Recording mock success outcome...")
    await submit_outcome_raw(
        rule_id="overflow_fix_001",
        success=True,
        rationale="Fixed overflow by using checked_add",
        trace_id=result['trace_id']
    )
    print("✅ Outcome recorded.")

if __name__ == "__main__":
    import sys
    sys.path.append(os.getcwd())
    asyncio.run(main())
