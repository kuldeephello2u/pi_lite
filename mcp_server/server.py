import asyncio
import logging
import os
import sys
import json
from typing import Any
from fastmcp import FastMCP
from mcp_server.rpc_client import RpcClient, resolve_repo_root
from mcp_server import topology_scanner

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    stream=sys.stderr
)
logger = logging.getLogger('pi_lite.mcp_server')

mcp = FastMCP('pi-lite')


def format_json(data: Any) -> str:
    return json.dumps(data, indent=2)


def get_rpc(root: str | None = None) -> RpcClient:
    resolved = resolve_repo_root(root)
    return RpcClient(str(resolved))


@mcp.tool()
async def inspect_file(path: str, root: str | None = None) -> str:
    rpc = get_rpc(root or path)
    res = await rpc.call('inspect_file', {'path': path})
    return format_json(res)


@mcp.tool()
async def analyze_impact(symbol: str, root: str | None = None) -> str:
    rpc = get_rpc(root)
    res = await rpc.call('analyze_impact', {'symbol': symbol})
    return format_json(res)


@mcp.tool()
async def trace_dependencies(symbol: str, depth: int = 3, root: str | None = None) -> str:
    rpc = get_rpc(root)
    res = await rpc.call('query_symbol_graph', {'symbol': symbol, 'depth': depth})
    return format_json(res)


@mcp.tool()
async def status(root: str | None = None) -> str:
    rpc = get_rpc(root)
    res = await rpc.call('get_operational_stats', {})
    return format_json(res)


@mcp.tool()
async def check_architecture(root: str | None = None) -> str:
    rpc = get_rpc(root)
    res = await rpc.call('get_operational_stats', {})
    return format_json(res)


@mcp.tool()
async def scan_topology(root: str | None = None) -> str:
    resolved = resolve_repo_root(root)
    topo = topology_scanner.scan_service_topology(str(resolved))
    return format_json(topo)


@mcp.tool()
async def trace_service_flow(service: str, root: str | None = None) -> str:
    resolved = resolve_repo_root(root)
    flow = topology_scanner.trace_service_dependencies(str(resolved), service)
    return format_json(flow)


if __name__ == '__main__':
    mcp.run()
