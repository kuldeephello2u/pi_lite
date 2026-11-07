# Pi Lite MCP Contracts

This document is the source of truth for the current production MCP surface.

Pi Lite is a deterministic, read-only codebase X-ray provider. MCP tools inspect indexed structure and return advisory information for IDE agents.

## Product Boundary

Pi Lite provides structural truth. Antigravity and other IDE agents decide how to use that truth.

The tool surface is grouped into three layers:

1. Core X-ray tools
2. Runtime and diagnostic tools
3. IDE compatibility tools

Only the core X-ray tools are the primary product surface. Runtime and IDE compatibility tools exist to support connection health, live editor integration, and observability.

## Standard Response Envelope

Every production MCP tool should return this shape when possible:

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

## Core X-ray Tools

These are the primary Pi Lite product tools. They reveal codebase structure without choosing implementation actions.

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

### `scan_topology`

Extract microservice topology including HTTP routes, RPCs, topics, databases, tables, and deployments.

Input:

```json
{
  "mode": "full | incremental | cached",
  "workspace": "/absolute/path/to/workspace"
}
```

Scope: `repo`

Expected data includes:
- `services`: list of discovered service boundaries.
- `http_routes`: discovered HTTP endpoints and frameworks.
- `proto_rpcs`: gRPC service and RPC contracts.
- `topics`: event destinations with destination classification (`topic`, `queue`, `routing_key`, `channel`).
- `deployments`: container and orchestration units (compose services, Kubernetes workloads, Dockerfiles).
- `entities`: normalized architectural entity graph (`service`, `http_route`, `proto_rpc`, `message_topic`, `deployment_unit`, `database`, `database_table`, `orm_model`).
- `relationships`: directional relationships (`calls`, `publishes_to`, `consumes_from`, `exposes`, `runs`, `connects_to`, `reads_from`, `writes_to`, `maps_to`, `foreign_key_to`).
- `diagnostics`: parser notices, unsupported language warnings, and resource cutoffs.
- `metrics`: telemetry and language discovery accounting.
- `files_scanned`: integer candidate count.
- `truncated`: boolean flag indicating if `MAX_FILES` (10k) or `MAX_TOTAL_BYTES` (50MB) budget was reached.

### `trace_service_flow`

Trace topology objects related to one service.

Input:

```json
{"service": "orders"}
```

Scope: `service`

Expected data includes related deployments, routes, RPCs, and topics.

### `analyze_unified_impact`

Consolidate multi-domain structural blast radius across code AST callers, HTTP routes, gRPC RPCs, message broker pub/sub topics, database tables/ORM models, and required documentation sync.

Input:

```json
{
  "files": ["src/service/handler.py"],
  "symbols": ["process_order"],
  "argument_filter": "record_outcome",
  "max_depth": 3,
  "max_entities": 250,
  "max_edges": 500,
  "provider_timeout_seconds": 4.0,
  "include_docs": true,
  "include_db": true,
  "include_topology": true,
  "include_code": true,
  "workspace": "/path/to/repo"
}
```

Scope: `repo`

Expected data includes:
- `target_files`: list of target file paths analyzed.
- `target_symbols`: list of target symbols analyzed.
- `answerability`: answerability status (`COMPLETE`, `PARTIAL_DYNAMIC_GAP`, `UNANSWERABLE`).
- `unresolved_callsites`: unverified dynamic callsites, parameter expressions, or reflection gaps.
- `resolution_distribution`: breakdown of discovered entities by `ResolutionEvidence` tier (`STATIC_RESOLVED`, `RUNTIME_TRACED`, `HEURISTIC_TEXTUAL`, `UNKNOWN`).
- `risk_score`: normalized composite risk score (0.0 to 1.0).
- `risk_level`: classification (`low`, `medium`, `high`, `critical`).
- `impacted_services`: enclosing and downstream service boundaries.
- `impacted_routes`: HTTP routes and RPC endpoints exposed or affected.
- `impacted_topics`: message broker event destinations (`publishes_to`, `consumes_from`).
- `impacted_databases`: database tables and ORM models, including `inference_method` provenance (`explicit_orm_declaration`, `direct_schema_evidence`, `query_callsite`, or `naming_heuristic`).
- `impacted_code`: direct callers, dependent symbols, and affected test suites.
- `impacted_docs`: documentation files requiring synchronization with urgency checklist.
- `graph_edges`: directional cross-layer dependency relationships carrying discrete `resolution_evidence`.
- `warnings`: diagnostic cutoff and gap notices (e.g. `DYNAMIC_DISPATCH_GAP`, `ALIAS_REASSIGNMENT_GAP`, `DIRECT_DEPENDENCIES_TRUNCATED`, `EDGES_BUDGET_EXCEEDED`, `MANDATORY_DOC_DRIFT`).
- `metrics`: duration, provider execution status, and latency accounting.

> [!IMPORTANT]
> **MCP Schema Distribution Note**: The Antigravity agent IDE lazily loads tool parameter schemas from `<appDataDir>/mcp/pi_lite/analyze_unified_impact.json` (`/home/kuldeep/.gemini/antigravity/mcp/pi_lite/analyze_unified_impact.json`). FastMCP dynamically serves the tool signature at runtime, but client-side IDE environments require syncing this external schema file alongside Python implementation deployments.

## Runtime And Diagnostic Tools

These tools support connection setup, runtime health, and operational visibility.

### `initialize`

Initialize or negotiate runtime transport details.

Input:

```json
{"project_root": "/path/to/repo"}
```

Scope: `runtime`

Expected data includes runtime status, generation ID, transport details, and socket path when available.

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

## IDE Compatibility Tools

These tools support live editor integration. They are allowed only as advisory signal and observability paths.

### `perceive`

Return live editor X-ray context for a file edit/open/save event.

### `evaluate`

Return advisory structural evaluation for current file content.

### `simulate`

Return likely structural impact for proposed content or a proposed change. This is advisory simulation, not implementation authority.

### `set_branch`

Set the active Git branch context for graph/worldview selection.

### `record_outcome`

Record optional observability feedback about whether a suggested check or insight was useful.

### `postflight_batch`

Record a unified batch of outcome events (`edit_completed`, `tests_run`, `commit_created`, `task_completed`) in a single round-trip, evaluating documentation impact against modified working tree files and generating synchronization checklists.

Input:

```json
{
  "files_changed": 1,
  "tests_passed": true,
  "agent": "antigravity",
  "task_id": "optional-task-id",
  "workspace": "/path/to/repo"
}
```

Scope: `repo`

Expected data includes event persistence status and optional `documentation_impact` checklist (`needs_update`, `mandatory`, `recommended`).

## Future Friendly Aliases

The following aliases may be introduced later without replacing the canonical tools:

- `get_codebase_xray` -> `scan_topology` plus `status` summary
- `trace_connection` -> `trace_dependencies` or `trace_service_flow`
- `get_impact_preview` -> `analyze_impact`
- `query_symbol_graph` -> `trace_dependencies`
- `map_service_dependencies` -> `scan_topology`
- `simulate_change` -> `simulate`

## Compatibility Rule

Do not rename the canonical tools without a versioned migration. Aliases may exist, but the grouped tools above define the production boundary.
