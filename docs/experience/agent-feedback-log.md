# Pi Lite Agent Feedback Log

This log records real-world friction encountered while using Pi Lite as a passive signal provider for option-chain-app.

Pi Lite must remain:
- passive
- deterministic
- observability-focused
- non-enforcing

---

## 2026-05-17 02:45 IST — Telemetry UX and Dashboard Freshness

**Context:**  
Stabilization of Pi Lite observability pipeline and baseline verification for `option-chain-app`.

**Pi Lite signal used:**  
`get_operational_stats`, `scan_topology`, and the Telemetry Dashboard.

**What worked:**  
- Graph node/edge counts (8,712/13,308) are highly deterministic and reliable.
- Topology scan correctly identifies 119 routes and 65 route links with high accuracy.
- Dashboard provides a clean high-level overview of graph health.

**Friction observed:**  
- **Staleness**: The dashboard only updates when a tool is called; passive monitoring results in "stale" timestamps.
- **Noise**: Internal MCP lifecycle calls (initialize, list_tools) are logged as "unknown tool" usage, cluttering effectiveness reports.
- **Priming**: Topology metrics (routes/links) are not automatically persisted to a report that the dashboard can read on startup, requiring manual priming.
- **Discoverability**: Determining the exact path of the active socket and log files requires searching multiple potential `.pi_lite` locations.

**Impact:**  
Medium

**Category:**  
Telemetry UX / Dashboard / Discoverability

**Proposed improvement:**  
Implement the "Telemetry UX Backlog" items: Lightweight heartbeat, lifecycle classification, persistent topology reporting, and a diagnostic path display.

**Guardrail:**  
Confirm this does not add enforcement/governance behavior. (Confirmed: improvements are signal-only).

**Status:**  
Accepted (Moved to backlog)

---

## 2026-05-17 03:17 IST — Payload Bloat for Verification Tasks

**Context:**  
Phase 2A — P0 Safety Cleanup in `option-chain-app`.

**Pi Lite signal used:**  
CLI `rpc_probe.py` (Fallback from MCP `scan_topology`).

**What worked:**  
- The underlying substrate correctly tracks 119 routes.

**Friction observed:**  
- **Payload Bloat**: Using the `scan_topology` MCP tool to verify a single number (route count) requires parsing a massive JSON object. This is inefficient for "smoke check" tasks.
- **Agent Behavior**: The agent defaulted to a CLI script instead of the MCP tool because the script was easier to pipe and summarize in a one-liner.

**Impact:**  
Low (Speed/Efficiency)

**Category:**  
Telemetry UX / Performance

**Proposed improvement:**  
Add a `get_topology_summary` tool (MCP) and RPC method that returns only the counts (nodes, edges, routes, links) without the full detail.

**Guardrail:**  
Confirm this does not add enforcement/governance behavior. (Confirmed: strictly metadata-only).

**Status:**  
Observed

---

## 2026-05-17 — option-chain-app — dashboard trust filters

- Category: dashboard
- Severity: medium
- Status: done
- Source: antigravity
- Summary: Current dashboard did not distinguish current session from historical usage.
- Suggestion: Add current-session and all-time telemetry filters.

---

## 2026-05-17 — option-chain-app — lightweight topology summary

- Category: telemetry
- Severity: low
- Status: done
- Source: antigravity
- Summary: Added `get_topology_summary` tool and `GET /api/topology-summary` route.
- Suggestion: Replaces scan_topology calls for smoke-check counts (scanned files, routes, freshness).

---

## 2026-05-18 — option-chain-app — stale script detection & HTTP smoke runner guidance

- Category: static-analysis / telemetry
- Severity: medium
- Status: accepted
- Source: antigravity
- Summary: Real-world dev scripts (like `seed_history.py`) can reference missing database fields or outdated models without being flagged during static dependency checks. Furthermore, in-memory testing of async server routes via `TestClient` often causes event loop collisions when interacting with async database connection pools (`asyncpg`).
- Suggestion: 
  1. Add static checks in Pi Lite to analyze and flag executable script files referencing deleted database schema columns or outdated imported module patterns.
  2. Document and standardize guidance advocating lightweight live HTTP smoke test execution (e.g. `curl` queries on loopback/running server processes) rather than spawning in-process test runners that collide with running async event loops.

---

## 2026-05-31 — pi_lite — agent session process group cleanup and diagnostic discoverability

- Category: lifecycle / process-management / diagnostics
- Severity: high
- Status: in progress
- Source: antigravity
- Summary: Faced three distinct operational frictions during real-world agent integration:
  1. **Process/Session Lifecycle Reliability:** `pi_lite_ensure.sh` starts `pi_lite_start.sh` in the background and exits. In agent environments, the shell executor terminates the entire process group after command completion, killing the Rust substrate, Python bridge, and dashboard.
  2. **Opaque Substrate Disconnect Failures:** When Python MCP tools fail to connect to the `/tmp/pi_lite_xray.sock` socket, the error is a generic connection error. Debugging requires tedious manual checks of lock files, PIDs, and logs.
  3. **Path/Fuzzy Match Friction:** Tool calls like `inspect_file` or `analyze_impact` fail when relative workspace paths are slightly mismatched across host, docker, or multi-root directories.
- Suggestion:
  1. Implement a detached daemon/session launch mechanism in `pi_lite_ensure.sh` using `setsid` (with robust fallbacks) to survive agent process-group cleanups.
  2. Add self-triage diagnostics inside the MCP server to inspect the socket and log files upon connection failure and return helpful error messages.
  3. Support relative/fuzzy path matching and container-host translation safeguards.
