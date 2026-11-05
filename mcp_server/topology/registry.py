"""Registry for topology discovery adapters with multi-adapter resolution per file.
"""
from __future__ import annotations

from typing import Iterable
from .adapters.base import TopologyAdapter, AdapterDescriptor
from .context import ScanContext


class TopologyAdapterRegistry:
    """Registry maintaining active topology discovery adapters.

    Supports multi-adapter resolution, fast language/extension pre-filtering,
    and runtime extensibility for new frameworks and protocols.
    """

    def __init__(self):
        self._adapters: dict[str, TopologyAdapter] = {}
        self._execution_order: list[str] = []

    def register(self, adapter: TopologyAdapter) -> None:
        """Registers a topology adapter."""
        aid = adapter.descriptor.adapter_id
        if aid in self._adapters:
            # Update existing
            self._adapters[aid] = adapter
            return
        self._adapters[aid] = adapter
        self._execution_order.append(aid)

    def unregister(self, adapter_id: str) -> None:
        """Removes an adapter by ID."""
        if adapter_id in self._adapters:
            del self._adapters[adapter_id]
        if adapter_id in self._execution_order:
            self._execution_order.remove(adapter_id)

    def get_adapter(self, adapter_id: str) -> TopologyAdapter | None:
        """Retrieves a single registered adapter by ID."""
        return self._adapters.get(adapter_id)

    def all_descriptors(self) -> list[AdapterDescriptor]:
        """Returns descriptors for all registered adapters."""
        return [self._adapters[aid].descriptor for aid in self._execution_order if aid in self._adapters]

    def get_adapters_for_context(self, ctx: ScanContext) -> list[TopologyAdapter]:
        """Returns all matching adapters capable of analyzing the given scan context.

        Executes fast language and extension pre-filtering before invoking can_handle().
        Enables multiple adapters (e.g. HTTP route extractor + Kafka topic extractor)
        to process the same file.
        """
        matching: list[TopologyAdapter] = []
        for aid in self._execution_order:
            adapter = self._adapters.get(aid)
            if adapter is None:
                continue

            desc = adapter.descriptor
            # Fast-path language filter
            if desc.target_languages and ctx.language not in desc.target_languages:
                continue

            # Fast-path extension filter
            suffix = ctx.file_path.suffix.lower()
            if desc.file_extensions and suffix not in desc.file_extensions:
                # Dockerfiles without extension check
                if not (desc.target_languages and "dockerfile" in desc.target_languages and ctx.language == "dockerfile"):
                    continue

            # Deep check
            if adapter.can_handle(ctx):
                matching.append(adapter)

        return matching


_DEFAULT_REGISTRY: TopologyAdapterRegistry | None = None


def get_default_registry() -> TopologyAdapterRegistry:
    """Returns the globally configured adapter registry with all standard adapters registered."""
    global _DEFAULT_REGISTRY
    if _DEFAULT_REGISTRY is None:
        _DEFAULT_REGISTRY = TopologyAdapterRegistry()
        _register_builtin_adapters(_DEFAULT_REGISTRY)
    return _DEFAULT_REGISTRY


def _register_builtin_adapters(registry: TopologyAdapterRegistry) -> None:
    """Registers standard built-in adapters."""
    from .adapters.api.python_ast import PythonAstRouteAdapter
    from .adapters.api.express import ExpressRouteAdapter
    from .adapters.api.go_gin import GoGinRouteAdapter
    from .adapters.api.rust_actix_axum import RustActixAxumRouteAdapter
    from .adapters.api.proto_grpc import ProtoGrpcAdapter
    from .adapters.messaging.kafka import KafkaMessagingAdapter
    from .adapters.messaging.rabbitmq import RabbitMQMessagingAdapter
    from .adapters.messaging.redis import RedisMessagingAdapter
    from .adapters.infrastructure.compose import DockerComposeAdapter
    from .adapters.infrastructure.kubernetes import KubernetesDeploymentAdapter
    from .adapters.data.sql_schema import SqlSchemaAdapter
    from .adapters.data.python_orm import PythonOrmAdapter
    from .adapters.data.database_config import DatabaseConfigAdapter

    # API Adapters
    registry.register(PythonAstRouteAdapter())
    registry.register(ExpressRouteAdapter())
    registry.register(GoGinRouteAdapter())
    registry.register(RustActixAxumRouteAdapter())
    registry.register(ProtoGrpcAdapter())

    # Messaging Adapters
    registry.register(KafkaMessagingAdapter())
    registry.register(RabbitMQMessagingAdapter())
    registry.register(RedisMessagingAdapter())

    # Infrastructure Adapters
    registry.register(DockerComposeAdapter())
    registry.register(KubernetesDeploymentAdapter())

    # Data & Database Adapters
    registry.register(SqlSchemaAdapter())
    registry.register(PythonOrmAdapter())
    registry.register(DatabaseConfigAdapter())
