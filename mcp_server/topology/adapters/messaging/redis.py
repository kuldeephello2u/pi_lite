"""Redis Messaging Adapter for pub/sub channel discovery.
"""
from __future__ import annotations

import ast
import re

from ...context import ScanContext
from ...models import MessageTopic, NormalizedEntity, NormalizedRelationship
from ..base import TopologyAdapter, AdapterDescriptor, AdapterScanResult


class RedisMessagingAdapter(TopologyAdapter):
    """Adapter discovering Redis pub/sub channels."""

    _DESCRIPTOR = AdapterDescriptor(
        adapter_id="messaging.redis",
        name="Redis Messaging Adapter",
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

                        if receiver in {"redis", "redis_client", "r", "client"} and method == "publish":
                            topic = self._extract_first_str_arg(node)
                            if topic:
                                self._add_match(ctx, topic, "publish", "channel", node.lineno, topics, entities, relationships)

                        elif receiver in {"pubsub", "p"} and method == "subscribe":
                            topic = self._extract_first_str_arg(node)
                            if topic:
                                self._add_match(ctx, topic, "consume", "channel", node.lineno, topics, entities, relationships)

        # 2. Non-Python regex passes
        else:
            text = ctx.get_text()
            if text:
                patterns = [
                    (r"\b(?:redis|redis_client|r|client)\.publish\(\s*[\"']([A-Za-z0-9_.:/-]+)[\"']", "publish", "channel"),
                    (r"\b(?:pubsub|p)\.subscribe\(\s*[\"']([A-Za-z0-9_.:/-]+)[\"']", "consume", "channel"),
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
        topics.append(MessageTopic(ctx.rel_path, topic, role, "redis", destination_type=dest_type))
        entity_id = NormalizedEntity.make_id(ctx.service, "channel", topic, role)
        entities.append(
            NormalizedEntity(
                entity_id=entity_id,
                entity_type="message_topic",
                service=ctx.service,
                identifier=topic,
                file=ctx.rel_path,
                line=line,
                language=ctx.language,
                framework="Redis",
                source="code_analysis",
                confidence=1.0,
                evidence=evidence or f"redis.{role}({topic!r})",
                attributes={
                    "topic": topic,
                    "role": role,
                    "protocol": "redis",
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
                attributes={"protocol": "redis", "destination_type": dest_type},
            )
        )

    def _extract_first_str_arg(self, call_node: ast.Call) -> str | None:
        if call_node.args and isinstance(call_node.args[0], ast.Constant) and isinstance(call_node.args[0].value, str):
            return call_node.args[0].value
        return None

