"""Base abstractions for multi-language semantic impact adapters."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Set

from ..models import ImpactedEntity, ImpactWarning, UnifiedImpactEdge


@dataclass
class AdapterAnalysisResult:
    """Consolidated result produced by a language semantic adapter."""
    entities: list[ImpactedEntity] = field(default_factory=list)
    edges: list[UnifiedImpactEdge] = field(default_factory=list)
    warnings: list[ImpactWarning] = field(default_factory=list)
    direct_callers: list[str] = field(default_factory=list)
    tests_affected: list[str] = field(default_factory=list)
    heuristic_candidates: list[str] = field(default_factory=list)
    invariant_tests: list[str] = field(default_factory=list)
    unresolved_callsites: list[dict[str, Any]] = field(default_factory=list)
    scanned_files_count: int = 0
    search_budget_exhausted: bool = False


class LanguageSemanticAdapter(ABC):
    """Abstract interface for language-specific semantic dependency and call-graph resolution."""

    @property
    @abstractmethod
    def language(self) -> str:
        """Canonical language identifier (e.g. 'rust', 'go', 'python')."""
        pass

    @property
    @abstractmethod
    def file_extensions(self) -> tuple[str, ...]:
        """File extensions handled by this adapter (e.g. ('.rs',))."""
        pass

    @abstractmethod
    def extract_definitions(
        self,
        abs_path: Path,
        rel_path: str,
        query_symbols: list[str],
    ) -> tuple[list[ImpactedEntity], list[str], set[str], dict[str, set[str]]]:
        """Extract target definitions, symbols, types, and container method mappings.
        
        Returns:
            (entities, candidate_targets, target_types, class_to_methods)
        """
        pass

    @abstractmethod
    def extract_package_exposures(
        self,
        root: Path,
        target_files: list[Path],
        candidate_targets: list[str],
        target_types: set[str],
        target_stems: set[str],
    ) -> tuple[list[ImpactedEntity], list[UnifiedImpactEdge]]:
        """Extract public module, crate, or package re-exports."""
        pass

    @abstractmethod
    def discover_candidates(
        self,
        root: Path,
        target_set: set[str],
        target_stems: set[str],
        target_types: set[str],
        processed_target_files: set[Path],
        max_scan_budget: int = 2500,
    ) -> tuple[set[Path], int, bool]:
        """Discover workspace files relevant to target symbols or types."""
        pass

    @abstractmethod
    def analyze_candidates(
        self,
        candidate_files: set[Path],
        root: Path,
        target_set: set[str],
        target_types: set[str],
        target_stems: set[str],
        target_rel_file: str,
        class_to_methods: dict[str, set[str]],
    ) -> AdapterAnalysisResult:
        """Perform semantic AST analysis across candidate files to resolve calls, dispatches, and tests."""
        pass

