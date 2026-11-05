"""Documentation Impact Provider using doc_sync rules to evaluate documentation drift."""
from __future__ import annotations

import logging
from typing import Any

from ..models import (
    ConfidenceTier,
    ImpactedEntity,
    ImpactWarning,
    UnifiedImpactEdge,
    UnifiedImpactQuery,
)
from .base import ImpactProvider, ProviderResult
from ...doc_sync import DocumentationImpactDetector

logger = logging.getLogger(__name__)


class DocumentationImpactProvider(ImpactProvider):
    """Evaluates target changes against documentation synchronization rules."""

    @property
    def name(self) -> str:
        return "documentation"

    async def analyze(self, query: UnifiedImpactQuery, context: dict[str, Any]) -> ProviderResult:
        entities: list[ImpactedEntity] = []
        edges: list[UnifiedImpactEdge] = []
        warnings: list[ImpactWarning] = []

        detector = DocumentationImpactDetector(workspace=query.workspace_root)
        doc_report = detector.detect_impacted_docs(query.files)

        for item in doc_report.checklist:
            doc_id = f"doc:{item.doc_path}"
            status = item.status  # "updated_in_batch" | "needs_update" | "missing"
            priority = item.priority  # "mandatory" | "recommended" | "optional"

            # If mandatory doc is missing or needs update, raise warning
            if priority == "mandatory" and status in ("needs_update", "missing"):
                warnings.append(
                    ImpactWarning(
                        code="MANDATORY_DOC_DRIFT",
                        message=f"Mandatory documentation '{item.doc_path}' {status}: {item.reason}",
                        severity="warning",
                        entity_id=doc_id,
                    )
                )

            entities.append(
                ImpactedEntity(
                    id=doc_id,
                    entity_type="documentation",
                    name=item.title,
                    path=item.doc_path,
                    confidence=1.0,
                    tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                    reason=item.reason,
                    direct_or_transitive="direct",
                    metadata={
                        "status": status,
                        "priority": priority,
                        "suggested_sections": item.suggested_sections,
                    },
                )
            )

            for f in query.files:
                edges.append(
                    UnifiedImpactEdge(
                        source=f"file:{f}",
                        target=doc_id,
                        relationship="documents",
                        confidence=1.0,
                        tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                        attributes={"priority": priority, "status": status},
                    )
                )

        unreviewed = len([item for item in doc_report.checklist if item.status in ("needs_update", "missing")])
        return ProviderResult(
            entities=entities,
            edges=edges,
            warnings=warnings,
            metadata={
                "total_docs_evaluated": len(doc_report.checklist),
                "unreviewed_count": unreviewed,
            },
        )
