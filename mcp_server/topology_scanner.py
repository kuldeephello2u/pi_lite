"""Deterministic microservice topology scanner for Pi Lite.

This module lives at the MCP edge layer, providing deterministic, bounded,
static discovery of microservice topology (HTTP routes, RPCs, topics, and deployments)
independent of the core graph indexing substrate.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass, asdict
import os
from pathlib import Path
import json
import re
from typing import Any, Iterable

IGNORE_DIRS = {
    ".git", "target", "node_modules", ".pi_lite", "venv", ".venv",
    "__pycache__", "dist", "build", ".pytest_cache", "coverage", "tmp", "logs",
    ".worktrees",
}
SOURCE_EXTS = {".py", ".js", ".jsx", ".ts", ".tsx", ".go", ".rs"}
CONTRACT_EXTS = {".proto", ".graphql", ".gql", ".json", ".yaml", ".yml"}
MAX_FILE_BYTES = 1_000_000
MAX_FILES = 10_000


@dataclass(frozen=True)
class HttpRoute:
    file: str
    method: str
    path: str
    framework: str


@dataclass(frozen=True)
class ProtoRpc:
    file: str
    service: str
    rpc: str
    request: str | None
    response: str | None


@dataclass(frozen=True)
class MessageTopic:
    file: str
    topic: str
    role: str
    protocol: str
    destination_type: str = "topic"  # "topic" | "queue" | "routing_key" | "channel"


@dataclass(frozen=True)
class DeploymentUnit:
    file: str
    kind: str
    name: str
    image: str | None = None


@dataclass(frozen=True)
class ServiceTopology:
    root: str
    services: list[str]
    http_routes: list[HttpRoute]
    proto_rpcs: list[ProtoRpc]
    topics: list[MessageTopic]
    deployments: list[DeploymentUnit]
    files_scanned: int
    truncated: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "root": self.root,
            "services": self.services,
            "http_routes": [asdict(x) for x in self.http_routes],
            "proto_rpcs": [asdict(x) for x in self.proto_rpcs],
            "topics": [asdict(x) for x in self.topics],
            "deployments": [asdict(x) for x in self.deployments],
            "files_scanned": self.files_scanned,
            "truncated": self.truncated,
        }


def _is_ignored(root: Path, path: Path) -> bool:
    """
    Evaluates whether a path is excluded relative to the workspace root.
    Ensures parent directories outside the workspace (e.g. /tmp/pytest-...)
    do not accidentally trigger exclusion.
    """
    try:
        rel = path.relative_to(root)
    except ValueError:
        rel = path
    return any(part in IGNORE_DIRS for part in rel.parts)


def _iter_candidate_files(root: Path) -> Iterable[Path]:
    seen = 0
    canon_root = root.resolve()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dp = Path(dirpath)
        # Filter subdirectories in-place: skip symlinked directories and ignored paths
        filtered_dirs = []
        for d in dirnames:
            sub = dp / d
            if sub.is_symlink():
                # Explicit safety policy: Do not traverse symlinked directories
                continue
            if not _is_ignored(root, sub):
                filtered_dirs.append(d)
        dirnames[:] = filtered_dirs

        for fname in sorted(filenames):
            if seen >= MAX_FILES:
                return
            file_path = dp / fname

            # Enforce symlink safety policy for files
            if file_path.is_symlink():
                try:
                    resolved = file_path.resolve(strict=True)
                except (OSError, RuntimeError):
                    # Skip broken symlinks or recursive loops
                    continue
                try:
                    resolved.relative_to(canon_root)
                except ValueError:
                    # Target resolves outside workspace boundary: refuse to scan
                    continue
                if not resolved.is_file():
                    continue
            elif not file_path.is_file():
                continue

            if _is_ignored(root, file_path):
                continue

            name = fname.lower()
            if file_path.suffix in SOURCE_EXTS or file_path.suffix in CONTRACT_EXTS or name.startswith("dockerfile"):
                seen += 1
                yield file_path


def _read_text(path: Path) -> str:
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return ""
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def _rel(root: Path, path: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def _infer_service_from_path(path: Path) -> str:
    parts = [p for p in path.parts if p not in {"src", "app", "lib", "server", "api"}]
    for marker in ("services", "apps", "packages"):
        if marker in parts:
            idx = parts.index(marker)
            if idx + 1 < len(parts):
                return parts[idx + 1]
    return parts[0] if parts else "root"


# ==============================================================================
# Python AST Route Visitor (FastAPI & Flask)
# ==============================================================================

class _PythonRouteVisitor(ast.NodeVisitor):
    def __init__(self, rel_path: str):
        self.rel_path = rel_path
        self.routes: list[HttpRoute] = []

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._check_decorators(node.decorator_list)
        self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._check_decorators(node.decorator_list)
        self.generic_visit(node)

    def _check_decorators(self, decorators: list[ast.expr]) -> None:
        for dec in decorators:
            if not isinstance(dec, ast.Call):
                continue
            if not isinstance(dec.func, ast.Attribute):
                continue

            receiver = dec.func.value
            method_name = dec.func.attr.lower()

            # 1. Standard HTTP methods: .get, .post, .put, .delete, .patch, .options, .head
            if method_name in {"get", "post", "put", "delete", "patch", "options", "head"}:
                path_val = self._extract_path(dec)
                if path_val:
                    framework = "FastAPI"
                    if isinstance(receiver, ast.Name) and receiver.id in {"bp", "blueprint"}:
                        framework = "Flask"
                    self.routes.append(HttpRoute(self.rel_path, method_name.upper(), path_val, framework))

            # 2. Flask @app.route("/path", methods=[...])
            elif method_name == "route":
                path_val = self._extract_path(dec)
                if path_val:
                    methods = self._extract_methods(dec) or ["GET"]
                    for m in methods:
                        self.routes.append(HttpRoute(self.rel_path, m.upper(), path_val, "Flask"))

            # 3. FastAPI @app.api_route("/path", methods=[...])
            elif method_name == "api_route":
                path_val = self._extract_path(dec)
                if path_val:
                    methods = self._extract_methods(dec) or ["GET"]
                    for m in methods:
                        self.routes.append(HttpRoute(self.rel_path, m.upper(), path_val, "FastAPI"))

    def _extract_path(self, call_node: ast.Call) -> str | None:
        if call_node.args and isinstance(call_node.args[0], ast.Constant) and isinstance(call_node.args[0].value, str):
            return call_node.args[0].value
        for kw in call_node.keywords:
            if kw.arg in {"path", "rule"} and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                return kw.value.value
        return None

    def _extract_methods(self, call_node: ast.Call) -> list[str]:
        methods = []
        for kw in call_node.keywords:
            if kw.arg == "methods":
                if isinstance(kw.value, (ast.List, ast.Tuple)):
                    for elt in kw.value.elts:
                        if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                            methods.append(elt.value)
        return methods


def _scan_http_routes(root: Path, path: Path, text: str) -> list[HttpRoute]:
    rel = _rel(root, path)
    routes: list[HttpRoute] = []

    # 1. Python AST Route Extraction (FastAPI & Flask)
    if path.suffix == ".py":
        try:
            tree = ast.parse(text, filename=rel)
            visitor = _PythonRouteVisitor(rel)
            visitor.visit(tree)
            return visitor.routes
        except (SyntaxError, ValueError):
            return []

    # 2. Express (JavaScript / TypeScript)
    elif path.suffix in {".js", ".jsx", ".ts", ".tsx"}:
        # Only parse if file references express
        if "express" in text or "Router" in text:
            # Discover declared routers: const custom = express.Router();
            custom_routers = set(re.findall(r"\b(?:const|let|var)\s+(\w+)\s*=\s*(?:express\.)?Router\(", text))
            router_names = {"app", "router"}.union(custom_routers)
            router_pat = "|".join(re.escape(name) for name in router_names)

            regex = re.compile(
                rf"\b({router_pat})\.(get|post|put|patch|delete|options|head)\(\s*[\"']([^\"']+)[\"']",
                re.I,
            )
            for m in regex.finditer(text):
                routes.append(HttpRoute(rel, m.group(2).upper(), m.group(3), "Express"))

    # 3. Go (net/http and Gin)
    elif path.suffix == ".go":
        # Standard net/http
        for m in re.finditer(r"\bhttp\.(?:HandleFunc|Handle)\(\s*[\"']([^\"']+)[\"']", text):
            routes.append(HttpRoute(rel, "ANY", m.group(1), "Go"))

        # Gin framework routes
        if "gin" in text:
            gin_routers = set(re.findall(r"\b(\w+)\s*:?=\s*gin\.(?:Default|New)\(", text))
            router_names = {"r", "router", "engine", "api", "group"}.union(gin_routers)
            router_pat = "|".join(re.escape(name) for name in router_names)
            regex = re.compile(
                rf"\b({router_pat})\.(GET|POST|PUT|PATCH|DELETE|OPTIONS|HEAD)\(\s*[\"']([^\"']+)[\"']"
            )
            for m in regex.finditer(text):
                routes.append(HttpRoute(rel, m.group(2).upper(), m.group(3), "Go"))

    # 4. Rust (Axum and Actix-web)
    elif path.suffix == ".rs":
        # Filter out line comments
        clean_lines = [line for line in text.splitlines() if not line.strip().startswith("//")]
        clean_text = "\n".join(clean_lines)

        # Axum router
        for m in re.finditer(r"\.route\(\s*[\"']([^\"']+)[\"']\s*,\s*(?:axum_)?(get|post|put|patch|delete)", clean_text):
            routes.append(HttpRoute(rel, m.group(2).upper(), m.group(1), "Rust"))

        # Actix macros: #[get("/path")], #[post("/path")]
        for m in re.finditer(r"#\[(?:actix_web::)?(get|post|put|patch|delete|head)\(\s*[\"']([^\"']+)[\"']\s*\)\]", clean_text):
            routes.append(HttpRoute(rel, m.group(1).upper(), m.group(2), "Rust"))

        # Actix route attribute: #[route("/path", method = "GET")]
        for m in re.finditer(r"#\[(?:actix_web::)?route\(\s*[\"']([^\"']+)[\"']\s*,\s*method\s*=\s*[\"']([A-Za-z]+)[\"']\s*\)\]", clean_text):
            routes.append(HttpRoute(rel, m.group(2).upper(), m.group(1), "Rust"))

    return routes


def _scan_proto(root: Path, path: Path, text: str) -> list[ProtoRpc]:
    rel = _rel(root, path)
    rpcs: list[ProtoRpc] = []

    # Strip line comments before parsing
    clean_lines = [line for line in text.splitlines() if not line.strip().startswith("//")]
    clean_text = "\n".join(clean_lines)

    for service_match in re.finditer(r"\bservice\s+(\w+)\s*\{(?P<body>.*?)\}", clean_text, re.S):
        service = service_match.group(1)
        body = service_match.group("body")
        for rpc in re.finditer(r"\brpc\s+(\w+)\s*\(\s*([^)]+)\s*\)\s*returns\s*\(\s*([^)]+)\s*\)", body):
            req = rpc.group(2).strip()
            res = rpc.group(3).strip()
            rpcs.append(ProtoRpc(rel, service, rpc.group(1), req, res))
    return rpcs


# ==============================================================================
# Python AST Topic Visitor (Kafka, RabbitMQ, Redis)
# ==============================================================================

class _PythonTopicVisitor(ast.NodeVisitor):
    def __init__(self, rel_path: str):
        self.rel_path = rel_path
        self.topics: list[MessageTopic] = []

    def visit_Call(self, node: ast.Call) -> None:
        if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
            receiver = node.func.value.id.lower()
            method = node.func.attr.lower()

            # 1. Kafka: producer.send("topic", ...), producer.produce("topic", ...)
            if receiver in {"producer", "kafka_producer", "kafka"} and method in {"send", "produce"}:
                topic = self._extract_first_str_arg(node)
                if topic:
                    self.topics.append(MessageTopic(self.rel_path, topic, "publish", "kafka", destination_type="topic"))

            # Kafka: consumer.subscribe(["topic", ...])
            elif receiver in {"consumer", "kafka_consumer"} and method == "subscribe":
                topic = self._extract_str_or_list_first(node)
                if topic:
                    self.topics.append(MessageTopic(self.rel_path, topic, "consume", "kafka", destination_type="topic"))

            # 2. RabbitMQ: channel.basic_publish(..., routing_key="topic")
            elif receiver in {"channel", "ch"} and method == "basic_publish":
                topic = self._extract_kw_arg(node, "routing_key") or self._extract_first_str_arg(node)
                if topic:
                    self.topics.append(MessageTopic(self.rel_path, topic, "publish", "rabbitmq", destination_type="routing_key"))

            # RabbitMQ: channel.basic_consume(..., queue="topic")
            elif receiver in {"channel", "ch"} and method == "basic_consume":
                topic = self._extract_kw_arg(node, "queue") or self._extract_first_str_arg(node)
                if topic:
                    self.topics.append(MessageTopic(self.rel_path, topic, "consume", "rabbitmq", destination_type="queue"))

            # 3. Redis: redis.publish("channel", ...)
            elif receiver in {"redis", "redis_client", "r", "client"} and method == "publish":
                topic = self._extract_first_str_arg(node)
                if topic:
                    self.topics.append(MessageTopic(self.rel_path, topic, "publish", "redis", destination_type="channel"))

            # Redis: pubsub.subscribe("channel")
            elif receiver in {"pubsub", "p"} and method == "subscribe":
                topic = self._extract_first_str_arg(node)
                if topic:
                    self.topics.append(MessageTopic(self.rel_path, topic, "consume", "redis", destination_type="channel"))

        self.generic_visit(node)

    def _extract_first_str_arg(self, call_node: ast.Call) -> str | None:
        if call_node.args and isinstance(call_node.args[0], ast.Constant) and isinstance(call_node.args[0].value, str):
            return call_node.args[0].value
        return None

    def _extract_kw_arg(self, call_node: ast.Call, kw_name: str) -> str | None:
        for kw in call_node.keywords:
            if kw.arg == kw_name and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                return kw.value.value
        return None

    def _extract_str_or_list_first(self, call_node: ast.Call) -> str | None:
        if not call_node.args:
            return None
        arg = call_node.args[0]
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            return arg.value
        if isinstance(arg, (ast.List, ast.Tuple)) and arg.elts:
            first = arg.elts[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                return first.value
        return None


def _scan_topics(root: Path, path: Path, text: str) -> list[MessageTopic]:
    """
    Extracts message broker topics with strict client-context awareness
    to reject false positives (sockets, generic event emitters, error logs, dictionary lookups).
    """
    rel = _rel(root, path)
    topics: list[MessageTopic] = []

    # 1. Python AST parsing
    if path.suffix == ".py":
        try:
            tree = ast.parse(text, filename=rel)
            visitor = _PythonTopicVisitor(rel)
            visitor.visit(tree)
            return visitor.topics
        except (SyntaxError, ValueError):
            return []

    # 2. Non-Python (JS/TS, Go, etc.) regex passes with strict client prefixes
    kafka_patterns = [
        (r"\b(?:kafka_producer|producer)\.(?:send|produce)\(\s*[\"']([A-Za-z0-9_.:/-]+)[\"']", "publish", "kafka", "topic"),
        (r"\b(?:kafka_consumer|consumer)\.subscribe\(\s*\[?\s*[\"']([A-Za-z0-9_.:/-]+)[\"']", "consume", "kafka", "topic"),
    ]
    for pat, role, proto, dest_type in kafka_patterns:
        for m in re.finditer(pat, text):
            topics.append(MessageTopic(rel, m.group(1), role, proto, destination_type=dest_type))

    rabbitmq_patterns = [
        (r"\bchannel\.basic_publish\([^)]*routing_key\s*=\s*[\"']([A-Za-z0-9_.:/-]+)[\"']", "publish", "rabbitmq", "routing_key"),
        (r"\bchannel\.basic_consume\([^)]*queue\s*=\s*[\"']([A-Za-z0-9_.:/-]+)[\"']", "consume", "rabbitmq", "queue"),
    ]
    for pat, role, proto, dest_type in rabbitmq_patterns:
        for m in re.finditer(pat, text):
            topics.append(MessageTopic(rel, m.group(1), role, proto, destination_type=dest_type))

    redis_patterns = [
        (r"\b(?:redis|redis_client|r|client)\.publish\(\s*[\"']([A-Za-z0-9_.:/-]+)[\"']", "publish", "redis", "channel"),
        (r"\b(?:pubsub|p)\.subscribe\(\s*[\"']([A-Za-z0-9_.:/-]+)[\"']", "consume", "redis", "channel"),
    ]
    for pat, role, proto, dest_type in redis_patterns:
        for m in re.finditer(pat, text):
            topics.append(MessageTopic(rel, m.group(1), role, proto, destination_type=dest_type))

    return topics


def _scan_deployments(root: Path, path: Path, text: str) -> list[DeploymentUnit]:
    rel = _rel(root, path)
    name = path.name.lower()
    units: list[DeploymentUnit] = []

    # 1. Docker Compose (tolerating any valid space indentation, anchors, quotes, and comments)
    if name.startswith("docker-compose") or "docker-compose" in rel:
        lines = text.splitlines()
        in_services = False
        service_indent: int | None = None

        for line in lines:
            clean = line.strip()
            # Ignore empty lines and full-line comments
            if not clean or clean.startswith("#"):
                continue

            # Check for top-level services: header
            if re.match(r"^services:\s*(?:#.*)?$", line):
                in_services = True
                service_indent = None
                continue

            # If inside services and another top-level section starts, exit services
            if in_services and re.match(r"^[a-zA-Z0-9_.-]+:\s*(?:#.*)?$", line):
                in_services = False
                continue

            if in_services:
                # Ignore YAML anchor definition or merge keys inside services (e.g. <<: *anchor)
                if clean.startswith("<<:") or clean.startswith("&") or clean.startswith("*"):
                    continue

                # Detect the indentation level of the first service definition
                if service_indent is None:
                    m_indent = re.match(r"^(\s+)[\"']?[a-zA-Z0-9_.-]+[\"']?:\s*(?:#.*)?$", line)
                    if m_indent:
                        service_indent = len(m_indent.group(1))

                if service_indent is not None:
                    pat = rf"^ {{{service_indent}}}[\"']?([a-zA-Z0-9_.-]+)[\"']?:\s*(?:#.*)?$"
                    m = re.match(pat, line)
                    if m:
                        svc_name = m.group(1)
                        # Ensure service name is not an anchor merge key
                        if svc_name not in {"<<", "labels", "environment", "image"}:
                            units.append(DeploymentUnit(rel, "compose_service", svc_name))

    # 2. Kubernetes manifests (supporting multi-document YAML, comments, quotes, and intervening metadata)
    if path.suffix in {".yaml", ".yml"} and not ("docker-compose" in name or "docker-compose" in rel):
        # Split on YAML document boundaries
        documents = re.split(r"^---\s*$", text, flags=re.M)
        for doc in documents:
            clean_doc_lines = [l for l in doc.splitlines() if not l.strip().startswith("#")]
            clean_doc = "\n".join(clean_doc_lines)

            m_kind = re.search(r"^kind:\s*[\"']?([A-Za-z]+)[\"']?\s*$", clean_doc, re.M)
            if not m_kind:
                continue
            kind = m_kind.group(1)

            # Extract name inside metadata block allowing any intervening fields
            m_meta = re.search(r"^metadata:\s*\n(?:\s+.*\n)*?\s+name:\s*[\"']?([A-Za-z0-9_.-]+)[\"']?\s*$", clean_doc, re.M)
            m_image = re.search(r"^\s*image:\s*[\"']?([^\s\"']+)[\"']?\s*$", clean_doc, re.M)

            if m_meta:
                units.append(DeploymentUnit(
                    rel,
                    kind,
                    m_meta.group(1),
                    m_image.group(1) if m_image else None,
                ))

    # 3. Dockerfile
    if name.startswith("dockerfile"):
        units.append(DeploymentUnit(rel, "dockerfile", _infer_service_from_path(path)))

    return units


def scan_service_topology(root_path: str = ".") -> dict[str, Any]:
    root = Path(root_path).resolve()
    services: set[str] = set()
    routes: list[HttpRoute] = []
    rpcs: list[ProtoRpc] = []
    topics: list[MessageTopic] = []
    deployments: list[DeploymentUnit] = []
    files = 0

    for path in _iter_candidate_files(root):
        files += 1
        services.add(_infer_service_from_path(path.relative_to(root) if path.is_relative_to(root) else path))
        text = _read_text(path)
        if not text:
            continue
        if path.suffix in SOURCE_EXTS:
            routes.extend(_scan_http_routes(root, path, text))
            topics.extend(_scan_topics(root, path, text))
        if path.suffix == ".proto":
            rpcs.extend(_scan_proto(root, path, text))
        if path.suffix in {".yaml", ".yml"} or path.name.lower().startswith("dockerfile"):
            deployments.extend(_scan_deployments(root, path, text))

    topology = ServiceTopology(
        root=str(root),
        services=sorted(services),
        http_routes=sorted(routes, key=lambda x: (x.file, x.method, x.path)),
        proto_rpcs=sorted(rpcs, key=lambda x: (x.file, x.service, x.rpc)),
        topics=sorted(topics, key=lambda x: (x.file, x.topic, x.role)),
        deployments=sorted(deployments, key=lambda x: (x.file, x.kind, x.name)),
        files_scanned=files,
        truncated=files >= MAX_FILES,
    )
    return topology.to_dict()


def query_api_contracts(root_path: str = ".") -> dict[str, Any]:
    topo = scan_service_topology(root_path)
    return {
        "root": topo["root"],
        "http_routes": topo["http_routes"],
        "proto_rpcs": topo["proto_rpcs"],
        "topics": topo["topics"],
        "files_scanned": topo["files_scanned"],
        "truncated": topo["truncated"],
    }


def trace_service_dependencies(root_path: str = ".", service: str | None = None) -> dict[str, Any]:
    topo = scan_service_topology(root_path)
    selected = service.lower() if service else None
    def related(item: dict[str, Any]) -> bool:
        if not selected:
            return True
        return selected in item.get("file", "").lower() or selected in item.get("name", "").lower()
    return {
        "root": topo["root"],
        "service": service,
        "deployments": [d for d in topo["deployments"] if related(d)],
        "http_routes": [r for r in topo["http_routes"] if related(r)],
        "proto_rpcs": [r for r in topo["proto_rpcs"] if related(r)],
        "topics": [t for t in topo["topics"] if related(t)],
    }


def dumps_compact(data: dict[str, Any]) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"))
