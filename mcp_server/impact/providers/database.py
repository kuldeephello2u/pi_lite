"""Database Impact Provider mapping code models, tables, and foreign key relationships."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from ..models import (
    ConfidenceTier,
    ImpactedEntity,
    ImpactWarning,
    UnifiedImpactEdge,
    UnifiedImpactQuery,
)
from .base import ImpactProvider, ProviderResult
from ...topology_scanner import scan_service_topology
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

        root = Path(query.workspace_root).resolve()

        # 1. Retrieve topology snapshot
        topo = context.get("topology")
        if topo is None:
            try:
                topo = scan_service_topology(root_path=str(root), mode="incremental")
            except Exception as e:
                logger.warning(f"Topology scan failed in DatabaseImpactProvider: {e}")
                return ProviderResult(warnings=[ImpactWarning(code="DB_TOPO_FAIL", message=str(e))])

        normalized_entities = topo.get("entities", [])
        normalized_rels = topo.get("relationships", [])

        clean_target_files = {f.replace("\\", "/").strip("./") for f in query.files}
        target_symbols_lower = {s.lower() for s in query.symbols}

        # 2. Index database entities
        tables_by_id: dict[str, dict[str, Any]] = {}
        models_by_id: dict[str, dict[str, Any]] = {}
        instances_by_id: dict[str, dict[str, Any]] = {}

        for ent in normalized_entities:
            e_type = ent.get("type")
            e_id = ent.get("id", "")
            if e_type == "database_table":
                tables_by_id[e_id] = ent
            elif e_type == "orm_model":
                models_by_id[e_id] = ent
            elif e_type == "database_instance":
                instances_by_id[e_id] = ent

        # 3. Direct matching: ORM models & tables defined or referenced in target files/symbols
        impacted_table_ids: set[str] = set()

        for model_id, model in models_by_id.items():
            model_file = model.get("file", "").replace("\\", "/").strip("./")
            model_name = model.get("name", "")
            file_match = any(_is_file_match(model_file, tf) for tf in clean_target_files)
            symbol_match = model_name.lower() in target_symbols_lower

            if file_match or symbol_match:
                entities.append(
                    ImpactedEntity(
                        id=model_id,
                        entity_type="orm_model",
                        name=model_name,
                        path=model_file,
                        confidence=1.0,
                        tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                        reason=f"ORM Model in {model_file}",
                        direct_or_transitive="direct",
                        metadata=model.get("attributes", {}),
                    )
                )

        # Match table entities directly
        for tbl_id, tbl in tables_by_id.items():
            tbl_file = tbl.get("file", "").replace("\\", "/").strip("./")
            tbl_name = tbl.get("name", "")
            file_match = any(_is_file_match(tbl_file, tf) for tf in clean_target_files)
            symbol_match = tbl_name.lower() in target_symbols_lower

            if file_match or symbol_match:
                impacted_table_ids.add(tbl_id)
                entities.append(
                    ImpactedEntity(
                        id=tbl_id,
                        entity_type="database_table",
                        name=tbl_name,
                        path=tbl_file,
                        confidence=1.0,
                        tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                        reason=f"Database table defined/referenced in {tbl_file}",
                        direct_or_transitive="direct",
                        metadata=tbl.get("attributes", {}),
                    )
                )

        # Check relationships (maps_to, reads_from, writes_to)
        for rel in normalized_rels:
            source_id = rel.get("source_id", "")
            target_id = rel.get("target_id", "")
            rel_type = rel.get("rel_type", "")

            # If an ORM model maps to a table, include the table
            if rel_type == "maps_to" and (source_id in [e.id for e in entities if e.entity_type == "orm_model"]):
                if target_id in tables_by_id and target_id not in impacted_table_ids:
                    impacted_table_ids.add(target_id)
                    tbl = tables_by_id[target_id]
                    entities.append(
                        ImpactedEntity(
                            id=target_id,
                            entity_type="database_table",
                            name=tbl.get("name", ""),
                            path=tbl.get("file", ""),
                            confidence=1.0,
                            tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                            reason=f"Mapped to by ORM model {source_id}",
                            direct_or_transitive="direct",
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
                    )
                )

            # If code reads_from or writes_to a table
            if rel_type in ("reads_from", "writes_to"):
                rel_file = rel.get("attributes", {}).get("file", "").replace("\\", "/").strip("./")
                if any(_is_file_match(rel_file, tf) for tf in clean_target_files):
                    if target_id in tables_by_id and target_id not in impacted_table_ids:
                        impacted_table_ids.add(target_id)
                        tbl = tables_by_id[target_id]
                        entities.append(
                            ImpactedEntity(
                                id=target_id,
                                entity_type="database_table",
                                name=tbl.get("name", ""),
                                path=tbl.get("file", ""),
                                confidence=1.0,
                                tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                reason=f"Queried ({rel_type}) by {rel_file}",
                                direct_or_transitive="direct",
                                metadata=tbl.get("attributes", {}),
                            )
                        )
                    edges.append(
                        UnifiedImpactEdge(
                            source=f"file:{rel_file}",
                            target=target_id,
                            relationship=rel_type,
                            confidence=1.0,
                            tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                        )
                    )

        # 4. Transitive foreign-key traversal (up to query.max_depth)
        current_layer = set(impacted_table_ids)
        visited_fk: set[str] = set(impacted_table_ids)

        for _ in range(max(1, query.max_depth)):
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
                            entities.append(
                                ImpactedEntity(
                                    id=dst,
                                    entity_type="database_table",
                                    name=tbl.get("name", ""),
                                    path=tbl.get("file", ""),
                                    confidence=0.85,
                                    tier=ConfidenceTier.CONFIRMED_TRANSITIVE.value,
                                    reason=f"Foreign key target from {src}",
                                    direct_or_transitive="transitive",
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
                            )
                        )
            if not next_layer:
                break
            current_layer = next_layer

        # 5. Connect database instances (with sensitive URI sanitization)
        for inst_id, inst in instances_by_id.items():
            attrs = dict(inst.get("attributes", {}))
            sanitized_attrs = {k: sanitize_sensitive_text(str(v)) for k, v in attrs.items()}
            # If any impacted table links to this database instance
            entities.append(
                ImpactedEntity(
                    id=inst_id,
                    entity_type="database_instance",
                    name=inst.get("name", ""),
                    path=inst.get("file", ""),
                    confidence=1.0,
                    tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                    reason="Configured database instance",
                    direct_or_transitive="direct",
                    metadata=sanitized_attrs,
                )
            )

        return ProviderResult(
            entities=entities,
            edges=edges,
            warnings=warnings,
            metadata={
                "impacted_tables": len(impacted_table_ids),
                "foreign_keys_traversed": len([e for e in edges if e.relationship == "foreign_key_to"]),
            },
        )
