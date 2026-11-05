"""Base interface and return structures for unified impact providers."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from ..models import ImpactedEntity, UnifiedImpactEdge, ImpactWarning, UnifiedImpactQuery


@dataclass
class ProviderResult:
    """Standard payload returned by an individual domain intelligence provider."""
    entities: list[ImpactedEntity] = field(default_factory=list)
    edges: list[UnifiedImpactEdge] = field(default_factory=list)
    warnings: list[ImpactWarning] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


class ImpactProvider(ABC):
    """Abstract interface implemented by domain-specific impact analyzers."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Unique identifier of the provider (e.g. 'code', 'topology', 'database', 'documentation')."""
        ...

    @abstractmethod
    async def analyze(self, query: UnifiedImpactQuery, context: dict[str, Any]) -> ProviderResult:
        """Executes impact discovery for the given query and shared execution context."""
        ...

