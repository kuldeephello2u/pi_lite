# Pi Lite Phase 12A.5: Generation-Safe Persistent Semantic Index Architecture

> [!NOTE]
> **Superseded by Hardened Specification v2**: See [phase12a6_semantic_indexing_architecture_v2.md](phase12a6_semantic_indexing_architecture_v2.md) for hardened atomic publication, active-generation pointer semantics, transitive semantic dependency invalidation, and quarantine-based non-destructive recovery.

**Milestone:** Phase 12A.5 — Architecture, Invalidation & Indexing Feasibility Blueprint  
**Status:** PROPOSED & ARCHITECTURALLY GROUNDED  
**Date:** 2026-11-10  
**Context:** Eleven-Language Real-Repository Generalization & Impact Acceleration  

---

## 1. Executive Summary & Problem Formulation

In Phase 12A.4, Pi Lite achieved an **11.54× speedup** in C++ candidate analysis through query-scoped AST reuse (`self._all_file_trees`), reducing cold query latency by **62.07%** while maintaining 100% graph equivalence.

However, because semantic adapter instances and their in-memory file trees are query-scoped, **every new query must walk the workspace and re-parse source files from scratch**:
- In C++ (`fmtlib/fmt`), each query parses 64 files (2.44 MB) twice (exposure scanning + candidate analysis).
- In Java (`square/javapoet`), 52 candidate files are re-tokenized per query.
- In TypeScript (`colinhacks/zod`), over 500 files and re-exports are traversed per query.

Repeated whole-repository parsing limits interactive latency (p50 ~450 ms–2,100 ms) and burns CPU cycles on unchanged code.

### The Core Objective
Design a **generation-safe, persistent semantic index** that reduces repeated query latency to **< 50 ms** across large multi-language codebases, while strictly upholding the six essential indexing guarantees.

---

## 2. Existing Infrastructure Audit

| Subsystem | File Location | Strengths | Architectural Limitations for Semantic Indexing |
| :--- | :--- | :--- | :--- |
| **BoundedASTCache** | `mcp_server/impact/providers/code.py` | • Thread-safe in-memory LRU.<br>• Dual entry-count and byte-budget limits.<br>• Strict content-hash invalidation `(sha256, py_ver)`. | • Strictly Python-only (`ast.parse`).<br>• Does not store symbols, types, or cross-file call edges.<br>• Volatile (cleared when process restarts). |
| **CBM SQLite Read Adapter** | `mcp_server/cbm_client.py`<br>`docs/cbm_sqlite_release.md` | • Sub-millisecond direct SQLite fast path.<br>• Strict read-only URI mode (`mode=ro`, `PRAGMA query_only = ON`).<br>• Thread-safe pool with instant CLI fallback. | • Designed for Cypher/CBM entity inspection, not Pi Lite's 11-language AST adapters.<br>• Lacks fine-grained language configuration flags (`-D`, `tsconfig.json`). |
| **WorkingTreeOverlay** | `mcp_server/impact/working_tree.py` | • Combines committed baseline state with uncommitted working tree diffs (`git status`).<br>• Prevents stale reads on dirty files. | • Evaluates per-file AST diffs on-demand; lacks persistent edge cache.<br>• Does not propagate transitive invalidation when an interface or header changes. |
| **Query-Scoped AST Trees** | `mcp_server/impact/languages/*.py` | • Zero cross-query state leakage.<br>• Safe within-query macro define isolation (`preprocessor_defines == defs_dict`). | • Re-created on every query; destroyed on completion.<br>• High CPU and I/O overhead on repeated queries. |

**Verdict:** Rather than reinventing low-level database primitives or using an unconstrained global cache, Pi Lite's persistent semantic index should unify the proven concurrency patterns of `SQLiteReadAdapter`, the content-addressable bounds of `BoundedASTCache`, and the overlay mechanics of `WorkingTreeOverlay`.

---

## 3. The Six Essential Indexing Guarantees

```
                                 ┌────────────────────────────────────────┐
                                 │       UnifiedImpactQuery Ingress       │
                                 └───────────────────┬────────────────────┘
                                                     │
                                                     ▼
                                 ┌────────────────────────────────────────┐
                                 │       Generation Snapshot Resolver     │
                                 │ (git commit SHA + working tree digest) │
                                 └───────────────────┬────────────────────┘
                                                     │
                     ┌───────────────────────────────┴───────────────────────────────┐
                     ▼ Valid Generation Found                                        ▼ Stale / Missing Generation
      ┌──────────────────────────────┐                                ┌──────────────────────────────┐
      │     SemanticIndexReader      │                                │    GenerationBuilderWorker   │
      │  (Read-only SQLite Snapshot) │                                │  (Builds temp staging index) │
      └──────────────┬───────────────┘                                └──────────────┬───────────────┘
                     │                                                               │
                     │ < 50ms fast path                                              │ Atomic rename/publish
                     ▼                                                               ▼
      ┌──────────────────────────────┐                                ┌──────────────────────────────┐
      │    UnifiedImpactResponse     │◄───────────────────────────────┤   Published Generation v_N   │
      └──────────────────────────────┘                                └──────────────────────────────┘
```

### 1. Generation Consistency
A query must evaluate symbols and relationships against a single, coherent snapshot generation $G = \langle C_{\text{base}}, D_{\text{worktree}}, K_{\text{config}} \rangle$.
- $C_{\text{base}}$: The Git HEAD commit SHA.
- $D_{\text{worktree}}$: A fast Merkle digest of modified/untracked files in the working tree.
- $K_{\text{config}}$: Hash of the active compilation flags and configuration files (`compile_commands.json`, `tsconfig.json`, `Cargo.toml`, etc.).
- **Invariant:** A query *never* links an AST node from generation $G_1$ with an edge derived under generation $G_2$.

### 2. Dependency-Aware Invalidation
Invalidating a changed file must transitively invalidate all downstream derived relationships:
- If file $A$ defines interface `ISender` and file $B$ implements `ISender.Send`, mutating `ISender` marks both $A$ and its implementor $B$ stale.
- In C/C++, modifying a header file (`core.h`) invalidates all translation units including `core.h`.
- The index maintains a forward and reverse dependency graph:
  $$\text{DirtySet}(F) = \{ F \} \cup \text{TransitiveDependents}(F)$$

### 3. Configuration & Macro Isolation
Semantic relationships depend strictly on compilation context:
- In C++, code compiled with `-DFMT_USE_HEADER_ONLY=1` has fundamentally different exposures than compiled with `-DFMT_SHARED=1`.
- In Rust, `#[cfg(feature = "alloc")]` call paths must be tagged and isolated to configurations with `--cfg feature="alloc"`.
- In TypeScript, differing `strictNullChecks` or `jsx` settings alter member resolution.
- **Invariant:** Cache keys are composite: $\text{Key} = \text{Hash}(\text{Path}, \text{ContentHash}, \text{ConfigHash})$. Results from differing configurations are never co-mingled.

### 4. Atomic Publication
Partially indexed states must never be exposed to readers:
- Index builds write to a temporary staging database: `index.<gen_id>.tmp.db`.
- Once indexing and integrity verification complete, the index is published via atomic filesystem rename:
  $$\text{rename}(\text{index}.\text{tmp}.\text{db} \to \text{index}.\text{gen\_}\langle \text{hash} \rangle.\text{db})$$
- Readers query published generations via immutable read-only SQLite connections (`mode=ro`).

### 5. Bounded Memory, Storage & Eviction Policies
To prevent runaway disk and memory consumption:
- **Maximum Generations Retained:** Exactly 2 generations (Active $G_{\text{current}}$ and previous baseline $G_{\text{previous}}$ for rapid branch switching).
- **Disk Budget:** Default maximum 512 MiB per repository index directory (`.pi_lite/index/`).
- **LRU Eviction:** Older snapshot databases are pruned upon successful publication of a new generation.
- **In-Memory Cache:** In-memory LRU for hot nodes bounded by 1,024 symbols and 64 MiB RAM.

### 6. Cold-Start Recovery & Fail-Closed Integrity
- If the index file is corrupted, unreadable, locked, or schema-incompatible, Pi Lite immediately falls back to direct deterministic AST evaluation (zero caller failure).
- Stale generations trigger a background non-blocking rebuild while serving live queries through `WorkingTreeOverlay`.

---

## 4. Storage Architecture & Schema Design

### 4.1 Storage Engine Evaluation

| Storage Option | Read Latency | Write Latency | Concurrency / Multi-Process | Tooling & Auditability | Verdict |
| :--- | :---: | :---: | :---: | :---: | :--- |
| **Pure In-Memory LRU** | < 1 ms | < 1 ms | Poor across distinct CLI/MCP processes | In-memory only; disappears on process exit | Inadequate as persistent store; ideal as L1 hot-cache. |
| **Serialized JSON / Pickle** | 100–300 ms | 200–500 ms | Poor (file-lock collisions, full rewrite required) | Simple inspection | Inadequate; full read/write penalty on large repos. |
| **SQLite (WAL mode + ro)** | **< 2 ms** | **15–50 ms** | **Excellent (concurrent readers, atomic write)** | **Standard SQL CLI, transparent schema, PRAGMA verification** | **RECOMMENDED (L2 persistent store).** |

### 4.2 SQLite Relational Schema (`pi_lite_index_v1.db`)

```sql
-- 1. Metadata and Generation Header
CREATE TABLE schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE generations (
    generation_id TEXT PRIMARY KEY,
    commit_sha TEXT NOT NULL,
    worktree_digest TEXT NOT NULL,
    config_hash TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    file_count INTEGER NOT NULL,
    symbol_count INTEGER NOT NULL,
    edge_count INTEGER NOT NULL
);

-- 2. Indexed Files
CREATE TABLE files (
    file_id INTEGER PRIMARY KEY AUTOINCREMENT,
    generation_id TEXT NOT NULL REFERENCES generations(generation_id) ON DELETE CASCADE,
    path TEXT NOT NULL,
    language TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    mtime_ns INTEGER NOT NULL,
    size_bytes INTEGER NOT NULL,
    UNIQUE(generation_id, path)
);
CREATE INDEX idx_files_path ON files(generation_id, path);

-- 3. Canonical Symbols
CREATE TABLE symbols (
    symbol_id INTEGER PRIMARY KEY AUTOINCREMENT,
    generation_id TEXT NOT NULL REFERENCES generations(generation_id) ON DELETE CASCADE,
    file_id INTEGER NOT NULL REFERENCES files(file_id) ON DELETE CASCADE,
    qualified_name TEXT NOT NULL,
    container_name TEXT,
    kind TEXT NOT NULL,           -- function, method, class, interface, struct, macro
    visibility TEXT NOT NULL,     -- public, internal, private
    line_number INTEGER NOT NULL,
    column_number INTEGER NOT NULL,
    signature TEXT,
    is_test BOOLEAN NOT NULL DEFAULT 0,
    is_conditional BOOLEAN NOT NULL DEFAULT 0,
    cfg_expression TEXT,
    UNIQUE(generation_id, qualified_name, file_id)
);
CREATE INDEX idx_symbols_lookup ON symbols(generation_id, qualified_name);
CREATE INDEX idx_symbols_file ON symbols(file_id);

-- 4. Semantic Relationships (Edges)
CREATE TABLE edges (
    edge_id INTEGER PRIMARY KEY AUTOINCREMENT,
    generation_id TEXT NOT NULL REFERENCES generations(generation_id) ON DELETE CASCADE,
    source_symbol_id INTEGER REFERENCES symbols(symbol_id) ON DELETE CASCADE,
    source_file_id INTEGER NOT NULL REFERENCES files(file_id) ON DELETE CASCADE,
    target_qualified_name TEXT NOT NULL,
    relationship TEXT NOT NULL,   -- calls, defines, covers_test, exposes_package, dispatches_indirect
    binding_strength TEXT NOT NULL,
    confidence REAL NOT NULL,
    tier TEXT NOT NULL,
    resolution_evidence TEXT NOT NULL,
    is_conditional BOOLEAN NOT NULL DEFAULT 0,
    line_number INTEGER NOT NULL,
    metadata_json TEXT
);
CREATE INDEX idx_edges_source ON edges(generation_id, source_symbol_id);
CREATE INDEX idx_edges_target ON edges(generation_id, target_qualified_name);

-- 5. Transitive File Dependencies (For surgical invalidation)
CREATE TABLE file_dependencies (
    generation_id TEXT NOT NULL REFERENCES generations(generation_id) ON DELETE CASCADE,
    source_file_id INTEGER NOT NULL REFERENCES files(file_id) ON DELETE CASCADE,
    depends_on_file_id INTEGER NOT NULL REFERENCES files(file_id) ON DELETE CASCADE,
    import_path TEXT NOT NULL,
    PRIMARY KEY(generation_id, source_file_id, depends_on_file_id)
);
CREATE INDEX idx_file_deps ON file_dependencies(generation_id, depends_on_file_id);
```

---

## 5. Confidence-Tier & Evidence Alignment Contract

To resolve the nonblocking follow-up identified during Phase 12A.4 review, the indexing architecture enforces a strict **Evidence Classification Contract**:

| Evidence Category | Example Scenario | Output Relationship | Confidence | Tier | Resolution Evidence | Authoritative Call? |
| :--- | :--- | :--- | :---: | :--- | :--- | :---: |
| **Compiler Direct Call** | C++ Clang AST or Java bytecode exact call | `calls` | 1.00 | `CONFIRMED_DIRECT` | `STATIC_RESOLVED` | **Yes** |
| **Resolved Indirect Contract** | C# interface implementation dispatch (`ISender.Send`) | `dispatches_indirect` | 0.85 | `CONFIRMED_TRANSITIVE` | `STATIC_RESOLVED` | Structured Indirect |
| **Conditional Call (Proven Active)** | C++ `#ifdef` branch matching compile commands define | `calls` | 0.95 | `CONFIRMED_DIRECT` (`is_conditional=True`) | `STATIC_RESOLVED` | Config-Specific |
| **Conditional Call (Config Unknown)** | Rust `#[cfg(...)]` without build-context evidence | `calls` | 0.70 | `INFERRED_CONTRACT` (`is_conditional=True`) | `HEURISTIC_TEXTUAL` | **No** (Candidate) |
| **Untyped Dynamic Callback** | JS `app.use(fn)` / Python dynamic reflection | `calls` / `connects_to` | 0.40 | `UNRESOLVED` | `HEURISTIC_TEXTUAL` | **No** (Heuristic) |

**Enforcement Guarantee:** Downstream consumers querying `edges` filter on `tier == "confirmed_direct" AND is_conditional == 0` for guaranteed execution, preventing conditional candidates from being treated as unconditional runtime calls.

---

## 6. Implementation Roadmap & Phase 12A.6 Acceptance Criteria

```
┌────────────────────────────────────────────────────────────────────────────────────────┐
│ Phase 12A.5: Architecture, Qualification & Contract Audit  [CURRENT MILESTONE]         │
│ • Wave 3 11-repo qualification complete (84.4% adjudicated recall, 100% precision).    │
│ • Architecture and schema blueprint specified. Contract tests added.                  │
└───────────────────────────────────────────┬────────────────────────────────────────────┘
                                            │
                                            ▼ (Requires separate authorization)
┌────────────────────────────────────────────────────────────────────────────────────────┐
│ Phase 12A.6: Persistent Index Implementation & Dual-Run Benchmarking                   │
│ 1. Implement SQLite schema creation and atomic snapshot publisher.                    │
│ 2. Hook Language Adapters into batch-indexing pipeline.                                │
│ 3. Add GenerationSnapshotResolver with mtime/git Merkle tree hashing.                  │
│ 4. Run dual-run verification: 100% graph equivalence between live and indexed queries. │
│ 5. Validate < 50ms warm repeated query latency across all 11 real repositories.        │
└────────────────────────────────────────────────────────────────────────────────────────┘
```

### Testable Acceptance Criteria for Phase 12A.6:
1. **Query Latency:** Warm repeated query latency across `{fmt}` and `okio` drops from > 1,500 ms to **< 50 ms**.
2. **Graph Equivalence:** Indexed queries produce **100.0% identical** graph edges and attributes compared to live deterministic evaluation.
3. **Invalidation Correctness:** Modifying a single file invalidates only that file and its transitive dependents; untouched files are read from the index.
4. **Configuration Safety:** Queries under differing defines (`-D` or feature flags) generate separate, non-conflicting snapshot records.
5. **Cold-Start Resilience:** Deleting `.pi_lite/index/` triggers transparent, deterministic rebuilding with zero user-facing errors.

