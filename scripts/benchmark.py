import asyncio
import time
import json
import os
from mcp_server.rpc_client import RpcClient

async def run_benchmark():
    rpc = RpcClient()
    print("🚀 Starting Pi Lite Deterministic X-ray Benchmark\n")

    # 1. Status Check
    print("--- 1. Operational Status ---")
    start = time.perf_counter()
    status = await rpc.call("get_operational_stats", {})
    elapsed = (time.perf_counter() - start) * 1000
    print(f"Nodes: {status.get('graph_nodes')}")
    print(f"Edges: {status.get('graph_edges')}")
    print(f"Latency: {elapsed:.2f}ms\n")

    # 2. Inspect File
    print("--- 2. Inspect File (rust_core/src/main/mod.rs) ---")
    target_file = os.path.abspath("rust_core/src/main/mod.rs")
    start = time.perf_counter()
    inspection = await rpc.call("inspect_file", {"path": target_file})
    elapsed = (time.perf_counter() - start) * 1000
    print(f"Symbols found: {len(inspection.get('symbols', []))}")
    print(f"Calls found: {len(inspection.get('outgoing_calls', []))}")
    print(f"Latency: {elapsed:.2f}ms\n")

    # 3. Analyze Impact (inspect_file)
    print("--- 3. Impact Analysis (inspect_file) ---")
    start = time.perf_counter()
    # Using the correct hierarchical ID for a function
    symbol_id = "home::kuldeep::Desktop::code::pi_lite::rust_core::src::graph::topology::inspect_file"
    impact = await rpc.call("analyze_impact", {"symbol": symbol_id})
    elapsed = (time.perf_counter() - start) * 1000
    print(f"Impacted nodes: {len(impact.get('impacted_nodes', [])) if isinstance(impact, dict) else 'N/A'}")
    print(f"Latency: {elapsed:.2f}ms\n")

    # 4. Query Budget Enforcement (Deep Trace)
    print("--- 4. Query Budget Enforcement (Deep Trace) ---")
    start = time.perf_counter()
    # Requesting depth 10, but should be halted by budget or result limit
    trace = await rpc.call("query_symbol_graph", {"symbol": symbol_id, "depth": 10})
    elapsed = (time.perf_counter() - start) * 1000
    print(f"Trace size: {len(trace.get('graph', []))}")
    print(f"Latency: {elapsed:.2f}ms\n")

    print("✅ Benchmark Complete")

if __name__ == "__main__":
    asyncio.run(run_benchmark())
