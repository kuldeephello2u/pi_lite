"""Unified Impact Engine orchestrating cross-layer intelligence providers and deterministic graph synthesis."""
from __future__ import annotations

import asyncio
import logging
from time import perf_counter
from typing import Any

from .models import (
    ConfidenceTier,
    ImpactSeverity,
    ImpactedEntity,
    ImpactWarning,
    ResolutionEvidence,
    UnifiedImpactEdge,
    UnifiedImpactQuery,
    UnifiedImpactReport,
)
from .providers.base import ImpactProvider, ProviderResult, ProviderStatus
from .providers.code import CodeImpactProvider
from .providers.topology import TopologyImpactProvider
from .providers.database import DatabaseImpactProvider
from .providers.documentation import DocumentationImpactProvider
from .providers.scip_evidence import apply_scip_evidence, is_scip_evidence_enabled

logger = logging.getLogger(__name__)

# Severity hierarchy for deterministic tie-breaking and risk calculation
SEVERITY_RANKS = {
    ImpactSeverity.CRITICAL.value: 4,
    ImpactSeverity.HIGH.value: 3,
    ImpactSeverity.MEDIUM.value: 2,
    ImpactSeverity.LOW.value: 1,
}

# Tier hierarchy for deterministic tie-breaking
TIER_RANKS = {
    ConfidenceTier.CONFIRMED_DIRECT.value: 6,
    ConfidenceTier.CONFIRMED_TRANSITIVE.value: 5,
    ConfidenceTier.PROBABLE_SERVICE.value: 4,
    ConfidenceTier.PROBABLE_COMPONENT.value: 3,
    ConfidenceTier.INFERRED_CONTRACT.value: 2,
    ConfidenceTier.UNRESOLVED.value: 1,
}

# Evidence verification rank hierarchy
EVIDENCE_RANKS = {
    ResolutionEvidence.STATIC_RESOLVED.value: 3,
    ResolutionEvidence.RUNTIME_TRACED.value: 3,
    ResolutionEvidence.HEURISTIC_TEXTUAL.value: 2,
    ResolutionEvidence.UNKNOWN.value: 1,
}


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
        """Executes cross-layer impact discovery, stitching entities into a deterministic unified graph report."""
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

        # 2. Concurrently execute providers with timeout shielding
        providers_completed: list[str] = []
        providers_failed: list[str] = []
        warnings: list[ImpactWarning] = []
        provider_results: list[tuple[str, ProviderResult]] = []
        is_partial = False

        async def _run_provider(prov: ImpactProvider) -> tuple[str, ProviderResult | Exception]:
            try:
                res = await asyncio.wait_for(
                    prov.analyze(query, ctx),
                    timeout=query.provider_timeout_seconds,
                )
                return prov.name, res
            except asyncio.TimeoutError:
                return prov.name, TimeoutError(f"Provider '{prov.name}' timed out after {query.provider_timeout_seconds}s")
            except Exception as e:
                return prov.name, e

        tasks = [_run_provider(p) for p in active_providers]
        run_outputs = await asyncio.gather(*tasks)

        for p_name, out in run_outputs:
            if isinstance(out, TimeoutError):
                providers_failed.append(p_name)
                is_partial = True
                warnings.append(
                    ImpactWarning(
                        code=f"{p_name.upper()}_TIMEOUT",
                        message=str(out),
                        severity="warning",
                    )
                )
            elif isinstance(out, Exception):
                providers_failed.append(p_name)
                is_partial = True
                warnings.append(
                    ImpactWarning(
                        code=f"{p_name.upper()}_FAILURE",
                        message=f"Provider '{p_name}' failed: {out}",
                        severity="error",
                    )
                )
            else:
                if out.status == ProviderStatus.FAILED.value:
                    providers_failed.append(p_name)
                    is_partial = True
                    warnings.extend(out.warnings)
                elif out.status == ProviderStatus.PARTIAL.value:
                    providers_completed.append(p_name)
                    is_partial = True
                    warnings.extend(out.warnings)
                    provider_results.append((p_name, out))
                else:
                    providers_completed.append(p_name)
                    warnings.extend(out.warnings)
                    provider_results.append((p_name, out))

        # 3. Deterministic Entity Reconciliation & Deduplication
        entity_map: dict[str, ImpactedEntity] = {}
        edge_map: dict[tuple[str, str, str], UnifiedImpactEdge] = {}
        impacted_code_meta: dict[str, Any] = {
            "symbols_analyzed": list(query.symbols),
            "direct_callers": [],
            "tests_affected": [],
            "heuristic_candidates": [],
            "invariant_tests": [],
        }
        unresolved_callsites: list[dict[str, Any]] = []

        for p_name, res in provider_results:
            # Reconcile entities
            for ent in res.entities:
                if ent.id not in entity_map:
                    entity_map[ent.id] = ent
                else:
                    # Reconcile existing entity with incoming entity
                    existing = entity_map[ent.id]
                    entity_map[ent.id] = self._reconcile_entities(existing, ent)

            # Reconcile edges
            for edge in res.edges:
                key = (edge.source, edge.target, edge.relationship)
                if key not in edge_map:
                    edge_map[key] = edge
                else:
                    existing_edge = edge_map[key]
                    edge_map[key] = self._reconcile_edges(existing_edge, edge)

            # Ingest provider-specific code metadata
            if p_name == "code":
                impacted_code_meta["symbols_analyzed"] = sorted(
                    list(set(impacted_code_meta["symbols_analyzed"] + res.metadata.get("symbols_analyzed", [])))
                )
                impacted_code_meta["direct_callers"] = sorted(
                    list(set(impacted_code_meta["direct_callers"] + res.metadata.get("direct_callers", [])))
                )
                impacted_code_meta["tests_affected"] = sorted(
                    list(set(impacted_code_meta["tests_affected"] + res.metadata.get("tests_affected", [])))
                )
                impacted_code_meta["heuristic_candidates"] = sorted(
                    list(set(impacted_code_meta["heuristic_candidates"] + res.metadata.get("heuristic_candidates", [])))
                )
                impacted_code_meta["invariant_tests"] = sorted(
                    list(set(impacted_code_meta["invariant_tests"] + res.metadata.get("invariant_tests", [])))
                )
                unresolved_callsites.extend(res.metadata.get("unresolved_callsites", []))

        # 4. Cross-layer graph stitching: connect code symbols -> exposed routes -> services -> database tables
        has_routes_or_services = any(e.entity_type in ("http_route", "service") for e in entity_map.values())
        topo = ctx.get("topology")
        if topo is None and query.include_topology and has_routes_or_services:
            try:
                from ..topology_scanner import scan_service_topology
                topo = scan_service_topology(root_path=query.workspace_root, mode="cached")
                ctx["topology"] = topo
            except Exception:
                topo = {}

        for route_ent in [e for e in entity_map.values() if e.entity_type == "http_route"]:
            for svc_ent in [e for e in entity_map.values() if e.entity_type == "service"]:
                if svc_ent.name in route_ent.path or (route_ent.metadata and route_ent.metadata.get("service") == svc_ent.name) or not route_ent.path:
                    key = (svc_ent.id, route_ent.id, "exposes")
                    if key not in edge_map:
                        edge_map[key] = UnifiedImpactEdge(
                        source=svc_ent.id,
                        target=route_ent.id,
                        relationship="exposes",
                        confidence=route_ent.confidence,
                        tier=route_ent.tier,
                        severity=route_ent.severity,
                        evidence="Service exposes HTTP endpoint",
                        classification="stitched_service_route",
                        hop_distance=max(svc_ent.hop_distance, route_ent.hop_distance),
                    )

        # Stitch database tables accessed by any impacted service
        if isinstance(topo, dict):
            topo_rels = topo.get("relationships", [])
            topo_ents = topo.get("entities", [])
            for svc_ent in [e for e in list(entity_map.values()) if e.entity_type == "service"]:
                svc_name = svc_ent.name
                for rel in topo_rels:
                    rel_type = rel.get("rel_type")
                    if rel_type in ("writes_to", "reads_from"):
                        src_id = rel.get("source_id", "")
                        dst_id = rel.get("target_id", "")
                        if src_id.startswith(f"{svc_name}:") or src_id == f"service:{svc_name}":
                            matching_tbl = next((t for t in topo_ents if (t.get("entity_id") == dst_id or t.get("id") == dst_id)), None)
                            if not matching_tbl:
                                raw_dst_name = dst_id.split(":")[-1].lower()
                                matching_tbl = next(
                                    (
                                        t for t in topo_ents
                                        if (t.get("entity_type") or t.get("type")) == "database_table"
                                        and (
                                            (t.get("identifier") or t.get("name") or "").lower() == raw_dst_name
                                            or t.get("attributes", {}).get("table_name", "").lower() == raw_dst_name
                                            or (t.get("identifier") or t.get("name") or "").replace("_", "").lower() == raw_dst_name.replace("_", "")
                                        )
                                    ),
                                    None,
                                )
                            if matching_tbl:
                                tbl_name = (
                                    matching_tbl.get("identifier")
                                    or matching_tbl.get("name")
                                    or matching_tbl.get("attributes", {}).get("table_name")
                                    or dst_id.split(":")[-1]
                                )
                                tbl_file = matching_tbl.get("file", "")
                                tbl_attrs = matching_tbl.get("attributes", {})
                            else:
                                tbl_name = dst_id.split(":")[-1]
                                tbl_file = ""
                                tbl_attrs = {}

                            tbl_id = f"database_table:{tbl_name}"
                            tbl_hop = svc_ent.hop_distance + 1
                            severity = ImpactSeverity.CRITICAL.value if rel_type == "writes_to" else ImpactSeverity.HIGH.value

                            is_heur = bool(tbl_attrs.get("is_heuristic")) or tbl_attrs.get("evidence_classification") == "heuristic_plural" or (matching_tbl and float(matching_tbl.get("confidence", 1.0)) < 0.75)
                            inference_method = "naming heuristic" if is_heur else ("explicit ORM declaration" if matching_tbl and matching_tbl.get("file") else "schema evidence")
                            tbl_attrs["inference_method"] = inference_method
                            tbl_conf = 0.50 if is_heur else (0.85 if svc_ent.hop_distance > 1 else 1.0)
                            tbl_tier = ConfidenceTier.INFERRED_CONTRACT.value if is_heur else (
                                ConfidenceTier.CONFIRMED_TRANSITIVE.value if svc_ent.hop_distance > 1 else ConfidenceTier.CONFIRMED_DIRECT.value
                            )
                            tbl_class = "heuristic_service_database" if is_heur else f"service_database_{rel_type}"
                            tbl_res_ev = ResolutionEvidence.HEURISTIC_TEXTUAL.value if is_heur else ResolutionEvidence.STATIC_RESOLVED.value

                            if tbl_id not in entity_map:
                                entity_map[tbl_id] = ImpactedEntity(
                                    id=tbl_id,
                                    entity_type="database_table",
                                    name=tbl_name,
                                    path=tbl_file,
                                    confidence=tbl_conf,
                                    tier=tbl_tier,
                                    severity=severity,
                                    reason=f"Queried ({rel_type}) by service {svc_name} (evidence: {inference_method})",
                                    evidence=rel.get("evidence") or f"{svc_name} {rel_type} {tbl_name} [via {inference_method}]",
                                    classification=tbl_class,
                                    direct_or_transitive="direct" if svc_ent.hop_distance <= 1 else "transitive",
                                    hop_distance=tbl_hop,
                                    resolution_evidence=tbl_res_ev,
                                    metadata=tbl_attrs,
                                )

                            edge_key = (svc_ent.id, tbl_id, rel_type)
                            if edge_key not in edge_map:
                                edge_map[edge_key] = UnifiedImpactEdge(
                                    source=svc_ent.id,
                                    target=tbl_id,
                                    relationship=rel_type,
                                    confidence=tbl_conf,
                                    tier=tbl_tier,
                                    severity=severity,
                                    evidence=f"Service {svc_name} executes {rel_type} on table {tbl_name}",
                                    classification=tbl_class,
                                    hop_distance=tbl_hop,
                                    resolution_evidence=tbl_res_ev,
                                )

        # 5. Resource Bounds & Truncation with Target & Direct Dependency Preservation
        truncated = False
        all_entities = list(entity_map.values())
        if len(all_entities) > query.max_entities:
            truncated = True
            is_partial = True
            # Sort deterministically prioritizing targets (hop 0), then direct (hop 1), then severity, confidence
            all_entities.sort(
                key=lambda e: (
                    0 if e.hop_distance == 0 else 1 if e.hop_distance == 1 else 2,
                    -SEVERITY_RANKS.get(e.severity, 1),
                    -e.confidence,
                    e.hop_distance,
                    e.id,
                )
            )
            retained_entities = all_entities[: query.max_entities]
            omitted_entities = all_entities[query.max_entities :]
            entity_map = {e.id: e for e in retained_entities}

            omitted_direct = [e for e in omitted_entities if e.hop_distance == 1]
            omitted_transitive = [e for e in omitted_entities if e.hop_distance > 1]

            if omitted_direct:
                omitted_ids_sample = ", ".join(e.id for e in omitted_direct[:5])
                if len(omitted_direct) > 5:
                    omitted_ids_sample += f", ... (+{len(omitted_direct) - 5} more)"
                warnings.append(
                    ImpactWarning(
                        code="DIRECT_DEPENDENCIES_TRUNCATED",
                        message=(
                            f"Entity budget limit ({query.max_entities}) exceeded by direct dependencies. "
                            f"{len(omitted_direct)} direct dependencies were omitted: [{omitted_ids_sample}]. "
                            f"Consider increasing max_entities."
                        ),
                        severity="warning",
                    )
                )

            warnings.append(
                ImpactWarning(
                    code="RESOURCE_BUDGET_EXCEEDED",
                    message=(
                        f"Impacted entities truncated from {len(all_entities)} to budget limit of {query.max_entities}. "
                        f"Retained {len(retained_entities)} (targets: {len([e for e in retained_entities if e.hop_distance == 0])}, "
                        f"direct: {len([e for e in retained_entities if e.hop_distance == 1])}, "
                        f"transitive: {len([e for e in retained_entities if e.hop_distance > 1])}). "
                        f"Omitted {len(omitted_direct)} direct, {len(omitted_transitive)} transitive entities."
                    ),
                    severity="warning",
                )
            )

        # Filter edges to only retained entities and enforce max_edges
        retained_ids = set(entity_map.keys())
        filtered_edges = [
            edge for edge in edge_map.values()
            if edge.source in retained_ids or edge.target in retained_ids or edge.source.startswith("file:")
        ]
        if len(filtered_edges) > query.max_edges:
            truncated = True
            # Prioritize edges where BOTH endpoints are retained entities
            filtered_edges.sort(
                key=lambda edge: (
                    0 if (edge.source in retained_ids and edge.target in retained_ids) else 1,
                    -SEVERITY_RANKS.get(edge.severity, 1),
                    -edge.confidence,
                    edge.hop_distance,
                    edge.source,
                    edge.target,
                )
            )
            omitted_edges = filtered_edges[query.max_edges :]
            filtered_edges = filtered_edges[: query.max_edges]
            warnings.append(
                ImpactWarning(
                    code="EDGES_BUDGET_EXCEEDED",
                    message=f"Impacted relationships truncated from {len(filtered_edges) + len(omitted_edges)} to budget limit of {query.max_edges}. {len(omitted_edges)} edge(s) omitted.",
                    severity="warning",
                )
            )

        # 6. Deterministic Output Sorting
        impacted_services = sorted(
            [e.to_dict() for e in entity_map.values() if e.entity_type == "service"],
            key=lambda x: x["id"],
        )
        impacted_routes = sorted(
            [e.to_dict() for e in entity_map.values() if e.entity_type in ("http_route", "proto_rpc", "topic")],
            key=lambda x: x["id"],
        )
        impacted_databases = sorted(
            [e.to_dict() for e in entity_map.values() if e.entity_type in ("database_table", "database_instance", "orm_model")],
            key=lambda x: x["id"],
        )
        impacted_docs = sorted(
            [e.to_dict() for e in entity_map.values() if e.entity_type == "documentation"],
            key=lambda x: x["path"],
        )
        graph_edges = sorted(
            [e.to_dict() for e in filtered_edges],
            key=lambda x: (x["source"], x["target"], x["relationship"]),
        )
        sorted_warnings = sorted(
            [w.to_dict() for w in warnings],
            key=lambda x: (x["severity"], x["code"], x["message"]),
        )

        # 7. Independent Risk & Confidence Breakdown
        risk_score, risk_level, risk_basis = self._calculate_risk_and_assessment(
            callers_count=len(impacted_code_meta["direct_callers"]),
            tests_count=len(impacted_code_meta["tests_affected"]),
            routes_count=len(impacted_routes),
            databases_count=len(impacted_databases),
            critical_count=len([e for e in entity_map.values() if e.severity == ImpactSeverity.CRITICAL.value]),
            high_count=len([e for e in entity_map.values() if e.severity == ImpactSeverity.HIGH.value]),
            warnings_count=len([w for w in warnings if w.severity in ("warning", "error")]),
            is_partial=is_partial,
            truncated=truncated,
        )

        # Resolution distribution calculation across all discovered entities
        resolution_distribution: dict[str, int] = {
            ResolutionEvidence.STATIC_RESOLVED.value: 0,
            ResolutionEvidence.RUNTIME_TRACED.value: 0,
            ResolutionEvidence.HEURISTIC_TEXTUAL.value: 0,
            ResolutionEvidence.UNKNOWN.value: 0,
        }
        for ent in entity_map.values():
            ev = getattr(ent, "resolution_evidence", ResolutionEvidence.STATIC_RESOLVED.value)
            resolution_distribution[ev] = resolution_distribution.get(ev, 0) + 1

        # Dynamic dispatch answerability resolution
        if unresolved_callsites:
            answerability = "PARTIAL_DYNAMIC_GAP"
            is_partial = True
            warnings.append(
                ImpactWarning(
                    code="DYNAMIC_DISPATCH_GAP",
                    message=f"{len(unresolved_callsites)} dynamic dispatch callsite(s) could not be statically verified.",
                    severity="warning",
                )
            )
        elif not entity_map and providers_failed and not providers_completed:
            answerability = "UNANSWERABLE"
        else:
            answerability = "COMPLETE"

        # Re-sort warnings after adding dynamic gap warning
        sorted_warnings = sorted(
            [w.to_dict() for w in warnings],
            key=lambda x: (x["severity"], x["code"], x["message"]),
        )

        summary = (
            f"Unified impact analysis: "
            f"{len(impacted_services)} service(s), "
            f"{len(impacted_routes)} API route(s)/topic(s), "
            f"{len(impacted_databases)} database entity(ies), "
            f"{len(impacted_code_meta['direct_callers'])} code caller(s), and "
            f"{len(impacted_docs)} documentation file(s) affected."
            f"{' (Partial results due to provider degradation)' if is_partial else ''}"
            f"{' (Truncated to resource budget)' if truncated else ''}"
        )

        elapsed_ms = round((perf_counter() - start_time) * 1000, 2)
        metrics = {
            "duration_ms": elapsed_ms,
            "providers_executed": sorted(providers_completed),
            "providers_failed": sorted(providers_failed),
            "total_entities": len(entity_map),
            "total_edges": len(filtered_edges),
            "is_partial": is_partial,
            "truncated": truncated,
        }

        report = UnifiedImpactReport(
            target_files=sorted(query.files),
            target_symbols=sorted(query.symbols),
            impacted_services=impacted_services,
            impacted_routes=impacted_routes,
            impacted_databases=impacted_databases,
            impacted_code=impacted_code_meta,
            impacted_docs=impacted_docs,
            graph_edges=graph_edges,
            warnings=sorted_warnings,
            risk_score=risk_score,
            risk_level=risk_level,
            risk_assessment=risk_basis,
            summary=summary,
            is_partial=is_partial,
            truncated=truncated,
            answerability=answerability,
            unresolved_callsites=unresolved_callsites,
            resolution_distribution=resolution_distribution,
            providers_completed=sorted(providers_completed),
            providers_failed=sorted(providers_failed),
            metrics=metrics,
        )
        if is_scip_evidence_enabled():
            apply_scip_evidence(report, query)
        return report

    def _reconcile_entities(self, e1: ImpactedEntity, e2: ImpactedEntity) -> ImpactedEntity:
        """Deterministically reconciles two entity contributions with the same identifier."""
        # 1. Evidence combination
        evs = sorted(list(set(filter(None, [e1.evidence, e2.evidence]))))
        combined_evidence = " | ".join(evs)

        # 2. Confidence and tier resolution (highest confidence wins; tiebreak on tier rank)
        if e2.confidence > e1.confidence:
            winner_conf, winner_tier = e2.confidence, e2.tier
        elif e1.confidence > e2.confidence:
            winner_conf, winner_tier = e1.confidence, e1.tier
        else:
            winner_conf = e1.confidence
            t1_rank = TIER_RANKS.get(e1.tier, 0)
            t2_rank = TIER_RANKS.get(e2.tier, 0)
            winner_tier = e1.tier if t1_rank >= t2_rank else e2.tier

        # 3. Severity resolution (max severity rank)
        s1_rank = SEVERITY_RANKS.get(e1.severity, 1)
        s2_rank = SEVERITY_RANKS.get(e2.severity, 1)
        winner_severity = e1.severity if s1_rank >= s2_rank else e2.severity

        # 4. Hop distance resolution (minimum distance)
        winner_hop = min(e1.hop_distance, e2.hop_distance)

        # 5. Direct or transitive (direct wins)
        winner_dir = "direct" if "direct" in (e1.direct_or_transitive, e2.direct_or_transitive) else "transitive"

        # 6. Resolution evidence combination (higher verification rank wins)
        ev1_rank = EVIDENCE_RANKS.get(e1.resolution_evidence, 1)
        ev2_rank = EVIDENCE_RANKS.get(e2.resolution_evidence, 1)
        winner_ev = e1.resolution_evidence if ev1_rank >= ev2_rank else e2.resolution_evidence

        # 7. Merged metadata (keys sorted deterministically)
        merged_meta = dict(e1.metadata)
        merged_meta.update(e2.metadata)

        return ImpactedEntity(
            id=e1.id,
            entity_type=e1.entity_type,
            name=e1.name or e2.name,
            path=e1.path or e2.path,
            confidence=winner_conf,
            tier=winner_tier,
            severity=winner_severity,
            reason=e1.reason or e2.reason,
            evidence=combined_evidence,
            classification=e1.classification if s1_rank >= s2_rank else e2.classification,
            direct_or_transitive=winner_dir,
            hop_distance=winner_hop,
            resolution_evidence=winner_ev,
            metadata=merged_meta,
        )

    def _reconcile_edges(self, edge1: UnifiedImpactEdge, edge2: UnifiedImpactEdge) -> UnifiedImpactEdge:
        """Deterministically reconciles two edge contributions between the same nodes."""
        evs = sorted(list(set(filter(None, [edge1.evidence, edge2.evidence]))))
        combined_evidence = " | ".join(evs)
        winner_conf = max(edge1.confidence, edge2.confidence)
        s1_rank = SEVERITY_RANKS.get(edge1.severity, 1)
        s2_rank = SEVERITY_RANKS.get(edge2.severity, 1)
        winner_severity = edge1.severity if s1_rank >= s2_rank else edge2.severity

        edge_ev1 = getattr(edge1, "resolution_evidence", ResolutionEvidence.STATIC_RESOLVED.value)
        edge_ev2 = getattr(edge2, "resolution_evidence", ResolutionEvidence.STATIC_RESOLVED.value)
        ev1_rank = EVIDENCE_RANKS.get(edge_ev1, 1)
        ev2_rank = EVIDENCE_RANKS.get(edge_ev2, 1)
        winner_ev = edge_ev1 if ev1_rank >= ev2_rank else edge_ev2

        merged_attrs = dict(edge1.attributes)
        merged_attrs.update(edge2.attributes)

        return UnifiedImpactEdge(
            source=edge1.source,
            target=edge1.target,
            relationship=edge1.relationship,
            confidence=winner_conf,
            tier=edge1.tier if edge1.confidence >= edge2.confidence else edge2.tier,
            severity=winner_severity,
            evidence=combined_evidence,
            classification=edge1.classification or edge2.classification,
            hop_distance=min(edge1.hop_distance, edge2.hop_distance),
            resolution_evidence=winner_ev,
            attributes=merged_attrs,
        )

    def _calculate_risk_and_assessment(
        self,
        callers_count: int,
        tests_count: int,
        routes_count: int,
        databases_count: int,
        critical_count: int,
        high_count: int,
        warnings_count: int,
        is_partial: bool,
        truncated: bool,
    ) -> tuple[float, str, dict[str, Any]]:
        """Calculates normalized blast radius risk score and detailed assessment basis."""
        score = 0.05
        score += min(0.30, callers_count * 0.05)
        score += min(0.25, routes_count * 0.08)
        score += min(0.25, databases_count * 0.08)
        score += min(0.15, critical_count * 0.08)
        score += min(0.10, high_count * 0.03)
        score += min(0.10, warnings_count * 0.03)

        normalized = round(min(1.0, max(0.0, score)), 2)
        if critical_count > 0 or normalized >= 0.80:
            level = "critical"
        elif normalized >= 0.55:
            level = "high"
        elif normalized >= 0.30:
            level = "medium"
        else:
            level = "low"

        assessment_basis = {
            "score": normalized,
            "level": level,
            "factors": {
                "direct_callers": callers_count,
                "tests_affected": tests_count,
                "exposed_routes_topics": routes_count,
                "database_entities": databases_count,
                "critical_entities": critical_count,
                "high_severity_entities": high_count,
                "warnings_present": warnings_count,
            },
            "partial_analysis": is_partial,
            "resource_truncated": truncated,
        }

        return normalized, level, assessment_basis
