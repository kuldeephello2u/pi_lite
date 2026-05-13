# Pi Lite Production Hardening

## Purpose

This document defines the post-restoration hardening path for Pi Lite.

Pi Lite is now a deterministic topology substrate. The next work is not feature expansion. The next work is proving that the substrate remains correct under stress.

---

## Hardening Principles

- correctness before speed
- deterministic output before clever behavior
- bounded work before deep traversal
- recoverability before feature expansion
- explicit invariants before optimization

---

## Required Invariant Categories

### Graph invariants

- duplicate call edges are not created
- every indexed symbol resolves through `SymbolTable`
- file ownership maps only reference existing symbols
- removing a file removes exactly owned nodes
- unrelated nodes survive invalidation
- graph version changes after graph mutation

### Snapshot invariants

- save then load preserves node count
- save then load preserves edge count
- save then load preserves symbol table size
- save then load preserves invalidation state
- save then load preserves telemetry state
- incompatible schema versions fail closed
- corrupted snapshots do not panic the process

### Cache invariants

- cache keys include graph version
- cache keys include query budget
- cache hit/miss counters update deterministically
- invalidating a touched symbol removes affected entries
- unrelated cache entries survive symbol invalidation

### Security topology invariants

- duplicate security flows dedupe
- source-to-sink traversal respects max depth
- source-to-sink traversal respects max paths
- boundary reports are stable and sorted

---

## Scale Targets

Track these metrics on every benchmark run:

```text
file_count
node_count
edge_count
symbol_table_size
rss_mb
snapshot_size_kb
cold_boot_ms
warm_boot_ms
inspect_file_ms
trace_dependencies_ms
analyze_impact_ms
single_file_reindex_ms
```

---

## Merge Gate

Before any new subsystem reaches `main`:

```bash
cd rust_core
cargo check
cargo test
cd ..
python -m pytest tests/
./scripts/verify_production.sh
```

If Python environment is unavailable, document why and ensure `verify_production.sh` exercises the MCP/RPC path.

---

## Do Not Add Yet

Do not add these until hardening is complete:

- HOT/WARM/COLD graph tiers
- mmap snapshot paging
- vector search
- LSP enrichment
- autonomous remediation
- governance/cognitive layers

---

## Next Accepted Work

Accepted hardening work:

- invariant tests
- corruption tests
- scale benchmark scripts
- deterministic replay checks
- snapshot compatibility tests
- watcher race tests
- metrics baseline reports
