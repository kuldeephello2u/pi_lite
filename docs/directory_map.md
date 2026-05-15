# Directory Ownership Map

This file is the stable directory map for agents working on Pi Lite.

## Product Boundary

Pi Lite is a deterministic advisory codebase X-ray substrate. It reveals structure and impact. It must not enforce saves, approve work, block actions, or perform autonomous edits.

## Directory Rule

Application code is intentionally grouped by runtime feature/layer, not by file type:

```text
Rust substrate        -> rust_core/
Python MCP bridge     -> mcp_server/
Telemetry dashboard   -> dashboard/
VS Code integration   -> vscode_extension/
Shared Rust contracts -> pi_shared/
```

Do not create deep feature nests. For application code, keep new files within three meaningful levels below the layer root whenever practical.

Examples:

```text
rust_core/src/topology/mod.rs       OK
mcp_server/server.py                OK
dashboard/server.py                 OK
vscode_extension/src/client/*.ts    OK
```

## Top-Level Directories

| Path | Owner | Purpose | Notes |
|---|---|---|---|
| `rust_core/` | Rust substrate | Deterministic indexing, graph storage, traversal, impact analysis, topology, cache stats, DirectSocket RPC server | Hot path. Keep deterministic and bounded. |
| `pi_shared/` | Rust shared contracts | Cross-crate symbol/data contracts | Avoid breaking serialized/public structs without migration. |
| `mcp_server/` | MCP edge layer | Python MCP tool registration, advisory envelopes, bridge recovery tool, and Rust RPC client | No production analysis ownership. |
| `vscode_extension/` | IDE integration | Advisory diagnostics, CodeLens, dashboards, DirectSocket/WebSocket client | Never block saves. Never apply edits. |
| `dashboard/` | Standalone telemetry | Read-only local telemetry dashboard, reboot endpoint, and export bundle | Must not alter Rust analysis behavior. |
| `certifications/` | Optional operational checks | Certification scenarios for local operational confidence | Not a hot runtime path. Do not delete without call-site proof. |
| `docs/` | Human and agent documentation | Contracts, release docs, roadmap, architecture guardrails | Keep current with code changes. |
| `scripts/` | Validation/release/ops helpers | Smoke tests, invariant checks, benchmarks, bridge reboot | Scripts should be runnable from repo root unless documented otherwise. |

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

## Script Inventory

| Path | Category | Purpose | Runtime hot path? |
|---|---|---|---|
| `scripts/smoke_release.sh` | Release validation | Runs invariant, Rust, Python, topology ownership, and extension checks | No |
| `scripts/check_architecture_invariants.py` | Guardrail | Blocks legacy/control terminology and forbidden runtime patterns | No |
| `scripts/benchmark_topology_rpc.py` | Benchmark | Measures Rust topology RPC latency directly through the Unix socket | No |
| `scripts/reboot_bridge.sh` | Operations | Restarts Python MCP bridge and dashboard only | Operational wrapper |
| `scripts/benchmark.py` | Optional benchmark | Historical/optional benchmark helper | No |
| `scripts/verify_optimizations.py` | Optional validation | Optimization verification helper | No |
| `scripts/verify_production.sh` | Optional validation | Production-readiness helper | No |
| `scripts/emit_metrics.py` | Optional telemetry | Emits or inspects metrics for local validation | No |
| `scripts/pi-lite-cli` | Optional CLI | Local operator helper | No |

Optional scripts are not deletion-approved by this map. Delete only after listing call sites and confirming zero production, CI, doc, and test references.

## Intentional Non-Restructure Decision

No broad directory move is currently recommended. The current layout already separates runtime ownership by feature/layer and is stable for agents. Large directory moves risk breaking:

- Cargo manifest paths
- VS Code extension imports
- dashboard imports
- release scripts
- GitHub Actions
- user startup muscle memory

Use this document and `AGENTS.md` for clarity instead of performing broad moves unless a concrete test or release blocker requires relocation.

## Rust Topology Ownership

Production topology analysis belongs to Rust at `rust_core/src/topology/mod.rs`.

Python must not reintroduce a production topology scanner or fallback path. MCP and dashboard code should call or read Rust-owned topology outputs only.

## Dashboard Distinction

There are two dashboards:

- VS Code X-ray dashboard: `vscode_extension/src/ui/XrayInsightDashboard.ts`
- Standalone telemetry dashboard: `dashboard/`

Both are read-only/advisory display surfaces.
