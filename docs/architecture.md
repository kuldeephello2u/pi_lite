# Pi Lite Architecture: Codebase X-Ray Layer

Pi Lite is a deterministic, high-speed codebase xray engine. It is designed to serve IDE agents, especially Antigravity, with fast structural context over a repository.

The product identity is:

```text
Pi Lite = Codebase X-Ray Engine via MCP
Antigravity = UI, reasoning agent, planner, editor, verifier
```

Pi Lite should reveal codebase truth. It should not compete with the agent as an autonomous decision-maker.

## Core Principles

D2 persistence and semantic authority changes are additionally governed by the
kernel invariants in [`invariants.md`](invariants.md).

1. **Read-Only Xray**
   MCP query tools inspect and summarize the codebase. They do not write files or enforce user decisions.

2. **Fast Structured Context**
   Responses prioritize concise summaries, risk signals, affected objects, and next checks over raw graph dumps.

3. **Rust-First Query Speed**
   Indexing, graph traversal, impact calculation, and primary caching live in Rust. Python formats and transports answers.

4. **Stable Tool Contracts**
   Antigravity depends on predictable schemas. Add optional fields instead of changing existing response shapes.

5. **Observable Runtime**
   WAL, metrics, traces, and lifecycle state are useful for diagnostics. They are not the product's decision authority.

6. **Survivable Semantic State**
   D2 treats invisible degradation as the primary long-term threat. Semantic state must remain
   reproducible, repair must remain supervised, compaction must be pressure-aware, and adaptation
   must be inspectable.

## Responsibility Split

### Antigravity

- Understands user intent.
- Plans implementation.
- Generates and applies edits.
- Interacts with the user.
- Runs verification.
- Decides how to use Pi Lite's answers.

### Pi Lite

- Indexes code across languages.
- Builds and maintains the symbol/dependency graph.
- Traces connections across files, symbols, and services.
- Computes impact and blast radius.
- Simulates likely consequences of proposed diffs.
- Returns structured MCP insights.

## System Topology

```text
Codebase
  -> tree-sitter adapters
  -> Rust GraphEngine and snapshots
  -> Rust query/cache layer
  -> Unix socket RPC
  -> Python MCP server
  -> Antigravity IDE
```

### `rust_core`

Owns the high-performance substrate:

- tree-sitter based parsing
- polyglot symbol extraction
- graph construction
- snapshots and versioning
- impact traversal
- trace lookup
- metrics and runtime truth
- primary query caches

### `mcp_server`

Owns orchestration and MCP presentation:

- starts and supervises `pi_server`
- connects to Rust over Unix sockets
- registers MCP tools
- converts raw graph answers into compact advisory responses
- emits lightweight runtime events

### `vscode_extension`

Editor-side integration for diagnostics, dashboards, and live perception. It is a client of Pi Lite, not the core reasoning system.

## Core MCP Tools

- `get_codebase_xray`: system summary, languages, services, entry points, hotspots
- `trace_connection`: path between two files/symbols/services
- `get_impact_preview`: blast radius and affected areas for a target
- `query_symbol_graph`: definition, usage, fan-in, fan-out
- `map_service_dependencies`: service dependency topology
- `simulate_change`: predicted failures and checks for a proposed diff

## Query Path

```text
Antigravity request
  -> MCP tool
  -> Python handler
  -> Rust RPC method
  -> cache lookup
  -> graph query when needed
  -> compact structured response
```

The preferred fast path is:

```text
Query -> RPC -> Rust cache hit -> response
```

The slower path should still avoid scanning the filesystem at request time:

```text
Query -> RPC -> snapshot graph traversal -> cache fill -> response
```

Impact queries use incremental, bounded graph work:

- Versioned cache entries are reused when the graph snapshot has not changed.
- Traversal expands only the affected incoming/outgoing subgraph up to a small hop budget.
- Semantic shortcuts tag contract, type, call-chain, and runtime-boundary nodes for faster agent reasoning.
- Risk includes both the legacy structural score and a probability-style score in the `0.0..1.0` range.
- Very large impact lists are compressed to the highest-signal nodes and report omitted counts.

## Non-Goals

The architecture should not center on:

- policy arbitration
- ROI optimization
- regret learning
- tool gating
- autonomous execution control
- economic simulation

Those concerns may appear in legacy modules, but they are not the target architecture for Antigravity integration.
