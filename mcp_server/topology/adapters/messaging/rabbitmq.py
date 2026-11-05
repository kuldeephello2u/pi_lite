"""RabbitMQ Messaging Adapter for AMQP queue and exchange discovery.
"""
from __future__ import annotations

import ast
import re

from ...context import ScanContext
from ...models import MessageTopic, NormalizedEntity, NormalizedRelationship
from ..base import TopologyAdapter, AdapterDescriptor, AdapterScanResult


class RabbitMQMessagingAdapter(TopologyAdapter):
    """Adapter discovering RabbitMQ queues and routing keys."""

    _DESCRIPTOR = AdapterDescriptor(
        adapter_id="messaging.rabbitmq",
        name="RabbitMQ Messaging Adapter",
        version="1.0.0",
        category="messaging",
        target_languages=("python", "javascript", "typescript", "go", "rust"),
        file_extensions=(".py", ".js", ".jsx", ".ts", ".tsx", ".go", ".rs"),
        capabilities=("topics",),
    )

    @property
    def descriptor(self) -> AdapterDescriptor:
        return self._DESCRIPTOR

    def scan(self, ctx: ScanContext) -> AdapterScanResult:
        topics: list[MessageTopic] = []
        entities: list[NormalizedEntity] = []
        relationships: list[NormalizedRelationship] = []

        # 1. Python AST parsing
        if ctx.language == "python":
            tree = ctx.get_ast()
            if tree is not None:
                for node in ast.walk(tree):
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
                        receiver = node.func.value.id.lower()
                        method = node.func.attr.lower()

                        if receiver in {"channel", "ch"} and method == "basic_publish":
                            topic = self._extract_kw_arg(node, "routing_key") or self._extract_first_str_arg(node)
                            if topic:
                                self._add_match(ctx, topic, "publish", "routing_key", node.lineno, topics, entities, relationships)

                        elif receiver in {"channel", "ch"} and method == "basic_consume":
                            topic = self._extract_kw_arg(node, "queue") or self._extract_first_str_arg(node)
                            if topic:
                                self._add_match(ctx, topic, "consume", "queue", node.lineno, topics, entities, relationships)

        # 2. Non-Python regex passes
        else:
            text = ctx.get_text()
            if text:
                patterns = [
                    (r"\bchannel\.basic_publish\([^)]*routing_key\s*=\s*[\"']([A-Za-z0-9_.:/-]+)[\"']", "publish", "routing_key"),
                    (r"\bchannel\.basic_consume\([^)]*queue\s*=\s*[\"']([A-Za-z0-9_.:/-]+)[\"']", "consume", "queue"),
                ]
                for pat, role, dest_type in patterns:
                    for m in re.finditer(pat, text):
                        topic = m.group(1)
                        line_no = text[:m.start()].count("\n") + 1
                        self._add_match(ctx, topic, role, dest_type, line_no, topics, entities, relationships, evidence=m.group(0))

        return AdapterScanResult(
            entities=entities,
            relationships=relationships,
            topics=topics,
            diagnostics=ctx.diagnostics,
        )

    def _add_match(
        self,
        ctx: ScanContext,
        topic: str,
        role: str,
        dest_type: str,
        line: int,
        topics: list[MessageTopic],
        entities: list[NormalizedEntity],
        relationships: list[NormalizedRelationship],
        evidence: str = "",
    ) -> None:
        topics.append(MessageTopic(ctx.rel_path, topic, role, "rabbitmq", destination_type=dest_type))
        entity_id = NormalizedEntity.make_id(ctx.service, "topic", topic, role)
        entities.append(
            NormalizedEntity(
                entity_id=entity_id,
                entity_type="message_topic",
                service=ctx.service,
                identifier=topic,
                file=ctx.rel_path,
                line=line,
                language=ctx.language,
                framework="RabbitMQ",
                source="code_analysis",
                confidence=1.0,
                evidence=evidence or f"rabbitmq.{role}({topic!r})",
                attributes={
                    "topic": topic,
                    "role": role,
                    "protocol": "rabbitmq",
                    "destination_type": dest_type,
                },
            )
        )
        service_id = NormalizedEntity.make_id(ctx.service, "service", ctx.service)
        rel_type = "publishes_to" if role == "publish" else "consumes_from"
        relationships.append(
            NormalizedRelationship(
                source_id=service_id,
                target_id=entity_id,
                rel_type=rel_type,
                evidence=evidence or f"{ctx.service} {rel_type} {topic}",
                confidence=1.0,
                attributes={"protocol": "rabbitmq", "destination_type": dest_type},
            )
        )

    def _extract_first_str_arg(self, call_node: ast.Call) -> str | None:
        if call_node.args and isinstance(call_node.args[0], ast.Constant) and isinstance(call_node.args[0].value, str):
            return call_node.args[0].value
        return None

    def _extract_kw_arg(self, call_node: ast.Call, kw_name: str) -> str | None:
        for kw in call_node.keywords:
            if kw.arg == kw_name and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                return kw.value.value
        return None

