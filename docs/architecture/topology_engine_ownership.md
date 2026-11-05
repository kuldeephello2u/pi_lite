# Architecture Decision Record: Universal Topology Engine Ownership & Architecture

- **Status**: Accepted
- **Date**: 2026-11-05
- **Deciders**: Pi Lite Architecture Team
- **Supersedes**: `docs/rust_topology_ownership.md`

---

## 1. Context and Problem Statement

Previously, `docs/rust_topology_ownership.md` mandated that service topology discovery be owned exclusively by `rust_core/src/topology/mod.rs` via RPC. However, Pi Lite underwent a major architectural migration to the Clean Benchmark (CBM) / SQLite indexing substrate, during which `rust_core/` was permanently decommissioned in favor of an ultra-low latency, in-process CBM substrate.

During this migration, live topology discovery was left without an operational implementation. A monolithic edge scanner was prototyped on `feat/edge-topology-scanner`, but lacked modularity, language extensibility, normalized relationship tracking, and incremental scanning capabilities.

A universal, deterministic, language-agnostic topology engine is required to discover HTTP routes, RPC contracts, message pub/sub destinations, and container/orchestration deployments across polyglot repositories without external network dependencies.

---

## 2. Decision

We establish edge Python ownership of the **Universal Topology Engine** under `mcp_server/topology/`, superseding the legacy Rust mandate.

The architecture is governed by five foundational pillars:

1. **Normalized Data Model & Relationships**:
   - `NormalizedEntity`: Canonical representation of discovered architectural assets (services, HTTP routes, RPCs, messaging destinations, deployment units) with deterministic `entity_id`, typed `source`, floating-point `confidence`, code `evidence`, and immutable technology-specific `attributes`.
   - `NormalizedRelationship`: Explicit connections linking entities (`calls`, `publishes_to`, `consumes_from`, `exposes`, `runs`).
   - `ScanDiagnostic`: Structured notices covering unsupported languages, parser errors, skipped files, and resource limit cutoffs.

2. **Modular Adapter Architecture & Multi-Adapter Support**:
   - Pluggable discovery adapters registered with `TopologyAdapterRegistry`.
   - **Multi-Adapter Dispatch**: Multiple adapters can evaluate a single file (e.g. a Python source file containing both FastAPI routes and Kafka message publishers).
   - Strict category separation: `api` (FastAPI, Flask, Express, Gin, Axum, Actix, gRPC), `messaging` (Kafka, RabbitMQ, Redis), `infrastructure` (Docker Compose, Kubernetes).

3. **Database Intelligence & Data Flow Architecture**:
   - Database intelligence is a first-class citizen alongside API and messaging contracts.
   - **Four Levels of Discovery**:
     - *Level 1: Service-to-Database*: Discover database engines and connection targets (PostgreSQL, MySQL, SQLite, MongoDB, Redis).
     - *Level 2: Tables & Collections*: Discover tables, document collections, ORM declarations, and models.
     - *Level 3: Relational Structure*: Discover primary keys, foreign keys (`foreign_key_to`), join dependencies (`joins_with`), and migration steps (`migrates`).
     - *Level 4: Code-to-Data Dependencies*: Trace endpoints, functions, and queries that read (`reads_from`) or mutate (`writes_to`) data structures.
   - Dedicated `data` adapter package: `mcp_server/topology/adapters/data/` (`sql_schema.py`, `python_orm.py`, `database_config.py`).
   - Discovery Modes:
     - **Static Discovery (Default)**: Parses SQL files, ORM classes, migration directories, and configuration strings without credentials or network calls.
     - **Live Schema Introspection (Future Extension)**: Read-only live connection inspection governed by strict credential safety invariants.

4. **Performance & Resource Bounds**:
   - **Read Once, Parse Once**: All matching adapters share the `ScanContext` text and cached Python AST.
   - **Selective Execution**: Adapters are pre-filtered by language and file extension.
   - **Global Resource Limits**:
     - `MAX_FILES = 10_000` files per traversal.
     - `MAX_FILE_BYTES = 1_000_000` (1 MB) per individual file.
     - `MAX_TOTAL_BYTES = 50_000_000` (50 MB) global budget across all scanned files.

5. **Three Execution Modes & Incremental Scanning**:
   - `full`: Complete repository scan with full AST/regex parsing.
   - `incremental`: Only re-analyzes files whose size or mtime has changed, reusing cached entity sets and reconciling global relationships in milliseconds.
   - `cached`: Immediate retrieval of previously computed topology (<10 ms).

6. **Explicit Language Detection & Graceful Unknown Reporting**:
   - Tracks `discovered_files`, `analyzed_files`, `unsupported_files`, `partial_files`, `failed_files`, `skipped_files`.
   - Detects unsupported polyglot languages (Java, C#, Kotlin, PHP, Ruby) and surfaces informative diagnostics so operators know why certain services or endpoints were omitted.

7. **Backward Compatibility**:
   - `mcp_server/topology_scanner.py` is maintained as a transparent facade delegating to `mcp_server/topology/engine.py`.
   - Retains existing signatures (`scan_service_topology`, `query_api_contracts`, `trace_service_dependencies`, `dumps_compact`) and returns legacy keys alongside modern normalized fields.

---

## 3. Revised Pi Lite Topology Roadmap

| Phase | Milestone & Capability | Status |
|---|---|:---:|
| **Phase 1** | Unrefined scanner baseline capture and fixture suite | **Completed** |
| **Phase 2** | Path traversal boundary safety, relative exclusions, Python AST visits | **Completed** |
| **Phase 3** | Traversal and safety validation (symlink safety, YAML edge-cases, byte budgets) | **Completed** |
| **Phase 4** | Universal models, relationships, adapter registry, and database intelligence foundation | **Active** |
| **Phase 5** | Language, framework, and database adapter expansion (Java, Go, JS/TS ORMs) | Planned |
| **Phase 6** | CBM/SQLite substrate integration and database dependency mapping | Planned |
| **Phase 7** | Cross-service and database blast-radius impact analysis | Planned |
| **Phase 8** | Optional read-only live database schema introspection | Planned |

---

## 4. Performance Targets

| Scenario | Maximum Latency Target |
|---|---|
| Small repository (≤ 500 files) | < 500 ms |
| Medium repository (≤ 2,000 files) | < 2.0 s |
| Large repository (≤ 10,000 files) | < 10.0 s |
| Incremental scan | < 200 ms |
| Cached topology query | < 10 ms |

---

## 4. Consequences

- **Positive**: Full polyglot topology discovery available directly within Pi Lite without compilation toolchains or external RPC sidecars.
- **Positive**: Extensible for community adapters (e.g. Spring Boot, Rails, ASP.NET) by registering an adapter without modifying core engine logic.
- **Positive**: Rapid incremental re-scans when agents modify individual files during pair programming sessions.
- **Governance**: Production release gates must verify Python edge topology test suites (`tests/test_topology_scanner.py`) rather than obsolete Cargo workspaces.
