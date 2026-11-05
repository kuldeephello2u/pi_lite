"""Universal Topology Engine package for Pi Lite.

Provides modular, adapter-based, multi-language architecture discovery.
"""
from __future__ import annotations

from .models import (
    HttpRoute,
    ProtoRpc,
    MessageTopic,
    DeploymentUnit,
    NormalizedEntity,
    NormalizedRelationship,
    ScanDiagnostic,
    ScanMetrics,
    ServiceTopology,
)
from .context import ScanContext
from .registry import TopologyAdapterRegistry, get_default_registry
from .adapters.base import TopologyAdapter, AdapterDescriptor, AdapterScanResult
from .language_detection import detect_language, is_candidate_topology_file
from .service_identity import ServiceIdentityResolver
from .cache import IncrementalTopologyCache, get_cache_for_root
from .engine import UniversalTopologyEngine
from .adapters.data.sql_schema import SqlSchemaAdapter
from .adapters.data.python_orm import PythonOrmAdapter
from .adapters.data.database_config import DatabaseConfigAdapter

__all__ = [
    "HttpRoute",
    "ProtoRpc",
    "MessageTopic",
    "DeploymentUnit",
    "NormalizedEntity",
    "NormalizedRelationship",
    "ScanDiagnostic",
    "ScanMetrics",
    "ServiceTopology",
    "ScanContext",
    "TopologyAdapterRegistry",
    "get_default_registry",
    "TopologyAdapter",
    "AdapterDescriptor",
    "AdapterScanResult",
    "detect_language",
    "is_candidate_topology_file",
    "ServiceIdentityResolver",
    "IncrementalTopologyCache",
    "get_cache_for_root",
    "UniversalTopologyEngine",
    "SqlSchemaAdapter",
    "PythonOrmAdapter",
    "DatabaseConfigAdapter",
]
