# Changelog

All notable changes to Pi Lite will be documented in this file.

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
