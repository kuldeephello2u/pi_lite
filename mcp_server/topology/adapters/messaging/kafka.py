"""Kafka Messaging Adapter for pub/sub event stream discovery.
"""
from __future__ import annotations

import ast
import re

from ...context import ScanContext
from ...models import MessageTopic, NormalizedEntity, NormalizedRelationship
from ..base import TopologyAdapter, AdapterDescriptor, AdapterScanResult


class KafkaMessagingAdapter(TopologyAdapter):
    """Adapter discovering Kafka topics from producer and consumer declarations."""

    _DESCRIPTOR = AdapterDescriptor(
        adapter_id="messaging.kafka",
        name="Kafka Messaging Adapter",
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

                        # Producer: send/produce
                        if receiver in {"producer", "kafka_producer", "kafka"} and method in {"send", "produce"}:
                            topic = self._extract_first_str_arg(node)
                            if topic:
                                self._add_match(ctx, topic, "publish", "topic", node.lineno, topics, entities, relationships)

                        # Consumer: subscribe
                        elif receiver in {"consumer", "kafka_consumer"} and method == "subscribe":
                            topic = self._extract_str_or_list_first(node)
                            if topic:
                                self._add_match(ctx, topic, "consume", "topic", node.lineno, topics, entities, relationships)

                    # Consumer constructor: KafkaConsumer("topic", ...)
                    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {"KafkaConsumer", "AIOKafkaConsumer"}:
                        topic = self._extract_first_str_arg(node)
                        if not topic:
                            for kw in node.keywords:
                                if kw.arg in {"topic", "topics"}:
                                    topic = self._extract_node_str(kw.value)
                                    if topic:
                                        break
                        if topic:
                            group_id = None
                            for kw in node.keywords:
                                if kw.arg == "group_id" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                                    group_id = kw.value.value
                            extra = {"group_id": group_id} if group_id else None
                            self._add_match(ctx, topic, "consume", "topic", node.lineno, topics, entities, relationships, extra_attrs=extra)

        # 2. Non-Python regex passes with polyglot client support (kafkajs, kafka-go, confluent-kafka)
        else:
            text = ctx.get_text()
            if text:
                # Extract any group ID in file context
                gid_m = re.search(r'\b(?:groupId|group_id|GroupID)\s*:\s*["\']([^"\']+)["\']', text)
                file_group_id = gid_m.group(1) if gid_m else None

                patterns = [
                    # Producer: publish topic
                    (r'\b(?:kafka_producer|producer)\.(?:send|produce)\(\s*(?:\{\s*topic\s*:\s*|)["\']([A-Za-z0-9_.:/-]+)["\']', "publish", "topic"),
                    # Go Writer: publish topic
                    (r'\bkafka\.NewWriter\s*\(\s*kafka\.WriterConfig\s*\{.*?Topic\s*:\s*["\']([A-Za-z0-9_.:/-]+)["\']', "publish", "topic"),
                    # Consumer: subscribe (standard array or kafkajs { topic: "..." } or { topics: ["..."] })
                    (r'\b(?:kafka_consumer|consumer)\.subscribe\(\s*(?:\{\s*topics?\s*:\s*\[?\s*|\[?\s*)["\']([A-Za-z0-9_.:/-]+)["\']', "consume", "topic"),
                    # Go Reader: consume topic
                    (r'\bkafka\.NewReader\s*\(\s*kafka\.ReaderConfig\s*\{.*?Topic\s*:\s*["\']([A-Za-z0-9_.:/-]+)["\']', "consume", "topic"),
                ]
                for pat, role, dest_type in patterns:
                    flags = re.DOTALL if "{" in pat else 0
                    for m in re.finditer(pat, text, flags):
                        topic = m.group(1)
                        line_no = text[:m.start()].count("\n") + 1
                        extra = None
                        if role == "consume" and file_group_id:
                            extra = {"group_id": file_group_id}
                        self._add_match(ctx, topic, role, dest_type, line_no, topics, entities, relationships, evidence=m.group(0), extra_attrs=extra)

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
        extra_attrs: dict[str, Any] | None = None,
    ) -> None:
        topics.append(MessageTopic(ctx.rel_path, topic, role, "kafka", destination_type=dest_type))
        entity_id = NormalizedEntity.make_id(ctx.service, "topic", topic, role)
        attrs = {
            "topic": topic,
            "role": role,
            "protocol": "kafka",
            "destination_type": dest_type,
        }
        if extra_attrs:
            attrs.update(extra_attrs)
        entities.append(
            NormalizedEntity(
                entity_id=entity_id,
                entity_type="message_topic",
                service=ctx.service,
                identifier=topic,
                file=ctx.rel_path,
                line=line,
                language=ctx.language,
                framework="Kafka",
                source="code_analysis",
                confidence=1.0,
                evidence=evidence or f"kafka.{role}({topic!r})",
                attributes=attrs,
            )
        )
        service_id = NormalizedEntity.make_id(ctx.service, "service", ctx.service)
        rel_type = "publishes_to" if role == "publish" else "consumes_from"
        rel_attrs = {"protocol": "kafka", "destination_type": dest_type}
        if extra_attrs:
            rel_attrs.update(extra_attrs)
        relationships.append(
            NormalizedRelationship(
                source_id=service_id,
                target_id=entity_id,
                rel_type=rel_type,
                evidence=evidence or f"{ctx.service} {rel_type} {topic}",
                confidence=1.0,
                attributes=rel_attrs,
            )
        )

    def _extract_node_str(self, val: ast.AST) -> str | None:
        if isinstance(val, ast.Constant) and isinstance(val.value, str):
            return val.value
        elif isinstance(val, (ast.List, ast.Tuple)) and val.elts:
            first = val.elts[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                return first.value
        return None

    def _extract_first_str_arg(self, call_node: ast.Call) -> str | None:
        if call_node.args and isinstance(call_node.args[0], ast.Constant) and isinstance(call_node.args[0].value, str):
            return call_node.args[0].value
        return None

    def _extract_str_or_list_first(self, call_node: ast.Call) -> str | None:
        if not call_node.args:
            return None
        arg = call_node.args[0]
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            return arg.value
        if isinstance(arg, (ast.List, ast.Tuple)) and arg.elts:
            first = arg.elts[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                return first.value
        return None

