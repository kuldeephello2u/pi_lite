# Pi Lite Agent Guide

Pi Lite is a deterministic advisory codebase X-ray substrate for Antigravity and other IDE agents.

Pi Lite reveals structure, dependencies, impact, service topology, and runtime health. It does not plan edits, apply patches, approve work, block saves, or enforce policy.

```text
Pi Lite     -> deterministic structural signals
Antigravity -> planning, editing, execution, user interaction, verification
```

## Directory Map

| Path | Purpose |
|---|---|
| `rust_core/` | Rust graph, index, traversal, impact, snapshot, and DirectSocket runtime. |
| `pi_shared/` | Shared Rust contracts. |
| `mcp_server/` | Python MCP tools, Rust RPC client, and shared topology scanner. |
| `vscode_extension/` | Advisory IDE integration: diagnostics, lenses, dashboards, and transport client. |
| `dashboard/` | Standalone read-only telemetry dashboard. |
| `scripts/` | Smoke tests and invariant checks. |
| `tests/` | Python tests. Rust tests live under `rust_core/tests/`. |
| `docs/` | Contracts, release docs, roadmap, and architecture boundaries. |

See `docs/directory_map.md` for detailed ownership.

## Entry Points

- `pi_lite_start.sh` starts substrate, MCP bridge, and telemetry dashboard.
- `rust_core/src/main/mod.rs` is the Rust `pi_server` binary entry.
- `rust_core/src/main/rpc.rs` handles length-prefixed Unix socket RPC.
- `rust_core/src/lib.rs` is the Rust library and PyO3 module entry.
- `mcp_server/server.py` exposes canonical MCP tools and response envelopes.
- `mcp_server/rpc_client.py` calls the Rust substrate.
- `mcp_server/topology_scanner.py` performs bounded edge-layer topology extraction.
- `vscode_extension/src/extension.ts` activates the IDE extension.
- `vscode_extension/src/client/mcpClient.ts` owns IDE transport fallback behavior.
- `dashboard/server.py` serves the standalone telemetry dashboard.
- `dashboard/summary.py` builds the dashboard summary payload.

## Canonical MCP Tools

Do not rename these before stable:

- `inspect_file`
- `analyze_impact`
- `trace_dependencies`
- `status`
- `check_architecture`
- `scan_topology`
- `trace_service_flow`

Canonical MCP tools should return:

```json
{
  "summary": "",
  "insight": {},
  "data": {},
  "actions": [],
  "meta": {}
}
```

## Runtime Compatibility Methods

These methods are compatibility/runtime paths and must remain advisory or lifecycle-only:

- `initialize`
- `perceive`
- `evaluate`
- `simulate`
- `set_branch`
- `record_outcome`
- `shutdown`

## Agent Rules

- Keep traversal deterministic and bounded.
- Prefer stable ordering for returned lists.
- Use `unknown` or `compatibility_only` when a signal is shallow.
- Missing telemetry is better than fake telemetry.
- Outcome fields must appear only when backed by real outcome data.
- Dashboard code is read-only display logic.
- VS Code extension code must never block saves.
- Do not introduce policy enforcement, autonomous editing, ROI scoring, or gated actions.

## Sharp Edges

- `rust_core/src/main/mod.rs` is intentional; there is no `rust_core/src/main.rs`.
- `set_branch` observes branch context only; it does not persist graph semantics.
- `perceive` and `evaluate` are live compatibility signals, not deep structural analysis.
- `simulate` accepts `symbol` or `file_path`.
- `mcp_server/topology_scanner.py` is shared by MCP and dashboard; it is not Rust graph truth.

## Verification

From repository root:

```bash
bash scripts/smoke_release.sh
python scripts/check_architecture_invariants.py
cargo check --manifest-path rust_core/Cargo.toml --workspace
cargo test --manifest-path rust_core/Cargo.toml --workspace
python -m pytest tests/test_topology_scanner.py
```

Extension:

```bash
cd vscode_extension
npm ci
npm run compile
```

If intent is unclear, do not guess. Keep behavior advisory, read-only, deterministic, and explicit about uncertainty.
