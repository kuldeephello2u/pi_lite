# Pi Lite: Codebase X-Ray Engine

**Pi Lite** is a high-performance code xray substrate for IDE agents. Its job is to make tools like **Antigravity IDE** dramatically better at understanding a codebase before they plan or edit.

Pi Lite does **not** decide what the agent should do. It exposes fast, structured truth about the repository: symbols, dependencies, cross-service paths, impact radius, likely breakage, and system hotspots.

## Product Role

```text
Antigravity IDE
  -> intent, planning, editing, user interaction, verification

Pi Lite
  -> indexing, dependency tracing, impact preview, change simulation, structured MCP context
```

The clean separation is intentional:

- **Antigravity is the brain**: it understands the user goal and chooses actions.
- **Pi Lite is the X-ray layer**: it reveals what the codebase structure implies.

## What Pi Lite Provides

### Deep Codebase X-Ray
Summarizes the system shape: languages, services, entry points, coupling, hotspots, and graph density.

### Cross-Service Dependency Trace
Answers how one file, symbol, or service reaches another across language and service boundaries.

### Impact Preview
Predicts what is likely to be affected by a proposed change, including blast radius, critical paths, affected files, affected services, and suggested checks.

### Symbol Graph Queries
Answers where a symbol is defined, where it is used, and how much fan-in/fan-out it has.

### Service Mapping
Builds a compact service dependency map for agent planning.

### Change Simulation
Uses the indexed graph to estimate likely failures before an edit is applied.

## What Pi Lite Is Not

Pi Lite is not an autonomous operator, decision arbiter, or policy engine. The following concerns should remain outside the core product path unless they are purely observability features:

- ROI scoring
- regret learning
- policy arbitration
- tool gating
- exploration strategy
- economic/market logic
- user-facing edit authority

Legacy WAL components may still exist in the codebase. Treat them as infrastructure, audit history, or observability support, not as the primary identity of Pi Lite.

## Architecture

```text
Codebase
  -> Tree-sitter parsers
  -> Rust graph/index engine
  -> Rust-side query cache
  -> Python MCP server
  -> Structured insights
  -> Antigravity IDE
```

### `rust_core/`
High-performance graph engine and RPC substrate. This owns parsing, indexing, snapshots, graph traversal, impact analysis, trace lookup, metrics, and the primary query cache.

### `mcp_server/`
Python orchestration layer. It starts and supervises the Rust process, exposes MCP tools, formats responses, and handles lightweight observability.

### `vscode_extension/`
Editor integration surface. It can consume Pi Lite insights in an IDE, but Antigravity remains the intended reasoning/editing agent.

### `pi_shared/`
Shared Rust contracts and data structures.

### `docs/`
Public contracts, invariants, and architecture notes.

Start with:

- [`docs/xray_architecture.md`](docs/xray_architecture.md): fast X-ray architecture, core boundary, budgets, and memory tiers.
- [`docs/architecture.md`](docs/architecture.md): product architecture and responsibility split.
- [`docs/invariants.md`](docs/invariants.md): operational invariants for the X-ray layer.
- [`docs/core_invariants.md`](docs/core_invariants.md): core deterministic constraints for the X-ray layer.

## MCP Tool Surface

The core tools should stay small, stable, and high-signal:

- `get_codebase_xray`
- `trace_connection`
- `get_impact_preview`
- `query_symbol_graph`
- `map_service_dependencies`
- `simulate_change`

Every tool should answer one clear question and return a compact response shaped for agent reasoning:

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

## Performance Priorities

Antigravity needs fast context while it is planning. Pi Lite should optimize for:

- pre-indexing in Rust
- Rust-side cache as the primary cache
- Python-side cache only as a fallback
- compact summaries instead of raw graph dumps
- stable schemas
- predictable latency

Target response budgets:

| Tool | Target |
| --- | ---: |
| `query_symbol_graph` | < 10ms |
| `trace_connection` | < 50ms |
| `get_impact_preview` | < 80ms |
| `get_codebase_xray` | < 120ms |
| `simulate_change` | < 200ms |

## Development Notes

When changing product-facing behavior or documentation, prefer the X-ray model:

> Reveal enough codebase truth for the agent to act confidently.

That is the purpose of Pi Lite.


## X-Ray Mode Constraints

Pi Lite should stay fast by default:

- every traversal has an explicit query budget
- no full-repository semantic expansion unless explicitly requested
- hot/warm/cold graph tiers prevent full-system residency
- heuristic ranking belongs outside deterministic graph truth
- durability is a recoverable cache model, not a general database engine
