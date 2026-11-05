"""Unified Impact Engine orchestrating cross-layer intelligence providers and graph synthesis."""
from __future__ import annotations

import asyncio
import logging
from time import perf_counter
from typing import Any

from .models import (
    ImpactedEntity,
    ImpactWarning,
    UnifiedImpactEdge,
    UnifiedImpactQuery,
    UnifiedImpactReport,
)
from .providers.base import ImpactProvider, ProviderResult
from .providers.code import CodeImpactProvider
from .providers.topology import TopologyImpactProvider
from .providers.database import DatabaseImpactProvider
from .providers.documentation import DocumentationImpactProvider

logger = logging.getLogger(__name__)


class UnifiedImpactEngine:
    """Orchestrates multi-domain impact analysis across code, APIs, services, databases, and documentation."""

    def __init__(self, providers: list[ImpactProvider] | None = None):
        if providers is not None:
            self.providers = providers
        else:
            self.providers = [
                CodeImpactProvider(),
                TopologyImpactProvider(),
                DatabaseImpactProvider(),
                DocumentationImpactProvider(),
            ]

    async def analyze(
        self,
        query: UnifiedImpactQuery,
        context: dict[str, Any] | None = None,
    ) -> UnifiedImpactReport:
        """Executes cross-layer impact discovery, stitching entities into a unified graph report."""
        start_time = perf_counter()
        ctx = dict(context or {})

        # 1. Filter active providers based on query flags
        active_providers: list[ImpactProvider] = []
        for p in self.providers:
            if p.name == "code" and not query.include_code:
                continue
            if p.name == "topology" and not query.include_topology:
                continue
            if p.name == "database" and not query.include_db:
                continue
            if p.name == "documentation" and not query.include_docs:
                continue
            active_providers.append(p)

        # 2. Concurrently execute providers with exception shielding
        results: list[tuple[str, ProviderResult | Exception]] = []
        tasks = [p.analyze(query, ctx) for p in active_providers]
        raw_outputs = await asyncio.gather(*tasks, return_exceptions=True)

        for p, output in zip(active_providers, raw_outputs):
            results.append((p.name, output))

        # 3. Aggregate entities, edges, warnings, and provider-specific metadata
        entity_map: dict[str, ImpactedEntity] = {}
        edge_set: set[tuple[str, str, str]] = set()
        edges: list[UnifiedImpactEdge] = []
        warnings: list[ImpactWarning] = []
        executed_providers: list[str] = []
        impacted_code_meta: dict[str, Any] = {
            "symbols_analyzed": list(query.symbols),
            "direct_callers": [],
            "tests_affected": [],
        }

        for p_name, res in results:
            if isinstance(res, Exception):
                logger.error(f"Impact provider {p_name} failed: {res}")
                warnings.append(
                    ImpactWarning(
                        code=f"{p_name.upper()}_PROVIDER_ERROR",
                        message=f"Provider {p_name} failed: {res}",
                        severity="error",
                    )
                )
                continue

            executed_providers.append(p_name)
            warnings.extend(res.warnings)

            # Ingest entities (higher confidence wins on duplicate IDs)
            for ent in res.entities:
                if ent.id not in entity_map or ent.confidence > entity_map[ent.id].confidence:
                    entity_map[ent.id] = ent

            # Ingest edges (deduplicate by source, target, relationship)
            for edge in res.edges:
                key = (edge.source, edge.target, edge.relationship)
                if key not in edge_set:
                    edge_set.add(key)
                    edges.append(edge)

            # Ingest provider metadata
            if p_name == "code":
                impacted_code_meta["symbols_analyzed"] = sorted(
                    list(set(impacted_code_meta["symbols_analyzed"] + res.metadata.get("symbols_analyzed", [])))
                )
                impacted_code_meta["direct_callers"] = res.metadata.get("direct_callers", [])
                impacted_code_meta["tests_affected"] = res.metadata.get("tests_affected", [])

        # 4. Cross-layer graph stitching: connect code symbols -> exposed routes -> services
        for route_ent in [e for e in entity_map.values() if e.entity_type == "http_route"]:
            for svc_ent in [e for e in entity_map.values() if e.entity_type == "service"]:
                key = (svc_ent.id, route_ent.id, "exposes")
                if key not in edge_set:
                    edge_set.add(key)
                    edges.append(
                        UnifiedImpactEdge(
                            source=svc_ent.id,
                            target=route_ent.id,
                            relationship="exposes",
                            confidence=route_ent.confidence,
                            tier=route_ent.tier,
                        )
                    )

        # 5. Segment entities into categorized report structures
        impacted_services: list[dict[str, Any]] = [
            e.to_dict() for e in entity_map.values() if e.entity_type == "service"
        ]
        impacted_routes: list[dict[str, Any]] = [
            e.to_dict() for e in entity_map.values() if e.entity_type in ("http_route", "proto_rpc", "topic")
        ]
        impacted_databases: list[dict[str, Any]] = [
            e.to_dict() for e in entity_map.values() if e.entity_type in ("database_table", "database_instance", "orm_model")
        ]
        impacted_docs: list[dict[str, Any]] = [
            e.to_dict() for e in entity_map.values() if e.entity_type == "documentation"
        ]

        # 6. Aggregate risk score calculation
        risk_score, risk_level = self._calculate_risk(
            callers_count=len(impacted_code_meta["direct_callers"]),
            tests_count=len(impacted_code_meta["tests_affected"]),
            routes_count=len(impacted_routes),
            tables_count=len(impacted_databases),
            warnings_count=len([w for w in warnings if w.severity in ("warning", "error")]),
        )

        # 7. Build summary text
        summary = (
            f"Unified impact analysis: "
            f"{len(impacted_services)} service(s), "
            f"{len(impacted_routes)} API route(s)/topic(s), "
            f"{len(impacted_databases)} database entity(ies), "
            f"{len(impacted_code_meta['direct_callers'])} code caller(s), and "
            f"{len(impacted_docs)} documentation file(s) affected."
        )

        elapsed_ms = round((perf_counter() - start_time) * 1000, 2)
        metrics = {
            "duration_ms": elapsed_ms,
            "providers_executed": executed_providers,
            "total_entities": len(entity_map),
            "total_edges": len(edges),
        }

        return UnifiedImpactReport(
            target_files=query.files,
            target_symbols=query.symbols,
            impacted_services=impacted_services,
            impacted_routes=impacted_routes,
            impacted_databases=impacted_databases,
            impacted_code=impacted_code_meta,
            impacted_docs=impacted_docs,
            graph_edges=[e.to_dict() for e in edges],
            warnings=[w.to_dict() for w in warnings],
            risk_score=risk_score,
            risk_level=risk_level,
            summary=summary,
            metrics=metrics,
        )

    def _calculate_risk(
        self,
        callers_count: int,
        tests_count: int,
        routes_count: int,
        tables_count: int,
        warnings_count: int,
    ) -> tuple[float, str]:
        """Calculates normalized blast radius risk score (0.0 to 1.0) and categorical level."""
        score = 0.05  # Base baseline
        score += min(0.30, callers_count * 0.05)
        score += min(0.25, routes_count * 0.10)
        score += min(0.25, tables_count * 0.08)
        score += min(0.15, warnings_count * 0.05)

        normalized = round(min(1.0, max(0.0, score)), 2)
        if normalized >= 0.65:
            level = "high"
        elif normalized >= 0.35:
            level = "medium"
        else:
            level = "low"

        return normalized, level

