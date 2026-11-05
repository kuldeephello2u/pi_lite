# Phase 8: Operational Adoption & Multi-Repository Ground-Truth Evaluation

- **Status**: Active / Approved (Phase 8A Testbed & Evaluation Harness)
- **Subsystem**: Pi Lite Evaluation Suite (`scripts/evaluate_graph_accuracy.py`, `tests/fixtures/topology_evaluation/`)
- **Version**: Phase 8A v1.0
- **Date**: 2026-11-06

---

## 1. Executive Summary & Philosophy

With the successful certification and merge of Phase 7 (commit `e9d6208`), Pi Lite has integrated code ASTs, microservice topologies, database models, event brokers, and documentation synchronization into a unified project intelligence architecture.

The objective of **Phase 8** is **Operational Adoption & Multi-Repository Validation**. We shift from architectural feature expansion to empirical verification:
1. **Evidence over Assumption**: Rather than assuming static scanners work universally because unit tests pass on isolated fixtures, we evaluate Pi Lite against independently authored ground-truth manifests.
2. **Ground-Truth Independence**: Ground truth represents the ground reality of the software architecture—manually verified by engineers—not what any specific scanner algorithm emits.
3. **Decoupled Category Metrics**: Architectural discovery cannot be reduced to a single blended F1 score. High API route precision must never mask low database persistence discovery or missed message broker consumer groups.
4. **Honest Accounting of Limitations**: Unsupported languages and partially parsed files are explicitly reported as coverage limitations rather than silently treated as absent entities.

---

## 2. The Three Repository Archetypes

Evaluation tests Pi Lite against three distinct repository archetypes representing the dominant patterns in modern software engineering:

```
┌─────────────────────────────────────────────────────────────────────────────────┐
│                           Repository Archetype Suite                            │
├───────────────────────┬───────────────────────────────┬─────────────────────────┤
│ Archetype A: Monolith │ Archetype B: Microservices    │ Archetype C: Monorepo   │
├───────────────────────┼───────────────────────────────┼─────────────────────────┤
│ • Single framework    │ • Polyglot (Go + Python + TS) │ • Multi-package / crate │
│ • Centralized router  │ • Distributed event brokers   │ • Shared internal libs  │
│ • Rich ORM + DDL      │ • Isolated per-service DBs    │ • Workspace-level roots │
│ • Single deploy unit  │ • Multi-container Compose/K8s │ • Cross-package imports │
└───────────────────────┴───────────────────────────────┴─────────────────────────┘
```

### Archetype A: Conventional Monolithic Application (`monolith_app`)
- **Characteristics**: Centralized codebase with a single primary web framework (FastAPI/Django), unified routing table, shared database connection pool, relational tables with foreign keys and migrations, single Dockerfile deployment unit, and consolidated architecture documentation.
- **Evaluation Focus**: Deep table mapping (`maps_to`), query callsites (`reads_from`, `writes_to`), foreign keys (`foreign_key_to`), and full route discovery within a single application tree.

### Archetype B: Polyglot Distributed Microservices (`microservices_app`)
- **Characteristics**: Independent services in different programming languages:
  - `order_service` (Python / FastAPI)
  - `payment_service` (Go / Gin)
  - `notification_service` (TypeScript / Express)
  - Event brokers (Kafka / RabbitMQ) with multiple publishers, multiple consumers, and consumer group bindings.
  - Per-service databases (PostgreSQL, MySQL, Redis).
  - Orchestration via Docker Compose and Kubernetes manifests.
- **Evaluation Focus**: Cross-service propagation, multi-consumer Kafka fan-out (`publishes_to`, `consumes_from`), service identity resolution across distinct subdirectories, and credential masking.

### Archetype C: Modular Monorepo (`modular_monorepo`)
- **Characteristics**: Monorepo with multiple packages, workspace configurations (`package.json` workspaces, `Cargo.toml` virtual manifests), shared internal libraries, frontend applications, backend services, and multi-package documentation.
- **Evaluation Focus**: Distinguishing deployable services (`confirmed_service`) from internal utility libraries (`probable_component`), resolving cross-package dependencies, and tracking multi-package documentation drift.

---

## 3. Ground-Truth Manifest Schema & Independence Principle

Each evaluation repository contains a manually verified `ground_truth.json` located at the root of the fixture directory:

```text
tests/fixtures/topology_evaluation/
├── archetype_a_monolith/
│   ├── ground_truth.json
│   ├── app/
│   ├── migrations/
│   └── docs/
├── archetype_b_microservices/
│   ├── ground_truth.json
│   ├── services/
│   ├── docker-compose.yml
│   └── docs/
└── archetype_c_monorepo/
    ├── ground_truth.json
    ├── packages/
    ├── apps/
    └── docs/
```

### Manifest Structure
```json
{
  "schema_version": "1.0",
  "repository_archetype": "monolith | microservices | modular_monorepo",
  "dataset_tier": "calibration | holdout",
  "description": "Human-readable description of the repository architecture.",
  "expected_services": [
    {
      "id": "service:order_service",
      "name": "order_service",
      "tier": "confirmed_service",
      "deployable": true,
      "directory": "services/order_service"
    }
  ],
  "expected_routes": [
    {
      "method": "POST",
      "path": "/orders",
      "service": "order_service",
      "framework": "fastapi",
      "file": "services/order_service/api.py"
    }
  ],
  "expected_topics": [
    {
      "name": "orders.created",
      "broker": "kafka",
      "destination_type": "topic",
      "producers": ["order_service"],
      "consumers": ["payment_service", "notification_service"],
      "consumer_groups": ["payment-workers", "notification-dispatchers"]
    }
  ],
  "expected_databases": [
    {
      "engine": "postgresql",
      "name": "orders_db",
      "service": "order_service"
    }
  ],
  "expected_tables": [
    {
      "table_name": "orders",
      "model_class": "OrderModel",
      "database": "orders_db",
      "inference_method": "explicit_orm_declaration"
    }
  ],
  "expected_relationships": [
    {
      "source": "service:order_service",
      "target": "message_topic:orders.created",
      "type": "publishes_to"
    },
    {
      "source": "service:order_service",
      "target": "database_table:orders",
      "type": "writes_to"
    }
  ],
  "expected_deployments": [
    {
      "name": "order_service",
      "kind": "compose_service",
      "target_service": "order_service"
    }
  ],
  "expected_doc_dependencies": [
    {
      "doc_path": "docs/architecture.md",
      "mandatory_for_paths": ["services/order_service/api.py"]
    }
  ]
}
```

---

## 4. Evaluation Metrics & Mathematical Formulation

Evaluation strictly decouples each architectural dimension. No pooled or weighted single F1 score is permitted to obscure domain deficiencies.

### Precision, Recall, and F1 Formulation
For each dimension $D \in \{\text{services}, \text{routes}, \text{connections}, \text{mappings}, \text{queries}, \text{foreign\_keys}, \text{pubsub}, \text{deployments}, \text{docs}\}$:

$$\text{Precision}_D = \frac{|\text{TP}_D|}{|\text{TP}_D| + |\text{FP}_D|}$$

$$\text{Recall}_D = \frac{|\text{TP}_D|}{|\text{TP}_D| + |\text{FN}_D|}$$

$$\text{F1}_D = \frac{2 \cdot \text{Precision}_D \cdot \text{Recall}_D}{\text{Precision}_D + \text{Recall}_D}$$

Where:
- **True Positive ($\text{TP}$)**: An entity or directed relationship declared in `ground_truth.json` that was discovered by Pi Lite matching canonical identity keys.
- **False Positive ($\text{FP}$)**: An entity or relationship discovered by Pi Lite that is not in `ground_truth.json` (traceable in the diagnostic report).
- **False Negative ($\text{FN}$)**: An entity or relationship declared in `ground_truth.json` that Pi Lite failed to discover.

### Dimension Canonical Keys & Match Rules
1. **Service Boundaries**: Keyed by normalized canonical name (`service.lower()`). Evaluates deployability match and identity confidence.
2. **API Routes**: Keyed by `(service.lower(), method.upper(), normalized_path)`. Path normalization resolves trailing slashes and framework parameter syntax (e.g. `{id}` vs `:id`).
3. **Database Relationships**:
   - `connects_to`: Keyed by `(service.lower(), database_engine, sanitized_target)`.
   - `maps_to`: Keyed by `(model_class.lower(), table_name.lower())`.
   - `reads_from` / `writes_to`: Keyed by `(service.lower(), table_name.lower(), type)`.
   - `foreign_key_to`: Keyed by `(from_table.lower(), to_table.lower())`.
4. **Event Broker Fan-Out**: Keyed by `(source_service.lower(), destination_name.lower(), type)`. Consumer group matches require matching group ID metadata.
5. **Mandatory Documentation Drift**: Keyed by `doc_path`. Requires 100% recall on mandatory documentation updates.

### Target Acceptance Matrix
| Dimension | Minimum Precision | Minimum Recall | Minimum F1 Score |
|---|:---:|:---:|:---:|
| **Service Boundaries** | 98.0% | 98.0% | 98.0% |
| **API Routes** | 95.0% | 95.0% | 95.0% |
| **Database Persistence** | 90.0% | 90.0% | 90.0% |
| **Event Stream Fan-Out** | 95.0% | 95.0% | 95.0% |
| **Mandatory Documentation Sync** | 90.0% | **100.0%** | 94.7% |

---

## 5. Coverage Accounting & Unsupported Language Reporting

Pi Lite must never claim 100% coverage by silently ignoring unsupported files. The evaluation harness accounts for every file in the candidate tree:

$$\text{Total Files} = \text{Analyzed Files} + \text{Unsupported Files} + \text{Partial Files}$$

1. **Analyzed Files**: Files parsed successfully by active adapters with full AST or regex extraction.
2. **Unsupported Files**: Recognized source files (e.g. C++, Java, PHP, C#) where no static adapter is registered. Disclosed in `coverage.unsupported_languages`.
3. **Partial Files**: Files where a parser error, timeout, or budget cutoff occurred, producing partial results.

---

## 6. Per-Stage Latency Decomposition Protocol

The harness instruments independent latency probes to verify the exact composition of MCP overhead:

$$\text{Latency}_{\text{Total}} = t_{\text{engine}} + t_{\text{translation}} + t_{\text{serialization}} + t_{\text{correlation}} + t_{\text{transport\_residual}}$$

| Stage | Subsystem / Function | Probe Location |
|---|---|---|
| **Engine Execution** ($t_{\text{engine}}$) | `UnifiedImpactEngine.analyze()` | Start to end of graph traversal and provider collection |
| **Path Translation** ($t_{\text{translation}}$) | `PathTranslator.translate_object_paths()` | Before and after dictionary recursive tree walk |
| **Response Serialization** ($t_{\text{serialization}}$) | `json.dumps()` / Pydantic schema validation | In `format_json` and `response_envelope` |
| **Correlation & Telemetry** ($t_{\text{correlation}}$) | `filter_correlation()` and event ledger | Start of MCP handler |
| **Total MCP Execution** ($t_{\text{total}}$) | FastMCP tool invocation | Complete tool lifecycle from request to serialized response |

Dual profiles are recorded:
- **Operational Profile**: Normal Python generational garbage collection active.
- **Steady-State Profile**: Generational heaps flushed via explicit `gc.collect()` before timing intervals.

---

## 7. Reporting & Reproducibility Standards

The evaluator (`scripts/evaluate_graph_accuracy.py`) emits:
1. **Machine-Readable JSON**: Adhering to [`scripts/evaluation_schema.json`](file:///home/kuldeep/Desktop/code/pi_lite/scripts/evaluation_schema.json). Records repository commit SHA, scanner git hash, configuration parameters, per-dimension precision/recall/F1, and complete false-positive/negative diagnostic arrays.
2. **Human-Readable Markdown**: A publication-ready executive summary for engineering reviews.

No production detection heuristics or adapter rules may be modified during Phase 8A to artificially inflate baseline scores. Phase 8A strictly measures reality; Phase 8B will drive calibration.

