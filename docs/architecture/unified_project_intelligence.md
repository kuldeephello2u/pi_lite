# Architecture Decision Record: Open-Source Architecture Synthesis for Unified Project Intelligence

- **Status**: Accepted
- **Date**: 2026-11-05
- **Deciders**: Pi Lite Architecture Team
- **Context**: Strategic open-source landscape evaluation (Nx, Backstage, SCIP, Tree-sitter, DataHub, DocGuard, autodocs, GitHub Agentic Workflows).

---

## 1. Executive Summary

Pi Lite's strategic objective is to serve as an **intelligent, language-independent engineering assistant** that understands a software repository's source code, services, APIs, databases, infrastructure deployments, and documentation—and keeps that understanding continuously synchronized as the codebase evolves.

Rather than reinventing established patterns or introducing heavy external runtime dependencies, Pi Lite adopts the proven architectural designs of leading open-source systems while preserving its lightweight, in-process Clean Benchmark (CBM) / SQLite substrate.

---

## 2. Landscape Analysis & Architectural Synthesis

| Project | Architectural Domain | Key Ideas Evaluated | Pi Lite Decision |
|---|---|---|---|
| **Nx** | Project Graphs & Workspaces | Plugin-based discovery, multi-adapter contributions, incremental graph recomputation, dependency hash invalidation | **Adopt Pattern**: Modular adapter registry (`TopologyAdapterRegistry`), multi-adapter per-file dispatch, and file-level `IncrementalTopologyCache`. |
| **Backstage** | Service Catalog & Entity Modeling | Tripartite entity model: `Component` (services), `API` (routes/RPCs), `Resource` (databases, topics); explicit directional relationships | **Adopt Vocabulary**: Canonical `NormalizedEntity` types (`service`, `http_route`, `proto_rpc`, `database`, `message_topic`) and standardized relationship vocabulary (`exposes`, `consumes_from`, `connects_to`). |
| **SCIP** | Language Indexing Protocols | Language-agnostic code intelligence interchange format, decoupling parsers from graph consumption | **Investigate for Future Ingestion**: Design normalized models to enable future SCIP index ingestion alongside native CBM AST indexes. |
| **Tree-sitter** | Multi-Language Parsing | Incremental concrete syntax tree parsing, resilient error tolerance, multi-language grammars | **Investigate as Optional Backend**: Future Phase 5 parsing engine to replace complex regex patterns while preserving single-read / single-parse caching. |
| **DataHub** | Metadata Graphs & Lineage | Entity metadata graph, column-level lineage, code-to-data dependencies (`reads_from`, `writes_to`, `foreign_key_to`) | **Adopt Lineage Model**: 4 levels of database discovery (Connections, Tables, Foreign Keys, Code Access); **Reject Runtime Footprint**: Do NOT import DataHub's heavy distributed infrastructure (Docker, Kafka, Elasticsearch). |
| **DocGuard** | Documentation Drift Governance | Separation of mechanical vs. semantic verification, drift detection gates, CI pre-commit enforcement | **Adopt Workflow**: Mechanical consistency checks (`DocumentationConsistencyValidator`), drift checklists, and human/agent reviewable documentation updates. |
| **autodocs** | Code-to-Doc Drift Proposals | Code change-to-doc mapping, factual verification against source code, automated reviewable PR drafts | **Adopt Workflow**: Package/module impact mapping (`DocumentationImpactDetector`) and factual verification against test suites. |
| **GitHub Agentic Workflows** | Intent-Driven Automation | Declarative Markdown workflows, read-only default sandboxing, validated outputs | **Adopt Safety Model**: Bounded, read-only inspection by default; zero autonomous mutation without human approval. |

---

## 3. What Pi Lite Adopts vs. What Pi Lite Rejects

### A. What Pi Lite Adopts (Architectural Patterns & Vocabulary)
1. **Unified Graph Entity-Relationship Model (Backstage + DataHub)**:
   - Unified graph spanning `code`, `services`, `apis`, `databases`, `deployments`, and `documentation`.
   - Clear directional edges: `calls`, `publishes_to`, `consumes_from`, `exposes`, `runs`, `connects_to`, `reads_from`, `writes_to`, `maps_to`, `foreign_key_to`.
2. **Incremental Invalidation & Single-Read Context (Nx)**:
   - Incremental execution mode that evaluates only modified files (tracked by file size, `mtime`, and content hashes).
   - `ScanContext` sharing content and syntax trees across all matching adapters (Read Once, Parse Once).
3. **Documentation Drift Gates & Quality Checklists (DocGuard + autodocs)**:
   - `DocumentationImpactDetector`: Maps code changes to affected architecture specs, onboarding guides, and user manuals.
   - Mechanical validation: Broken link resolution, tool registration synchronization, and docstring consistency.

### B. What Pi Lite Implements Independently
1. **Lightweight In-Process Engine**:
   - Zero compilation or external JVM/Node.js dependencies for core Python execution.
   - SQLite-backed CBM graph substrate providing sub-5ms query latency.
2. **Deterministic MCP Edge Layer**:
   - Traversal bounds (`MAX_FILES = 10_000`, `MAX_FILE_BYTES = 1 MB`, `MAX_TOTAL_BYTES = 50 MB`).
   - Workspace boundary symlink confinement preventing external file leakage.
3. **Static Database Intelligence**:
   - In-process SQL DDL and ORM AST parsing (SQLAlchemy, SQLModel, Django) operating without database credentials or live connections.

### C. What Pi Lite Rejects (Do Not Adopt)
1. **Monolithic Distributed Dependencies**:
   - Reject DataHub’s and Backstage’s heavy server backends (PostgreSQL, Elasticsearch, Kafka, Docker-in-Docker requirements). Pi Lite must run cleanly in local IDE agent sandboxes.
2. **Silent Autonomous Documentation Rewriting**:
   - Reject tools that silently rewrite documentation without review. Pi Lite provides structured checklists and draft proposals for developer/agent verification.
3. **Fragile Regex-Only Long-Term Architecture**:
   - Avoid unbounded regular expressions for complex language parsing; migrate toward robust AST visitors and Tree-sitter backends in Phase 5.

---

## 4. The Three Strategic Pillars

```
                     ┌──────────────────────────────────────────────┐
                     │    Unified Project Intelligence Graph        │
                     │  (Code · Services · APIs · Data · Deploy)    │
                     └──────────────────────┬───────────────────────┘
                                            │
         ┌──────────────────────────────────┼─────────────────────────────────┐
         ▼                                  ▼                                 ▼
┌──────────────────┐               ┌──────────────────┐              ┌──────────────────┐
│    Pillar 1      │               │     Pillar 2     │              │     Pillar 3     │
│ Universal Model  │               │   Incremental    │              │ Self-Maintaining │
│ (Backstage +     │               │   Intelligence   │              │  Documentation   │
│   DataHub)       │               │      (Nx)        │              │(DocGuard/autodocs│
└──────────────────┘               └──────────────────┘              └──────────────────┘
```

### Pillar 1: Universal Project Intelligence
- **Scope**: Understand any supported project's complete architecture across code, API contracts, message brokers, databases, and deployment orchestrations.
- **Goal**: Enable cross-cutting queries like: *"Which API routes, database tables, and downstream microservices are affected if this payment method changes?"*

### Pillar 2: Incremental Intelligence
- **Scope**: Sub-200ms recomputation on file edits.
- **Goal**: Re-analyze only the delta of changed files and refresh affected graph relationships, making continuous architectural intelligence practical during interactive pair programming.

### Pillar 3: Self-Maintaining Documentation Workflow
- **Scope**: Continuous synchronization between implementation and documentation.
- **Goal**: Detect documentation drift as code is modified, generate synchronization checklists, verify factual consistency against tests and ASTs, and prepare reviewable updates before merge gates.

---

## 5. Architectural Alignment with Roadmaps

- **Phase 4 (Active)**: Universal models, relationships, adapter registry, database intelligence foundation, and documentation impact engine.
- **Phase 5 (Next)**: Language & framework adapter expansion (Java Spring Boot, Go GORM/Gin, JS/TS Prisma/Express), Tree-sitter parsing evaluation.
- **Phase 6**: CBM/SQLite integration binding topology graph entities into the persistent SQLite property graph.
- **Phase 7**: Cross-service and database blast-radius impact analysis across all graph domains.
- **Phase 8**: Optional read-only live database schema introspection with credential isolation.
