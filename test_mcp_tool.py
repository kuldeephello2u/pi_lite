import asyncio
import time
from mcp_server.server import analyze_impact, query_graph

async def run_tests():
    workspace = "/home/kuldeep/Desktop/code/option-chain-app"
    
    print("--- Testing analyze_impact ---")
    start = time.time()
    try:
        res = await analyze_impact(
            symbol="Data Ingestion",
            workspace=workspace
        )
        print(res[:1000] + "...\n(truncated)")
    except Exception as e:
        print(f"Error: {e}")
    print(f"Time taken: {(time.time() - start)*1000:.2f}ms\n")

    print("--- Testing query_graph ---")
    start = time.time()
    try:
        res = await query_graph(
            query="MATCH (f:File) RETURN count(f) as total_files"
        )
        print(res)
    except Exception as e:
        print(f"Error: {e}")
    print(f"Time taken: {(time.time() - start)*1000:.2f}ms\n")

if __name__ == "__main__":
    asyncio.run(run_tests())
