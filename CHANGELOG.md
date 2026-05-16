# Changelog

All notable changes to Pi Lite will be documented in this file.

## [0.1.4] - 2026-05-16

### Added

- FastAPI/Pydantic schema extraction in the Rust topology engine:
  - `api_schemas`
  - `route_schemas`
  - request/response model hints
- WebSocket message-protocol extraction for receive/send patterns and message-type literals.
- Per-file topology facts through `file_facts`, grouping routes, schemas, WebSocket messages, client calls, RPCs, topics, and deployments by owning file.
- Incremental file-fact topology cache that rescans changed/new files, removes deleted file facts, and rebuilds global topology from cached facts.
- Cross-file client URL constant resolution for common shared config patterns such as `ApiConfig.endpoint`.
- Multi-line client-call extraction for Dart/Dio, Flutter HTTP calls, and TypeScript/JavaScript `fetch(...)` blocks.
- Dashboard summary payload control:
  - `/api/summary` excludes full `file_facts` by default.
  - `/api/summary?include_file_facts=true` includes full file facts.
  - `/api/file-facts` exposes full per-file facts with service/path filters.
- Dashboard topology readiness metadata:
  - `topology_ready`
  - `topology_state`
  - `topology_readiness`
  - `/api/topology-readiness`
- Runtime lifecycle hardening:
  - stale `substrate.lock` recovery
  - startup RPC readiness probing
  - canonical `scripts/rpc_probe.py`
  - optional `--prime-topology` startup flag
  - optional `--stop-existing` startup flag
  - MCP bridge RPC connection retry loop

### Changed

- Client/server topology role separation now prevents Dart, TypeScript, JavaScript, JSX, and TSX files from emitting server `http_routes`.
- Client files continue to emit `client_calls` and `route_links` while server routes remain owned by server-capable extensions.
- Topology cache invalidation now considers shared project client constants so dependent client facts are refreshed after config edits.
- `/api/summary` now preserves `file_facts_count` while avoiding the heavy full `file_facts` payload by default.
- Startup now waits for the Rust Unix-socket RPC endpoint before declaring the bridge/dashboard operational.
- JSON-RPC diagnostic and bridge calls now include explicit JSON-RPC request shape and IDs.

### Fixed

- Removed frontend ghost routes caused by client calls being interpreted as server routes.
- Prevented stale file facts and stale routes after file deletion or single-file edits.
- Resolved cross-file frontend config visibility gaps for deterministic route-linking.
- Resolved multi-line API call misses in common Dart/Dio and TypeScript/fetch call styles.
- Avoided dashboard ambiguity where `files_scanned: 0` could be misread as a scanner failure instead of a not-yet-scanned lifecycle state.
- Reduced startup race friction and stale lock recovery issues during repeated agent validation cycles.

### Notes

Pi Lite remains advisory-only. Rust owns production topology, schema, route, cache, and graph truth. Python remains a bridge/dashboard wrapper and must not reintroduce production topology fallback logic.

## [0.1.3] - 2026-05-16

### Added

- FastAPI `APIRouter(prefix=...)` route-prefix resolution in the Rust topology engine.
- FastAPI and Starlette WebSocket route extraction with `WEBSOCKET` method classification.
- Conservative Rust-native Dart/Flutter structural indexing for `.dart` files.
- Dart symbol extraction for classes, mixins, enums, extensions, functions, and method-like declarations.
- Dart import IR extraction for package/file dependency visibility.
- Deterministic client API call detection for Dart/Flutter, JavaScript, TypeScript, React, and related frontend files.
- Cross-layer route links from literal client API paths to backend HTTP/WebSocket routes.
- `client_calls` and `route_links` topology fields.
- Route-link confidence scoring for exact and dynamic-segment matches.
- `/api/summary.route_link_summary` for dashboard/report consumption.
- Dashboard Route Links and Route Link Examples panels.
- Cross-Layer Route Links section in `scripts/effectiveness_report.py` output.
- Antigravity outcome protocol documentation in `docs/antigravity_outcome_protocol.md`.

### Changed

- Rust topology scanning now includes `.dart` files in the production candidate set.
- Graph indexing now includes `.dart` files through the production indexing whitelist.
- Effectiveness reports now include route-link counts, WebSocket-link counts, and example client/server route matches.
- Dashboard summary now normalizes missing topology fields so older status snapshots remain readable.
- Dashboard UI now makes frontend-to-backend structural links visible without inspecting raw JSON.

### Fixed

- Prevented URL literals such as `ws://...` and `https://...` from being truncated by naive `//` comment stripping in topology client-call detection.
- Hardened WebSocket decorator recognition for FastAPI route extraction.
- Stabilized deterministic topology tests that compare route extraction order.
- Preserved topology cache behavior while adding client-call and route-link extraction.

### Notes

Pi Lite remains advisory-only. Route links are deterministic structural matches between literal client API paths and server route paths. They are useful evidence for agent planning, but they are not proof of runtime behavior or business correctness.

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