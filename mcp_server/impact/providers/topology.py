"""Topology Impact Provider mapping code files and symbols to services, routes, RPCs, and topics."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from ..models import (
    ConfidenceTier,
    ImpactSeverity,
    ImpactedEntity,
    ImpactWarning,
    UnifiedImpactEdge,
    UnifiedImpactQuery,
)
from .base import ImpactProvider, ProviderResult, ProviderStatus
from ...topology_scanner import scan_service_topology
from ...topology.service_identity import ServiceIdentityResolver

logger = logging.getLogger(__name__)


def _is_file_match(path1: str, path2: str) -> bool:
    if path1 == path2:
        return True
    p1 = path1.replace("\\", "/").strip("./")
    p2 = path2.replace("\\", "/").strip("./")
    return p1 == p2 or p1.endswith("/" + p2) or p2.endswith("/" + p1)


class TopologyImpactProvider(ImpactProvider):
    """Maps modified code files and symbols to exposed API routes, RPC contracts, message topics, and service boundaries."""

    @property
    def name(self) -> str:
        return "topology"

    async def analyze(self, query: UnifiedImpactQuery, context: dict[str, Any]) -> ProviderResult:
        entities: list[ImpactedEntity] = []
        edges: list[UnifiedImpactEdge] = []
        warnings: list[ImpactWarning] = []
        status = ProviderStatus.SUCCESS.value

        root = Path(query.workspace_root).resolve()
        resolver = ServiceIdentityResolver()

        # 1. Retrieve topology snapshot (from context if precomputed, otherwise scan cached/incremental)
        topo = context.get("topology")
        if topo is None:
            try:
                topo = scan_service_topology(root_path=str(root), mode="incremental")
            except Exception as e:
                logger.warning(f"Topology scan failed in TopologyImpactProvider: {e}")
                warnings.append(
                    ImpactWarning(
                        code="TOPOLOGY_SCAN_FAILED",
                        message=f"Topology extraction failed: {e}",
                        severity="error",
                    )
                )
                return ProviderResult(status=ProviderStatus.FAILED.value, warnings=warnings)

        clean_target_files = {f.replace("\\", "/").strip("./") for f in query.files}
        target_symbols_lower = {s.lower() for s in query.symbols}

        # 2. Resolve Service Boundaries for Target Files
        resolved_services: set[str] = set()
        for file_path in query.files:
            abs_p = root / file_path if not Path(file_path).is_absolute() else Path(file_path)
            res = resolver.resolve_detailed(root, abs_p)
            svc_name = res.service
            if svc_name and svc_name not in resolved_services and svc_name != "root":
                resolved_services.add(svc_name)
                tier_val = (
                    ConfidenceTier.PROBABLE_SERVICE.value
                    if res.tier == "confirmed_service"
                    else ConfidenceTier.PROBABLE_COMPONENT.value
                    if res.tier == "probable_component"
                    else ConfidenceTier.UNRESOLVED.value
                )
                svc_entity_id = f"service:{svc_name}"
                entities.append(
                    ImpactedEntity(
                        id=svc_entity_id,
                        entity_type="service",
                        name=svc_name,
                        path=file_path,
                        confidence=res.confidence,
                        tier=tier_val,
                        severity=ImpactSeverity.MEDIUM.value,
                        reason=f"Encloses changed file {file_path}",
                        evidence=res.evidence or f"Directory marker resolution in {file_path}",
                        classification="service_boundary",
                        direct_or_transitive="direct",
                        hop_distance=1,
                        metadata={
                            "deployable": res.deployable,
                            "tier": res.tier,
                            "source": res.source,
                        },
                    )
                )
                edges.append(
                    UnifiedImpactEdge(
                        source=f"file:{file_path}",
                        target=svc_entity_id,
                        relationship="runs",
                        confidence=res.confidence,
                        tier=tier_val,
                        severity=ImpactSeverity.MEDIUM.value,
                        evidence="Service directory containment",
                        classification="service_containment",
                        hop_distance=1,
                    )
                )

        # 3. HTTP Routes Mapping
        for route in topo.get("http_routes", []):
            route_file = route.get("file", "").replace("\\", "/").strip("./")
            path = route.get("path", "")
            method = route.get("method", "GET").upper()
            framework = route.get("framework", "")

            # Match on file path or matching symbol in path
            file_match = any(_is_file_match(route_file, tf) for tf in clean_target_files)
            symbol_match = any(sym in path.lower() for sym in target_symbols_lower) if target_symbols_lower else False

            if file_match or symbol_match:
                route_id = f"http_route:{method}:{path}"
                confidence = 1.0 if file_match else 0.50
                tier = ConfidenceTier.CONFIRMED_DIRECT.value if file_match else ConfidenceTier.INFERRED_CONTRACT.value
                reason = f"Defined in changed file {route_file}" if file_match else f"Path contains target symbol keyword"
                severity = ImpactSeverity.CRITICAL.value if method in ("POST", "PUT", "DELETE", "PATCH") else ImpactSeverity.HIGH.value

                entities.append(
                    ImpactedEntity(
                        id=route_id,
                        entity_type="http_route",
                        name=f"{method} {path}",
                        path=route_file,
                        confidence=confidence,
                        tier=tier,
                        severity=severity,
                        reason=reason,
                        evidence=f"{framework} route decorator in {route_file}" if file_match else f"Keyword heuristic match on {path}",
                        classification="direct_http_route" if file_match else "inferred_http_route",
                        direct_or_transitive="direct" if file_match else "transitive",
                        hop_distance=1,
                        metadata={
                            "method": method,
                            "path": path,
                            "framework": framework,
                            "file": route_file,
                        },
                    )
                )
                edges.append(
                    UnifiedImpactEdge(
                        source=f"file:{route_file}",
                        target=route_id,
                        relationship="exposes",
                        confidence=confidence,
                        tier=tier,
                        severity=severity,
                        evidence=f"Route declaration in {route_file}",
                        classification="endpoint_exposure",
                        hop_distance=1,
                    )
                )

        # 4. Proto RPC Contracts Mapping
        for rpc_item in topo.get("proto_rpcs", []):
            rpc_file = rpc_item.get("file", "").replace("\\", "/").strip("./")
            service = rpc_item.get("service", "")
            rpc_name = rpc_item.get("rpc", "")

            file_match = any(_is_file_match(rpc_file, tf) for tf in clean_target_files)
            symbol_match = rpc_name.lower() in target_symbols_lower or service.lower() in target_symbols_lower

            if file_match or symbol_match:
                rpc_id = f"proto_rpc:{service}:{rpc_name}"
                confidence = 1.0 if file_match else 0.85
                tier = ConfidenceTier.CONFIRMED_DIRECT.value if file_match else ConfidenceTier.CONFIRMED_TRANSITIVE.value

                entities.append(
                    ImpactedEntity(
                        id=rpc_id,
                        entity_type="proto_rpc",
                        name=f"{service}.{rpc_name}",
                        path=rpc_file,
                        confidence=confidence,
                        tier=tier,
                        severity=ImpactSeverity.HIGH.value,
                        reason=f"Defined in {rpc_file}",
                        evidence=f"Proto RPC specification in {rpc_file}",
                        classification="rpc_contract",
                        direct_or_transitive="direct" if file_match else "transitive",
                        hop_distance=1,
                        metadata=rpc_item,
                    )
                )
                edges.append(
                    UnifiedImpactEdge(
                        source=f"file:{rpc_file}",
                        target=rpc_id,
                        relationship="exposes",
                        confidence=confidence,
                        tier=tier,
                        severity=ImpactSeverity.HIGH.value,
                        evidence=f"Proto declaration in {rpc_file}",
                        classification="rpc_exposure",
                        hop_distance=1,
                    )
                )

        # 5. Pub/Sub Broker Topics Mapping
        for topic_item in topo.get("topics", []):
            topic_file = topic_item.get("file", "").replace("\\", "/").strip("./")
            topic_name = topic_item.get("topic", "")
            role = topic_item.get("role", "producer")
            protocol = topic_item.get("protocol", "message_broker")

            file_match = any(_is_file_match(topic_file, tf) for tf in clean_target_files)
            symbol_match = topic_name.lower() in target_symbols_lower

            if file_match or symbol_match:
                topic_id = f"topic:{topic_name}"
                confidence = 1.0 if file_match else 0.50
                tier = ConfidenceTier.CONFIRMED_DIRECT.value if file_match else ConfidenceTier.INFERRED_CONTRACT.value
                rel_type = "publishes_to" if role in ("producer", "publish") else "consumes_from"
                severity = ImpactSeverity.HIGH.value if role in ("producer", "publish") else ImpactSeverity.MEDIUM.value

                entities.append(
                    ImpactedEntity(
                        id=topic_id,
                        entity_type="topic",
                        name=topic_name,
                        path=topic_file,
                        confidence=confidence,
                        tier=tier,
                        severity=severity,
                        reason=f"Message topic {role} in {topic_file}",
                        evidence=f"{protocol} {role} callsite in {topic_file}",
                        classification="broker_topic",
                        direct_or_transitive="direct" if file_match else "transitive",
                        hop_distance=1,
                        metadata=topic_item,
                    )
                )
                edges.append(
                    UnifiedImpactEdge(
                        source=f"file:{topic_file}",
                        target=topic_id,
                        relationship=rel_type,
                        confidence=confidence,
                        tier=tier,
                        severity=severity,
                        evidence=f"{role} registration in {topic_file}",
                        classification="topic_binding",
                        hop_distance=1,
                    )
                )

                # Cross-Service Pub/Sub Propagation
                if role in ("producer", "publish"):
                    # 1. Forward propagation: Find all consumer services and handlers for this topic
                    consumer_items = [
                        t for t in topo.get("topics", [])
                        if t.get("topic") == topic_name and t.get("role") in ("consume", "consumer", "subscribe")
                    ]
                    for c_item in consumer_items:
                        c_file = c_item.get("file", "").replace("\\", "/").strip("./")
                        if c_file == topic_file:
                            continue
                        c_res = resolver.resolve_detailed(root, root / c_file)
                        c_svc = c_res.service
                        if c_svc and c_svc != "root":
                            c_svc_id = f"service:{c_svc}"
                            entities.append(
                                ImpactedEntity(
                                    id=c_svc_id,
                                    entity_type="service",
                                    name=c_svc,
                                    path=c_file,
                                    confidence=0.85,
                                    tier=ConfidenceTier.CONFIRMED_TRANSITIVE.value,
                                    severity=ImpactSeverity.HIGH.value,
                                    reason=f"Asynchronous event consumer of topic '{topic_name}'",
                                    evidence=f"Consumes topic '{topic_name}' via {c_file}",
                                    classification="downstream_consumer_service",
                                    direct_or_transitive="transitive",
                                    hop_distance=2,
                                    metadata={"deployable": c_res.deployable, "role": "consumer"},
                                )
                            )
                            edges.append(
                                UnifiedImpactEdge(
                                    source=c_svc_id,
                                    target=topic_id,
                                    relationship="consumes_from",
                                    confidence=0.85,
                                    tier=ConfidenceTier.CONFIRMED_TRANSITIVE.value,
                                    severity=ImpactSeverity.HIGH.value,
                                    evidence=f"Service '{c_svc}' consumes message topic '{topic_name}'",
                                    classification="service_consumes_topic",
                                    hop_distance=2,
                                )
                            )

                        # Discover consumer handler functions in the consumer file
                        c_abs = root / c_file
                        if c_abs.is_file() and c_abs.suffix == ".py":
                            try:
                                import ast as py_ast
                                tree = py_ast.parse(c_abs.read_text(encoding="utf-8", errors="ignore"))
                                for node in py_ast.walk(tree):
                                    if isinstance(node, (py_ast.FunctionDef, py_ast.AsyncFunctionDef)):
                                        fn_id = f"symbol:{node.name}@{c_file}"
                                        entities.append(
                                            ImpactedEntity(
                                                id=fn_id,
                                                entity_type="symbol",
                                                name=node.name,
                                                path=c_file,
                                                confidence=0.85,
                                                tier=ConfidenceTier.CONFIRMED_TRANSITIVE.value,
                                                severity=ImpactSeverity.HIGH.value,
                                                reason=f"Downstream event consumer function for topic '{topic_name}'",
                                                evidence=f"Function defined in consumer file {c_file}",
                                                classification="downstream_consumer_handler",
                                                direct_or_transitive="transitive",
                                                hop_distance=2,
                                            )
                                        )
                                        edges.append(
                                            UnifiedImpactEdge(
                                                source=fn_id,
                                                target=topic_id,
                                                relationship="consumes_from",
                                                confidence=0.85,
                                                tier=ConfidenceTier.CONFIRMED_TRANSITIVE.value,
                                                severity=ImpactSeverity.HIGH.value,
                                                evidence=f"Function '{node.name}' consumes message topic '{topic_name}'",
                                                classification="function_consumes_topic",
                                                hop_distance=2,
                                            )
                                        )
                            except Exception:
                                pass

                elif role in ("consume", "consumer", "subscribe"):
                    # 2. Reverse propagation: Find all publisher services and handlers for this topic
                    producer_items = [
                        t for t in topo.get("topics", [])
                        if t.get("topic") == topic_name and t.get("role") in ("publish", "producer")
                    ]
                    for p_item in producer_items:
                        p_file = p_item.get("file", "").replace("\\", "/").strip("./")
                        if p_file == topic_file:
                            continue
                        p_res = resolver.resolve_detailed(root, root / p_file)
                        p_svc = p_res.service
                        if p_svc and p_svc != "root":
                            p_svc_id = f"service:{p_svc}"
                            entities.append(
                                ImpactedEntity(
                                    id=p_svc_id,
                                    entity_type="service",
                                    name=p_svc,
                                    path=p_file,
                                    confidence=0.85,
                                    tier=ConfidenceTier.CONFIRMED_TRANSITIVE.value,
                                    severity=ImpactSeverity.HIGH.value,
                                    reason=f"Upstream publisher service for topic '{topic_name}'",
                                    evidence=f"Publishes topic '{topic_name}' via {p_file}",
                                    classification="upstream_publisher_service",
                                    direct_or_transitive="transitive",
                                    hop_distance=2,
                                    metadata={"deployable": p_res.deployable, "role": "publisher"},
                                )
                            )
                            edges.append(
                                UnifiedImpactEdge(
                                    source=p_svc_id,
                                    target=topic_id,
                                    relationship="publishes_to",
                                    confidence=0.85,
                                    tier=ConfidenceTier.CONFIRMED_TRANSITIVE.value,
                                    severity=ImpactSeverity.HIGH.value,
                                    evidence=f"Service '{p_svc}' publishes to topic '{topic_name}'",
                                    classification="topic_publisher_service",
                                    hop_distance=2,
                                )
                            )

        return ProviderResult(
            status=status,
            entities=entities,
            edges=edges,
            warnings=warnings,
            metadata={
                "resolved_services": sorted(list(resolved_services)),
                "http_routes_count": len([e for e in entities if e.entity_type == "http_route"]),
                "topics_count": len([e for e in entities if e.entity_type == "topic"]),
            },
        )
