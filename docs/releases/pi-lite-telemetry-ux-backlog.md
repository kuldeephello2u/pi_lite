# Pi Lite: Telemetry UX Backlog (Future Improvements)

This document outlines low-risk, signal-only UX improvements to the Pi Lite telemetry and dashboard pipeline. These items are intended to reduce observability friction without modifying the core graph baseline or introducing enforcement/governance behaviors.

## 1. Lightweight Heartbeat
**Goal**: Dashboard should show live bridge/substrate status even during periods of agent inactivity.
- **Mechanism**: Implement a periodic background task (e.g., every 30-60s) that exports process metrics.
- **Scope**: Update `uptime_seconds`, `last_seen` timestamp, `report_age`, and basic health flags only.
- **Constraint**: Must **not** trigger graph rescans or mutate topology state. It is a process-level pulse only.

## 2. MCP Lifecycle Classification
**Goal**: Clean up the "Recent Activity" and "Effectiveness" reports by removing non-agent tool noise.
- **Mechanism**: Classify internal MCP methods (`initialize`, `list_tools`, `list_resources`, `ping`, etc.) as **MCP Lifecycle** or **Startup Probe**.
- **Scope**: 
    - Ensure these are not reported as "unknown" or "failed" tools.
    - Exclude lifecycle events from agent tool effectiveness and outcome metrics.
- **Constraint**: Must remain observational; do not add logic that alters the behavior of these methods.

## 3. Persistent Topology Reporting
**Goal**: Ensure the dashboard remains structurally informed without requiring manual agent priming.
- **Mechanism**: After a successful `scan_topology` RPC call (triggered manually or during startup), write the result to `.pi_lite/reports/latest_topology.json`.
- **Scope**: Allow the dashboard summary logic to read the latest available route and link counts from disk on startup.
- **Constraint**: No automatic scanning loops; the scan remains an on-demand or startup-only event.

## 4. Path/Log Discoverability (Diagnostic Tool)
**Goal**: Reduce the "hunting" required to locate logs and state directories in complex workspaces.
- **Mechanism**: Add a `doctor` or `diagnostics` view to the dashboard or a CLI tool.
- **Scope**: Explicitly list the active paths for:
    - Workspace Root
    - `PI_LITE_ROOT`
    - `.pi_lite` Data Directory
    - Reports Directory
    - Logs Directory
    - Current Bridge Log
    - Substrate Socket Path
    - Dashboard Port
- **Constraint**: Read-only diagnostic display only.

## 5. Implementation Guardrails
- **Baseline Integrity**: Runtime graph behavior and indexing logic must remain frozen at SHA `f3771cd`.
- **Passive Only**: No enforcement, governance, or cognitive runtime behaviors.
- **Reversibility**: Any future implementation must be modular, small, and easily reversible if structural regressions are detected.
