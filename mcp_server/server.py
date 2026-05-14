import asyncio
import logging
import os
import sys
import hashlib
import json
import websockets
from typing import Any
from fastmcp import FastMCP
from mcp_server.rpc_client import RpcClient, resolve_repo_root, resolve_socket_path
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


# ─── IDE Agent Methods (X-Ray Bridge) ───────────────────────────────────
# These are called directly by the VS Code extension via Unix socket after
# initialize() discovers the socket path. They bypass HTTP/WebSocket overhead.

@mcp.tool()
async def initialize(project_root: str | None = None) -> str:
    """
    [V3.0] Isolation Handshake: Discover the direct Unix socket for hot-path queries.
    Returns socket_path and generation_id so MCPClient can activate DirectSocketClient.
    """
    root = resolve_repo_root(project_root)
    socket_path = resolve_socket_path(root)
    generation_id = hashlib.sha1(str(root).encode()).hexdigest()[:12]
    
    return format_json({
        "status": "initialized",
        "socket_path": socket_path,
        "generation_id": generation_id,
        "project_root": str(root),
        "transport": "unix_socket",
        "version": "3.0"
    })


@mcp.tool()
async def perceive(intent: str, file_path: str, content: str = "", 
                   event_id: int | None = None, content_hash: str = "", 
                   cursor_offset: int | None = None, root: str | None = None) -> str:
    """
    [LIVE SYNAPSE] Perception layer analysis: is this edit safe?
    Returns decision (ALLOW/WARN/BLOCK) with confidence and explanation.
    """
    rpc = get_rpc(root)
    res = await rpc.call('perceive', {
        'intent': intent,
        'file_path': file_path,
        'content': content,
        'event_id': event_id or 0,
        'content_hash': content_hash,
        'cursor_offset': cursor_offset or 0
    })
    return format_json(res)


@mcp.tool()
async def evaluate(file_path: str, content: str = "", root: str | None = None) -> str:
    """
    [EVALUATOR] Policy evaluation: does this edit violate repo constraints?
    Returns decision and risk assessment.
    """
    rpc = get_rpc(root)
    res = await rpc.call('evaluate', {
        'file_path': file_path,
        'content': content,
        'timestamp_ms': int(asyncio.get_event_loop().time() * 1000)
    })
    return format_json(res)


@mcp.tool()
async def simulate(file_path: str, content: str = "", root: str | None = None) -> str:
    """
    [WHAT-IF] Simulation: what are the downstream impacts of this edit?
    Returns impact analysis with severity signals.
    """
    rpc = get_rpc(root)
    res = await rpc.call('simulate', {
        'file_path': file_path,
        'content': content,
        'timestamp_ms': int(asyncio.get_event_loop().time() * 1000)
    })
    return format_json(res)


@mcp.tool()
async def set_branch(branch: str, root: str | None = None) -> str:
    """
    [WORLDVIEW] Branch shift: switch analysis context to a different branch.
    """
    rpc = get_rpc(root)
    res = await rpc.call('set_branch', {
        'branch': branch
    })
    return format_json(res)


@mcp.tool()
async def record_outcome(event_id: int, decision: str, accepted: bool, root: str | None = None) -> str:
    """
    [FEEDBACK] Record whether the user accepted or rejected the X-ray decision.
    Used for model training and bias detection.
    """
    rpc = get_rpc(root)
    res = await rpc.call('record_outcome', {
        'event_id': event_id,
        'decision': decision,
        'accepted': accepted
    })
    return format_json(res)


# ─── WebSocket Bridge (Transport Gap Fix) ────────────────────────────────

async def websocket_handler(websocket):
    """
    Bridge between custom VS Code extension protocol (WebSockets) 
    and standard MCP tools.
    """
    logger.info("New WebSocket connection established from extension")
    try:
        async for message in websocket:
            try:
                req = json.loads(message)
                method = req.get("method")
                params = req.get("params", {})
                req_id = req.get("id")

                if not method:
                    continue

                logger.debug(f"WS Bridge Request: {method} (id={req_id})")

                # Map method name to tool
                # FastMCP doesn't have a clean way to call its own tools via name 
                # from inside the same process without going through its own dispatch.
                # Since we defined them as global functions, we can call them directly.
                
                res_json = None
                if method == "initialize":
                    res_json = await initialize(**params)
                elif method == "perceive":
                    res_json = await perceive(**params)
                elif method == "evaluate":
                    res_json = await evaluate(**params)
                elif method == "simulate":
                    res_json = await simulate(**params)
                elif method == "set_branch":
                    res_json = await set_branch(**params)
                elif method == "record_outcome":
                    res_json = await record_outcome(**params)
                elif method == "shutdown":
                    logger.info("Shutdown requested via WS")
                    await websocket.send(json.dumps({"id": req_id, "result": {"status": "ok"}}))
                    os._exit(0)
                else:
                    logger.warning(f"WS Bridge: Unknown method {method}")
                    await websocket.send(json.dumps({
                        "id": req_id, 
                        "error": {"code": -32601, "message": f"Method not found: {method}"}
                    }))
                    continue

                if res_json:
                    # Extension expects the result field to be the parsed object
                    await websocket.send(json.dumps({
                        "id": req_id, 
                        "result": json.loads(res_json)
                    }))

            except Exception as e:
                logger.error(f"WS Bridge Error processing message: {e}")
                if 'req_id' in locals():
                    await websocket.send(json.dumps({
                        "id": req_id, 
                        "error": {"code": -32603, "message": str(e)}
                    }))
    except websockets.exceptions.ConnectionClosed:
        logger.info("WebSocket connection closed")

async def run_ws_server():
    port = 9841
    logger.info(f"Starting WebSocket Bridge on ws://localhost:{port}...")
    async with websockets.serve(websocket_handler, "localhost", port):
        await asyncio.Future()  # run forever

async def main():
    # Use environment to decide transport (standard MCP stdio vs Bridge)
    transport = os.environ.get("MCP_TRANSPORT", "stdio")
    
    if transport == "stdio":
        # Start the WebSocket bridge as a background task
        asyncio.create_task(run_ws_server())
        
        # Now run the MCP server in stdio mode
        # We use the underlying mcp library's stdio transport
        from mcp.server.stdio import stdio_server
        server = mcp._mcp_server
        async with stdio_server() as (read_stream, write_stream):
            await server.run(
                read_stream, 
                write_stream, 
                server.create_initialization_options()
            )
    else:
        # SSE mode
        await mcp.run_sse()

if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
