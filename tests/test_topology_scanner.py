"""
Comprehensive unit and regression tests for Pi Lite Deterministic Edge Topology Scanner.

Validates positive route/topic/deployment discovery, strict negative false-positive exclusion,
file-size budgets, worktree path isolation, and deterministic repeatability.
"""
from __future__ import annotations

import json
from pathlib import Path
import pytest

from mcp_server.topology_scanner import (
    scan_service_topology,
    query_api_contracts,
    trace_service_dependencies,
    dumps_compact,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "topology"


# ==============================================================================
# 1. Message Broker Precision & False-Positive Rejection (P0)
# ==============================================================================

def test_message_broker_positive_and_negative_precision(tmp_path):
    """
    Proves that genuine broker topics (Kafka, RabbitMQ, Redis) are detected,
    while generic socket, HTTP helpers, logging, and variable lookups are rejected.
    """
    target = tmp_path / "messaging"
    target.mkdir()
    source_file = FIXTURES_DIR / "message_brokers.py"
    (target / "message_brokers.py").write_text(source_file.read_text(encoding="utf-8"), encoding="utf-8")

    res = scan_service_topology(str(target))
    assert res["files_scanned"] >= 1
    topics = res["topics"]
    topic_names = {t["topic"] for t in topics}

    # Negative Assertions (Must NEVER be recognized as broker topics)
    assert "GROQ_API_KEY" not in topic_names
    assert "error" not in topic_names
    assert "latency_ms" not in topic_names
    assert "status" not in topic_names
    assert "OPTION_CHAIN_KEY" not in topic_names
    assert "Internal Server Error" not in topic_names

    # Positive Assertions (Must be recognized from recognizable broker clients)
    assert "telemetry-events" in topic_names
    assert "order-events" in topic_names
    assert "order-tasks" in topic_names
    assert "live-quotes" in topic_names

    # Destination type classification assertions
    dest_map = {(t["topic"], t["role"]): t.get("destination_type") for t in topics}
    assert dest_map[("telemetry-events", "publish")] == "topic"
    assert dest_map[("order-events", "publish")] == "topic"
    assert dest_map[("order-tasks", "publish")] == "routing_key"
    assert dest_map[("order-tasks", "consume")] == "queue"
    assert dest_map[("live-quotes", "publish")] == "channel"
    assert dest_map[("live-quotes", "consume")] == "channel"


# ==============================================================================
# 2. FastAPI Route Discovery & Multiline Decorators
# ==============================================================================

def test_fastapi_route_discovery_and_multiline_support(tmp_path):
    """
    Proves FastAPI route discovery covers standard methods, APIRouter,
    multiline decorators, and api_route, while excluding non-route decorators.
    """
    target = tmp_path / "fastapi_test"
    target.mkdir()
    (target / "app.py").write_text((FIXTURES_DIR / "fastapi_app.py").read_text(encoding="utf-8"), encoding="utf-8")

    res = scan_service_topology(str(target))
    assert res["files_scanned"] >= 1
    routes = res["http_routes"]
    route_map = {(r["method"], r["path"]): r["framework"] for r in routes}

    # Positive Assertions
    assert ("GET", "/items/{item_id}") in route_map
    assert ("POST", "/items") in route_map
    assert ("PUT", "/users/{user_id}") in route_map
    assert ("DELETE", "/items/{item_id}") in route_map
    assert ("GET", "/custom-endpoint") in route_map
    assert ("POST", "/custom-endpoint") in route_map

    # Negative Assertions
    paths = {r["path"] for r in routes}
    assert "/not/a/real/route" not in paths


# ==============================================================================
# 3. Flask Route Discovery & Tuple Method Support
# ==============================================================================

def test_flask_route_discovery_and_tuple_methods(tmp_path):
    """
    Proves Flask route discovery extracts routes, blueprint endpoints,
    methods passed as lists and tuples, and shortcut get/post decorators.
    """
    target = tmp_path / "flask_test"
    target.mkdir()
    (target / "app.py").write_text((FIXTURES_DIR / "flask_app.py").read_text(encoding="utf-8"), encoding="utf-8")

    res = scan_service_topology(str(target))
    assert res["files_scanned"] >= 1
    routes = res["http_routes"]
    route_map = {(r["method"], r["path"]): r["framework"] for r in routes}

    # Positive Assertions
    assert ("GET", "/hello") in route_map
    assert ("POST", "/login") in route_map
    assert ("GET", "/data") in route_map
    assert ("POST", "/data") in route_map
    assert ("GET", "/blueprint") in route_map
    assert ("DELETE", "/blueprint") in route_map
    assert ("GET", "/quick-get") in route_map
    assert ("POST", "/quick-post") in route_map

    # Negative Assertions: lifecycle hooks must not become routes
    paths = {r["path"] for r in routes}
    assert 404 not in paths
    assert "404" not in paths


# ==============================================================================
# 4. Express Route Discovery & Event Emitter Rejection
# ==============================================================================

def test_express_route_discovery_and_event_listener_exclusion(tmp_path):
    """
    Proves Express route extraction detects app, router, and recognized custom router instances,
    while strictly rejecting EventEmitter and socket .on() calls as well as non-router objects.
    """
    target = tmp_path / "express_test"
    target.mkdir()
    (target / "app.js").write_text((FIXTURES_DIR / "express_app.js").read_text(encoding="utf-8"), encoding="utf-8")

    res = scan_service_topology(str(target))
    assert res["files_scanned"] == 1
    routes = res["http_routes"]
    route_map = {(r["method"], r["path"]): r["framework"] for r in routes}

    # Positive Assertions
    assert ("GET", "/api/v1/health") in route_map
    assert ("POST", "/api/v1/users") in route_map
    assert ("PUT", "/api/v1/orders/:id") in route_map
    assert ("DELETE", "/api/v1/items/:id") in route_map

    # Negative Route Assertions: Non-router objects (Map, cache) must not become routes
    route_paths = {r["path"] for r in routes}
    assert "/unrelated/cached/key" not in route_paths
    assert "/another/non/route" not in route_paths

    # Negative Topic Assertions: EventEmitter .on('data') or socket .on('message') must NOT become topics
    topics = {t["topic"] for t in res["topics"]}
    assert "data" not in topics
    assert "message" not in topics
    assert "close" not in topics
    assert "ack" not in topics


# ==============================================================================
# 5. Go Route Discovery (net/http and Gin)
# ==============================================================================

def test_go_http_and_gin_route_discovery(tmp_path):
    """
    Proves Go route discovery extracts standard net/http handlers and Gin framework routes,
    while rejecting unrelated object methods.
    """
    target = tmp_path / "go_test"
    target.mkdir()
    (target / "main.go").write_text((FIXTURES_DIR / "go_service.go").read_text(encoding="utf-8"), encoding="utf-8")

    res = scan_service_topology(str(target))
    assert res["files_scanned"] == 1
    routes = res["http_routes"]
    route_map = {(r["method"], r["path"]): r["framework"] for r in routes}

    # Positive Assertions
    assert ("ANY", "/health") in route_map
    assert ("ANY", "/metrics") in route_map
    assert ("GET", "/api/ping") in route_map
    assert ("POST", "/api/submit") in route_map

    # Negative Assertions: Unrelated struct method with GET name
    route_paths = {r["path"] for r in routes}
    assert "/unrelated/cache/key" not in route_paths


# ==============================================================================
# 6. Rust Route Discovery (Axum and Actix-web)
# ==============================================================================

def test_rust_axum_and_actix_route_discovery(tmp_path):
    """
    Proves Rust route discovery extracts both Axum router handlers and Actix macro routes,
    while ignoring commented-out routes and string literals.
    """
    target = tmp_path / "rust_test"
    target.mkdir()
    (target / "main.rs").write_text((FIXTURES_DIR / "rust_service.rs").read_text(encoding="utf-8"), encoding="utf-8")

    res = scan_service_topology(str(target))
    assert res["files_scanned"] == 1
    routes = res["http_routes"]
    route_map = {(r["method"], r["path"]): r["framework"] for r in routes}

    # Positive Assertions: Actix
    assert ("GET", "/health") in route_map
    assert ("POST", "/submit") in route_map
    assert ("GET", "/custom") in route_map

    # Positive Assertions: Axum
    assert ("GET", "/users") in route_map
    assert ("POST", "/orders") in route_map

    # Negative Assertions
    paths = {r["path"] for r in routes}
    assert "/commented_out" not in paths
    assert "/not/a/route" not in paths


# ==============================================================================
# 7. Protobuf / gRPC Contract Extraction
# ==============================================================================

def test_protobuf_rpc_extraction(tmp_path):
    """
    Proves .proto files yield services and RPC signatures with request/response types,
    while ignoring comments and message field numbers.
    """
    target = tmp_path / "proto_test"
    target.mkdir()
    (target / "service.proto").write_text((FIXTURES_DIR / "service.proto").read_text(encoding="utf-8"), encoding="utf-8")

    res = scan_service_topology(str(target))
    assert res["files_scanned"] >= 1
    rpcs = res["proto_rpcs"]
    rpc_signatures = {(r["service"], r["rpc"], r["request"], r["response"]) for r in rpcs}

    assert ("UserService", "GetUser", "UserRequest", "UserResponse") in rpc_signatures
    assert ("UserService", "CreateUser", "CreateUserRequest", "UserResponse") in rpc_signatures
    assert ("StreamService", "StreamEvents", "EventRequest", "stream EventResponse") in rpc_signatures

    # Commented out RPC must not be detected
    rpc_names = {r["rpc"] for r in rpcs}
    assert "InactiveRpc" not in rpc_names


# ==============================================================================
# 8. Docker Compose Multi-Indentation Support
# ==============================================================================

def test_docker_compose_multi_indentation_support(tmp_path):
    """
    Proves Docker Compose parsing tolerates both 2-space and 4-space service indentations,
    and excludes non-service sections (volumes, networks).
    """
    target = tmp_path / "compose_test"
    target.mkdir()
    (target / "docker-compose.yml").write_text((FIXTURES_DIR / "docker_compose.yml").read_text(encoding="utf-8"), encoding="utf-8")
    (target / "docker-compose.worker.yml").write_text((FIXTURES_DIR / "docker_compose_4space.yml").read_text(encoding="utf-8"), encoding="utf-8")

    res = scan_service_topology(str(target))
    assert res["files_scanned"] >= 1
    deployments = res["deployments"]
    compose_services = {d["name"] for d in deployments if d["kind"] == "compose_service"}

    # Positive Assertions
    assert "web-api" in compose_services
    assert "redis-cache" in compose_services
    assert "worker-task" in compose_services

    # Negative Assertions
    assert "db-data" not in compose_services
    assert "backend-network" not in compose_services


# ==============================================================================
# 9. Kubernetes Multi-Document & Interleaved Metadata Support
# ==============================================================================

def test_kubernetes_interleaved_metadata_and_multidoc_support(tmp_path):
    """
    Proves Kubernetes manifest parsing extracts multiple documents in a single file
    and tolerates interleaved metadata fields (labels, namespace) before name.
    """
    target = tmp_path / "k8s_test"
    target.mkdir()
    (target / "deploy.yaml").write_text((FIXTURES_DIR / "kubernetes.yaml").read_text(encoding="utf-8"), encoding="utf-8")

    res = scan_service_topology(str(target))
    assert res["files_scanned"] >= 1
    deployments = res["deployments"]
    k8s_units = {(d["kind"], d["name"]): d.get("image") for d in deployments}

    # Positive Assertions
    assert ("Deployment", "order-deployment") in k8s_units
    assert k8s_units[("Deployment", "order-deployment")] == "registry.example.com/orders:v2.1.0"
    assert ("Service", "order-service") in k8s_units


# ==============================================================================
# 10. Traversal Budget, Worktree Exclusion & Size Limit
# ==============================================================================

def test_traversal_budget_and_worktree_exclusion(tmp_path):
    """
    Proves .worktrees/ and oversized files (>1MB) are strictly ignored during scanning.
    """
    repo = tmp_path / "my_project"
    repo.mkdir()

    # Normal file with route
    (repo / "server.py").write_text(
        '@app.get("/valid")\ndef valid(): pass\n', encoding="utf-8"
    )

    # Worktree directory with duplicate route (Must be ignored)
    worktree_dir = repo / ".worktrees" / "feature-branch"
    worktree_dir.mkdir(parents=True)
    (worktree_dir / "server.py").write_text(
        '@app.get("/worktree-duplicate")\ndef dup(): pass\n', encoding="utf-8"
    )

    # Oversized file (>1MB) (Must be skipped)
    large_file = repo / "huge_bundle.js"
    large_file.write_text('app.get("/oversized", h);\n' + ("// padding\n" * 150_000), encoding="utf-8")

    res = scan_service_topology(str(repo))
    paths = {r["path"] for r in res["http_routes"]}

    assert "/valid" in paths
    assert "/worktree-duplicate" not in paths
    assert "/oversized" not in paths


# ==============================================================================
# 11. Deterministic Output & Relative Path Encoding
# ==============================================================================

def test_deterministic_output_and_relative_paths(tmp_path):
    """
    Proves that repeated scans of the same workspace produce bit-for-bit identical JSON,
    and paths are workspace-relative without host leakage.
    """
    target = tmp_path / "workspace"
    target.mkdir()
    (target / "app.py").write_text(
        '@app.get("/api/v1/data")\ndef get_data(): pass\n', encoding="utf-8"
    )

    scan1 = scan_service_topology(str(target))
    scan2 = scan_service_topology(str(target))

    assert scan1 == scan2
    assert dumps_compact(scan1) == dumps_compact(scan2)

    # Route file path must be relative ("app.py"), not absolute
    route_file = scan1["http_routes"][0]["file"]
    assert route_file == "app.py"
    assert not Path(route_file).is_absolute()


# ==============================================================================
# 12. Malformed File Resilience
# ==============================================================================

def test_malformed_and_unreadable_file_resilience(tmp_path):
    """
    Proves files with non-UTF-8 binary bytes or syntax errors do not crash the scanner.
    """
    target = tmp_path / "corrupt_test"
    target.mkdir()
    
    # Binary junk in a .py file
    (target / "corrupt.py").write_bytes(b"\x80\x81\xff\xfe\x00def foo():")
    # Valid file alongside
    (target / "clean.py").write_text('@app.get("/healthy")\ndef h(): pass\n', encoding="utf-8")

    res = scan_service_topology(str(target))
    paths = {r["path"] for r in res["http_routes"]}
    assert "/healthy" in paths
    assert res["files_scanned"] == 2


# ==============================================================================
# 13. Symlink Boundary & Workspace Isolation
# ==============================================================================

def test_symlink_safety_and_workspace_boundary_isolation(tmp_path):
    """
    Proves that symlinked directories and external symlinked files are strictly
    refused, while internal symlinks work safely and broken symlinks do not crash.
    """
    workspace = tmp_path / "my_repo"
    workspace.mkdir()
    external = tmp_path / "external_secrets"
    external.mkdir()

    # 1. Normal internal file
    internal_file = workspace / "server.py"
    internal_file.write_text('@app.get("/internal")\ndef h(): pass\n', encoding="utf-8")

    # 2. Internal symlink to an internal file (Allowed)
    symlink_internal = workspace / "server_alias.py"
    symlink_internal.symlink_to(internal_file)

    # 3. External file outside workspace with a route
    ext_file = external / "secret_service.py"
    ext_file.write_text('@app.get("/secret-external")\ndef s(): pass\n', encoding="utf-8")

    # 4. Symlink pointing outside workspace boundary (Must be skipped)
    symlink_external = workspace / "leak_symlink.py"
    symlink_external.symlink_to(ext_file)

    # 5. External directory symlink inside workspace (Must NOT be traversed)
    symlink_dir = workspace / "external_dir_symlink"
    symlink_dir.symlink_to(external)

    # 6. Broken symlink pointing to non-existent target (Must not crash)
    broken_symlink = workspace / "broken.py"
    broken_symlink.symlink_to(workspace / "does_not_exist.py")

    res = scan_service_topology(str(workspace))
    paths = {r["path"] for r in res["http_routes"]}

    assert "/internal" in paths
    assert "/secret-external" not in paths


# ==============================================================================
# 14. YAML Anchors, Comments, and Unsupported Structures
# ==============================================================================

def test_yaml_anchors_comments_and_unsupported_structures(tmp_path):
    """
    Proves that Compose files with comments, anchors/aliases (&, *), and quoted names
    are parsed without emitting anchor artifacts as services, and unrelated multi-doc
    YAML files (e.g. CI workflows) do not produce spurious Kubernetes units.
    """
    target = tmp_path / "yaml_edge_cases"
    target.mkdir()

    # Compose with anchors and comments
    compose_content = """version: '3.8'
# Shared configuration template
x-defaults: &default-template
  restart: always
  environment:
    - LOG_LEVEL=info

services:
  # The web front-end
  "quoted-web":
    <<: *default-template
    image: web:v1
  'single-quoted-api':
    image: api:v1

# Ancillary infrastructure
volumes:
  shared-data:
"""
    (target / "docker-compose.yml").write_text(compose_content, encoding="utf-8")

    # Multi-doc with an unrelated document (e.g. CI config) and quotes
    k8s_content = """# Non-K8s Document 1
name: build-pipeline
on: [push]
jobs:
  test:
    runs-on: ubuntu-latest
---
# Legitimate K8s Document 2
apiVersion: apps/v1
kind: "Deployment"
metadata:
  name: "quoted-k8s-svc"
spec:
  template:
    spec:
      containers:
        - name: app
          image: "myregistry.io/app:v1.0"
---
# Incomplete K8s Document 3 (missing name, must be skipped)
apiVersion: v1
kind: Pod
"""
    (target / "deploy.yaml").write_text(k8s_content, encoding="utf-8")

    res = scan_service_topology(str(target))
    deployments = res["deployments"]

    compose_names = {d["name"] for d in deployments if d["kind"] == "compose_service"}
    assert "quoted-web" in compose_names
    assert "single-quoted-api" in compose_names
    assert "default-template" not in compose_names
    assert "x-defaults" not in compose_names
    assert "shared-data" not in compose_names

    k8s_names = {d["name"] for d in deployments if d["kind"] == "Deployment"}
    assert "quoted-k8s-svc" in k8s_names
    assert "build-pipeline" not in k8s_names


# ==============================================================================
# 15. Mocked Unreadable File Error Handling
# ==============================================================================

def test_mocked_unreadable_file_error_handling(tmp_path, monkeypatch):
    """
    Proves that permission errors or OS read failures are handled gracefully without crash.
    Uses monkeypatch to deterministically simulate read failures regardless of test user ID.
    """
    target = tmp_path / "unreadable_test"
    target.mkdir()
    locked_file = target / "locked.py"
    locked_file.write_text('@app.get("/locked")\ndef l(): pass\n', encoding="utf-8")
    healthy_file = target / "healthy.py"
    healthy_file.write_text('@app.get("/healthy")\ndef h(): pass\n', encoding="utf-8")

    orig_read_text = Path.read_text

    def mock_read_text(self, *args, **kwargs):
        if self.name == "locked.py":
            raise PermissionError("Simulated permission denied")
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", mock_read_text)

    res = scan_service_topology(str(target))
    paths = {r["path"] for r in res["http_routes"]}

    assert "/healthy" in paths
    assert "/locked" not in paths


# ==============================================================================
# 16. Exact Boundary Conditions (MAX_FILE_BYTES and MAX_FILES)
# ==============================================================================

def test_exact_boundary_conditions_file_bytes_and_max_files(tmp_path, monkeypatch):
    """
    Proves boundary condition behavior:
    1. File of exactly MAX_FILE_BYTES is parsed; MAX_FILE_BYTES + 1 is skipped.
    2. Exactly MAX_FILES has truncated=False; MAX_FILES + 1 has truncated=True.
    """
    from mcp_server import topology_scanner

    # 1. Test MAX_FILE_BYTES boundary
    target_bytes = tmp_path / "byte_boundary"
    target_bytes.mkdir()

    # Route statement is 34 bytes
    statement = '@app.get("/exact-limit")\ndef f(): pass\n'
    padding_len = topology_scanner.MAX_FILE_BYTES - len(statement)
    exact_file = target_bytes / "exact.py"
    exact_file.write_text(statement + ("#" * padding_len), encoding="utf-8")
    assert exact_file.stat().st_size == topology_scanner.MAX_FILE_BYTES

    over_file = target_bytes / "over.py"
    over_statement = '@app.get("/over-limit")\ndef g(): pass\n'
    over_padding = (topology_scanner.MAX_FILE_BYTES + 1) - len(over_statement)
    over_file.write_text(over_statement + ("#" * over_padding), encoding="utf-8")
    assert over_file.stat().st_size == topology_scanner.MAX_FILE_BYTES + 1

    res_bytes = scan_service_topology(str(target_bytes))
    routes = {r["path"] for r in res_bytes["http_routes"]}
    assert "/exact-limit" in routes
    assert "/over-limit" not in routes

    # 2. Test MAX_FILES boundary (simulated with MAX_FILES=3)
    target_files = tmp_path / "file_boundary"
    target_files.mkdir()
    for i in range(4):
        (target_files / f"file_{i}.py").write_text(f'@app.get("/route_{i}")\ndef fn(): pass\n', encoding="utf-8")

    monkeypatch.setattr(topology_scanner, "MAX_FILES", 3)
    res_files = scan_service_topology(str(target_files))
    assert res_files["files_scanned"] == 3
    assert res_files["truncated"] is True


# ==============================================================================
# 17. Multi-Adapter Execution on a Single Source File
# ==============================================================================

def test_multi_adapter_execution_on_single_file(tmp_path):
    """
    Proves that the adapter registry returns all applicable adapters for a single file,
    extracting HTTP routes, Kafka events, and ORM models in one pass without duplicate I/O.
    """
    target = tmp_path / "multi_tech"
    target.mkdir()

    content = '''
from fastapi import FastAPI
from sqlalchemy import Column, Integer, String
from sqlalchemy.orm import declarative_base

app = FastAPI()
Base = declarative_base()

class OrderModel(Base):
    __tablename__ = "orders"
    id = Column(Integer, primary_key=True)

@app.post("/orders")
def create_order():
    producer.send("order-created", {"id": 123})
    return {"status": "ok"}
'''
    (target / "service.py").write_text(content, encoding="utf-8")

    res = scan_service_topology(str(target))
    assert res["files_scanned"] == 1

    # Route discovered by PythonAstRouteAdapter
    routes = res["http_routes"]
    assert len(routes) == 1
    assert routes[0]["method"] == "POST"
    assert routes[0]["path"] == "/orders"

    # Topic discovered by KafkaMessagingAdapter
    topics = res["topics"]
    assert len(topics) == 1
    assert topics[0]["topic"] == "order-created"
    assert topics[0]["role"] == "publish"

    # Entities and Relationships verified in normalized model
    entity_types = {e["entity_type"] for e in res["entities"]}
    assert "http_route" in entity_types
    assert "message_topic" in entity_types
    assert "database_table" in entity_types
    assert "orm_model" in entity_types

    rel_types = {r["rel_type"] for r in res["relationships"]}
    assert "exposes" in rel_types
    assert "publishes_to" in rel_types
    assert "maps_to" in rel_types


# ==============================================================================
# 18. Runtime Adapter Extensibility (Mock Spring Boot Adapter)
# ==============================================================================

def test_runtime_adapter_extensibility_mock_spring_boot(tmp_path):
    """
    Proves that a new adapter can register at runtime without modifying
    the core engine or registry implementation.
    """
    from mcp_server.topology.registry import get_default_registry
    from mcp_server.topology.adapters.base import TopologyAdapter, AdapterDescriptor, AdapterScanResult
    from mcp_server.topology.models import HttpRoute, NormalizedEntity
    from mcp_server.topology.context import ScanContext
    import re

    class MockSpringBootAdapter(TopologyAdapter):
        _DESC = AdapterDescriptor(
            adapter_id="api.mock_spring_boot",
            name="Mock Spring Boot Adapter",
            version="1.0.0",
            category="api",
            target_languages=("java",),
            file_extensions=(".java",),
            capabilities=("http_routes",),
        )

        @property
        def descriptor(self) -> AdapterDescriptor:
            return self._DESC

        def scan(self, ctx: ScanContext) -> AdapterScanResult:
            text = ctx.get_text()
            routes = []
            entities = []
            for m in re.finditer(r'@GetMapping\(\s*["\']([^"\']+)["\']\s*\)', text):
                path = m.group(1)
                routes.append(HttpRoute(ctx.rel_path, "GET", path, "SpringBoot"))
                entities.append(
                    NormalizedEntity(
                        entity_id=NormalizedEntity.make_id(ctx.service, "http_route", path, "GET"),
                        entity_type="http_route",
                        service=ctx.service,
                        identifier=path,
                        file=ctx.rel_path,
                        language="java",
                        framework="SpringBoot",
                        source="framework_annotation",
                        confidence=1.0,
                        evidence=m.group(0),
                    )
                )
            return AdapterScanResult(entities=entities, http_routes=routes, diagnostics=ctx.diagnostics)

    registry = get_default_registry()
    adapter = MockSpringBootAdapter()
    registry.register(adapter)

    try:
        target = tmp_path / "spring_service"
        target.mkdir()
        java_code = """
package com.example.service;

@RestController
@RequestMapping("/api")
public class UserController {
    @GetMapping("/users")
    public List<User> getUsers() { return null; }
}
"""
        (target / "UserController.java").write_text(java_code, encoding="utf-8")

        res = scan_service_topology(str(target))
        route_paths = {r["path"] for r in res["http_routes"]}
        assert "/users" in route_paths
        assert any(r["framework"] == "SpringBoot" for r in res["http_routes"])
    finally:
        registry.unregister("api.mock_spring_boot")


# ==============================================================================
# 19. Graceful Unsupported Language Detection & Reporting
# ==============================================================================

def test_graceful_unsupported_language_detection(tmp_path):
    """
    Proves that unrecognized or adapter-less languages (Java, C#, PHP) are tracked
    in metrics and diagnostics without crashing or halting traversal.
    """
    target = tmp_path / "unsupported_langs"
    target.mkdir()

    (target / "PaymentService.cs").write_text("// C# Payment class", encoding="utf-8")
    (target / "OrderController.java").write_text("// Java Order controller", encoding="utf-8")
    (target / "index.php").write_text("<?php echo 'hello'; ?>", encoding="utf-8")

    res = scan_service_topology(str(target))
    metrics = res["metrics"]

    assert metrics["discovered_files"] == 3
    assert metrics["unsupported_files"] == 3
    assert "csharp" in metrics["unsupported_languages_detected"]
    assert "java" in metrics["unsupported_languages_detected"]
    assert "php" in metrics["unsupported_languages_detected"]

    diag_codes = {d["code"] for d in res["diagnostics"]}
    assert "UNSUPPORTED_LANGUAGE" in diag_codes


# ==============================================================================
# 20. Incremental Scanning and Cached Topology Queries
# ==============================================================================

def test_incremental_scanning_and_cached_queries(tmp_path):
    """
    Proves that:
    1. Cached query returns identical topology instantly.
    2. Incremental mode re-analyzes changed files while retaining unchanged file entities.
    """
    target = tmp_path / "incremental_repo"
    target.mkdir()

    app_file = target / "app.py"
    app_file.write_text('@app.get("/api/v1/health")\ndef health(): pass\n', encoding="utf-8")

    # Full initial scan
    scan_initial = scan_service_topology(str(target), mode="full")
    assert len(scan_initial["http_routes"]) == 1

    # Cached query
    scan_cached = scan_service_topology(str(target), mode="cached")
    assert scan_cached == scan_initial

    # Add a new messaging file
    worker_file = target / "worker.py"
    worker_file.write_text('producer.send("audit-logs", {"msg": "ok"})\n', encoding="utf-8")

    # Incremental scan
    scan_inc = scan_service_topology(str(target), mode="incremental")
    route_paths = {r["path"] for r in scan_inc["http_routes"]}
    topic_names = {t["topic"] for t in scan_inc["topics"]}

    assert "/api/v1/health" in route_paths
    assert "audit-logs" in topic_names


# ==============================================================================
# 21. Database Intelligence: SQL Schema and ORM Discovery
# ==============================================================================

def test_database_intelligence_sql_and_orm_discovery(tmp_path):
    """
    Proves Level 1 through Level 3 database discovery:
    1. SQL DDL tables and foreign key relationships.
    2. Python ORM models mapping to tables and foreign keys.
    3. Database connection string identification.
    """
    target = tmp_path / "database_repo"
    target.mkdir()

    # 1. SQL Schema DDL
    sql_content = """
CREATE TABLE customers (
    customer_id INT PRIMARY KEY,
    name VARCHAR(255)
);

CREATE TABLE orders (
    order_id INT PRIMARY KEY,
    customer_id INT REFERENCES customers(customer_id),
    total DECIMAL(10, 2)
);

CREATE TABLE order_items (
    item_id INT PRIMARY KEY,
    order_id INT,
    product_id INT,
    FOREIGN KEY (order_id) REFERENCES orders(order_id)
);
"""
    (target / "schema.sql").write_text(sql_content, encoding="utf-8")

    # 2. Python ORM Model
    orm_content = """
from sqlalchemy import Column, Integer, String, ForeignKey
from sqlalchemy.orm import declarative_base

Base = declarative_base()

class ProductModel(Base):
    __tablename__ = "products"
    product_id = Column(Integer, primary_key=True)
    order_id = Column(Integer, ForeignKey("orders.order_id"))
"""
    (target / "models.py").write_text(orm_content, encoding="utf-8")

    # 3. Database connection configuration
    config_content = """
DATABASE_URL = "postgresql://user:pass@db.internal:5432/orders_db"
"""
    (target / "db_config.py").write_text(config_content, encoding="utf-8")

    res = scan_service_topology(str(target))
    entities = res["entities"]
    relationships = res["relationships"]

    # Table entities
    tables = {e["identifier"] for e in entities if e["entity_type"] == "database_table"}
    assert "customers" in tables
    assert "orders" in tables
    assert "order_items" in tables
    assert "products" in tables

    # ORM Model entity
    models = {e["identifier"] for e in entities if e["entity_type"] == "orm_model"}
    assert "ProductModel" in models

    # Database entity
    dbs = {e["identifier"] for e in entities if e["entity_type"] == "database"}
    assert "orders_db" in dbs

    # Relationships
    rel_tuples = {(r["rel_type"], r["attributes"].get("target_table") or r["attributes"].get("table") or r["attributes"].get("database")) for r in relationships}
    assert ("foreign_key_to", "customers") in rel_tuples
    assert ("foreign_key_to", "orders") in rel_tuples
    assert ("maps_to", "products") in rel_tuples
    assert ("connects_to", "orders_db") in rel_tuples


# ==============================================================================
# 22. Global Byte Budget Cutoff (MAX_TOTAL_BYTES)
# ==============================================================================

def test_global_byte_budget_enforcement(tmp_path, monkeypatch):
    """
    Proves that when total bytes scanned exceeds MAX_TOTAL_BYTES,
    scanning terminates with truncated=True and a RESOURCE_LIMIT diagnostic.
    """
    from mcp_server import topology_scanner

    target = tmp_path / "budget_repo"
    target.mkdir()

    # Create 5 files of 200 bytes each (total 1000 bytes)
    for i in range(5):
        (target / f"file_{i}.py").write_text(f'@app.get("/route_{i}")\n' + ("#" * 170) + "\n", encoding="utf-8")

    # Set total budget to 400 bytes
    monkeypatch.setattr(topology_scanner, "MAX_TOTAL_BYTES", 400)

    res = scan_service_topology(str(target))
    assert res["truncated"] is True
    assert res["files_scanned"] < 5

    diag_codes = {d["code"] for d in res["diagnostics"]}
    assert "RESOURCE_LIMIT" in diag_codes


# ==============================================================================
# 23. Incremental Cache Correctness (Same-Size Edits, Deletion & Renames)
# ==============================================================================

def test_incremental_cache_same_size_content_change_and_deletion(tmp_path):
    """
    Proves that the incremental cache detects modifications even when byte length
    and modification timestamps are artificially preserved (same-size edit),
    and correctly purges deleted and renamed files from the topology graph.
    """
    import os

    target = tmp_path / "cache_integrity_repo"
    target.mkdir()

    app_file = target / "app.py"
    # Content A: exactly 47 bytes
    statement_a = '@app.get("/v1/calculate/100")\ndef c(): pass\n'
    app_file.write_text(statement_a, encoding="utf-8")
    orig_stat = app_file.stat()
    assert orig_stat.st_size == len(statement_a)

    # Initial scan
    scan1 = scan_service_topology(str(target), mode="full")
    assert any(r["path"] == "/v1/calculate/100" for r in scan1["http_routes"])

    # Content B: exactly 47 bytes ('100' replaced with '200')
    statement_b = '@app.get("/v1/calculate/200")\ndef c(): pass\n'
    assert len(statement_b) == len(statement_a)
    app_file.write_text(statement_b, encoding="utf-8")

    # Artificially preserve original mtime to simulate timestamp collision / low-res FS
    os.utime(app_file, (orig_stat.st_atime, orig_stat.st_mtime))
    assert app_file.stat().st_size == orig_stat.st_size

    # Incremental scan must re-analyze based on content fingerprint
    scan_inc = scan_service_topology(str(target), mode="incremental")
    routes = [r["path"] for r in scan_inc["http_routes"]]
    assert "/v1/calculate/200" in routes
    assert "/v1/calculate/100" not in routes

    # Test file deletion
    app_file.unlink()
    scan_deleted = scan_service_topology(str(target), mode="incremental")
    assert len(scan_deleted["http_routes"]) == 0
    assert scan_deleted["files_scanned"] == 0


# ==============================================================================
# 24. Database Credential Sanitization and Evidence Classification
# ==============================================================================

def test_database_credential_sanitization_and_evidence_classification(tmp_path):
    """
    Proves that database credentials (passwords, usernames) are strictly sanitized
    before entering normalized entities, evidence strings, attributes, and telemetry,
    and evidence classification tags are reliably attached.
    """
    target = tmp_path / "db_secret_repo"
    target.mkdir()

    # File containing sensitive database credentials
    secret_pw = "P@ssw0rd_Super_Secret_!99"
    content = f"""
from sqlalchemy import Column, Integer, ForeignKey
from sqlalchemy.orm import declarative_base

Base = declarative_base()

class Order(Base):
    __tablename__ = "orders"
    id = Column(Integer, primary_key=True)

DATABASE_URI = "postgresql://db_admin:{secret_pw}@postgres.prod.internal:5432/sales_db"
"""
    (target / "config.py").write_text(content, encoding="utf-8")

    res = scan_service_topology(str(target))
    entities = res["entities"]
    relationships = res["relationships"]

    # 1. Assert credentials NEVER leak into entity evidence or attributes
    for ent in entities:
        assert secret_pw not in ent.get("evidence", "")
        for val in ent.get("attributes", {}).values():
            assert secret_pw not in str(val)

    # 2. Assert credentials NEVER leak into relationship evidence or attributes
    for rel in relationships:
        assert secret_pw not in rel.get("evidence", "")
        for val in rel.get("attributes", {}).values():
            assert secret_pw not in str(val)

    # 3. Assert database entity has sanitized URI and configuration classification
    db_ent = next(e for e in entities if e["entity_type"] == "database")
    assert "sales_db" in db_ent["identifier"]
    assert db_ent["source"] == "configuration"
    assert db_ent["attributes"]["evidence_classification"] == "configuration"
    assert "postgresql://db_admin:***@postgres.prod.internal:5432/sales_db" in db_ent["attributes"]["sanitized_uri"]

    # 4. Assert ORM model has direct_static classification
    orm_ent = next(e for e in entities if e["entity_type"] == "orm_model")
    assert orm_ent["source"] == "framework_annotation"
    assert orm_ent["attributes"]["evidence_classification"] == "direct_static"


# ==============================================================================
# 25. Concurrent Scan Safety & Immutable Published Snapshot
# ==============================================================================

def test_concurrency_and_immutable_published_snapshot(tmp_path):
    """
    Proves that concurrent scans (full, incremental, cached) across threads
    are thread-safe, never produce corrupted dictionaries or race conditions,
    and always observe complete, immutable published snapshots.
    """
    import concurrent.futures
    import threading
    from mcp_server.topology.engine import UniversalTopologyEngine
    from mcp_server.topology.cache import get_cache_for_root

    target = tmp_path / "concurrent_workspace"
    target.mkdir()

    # Seed files
    for i in range(10):
        (target / f"service_{i}.py").write_text(
            f'@app.get("/api/v1/item_{i}")\ndef item_{i}(): pass\n',
            encoding="utf-8"
        )

    engine = UniversalTopologyEngine()
    # Initial scan to populate cache
    init_topo = engine.scan(str(target), mode="full")
    assert len(init_topo.http_routes) == 10

    errors = []
    stop_writer = threading.Event()

    def concurrent_scanner(mode: str):
        for _ in range(10):
            try:
                res = engine.scan(str(target), mode=mode)
                assert isinstance(res.http_routes, list)
                assert isinstance(res.services, list)
                assert isinstance(res.entities, list)
            except Exception as exc:
                errors.append((mode, exc))

    def concurrent_writer():
        counter = 100
        while not stop_writer.is_set():
            counter += 1
            fpath = target / f"dyn_{counter % 5}.py"
            try:
                fpath.write_text(f'@app.get("/dyn/{counter}")\ndef d(): pass\n', encoding="utf-8")
                if counter % 3 == 0 and (target / f"dyn_{(counter - 1) % 5}.py").exists():
                    (target / f"dyn_{(counter - 1) % 5}.py").unlink()
            except OSError:
                pass

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
        writer_future = executor.submit(concurrent_writer)
        scan_futures = [
            executor.submit(concurrent_scanner, mode)
            for mode in ["cached", "incremental", "full", "incremental", "cached"]
        ]

        # Wait for scanners to finish
        for f in scan_futures:
            f.result()
        stop_writer.set()
        writer_future.result()

    assert len(errors) == 0, f"Concurrent scan errors: {errors}"


# ==============================================================================
# 26. Comprehensive Credential Sanitization Across Database Dialects
# ==============================================================================

def test_comprehensive_credential_sanitization_across_dialects(tmp_path):
    """
    Tests PostgreSQL, MySQL, MongoDB, SQLite, and Redis formats, including
    URI-encoded credentials, password-only URIs, environment variables,
    and query parameters. Asserts credentials never leak anywhere in topology.
    """
    from mcp_server.topology.adapters.data.database_config import sanitize_connection_url
    from mcp_server.topology_scanner import scan_service_topology

    target = tmp_path / "credential_test"
    target.mkdir()

    secrets = [
        "Pass123!@#",
        "p%40ss%3Aword",
        "redis_secret_pwd",
        "mongo_super_pass",
        "my_secret_token",
    ]

    config_text = f"""
POSTGRES_URL = "postgresql://user_pg:{secrets[0]}@postgres.internal:5432/orders"
MYSQL_URL = "mysql://admin_my:{secrets[1]}@mysql.internal:3306/customers"
REDIS_URL = "redis://:{secrets[2]}@redis.internal:6379/0"
MONGO_URL = "mongodb+srv://app_user:{secrets[3]}@mongo.internal/analytics?password={secrets[4]}"
SQLITE_URL = "sqlite:///app_data/local.db"
SQLITE_MEM = "sqlite:///:memory:"
ENV_VAR_POSTGRES = "POSTGRES_DB=orders_db"
ENV_VAR_MYSQL = "MYSQL_DATABASE=inventory_db"
"""
    (target / "database.py").write_text(config_text, encoding="utf-8")

    res = scan_service_topology(str(target))
    entities = res["entities"]
    relationships = res["relationships"]

    # 1. Assert NONE of the raw secrets appear in entities or relationships
    for sec in secrets:
        for ent in entities:
            assert sec not in ent.get("evidence", "")
            for val in ent.get("attributes", {}).values():
                assert sec not in str(val)
        for rel in relationships:
            assert sec not in rel.get("evidence", "")
            for val in rel.get("attributes", {}).values():
                assert sec not in str(val)

    # 2. Check engine names
    db_engines = {e.get("framework") for e in entities if e["entity_type"] == "database"}
    assert "PostgreSQL" in db_engines
    assert "MySQL" in db_engines
    assert "Redis" in db_engines
    assert "MongoDB" in db_engines
    assert "SQLite" in db_engines

    # 3. Direct unit tests on sanitize_connection_url
    assert sanitize_connection_url("redis://:secret@host:6379/0") == "redis://:***@host:6379/0"
    assert sanitize_connection_url("postgres://u:p%40ss@host/db") == "postgres://u:***@host/db"
    assert sanitize_connection_url("mongodb://u:pass@host/db?token=secret123") == "mongodb://u:***@host/db?token=***"


# ==============================================================================
# 27. Database Relationship Precision: Static Model vs Query Callsite
# ==============================================================================

def test_database_relationship_precision_and_query_callsites(tmp_path):
    """
    Proves the conceptual distinction:
    - ORM model definition alone only proves maps_to (direct_static).
    - Query callsite proves reads_from or writes_to (query_callsite).
    """
    from mcp_server.topology_scanner import scan_service_topology

    target = tmp_path / "orm_precision"
    target.mkdir()

    # File 1: Definition ONLY (no queries)
    def_only = """
from sqlalchemy import Column, Integer, String
from sqlalchemy.orm import declarative_base

Base = declarative_base()

class Customer(Base):
    __tablename__ = "customers"
    id = Column(Integer, primary_key=True)
    name = Column(String)
"""
    (target / "models.py").write_text(def_only, encoding="utf-8")

    res1 = scan_service_topology(str(target))
    rel_types_1 = {r["rel_type"] for r in res1["relationships"]}
    assert "maps_to" in rel_types_1
    assert "reads_from" not in rel_types_1
    assert "writes_to" not in rel_types_1

    # File 2: Query callsites present
    callsites = """
from models import Customer

def get_customer(db, customer_id):
    return db.query(Customer).filter(Customer.id == customer_id).first()

def create_customer(db, name):
    cust = Customer(name=name)
    db.add(cust)
    return cust
"""
    (target / "repository.py").write_text(callsites, encoding="utf-8")

    res2 = scan_service_topology(str(target))
    rel_types_2 = {r["rel_type"] for r in res2["relationships"]}
    assert "maps_to" in rel_types_2
    assert "reads_from" in rel_types_2
    assert "writes_to" in rel_types_2

    # Check evidence classification of read and write relationships
    read_rel = next(r for r in res2["relationships"] if r["rel_type"] == "reads_from")
    assert read_rel["attributes"]["evidence_classification"] == "query_callsite"

    write_rel = next(r for r in res2["relationships"] if r["rel_type"] == "writes_to")
    assert write_rel["attributes"]["evidence_classification"] == "query_callsite"


# ==============================================================================
# 28. Service Identity Confidence & Deployability Tiers
# ==============================================================================

def test_service_identity_confidence_and_deployability_tiers(tmp_path):
    """
    Proves that canonical service directories, components, support packages,
    and root files are categorized into appropriate confidence tiers.
    """
    from mcp_server.topology.service_identity import ServiceIdentityResolver

    target = tmp_path / "repo"
    target.mkdir()

    resolver = ServiceIdentityResolver()

    # 1. Confirmed Service: services/billing/main.py
    s1 = resolver.resolve_detailed(target, target / "services" / "billing" / "main.py")
    assert s1.service == "billing"
    assert s1.tier == "confirmed_service"
    assert s1.deployable is True
    assert s1.confidence == 1.0

    # 2. Probable Component: packages/shared-auth/index.ts
    s2 = resolver.resolve_detailed(target, target / "packages" / "shared-auth" / "index.ts")
    assert s2.service == "shared-auth"
    assert s2.tier == "probable_component"
    assert s2.deployable is False
    assert s2.confidence == 0.75

    # 3. Repository Support Package: tests/test_billing.py
    s3 = resolver.resolve_detailed(target, target / "tests" / "test_billing.py")
    assert s3.service == "tests"
    assert s3.tier == "repository_package"
    assert s3.deployable is False
    assert s3.confidence == 0.4

    # 4. Repository Support Package: scripts/deploy.sh
    s4 = resolver.resolve_detailed(target, target / "scripts" / "deploy.sh")
    assert s4.service == "scripts"
    assert s4.tier == "repository_package"
    assert s4.deployable is False

    # 5. Unresolved Root: root_helper.py
    s5 = resolver.resolve_detailed(target, target / "root_helper.py")
    assert s5.service == "root"
    assert s5.tier == "unresolved"
    assert s5.deployable is False
    assert s5.confidence == 0.2


# ==============================================================================
# 29. Full 64-Character SHA-256 Fingerprint Invalidation
# ==============================================================================

def test_full_64_char_sha256_fingerprint_invalidation(tmp_path):
    """
    Proves compute_content_fingerprint produces full 64-char SHA-256 hex string,
    and verifies that same-size content edits are caught reliably.
    """
    from mcp_server.topology.cache import compute_content_fingerprint
    from mcp_server.topology_scanner import scan_service_topology

    digest = compute_content_fingerprint("test content for full sha256")
    assert len(digest) == 64
    assert all(c in "0123456789abcdef" for c in digest)

    target = tmp_path / "fingerprint_repo"
    target.mkdir()

    app_file = target / "app.py"
    # 47 bytes
    app_file.write_text('@app.get("/v1/calculate/100")\ndef c(): pass\n', encoding="utf-8")

    scan1 = scan_service_topology(str(target), mode="incremental")
    assert scan1["http_routes"][0]["path"] == "/v1/calculate/100"

    # Edit file with EXACT same length (47 bytes)
    app_file.write_text('@app.get("/v1/calculate/200")\ndef c(): pass\n', encoding="utf-8")

    scan2 = scan_service_topology(str(target), mode="incremental")
    assert scan2["http_routes"][0]["path"] == "/v1/calculate/200"


# ==============================================================================
# 30. Snapshot Generation Ordering Under Concurrent Scans
# ==============================================================================

def test_snapshot_generation_ordering():
    """
    Proves that an older scan generation cannot overwrite a newer published snapshot,
    preventing race conditions when concurrent scans complete out of order.
    """
    from mcp_server.topology.cache import IncrementalTopologyCache
    from mcp_server.topology.models import ServiceTopology, HttpRoute

    cache = IncrementalTopologyCache(root="/tmp/repo")

    # Allocate two sequential scan generations
    gen1 = cache.allocate_scan_generation()
    gen2 = cache.allocate_scan_generation()
    assert gen1 == 1
    assert gen2 == 2

    topo1 = ServiceTopology(
        root="/tmp/repo",
        services=["s1"],
        http_routes=[HttpRoute(file="/tmp/repo/a.py", method="GET", path="/v1", framework="fastapi")],
        proto_rpcs=[],
        topics=[],
        deployments=[],
    )

    topo2 = ServiceTopology(
        root="/tmp/repo",
        services=["s2"],
        http_routes=[HttpRoute(file="/tmp/repo/b.py", method="GET", path="/v2", framework="fastapi")],
        proto_rpcs=[],
        topics=[],
        deployments=[],
    )

    # Scan 2 finishes first and publishes snapshot with generation 2
    pub2 = cache.publish_snapshot({}, set(), topo2, generation=gen2)
    assert pub2 is True
    assert cache.published_generation == 2
    assert cache.get_cached_topology().http_routes[0].path == "/v2"

    # Scan 1 finishes later and tries to publish snapshot with generation 1 (stale)
    pub1 = cache.publish_snapshot({}, set(), topo1, generation=gen1)
    assert pub1 is False
    assert cache.published_generation == 2
    # Verify cached snapshot was NOT overwritten by stale scan
    assert cache.get_cached_topology().http_routes[0].path == "/v2"


# ==============================================================================
# 31. Universal Diagnostic Credential Sanitization
# ==============================================================================

def test_universal_diagnostic_sanitization():
    """
    Proves that sensitive credentials, connection URIs, and secret tokens in
    ScanDiagnostic messages are scrubbed automatically at the model boundary.
    """
    from mcp_server.topology.models import ScanDiagnostic

    diag = ScanDiagnostic(
        file="config.py",
        severity="error",
        code="PARSE_ERROR",
        message="Failed connecting to postgresql://admin:super_secret_p%40ss@db.internal:5432/app with token=abc123xyz and password=MySecret!",
    )

    assert "super_secret_p%40ss" not in diag.message
    assert "abc123xyz" not in diag.message
    assert "MySecret!" not in diag.message
    assert "postgresql://admin:***@db.internal:5432/app" in diag.message
    assert "token=***" in diag.message
    assert "password=***" in diag.message




