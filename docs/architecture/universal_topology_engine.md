# Universal Topology Engine Specification

- **Status**: Certified / Released (Phase 7 Final Release)
- **Subsystem**: `mcp_server/topology/`
- **Owner**: Pi Lite Architecture Team
- **Supersedes**: Monolithic `mcp_server/topology_scanner.py` (now retained as a facade)

---

## 1. Architectural Philosophy

The **Universal Topology Engine** is a deterministic, bounded, modular architecture discovery engine operating at the MCP edge layer. It provides comprehensive static discovery of microservice boundaries, API routes, RPC definitions, pub/sub event streams, database persistence layers, and container orchestrations across polyglot repositories.

Key Principles:
1. **Edge Subsystem Separation**: Lives at the MCP layer, consuming file trees and ASTs without polluting the low-level SQLite / CBM indexing substrate.
2. **Deterministic & Bounded**: Strictly adheres to hard limits (`MAX_FILES = 10_000`, `MAX_FILE_BYTES = 1 MB`, `MAX_TOTAL_BYTES = 50 MB`).
3. **Read Once, Parse Once**: All matching adapters share the `ScanContext`, reusing cached file content and syntax trees.
4. **Normalized Polyglot Graph**: Emits normalized entities and directional relationships rather than framework-specific dictionaries.
5. **Incremental by Design**: Employs file-level caching (`IncrementalTopologyCache`) to refresh topology queries in sub-second latency during active development loops.

---

## 2. Directory Structure

```text
mcp_server/
├── topology/
│   ├── __init__.py                 # Public package exports
│   ├── models.py                   # NormalizedEntity, NormalizedRelationship, ScanDiagnostic, ScanMetrics
│   ├── context.py                  # ScanContext (single read, single parse AST caching)
│   ├── language_detection.py       # Extension & syntax language detector with unknown reporting
│   ├── service_identity.py         # Pluggable service identity inference (manifest, directory, root)
│   ├── registry.py                 # TopologyAdapterRegistry with multi-adapter support
│   ├── relationships.py            # Cross-entity relationship synthesis (exposes, pubsub calls)
│   ├── cache.py                    # IncrementalTopologyCache (full 64-char SHA-256 fingerprinting & concurrent cache safety)
│   ├── engine.py                   # UniversalTopologyEngine traversal and orchestration
│   └── adapters/
│       ├── __init__.py
│       ├── base.py                 # TopologyAdapter, AdapterDescriptor, AdapterScanResult
│       ├── api/                    # HTTP & RPC adapters
│       │   ├── python_ast.py       # FastAPI & Flask AST
│       │   ├── express.py          # Express JS/TS
│       │   ├── go_gin.py           # Go net/http & Gin
│       │   ├── rust_actix_axum.py  # Rust Axum & Actix Web
│       │   └── proto_grpc.py       # Protobuf gRPC
│       ├── messaging/              # Event broker adapters
│       │   ├── kafka.py            # Kafka producer/consumer
│       │   ├── rabbitmq.py         # RabbitMQ AMQP
│       │   └── redis.py            # Redis pub/sub
│       ├── infrastructure/         # Deployment adapters
│       │   ├── compose.py          # Docker Compose services
│       │   └── kubernetes.py       # Kubernetes manifests & Dockerfiles
│       └── data/                   # Database intelligence adapters
│           ├── sql_schema.py       # SQL DDL & foreign keys
│           ├── python_orm.py       # SQLAlchemy, SQLModel, Django ORM
│           └── database_config.py  # Connection strings & database instances
└── topology_scanner.py             # Backward-compatible facade
```

---

## 3. Normalized Graph Schema

### Entity Types
- `service`: Microservice application boundary.
- `http_route`: Inbound or exposed HTTP/REST endpoint.
- `proto_rpc`: Inbound or exposed Protocol Buffer RPC method.
- `message_topic`: Event stream destination (`topic`, `queue`, `routing_key`, `channel`).
- `deployment_unit`: Orchestration asset (`compose_service`, Kubernetes workload, Dockerfile).
- `database`: Logical database connection target (PostgreSQL, MySQL, SQLite, MongoDB, Redis).
- `database_table`: Relational table or document collection.
- `orm_model`: Code-level ORM class mapping to underlying persistence.

### Directional Relationships
- `calls`: Service or component invokes another component or service.
- `publishes_to`: Service emits events to a message destination.
- `consumes_from`: Service reads events from a message destination.
- `exposes`: Service provides an HTTP route or RPC interface.
- `runs`: Deployment unit packages or executes a service.
- `connects_to`: Service connects to a database instance.
- `reads_from`: Code or endpoint reads records from a table or collection.
- `writes_to`: Code or endpoint inserts/updates records in a table or collection.
- `maps_to`: Code ORM model maps to a database table or collection.
- `foreign_key_to`: Table references another table via foreign key.
- `joins_with`: Query joins two tables.
- `migrates`: Migration file alters schema objects.

---

## 4. Execution Modes & Performance

| Mode | Invocation | Behavior | Target Latency |
|---|---|---|---|
| **Full Scan** | `mode="full"` | Evaluates all candidate files, populates cache, synthesizes relationships | 0.3–15 s |
| **Incremental Scan** | `mode="incremental"` | Evaluates only files whose `mtime` or `size` changed, reconciling deltas | 10–300 ms |
| **Cached Query** | `mode="cached"` | Returns in-memory aggregated topology snapshot | < 10 ms |

---

## 5. Resource Bounds & Safety Policies

```python
MAX_FILES = 10_000             # 10,000 files maximum per traversal
MAX_FILE_BYTES = 1_000_000     # 1 MB individual file limit
MAX_TOTAL_BYTES = 50_000_000   # 50 MB global aggregate byte budget
```

1. **Relative Exclusions**: Directory exclusions (`IGNORE_DIRS`) are strictly evaluated against workspace-relative paths, preventing accidental exclusions when workspaces reside under paths containing `/tmp/`.
2. **Symlink Boundary Isolation**:
   - Directory symlinks are strictly never followed (`followlinks=False`).
   - File symlinks resolving outside the target workspace boundary are rejected.
   - Broken symlinks are ignored safely without crashing.

---

## 6. Content Fingerprinting & Concurrent Cache Safety

To guarantee 100% cache invalidation correctness without relying solely on coarse filesystem `mtime` or file `size` (which miss same-size edits such as `100` -> `200` or mocked mtimes), the cache engine incorporates full cryptographic content fingerprinting:
- **Full 64-Character SHA-256 Digest**: Computes a full 256-bit SHA-256 hexadecimal hash (`compute_content_fingerprint`) of candidate file content.
- **Two-Tier Validation**: During `mode="incremental"`, if a file matches the cached entry's size, its content fingerprint is verified against the stored hash. This detects same-size edits even when timestamps are preserved or mocked.
- **Concurrent Scan Safety & Immutable Published Snapshots**:
  - `IncrementalTopologyCache` uses a re-entrant lock (`threading.RLock`) protecting internal state.
  - Scans accumulate new/modified entries in isolated working buffers during traversal, leaving the active cache completely undisturbed.
  - On scan completion, `publish_snapshot()` atomically merges entries, prunes missing files, and publishes the new `ServiceTopology` snapshot.
  - Multiple concurrent agent scans, parallel full/incremental scans, or cached queries never observe partial, corrupted, or mid-scan state.

---

## 7. Credential Sanitization & Relationship Precision

To prevent security leaks and maintain sound semantic boundaries:
- **Universal Credential Masking**: All database connection URLs across PostgreSQL, MySQL, MongoDB, SQLite, and Redis matching `://user:password@host`, `:password@host`, URI-encoded passwords (`%40`, `%3A`), environment variables (`${DB_PASS}`), and credential query parameters (`?password=secret`, `&token=xyz`) are automatically sanitized via `sanitize_connection_url` into `://user:***@host` and `?password=***` before entering entity attributes, evidence, diagnostics, or telemetry.
- **Explicit Semantic Relationship Boundaries**:
  - **ORM Models**: Class definitions statically prove model-to-table mappings (`maps_to`) with `direct_static` evidence. They do **not** imply that every service reads or writes the underlying table.
  - **Connection Strings & Config**: Establishes `connects_to` with `configuration` evidence.
  - **Query Callsites**: Discovered AST callsites (e.g. `session.query`, `Model.objects.filter`, `session.add`, `Model.save`) prove operational data flow (`reads_from` or `writes_to`) with `query_callsite` evidence and precise line numbers.
  - **DDL Schemas**: `CREATE TABLE` statements prove schema migrations (`migrates`) with `direct_schema` evidence.

---

## 8. Empirical Performance Verification

Measured on the `pi_lite` repository (~200 candidate source files) across 15 iterations:

| Execution Mode | Measured p50 Latency | Measured p95 Latency | Mean Latency | Target Spec | Verification Status |
|---|---|---|---|---|---|
| `cached` | **0.06 ms** | **0.10 ms** | 0.06 ms | < 10 ms | **PASS** |
| `incremental` (clean) | **57.38 ms** | **58.73 ms** | 57.06 ms | < 200 ms | **PASS** |
| `incremental` (1-file mod) | **52.01 ms** | **59.20 ms** | 53.93 ms | < 200 ms | **PASS** |
| `full` | **1120.50 ms** | **1316.08 ms** | 1128.55 ms | 300–15,000 ms | **PASS** |

---

## 9. Service Identity Confidence & Deployability Tiers

To prevent repository support directories from inflating microservice counts, `ServiceIdentityResolver` classifies discovered boundaries into four distinct governance tiers:

| Tier | Deployable | Confidence | Identification Criteria | Examples |
|---|---|---|---|---|
| `confirmed_service` | **Yes** | 0.95–1.0 | Canonical folders (`services/<name>`, `apps/<name>`) or manifests with Dockerfiles | `services/orders`, `apps/web` |
| `probable_component` | **No** | 0.70–0.80 | Workspace modules, libraries, or manifest packages (`packages/<name>`, `crates/<name>`) | `packages/ui-kit`, `rust_core` |
| `repository_package` | **No** | 0.40 | Standard support and tooling folders | `tests`, `scripts`, `docs`, `dashboard` |
| `unresolved` | **No** | 0.20 | Workspace root fallback without component or service indicators | `root` |

---

## 10. Unified Impact Analysis & Graph Precision (Phase 6)

The Unified Impact Engine (`mcp_server.impact.UnifiedImpactEngine`) synthesizes code ASTs, microservice topologies, database models, and documentation drift into a single multi-layer blast radius analysis.

### A. Message Broker Fan-Out & Canonical Relationship Vocabulary
Message broker communication uses strict canonical relationship naming:
- `publishes_to`: Service or component emits events to a message destination.
- `consumes_from`: Service, consumer group, or handler function reads events from a message destination.

When a publisher mutates code, the engine fans out across all legitimate consumers (e.g. `Order Service → orders.created → Payment Service + Notification Service + Analytics Service`), preserving multiple publishers, multiple consumers, and consumer group bindings. In the reverse direction, consumer mutations trace upstream to identify the original publishers.

### B. Database Table-Name Inference & Confidence Treatment
To prevent naming heuristics from creating synthetic confirmed relationships, confidence is strictly decoupled according to evidentiary strength:

| Evidence | Confidence | Tier | Classification | Semantic Invariant |
|---|---|---|---|---|
| Explicit `__tablename__` | **1.0** | `confirmed_direct` | `direct_static` | Definitive model-to-table declaration |
| Explicit SQL DDL / Migration | **1.0** | `confirmed_direct` | `direct_schema_evidence` | Definitive database catalog definition |
| Recognized ORM query callsite | **0.90** | `confirmed_direct` | `query_callsite` | Active operational read/write on mapped model |
| Inferred pluralized class name | **0.50** | `inferred_contract` | `heuristic_plural` | **Heuristic only**; never creates a confirmed relationship |

### C. Resource Budgets & Direct Dependency Truncation Policy
When analyzing large codebases with strict budgets (`max_entities`, `max_edges`):
1. **Target Preservation**: The target entities (`hop_distance == 0`) are guaranteed retention under all budget limits.
2. **Direct Dependency Prioritization**: Direct dependencies (`hop_distance == 1`) are retained next, ordered deterministically by severity rank and confidence.
3. **Budget Exhaustion by Direct Dependencies**: If the count of direct dependencies exceeds `max_entities`, the budget is strictly enforced, and the engine emits an explicit diagnostic warning (`DIRECT_DEPENDENCIES_TRUNCATED`) detailing exactly which direct dependencies were omitted.
4. **Independent Edge Budgeting**: Edge limits (`max_edges`) are enforced independently from entity limits, prioritizing edges connecting retained entity nodes and emitting `EDGES_BUDGET_EXCEEDED` if truncated.

### D. Benchmark Profile & Dual Latency Accounting
In automated benchmark suites (`scripts/benchmark_unified_impact.py`):
- Cold uncached full scans (20 runs) allocate large AST trees and file cache entries.
- Explicit garbage collection (`gc.collect()`) flushes generational heaps before warm execution, eliminating Generation-2 cyclic GC pauses from measurement intervals:
  - **Steady-State (Flushed GC)**: p50: 7.68 ms, p95: 7.90 ms, p99: 8.26 ms (Target: < 10 ms).
  - **Operational (Normal GC)**: p50: 7.53 ms, p95: 8.32 ms, p99: 11.83 ms (Target: < 20 ms).




