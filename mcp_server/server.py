import logging
import os
import sys
import json
from time import perf_counter
from typing import Any
from fastmcp import FastMCP
from mcp_server.rpc_client import RpcClient
from mcp_server import topology_scanner

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    stream=sys.stderr
)
logger = logging.getLogger("pi_lite.mcp_server")

mcp = FastMCP("pi-lite")
rpc = RpcClient()

def format_json(data: Any) -> str:
    return json.dumps(data, indent=2, sort_keys=True)

def response_envelope(summary: str, data: Any, *, risk: str = "low", confidence: float = 1.0,
                      scope: str = "repo", actions: list[str] | None = None,
                      meta: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "summary": summary,
        "insight": {
            "risk": risk,
            "confidence": confidence,
            "scope": scope,
        },
        "data": data,
        "actions": actions or [],
        "meta": meta or {},
    }

def root_dir() -> str:
    return os.environ.get("PI_LITE_ROOT", os.getcwd())

def elapsed_ms(start: float) -> float:
    return round((perf_counter() - start) * 1000, 2)

def count_field(value: Any, key: str) -> int:
    if isinstance(value, dict):
        item = value.get(key)
        if isinstance(item, int):
            return item
        if isinstance(item, list):
            return len(item)
        if isinstance(item, dict):
            return len(item)
    return 0

def stats_number(stats: Any, *keys: str) -> int:
    if not isinstance(stats, dict):
        return 0
    for key in keys:
        value = stats.get(key)
        if isinstance(value, int):
            return value
        if isinstance(value, float):
            return int(value)
    return 0

@mcp.tool()
async def inspect_file(
    path: str,
    agent: str = "antigravity",
    task_id: str | None = None,
    session_id: str | None = None,
    workspace: str | None = None,
    intent: str | None = None
) -> str:
    """Read and summarize a file's structure truth."""
    start = perf_counter()
    params = {"path": path}
    params.update(filter_correlation(agent, task_id, session_id, workspace, intent))
    
    res = await rpc.call("inspect_file", params)
    symbols = count_field(res, "symbols")
    calls = count_field(res, "outgoing_calls")
    return format_json(response_envelope(
        f"Inspected {path}: {symbols} symbols and {calls} outgoing calls found.",
        res,
        scope="file",
        actions=["Use analyze_impact for symbols with broad graph reach."] if symbols else [],
        meta={"tool": "inspect_file", "latency_ms": elapsed_ms(start)},
    ))

@mcp.tool()
async def analyze_impact(
    symbol: str,
    agent: str = "antigravity",
    task_id: str | None = None,
    session_id: str | None = None,
    workspace: str | None = None,
    intent: str | None = None
) -> str:
    """Analyze the impact of a symbol change across the graph."""
    start = perf_counter()
    params = {"symbol": symbol}
    params.update(filter_correlation(agent, task_id, session_id, workspace, intent))
    
    res = await rpc.call("analyze_impact", params)
    impacted = count_field(res, "impact_nodes") or count_field(res, "nodes") or count_field(res, "affected")
    risk = "high" if impacted >= 25 else "medium" if impacted >= 8 else "low"
    return format_json(response_envelope(
        f"Impact analysis for {symbol}: {impacted} impacted graph objects estimated.",
        res,
        risk=risk,
        confidence=0.9,
        scope="symbol",
        actions=["Trace dependencies before editing this symbol."] if risk != "low" else [],
        meta={"tool": "analyze_impact", "latency_ms": elapsed_ms(start)},
    ))

@mcp.tool()
async def trace_dependencies(
    symbol: str,
    depth: int = 3,
    agent: str = "antigravity",
    task_id: str | None = None,
    session_id: str | None = None,
    workspace: str | None = None,
    intent: str | None = None
) -> str:
    """Trace dependencies for a given symbol up to a certain depth."""
    start = perf_counter()
    bounded_depth = max(1, min(int(depth), 8))
    params = {"symbol": symbol, "depth": bounded_depth}
    params.update(filter_correlation(agent, task_id, session_id, workspace, intent))
    
    res = await rpc.call("query_symbol_graph", params)
    graph_count = count_field(res, "graph")
    return format_json(response_envelope(
        f"Traced dependencies for {symbol} to depth {bounded_depth}: {graph_count} nodes returned.",
        res,
        risk="medium" if graph_count >= 25 else "low",
        confidence=0.9,
        scope="symbol",
        actions=["Depth was bounded to protect the hot query path."] if bounded_depth != depth else [],
        meta={"tool": "trace_dependencies", "latency_ms": elapsed_ms(start), "requested_depth": depth, "bounded_depth": bounded_depth},
    ))

@mcp.tool()
async def status(
    agent: str = "antigravity",
    task_id: str | None = None,
    session_id: str | None = None,
    workspace: str | None = None,
    intent: str | None = None
) -> str:
    """Check the operational status and metrics of the deterministic X-ray engine."""
    start = perf_counter()
    params = filter_correlation(agent, task_id, session_id, workspace, intent)
    res = await rpc.call("get_operational_stats", params)
    return format_json(response_envelope(
        "Pi Lite runtime status and graph metrics retrieved.",
        res,
        scope="runtime",
        meta={"tool": "status", "latency_ms": elapsed_ms(start)},
    ))

@mcp.tool()
async def check_architecture(
    agent: str = "antigravity",
    task_id: str | None = None,
    session_id: str | None = None,
    workspace: str | None = None,
    intent: str | None = None
) -> str:
    """Analyze high-level architecture shape, service topology, and graph health."""
    start = perf_counter()
    params = filter_correlation(agent, task_id, session_id, workspace, intent)
    stats = await rpc.call("get_operational_stats", params)
    topo = topology_scanner.scan_service_topology(root_dir())

    node_count = stats_number(stats, "graph_nodes", "node_count", "nodes")
    edge_count = stats_number(stats, "graph_edges", "edge_count", "edges")
    service_count = len(topo.get("services", []))
    route_count = len(topo.get("http_routes", []))
    rpc_count = len(topo.get("proto_rpcs", []))
    topic_count = len(topo.get("topics", []))
    deployment_count = len(topo.get("deployments", []))
    density = round(edge_count / node_count, 3) if node_count else 0

    signals: list[dict[str, str]] = []
    if node_count == 0:
        signals.append({"kind": "empty_graph", "severity": "high", "message": "No graph nodes are indexed yet."})
    if density > 8:
        signals.append({"kind": "dense_graph", "severity": "medium", "message": "Graph density is high; inspect coupling hotspots."})
    if service_count > 1 and route_count + rpc_count + topic_count == 0:
        signals.append({"kind": "service_boundary_unclear", "severity": "medium", "message": "Services were inferred but no API/RPC/topic contracts were detected."})
    if topo.get("truncated"):
        signals.append({"kind": "topology_scan_truncated", "severity": "medium", "message": "Topology scan reached its file budget."})

    risk = "high" if any(s["severity"] == "high" for s in signals) else "medium" if signals else "low"
    data = {
        "graph": {"nodes": node_count, "edges": edge_count, "density": density},
        "topology": {
            "services": service_count,
            "http_routes": route_count,
            "proto_rpcs": rpc_count,
            "topics": topic_count,
            "deployments": deployment_count,
            "files_scanned": topo.get("files_scanned", 0),
            "truncated": bool(topo.get("truncated")),
        },
        "signals": signals,
        "runtime": stats,
    }
    return format_json(response_envelope(
        f"Architecture check: {node_count} graph nodes, {edge_count} edges, {service_count} services, {len(signals)} signals.",
        data,
        risk=risk,
        confidence=0.85,
        scope="repo",
        actions=[s["message"] for s in signals],
        meta={"tool": "check_architecture", "latency_ms": elapsed_ms(start)},
    ))

@mcp.tool()
async def scan_topology(
    agent: str = "antigravity",
    task_id: str | None = None,
    session_id: str | None = None,
    workspace: str | None = None,
    intent: str | None = None
) -> str:
    """Extract microservice topology: HTTP routes, RPCs, topics, and deployments."""
    start = perf_counter()
    topo = topology_scanner.scan_service_topology(root_dir())
    services = len(topo.get("services", []))
    routes = len(topo.get("http_routes", []))
    
    latency = elapsed_ms(start)
    res_bytes = len(json.dumps(topo).encode("utf-8"))
    correlation = filter_correlation(agent, task_id, session_id, workspace, intent)
    log_python_tool_call("scan_topology", latency, True, res_bytes, correlation)

    return format_json(response_envelope(
        f"Scanned topology: {services} services and {routes} HTTP routes detected.",
        topo,
        risk="medium" if topo.get("truncated") else "low",
        confidence=0.85,
        scope="repo",
        actions=["Topology scan reached its file budget; narrow PI_LITE_ROOT if needed."] if topo.get("truncated") else [],
        meta={"tool": "scan_topology", "latency_ms": latency},
    ))

@mcp.tool()
async def trace_service_flow(
    service: str,
    agent: str = "antigravity",
    task_id: str | None = None,
    session_id: str | None = None,
    workspace: str | None = None,
    intent: str | None = None
) -> str:
    """Trace dependencies and flow for a specific service."""
    start = perf_counter()
    flow = topology_scanner.trace_service_dependencies(root_dir(), service)
    related = sum(len(flow.get(key, [])) for key in ("deployments", "http_routes", "proto_rpcs", "topics"))
    
    latency = elapsed_ms(start)
    res_bytes = len(json.dumps(flow).encode("utf-8"))
    correlation = filter_correlation(agent, task_id, session_id, workspace, intent)
    log_python_tool_call("trace_service_flow", latency, True, res_bytes, correlation)

    return format_json(response_envelope(
        f"Service flow for {service}: {related} related topology objects found.",
        flow,
        risk="medium" if related >= 20 else "low",
        confidence=0.85,
        scope="service",
        actions=["Run scan_topology for repository-wide context."] if related == 0 else [],
        meta={"tool": "trace_service_flow", "latency_ms": latency},
    ))

@mcp.tool()
async def record_outcome(
    event: str,
    tool: str | None = None,
    success: bool = True,
    agent: str = "antigravity",
    task_id: str | None = None,
    session_id: str | None = None,
    workspace: str | None = None,
    intent: str | None = None
) -> str:
    """Record an agent outcome or task event for telemetry correlation."""
    start = perf_counter()
    params = {
        "event": event,
        "tool": tool,
        "success": success
    }
    params.update(filter_correlation(agent, task_id, session_id, workspace, intent))
    
    res = await rpc.call("record_outcome", params)
    return format_json(response_envelope(
        f"Recorded agent event: {event}",
        res,
        scope="runtime",
        meta={"tool": "record_outcome", "latency_ms": elapsed_ms(start)},
    ))

def filter_correlation(agent: str, task_id: str | None, session_id: str | None, workspace: str | None, intent: str | None) -> dict[str, str]:
    fields = {"agent": agent}
    if task_id: fields["task_id"] = task_id
    if session_id: fields["session_id"] = session_id
    if workspace: fields["workspace"] = workspace
    if intent: fields["intent"] = intent
    return fields

def log_python_tool_call(tool: str, latency_ms: float, success: bool, result_size_bytes: int, correlation: dict[str, str]) -> None:
    try:
        from datetime import datetime, timezone
        root = root_dir()
        log_dir = os.path.join(root, ".pi_lite", "logs")
        os.makedirs(log_dir, exist_ok=True)
        log_path = os.path.join(log_dir, "mcp_tools.jsonl")
        
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "tool": tool,
            "latency_ms": latency_ms,
            "success": success,
            "result_size_bytes": result_size_bytes,
        }
        entry.update(correlation)
        
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
    except Exception as e:
        logger.warning(f"Failed to log Python tool call: {e}")

if __name__ == "__main__":
    transport = os.environ.get("MCP_TRANSPORT", "stdio")
    if transport == "sse":
        mcp.run(transport="sse", host="0.0.0.0", port=8000)
    else:
        mcp.run(transport="stdio")
