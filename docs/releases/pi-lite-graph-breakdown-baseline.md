# Pi Lite: Graph Breakdown Baseline (May 2026)

This document establishes the verified baseline for the Pi Lite structural telemetry and Graph Breakdown engine.

## Baseline State
- **Branch**: `main`
- **Canonical SHA**: `f3771cdf36b33cfbdd1f28acb6f6fddb20c8e821`
- **Node Count**: ~8,712
- **Edge Count**: ~13,308
- **Server Routes**: 119
- **Route Links**: 65
- **WS /ws/chain Confidence**: 100%

## Topology Hardening
The following directories are explicitly excluded from indexing to prevent graph bloat:
- `/.venv_audit/`
- `/coverage/`
- `/.ruff_cache/`
- `/.mypy_cache/`
- `/.dart_tool/`
- `/.pytest_cache/`
- `/__pycache__/`
- `/build/`, `/dist/`, `/target/`, `/node_modules/`

## Structural Heuristics
The `GraphBreakdown` metrics are currently derived using path-based heuristics in `topology.rs` because graph nodes store `SymbolId` (strings) rather than explicit `NodeKind` enums:
- **File Nodes**: Identified by path separators (`/`, `\`) or standard source extensions (`.py`, `.rs`, etc.).
- **Symbol Nodes**: Identified by symbol separators (`:`, `.`).
- **Module/Other Nodes**: Default classification for all other nodes.

## Operational Rules
- **Role**: Pi Lite is strictly a **passive signal provider** and observability layer.
- **Enforcement**: No enforcement, cognitive runtime, or governance behaviors are permitted in this baseline.
- **Stability**: Counts must remain stable across identical scans if no source code changes occur.

## Verification
- **Rust**: `cargo test topology` (23 tests passed).
- **Invariants**: `rbac.py` and `config/settings.py` must emit 0 routes.
