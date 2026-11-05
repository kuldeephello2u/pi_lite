"""Normalized data models and contracts for Unified Impact Analysis (Phase 6).

Defines query contracts, multi-layer impacted entities, directional edges,
confidence tiers, uncertainty preservation rules, and the unified report structure.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any


class ConfidenceTier(str, Enum):
    """Explicit confidence classification preserving provenance and uncertainty."""
    CONFIRMED_DIRECT = "confirmed_direct"        # Direct syntactic/AST evidence (1.0)
    CONFIRMED_TRANSITIVE = "confirmed_transitive"  # Verified transitive AST call/import (0.85)
    PROBABLE_SERVICE = "probable_service"        # Canonical service directory pattern (0.75)
    PROBABLE_COMPONENT = "probable_component"    # Canonical shared package/component (0.75)
    INFERRED_CONTRACT = "inferred_contract"      # Heuristic route/topic string pattern (0.50)
    UNRESOLVED = "unresolved"                    # Fallback / unmapped root path (0.20)


@dataclass
class UnifiedImpactQuery:
    """Target request parameters for cross-layer impact analysis."""
    files: list[str] = field(default_factory=list)
    symbols: list[str] = field(default_factory=list)
    workspace_root: str = "."
    max_depth: int = 3
    include_docs: bool = True
    include_db: bool = True
    include_topology: bool = True
    include_code: bool = True
    correlation: dict[str, Any] = field(default_factory=dict)


@dataclass
class ImpactedEntity:
    """An architectural, code, data, or documentation entity affected by a change."""
    id: str
    entity_type: str  # "service" | "http_route" | "proto_rpc" | "topic" | "database_table" | "database_instance" | "orm_model" | "symbol" | "file" | "documentation"
    name: str
    path: str
    confidence: float = 1.0
    tier: str = ConfidenceTier.CONFIRMED_DIRECT.value
    reason: str = ""
    direct_or_transitive: str = "direct"  # "direct" | "transitive"
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "entity_type": self.entity_type,
            "name": self.name,
            "path": self.path,
            "confidence": self.confidence,
            "tier": self.tier,
            "reason": self.reason,
            "direct_or_transitive": self.direct_or_transitive,
            "metadata": self.metadata,
        }


@dataclass
class UnifiedImpactEdge:
    """A directional relationship connecting impacted entities across architectural layers."""
    source: str
    target: str
    relationship: str  # "calls" | "exposes" | "reads_from" | "writes_to" | "maps_to" | "foreign_key_to" | "documents" | "runs" | "connects_to"
    confidence: float = 1.0
    tier: str = ConfidenceTier.CONFIRMED_DIRECT.value
    attributes: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "target": self.target,
            "relationship": self.relationship,
            "confidence": self.confidence,
            "tier": self.tier,
            "attributes": self.attributes,
        }


@dataclass
class ImpactWarning:
    """Diagnostic or boundary alert emitted during impact resolution."""
    code: str
    message: str
    severity: str = "warning"  # "info" | "warning" | "error"
    entity_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "severity": self.severity,
            "entity_id": self.entity_id,
        }


@dataclass
class UnifiedImpactReport:
    """Aggregated, multi-layer blast radius analysis report."""
    target_files: list[str]
    target_symbols: list[str]
    impacted_services: list[dict[str, Any]] = field(default_factory=list)
    impacted_routes: list[dict[str, Any]] = field(default_factory=list)
    impacted_databases: list[dict[str, Any]] = field(default_factory=list)
    impacted_code: dict[str, Any] = field(default_factory=dict)
    impacted_docs: list[dict[str, Any]] = field(default_factory=list)
    graph_edges: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[dict[str, Any]] = field(default_factory=list)
    risk_score: float = 0.0
    risk_level: str = "low"  # "low" | "medium" | "high"
    summary: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_files": self.target_files,
            "target_symbols": self.target_symbols,
            "summary": self.summary,
            "risk_score": self.risk_score,
            "risk_level": self.risk_level,
            "impacted_services": self.impacted_services,
            "impacted_routes": self.impacted_routes,
            "impacted_databases": self.impacted_databases,
            "impacted_code": self.impacted_code,
            "impacted_docs": self.impacted_docs,
            "graph_edges": self.graph_edges,
            "warnings": self.warnings,
            "metrics": self.metrics,
        }

