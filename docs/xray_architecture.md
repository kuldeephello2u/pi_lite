# Pi Lite X-Ray Architecture

Pi Lite is a fast deterministic codebase X-ray engine for coding agents.

It should not become an autonomous runtime, policy engine, or semantic operating system. The core substrate owns structural truth; heuristic xray belongs at the edges.

## Core Boundary

```text
IDE / Agent
   |
MCP API
   |
Query Coordinator
   |
--------------------------------
|              |               |
Indexer     Graph Store     Snapshot Cache
|              |               |
Parsers      Symbol IDs      Disk-backed state
```

## Core Responsibilities

The core is allowed to do only infrastructure work:

1. Incremental indexing
2. Symbol and dependency graph construction
3. Ownership and service-boundary graphing
4. Impact analysis
5. Fast semantic grep / lookup
6. Bounded traversal
7. Snapshot cache and deterministic rebuild
8. Low-RAM graph storage

## Edge Responsibilities

These belong outside the deterministic substrate:

- ranking heuristics
- summarization
- planning
- adaptive workflows
- policy decisions
- architecture scoring
- agent orchestration

Edge layers may consume substrate facts, but they must not mutate core graph semantics.

## Query Cost Model

Every graph query must have a budget:

```rust
struct QueryBudget {
    max_nodes: usize,
    max_depth: usize,
    max_time_ms: u64,
    max_expansions: usize,
}
```

Default rule: if a query cannot answer within budget, return a partial result with budget metadata rather than expanding the whole repository.

## Memory Model

Pi Lite should use a tiered memory model:

| Tier | Contents | Rule |
| --- | --- | --- |
| HOT | open/recent files, active symbols, local neighborhoods | resident in memory |
| WARM | compressed project graph, ID-based indexes | compact memory or mmap/disk-backed |
| COLD | snapshots and rebuild metadata | disk-backed |

Avoid full-repo semantic residency by default.

## Durability Model

Pi Lite is a recoverable semantic cache, not a transactional database.

Prefer:

- deterministic rebuilds
- bounded snapshots
- append-only rebuild metadata where needed
- corruption detection
- safe cache invalidation

Avoid:

- distributed database semantics
- adaptive replay orchestration
- unbounded WAL complexity
- hidden recovery loops

## Naming Rule

Core modules should use boring infrastructure terms:

- topology
- graph
- query
- index
- cache
- snapshot
- integrity
- recovery
- budget

Avoid core terminology that implies autonomous cognition or self-policy.
