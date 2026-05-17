# Pi Lite Agent Guide

Pi Lite is a deterministic advisory codebase X-ray substrate for Antigravity and other IDE agents.

Pi Lite reveals structure, dependencies, impact, service topology, cache state, and runtime health. It does not plan edits, apply patches, approve work, block saves, or enforce policy.

```text
Pi Lite     -> deterministic structural signals
Antigravity -> planning, editing, execution, user interaction, verification
```

## Directory Map

| Path | Purpose |
|---|---|
| `rust_core/` | Rust graph, indexing, traversal, impact, topology, cache, snapshot, and DirectSocket runtime. |
| `pi_shared/` | Shared Rust contracts and serializable symbol/data structures. |
| `mcp_server/` | Thin Python MCP tool registration, advisory envelopes, and Rust RPC client. |
| `vscode_extension/` | Advisory IDE integration: diagnostics, lenses, dashboards, and transport clients. |
| `dashboard/` | Standalone read-only telemetry dashboard and export bundle support. |
| `certifications/` | Optional operational certification scenarios; not part of the hot runtime path. |
| `scripts/` | Smoke tests, invariant checks, startup/recovery helpers, and benchmarks. |
| `docs/` | Contracts, release docs, architecture boundaries, and agent-facing workflow guidance. |
| `pi_lite_start.sh` | Local multi-process startup for substrate, MCP bridge, and dashboard. |

See `docs/directory_map.md` for detailed ownership.

## Entry Points

- `scripts/pi_lite_ensure.sh` is the dynamic, project-neutral ensure launcher to verify, boot, or reuse a background Pi Lite instance.
- `pi_lite_start.sh` starts substrate, MCP bridge, and telemetry dashboard.
- `scripts/reboot_bridge.sh` restarts only the Python MCP bridge and dashboard.
- `rust_core/src/main/mod.rs` is the Rust `pi_server` binary entry.
- `rust_core/src/main/rpc.rs` handles length-prefixed Unix socket RPC.
- `rust_core/src/lib.rs` is the Rust library and PyO3 module entry.
- `rust_core/src/topology/mod.rs` owns production topology scanning and cache stats.
- `mcp_server/server.py` exposes canonical MCP tools and response envelopes.
- `mcp_server/rpc_client.py` calls the Rust substrate.
- `vscode_extension/src/extension.ts` activates the IDE extension.
- `vscode_extension/src/client/mcpClient.ts` owns IDE transport fallback behavior.
- `vscode_extension/src/client/socketClient.ts` owns DirectSocket transport.
- `dashboard/server.py` serves the standalone telemetry dashboard.
- `dashboard/summary.py` builds the dashboard summary payload from logs and Rust-exported reports.

## Data Flow

```text
Target repository
  -> Rust substrate indexes and scans structure
  -> Rust DirectSocket RPC exposes deterministic results
  -> Python MCP bridge forwards tool requests and formats advisory envelopes
  -> dashboard reads telemetry logs and Rust status reports
  -> Antigravity uses signals to plan, edit, test, and commit
```

## Canonical MCP Tools

Do not rename these without updating every reference and release note:

- `inspect_file`
- `analyze_impact`
- `trace_dependencies`
- `status`
- `check_architecture`
- `scan_topology`
- `trace_service_flow`
- `record_outcome`
- `task_started`
- `edit_completed`
- `tests_run`
- `commit_created`
- `task_abandoned`
- `reboot_bridge`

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

## Outcome Correlation Protocol

Use `docs/antigravity_outcome_protocol.md` as the source of truth for task outcome telemetry.

For every real Antigravity task:

```text
task_started
  -> one or more Pi Lite analysis tools
  -> edit_completed, tests_run, commit_created, or task_abandoned
```

`task_started` starts correlation but does not close the loop. A loop-closing outcome is required to avoid `usage only; outcome signal missing`.

Outcome signals show correlation with usefulness, not absolute proof. Do not fabricate outcomes; missing telemetry is better than fake telemetry.

## Runtime Compatibility Methods

These methods are compatibility/runtime paths and must remain advisory or lifecycle-only:

- `initialize`
- `perceive`
- `evaluate`
- `simulate`
- `set_branch`
- `record_outcome`
- `shutdown`

## Conventions

- Rust owns production analysis.
- Python owns MCP registration, response envelopes, bridge recovery, and dashboard serving.
- Dashboard code is read-only display logic.
- VS Code extension code must never block saves or apply edits.
- Every traversal must be deterministic and bounded.
- Prefer stable ordering for returned lists.
- Use `unknown` or `compatibility_only` when a signal is shallow.
- Missing telemetry is better than fake telemetry.
- Outcome fields must appear only when backed by real outcome data.

## Sharp Edges

- `rust_core/src/main/mod.rs` is intentional; there is no `rust_core/src/main.rs`.
- `set_branch` observes branch context only; it does not persist graph semantics.
- `perceive` and `evaluate` are live compatibility signals, not deep structural analysis.
- `simulate` accepts `symbol` or `file_path`.
- Production topology lives in Rust at `rust_core/src/topology/mod.rs`; do not reintroduce Python topology fallback logic.
- `reboot_bridge` restarts Python wrapper processes only; it must not kill or restart the Rust substrate.
- `pi_lite_start.sh` may be executed from outside the repository; preserve script-relative path resolution.

## Do-Not-Touch Zones Without Explicit Task Scope

- Public MCP tool names.
- Serialized Rust structs returned through RPC.
- `scripts/check_architecture_invariants.py` forbidden-term policy.
- Advisory-only boundary: no save blocking, enforcement gates, autonomous editing, or policy arbitration.
- Rust topology ownership: no production `mcp_server/topology_scanner.py` fallback.

## Verification

From repository root:

```bash
bash scripts/smoke_release.sh
python scripts/check_architecture_invariants.py
cargo check --manifest-path rust_core/Cargo.toml --workspace
cargo test --manifest-path rust_core/Cargo.toml --workspace
python -m py_compile mcp_server/server.py dashboard/summary.py dashboard/server.py scripts/benchmark_topology_rpc.py
```

Extension:

```bash
cd vscode_extension
npm ci
npm run compile
```

If intent is unclear, do not guess. Add a note here or in `docs/technical_debt_changelog.md` instead of inventing behavior.
