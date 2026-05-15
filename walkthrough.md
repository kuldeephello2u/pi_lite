# Walkthrough - v0.1.2 Observability Wrapper Hardening (Verified)

## Overview
Successfully validated the v0.1.2 release against the canonical GitHub `main` branch. All required observability features, recovery paths, and telemetry markers are operational.

## Changes Verified

### 🧠 Rust Substrate & Cache Stats
- **Deterministic Scanning**: Confirmed that `scan_topology` and `trace_service_flow` are fully owned by the Rust core.
- **Cache Transparency**: `latest_status.json` now includes a `topology_cache` block.
    - **Performance**: Verified ~50ms cached scan latency vs ~750ms cold scan.
    - **Fields**: Confirmed presence of `roots`, `hits`, `misses`, `last_root`, and `last_cached`.

### 🌉 Bridge-Only Recovery
- **Persistence**: Verified that `scripts/reboot_bridge.sh` restarts the Python layer without stopping the Rust substrate (confirmed substrate PID preservation).
- **Dashboard Integration**: 
    - Visible **"REBOOT BRIDGE"** button in the UI.
    - Functional `POST /api/reboot` endpoint.
- **MCP Tooling**: Verified `reboot_bridge` tool exists for agent-initiated recovery.

### 📊 Telemetry & Outcomes
- **Outcome Helpers**: Verified all Antigravity-facing outcome tools:
    - `task_started`, `edit_completed`, `tests_run`, `commit_created`, `task_abandoned`.
- **UI Display**: Cache Performance section in the dashboard correctly displays topology hit/miss metrics and last root context.

## Validation Status

| Requirement | Status | Verification |
| :--- | :--- | :--- |
| Pull Latest Main | ✅ | `git reset --hard origin/main` to `28db76c` |
| Rust Workspace | ✅ | `cargo check` / `cargo test` passed |
| Architecture Invariants | ✅ | `check_architecture_invariants.py` passed |
| Smoke Release | ✅ | `smoke_release.sh` passed |
| Cache Stats JSON | ✅ | Verified in `latest_status.json` |
| Bridge Reboot | ✅ | Verified (PID preserved, ports refreshed) |
| Dashboard Button | ✅ | Verified in `index.html` |
| Outcome Tools | ✅ | Verified in `mcp_server/server.py` |

## Fixes Applied
- **pi_lite_start.sh**: Fixed `PI_LITE_HOME` resolution to use the script's directory, enabling reliable startup from project roots.
