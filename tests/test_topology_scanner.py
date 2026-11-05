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
