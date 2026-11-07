# Phase 9A Architecture Design: Semantic Intelligence & Cognition Layer

**Status**: PROPOSED ARCHITECTURAL SPECIFICATION (Design Only)  
**Target Milestone**: Phase 9A  
**Dependencies**: Phase 8C Release Closure (`5338d60`, `7c81241` on `main`)  
**Scope**: Zero-Substrate Semantic Extension over SQLite Topology & CBM Indexer  

---

## Executive Summary

Phase 8 established deterministic repository intelligence for coding agents, combining static AST indexing (CBM), SQLite-backed microservice topology graphs, and automated in-process telemetry. While Phase 8 successfully answers **structural questions** (*"what calls what"* and *"what files import this symbol"*), it operates at a syntactic level.

Autonomous coding agents frequently encounter friction because structural graphs cannot explain:
1. **Semantic Intent & Domain Boundaries**: Is a symbol a domain entity (`ListingItem`), an infrastructure adapter (`S3Client`), or a commercial governance rule (`RegulatoryBackupPolicy`)?
2. **Relationship Trust & Provenance**: Was a cross-service dependency proven by static typing, observed in runtime telemetry, or merely guessed by string heuristic?
3. **Completeness & Blind Spots**: Did an impact analysis capture 100% of callsites, or did dynamic reflection (`getattr()`, factory dispatch) hide downstream dependents?

Phase 9A introduces the **Semantic Intelligence Layer** without adding new database engines (e.g. Neo4j, vector databases) or secondary agent runtimes. It builds strictly as an **additive semantic overlay** atop Pi Lite's existing SQLite substrate.

```mermaid
flowchart TD
    subgraph L1["Phase 8: Structural Substrate"]
        AST["CBM Rust AST Indexer"] --> SQLite["SQLite Topology Store (nodes, edges)"]
        TestRunner["Automated Pytest Runner"] --> TelemetryDB["telemetry_events.db"]
    end

    subgraph L2["Phase 9A: Semantic Intelligence Overlay"]
        SQLite --> SemEntities["semantic_entities (Domain, Boundary, Contract, Policy)"]
        SQLite --> SemRelations["semantic_relations (PRODUCES, CONSUMES, GOVERNS)"]
        SemRelations --> Provenance["Provenance Ledger (Levels 0-3: Heuristic -> Attested)"]
        CoverageEngine["Answerability & Coverage Engine"] --> SemRelations
    end

    subgraph L3["Agent MCP Consumption"]
        Provenance --> MCP["FastMCP Tool Surface (analyze_impact, trace_service_flow)"]
        CoverageEngine --> MCP
        MCP --> Agent["Autonomous Coding Agent (DEV / LISTING)"]
    end
```

---

## 1. Core Architectural Invariants

Phase 9A is governed by six immutable engineering invariants:

1. **Zero External Database Invariant**:
   - The semantic layer must execute entirely inside Pi Lite's existing embedded SQLite infrastructure. No Redis graph, Neo4j, Milvus, or external vector daemon may be introduced.
2. **Strict Additive Schema (Zero Breaking Changes)**:
   - Existing tables (`nodes`, `edges`, `files`, `symbols`) and existing FastMCP tool signatures must remain 100% backward-compatible. Semantic features enrich existing JSON envelopes via optional metadata fields.
3. **Fail-Closed Graceful Degradation**:
   - If semantic tables are unpopulated or uninitialized, all MCP tools must automatically fall back to Phase 8 structural topology while returning `answerability: "PARTIAL_STRUCTURAL_ONLY"`.
4. **Explicit Provenance Attribution**:
   - Every relationship in the semantic graph must carry an explicit verification level (Levels 0 through 3). The engine must never present an unverified heuristic inference as a verified fact.
5. **Deterministic Latency & Memory Budgets**:
   - 95th percentile query latency for semantic lookups must not exceed **5.0 ms**. Additional resident memory overhead must remain below **25 MB**.
6. **Pure Read-Only FastMCP Execution**:
   - Semantic queries executed by agents during DEV or REVIEW modes are strictly non-mutating (`SELECT` statements only).

---

## 2. Semantic Entity Model

The semantic model maps syntactic code structures to domain concepts across multi-repository workspaces.

```mermaid
classDiagram
    class SemanticEntity {
        +String entity_id
        +String name
        +EntityType type
        +String repository
        +String file_path
        +String symbol_id
        +String schema_hash
    }
    class SemanticRelation {
        +String relation_id
        +String source_entity_id
        +String target_entity_id
        +RelationType type
        +ProvenanceLevel provenance_level
        +Float confidence
    }
    class ProvenanceRecord {
        +String provenance_id
        +String relation_id
        +VerifierType verifier
        +String source_locator
        +String attestation_signature
    }

    SemanticEntity "1" --> "*" SemanticRelation : source
    SemanticEntity "1" --> "*" SemanticRelation : target
    SemanticRelation "1" --> "1" ProvenanceRecord : attested_by
```

### 2.1 Entity Taxonomy (`EntityType`)

| Entity Type | Description | Code Mapping Example |
|---|---|---|
| `DOMAIN_ENTITY` | Core business object or state aggregate | `ListingItem`, `TariffClassification`, `PriceTier` |
| `SERVICE_BOUNDARY` | Formal isolation boundary of a service or daemon | `ListingEngineDaemon`, `AmazonSPAPIService` |
| `EVENT_CONTRACT` | Asynchronous pub/sub topic or event schema | Kafka/Redis topic `orders.v1.created`, `EventPayload` |
| `DATA_CONTRACT` | Shared wire schema or database migration contract | Pydantic model, JSONSchema, Protobuf, Alembic revision |
| `POLICY_RULE` | Architectural or regulatory governance invariant | `PreMutationBackupRequired`, `AttestedHSNRequired` |
| `API_ENDPOINT` | Synchronous external or internal RPC endpoint | `/api/v2/catalog/items`, `submit_listing_bundle` |

### 2.2 Relational Taxonomy (`RelationType`)

| Relation Type | Semantic Meaning | Validation Requirement |
|---|---|---|
| `PRODUCES` | Service/module emits an event or produces a data contract | Checked via publisher calls or response type |
| `CONSUMES` | Service/module listens to an event or consumes an API | Checked via consumer handler or RPC client |
| `GOVERNS` | Policy rule enforces invariant over a domain mutation | Checked via assertion, decorator, or release gate |
| `MUTATES` | Operation alters persistent state or external systems | Checked via write/update SQL or external live API call |
| `VALIDATES` | Function certifies structural/regulatory correctness | Checked via schema validator or signing hook |

### 2.3 SQLite Storage Schema

```sql
-- Semantic Entities
CREATE TABLE IF NOT EXISTS semantic_entities (
    entity_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    entity_type TEXT NOT NULL CHECK(entity_type IN (
        'DOMAIN_ENTITY', 'SERVICE_BOUNDARY', 'EVENT_CONTRACT',
        'DATA_CONTRACT', 'POLICY_RULE', 'API_ENDPOINT'
    )),
    repository TEXT NOT NULL,
    file_path TEXT NOT NULL,
    symbol_id TEXT,
    schema_hash TEXT,
    metadata_json TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_semantic_entities_name ON semantic_entities(name);
CREATE INDEX IF NOT EXISTS idx_semantic_entities_type ON semantic_entities(entity_type);
CREATE INDEX IF NOT EXISTS idx_semantic_entities_repo ON semantic_entities(repository, file_path);

-- Semantic Relationships with Provenance
CREATE TABLE IF NOT EXISTS semantic_relations (
    relation_id TEXT PRIMARY KEY,
    source_entity_id TEXT NOT NULL REFERENCES semantic_entities(entity_id),
    target_entity_id TEXT NOT NULL REFERENCES semantic_entities(entity_id),
    relation_type TEXT NOT NULL CHECK(relation_type IN (
        'PRODUCES', 'CONSUMES', 'GOVERNS', 'MUTATES', 'VALIDATES', 'DEPENDS_ON'
    )),
    provenance_level INTEGER NOT NULL CHECK(provenance_level BETWEEN 0 AND 3),
    confidence REAL NOT NULL CHECK(confidence BETWEEN 0.0 AND 1.0),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_semantic_relations_source ON semantic_relations(source_entity_id, relation_type);
CREATE INDEX IF NOT EXISTS idx_semantic_relations_target ON semantic_relations(target_entity_id, relation_type);

-- Provenance & Cryptographic Attestation Records
CREATE TABLE IF NOT EXISTS semantic_provenance (
    provenance_id TEXT PRIMARY KEY,
    relation_id TEXT NOT NULL REFERENCES semantic_relations(relation_id),
    verifier_type TEXT NOT NULL CHECK(verifier_type IN (
        'AST_HEURISTIC', 'STATIC_TYPE_ANALYSIS', 'RUNTIME_TRACE', 'CRYPTOGRAPHIC_SIGNATURE'
    )),
    source_locator TEXT NOT NULL,
    evidence_hash TEXT NOT NULL,
    attestation_signature TEXT,
    attested_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_provenance_relation ON semantic_provenance(relation_id);
```

---

## 3. Provenance & Relationship Verification Hierarchy

To eliminate hallucinations and unwarranted assumptions in agent reasoning, all graph edges carry an attested verification tier:

```mermaid
flowchart LR
    L0["Level 0: UNVERIFIED_HEURISTIC\nConfidence: 0.1 - 0.5\nSource: Regex, String matching"]
    L1["Level 1: CODE_STATIC_VERIFIED\nConfidence: 0.7 - 0.9\nSource: AST, Imports, Type Signatures"]
    L2["Level 2: RUNTIME_TRACED\nConfidence: 0.9 - 0.98\nSource: Tests, RPC probes, Telemetry"]
    L3["Level 3: CRYPTOGRAPHICALLY_ATTESTED\nConfidence: 1.0\nSource: SSH/GPG Signature, Signed Manifest"]

    L0 -->|Type Resolution| L1
    L1 -->|Test / Telemetry Execution| L2
    L2 -->|Operator / Release Signing| L3
```

### Tier Definitions

1. **Level 0: `UNVERIFIED_HEURISTIC`** ($C \in [0.1, 0.5]$):
   - **Generation**: Extracted via name conventions, comments, or unanchored string literals (e.g. matching `"orders"` in a string to an `EventContract`).
   - **Agent Protocol**: Agents must treat this as a hint. It carries an explicit caveat: *"Heuristic match only; callee not guaranteed to exist."*
2. **Level 1: `CODE_STATIC_VERIFIED`** ($C \in [0.7, 0.9]$):
   - **Generation**: Verified by deterministic AST symbol resolution, explicit Python/Rust import graphs, or type checker annotations (`mypy`, `pyright`, `rustc`).
   - **Agent Protocol**: Agents can rely on the connection existing in static code, but cannot verify dynamic runtime activation without tests.
3. **Level 2: `RUNTIME_TRACED`** ($C \in [0.9, 0.98]$):
   - **Generation**: Captured by executing test suites (`tests_run`), RPC probes, or socket telemetry traces where execution exercised the exact edge.
   - **Agent Protocol**: Verified runtime path. High confidence for refactoring and impact analysis.
4. **Level 3: `CRYPTOGRAPHICALLY_ATTESTED`** ($C = 1.0$):
   - **Generation**: Backed by a verified SSH/GPG signature or cryptographic release manifest (e.g. `attestation_signature` in `hsn_registry.json`).
   - **Agent Protocol**: Non-repudiable truth. Policy rules and commercial boundaries require Level 3 verification before live mutations.

---

## 4. Impact Coverage & Answerability Engine

A major failure mode in autonomous coding is **silent incomplete discovery**: an agent runs an impact analysis, assumes the 2 returned files represent the entire universe, and inadvertently breaks 3 downstream microservices that used dynamic dispatch or untyped events.

Phase 9A addresses this by wrapping impact queries in an **Answerability Envelope**:

```json
{
  "query": "analyze_impact: catalog/category/hsn_registry.py",
  "status": "success",
  "answerability": "PARTIAL_DYNAMIC_GAP",
  "coverage_score": 0.88,
  "nodes_analyzed": 42,
  "known_blindspots": [
    {
      "type": "DYNAMIC_REFLECTION",
      "callsite": "catalog/importers/factory.py:42",
      "expression": "getattr(module, f'{cls_name}Importer')",
      "impact": "Dynamic importer resolution could not be statically enumerated; manual inspection required"
    }
  ],
  "provenance_distribution": {
    "level_3_attested": 2,
    "level_2_runtime": 16,
    "level_1_static": 12,
    "level_0_heuristic": 3
  },
  "impacted_entities": [
    {
      "entity_id": "ent_tariff_classification",
      "name": "TariffClassification",
      "type": "DOMAIN_ENTITY",
      "relation": "MUTATES",
      "provenance": 3
    }
  ]
}
```

### Answerability Classification Rules

* `COMPLETE`: 100% of traversed graph edges are Level 1 or higher, and zero dynamic callsites (`getattr`, `eval`, untyped RPC dispatch) intercept the traversed paths.
* `PARTIAL_DYNAMIC_GAP`: Traversals encountered dynamic dispatch callsites or untyped boundaries. The agent is explicitly alerted to the exact lines where human or test inspection is required.
* `UNANSWERABLE`: Target symbol or file has no indexed static relationships and resides outside monitored workspace topologies.

---

## 5. Backward Compatibility & Surface Integration

### 5.1 CBM Substrate & FastMCP Compatibility
- **Zero Disruptions to Phase 8**:
  - The compiled Rust CBM binary continues generating `.pi_lite/snapshot.bin`.
  - The existing 20 FastMCP tools (`analyze_impact`, `scan_topology`, `trace_service_flow`, etc.) preserve their exact existing parameter contracts.
- **Envelope Enrichment**:
  - Existing tool outputs receive optional additive keys: `answerability`, `coverage_score`, and `provenance_distribution` inside the `insight` or `meta` envelope.
- **Dedicated Semantic Inspection Tools**:
  Phase 9A introduces 3 focused, read-only tools to the MCP surface:
  1. `get_semantic_entity(name_or_id: str)`: Inspects domain entity bindings, associated contracts, and policies.
  2. `check_semantic_coverage(file_or_symbol: str)`: Evaluates answerability and surfaces dynamic reflection blind spots.
  3. `trace_semantic_flow(source_entity: str, target_entity: str)`: Traces end-to-end paths across domain boundaries with provenance annotations.

---

## 6. Performance Budgets & Rollback Safeguards

### 6.1 Performance Envelope

| Metric | Target Budget | Enforcement Mechanism |
|---|---|---|
| **Semantic Query Latency ($p_{50}$)** | $\le 1.5\text{ ms}$ | SQLite covering indexes on `(source_entity_id, relation_type)` |
| **Semantic Query Latency ($p_{95}$)** | $\le 5.0\text{ ms}$ | Hard statement timeout (`busy_timeout_ms = 5000`) |
| **Indexing Overhead** | $\le 10\%$ increase | Incremental AST semantic enrichment during CBM indexing |
| **Memory Footprint** | $\le 25\text{ MB}$ additional RSS | SQLite page cache constrained to 8 MB; zero in-memory duplication |

### 6.2 Rollback & Degradation Safeguards
- **Feature Flag**: Controlled via environment variable `PI_LITE_SEMANTIC_ENABLED=true|false` (default: false in initial canary, enabling zero-risk incremental rollout).
- **Graceful Exception Fallback**: If SQLite encounters a missing table, syntax error, or lock contention in semantic tables, the engine catches the exception, logs a warning, and transparently returns Phase 8 structural results with `answerability: "FALLBACK_PHASE_8_STRUCTURAL"`.

---

## 7. Benchmark Criteria & Evaluation Framework

To demonstrate measurable improvement over the Phase 8 baseline, Phase 9A will be evaluated on the following empirical benchmark:

```mermaid
flowchart TD
    subgraph Suite["Phase 9A Benchmark Suite"]
        P8Tasks["Phase 8C Baseline Tasks\n(schema_migration, event_contract, endpoint_deprecation)"]
        S1["Task 1: Dynamic Dispatch Resolution\n(Dynamic plugin resolution unseen by static AST)"]
        S2["Task 2: Cross-Service Contract Drift\n(Detecting breaking payload delta across repos)"]
        S3["Task 3: Regulatory Policy Violation\n(Audit unbacked mutation paths before execution)"]
    end

    Suite --> Harness["Automated Evaluation Harness"]
    Harness --> Metrics["Measurable Differential"]
    Metrics --> F1["Impact Recall >= 90% (vs 64.4% AST)"]
    Metrics --> Blindspot["100% Blindspot Detection"]
    Metrics --> Latency["p95 Latency <= 5.0 ms"]
```

### Target Evaluation Metrics

1. **Pre-Edit Impact Recall on Dynamic Code**:
   - Baseline (Phase 8 AST): **64.4%**.
   - Target (Phase 9A Semantic): **$\ge 90.0\%$**.
2. **Blindspot Identification Accuracy**:
   - The engine must achieve **100% recall** in flagging dynamic reflection callsites (`getattr`, `importlib`) on traversed paths.
3. **Execution Latency Neutrality**:
   - Semantic query overhead must add $\le 2.0\text{ ms}$ to existing tool calls.
4. **Token Efficiency**:
   - By eliminating false-positive exploratory queries and identifying blind spots upfront, agents are projected to avoid 2–4 unnecessary investigative tool turns per complex task.

---

## 8. Phased Implementation Roadmap

1. **Phase 9A.1: SQLite Semantic Schema & Migrations**
   - Implement `mcp_server/semantic_schema.py` and SQLite migrations.
   - Establish table definitions, covering indexes, and WAL configuration.
2. **Phase 9A.2: Static Semantic Extractor & Entity Registry**
   - Implement AST entity parsers for Pydantic models, dataclasses, and API route decorators.
   - Populate `semantic_entities` and `semantic_relations` with Level 1 provenance.
3. **Phase 9A.3: Answerability & Blindspot Detection Engine**
   - Implement AST dynamic callsite detector (`getattr`, `importlib`, untyped kwargs).
   - Compute coverage scores and attach `answerability` envelopes to tool outputs.
4. **Phase 9A.4: Provenance Ledger & Attestation Integration**
   - Connect telemetry receipts from `telemetry_events.db` to promote Level 1 relations to Level 2.
   - Integrate SSH/GPG signature verification for Level 3 policy attestation.
5. **Phase 9A.5: Benchmark Evaluation & Empirical Validation**
   - Run the 6-task benchmark suite, measuring recall, precision, latency, and agent task completion.
