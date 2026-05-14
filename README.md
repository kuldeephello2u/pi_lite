# Pi Lite: Codebase X-Ray Engine

**Pi Lite** is a high-performance deterministic codebase X-ray substrate for IDE agents. Its job is to make tools like **Antigravity IDE** dramatically better at understanding a codebase before they plan or edit.

Pi Lite does **not** decide what the agent should do. It exposes fast, structured truth about the repository: symbols, dependencies, cross-service paths, impact radius, likely breakage, system hotspots, and topology.

## Quickstart

Validate the repository before running Pi Lite:

```bash
bash scripts/smoke_release.sh
```

Start Pi Lite against a target repository:

```bash
cargo build --manifest-path rust_core/Cargo.toml --workspace
bash pi_lite_start.sh --root /path/to/repo
```

Then open:

```text
Dashboard:  http://localhost:8765
MCP SSE:    http://localhost:8000/sse
Socket:     ~/.pi_lite/active_rpc.sock
```

## Agent Context

Antigravity and other AI agents should read these files before changing code:

- `AGENTS.md`
- `ANTIGRAVITY.md`
- `docs/directory_map.md`
- `docs/runtime_method_matrix.md`
- `docs/v0.1.0_stable_roadmap.md`

For release preparation, see:

- `docs/release_checklist.md`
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

The clean separation is intentional:

- **Antigravity is the reasoning layer**: it understands the user goal and chooses actions.
- **Pi Lite is the X-ray layer**: it reveals what the codebase structure implies.

## What Pi Lite Provides

### File Structure Inspection
Summarizes file structure truth: symbols, ownership, outgoing calls, and indexed relationships.

### Impact Analysis
Predicts blast radius and affected areas for symbol or file changes.

### Dependency Tracing
Traces symbol and service dependencies through the indexed graph.

### Service Topology
Extracts service boundaries, HTTP routes, RPCs, topics, and deployment topology.

### Service Flow Analysis
Traces dependencies and flows for a given service.

### Runtime Status And Architecture Visibility
Exposes operational metrics, graph state, cache visibility, node counts, and structural summaries.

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

Legacy WAL or D2 infrastructure may still exist in the repository. Treat them as observability, durability, and survivability infrastructure rather than the primary product identity.

## Architecture

```text
Codebase
  -> Tree-sitter parsers
  -> Rust graph/index engine
  -> Rust-side query cache
  -> Unix socket RPC
  -> Python MCP server
  -> Structured insights
  -> Antigravity IDE
```

### `rust_core/`
High-performance graph engine and deterministic query substrate. Owns parsing, indexing, snapshots, graph traversal, impact analysis, topology extraction, trace lookup, metrics, and the primary query cache.

### `mcp_server/`
Thin Python orchestration layer. Starts and supervises the Rust process, exposes MCP tools, formats responses, and handles lightweight observability.

### `vscode_extension/`
Advisory IDE integration surface for diagnostics, dashboards, and live X-ray signals. Antigravity remains the intended reasoning/editing agent.

### `dashboard/`
Read-only telemetry dashboard for runtime health, MCP usage, topology visibility, and export bundles.

### `pi_shared/`
Shared Rust contracts and data structures.

## Canonical MCP Tool Surface

The production MCP surface is intentionally small and stable:

- `inspect_file`
- `analyze_impact`
- `trace_dependencies`
- `status`
- `check_architecture`
- `scan_topology`
- `trace_service_flow`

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
- Core MCP tools are read-only.
- Pi Lite must never enforce user workflow decisions.
- Structural truth is deterministic for the same graph version and input.

## Performance Priorities

Pi Lite should optimize for:

- pre-indexing in Rust
- Rust-side cache as the primary cache
- compact summaries instead of raw graph dumps
- stable schemas
- predictable latency
- bounded traversal
- replay-safe graph semantics

## Development Principle

> Reveal enough codebase truth for the agent to act confidently.

That is the purpose of Pi Lite.
