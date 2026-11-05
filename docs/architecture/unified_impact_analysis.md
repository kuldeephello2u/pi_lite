# Unified Impact Analysis & Project Intelligence Specification

- **Status**: Implemented / Certified (Phase 7 Final Release)
- **Date**: 2026-11-06
- **Subsystem**: Pi Lite Unified Impact Engine (`mcp_server/impact/`)
- **Version**: Phase 7 Certified

---

## 1. Executive Summary & Objective

In modern distributed microservice and modular architectures, changing a single line of code—whether a function signature, a database column, or an API contract—frequently ripples across multiple architectural layers:

1. **Code Layer**: AST symbol callers, callee chains, and unit/integration tests.
2. **API Contract Layer**: Exposed HTTP/REST routes, gRPC Proto definitions, and WebSocket handlers.
3. **Service Layer**: Deployable microservice boundaries, service-to-service communication flows, and container definitions.
4. **Data Layer**: ORM models, database tables, read/write query callsites, and foreign key relationships.
5. **Documentation Layer**: Architecture specifications, API documentation, onboarding playbooks, and runbooks.

Previously, assessing impact required running disconnected tools (`analyze_impact` for code ASTs, `scan_topology` for HTTP/RPC routes, and `postflight_batch` for documentation sync). **Unified Impact Analysis** integrates these disparate intelligence streams into a single deterministic query engine: `analyze_unified_impact`.

---

## 2. Multi-Provider Architecture

The Unified Impact Engine employs a decoupled provider pattern governed by a central coordinator:

```
                          ┌─────────────────────────────┐
                          │    UnifiedImpactEngine      │
                          │   (Orchestrator & Graph)    │
                          └──────────────┬──────────────┘
                                         │
        ┌──────────────────┬─────────────┴────────────┬──────────────────┐
        ▼                  ▼                          ▼                  ▼
┌──────────────┐   ┌──────────────┐           ┌──────────────┐   ┌──────────────┐
│  CodeImpact  │   │TopologyImpact│           │DatabaseImpact│   │ Documentation│
│   Provider   │   │   Provider   │           │   Provider   │   │ImpactProvider│
├──────────────┤   ├──────────────┤           ├──────────────┤   ├──────────────┤
│  CBM SQLite  │   │  Universal   │           │  ORM Models  │   │   doc_sync   │
│  Symbol AST  │   │TopologyEngine│           │ DDL & Tables │   │  Checklists  │
└──────────────┘   └──────────────┘           └──────────────┘   └──────────────┘
```

### Provider Responsibilities

| Provider | Data Source | Discovered Entities & Impacted Scope | Traversal Direction |
|---|---|---|---|
| **CodeImpactProvider** | CBM / SQLite Graph DB | Caller functions, calling classes, dependent modules, unit tests | Inbound callers (upstream blast radius) |
| **TopologyImpactProvider** | Universal Topology Engine Snapshot | Exposed HTTP endpoints, gRPC RPCs, broker topics, parent service identity | Code file/symbol -> Exposed API & Service |
| **DatabaseImpactProvider** | Topology Database Adapters | ORM entities, tables, schemas, read/write query callsites, foreign keys | Code reference -> Table & Data dependencies |
| **DocumentationImpactProvider** | `doc_sync` Rule Catalog | Affected architecture specs, API docs, system guides, sync checklist | Changed files -> Documentation sync requirements |

---

## 3. Cross-Layer Traversal Rules

The Unified Impact Engine traverses relationships across layers according to deterministic invariants:

```
[Target Code Symbol / File]
          │
          ├───────► (Calls / Imported By) ───────► [Downstream Code & Tests]
          │
          ├───────► (Exposed By) ───────────────► [HTTP Route / Proto RPC]
          │                                                 │
          │                                                 ▼
          │                                       [Microservice Boundary]
          │                                                 │
          ├───────► (Reads / Writes / Maps)                 ▼
          │                  │                    [Deployable Container]
          │                  ▼
          │        [Database Table / Model]
          │                  │
          │                  ▼
          │        [Foreign Key Relations]
          │
          └───────► (Documented In) ─────────────► [Architecture / API Specs]
```

### Traversal Invariants
1. **Bounded Graph Depth**: Traversal depth is strictly bounded by `max_depth` (default: 3 hops) to prevent unbounded recursion in cycles.
2. **Cycle Neutralization**: All entity traversal tracks visited IDs (`visited_ids: set[str]`), immediately terminating circular dependencies.
3. **Execution Budget**: Queries adhere to hard wall-clock latency limits (sub-200ms target for warm caches).

---

## 4. Entity Confidence Tiers & Uncertainty Preservation

A foundational rule of Pi Lite is **honesty over synthesis**: the system must never synthesize false code dependencies or convert heuristic matches into confirmed facts.

Every impacted entity and relationship is labeled with an explicit **confidence score** ($0.0 \dots 1.0$) and a **confidence tier**:

| Confidence Tier | Score | Meaning & Evidence Basis |
|---|:---:|---|
| `confirmed_direct` | `1.0` | Direct syntactic proof: exact AST caller/callee link, explicit HTTP route decorator (`@app.get`), or direct ORM `__tablename__` binding. |
| `confirmed_transitive` | `0.85` | Indirect AST proof: downstream transitive caller within a verified import hierarchy. |
| `probable_component` | `0.75` | Structural convention: service or component resolved from canonical directory structure (e.g. `services/<name>/`, `packages/<name>/`). |
| `inferred_contract` | `0.50` | Pattern or string inference: API route path or message topic name heuristic without direct AST declaration. |
| `unresolved` | `0.20` | Root scripts or non-standard paths lacking clear module or service boundaries. |

> [!IMPORTANT]
> **Preservation of Uncertainty Invariant**:
> If an impact is discovered via heuristic pattern matching (e.g. `inferred_contract`), downstream reporting must preserve this tier. It must never be promoted to `confirmed_direct`.

---

## 5. Unified Impact Report Schema

The unified report returned by `analyze_unified_impact` is structured as follows:

```json
{
  "target_files": ["services/payment/handlers.py"],
  "target_symbols": ["process_charge"],
  "summary": "Unified impact analysis for process_charge: 1 service, 2 HTTP routes, 1 database table, 1 documentation item affected.",
  "risk_score": 0.65,
  "risk_level": "medium",
  "impacted_services": [
    {
      "id": "service:payment",
      "name": "payment",
      "entity_type": "service",
      "confidence": 1.0,
      "tier": "confirmed_service",
      "deployable": true,
      "reason": "Encloses target file services/payment/handlers.py"
    }
  ],
  "impacted_routes": [
    {
      "id": "http_route:POST:/api/v1/charges",
      "method": "POST",
      "path": "/api/v1/charges",
      "service": "payment",
      "confidence": 1.0,
      "tier": "confirmed_direct",
      "framework": "fastapi",
      "file": "services/payment/handlers.py",
      "line": 45
    }
  ],
  "impacted_databases": [
    {
      "id": "database_table:payment_transactions",
      "table_name": "payment_transactions",
      "database": "sales_db",
      "engine": "postgresql",
      "relationship": "writes_to",
      "confidence": 1.0,
      "tier": "confirmed_direct",
      "model_class": "PaymentTransaction",
      "inference_method": "explicit_orm_declaration"
    }
  ],
  "impacted_code": {
    "symbols_analyzed": ["process_charge"],
    "direct_callers": ["checkout_view", "retry_charge_job"],
    "tests_affected": ["tests/test_payment.py::test_process_charge"]
  },
  "impacted_docs": [
    {
      "doc_path": "docs/architecture/payment_flow.md",
      "status": "needs_update",
      "priority": "mandatory",
      "reason": "Payment service handlers modified"
    }
  ],
  "graph_edges": [
    {
      "source": "symbol:process_charge",
      "target": "http_route:POST:/api/v1/charges",
      "relationship": "exposes",
      "confidence": 1.0
    },
    {
      "source": "symbol:process_charge",
      "target": "database_table:payment_transactions",
      "relationship": "writes_to",
      "confidence": 1.0
    }
  ],
  "warnings": [],
  "metrics": {
    "duration_ms": 18.4,
    "providers_executed": ["code", "topology", "database", "documentation"]
  }
}
```

---

## 6. Backward Compatibility & Extension Model

1. **Existing Tools Unchanged**:
   - `analyze_impact` continues to provide AST-level blast radius for existing workflows and automated agents.
   - `scan_topology` continues to expose raw architectural entity inventories.
   - `postflight_batch` continues to run repository release gates.
2. **New Dedicated MCP Tool**:
   - `analyze_unified_impact(files, symbols, max_depth, include_docs, include_db, include_topology, workspace)` provides the consolidated cross-layer X-ray view.
3. **Pluggable Architecture**:
   - Additional providers (e.g. `K8sDeploymentImpactProvider`, `OpenAPIContractImpactProvider`) can be registered into `UnifiedImpactEngine` without modifying existing query contracts.

---

## 7. Inference Method Provenance & Evidentiary Integrity

To provide complete auditability for AI agents and human operators, every database entity and relationship carries an explicit `inference_method` provenance tag:

- `explicit_orm_declaration`: Extracted from explicit class attribute declarations (e.g. SQLAlchemy `__tablename__ = "orders"` or Django `class Meta: db_table = "orders"`). Assigned `confirmed_direct` tier with confidence `1.0`.
- `direct_schema_evidence`: Extracted from SQL DDL migrations or raw schema files (`CREATE TABLE orders (...)`). Assigned `confirmed_direct` tier with confidence `1.0`.
- `query_callsite`: Discovered in AST queries (e.g. `session.query(Order)` or `db.table("orders")`). Assigned `confirmed_direct` tier with confidence `0.90`.
- `naming_heuristic`: Inferred via pluralization or case normalization heuristics (e.g. `PaymentTransaction` -> `payment_transactions`). Assigned `inferred_contract` tier with degraded confidence `0.50` and never promoted to confirmed facts.

---

## 8. Resource Budgets & Dual Latency Benchmark Profiles

### A. Strict Traversal & Budget Policies
1. **Target Retention Guarantee**: Target entities (`hop_distance == 0`) are guaranteed retention under all resource budget limits.
2. **Direct Dependency Prioritization**: Direct dependencies (`hop_distance == 1`) are retained next, ordered deterministically by severity rank and confidence score.
3. **Budget Truncation Warnings**:
   - If direct dependencies exceed `max_entities`, the budget is strictly capped and the engine emits `DIRECT_DEPENDENCIES_TRUNCATED` with exact entity counts.
   - Edge traversal limits (`max_edges`) operate independently from entity budgets, retaining edges between preserved nodes and emitting `EDGES_BUDGET_EXCEEDED` when capped.

### B. Dual Latency Benchmark Standards
Automated benchmarks (`scripts/benchmark_unified_impact.py`) evaluate performance under two complementary conditions across 100 warm iterations:

1. **Steady-State Latency (Controlled Garbage Collection)**:
   Measures pure computational algorithm throughput with cyclic memory pressure flushed via `gc.collect()` before execution:
   - p50: ~7.68 ms
   - p95: ~7.90 ms
   - p99: ~8.26 ms (Target: < 10 ms)

2. **Operational Latency (Active Python Generational GC)**:
   Measures real-world agent operating conditions with background generational GC enabled:
   - p50: ~7.53 ms
   - p95: ~8.32 ms
   - p99: ~11.83 ms (Target: < 20 ms)

