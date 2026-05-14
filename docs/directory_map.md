# Directory Ownership Map

This file is the stable directory map for agents working on Pi Lite. It explains ownership without requiring a pre-stable runtime restructure.

## Product Boundary

Pi Lite is a deterministic advisory codebase X-ray substrate. It reveals structure and impact. It must not enforce saves, approve work, block actions, or perform autonomous edits.

## Top-Level Directories

| Path | Owner | Purpose | Notes |
|---|---|---|---|
| `rust_core/` | Rust substrate | Deterministic indexing, graph storage, traversal, impact analysis, DirectSocket RPC server | Hot path. Keep deterministic and bounded. |
| `pi_shared/` | Rust shared contracts | Cross-crate symbol/data contracts | Avoid breaking serialized/public structs without migration. |
| `mcp_server/` | MCP edge layer | Python MCP tools, RPC client, topology scanner shared by MCP/dashboard | Returns standard advisory envelopes. |
| `vscode_extension/` | IDE integration | Advisory diagnostics, CodeLens, dashboards, DirectSocket/WebSocket client | Never block saves. Never apply edits. |
| `dashboard/` | Standalone telemetry | Read-only local telemetry dashboard and export bundle | Must not alter runtime behavior. |
| `docs/` | Human and agent documentation | Contracts, release docs, roadmap, architecture guardrails | Keep current with code changes. |
| `scripts/` | Validation/release helpers | Smoke tests and invariant checks | Scripts should be runnable from repo root. |
| `tests/` | Python integration/unit tests | Topology scanner and edge-layer tests | Rust tests live under `rust_core/tests/`. |

## Important Entry Points

| Entry point | Purpose |
|---|---|
| `rust_core/src/main/mod.rs` | Rust substrate binary entry, configured by `rust_core/Cargo.toml` as `pi_server`. |
| `rust_core/src/lib.rs` | Rust library/PyO3 entry and public module exports. |
| `rust_core/src/main/rpc.rs` | Length-prefixed Unix socket RPC handling. |
| `mcp_server/server.py` | FastMCP tool server and canonical MCP envelope responses. |
| `mcp_server/rpc_client.py` | Python client for Rust DirectSocket RPC. |
| `mcp_server/topology_scanner.py` | Bounded deterministic edge-layer topology extraction. |
| `vscode_extension/src/extension.ts` | VS Code activation and command registration. |
| `vscode_extension/src/client/mcpClient.ts` | IDE bridge client with WebSocket and DirectSocket fallback. |
| `dashboard/server.py` | Standalone telemetry dashboard HTTP server. |
| `dashboard/summary.py` | Telemetry aggregation and topology summary feed. |
| `pi_lite_start.sh` | Local multi-process startup script. |

## Intentional Non-Restructure Decision

Do not move runtime files before `v0.1.0` stable unless a test or release blocker requires it. The current folder layout is layer-based and stable. Large directory moves risk breaking:

- Cargo manifest paths
- VS Code extension imports
- dashboard imports
- release scripts
- GitHub Actions
- user startup muscle memory

Use this document and `AGENTS.md` for clarity instead of performing broad moves during RC stabilization.

## Shared Edge Scanner Note

`mcp_server/topology_scanner.py` is intentionally shared by both the MCP server and standalone dashboard. It is an edge-layer scanner, not Rust graph truth.

## Dashboard Distinction

There are two dashboards:

- VS Code X-ray dashboard: `vscode_extension/src/ui/XrayInsightDashboard.ts`
- Standalone telemetry dashboard: `dashboard/`

Both are read-only/advisory display surfaces.
