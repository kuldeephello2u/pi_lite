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
    service: str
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
    service: str
    topic: str
    role: str
    protocol: str


@dataclass(frozen=True)
class DeploymentUnit:
    file: str
    service: str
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


def _is_ignored(path: Path) -> bool:
    return any(part in IGNORE_DIRS for part in path.parts)


def _iter_candidate_files(root: Path) -> Iterable[Path]:
    seen = 0
    for path in sorted(root.rglob("*"), key=lambda p: p.as_posix()):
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
    parts = [p for p in path.parts if p not in {"src", "app", "lib", "server", "api", "internal"}]
    for marker in ("services", "service", "apps", "packages", "crates", "cmd"):
        if marker in parts:
            idx = parts.index(marker)
            if idx + 1 < len(parts):
                return parts[idx + 1]
    if len(parts) > 1:
        return parts[0]
    return "root"


def _service(root: Path, path: Path) -> str:
    rel_path = path.relative_to(root) if path.is_relative_to(root) else path
    return _infer_service_from_path(rel_path)


def _scan_http_routes(root: Path, path: Path, text: str) -> list[HttpRoute]:
    rel = _rel(root, path)
    service = _service(root, path)
    routes: list[HttpRoute] = []
    patterns = [
        ("FastAPI", re.compile(r"@\w+\.(get|post|put|patch|delete|options|head)\(\s*[\"']([^\"']+)[\"']", re.I)),
        ("Flask", re.compile(r"@\w+\.route\(\s*[\"']([^\"']+)[\"'](?:.*?methods\s*=\s*\[([^\]]+)\])?", re.I | re.S)),
        ("Express", re.compile(r"(?:app|router)\.(get|post|put|patch|delete|options|head)\(\s*[\"']([^\"']+)[\"']", re.I)),
        ("NestJS", re.compile(r"@(Get|Post|Put|Patch|Delete|Options|Head)\(\s*[\"']([^\"']*)[\"']", re.I)),
        ("Go", re.compile(r"(?:HandleFunc|Handle)\(\s*[\"']([^\"']+)[\"']", re.I)),
        ("Rust", re.compile(r"\.route\(\s*[\"']([^\"']+)[\"']\s*,\s*(get|post|put|patch|delete)", re.I)),
    ]
    for framework, regex in patterns:
        for match in regex.finditer(text):
            if framework == "Flask":
                path_s = match.group(1)
                methods = re.findall(r"[\"']([A-Z]+)[\"']", match.group(2) or "") or ["GET"]
                for method in methods:
                    routes.append(HttpRoute(rel, service, method.upper(), path_s, framework))
            elif framework == "Go":
                routes.append(HttpRoute(rel, service, "ANY", match.group(1), framework))
            elif framework == "Rust":
                routes.append(HttpRoute(rel, service, match.group(2).upper(), match.group(1), framework))
            else:
                routes.append(HttpRoute(rel, service, match.group(1).upper(), match.group(2), framework))
    return routes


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
    service = _service(root, path)
    topics: list[MessageTopic] = []
    for pattern, role, protocol in [
        (r"(?:topic|topics|channel|queue)\s*[:=]\s*[\"']([A-Za-z0-9_.:/-]+)[\"']", "unknown", "message"),
        (r"(?:producer|send|publish|emit)\([^\)]*[\"']([A-Za-z0-9_.:/-]+)[\"']", "publish", "message"),
        (r"(?:consumer|subscribe|on|listen|receive)\([^\)]*[\"']([A-Za-z0-9_.:/-]+)[\"']", "consume", "message"),
        (r"Kafka(?:Producer|Consumer)\([^\)]*[\"']([A-Za-z0-9_.:/-]+)[\"']", "unknown", "kafka"),
    ]:
        for match in re.finditer(pattern, text, re.I):
            topics.append(MessageTopic(rel, service, match.group(1), role, protocol))
    return topics


def _scan_deployments(root: Path, path: Path, text: str) -> list[DeploymentUnit]:
    rel = _rel(root, path)
    service = _service(root, path)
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
                    units.append(DeploymentUnit(rel, m.group(1), "compose_service", m.group(1)))
    if path.suffix in {".yaml", ".yml"}:
        kind = re.search(r"^kind:\s*([A-Za-z]+)\s*$", text, re.M)
        meta_name = re.search(r"^metadata:\s*\n(?:\s+.*\n)*?\s+name:\s*([A-Za-z0-9_.-]+)\s*$", text, re.M)
        image = re.search(r"^\s*image:\s*([^\s]+)\s*$", text, re.M)
        if kind and meta_name:
            units.append(DeploymentUnit(rel, meta_name.group(1), kind.group(1), meta_name.group(1), image.group(1) if image else None))
    if name.startswith("dockerfile"):
        units.append(DeploymentUnit(rel, service, "dockerfile", service))
    return units


def _dedupe(items: list[Any], key_fn: Any) -> list[Any]:
    seen = set()
    out = []
    for item in items:
        key = key_fn(item)
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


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
        services.add(_service(root, path))
        text = _read_text(path)
        if not text:
            continue
        if path.suffix in SOURCE_EXTS:
            routes.extend(_scan_http_routes(root, path, text))
            topics.extend(_scan_topics(root, path, text))
        if path.suffix == ".proto":
            rpcs.extend(_scan_proto(root, path, text))
            services.update(rpc.service for rpc in rpcs)
        if path.suffix in {".yaml", ".yml"} or path.name.lower().startswith("dockerfile"):
            deployments.extend(_scan_deployments(root, path, text))
            services.update(unit.service for unit in deployments)

    routes = sorted(_dedupe(routes, lambda x: (x.file, x.service, x.method, x.path, x.framework)), key=lambda x: (x.service, x.file, x.method, x.path))
    rpcs = sorted(_dedupe(rpcs, lambda x: (x.file, x.service, x.rpc, x.request, x.response)), key=lambda x: (x.service, x.file, x.rpc))
    topics = sorted(_dedupe(topics, lambda x: (x.file, x.service, x.topic, x.role, x.protocol)), key=lambda x: (x.service, x.file, x.topic, x.role))
    deployments = sorted(_dedupe(deployments, lambda x: (x.file, x.service, x.kind, x.name, x.image)), key=lambda x: (x.service, x.file, x.kind, x.name))

    topology = ServiceTopology(
        root=str(root),
        services=sorted(services),
        http_routes=routes,
        proto_rpcs=rpcs,
        topics=topics,
        deployments=deployments,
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
        fields = [
            item.get("service", ""),
            item.get("file", ""),
            item.get("name", ""),
            item.get("topic", ""),
            item.get("rpc", ""),
        ]
        return any(selected in str(field).lower() for field in fields)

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
