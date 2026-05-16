# Pi Lite Legacy Feature Reconciliation

## Purpose

This document prevents Pi Lite from rebuilding the same old system under new names.

The original Pi Lite contained both:

1. valuable deterministic infrastructure
2. overloaded runtime-intelligence concepts

The restoration rule is:

> Restore capability, not ideology.

Pi Lite should remain a deterministic codebase X-ray substrate.

---

## Current Foundation

The current optimized foundation is:

- deterministic MCP surface
- compact `SymbolId` graph storage
- `SymbolTable` string interning
- file ownership tracking
- freshness-based invalidation
- versioned snapshot envelope
- bounded query execution
- filtered indexing
- atomic snapshot writes

This foundation should be preserved.

---

## Classification Legend

### RESTORE

Useful deterministic infrastructure that should return.

### REBUILD CLEANLY

Original idea was valuable but implementation or naming was overloaded.

### KEEP REMOVED

Do not restore into core.

### DEFER

Potentially useful later, but not before the graph core is stable.

---

## High-Level Restore Map

| Original area | Decision | Notes |
|---|---|---|
| polyglot adapters | RESTORE | Restore registry, language inference, and extra deterministic adapters. |
| graph indexing | ALREADY REBUILT | Current version is cleaner; compare only for missing coverage. |
| graph rebuild logic | REBUILD CLEANLY | Restore deterministic rebuild and invalidation flows only. |
| checkpoints | ALREADY REBUILT | Current versioned snapshot envelope is cleaner. |
| impact analysis | REBUILD CLEANLY | Restore deterministic impact cache and richer traversal semantics. |
| query APIs | REBUILD CLEANLY | Restore useful bounded query APIs only. |
| diagnostics | REBUILD CLEANLY | Restore operational diagnostics only. |
| graph consistency checks | RESTORE | Deterministic invariant checks are valuable. |
| provenance | DEFER | Restore only if tied to snapshots and file ownership. |
| invalidation APIs | RESTORE | High-priority infrastructure. |
| recovery log ideas | DEFER | Keep simplified snapshot model for now. |
| runtime lifecycle | RESTORE | Keep process lifecycle, lock, and RPC discipline. |
| telemetry | REBUILD CLEANLY | Restore operational metrics without dashboard-heavy behavior. |
| remediation logic | KEEP REMOVED | Belongs outside substrate. |
| governance language | KEEP REMOVED | Do not restore to core. |
| cognitive runtime | KEEP REMOVED | Do not restore to core. |
| self-healing runtime | KEEP REMOVED | Agent layer only. |
| learning loops | KEEP REMOVED | Not part of deterministic substrate. |

---

## Restore Order

### Milestone 1 — Stabilize Current Core

Before restoration:

```bash
cargo check
cargo test
python -m pytest tests/
./scripts/verify_production.sh
```

Required checks:

- snapshot v3 load/save
- `inspect_file`
- `trace_dependencies`
- `analyze_impact`
- `status`
- watcher reindex
- old snapshot invalidation

---

### Milestone 2 — Adapter Registry Restoration

Branch:

```text
restore/adapters-registry
```

Restore:

- adapter registry
- language inference
- extra deterministic language adapters
- adapter capability metadata

Do not restore speculative semantic inference.

---

### Milestone 3 — Invalidation Engine

Branch:

```text
restore/invalidation-engine
```

Build on:

- `file_symbols`
- `file_freshness`
- `SymbolId`
- snapshot envelope

Add:

- dirty file queue
- dirty symbol queue
- invalidation reasons
- deterministic invalidation report

---

### Milestone 4 — Impact Cache

Branch:

```text
restore/impact-cache
```

Add:

- cache key = symbol id + graph version + query budget
- cache value = bounded impact result
- invalidation by changed file/symbol
- cache metrics

---

### Milestone 5 — Telemetry

Branch:

```text
restore/telemetry
```

Add:

- RSS
- snapshot duration
- indexing duration
- query duration
- watcher event count
- cache hit rate
- graph cardinality
- symbol table size

---

## Permanent Core Boundary

Pi Lite core may answer:

- what symbols exist?
- what depends on this?
- what calls this?
- what file owns this?
- what changed?
- what invariant is violated?

Pi Lite core must not:

- decide how to fix code
- self-heal
- govern architecture autonomously
- mutate runtime policy
- infer developer intent
- run cognitive loops
- become an agent brain

---

## MCP Tool Discipline

Keep the stable core surface small:

```text
inspect_file
analyze_impact
trace_dependencies
check_architecture
status
```

Only add tools when backed by deterministic data.

---

## Final Direction

Pi Lite should become:

> deterministic polyglot topology infrastructure for coding agents

Not:

> autonomous cognitive runtime

The goal is to combine:

```text
original infrastructure strength
+
new deterministic X-ray discipline
-
old runtime-intelligence overload
```
