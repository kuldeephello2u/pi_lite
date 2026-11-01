# Pi Lite: Codebase X-Ray Engine

**Pi Lite** is a deterministic codebase X-ray substrate for IDE agents such as **Antigravity IDE**. It helps agents understand a repository before planning or editing.

Pi Lite does **not** decide what the agent should do. It exposes fast, structured truth about symbols, dependencies, impact radius, service topology, schema surfaces, client/server route links, cache state, and runtime health.

## Quickstart

Validate the repository before running Pi Lite:

```bash
bash scripts/smoke_release.sh
```

Start Pi Lite against a target repository:

```bash
cargo build --manifest-path rust_core/Cargo.toml --workspace
bash pi_lite_start.sh --root /path/to/target-repo
```

To start and immediately prime topology for the dashboard:

```bash
bash pi_lite_start.sh --root /path/to/target-repo --prime-topology
```

Then open:

```text
Dashboard:  http://localhost:8765
MCP SSE:    http://localhost:8000/sse
Socket:     ~/.pi_lite/active_rpc.sock
```

The startup script is script-location aware, so it can be run from outside the Pi Lite repository:

```bash
/path/to/pi_lite/pi_lite_start.sh --root /path/to/target-repo
```

### Reliable IDE Startup (Ensure Launcher)

For an IDE or agent calling Pi Lite prior to commencing work, use the generic, project-neutral ensure launcher. It validates readiness, starts services detached in the background if they are missing/unhealthy, and reuses them if they are already healthy for the same root:

```bash
bash scripts/pi_lite_ensure.sh --root /path/to/target-repo [--timeout 60] [--no-prime]
```

On success, it prints:
```text
=========================================
PI_LITE_READY=1
DASHBOARD=http://localhost:8765
ROOT=/path/to/target-repo
=========================================
```

This guarantees zero process leakage and highly reliable startup semantics.

Useful runtime diagnostics:

```bash
python scripts/rpc_probe.py --method status
python scripts/rpc_probe.py --method scan_topology --params '{"root":"/path/to/target-repo"}' --timeout 60
curl -s http://127.0.0.1:8765/api/topology-readiness | jq
curl -s http://127.0.0.1:8765/api/file-facts?service=backend | jq '.count'
```

## Agent Context

Antigravity and other AI agents should read these files before changing code:

- `AGENTS.md`
- `CLAUDE.md`
- `ANTIGRAVITY.md`
- `docs/directory_map.md`
- `docs/antigravity_workflow.md`
- `docs/runtime_method_matrix.md`
- `docs/rust_topology_ownership.md`

For release preparation, see:

- `CHANGELOG.md`
- `docs/release_checklist.md`
- `docs/release_notes_v0.1.4.md`
- `docs/known_limitations.md`
- `docs/mcp_contracts.md`
- `docs/packaging.md`

## Product Role

```text
Antigravity IDE
  -> intent, planning, editing, user interaction, verification

Pi Lite
  -> indexing, dependency tracing, impact analysis, topology mapping, structured MCP context
```

The separation is intentional:

- **Antigravity is the reasoning layer**: it understands the user goal and chooses actions.
- **Pi Lite is the X-ray layer**: it reveals what the codebase structure implies.

## What Pi Lite Provides

### File Structure Inspection
Summarizes file structure truth: symbols, ownership, outgoing calls, and indexed relationships.

### Impact Analysis
Predicts blast radius and affected areas for symbol or file changes.

### Dependency Tracing
Traces symbol and service dependencies through the indexed graph.

### Rust-Owned Service Topology
Extracts service boundaries, HTTP routes, WebSocket routes, client API calls, route links, RPCs, topics, and deployment topology from the Rust substrate.

### Schema And Protocol Visibility
Extracts Pydantic model schemas, FastAPI route-schema hints, and WebSocket message protocol signals as deterministic structural evidence.

### Per-File Topology Facts
Groups routes, schemas, WebSocket messages, client calls, RPCs, topics, and deployment signals by file through `file_facts`.

### Incremental Topology Cache
Uses per-file topology facts to rescan changed files, remove deleted-file facts, and rebuild global topology deterministically during active development.

### Service Flow Analysis
Traces dependencies and flows for a given service using Rust-owned cached topology.

### Runtime Status And Architecture Visibility
Exposes operational metrics, graph state, topology cache stats, node counts, topology readiness, and structural summaries.

### Bridge-Only Recovery
`reboot_bridge` and `scripts/reboot_bridge.sh` restart the Python MCP bridge and dashboard without restarting the Rust substrate.

## Dashboard APIs

```text
GET /api/summary
GET /api/summary?include_file_facts=true
GET /api/file-facts
GET /api/file-facts?service=backend
GET /api/file-facts?path=admin_service.dart
GET /api/topology-readiness
GET /api/agent-feedback
POST /api/reboot
```

By default, `/api/summary` excludes the full `file_facts` array and preserves `file_facts_count` for payload-safe dashboard refreshes.

## What Pi Lite Is Not

Pi Lite is not a decision arbiter or enforcement engine.

The following concerns remain outside the core product path:

- ROI scoring
- regret learning
- policy arbitration
- tool gating
- exploration strategy
- economic/market logic
- user-facing edit authority
- workflow enforcement

## Architecture

```text
Target codebase
  -> Codebase Memory MCP (CBM) indexer (C-compiled binary)
  -> openCypher graph database
  -> CLI Execution / Subprocess Wrapper
  -> Python MCP bridge (Prediction & Governance Engine)
  -> Structured advisory envelopes
  -> Antigravity IDE
```

### `codebase-memory-mcp` (External Binary)
High-performance C-compiled graph engine based on Tree-Sitter. Auto-downloaded on startup. Owns parsing, indexing, and executing openCypher queries over the codebase graph.

### `mcp_server/`
Python orchestration layer. Executes queries against the CBM binary, evaluates predictive governance (FPS regressions, blast radius checks), and exposes the final structured MCP tools to the AI agent.

### `vscode_extension/`
Advisory IDE integration surface for diagnostics, dashboards, and live X-ray signals. Antigravity remains the intended reasoning/editing agent.

### `dashboard/`
Read-only telemetry dashboard for runtime health, MCP usage, cache visibility, topology visibility, topology readiness, bridge reboot, and export bundles.

### `pi_shared/`
Shared Rust contracts and data structures.

## Canonical MCP Tool Surface

The production MCP surface is intentionally stable:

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

Every tool should answer one clear question and return a compact advisory response shaped for agent reasoning:

```json
{
  "summary": "Short human-readable answer.",
  "insight": {
    "risk": "low",
    "confidence": 0.92,
    "scope": "service"
  },
  "data": {},
  "actions": ["Optional next check."],
  "meta": {
    "latency_ms": 42,
    "cached": true
  }
}
```

## Deterministic X-Ray Constraints

- Every traversal has an explicit query budget.
- No full-repository semantic expansion unless explicitly requested.
- Heuristic ranking belongs outside deterministic graph truth.
- Core MCP tools are read-only, except telemetry/recovery helper tools.
- Pi Lite must never enforce user workflow decisions.
- Structural truth is deterministic for the same graph version and input.
- Python must not reintroduce production topology fallback logic.

## Performance Priorities

Pi Lite should optimize for:

- pre-indexing in Rust
- Rust-side cache as the primary cache
- per-file topology facts for incremental recomputation
- compact summaries instead of raw graph dumps
- stable schemas
- predictable latency
- bounded traversal
- replay-safe graph semantics

## Development Principle

> Reveal enough codebase truth for the agent to act confidently.

That is the purpose of Pi Lite.