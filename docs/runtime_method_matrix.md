# Runtime Method Compatibility Matrix

Pi Lite has two public method layers:

1. **Core MCP X-ray tools** used by agents and dashboards for structural truth.
2. **Runtime and IDE compatibility methods** used by the VS Code extension and local bridge for live editor integration.

All methods must remain advisory, read-oriented, or context-selection paths. Planning, editing, and final decisions belong to Antigravity or another IDE agent.

## Core MCP X-ray Tools

| Method | Caller | Owner | Purpose | Response |
|---|---|---|---|---|
| `inspect_file` | Agent / MCP client | Python MCP -> Rust RPC | File-level structure truth | Standard envelope |
| `analyze_impact` | Agent / MCP client | Python MCP -> Rust RPC | Symbol/file blast radius | Standard envelope |
| `trace_dependencies` | Agent / MCP client | Python MCP -> Rust `query_symbol_graph` | Bounded graph traversal | Standard envelope |
| `scan_topology` | Agent / dashboard | Python MCP edge scanner | Services, routes, RPCs, topics, deployments | Standard envelope |
| `trace_service_flow` | Agent / dashboard | Python MCP edge scanner | Service-related topology objects | Standard envelope |
| `status` | Agent / dashboard | Python MCP -> Rust `get_operational_stats` | Runtime health and graph metrics | Standard envelope |
| `check_architecture` | Agent / dashboard | Python MCP + topology scanner | Architecture shape and advisory signals | Standard envelope |

## Runtime And IDE Compatibility Methods

| Method | Caller | Expected owner | Purpose | Notes |
|---|---|---|---|---|
| `initialize` | VS Code extension | WebSocket bridge | Negotiate transport, socket path, generation ID | Runtime handshake only |
| `perceive` | `MCPClient.requestSignal` | WebSocket bridge or Rust compatibility path | Live editor X-ray signal | Advisory only |
| `evaluate` | VS Code extension | WebSocket bridge or Rust compatibility path | Advisory structural evaluation of current file content | No enforcement |
| `simulate` | VS Code extension | WebSocket bridge or Rust compatibility path | Advisory impact preview for proposed content/action | No implementation authority |
| `set_branch` | VS Code extension | WebSocket bridge and/or Rust context layer | Select active Git branch worldview | Context selection only |
| `record_outcome` | Telemetry tooling | Dashboard/telemetry path | Record optional usage/outcome label | Must not alter graph semantics |
| `shutdown` | VS Code extension | WebSocket bridge | Graceful local runtime shutdown | Runtime lifecycle only |

## Current Implementation Notes

- The reviewed Rust DirectSocket RPC currently supports `heartbeat`, `query_symbol_graph`, `analyze_impact`, `get_operational_stats`, `index_directory`, and `inspect_file`.
- The VS Code extension may attempt hot-path calls for `perceive`, `evaluate`, `simulate`, and `set_branch`; if these are not supported by the DirectSocket runtime, the extension should fall back to the WebSocket bridge or return a neutral advisory response.
- If a compatibility method becomes important for latency, either implement it in Rust RPC explicitly or document it as bridge-only.

## Boundary Rules

- Runtime methods may return risk, confidence, impact, and topology signals.
- Runtime methods must not block saves, apply patches, approve/deny work, or change agent behavior automatically.
- Outcome telemetry is observational only.
- Branch selection may change graph context but must not reinterpret historical results silently; include generation or graph metadata when available.

## Future Alias Strategy

The following aliases may be added later for agent ergonomics without replacing the canonical tools:

| Alias | Maps to |
|---|---|
| `get_codebase_xray` | `scan_topology` + `status` summary |
| `trace_connection` | `trace_dependencies` or `trace_service_flow` |
| `get_impact_preview` | `analyze_impact` |
| `query_symbol_graph` | `trace_dependencies` |
| `map_service_dependencies` | `scan_topology` |
| `simulate_change` | `simulate` |
