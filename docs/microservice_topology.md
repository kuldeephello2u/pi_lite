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

Microservice topology extraction lives at the MCP edge layer.

It does NOT live inside the Rust graph substrate.

Reason:

- keeps core deterministic and lean
- avoids runtime coupling
- keeps parsing bounded
- allows protocol-specific adapters without contaminating core graph semantics

---

# Current Capabilities

The deterministic topology scanner currently extracts:

## HTTP Routes

Framework-aware route extraction:

- FastAPI
- Flask
- Express
- basic Go HTTP handlers
- Axum-style Rust routes

## gRPC / Protobuf

Extracts:

- services
- RPC names
- request/response types

## Message Topics

Extracts lightweight topic usage from:

- publish/send patterns
- subscribe/listen patterns
- topic/channel declarations

## Deployment Topology

Extracts:

- docker-compose services
- Dockerfiles
- Kubernetes manifests

---

# Intended MCP Surface

## scan_service_topology

Returns:

- services
- deployments
- HTTP routes
- RPC contracts
- message topics

## query_api_contracts

Returns:

- HTTP contracts
- gRPC contracts
- topic contracts

## trace_service_dependencies

Returns:

- deployment relationships
- service-local topology
- protocol usage

---

# Hard Constraints

The scanner must remain bounded.

## Limits

```text
MAX_FILES
MAX_FILE_BYTES
SUPPORTED_EXTENSIONS
IGNORE_DIRS
```

## Ignored Directories

```text
.git/
target/
node_modules/
venv/
.venv/
dist/
build/
coverage/
logs/
```

---

# Future Extensions

Optional future additions:

- OpenAPI indexing
- AsyncAPI indexing
- GraphQL schema graph
- Terraform topology
- Helm topology
- Kubernetes service graph
- CI/CD dependency graph

These should remain:

- optional
- deterministic
- explicit
- separate from core graph semantics

---

# Critical Rule

Pi Lite should evolve toward:

> distributed systems topology intelligence

NOT:

> autonomous infrastructure cognition
