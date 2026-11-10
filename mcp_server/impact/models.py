"""Normalized data models and contracts for Unified Impact Analysis (Phase 6).

Defines query contracts, multi-layer impacted entities, directional edges,
confidence tiers, uncertainty preservation rules, severity classification,
and the unified report structure.
"""
from __future__ import annotations

from dataclasses import dataclass, field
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


class ResolutionEvidence(str, Enum):
    """Discrete evidence classification preserving provenance and verification method.

    Aligned with mature code intelligence standards (Sourcegraph SCIP & Kythe):
    - STATIC_RESOLVED: Proven by compiler AST, import graph, or argument literal.
    - RUNTIME_TRACED: Proven by runtime telemetry, test execution, or RPC probe.
    - HEURISTIC_TEXTUAL: Inferred by unanchored string search, naming convention, or doc ref.
    - UNKNOWN: Dynamic dispatch gap or unresolved reflection.
    """
    STATIC_RESOLVED = "STATIC_RESOLVED"
    RUNTIME_TRACED = "RUNTIME_TRACED"
    HEURISTIC_TEXTUAL = "HEURISTIC_TEXTUAL"
    UNKNOWN = "UNKNOWN"


class ImpactSeverity(str, Enum):
    """Impact severity independent of relationship existence confidence."""
    CRITICAL = "critical"  # Live schema write, auth endpoint, payment transaction
    HIGH = "high"          # Direct caller, exposed public route, published broker topic
    MEDIUM = "medium"      # Service boundary, internal route, schema read, doc sync
    LOW = "low"            # Unchanged reference, test case, optional doc


@dataclass
class UnifiedImpactQuery:
    """Target request parameters for cross-layer impact analysis with explicit resource budgets."""
    files: list[str] = field(default_factory=list)
    symbols: list[str] = field(default_factory=list)
    workspace_root: str = "."
    max_depth: int = 3
    max_entities: int = 250
    max_edges: int = 500
    provider_timeout_seconds: float = 4.0
    include_docs: bool = True
    include_db: bool = True
    include_topology: bool = True
    include_code: bool = True
    argument_filter: str | None = None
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
    severity: str = ImpactSeverity.MEDIUM.value
    reason: str = ""
    evidence: str = ""
    classification: str = "direct_ast"
    direct_or_transitive: str = "direct"  # "direct" | "transitive"
    hop_distance: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)
    resolution_evidence: str = ResolutionEvidence.STATIC_RESOLVED.value

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "entity_type": self.entity_type,
            "name": self.name,
            "path": self.path,
            "confidence": self.confidence,
            "tier": self.tier,
            "severity": self.severity,
            "reason": self.reason,
            "evidence": self.evidence,
            "classification": self.classification,
            "direct_or_transitive": self.direct_or_transitive,
            "hop_distance": self.hop_distance,
            "resolution_evidence": self.resolution_evidence,
            "metadata": self.metadata,
        }


class EdgeRelationship(str, Enum):
    """Directional relationship connecting impacted entities across architectural and code layers."""
    CALLS = "calls"
    CALLS_DIRECT = "calls_direct"
    DISPATCHES_INDIRECT = "dispatches_indirect"
    COVERS_TEST = "covers_test"
    EXPOSES_PACKAGE = "exposes_package"
    DECLARES_METHOD = "declares_method"
    EXPOSES = "exposes"
    READS_FROM = "reads_from"
    WRITES_TO = "writes_to"
    MAPS_TO = "maps_to"
    FOREIGN_KEY_TO = "foreign_key_to"
    DOCUMENTS = "documents"
    RUNS = "runs"
    CONNECTS_TO = "connects_to"
    REFERENCES_TYPE = "references_type"
    IMPLEMENTS = "implements"


class TestIntent(str, Enum):
    """Specific intent of a test coverage relationship in COVERS_TEST."""
    __test__ = False  # Prevent pytest from treating enum as a test suite
    DIRECT_EXECUTION = "direct_execution"
    NEGATIVE_ASSERTION = "negative_assertion"
    MOCK_ASSERTION = "mock_assertion"
    CONTAINER_INTEGRATION = "container_integration"


class BindingStrength(str, Enum):
    """Strength of target symbol binding for evidence-based confidence determination.

    - EXACT_AST_SYMBOL: Independently verified symbol identity (AST call node paired with resolved import-linked symbol stem).
    - RECEIVER_TYPE_RESOLVED: Receiver object type verified via symbol table / type annotation.
    - INFERRED_CONTAINER: Container imported, method dispatch inferred without receiver proof.
    - DOCSTRING_ASSERTION: Named in docstring/test class name without syntactic AST call.
    - UNBOUND: Unanchored textual occurrence without import or receiver link.
    """
    EXACT_AST_SYMBOL = "exact_ast_symbol"
    RECEIVER_TYPE_RESOLVED = "receiver_type_resolved"
    INFERRED_CONTAINER = "inferred_container"
    DOCSTRING_ASSERTION = "docstring_assertion"
    UNBOUND = "unbound"


@dataclass
class UnifiedImpactEdge:
    """A directional relationship connecting impacted entities across architectural layers."""
    source: str
    target: str
    relationship: str  # "calls" | "exposes" | "reads_from" | "writes_to" | "maps_to" | "foreign_key_to" | "documents" | "runs" | "connects_to"
    confidence: float = 1.0
    tier: str = ConfidenceTier.CONFIRMED_DIRECT.value
    severity: str = ImpactSeverity.MEDIUM.value
    evidence: str = ""
    classification: str = ""
    hop_distance: int = 1
    resolution_evidence: str = ResolutionEvidence.STATIC_RESOLVED.value
    attributes: dict[str, Any] = field(default_factory=dict)

    @property
    def is_conditional(self) -> bool:
        """Indicates whether this edge represents a conditional execution or compilation candidate."""
        return bool(
            self.attributes.get("is_conditional", False)
            or "conditional" in self.classification
            or self.attributes.get("conditional_execution", False)
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "target": self.target,
            "relationship": self.relationship,
            "confidence": self.confidence,
            "tier": self.tier,
            "severity": self.severity,
            "evidence": self.evidence,
            "classification": self.classification,
            "hop_distance": self.hop_distance,
            "resolution_evidence": self.resolution_evidence,
            "is_conditional": self.is_conditional,
            "attributes": self.attributes,
        }

    @classmethod
    def create_direct_call(
        cls,
        source: str,
        target: str,
        confidence: float = 1.0,
        evidence: str = "",
        line_number: int | None = None,
        binding: str = BindingStrength.EXACT_AST_SYMBOL.value,
        attributes: dict[str, Any] | None = None,
    ) -> UnifiedImpactEdge:
        """Factory for verified direct syntax invocation."""
        attrs = dict(attributes or {})
        attrs["binding_strength"] = binding
        if line_number is not None:
            attrs["line_number"] = line_number
        tier = ConfidenceTier.CONFIRMED_DIRECT.value if confidence >= 0.95 else ConfidenceTier.CONFIRMED_TRANSITIVE.value
        return cls(
            source=source,
            target=target,
            relationship=EdgeRelationship.CALLS.value,
            confidence=confidence,
            tier=tier,
            severity=ImpactSeverity.HIGH.value,
            evidence=evidence,
            classification="direct_call",
            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
            attributes=attrs,
        )

    @classmethod
    def create_indirect_dispatch(
        cls,
        source: str,
        target: str,
        confidence: float = 0.85,
        evidence: str = "",
        container_class: str | None = None,
        line_number: int | None = None,
        binding: str = BindingStrength.RECEIVER_TYPE_RESOLVED.value,
        attributes: dict[str, Any] | None = None,
    ) -> UnifiedImpactEdge:
        """Factory for verified indirect receiver or container dispatch."""
        attrs = dict(attributes or {})
        attrs["binding_strength"] = binding
        if container_class:
            attrs["container_class"] = container_class
        if line_number is not None:
            attrs["line_number"] = line_number
        return cls(
            source=source,
            target=target,
            relationship=EdgeRelationship.DISPATCHES_INDIRECT.value,
            confidence=confidence,
            tier=ConfidenceTier.CONFIRMED_TRANSITIVE.value,
            severity=ImpactSeverity.HIGH.value,
            evidence=evidence,
            classification="indirect_dispatch",
            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
            attributes=attrs,
        )

    @classmethod
    def create_test_coverage(
        cls,
        source: str,
        target: str,
        test_intent: str = TestIntent.DIRECT_EXECUTION.value,
        execution_observed: bool | None = None,
        confidence: float = 0.90,
        evidence: str = "",
        line_number: int | None = None,
        tier: str = ConfidenceTier.CONFIRMED_DIRECT.value,
        resolution_evidence: str = ResolutionEvidence.STATIC_RESOLVED.value,
        classification: str = "test_coverage",
        binding: str = BindingStrength.EXACT_AST_SYMBOL.value,
        attributes: dict[str, Any] | None = None,
    ) -> UnifiedImpactEdge:
        """Factory for verified test coverage or candidate test relationship.

        execution_observed is None by default (static analysis does not establish runtime execution).
        Set to True only when verified by test-runner execution telemetry.
        """
        attrs = dict(attributes or {})
        attrs["test_intent"] = test_intent
        attrs["execution_observed"] = execution_observed
        attrs["binding_strength"] = binding
        if line_number is not None:
            attrs["line_number"] = line_number
        return cls(
            source=source,
            target=target,
            relationship=EdgeRelationship.COVERS_TEST.value,
            confidence=confidence,
            tier=tier,
            severity=ImpactSeverity.LOW.value,
            evidence=evidence,
            classification=classification,
            resolution_evidence=resolution_evidence,
            attributes=attrs,
        )

    @classmethod
    def create_package_exposure(
        cls,
        source: str,
        target: str,
        exposed_symbol: str,
        confidence: float = 1.0,
        evidence: str = "",
        line_number: int | None = None,
        attributes: dict[str, Any] | None = None,
    ) -> UnifiedImpactEdge:
        """Factory for package API exposure of an enclosing container class or module."""
        attrs = dict(attributes or {})
        attrs["exposed_symbol"] = exposed_symbol
        if line_number is not None:
            attrs["line_number"] = line_number
        return cls(
            source=source,
            target=target,
            relationship=EdgeRelationship.EXPOSES_PACKAGE.value,
            confidence=confidence,
            tier=ConfidenceTier.CONFIRMED_DIRECT.value,
            severity=ImpactSeverity.MEDIUM.value,
            evidence=evidence,
            classification="package_exposure",
            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
            attributes=attrs,
        )

    @classmethod
    def create_references_type(
        cls,
        source: str,
        target: str,
        confidence: float = 0.60,
        evidence: str = "",
        line_number: int | None = None,
        attributes: dict[str, Any] | None = None,
    ) -> UnifiedImpactEdge:
        """Factory for type-only reference (non-executable dependency)."""
        attrs = dict(attributes or {})
        if line_number is not None:
            attrs["line_number"] = line_number
        return cls(
            source=source,
            target=target,
            relationship=EdgeRelationship.REFERENCES_TYPE.value,
            confidence=confidence,
            tier=ConfidenceTier.INFERRED_CONTRACT.value,
            severity=ImpactSeverity.LOW.value,
            evidence=evidence,
            classification="type_reference",
            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
            attributes=attrs,
        )

    @classmethod
    def create_implements(
        cls,
        source: str,
        target: str,
        confidence: float = 1.0,
        evidence: str = "",
        line_number: int | None = None,
        attributes: dict[str, Any] | None = None,
    ) -> UnifiedImpactEdge:
        """Factory for structural interface/trait implementation relationship."""
        attrs = dict(attributes or {})
        if line_number is not None:
            attrs["line_number"] = line_number
        return cls(
            source=source,
            target=target,
            relationship=EdgeRelationship.IMPLEMENTS.value,
            confidence=confidence,
            tier=ConfidenceTier.CONFIRMED_DIRECT.value,
            severity=ImpactSeverity.MEDIUM.value,
            evidence=evidence,
            classification="implements_contract",
            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
            attributes=attrs,
        )

    @classmethod
    def create_method_declaration(
        cls,
        container_class: str,
        method: str,
        confidence: float = 1.0,
        line_number: int | None = None,
        attributes: dict[str, Any] | None = None,
    ) -> UnifiedImpactEdge:
        """Factory for structural class-to-method membership declaration."""
        attrs = dict(attributes or {})
        attrs["container_class"] = container_class
        attrs["method"] = method
        if line_number is not None:
            attrs["line_number"] = line_number
        return cls(
            source=container_class,
            target=method,
            relationship=EdgeRelationship.DECLARES_METHOD.value,
            confidence=confidence,
            tier=ConfidenceTier.CONFIRMED_DIRECT.value,
            severity=ImpactSeverity.LOW.value,
            evidence=f"{container_class} declares {method}",
            classification="structural_declaration",
            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
            attributes=attrs,
        )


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
    """Aggregated, multi-layer blast radius analysis report with partial failure support."""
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
    risk_level: str = "low"  # "low" | "medium" | "high" | "critical"
    risk_assessment: dict[str, Any] = field(default_factory=dict)
    summary: str = ""
    is_partial: bool = False
    truncated: bool = False
    answerability: str = "COMPLETE"  # "COMPLETE" | "PARTIAL_DYNAMIC_GAP" | "UNANSWERABLE"
    unresolved_callsites: list[dict[str, Any]] = field(default_factory=list)
    resolution_distribution: dict[str, int] = field(default_factory=dict)
    providers_completed: list[str] = field(default_factory=list)
    providers_failed: list[str] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_files": self.target_files,
            "target_symbols": self.target_symbols,
            "summary": self.summary,
            "risk_score": self.risk_score,
            "risk_level": self.risk_level,
            "risk_assessment": self.risk_assessment,
            "is_partial": self.is_partial,
            "truncated": self.truncated,
            "answerability": self.answerability,
            "unresolved_callsites": self.unresolved_callsites,
            "resolution_distribution": self.resolution_distribution,
            "providers_completed": self.providers_completed,
            "providers_failed": self.providers_failed,
            "impacted_services": self.impacted_services,
            "impacted_routes": self.impacted_routes,
            "impacted_databases": self.impacted_databases,
            "impacted_code": self.impacted_code,
            "impacted_docs": self.impacted_docs,
            "graph_edges": self.graph_edges,
            "warnings": self.warnings,
            "metrics": self.metrics,
        }
