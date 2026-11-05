"""Normalized data models for Pi Lite Universal Topology Engine.

Defines canonical entity, relationship, diagnostic, and metric models,
alongside backward-compatible legacy structures.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any


# ==============================================================================
# Legacy Compatible Models
# ==============================================================================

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


# ==============================================================================
# Normalized Universal Models
# ==============================================================================

@dataclass(frozen=True)
class NormalizedEntity:
    """Canonical representation of an architectural entity.

    Supported entity types:
    - service: Microservice or deployment application boundary
    - http_route: Inbound or exposed HTTP/REST endpoint
    - proto_rpc: Inbound or exposed Protocol Buffer RPC method
    - message_topic: Event stream destination (topic, queue, routing_key, channel)
    - deployment_unit: Orchestration or container asset (compose service, k8s workload, Dockerfile)
    - database: Logical database instance or connection target (PostgreSQL, MySQL, SQLite, MongoDB)
    - database_table: Relational table or document collection
    - orm_model: Code-level ORM data model mapping to underlying persistence
    """
    entity_id: str
    entity_type: str  # "service" | "http_route" | "proto_rpc" | "message_topic" | "deployment_unit" | "database" | "database_table" | "orm_model"
    service: str
    identifier: str
    file: str
    line: int | None = None
    language: str | None = None
    framework: str | None = None
    source: str = "code_analysis"  # "code_analysis" | "manifest" | "heuristic" | "framework_annotation"
    confidence: float = 1.0  # 0.0 to 1.0
    evidence: str = ""
    attributes: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def make_id(cls, service: str, entity_type: str, identifier: str, qualifier: str = "") -> str:
        """Deterministic entity ID generator."""
        svc = (service or "root").strip().lower()
        etype = entity_type.strip().lower()
        ident = identifier.strip().lower()
        if qualifier:
            return f"{svc}:{etype}:{ident}:{qualifier.strip().lower()}"
        return f"{svc}:{etype}:{ident}"


@dataclass(frozen=True)
class NormalizedRelationship:
    """Directional relationship connecting two architectural entities.

    Supported relationship types:
    - calls: Service or component invokes another component or service
    - publishes_to: Service or component emits events to a message destination
    - consumes_from: Service or component reads events from a message destination
    - exposes: Service provides an HTTP route or RPC interface
    - runs: Infrastructure deployment unit packages or executes a service
    - connects_to: Service establishes a connection to a database
    - reads_from: Code or endpoint reads records from a table or collection
    - writes_to: Code or endpoint inserts/updates records in a table or collection
    - maps_to: Code ORM model maps to a database table or collection
    - foreign_key_to: Relational table references another table via foreign key
    - joins_with: Query joins two tables
    - migrates: Migration file alters schema objects
    """
    source_id: str
    target_id: str
    rel_type: str
    evidence: str = ""
    confidence: float = 1.0
    attributes: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ScanDiagnostic:
    """Diagnostic notice, warning, or parser error encountered during scanning."""
    file: str
    severity: str  # "info" | "warning" | "error"
    code: str  # "UNSUPPORTED_LANGUAGE" | "PARSE_ERROR" | "READ_FAILED" | "RESOURCE_LIMIT"
    message: str

    def __post_init__(self):
        # Universal sanitization boundary on diagnostic messages
        if self.message and ("://" in self.message or "password" in self.message.lower() or "secret" in self.message.lower()):
            from .adapters.data.database_config import sanitize_sensitive_text
            object.__setattr__(self, "message", sanitize_sensitive_text(self.message))


@dataclass
class ScanMetrics:
    """Execution telemetry and language discovery accounting."""
    discovered_files: int = 0
    analyzed_files: int = 0
    unsupported_files: int = 0
    partial_files: int = 0
    failed_files: int = 0
    skipped_files: int = 0
    total_bytes_read: int = 0
    duration_ms: float = 0.0
    unsupported_languages_detected: list[str] = field(default_factory=list)

    def to_dict(self, include_timing: bool = False) -> dict[str, Any]:
        d = asdict(self)
        if not include_timing:
            d.pop("duration_ms", None)
        return d


@dataclass
class ServiceTopology:
    """Complete aggregated microservice topology snapshot."""
    root: str
    services: list[str]
    http_routes: list[HttpRoute]
    proto_rpcs: list[ProtoRpc]
    topics: list[MessageTopic]
    deployments: list[DeploymentUnit]
    entities: list[NormalizedEntity] = field(default_factory=list)
    relationships: list[NormalizedRelationship] = field(default_factory=list)
    diagnostics: list[ScanDiagnostic] = field(default_factory=list)
    metrics: ScanMetrics = field(default_factory=ScanMetrics)
    files_scanned: int = 0
    truncated: bool = False

    def to_dict(self, include_timing: bool = False) -> dict[str, Any]:
        return {
            # Legacy backward-compatible keys
            "root": self.root,
            "services": self.services,
            "http_routes": [asdict(x) for x in self.http_routes],
            "proto_rpcs": [asdict(x) for x in self.proto_rpcs],
            "topics": [asdict(x) for x in self.topics],
            "deployments": [asdict(x) for x in self.deployments],
            "files_scanned": self.files_scanned,
            "truncated": self.truncated,
            # Modern normalized keys
            "entities": [asdict(e) for e in self.entities],
            "relationships": [asdict(r) for r in self.relationships],
            "diagnostics": [asdict(d) for d in self.diagnostics],
            "metrics": self.metrics.to_dict(include_timing=include_timing),
        }
