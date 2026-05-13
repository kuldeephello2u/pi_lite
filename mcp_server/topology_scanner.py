"""Deterministic microservice topology scanner for Pi Lite.

This module intentionally lives at the MCP edge, not inside the Rust graph
substrate. It extracts high-signal service/API/deployment topology using
bounded, regex-based passes over known config and source files.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from pathlib import Path
import json
import re
from typing import Any, Iterable

IGNORE_DIRS = {
    ".git", "target", "node_modules", ".pi_lite", "venv", ".venv",
    "__pycache__", "dist", "build", ".pytest_cache", "coverage", "tmp", "logs",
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


@dataclass(frozen=True)
class DeploymentUnit:
    file: str
    kind: str
    name: str
    image: str | None = None


@dataclass(frozen=True)
class RedisIngress:
    file: str
    operation: str
    key_or_channel: str
    role: str


@dataclass(frozen=True)
class ZmqFlow:
    file: str
    socket_kind: str
    endpoint: str
    role: str


@dataclass(frozen=True)
class WebSocketEndpoint:
    file: str
    path: str
    framework: str


@dataclass(frozen=True)
class BackgroundWorker:
    file: str
    name: str
    framework: str
    schedule: str | None = None


@dataclass(frozen=True)
class ServiceTopology:
    root: str
    services: list[str]
    http_routes: list[HttpRoute]
    proto_rpcs: list[ProtoRpc]
    topics: list[MessageTopic]
    deployments: list[DeploymentUnit]
    redis_ingress: list[RedisIngress]
    zmq_flows: list[ZmqFlow]
    websocket_endpoints: list[WebSocketEndpoint]
    background_workers: list[BackgroundWorker]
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
            "redis_ingress": [asdict(x) for x in self.redis_ingress],
            "zmq_flows": [asdict(x) for x in self.zmq_flows],
            "websocket_endpoints": [asdict(x) for x in self.websocket_endpoints],
            "background_workers": [asdict(x) for x in self.background_workers],
            "files_scanned": self.files_scanned,
            "truncated": self.truncated,
        }


def _is_ignored(path: Path) -> bool:
    return any(part in IGNORE_DIRS for part in path.parts)


def _iter_candidate_files(root: Path) -> Iterable[Path]:
    seen = 0
    for path in root.rglob("*"):
        if seen >= MAX_FILES:
            break
        if not path.is_file() or _is_ignored(path):
            continue
        name = path.name.lower()
        if path.suffix in SOURCE_EXTS or path.suffix in CONTRACT_EXTS or name.startswith("dockerfile"):
            seen += 1
            yield path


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
    for marker in ("services", "apps", "packages", "planes", "backend", "workers"):
        if marker in parts:
            idx = parts.index(marker)
            if idx + 1 < len(parts):
                return parts[idx + 1]
    return parts[0] if parts else "root"


def _scan_http_routes(root: Path, path: Path, text: str) -> list[HttpRoute]:
    rel = _rel(root, path)
    routes: list[HttpRoute] = []
    patterns = [
        ("FastAPI", re.compile(r"@\w+\.(get|post|put|patch|delete|options|head)\(\s*[\"']([^\"']+)[\"']", re.I)),
        ("Flask", re.compile(r"@\w+\.route\(\s*[\"']([^\"']+)[\"'](?:.*?methods\s*=\s*\[([^\]]+)\])?", re.I | re.S)),
        ("Express", re.compile(r"(?<!@)(?:\bapp|\brouter)\.(get|post|put|patch|delete|options|head)\(\s*[\"']([^\"']+)[\"']", re.I)),
        ("Go", re.compile(r"(?:\bHandleFunc|Handle)\(\s*[\"']([^\"']+)[\"']", re.I)),
        ("Rust", re.compile(r"\.route\(\s*[\"']([^\"']+)[\"']\s*,\s*(get|post|put|patch|delete)", re.I)),
    ]
    for framework, regex in patterns:
        for match in regex.finditer(text):
            if framework == "Flask":
                path_s = match.group(1)
                methods = re.findall(r"[\"']([A-Z]+)[\"']", match.group(2) or "") or ["GET"]
                for method in methods:
                    routes.append(HttpRoute(rel, method.upper(), path_s, framework))
            elif framework in {"Go"}:
                routes.append(HttpRoute(rel, "ANY", match.group(1), framework))
            elif framework == "Rust":
                routes.append(HttpRoute(rel, match.group(2).upper(), match.group(1), framework))
            else:
                routes.append(HttpRoute(rel, match.group(1).upper(), match.group(2), framework))
    return routes


def _scan_websockets(root: Path, path: Path, text: str) -> list[WebSocketEndpoint]:
    rel = _rel(root, path)
    endpoints: list[WebSocketEndpoint] = []
    patterns = [
        ("FastAPI", re.compile(r"@\w+\.websocket\(\s*[\"']([^\"']+)[\"']", re.I)),
        ("Starlette", re.compile(r"WebSocketRoute\(\s*[\"']([^\"']+)[\"']", re.I)),
        ("SocketIO", re.compile(r"@\w+\.on\(\s*[\"']([^\"']+)[\"']", re.I)),
    ]
    for framework, regex in patterns:
        for match in regex.finditer(text):
            endpoints.append(WebSocketEndpoint(rel, match.group(1), framework))
    return endpoints


def _scan_redis(root: Path, path: Path, text: str) -> list[RedisIngress]:
    rel = _rel(root, path)
    items: list[RedisIngress] = []
    op_roles = {
        "get": "read", "mget": "read", "hget": "read", "set": "write", "hset": "write",
        "publish": "publish", "subscribe": "consume", "psubscribe": "consume",
        "xadd": "stream_publish", "xread": "stream_consume", "xreadgroup": "stream_consume",
        "lpush": "queue_write", "rpush": "queue_write", "blpop": "queue_consume", "brpop": "queue_consume",
    }
    # Require redis/r/client prefix to avoid false positives with HTTP .get()
    regex = re.compile(r"(?:\bredis|\br|\bclient)\.({})\(\s*(?:f?[\"']([^\"']+)[\"']|([^,)]+))".format("|".join(op_roles)), re.I)
    for match in regex.finditer(text):
        op = match.group(1).lower()
        key = match.group(2) or match.group(3) or "unknown"
        items.append(RedisIngress(rel, op, key.strip(), op_roles[op]))
    if "redis" in text.lower() and not items:
        items.append(RedisIngress(rel, "client", "unknown", "unknown"))
    return items


def _scan_zmq(root: Path, path: Path, text: str) -> list[ZmqFlow]:
    rel = _rel(root, path)
    flows: list[ZmqFlow] = []
    socket_kinds: dict[str, str] = {}
    for match in re.finditer(r"([\w.]+)\s*=\s*[^\n]*\.socket\(\s*(?:zmq\.)?(\w+)\s*\)", text, re.I):
        socket_kinds[match.group(1)] = match.group(2).upper()
    for match in re.finditer(r"([\w.]+)\.(bind|connect)\(\s*(?:f?[\"']([^\"']+)[\"']|([^)]+))", text, re.I):
        var, action, endpoint = match.group(1), match.group(2).lower(), match.group(3) or match.group(4)
        kind = socket_kinds.get(var, socket_kinds.get(var.split('.')[-1], "UNKNOWN"))
        role = "bind" if action == "bind" else "connect"
        flows.append(ZmqFlow(rel, kind, endpoint.strip(), role))
    if re.search(r"\bzmq\b|pyzmq|ZeroMQ", text, re.I) and not flows:
        flows.append(ZmqFlow(rel, "UNKNOWN", "unknown", "unknown"))
    return flows


def _scan_background_workers(root: Path, path: Path, text: str) -> list[BackgroundWorker]:
    rel = _rel(root, path)
    workers: list[BackgroundWorker] = []
    patterns = [
        ("Celery", re.compile(r"@\w+\.task(?:\([^\)]*\))?\s*\ndef\s+(\w+)", re.I)),
        ("FastAPIBackgroundTasks", re.compile(r"\.add_task\(\s*(\w+)", re.I)),
        ("Asyncio", re.compile(r"asyncio\.create_task\(\s*(\w+)", re.I)),
        ("APScheduler", re.compile(r"\.add_job\(\s*(\w+)", re.I)),
    ]
    for framework, regex in patterns:
        for match in regex.finditer(text):
            workers.append(BackgroundWorker(rel, match.group(1), framework))
    if re.search(r"while\s+True\s*:", text) and re.search(r"sleep\(|asyncio\.sleep\(", text):
        workers.append(BackgroundWorker(rel, Path(rel).stem, "LoopWorker"))
    return workers


def _scan_proto(root: Path, path: Path, text: str) -> list[ProtoRpc]:
    rel = _rel(root, path)
    rpcs: list[ProtoRpc] = []
    for service_match in re.finditer(r"service\s+(\w+)\s*\{(?P<body>.*?)\n\}", text, re.S):
        service = service_match.group(1)
        body = service_match.group("body")
        for rpc in re.finditer(r"rpc\s+(\w+)\s*\(\s*([\w.]+)\s*\)\s*returns\s*\(\s*([\w.]+)\s*\)", body):
            rpcs.append(ProtoRpc(rel, service, rpc.group(1), rpc.group(2), rpc.group(3)))
    return rpcs


def _scan_topics(root: Path, path: Path, text: str) -> list[MessageTopic]:
    rel = _rel(root, path)
    topics: list[MessageTopic] = []
    for pattern, role, protocol in [
        (r"(?:topic|topics|channel)\s*[:=]\s*[\"']([A-Za-z0-9_.:/-]+)[\"']", "unknown", "message"),
        (r"(?:producer|send|publish)\([^\)]*[\"']([A-Za-z0-9_.:/-]+)[\"']", "publish", "message"),
        (r"(?:consumer|subscribe|on|listen)\([^\)]*[\"']([A-Za-z0-9_.:/-]+)[\"']", "consume", "message"),
    ]:
        for match in re.finditer(pattern, text, re.I):
            topics.append(MessageTopic(rel, match.group(1), role, protocol))
    return topics


def _scan_deployments(root: Path, path: Path, text: str) -> list[DeploymentUnit]:
    rel = _rel(root, path)
    name = path.name.lower()
    units: list[DeploymentUnit] = []
    if name.startswith("docker-compose") or "docker-compose" in rel:
        in_services = False
        for line in text.splitlines():
            if re.match(r"^services:\s*$", line):
                in_services = True
                continue
            if in_services:
                m = re.match(r"^\s{2}([A-Za-z0-9_.-]+):\s*$", line)
                if m:
                    units.append(DeploymentUnit(rel, "compose_service", m.group(1)))
    if path.suffix in {".yaml", ".yml"}:
        kind = re.search(r"^kind:\s*([A-Za-z]+)\s*$", text, re.M)
        meta_name = re.search(r"^metadata:\s*\n(?:\s+.*\n)*?\s+name:\s*([A-Za-z0-9_.-]+)\s*$", text, re.M)
        image = re.search(r"^\s*image:\s*([^\s]+)\s*$", text, re.M)
        if kind and meta_name:
            units.append(DeploymentUnit(rel, kind.group(1), meta_name.group(1), image.group(1) if image else None))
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
    redis_ingress: list[RedisIngress] = []
    zmq_flows: list[ZmqFlow] = []
    websocket_endpoints: list[WebSocketEndpoint] = []
    background_workers: list[BackgroundWorker] = []
    files = 0

    for path in _iter_candidate_files(root):
        files += 1
        try:
            rel_path = path.relative_to(root)
        except ValueError:
            rel_path = path
        services.add(_infer_service_from_path(rel_path))
        text = _read_text(path)
        if not text:
            continue
        if path.suffix in SOURCE_EXTS:
            routes.extend(_scan_http_routes(root, path, text))
            websocket_endpoints.extend(_scan_websockets(root, path, text))
            redis_ingress.extend(_scan_redis(root, path, text))
            zmq_flows.extend(_scan_zmq(root, path, text))
            background_workers.extend(_scan_background_workers(root, path, text))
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
        redis_ingress=sorted(redis_ingress, key=lambda x: (x.file, x.operation, x.key_or_channel)),
        zmq_flows=sorted(zmq_flows, key=lambda x: (x.file, x.socket_kind, x.endpoint, x.role)),
        websocket_endpoints=sorted(websocket_endpoints, key=lambda x: (x.file, x.path, x.framework)),
        background_workers=sorted(background_workers, key=lambda x: (x.file, x.framework, x.name)),
        files_scanned=files,
        truncated=files >= MAX_FILES,
    )
    return topology.to_dict()


def query_api_contracts(root_path: str = ".") -> dict[str, Any]:
    topo = scan_service_topology(root_path)
    return {
        "root": topo["root"],
        "http_routes": topo["http_routes"],
        "websocket_endpoints": topo["websocket_endpoints"],
        "proto_rpcs": topo["proto_rpcs"],
        "topics": topo["topics"],
        "redis_ingress": topo["redis_ingress"],
        "zmq_flows": topo["zmq_flows"],
        "background_workers": topo["background_workers"],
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
        "websocket_endpoints": [w for w in topo["websocket_endpoints"] if related(w)],
        "proto_rpcs": [r for r in topo["proto_rpcs"] if related(r)],
        "topics": [t for t in topo["topics"] if related(t)],
        "redis_ingress": [r for r in topo["redis_ingress"] if related(r)],
        "zmq_flows": [z for z in topo["zmq_flows"] if related(z)],
        "background_workers": [w for w in topo["background_workers"] if related(w)],
    }


def dumps_compact(data: dict[str, Any]) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"))
