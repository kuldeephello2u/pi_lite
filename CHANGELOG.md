# Changelog

All notable changes to Pi Lite will be documented in this file.

## [0.1.2] - 2026-05-15

### Added

- Rust-exported topology cache statistics in runtime status and `latest_status.json`:
  - roots
  - hits
  - misses
  - invalidations
  - last root
  - last cached state
- Bridge-only recovery script: `scripts/reboot_bridge.sh`.
- MCP `reboot_bridge` tool for agent-driven bridge recovery without stopping the Rust substrate.
- Dashboard `POST /api/reboot` endpoint.
- Dashboard `REBOOT BRIDGE` button.
- Dashboard topology-cache visibility for hits, misses, hit rate, invalidations, last root, and last cached state.
- Antigravity-friendly outcome helper MCP tools:
  - `task_started`
  - `edit_completed`
  - `tests_run`
  - `commit_created`
  - `task_abandoned`

### Changed

- `pi_lite_start.sh` now resolves `PI_LITE_HOME` from the script location instead of the caller's current working directory.
- Startup logs now explicitly print Pi Lite home and target root.
- Dashboard recent activity now marks cached topology calls.
- `get_operational_stats` now includes topology cache telemetry.
- Status export now includes the `topology_cache` object alongside graph and topology metrics.

### Fixed

- Prevented startup from confusing execution directory with the Pi Lite repository directory.
- Allowed Python bridge/dashboard recovery without losing Rust substrate graph state or topology cache residency.
- Reduced dashboard cache-stat inference by reading Rust-owned cache state directly.
- Improved process cleanup for MCP bridge launch patterns and port 8000.

### Notes

Pi Lite remains advisory-only. The Rust substrate remains the production analysis owner. The Python MCP bridge and dashboard are operational wrappers and may be rebooted without discarding the Rust graph state.

## [0.1.1] - 2026-05-15

### Added

- Rust-native production topology engine for `scan_topology` and `trace_service_flow`.
- In-process Rust topology cache keyed by repository root.
- Cache invalidation using candidate file count, total bytes, and latest modified time.
- `cached` telemetry signal for topology RPC responses and tool logs.
- Direct Rust topology benchmark script: `scripts/benchmark_topology_rpc.py`.
- Antigravity workflow guide for target-repository usage: `docs/antigravity_workflow.md`.
- Rust topology ownership note: `docs/rust_topology_ownership.md`.
- Patch release notes: `docs/release_notes_v0.1.1.md`.

### Changed

- `scan_topology`, `trace_service_flow`, and topology portions of `check_architecture` now use Rust RPC topology output.
- Topology MCP tools now respect the provided `workspace` root and include `topology_root` in response metadata.
- Dashboard topology now reads Rust-exported `latest_status.json` topology instead of scanning in Python.
- Repeated topology and service-flow queries now use warm-cache paths when candidate files are unchanged.
- MCP RPC client now reports clearer substrate-offline recovery guidance.

### Fixed

- Prevented topology tools from accidentally scanning the Pi Lite repository when Antigravity is working on another target workspace.
- Removed split-brain behavior between Python topology scanning and Rust graph analysis.
- Preserved task/tool telemetry accuracy for cached topology calls.

### Removed

- Deleted Python production topology scanner: `mcp_server/topology_scanner.py`.
- Deleted obsolete Python topology scanner tests: `tests/test_topology_scanner.py`.
- Removed production/test references to Python topology fallback paths.

### Notes

Pi Lite remains advisory-only. Rust owns production analysis. Python remains a thin MCP/dashboard wrapper and must not reintroduce production topology fallback logic.

## [0.1.0] - 2026-05-15

### Added

- Deterministic advisory X-ray architecture boundary.
- Canonical MCP tool surface:
  - `inspect_file`
  - `analyze_impact`
  - `trace_dependencies`
  - `status`
  - `check_architecture`
  - `scan_topology`
  - `trace_service_flow`
- Standard MCP advisory response envelope with `summary`, `insight`, `data`, `actions`, and `meta`.
- Runtime method compatibility matrix.
- Advisory architecture invariant checker.
- GitHub Actions CI for Rust, Python, VS Code extension, and architecture invariants.
- Release smoke-test script.
- Release checklist, packaging guide, known limitations, and verification report.
- Antigravity-focused agent context files: `AGENTS.md` and `ANTIGRAVITY.md`.
- Deterministic impact analysis tests.
- Service topology scanner tests.
- VS Code X-ray dashboard with topology and architecture-signal visibility.
- Standalone read-only telemetry dashboard with topology data.
- `.env.example` for local runtime configuration.

### Changed

- Reframed Pi Lite as a deterministic codebase X-ray substrate, not an enforcement engine.
- Removed save-blocking and gated-action behavior from the VS Code extension.
- Replaced legacy cognitive/control terminology with advisory X-ray signal terminology.
- Standardized MCP server responses around advisory envelopes.
- Improved `check_architecture` to combine runtime graph metrics and topology signals.
- Improved impact analysis with deterministic transitive traversal, depth budget, stable ordering, file attribution, and advisory risk scoring.
- Improved topology extraction with deterministic file scanning, service attribution, route/RPC/topic/deployment extraction, and service-flow filtering.
- Improved Rust RPC concurrency by using read locks for read-only query paths.
- Aligned DirectSocket `simulate` parameters with the VS Code extension contract.
- Updated DirectSocket compatibility responses to be explicit when they are shallow compatibility signals.
- Updated `set_branch` to report branch observation without claiming persisted graph semantics.

### Fixed

- DirectSocket RPC response unwrapping.
- DirectSocket discovery precedence in the VS Code client.
- Dashboard startup `PYTHONPATH` for importing MCP modules.
- Release smoke-test cargo paths for the repository structure.
- Topology scanner test fixture compatibility with temporary directories.
- Duplicate non-SemVer release notes file.

### Removed

- Legacy save interception path.
- Gated execution command paths.
- Stub peer-review command.
- Misleading default outcome telemetry fields.
- Unused extension compatibility stubs:
  - `getSignalHistory`
  - `simulateAction`
  - `simulateStructuralChange`

### Notes

Pi Lite remains advisory-only. Risk and impact values are structural signals, not authorization decisions.
