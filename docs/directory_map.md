# Directory Ownership Map

This file is the stable directory map for agents working on Pi Lite.

## Product Boundary

Pi Lite is a deterministic advisory codebase X-ray substrate. It reveals structure and impact. It must not enforce saves, approve work, block actions, or perform autonomous edits.

## Top-Level Directories

| Path | Owner | Purpose | Notes |
|---|---|---|---|
| `rust_core/` | Rust substrate | Deterministic indexing, graph storage, traversal, impact analysis, topology, cache stats, DirectSocket RPC server | Hot path. Keep deterministic and bounded. |
| `pi_shared/` | Rust shared contracts | Cross-crate symbol/data contracts | Avoid breaking serialized/public structs without migration. |
| `mcp_server/` | MCP edge layer | Python MCP tool registration, advisory envelopes, bridge recovery tool, and Rust RPC client | No production analysis ownership. |
| `vscode_extension/` | IDE integration | Advisory diagnostics, CodeLens, dashboards, DirectSocket/WebSocket client | Never block saves. Never apply edits. |
| `dashboard/` | Standalone telemetry | Read-only local telemetry dashboard, reboot endpoint, and export bundle | Must not alter Rust analysis behavior. |
| `certifications/` | Optional operational checks | Certification scenarios for local operational confidence | Not a hot runtime path. |
| `docs/` | Human and agent documentation | Contracts, release docs, roadmap, architecture guardrails | Keep current with code changes. |
| `scripts/` | Validation/release/ops helpers | Smoke tests, invariant checks, benchmarks, bridge reboot | Scripts should be runnable from repo root. |

## Important Entry Points

| Entry point | Purpose |
|---|---|
| `rust_core/src/main/mod.rs` | Rust substrate binary entry, configured by `rust_core/Cargo.toml` as `pi_server`. |
| `rust_core/src/lib.rs` | Rust library/PyO3 entry and public module exports. |
| `rust_core/src/main/rpc.rs` | Length-prefixed Unix socket RPC handling. |
| `rust_core/src/topology/mod.rs` | Rust-owned production topology scanner and topology cache stats. |
| `mcp_server/server.py` | FastMCP tool server and canonical MCP envelope responses. |
| `mcp_server/rpc_client.py` | Python client for Rust DirectSocket RPC. |
| `vscode_extension/src/extension.ts` | VS Code activation and command registration. |
| `vscode_extension/src/client/mcpClient.ts` | IDE bridge client with WebSocket and DirectSocket fallback. |
| `vscode_extension/src/client/socketClient.ts` | DirectSocket client for the Rust substrate. |
| `dashboard/server.py` | Standalone telemetry dashboard HTTP server and bridge reboot endpoint. |
| `dashboard/summary.py` | Telemetry aggregation from logs and Rust-exported status reports. |
| `pi_lite_start.sh` | Local multi-process startup script. |
| `scripts/reboot_bridge.sh` | Restarts Python MCP bridge/dashboard without restarting Rust substrate. |

## Intentional Non-Restructure Decision

Do not perform broad directory moves unless a test or release blocker requires it. The current layout separates runtime ownership by layer and is stable for agents. Large directory moves risk breaking:

- Cargo manifest paths
- VS Code extension imports
- dashboard imports
- release scripts
- GitHub Actions
- user startup muscle memory

Use this document and `AGENTS.md` for clarity instead of performing broad moves.

## Rust Topology Ownership

Production topology analysis belongs to Rust at `rust_core/src/topology/mod.rs`.

Python must not reintroduce a production topology scanner or fallback path. MCP and dashboard code should call or read Rust-owned topology outputs only.

## Dashboard Distinction

There are two dashboards:

- VS Code X-ray dashboard: `vscode_extension/src/ui/XrayInsightDashboard.ts`
- Standalone telemetry dashboard: `dashboard/`

Both are read-only/advisory display surfaces.
