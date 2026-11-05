# Pi Lite — Deterministic Microservice Topology

## Philosophy

Microservice support in Pi Lite must remain:

- deterministic
- bounded
- inspectable
- topology-oriented
- protocol-aware
- infrastructure-focused

NOT:

- autonomous orchestration
- runtime cognition
- adaptive governance
- speculative reasoning

The substrate provides structural truth.

---

# Architecture Placement

Microservice topology extraction lives at the **MCP edge layer**.

It does NOT live inside the core CBM/SQLite graph substrate.

Reason:

- keeps core deterministic and lean
- avoids runtime coupling
- keeps parsing bounded
- allows protocol-specific adapters without contaminating core graph semantics

---

# Current Capabilities & Extraction Rules

The deterministic topology scanner provides bounded static discovery across five domains:

## 1. HTTP Routes

Framework-aware route extraction:

- **FastAPI (Python AST)**:
  - Decorators: `@app.get`, `@app.post`, `@app.put`, `@app.delete`, `@app.patch`, `@app.options`, `@app.head`.
  - Router instances: `@router.get`, `@api_router.post`.
  - Route attributes: `@app.api_route("/path", methods=["GET", "POST"])`.
  - Immune to line breaks, multiline formatting, and keyword arguments (`path="/..."`).
- **Flask (Python AST)**:
  - Route decorators: `@app.route("/path")` (defaults to `GET`).
  - Method declarations: Supports methods specified as both lists (`methods=["GET", "POST"]`) and tuples (`methods=("GET", "DELETE")`).
  - Blueprint routing: `@bp.route(...)`, `@blueprint.route(...)`.
  - Shortcut decorators: `@app.get`, `@app.post`.
- **Express (JavaScript / TypeScript)**:
  - Router instances: `app.<method>`, `router.<method>`, and variables initialized via `express.Router()`.
  - Negative guards: Non-router objects (e.g. `Map.get()`, cache Lookups) and `EventEmitter.on()` are excluded.
- **Go (`net/http` and Gin)**:
  - Standard library: `http.HandleFunc("/path", ...)`, `http.Handle("/path", ...)`.
  - Gin framework: Tracked router instances (`r.GET`, `r.POST`, `engine.PUT`).
  - Negative guards: Arbitrary struct methods with `GET` names are excluded.
- **Rust (Axum and Actix Web)**:
  - Axum router: `.route("/path", get(handler))` and chained `.post(...)`.
  - Actix Web: Route macros (`#[get("/path")]`, `#[post("/path")]`, `#[delete("/path")]`) and route attribute attributes (`#[route("/path", method = "GET")]`).
  - Negative guards: Commented-out declarations and string literals are excluded.

## 2. gRPC / Protobuf

Extracts from `.proto` files:

- services (`service UserService { ... }`)
- RPC names (`rpc GetUser (...) returns (...)`)
- request / response types (including streaming RPCs `stream ...`)
- Negative guards: Commented-out RPCs and message field declarations are excluded.

## 3. Message Brokers & Destination Classification

Client-context-aware extraction requiring recognizable client contexts rather than generic method names:

| Protocol | Recognizable Client Contexts | Call Pattern | Role | Destination Type |
|---|---|---|---|---|
| **Kafka** | `producer`, `kafka_producer`, `kafka` | `.send("topic")`, `.produce("topic")` | publish | `topic` |
| **Kafka** | `consumer`, `kafka_consumer` | `.subscribe(["topic"])` | consume | `topic` |
| **RabbitMQ** | `channel`, `ch` | `.basic_publish(..., routing_key="key")` | publish | `routing_key` |
| **RabbitMQ** | `channel`, `ch` | `.basic_consume(..., queue="name")` | consume | `queue` |
| **Redis** | `redis`, `redis_client`, `r`, `client` | `.publish("channel", ...)` | publish | `channel` |
| **Redis** | `pubsub`, `p` | `.subscribe("channel")` | consume | `channel` |

**Negative Guards**: Ordinary socket calls (`socket.send`), process signals (`send_signal`), HTTP helpers (`send_json`, `send_error`), logging (`logger.error`), dictionary Lookups, and variable names are strictly excluded.

## 4. Deployment Topology

- **Docker Compose**:
  - Bounded service mapping discovery with variable valid space indentation (2-space, 4-space, etc.).
  - Filters out top-level non-service sections (`volumes:`, `networks:`, `secrets:`).
  - Tolerates comments, quoted service names (`"web-api":`), and YAML anchor merge keys (`<<: *defaults`).
- **Kubernetes**:
  - Multi-document YAML support (splits on `---` boundaries).
  - Extracts `kind`, `metadata.name` (tolerating interleaved labels, namespaces, and annotations), and container `image`.
  - Filters out incomplete manifests and non-Kubernetes YAML documents.
- **Dockerfiles**:
  - Identifies deployment unit named after directory/service context.

## 5. Database & Data Access Intelligence

Deterministic static discovery across four levels of database intelligence:

- **Level 1: Service-to-Database**:
  - Extracts connection strings (`postgresql://`, `mysql://`, `mongodb://`, `sqlite:///`) from configs, env vars, and code.
  - Emits `NormalizedEntity(entity_type="database")` and `NormalizedRelationship(rel_type="connects_to")`.
- **Level 2: Tables & Collections**:
  - Discovers relational tables from SQL DDL (`CREATE TABLE`) and ORM model declarations (SQLAlchemy, SQLModel, Django ORM).
  - Emits `NormalizedEntity(entity_type="database_table")` and `NormalizedEntity(entity_type="orm_model")`.
- **Level 3: Relational Structure**:
  - Identifies primary keys and foreign key constraints (`FOREIGN KEY (...) REFERENCES ...`).
  - Emits `NormalizedRelationship(rel_type="foreign_key_to")` and `NormalizedRelationship(rel_type="maps_to")`.
- **Level 4: Code-to-Data Dependencies**:
  - Traces ORM models and services to the underlying tables they access.
  - Emits `NormalizedRelationship(rel_type="reads_from")` and `NormalizedRelationship(rel_type="writes_to")`.

---

# Hard Constraints & Safety Policies

## Resource Limits & Global Byte Budget

```text
MAX_FILES = 10_000
MAX_FILE_BYTES = 1_000_000 (1 MB per file)
MAX_TOTAL_BYTES = 50_000_000 (50 MB global byte budget)
```
- Files exceeding `MAX_FILE_BYTES` are skipped safely with a `RESOURCE_LIMIT` diagnostic.
- If total candidate files reach `MAX_FILES` or aggregate bytes read exceed `MAX_TOTAL_BYTES`, scanning halts cleanly and marks `truncated = True`.

## Traversal & Workspace Isolation Policy

1. **Relative Workspace Evaluation**:
   Exclusions are checked against paths relative to the workspace root. Ancestor paths outside the workspace (e.g. `/tmp/pytest-...`) never trigger accidental directory exclusion.
2. **Symlink Safety**:
   - Directory symlinks are never followed (`followlinks=False`), preventing infinite loops and external traversals.
   - File symlinks resolving outside the target workspace boundary are strictly rejected.
   - Broken symlinks and recursive loops are safely ignored.
3. **Excluded Directories (`IGNORE_DIRS`)**:
   ```text
   .git/
   .worktrees/
   target/
   node_modules/
   venv/
   .venv/
   __pycache__/
   dist/
   build/
   .pytest_cache/
   coverage/
   logs/
   tmp/
   ```

---

# Intended MCP Surface & Execution Modes

## Execution Modes

1. **Full Scan (`mode="full"`)**:
   Complete repository traversal with single-read / single-parse adapter evaluation.
2. **Incremental Scan (`mode="incremental"`)**:
   Re-analyzes only files whose size or mtime has changed, reusing cached entity sets and reconciling relationships in milliseconds.
3. **Cached Query (`mode="cached"`)**:
   Immediate retrieval of in-memory topology snapshots (< 10 ms).

## scan_service_topology

Returns:

- `root`: absolute workspace root
- `services`: list of identified services
- `http_routes`: list of `HttpRoute` (file, method, path, framework)
- `proto_rpcs`: list of `ProtoRpc` (file, service, rpc, request, response)
- `topics`: list of `MessageTopic` (file, topic, role, protocol, destination_type)
- `deployments`: list of `DeploymentUnit` (file, kind, name, image)
- `entities`: list of `NormalizedEntity` (entity_id, entity_type, service, identifier, file, line, framework, confidence, evidence, attributes)
- `relationships`: list of `NormalizedRelationship` (source_id, target_id, rel_type, evidence, confidence, attributes)
- `diagnostics`: list of `ScanDiagnostic` (file, severity, code, message)
- `metrics`: dictionary of telemetry and language discovery accounting
- `files_scanned`: integer count of examined candidate files
- `truncated`: boolean flag indicating whether resource budgets were reached

## query_api_contracts

Returns API contracts only:

- HTTP routes
- gRPC contracts
- message topics

## trace_service_dependencies

Returns filtered topology for a specific named service:

- service-local deployments
- service-local HTTP routes
- service-local RPC contracts
- service-local topics
