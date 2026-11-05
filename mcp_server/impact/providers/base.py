"""Base interface and return structures for unified impact providers."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from ..models import ImpactedEntity, UnifiedImpactEdge, ImpactWarning, UnifiedImpactQuery


class ProviderStatus(str, Enum):
    """Provider execution status reflecting partial degradation or failure."""
    SUCCESS = "success"
    PARTIAL = "partial"
    FAILED = "failed"


@dataclass
class ProviderResult:
    """Standard payload returned by an individual domain intelligence provider."""
    status: str = ProviderStatus.SUCCESS.value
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
