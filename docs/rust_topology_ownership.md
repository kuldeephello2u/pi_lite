# Rust Topology Ownership (Historical / Superseded)

> [!IMPORTANT]
> **SUPERSEDED ARCHITECTURAL RECORD**:
> This document is retained for historical provenance. Following the Clean Benchmark (CBM) migration which decommissioned `rust_core/`, microservice topology discovery is now owned by the modular edge Python engine.
>
> See the active Architecture Decision Record: [topology_engine_ownership.md](file:///home/kuldeep/Desktop/code/pi_lite/docs/architecture/topology_engine_ownership.md).

---

## Historical Context (Pre-CBM)

- `rust_core/src/topology/mod.rs` owns service topology scanning.
- `rust_core/src/main/rpc.rs` exposes `scan_topology` and `trace_service_flow`.
- `mcp_server/server.py` calls Rust RPC for topology tools.
- `dashboard/summary.py` reads topology from Rust-exported status reports.

## Forbidden Runtime Pattern

Do not reintroduce Python production topology scanning or fallback behavior.

Python may format MCP envelopes, serve dashboards, and supervise processes, but it must not own production analysis logic.

## Validation

Run:

```bash
bash scripts/smoke_release.sh
cargo test --manifest-path rust_core/Cargo.toml --workspace
python scripts/check_architecture_invariants.py
```
