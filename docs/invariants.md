# Pi Lite System Invariants

These invariants keep Pi Lite useful as Antigravity's codebase X-ray layer.

For D2 persistence, replay, integrity_monitoring, compaction, repair, and semantic
authority work, these invariants are governed by the kernel invariants in
[`invariants.md`](invariants.md).

## 1. Read-Only X-Ray Tools

- Core MCP tools must not modify workspace files.
- Editing, planning, and execution belong to the IDE agent.
- Pi Lite may record metrics, traces, and cache entries, but those writes must not alter the user's source tree.

## 2. Structural Determinism

- For the same graph version and same input, `simulate_change`, `trace_connection`, and `get_impact_preview` must return equivalent results across runs.
- Randomness is forbidden in the core xray path.
- Cache hits and cache misses must preserve semantic equivalence.

## 3. Stable Response Shape

- X-ray MCP tools return the standard envelope: `summary`, `insight`, `data`, `actions`, and `meta`.
- Schema changes must be additive unless the API contract is intentionally versioned.
- Error responses must preserve the same envelope shape.

## 4. Graph Versioning And Cache Validity

- Rust graph snapshots must expose a version suitable for cache keys.
- Cached impact, trace, and symbol results must be invalidated when their graph inputs change.
- Python-side caches are secondary; Rust-side cache is the authoritative fast path.

## 5. Latency Budgets

- `query_symbol_graph`: < 10ms target
- `trace_connection`: < 50ms target
- `get_impact_preview`: < 80ms target
- `get_codebase_xray`: < 120ms target
- `simulate_change`: < 200ms target

These are planning-time budgets. A slow result is better than a wrong result, but repeated slow queries should become cache or indexing work.

## 6. Process Lifecycle

- Only one active Rust substrate should own a project socket at a time.
- Child processes must shut down when the Python host exits.
- Startup must verify the Rust/Python protocol before serving graph-dependent tools.

## 7. Observability Without Authority

- WAL, traces, metrics, and runtime truth are diagnostic infrastructure.
- They may explain why a query failed or why the substrate is degraded.
- They must not become user-facing policy authority for Antigravity's edits.

## 8. Hermetic Query Path

- Core graph queries should not make external network calls.
- Query handlers should not scan the filesystem at request time when indexed data is available.
- Heavy work belongs in indexing, invalidation, or precomputation, not in the hot MCP request path.

## 9. D2 Invariantsal Authority

- No persisted semantic state may silently diverge from independent replay or shadow reconstruction.
- D2 repair may generate proposals, but must not autonomously publish repaired authority.
- Compaction decisions must prefer pressure signals over arbitrary generation counts.
- Adaptive runtime behavior must remain explainable through inspectable telemetry.
