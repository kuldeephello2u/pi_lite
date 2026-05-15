# Pi Lite v0.1.1 Patch Release Notes

## Theme

Rust-owned topology, workspace-safe MCP analysis, and faster repeated topology queries.

This patch release keeps Pi Lite strictly advisory and deterministic. It does not add autonomous editing, policy enforcement, save blocking, or agent authority.

## Highlights

### Rust-native topology engine

Production topology analysis now lives in Rust:

- `scan_topology`
- `trace_service_flow`
- topology export in `latest_status.json`

The legacy Python topology scanner has been removed from the production tree. Python remains a thin MCP/dashboard wrapper and no longer owns production topology analysis.

### Workspace-aware topology tools

Topology MCP tools now respect the provided target workspace root.

This prevents Antigravity from accidentally scanning the Pi Lite repository when the intended target is another project such as `option-chain-app`.

MCP response metadata includes the analyzed topology root so agents can verify which repository was scanned.

### Rust topology cache

Repeated topology queries now use an in-process Rust cache keyed by repository root.

The cache is invalidated when candidate source/config files change by checking the topology signature:

- candidate file count
- total bytes
- latest modified time

Warm-cache queries are significantly faster than repeated full scans.

### Telemetry improvements

Topology RPC responses and tool telemetry now include a `cached` signal where applicable.

This allows the dashboard and benchmark scripts to distinguish cold topology scans from warm cached responses.

### Offline guidance

The MCP RPC client now returns clearer recovery instructions when the Rust substrate is offline or unreachable.

Expected guidance:

```text
Pi Lite substrate is offline or unreachable.
Start it with: bash pi_lite_start.sh --root <target-repo>
```

### Antigravity workflow documentation

A project workflow guide was added for Antigravity usage:

- separate target repository from Pi Lite tool repository
- use Pi Lite before editing
- record task outcomes
- avoid editing the Pi Lite repo unless the task explicitly targets Pi Lite

See:

```text
docs/antigravity_workflow.md
```

## Validation Summary

Validated against `option-chain-app`:

- Rust topology scanner targeted the correct workspace root.
- No Python topology fallback paths remained.
- Dashboard read Rust-exported topology.
- `scan_topology` and `trace_service_flow` were logged as Rust RPC calls.
- Cache invalidated after source-file modification.
- Warm topology calls returned much faster than cold scans.

Observed benchmark pattern:

```text
Cold scan:       hundreds of ms to low seconds depending on repo state
Warm scan:       near-instant compared with cold scan
Warm flow trace: near-instant compared with cold scan
```

## Compatibility

Canonical MCP tools remain stable:

- `inspect_file`
- `analyze_impact`
- `trace_dependencies`
- `status`
- `check_architecture`
- `scan_topology`
- `trace_service_flow`
- `record_outcome`

## Known Notes

- First topology scan after startup or source change still performs a full Rust scan.
- Warm repeated calls are expected to be much faster.
- Python must not reintroduce production topology fallback logic.
- Pi Lite remains advisory-only.

## Recommended Validation Commands

```bash
bash scripts/smoke_release.sh
python scripts/check_architecture_invariants.py
cargo check --manifest-path rust_core/Cargo.toml --workspace
cargo test --manifest-path rust_core/Cargo.toml --workspace
python -m py_compile mcp_server/server.py dashboard/summary.py dashboard/server.py scripts/benchmark_topology_rpc.py
```

Runtime benchmark:

```bash
python scripts/benchmark_topology_rpc.py \
  --root /path/to/target-repo \
  --service backend \
  --runs 5
```
