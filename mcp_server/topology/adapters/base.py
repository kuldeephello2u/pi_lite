"""Base definitions and protocols for topology adapters.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from ..context import ScanContext
from ..models import (
    NormalizedEntity,
    NormalizedRelationship,
    ScanDiagnostic,
    HttpRoute,
    ProtoRpc,
    MessageTopic,
    DeploymentUnit,
)


@dataclass(frozen=True)
class AdapterDescriptor:
    """Attestation metadata and registration descriptor for a topology adapter."""
    adapter_id: str
    name: str
    version: str
    category: str  # "api" | "messaging" | "infrastructure" | "data"
    target_languages: tuple[str, ...]
    file_extensions: tuple[str, ...]
    capabilities: tuple[str, ...] = field(default_factory=tuple)


@dataclass
class AdapterScanResult:
    """Aggregated output from a single adapter evaluation."""
    entities: list[NormalizedEntity] = field(default_factory=list)
    relationships: list[NormalizedRelationship] = field(default_factory=list)
    diagnostics: list[ScanDiagnostic] = field(default_factory=list)

    # Legacy projections for backward-compatibility
    http_routes: list[HttpRoute] = field(default_factory=list)
    proto_rpcs: list[ProtoRpc] = field(default_factory=list)
    topics: list[MessageTopic] = field(default_factory=list)
    deployments: list[DeploymentUnit] = field(default_factory=list)


class TopologyAdapter(ABC):
    """Abstract base class for all technology-specific topology extraction adapters."""

    @property
    @abstractmethod
    def descriptor(self) -> AdapterDescriptor:
        """Adapter metadata and execution capabilities."""
        ...

    def can_handle(self, ctx: ScanContext) -> bool:
        """Determines if the adapter can process the current file context.

        Default implementation checks language and file extension.
        Subclasses may override for content-based checks.
        """
        desc = self.descriptor
        if desc.target_languages and ctx.language not in desc.target_languages:
            return False
        if desc.file_extensions and ctx.file_path.suffix.lower() not in desc.file_extensions:
            # Special case for dockerfiles without extension
            if not (desc.target_languages and "dockerfile" in desc.target_languages and ctx.language == "dockerfile"):
                return False
        return True

    @abstractmethod
    def scan(self, ctx: ScanContext) -> AdapterScanResult:
        """Executes extraction against the scan context, returning discovered entities and relationships."""
        ...

