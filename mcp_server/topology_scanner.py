"""Deterministic microservice topology scanner facade for Pi Lite.

This module provides a backward-compatible facade delegating to the modular
Universal Topology Engine in `mcp_server.topology`.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

from .topology.models import (
    HttpRoute,
    ProtoRpc,
    MessageTopic,
    DeploymentUnit,
    ServiceTopology,
    NormalizedEntity,
    NormalizedRelationship,
    ScanDiagnostic,
    ScanMetrics,
)
from .topology.engine import (
    UniversalTopologyEngine,
    IGNORE_DIRS,
    DEFAULT_MAX_FILE_BYTES,
    DEFAULT_MAX_FILES,
    DEFAULT_MAX_TOTAL_BYTES,
    is_ignored as _is_ignored_engine,
)
from .topology.service_identity import ServiceIdentityResolver, DirectoryMarkerStrategy
from .topology.language_detection import EXTENSION_LANGUAGE_MAP, is_candidate_topology_file

# Backward-compatible constants and limits
SOURCE_EXTS = {".py", ".js", ".jsx", ".ts", ".tsx", ".go", ".rs"}
CONTRACT_EXTS = {".proto", ".graphql", ".gql", ".json", ".yaml", ".yml"}
MAX_FILE_BYTES = DEFAULT_MAX_FILE_BYTES
MAX_FILES = DEFAULT_MAX_FILES
MAX_TOTAL_BYTES = DEFAULT_MAX_TOTAL_BYTES


def _is_ignored(root: Path, path: Path) -> bool:
    """Evaluates whether a path is excluded relative to the workspace root."""
    return _is_ignored_engine(root, path)


def _infer_service_from_path(path: Path) -> str:
    """Legacy service boundary inference based on directory structure."""
    return DirectoryMarkerStrategy().infer_service(path, path) or (path.parts[0] if path.parts else "root")


def _read_text(path: Path) -> str:
    """Legacy file text reader bounded by MAX_FILE_BYTES."""
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return ""
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def _rel(root: Path, path: Path) -> str:
    """Returns posix path relative to root."""
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def scan_service_topology(
    root_path: str = ".",
    mode: str = "full",
) -> dict[str, Any]:
    """Scans workspace and returns complete microservice topology snapshot.

    Delegates to UniversalTopologyEngine, respecting module-level MAX_FILES
    and MAX_FILE_BYTES overrides.
    """
    engine = UniversalTopologyEngine(
        max_files=MAX_FILES,
        max_file_bytes=MAX_FILE_BYTES,
        max_total_bytes=MAX_TOTAL_BYTES,
    )
    topology = engine.scan(
        root_path=root_path,
        mode=mode,
        max_files=MAX_FILES,
        max_file_bytes=MAX_FILE_BYTES,
        max_total_bytes=MAX_TOTAL_BYTES,
    )
    return topology.to_dict()


def query_api_contracts(root_path: str = ".") -> dict[str, Any]:
    """Retrieves discovered HTTP endpoints, proto RPCs, and pub/sub topics."""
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
    """Filters discovered deployments, routes, RPCs, and topics by service identity."""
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
    """Serializes topology data into deterministic, sorted compact JSON."""
    return json.dumps(data, sort_keys=True, separators=(",", ":"))
