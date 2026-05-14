# Pi Lite MCP Contracts

This document is the source of truth for the current production MCP surface.

Pi Lite is a deterministic, read-only codebase X-ray provider. MCP tools inspect indexed structure and return advisory information for IDE agents.

## Standard Response Envelope

Every production MCP tool should return this shape:

```json
{
  "summary": "Short human-readable answer.",
  "insight": {
    "risk": "low",
    "confidence": 1.0,
    "scope": "repo"
  },
  "data": {},
  "actions": [],
  "meta": {}
}
```

Fields:

- `summary`: compact explanation for the agent or user.
- `insight.risk`: advisory structural risk such as `low`, `medium`, `high`, or `unknown`.
- `insight.confidence`: signal confidence from `0.0` to `1.0`.
- `insight.scope`: `file`, `symbol`, `service`, `repo`, or `runtime`.
- `data`: deterministic structured result payload.
- `actions`: optional suggested checks.
- `meta`: latency, graph version, generation ID, cache state, budget usage, and transport metadata.

## Canonical Tools

### `inspect_file`

Read and summarize a file's structural truth.

Input:

```json
{"path": "src/example.py"}
```

Scope: `file`

Expected data includes file path, canonical file key, symbols, outgoing calls, and freshness metadata.

### `analyze_impact`

Analyze the structural impact of changing a symbol.

Input:

```json
{"symbol": "module.function"}
```

Scope: `symbol`

Expected data includes impacted nodes, affected files or symbols when available, traversal metadata, and omitted counts when results are compressed.

### `trace_dependencies`

Trace graph dependencies for a symbol up to a bounded depth.

Input:

```json
{"symbol": "module.function", "depth": 3}
```

Scope: `symbol`

Depth must be bounded by the server. Traversal order must be deterministic for the same graph version.

### `status`

Return operational status and metrics for the deterministic X-ray engine.

Input:

```json
{}
```

Scope: `runtime`

Expected data includes graph size, graph version, snapshot/cache health, watcher/indexing state, memory, and telemetry when available.

### `check_architecture`

Analyze high-level architecture shape from graph and topology signals.

Input:

```json
{}
```

Scope: `repo`

Expected data includes node and edge counts, graph density, service count, route/RPC/topic/deployment counts, and advisory structural signals.

### `scan_topology`

Extract microservice topology such as HTTP routes, RPCs, topics, and deployments.

Input:

```json
{}
```

Scope: `repo`

Expected data includes services, HTTP routes, proto RPCs, topics, deployment units, and scan budget metadata.

### `trace_service_flow`

Trace topology objects related to one service.

Input:

```json
{"service": "orders"}
```

Scope: `service`

Expected data includes related deployments, routes, RPCs, and topics.

## Compatibility Rule

Do not rename the canonical tools without a versioned migration. Older or future names may exist as aliases, but these seven tools remain the production surface until this document is explicitly versioned.
