import asyncio
import logging
import os
import sys
from fastmcp import FastMCP
from mcp_server.rpc_client import RpcClient

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    stream=sys.stderr
)
logger = logging.getLogger("pi_lite.mcp_server")

# Initialize MCP server
mcp = FastMCP("pi-lite")
rpc = RpcClient()

@mcp.tool()
async def inspect_file(path: str) -> str:
    """Read and summarize a file's structure truth."""
    res = await rpc.call("inspect_file", {"path": path})
    return str(res)

@mcp.tool()
async def analyze_impact(symbol: str) -> str:
    """Analyze the impact of a symbol change across the graph."""
    res = await rpc.call("analyze_impact", {"symbol": symbol})
    return str(res)

@mcp.tool()
async def trace_dependencies(symbol: str, depth: int = 3) -> str:
    """Trace dependencies for a given symbol up to a certain depth."""
    res = await rpc.call("query_symbol_graph", {"symbol": symbol, "depth": depth})
    return str(res)

@mcp.tool()
async def check_architecture() -> str:
    """Perform a deterministic architectural audit."""
    res = await rpc.call("get_operational_stats", {})
    return str(res)

@mcp.tool()
async def status() -> str:
    """Check the operational status and metrics of the deterministic X-ray engine."""
    res = await rpc.call("get_operational_stats", {})
    return str(res)

if __name__ == "__main__":
    mcp.run()
