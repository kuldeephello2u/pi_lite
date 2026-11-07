"""Database Impact Provider mapping code models, tables, and foreign key relationships."""
from __future__ import annotations

import logging
from pathlib import Path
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
from ...topology_scanner import scan_service_topology
from ...topology.service_identity import ServiceIdentityResolver
from ...topology.adapters.data.database_config import sanitize_sensitive_text

logger = logging.getLogger(__name__)


def _is_file_match(path1: str, path2: str) -> bool:
    if path1 == path2:
        return True
    p1 = path1.replace("\\", "/").strip("./")
    p2 = path2.replace("\\", "/").strip("./")
    return p1 == p2 or p1.endswith("/" + p2) or p2.endswith("/" + p1)


class DatabaseImpactProvider(ImpactProvider):
    """Maps modified code files and symbols to ORM models, database tables, and foreign-key dependencies."""

    @property
    def name(self) -> str:
        return "database"

    async def analyze(self, query: UnifiedImpactQuery, context: dict[str, Any]) -> ProviderResult:
        entities: list[ImpactedEntity] = []
        edges: list[UnifiedImpactEdge] = []
        warnings: list[ImpactWarning] = []
        status = ProviderStatus.SUCCESS.value

        root = Path(query.workspace_root).resolve()
        resolver = ServiceIdentityResolver()

        try:
            # 1. Retrieve topology snapshot
            topo = context.get("topology")
            if topo is None:
                try:
                    topo = scan_service_topology(root_path=str(root), mode="incremental")
                except Exception as e:
                    logger.warning(f"Topology scan failed in DatabaseImpactProvider: {e}")
                    return ProviderResult(
                        status=ProviderStatus.FAILED.value,
                        warnings=[ImpactWarning(code="DB_TOPO_FAIL", message=str(e), severity="error")],
                    )

            normalized_entities = topo.get("entities", [])
            normalized_rels = topo.get("relationships", [])

            clean_target_files = {f.replace("\\", "/").strip("./") for f in query.files}
            target_symbols_lower = {s.lower() for s in query.symbols}

            # Resolve services for target files
            target_services: set[str] = set()
            for tf in query.files:
                abs_p = root / tf if not Path(tf).is_absolute() else Path(tf)
                s_res = resolver.resolve_detailed(root, abs_p)
                if s_res.service and s_res.service != "root":
                    target_services.add(s_res.service)

            # Read content of target files for syntactic model references
            target_file_contents: dict[str, str] = {}
            for tf in query.files:
                abs_p = root / tf if not Path(tf).is_absolute() else Path(tf)
                if abs_p.is_file():
                    try:
                        target_file_contents[tf] = abs_p.read_text(encoding="utf-8", errors="ignore")
                    except Exception:
                        pass

            # 2. Index database entities
            tables_by_id: dict[str, dict[str, Any]] = {}
            models_by_id: dict[str, dict[str, Any]] = {}
            instances_by_id: dict[str, dict[str, Any]] = {}

            for ent in normalized_entities:
                e_type = ent.get("entity_type") or ent.get("type")
                e_id = ent.get("entity_id") or ent.get("id", "")
                if e_type == "database_table":
                    tables_by_id[e_id] = ent
                elif e_type == "orm_model":
                    models_by_id[e_id] = ent
                elif e_type == "database_instance":
                    instances_by_id[e_id] = ent

            # 3. Direct matching: ORM models & tables defined or referenced in target files/symbols
            impacted_table_ids: set[str] = set()
            impacted_model_ids: set[str] = set()

            for model_id, model in models_by_id.items():
                model_file = model.get("file", "").replace("\\", "/").strip("./")
                model_name = (
                    model.get("identifier")
                    or model.get("name")
                    or model.get("attributes", {}).get("class_name")
                    or ""
                )
                file_match = any(_is_file_match(model_file, tf) for tf in clean_target_files)
                symbol_match = model_name.lower() in target_symbols_lower if target_symbols_lower else False
                content_match = any(model_name and model_name in content for content in target_file_contents.values())

                if file_match or symbol_match or content_match:
                    impacted_model_ids.add(model_id)
                    reason = (
                        f"ORM Model defined in {model_file}"
                        if file_match
                        else f"ORM Model referenced in target file/symbol"
                    )
                    entities.append(
                        ImpactedEntity(
                            id=model_id,
                            entity_type="orm_model",
                            name=model_name,
                            path=model_file,
                            confidence=1.0,
                            tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                            severity=ImpactSeverity.HIGH.value,
                            reason=reason,
                            evidence=f"Model class definition in {model_file}",
                            classification="orm_model",
                            direct_or_transitive="direct",
                            hop_distance=1,
                            metadata=model.get("attributes", {}),
                        )
                    )

            # Match table entities directly
            for tbl_id, tbl in tables_by_id.items():
                tbl_file = tbl.get("file", "").replace("\\", "/").strip("./")
                tbl_name = (
                    tbl.get("identifier")
                    or tbl.get("name")
                    or tbl.get("attributes", {}).get("table_name")
                    or ""
                )
                file_match = any(_is_file_match(tbl_file, tf) for tf in clean_target_files)
                symbol_match = tbl_name.lower() in target_symbols_lower if target_symbols_lower else False
                content_match = any(tbl_name and tbl_name in content.lower() for content in target_file_contents.values())

                if file_match or symbol_match or content_match:
                    impacted_table_ids.add(tbl_id)
                    tbl_attrs = tbl.get("attributes", {})
                    is_heur = bool(tbl_attrs.get("is_heuristic")) or tbl_attrs.get("evidence_classification") == "heuristic_plural" or float(tbl.get("confidence", 1.0)) < 0.75
                    inf_method = "naming heuristic" if is_heur else "explicit schema declaration"
                    tbl_attrs["inference_method"] = inf_method
                    tbl_conf = 0.50 if is_heur else float(tbl.get("confidence", 1.0))
                    tbl_tier = ConfidenceTier.INFERRED_CONTRACT.value if is_heur else ConfidenceTier.CONFIRMED_DIRECT.value
                    tbl_res_ev = ResolutionEvidence.HEURISTIC_TEXTUAL.value if is_heur else ResolutionEvidence.STATIC_RESOLVED.value
                    entities.append(
                        ImpactedEntity(
                            id=tbl_id,
                            entity_type="database_table",
                            name=tbl_name,
                            path=tbl_file,
                            confidence=tbl_conf,
                            tier=tbl_tier,
                            severity=ImpactSeverity.HIGH.value,
                            reason=f"Database table defined/referenced in {tbl_file} (evidence: {inf_method})",
                            evidence=tbl.get("evidence") or f"Schema declaration in {tbl_file}",
                            classification="heuristic_table" if is_heur else "database_table",
                            direct_or_transitive="direct",
                            hop_distance=1,
                            resolution_evidence=tbl_res_ev,
                            metadata=tbl_attrs,
                        )
                    )

            # Check relationships (maps_to, reads_from, writes_to)
            for rel in normalized_rels:
                source_id = rel.get("source_id", "")
                target_id = rel.get("target_id", "")
                rel_type = rel.get("rel_type", "")

                # If an ORM model maps to a table, include the table
                if rel_type == "maps_to" and (source_id in impacted_model_ids or source_id in [e.id for e in entities if e.entity_type == "orm_model"]):
                    if target_id in tables_by_id and target_id not in impacted_table_ids:
                        impacted_table_ids.add(target_id)
                        tbl = tables_by_id[target_id]
                        tbl_name = tbl.get("identifier") or tbl.get("name") or tbl.get("attributes", {}).get("table_name") or ""
                        entities.append(
                            ImpactedEntity(
                                id=target_id,
                                entity_type="database_table",
                                name=tbl_name,
                                path=tbl.get("file", ""),
                                confidence=1.0,
                                tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                severity=ImpactSeverity.HIGH.value,
                                reason=f"Mapped to by ORM model {source_id}",
                                evidence=f"maps_to relationship from {source_id}",
                                classification="orm_table_mapping",
                                direct_or_transitive="direct",
                                hop_distance=1,
                                metadata=tbl.get("attributes", {}),
                            )
                        )
                    edges.append(
                        UnifiedImpactEdge(
                            source=source_id,
                            target=target_id,
                            relationship="maps_to",
                            confidence=1.0,
                            tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                            severity=ImpactSeverity.HIGH.value,
                            evidence="ORM __tablename__ mapping",
                            classification="orm_mapping",
                            hop_distance=1,
                        )
                    )

                # If code reads_from or writes_to a table
                if rel_type in ("reads_from", "writes_to"):
                    rel_file = rel.get("attributes", {}).get("file", "").replace("\\", "/").strip("./")
                    file_hit = any(_is_file_match(rel_file, tf) for tf in clean_target_files) if rel_file else False
                    service_hit = any(source_id == f"{svc}:service:{svc}" or source_id.startswith(f"{svc}:") for svc in target_services)

                    if file_hit or service_hit:
                        severity = ImpactSeverity.CRITICAL.value if rel_type == "writes_to" else ImpactSeverity.HIGH.value
                        if target_id in tables_by_id and target_id not in impacted_table_ids:
                            impacted_table_ids.add(target_id)
                            tbl = tables_by_id[target_id]
                            tbl_name = tbl.get("identifier") or tbl.get("name") or tbl.get("attributes", {}).get("table_name") or ""
                            entities.append(
                                ImpactedEntity(
                                    id=target_id,
                                    entity_type="database_table",
                                    name=tbl_name,
                                    path=tbl.get("file", ""),
                                    confidence=1.0,
                                    tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                    severity=severity,
                                    reason=f"Queried ({rel_type}) by {rel_file or source_id}",
                                    evidence=f"Callsite in {rel_file or source_id} executes {rel_type}",
                                    classification=f"query_{rel_type}",
                                    direct_or_transitive="direct",
                                    hop_distance=1,
                                    metadata=tbl.get("attributes", {}),
                                )
                            )
                        edges.append(
                            UnifiedImpactEdge(
                                source=f"file:{rel_file}" if rel_file else source_id,
                                target=target_id,
                                relationship=rel_type,
                                confidence=1.0,
                                tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                severity=severity,
                                evidence=f"Query callsite in {rel_file or source_id}",
                                classification=f"code_{rel_type}",
                                hop_distance=1,
                            )
                        )

            # 4. Transitive foreign-key traversal (bounded by query.max_depth)
            current_layer = set(impacted_table_ids)
            visited_fk: set[str] = set(impacted_table_ids)

            for depth_idx in range(max(1, query.max_depth)):
                next_layer: set[str] = set()
                for rel in normalized_rels:
                    if rel.get("rel_type") == "foreign_key_to":
                        src = rel.get("source_id", "")
                        dst = rel.get("target_id", "")
                        if src in current_layer and dst not in visited_fk:
                            visited_fk.add(dst)
                            next_layer.add(dst)
                            if dst in tables_by_id:
                                tbl = tables_by_id[dst]
                                tbl_name = tbl.get("identifier") or tbl.get("name") or tbl.get("attributes", {}).get("table_name") or ""
                                entities.append(
                                    ImpactedEntity(
                                        id=dst,
                                        entity_type="database_table",
                                        name=tbl_name,
                                        path=tbl.get("file", ""),
                                        confidence=0.85,
                                        tier=ConfidenceTier.CONFIRMED_TRANSITIVE.value,
                                        severity=ImpactSeverity.HIGH.value,
                                        reason=f"Foreign key target from {src}",
                                        evidence=f"Foreign key dependency from {src} to {dst}",
                                        classification="foreign_key_target",
                                        direct_or_transitive="transitive",
                                        hop_distance=depth_idx + 2,
                                        metadata=tbl.get("attributes", {}),
                                    )
                                )
                            edges.append(
                                UnifiedImpactEdge(
                                    source=src,
                                    target=dst,
                                    relationship="foreign_key_to",
                                    confidence=0.85,
                                    tier=ConfidenceTier.CONFIRMED_TRANSITIVE.value,
                                    severity=ImpactSeverity.HIGH.value,
                                    evidence=f"Foreign key constraint",
                                    classification="foreign_key",
                                    hop_distance=depth_idx + 2,
                                )
                            )
                if not next_layer:
                    break
                current_layer = next_layer

            # 5. Connect database instances (with sensitive URI sanitization)
            for inst_id, inst in instances_by_id.items():
                attrs = dict(inst.get("attributes", {}))
                sanitized_attrs = {k: sanitize_sensitive_text(str(v)) for k, v in attrs.items()}
                inst_name = inst.get("identifier") or inst.get("name") or ""
                entities.append(
                    ImpactedEntity(
                        id=inst_id,
                        entity_type="database_instance",
                        name=inst_name,
                        path=inst.get("file", ""),
                        confidence=1.0,
                        tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                        severity=ImpactSeverity.MEDIUM.value,
                        reason="Configured database instance",
                        evidence=f"Database config block in {inst.get('file', '')}",
                        classification="database_instance",
                        direct_or_transitive="direct",
                        hop_distance=2,
                        metadata=sanitized_attrs,
                    )
                )
        except Exception as top_err:
            status = ProviderStatus.FAILED.value
            warnings.append(
                ImpactWarning(
                    code="DB_PROVIDER_FAILURE",
                    message=f"DatabaseImpactProvider encountered fatal exception: {top_err}",
                    severity="error",
                )
            )

        return ProviderResult(
            status=status,
            entities=entities,
            edges=edges,
            warnings=warnings,
            metadata={
                "impacted_tables": len(impacted_table_ids),
                "foreign_keys_traversed": len([e for e in edges if e.relationship == "foreign_key_to"]),
            },
        )
