# Pi Lite Graph Scaling

## Goals

- lower RAM
- bounded traversal
- lower snapshot size
- better cache locality
- scalable incremental indexing

## Implemented

### Symbol table

The graph now supports compact SymbolId indirection.

Long-term target:

```rust
StableGraph<SymbolId, EdgeMetadata>
```

instead of:

```rust
StableGraph<String, EdgeMetadata>
```

This reduces:

- repeated string allocations
- snapshot size
- traversal overhead
- clone amplification

## HOT/WARM/COLD tiers

Planned memory tiers:

### HOT

Recently queried symbols and active modules.

### WARM

Compressed graph structures.

### COLD

Disk snapshots only.

## Lazy traversal

Traversal expansion should remain demand-driven.

Avoid:

- full transitive expansion
- universal dependency expansion
- eager graph hydration

## Parallel parsing

Parsing and file loading should be parallelized.

Graph mutation remains centralized/deterministic.
