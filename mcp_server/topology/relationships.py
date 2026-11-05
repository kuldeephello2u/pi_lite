"""Relationship synthesis and inference across discovered topology entities.
"""
from __future__ import annotations

from typing import Iterable
from .models import NormalizedEntity, NormalizedRelationship


def synthesize_relationships(
    entities: list[NormalizedEntity],
    explicit_relationships: list[NormalizedRelationship],
) -> list[NormalizedRelationship]:
    """Synthesizes high-level architectural relationships from discovered entities and direct relationships.

    Infers:
    1. Service -> exposes -> HTTP Route / Proto RPC
    2. Event-driven calls: Service A (publisher) -> calls -> Service B (consumer) via shared topic
    """
    rels: list[NormalizedRelationship] = list(explicit_relationships)
    rel_signatures = {(r.source_id, r.target_id, r.rel_type) for r in rels}

    # 1. Synthesize 'exposes' relationships: Service -> Route/RPC
    for ent in entities:
        if ent.entity_type in {"http_route", "proto_rpc"}:
            svc_id = NormalizedEntity.make_id(ent.service, "service", ent.service)
            sig = (svc_id, ent.entity_id, "exposes")
            if sig not in rel_signatures:
                rel_signatures.add(sig)
                rels.append(
                    NormalizedRelationship(
                        source_id=svc_id,
                        target_id=ent.entity_id,
                        rel_type="exposes",
                        evidence=f"Service '{ent.service}' exposes {ent.entity_type} '{ent.identifier}'",
                        confidence=1.0,
                        attributes={"framework": ent.framework or "unknown"},
                    )
                )

    # 2. Synthesize event-driven service-to-service communication:
    # Match publishers and consumers of the same topic
    publishers: dict[str, set[str]] = {}  # topic_name -> set(service_ids)
    consumers: dict[str, set[str]] = {}   # topic_name -> set(service_ids)

    for ent in entities:
        if ent.entity_type == "message_topic":
            topic_name = ent.attributes.get("topic") or ent.identifier
            role = ent.attributes.get("role", "")
            svc_id = NormalizedEntity.make_id(ent.service, "service", ent.service)
            if role == "publish":
                publishers.setdefault(topic_name, set()).add(svc_id)
            elif role == "consume":
                consumers.setdefault(topic_name, set()).add(svc_id)

    for topic_name, pub_services in publishers.items():
        if topic_name in consumers:
            for pub_svc in pub_services:
                for con_svc in consumers[topic_name]:
                    if pub_svc != con_svc:
                        sig = (pub_svc, con_svc, "calls")
                        if sig not in rel_signatures:
                            rel_signatures.add(sig)
                            rels.append(
                                NormalizedRelationship(
                                    source_id=pub_svc,
                                    target_id=con_svc,
                                    rel_type="calls",
                                    evidence=f"Asynchronous event flow via topic '{topic_name}'",
                                    confidence=0.85,
                                    attributes={"mechanism": "pubsub", "topic": topic_name},
                                )
                            )

    return rels

