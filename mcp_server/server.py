import asyncio
import logging
import os
import sys
import json
from typing import Any
from fastmcp import FastMCP
from mcp_server.rpc_client import RpcClient
from mcp_server import topology_scanner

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

def format_json(data: Any) -> str:
    return json.dumps(data, indent=2)

@mcp.tool()
async def inspect_file(path: str) -> str:
    """Read and summarize a file's structure truth."""
    res = await rpc.call("inspect_file", {"path": path})
    return format_json(res)

@mcp.tool()
async def analyze_impact(symbol: str) -> str:
    """Analyze the impact of a symbol change across the graph."""
    res = await rpc.call("analyze_impact", {"symbol": symbol})
    return format_json(res)

@mcp.tool()
async def trace_dependencies(symbol: str, depth: int = 3) -> str:
    """Trace dependencies for a given symbol up to a certain depth."""
    res = await rpc.call("query_symbol_graph", {"symbol": symbol, "depth": depth})
    return format_json(res)

@mcp.tool()
async def status() -> str:
    """Check the operational status and metrics of the deterministic X-ray engine."""
    res = await rpc.call("get_operational_stats", {})
    return format_json(res)

@mcp.tool()
async def check_architecture() -> str:
    """Analyze the high-level architecture and node counts."""
    res = await rpc.call("get_operational_stats", {})
    return format_json(res)

@mcp.tool()
async def scan_topology() -> str:
    """Extract microservice topology: HTTP routes, RPCs, topics, and deployments."""
    root = os.environ.get("PI_LITE_ROOT", os.getcwd())
    topo = topology_scanner.scan_service_topology(root)
    return format_json(topo)

@mcp.tool()
async def trace_service_flow(service: str) -> str:
    """Trace dependencies and flow for a specific service."""
    root = os.environ.get("PI_LITE_ROOT", os.getcwd())
    flow = topology_scanner.trace_service_dependencies(root, service)
    return format_json(flow)

if __name__ == "__main__":
    transport = os.environ.get("MCP_TRANSPORT", "stdio")
    if transport == "sse":
        mcp.run(transport="sse", host="0.0.0.0", port=8000)
    else:
        mcp.run(transport="stdio")
