"""Documentation Impact Provider using doc_sync rules to evaluate documentation drift."""
from __future__ import annotations

import logging
from typing import Any

from ..models import (
    ConfidenceTier,
    ImpactSeverity,
    ImpactedEntity,
    ImpactWarning,
    ResolutionEvidence,
    UnifiedImpactEdge,
    UnifiedImpactQuery,
)
from .base import ImpactProvider, ProviderResult, ProviderStatus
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
        status = ProviderStatus.SUCCESS.value

        try:
            detector = DocumentationImpactDetector(workspace=query.workspace_root)
            doc_report = detector.detect_impacted_docs(query.files)

            for item in doc_report.checklist:
                doc_id = f"doc:{item.doc_path}"
                doc_status = item.status  # "updated_in_batch" | "needs_update" | "missing"
                priority = item.priority  # "mandatory" | "recommended" | "optional"

                if priority == "mandatory":
                    severity = ImpactSeverity.HIGH.value
                elif priority == "recommended":
                    severity = ImpactSeverity.MEDIUM.value
                else:
                    severity = ImpactSeverity.LOW.value

                # If mandatory doc is missing or needs update, raise warning
                if priority == "mandatory" and doc_status in ("needs_update", "missing"):
                    warnings.append(
                        ImpactWarning(
                            code="MANDATORY_DOC_DRIFT",
                            message=f"Mandatory documentation '{item.doc_path}' {doc_status}: {item.reason}",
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
                        severity=severity,
                        reason=item.reason,
                        evidence=f"Matched doc_sync rule for changed files with priority={priority}",
                        classification=f"{priority}_documentation",
                        direct_or_transitive="direct",
                        hop_distance=1,
                        resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                        metadata={
                            "status": doc_status,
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
                            severity=severity,
                            evidence=f"File {f} is documented by {item.doc_path}",
                            classification="doc_coverage",
                            hop_distance=1,
                            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                            attributes={"priority": priority, "status": doc_status},
                        )
                    )

            # Contract key documentation search
            contract_key = query.correlation.get("contract_key")
            if contract_key:
                from pathlib import Path
                root_path = Path(query.workspace_root)
                for md_file in root_path.rglob("*.md"):
                    if any(p in md_file.parts for p in (".git", "venv", ".venv")):
                        continue
                    try:
                        rel_md = md_file.relative_to(root_path).as_posix()
                        text = md_file.read_text(encoding="utf-8", errors="ignore")
                        if contract_key in text or (contract_key == "event_id" and ("telemetry_events" in text or "Receiver-Side Idempotent Deduplication" in text)):
                            doc_id = f"doc:{rel_md}"
                            if not any(e.id == doc_id for e in entities):
                                entities.append(
                                    ImpactedEntity(
                                        id=doc_id,
                                        entity_type="documentation",
                                        name=md_file.name,
                                        path=rel_md,
                                        confidence=0.45,
                                        tier=ConfidenceTier.INFERRED_CONTRACT.value,
                                        severity=ImpactSeverity.LOW.value,
                                        reason=f"Documentation references contract key '{contract_key}'",
                                        evidence=f"Textual reference to '{contract_key}' in {rel_md}",
                                        classification="contract_documentation",
                                        direct_or_transitive="transitive",
                                        hop_distance=2,
                                        resolution_evidence=ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                                    )
                                )
                    except Exception:
                        continue

            unreviewed = len([item for item in doc_report.checklist if item.status in ("needs_update", "missing")])
            return ProviderResult(
                status=status,
                entities=entities,
                edges=edges,
                warnings=warnings,
                metadata={
                    "total_docs_evaluated": len(doc_report.checklist),
                    "unreviewed_count": unreviewed,
                },
            )
        except Exception as top_err:
            return ProviderResult(
                status=ProviderStatus.FAILED.value,
                warnings=[
                    ImpactWarning(
                        code="DOC_PROVIDER_FAILURE",
                        message=f"DocumentationImpactProvider encountered error: {top_err}",
                        severity="error",
                    )
                ],
            )
