"""Incremental caching layer for Pi Lite Universal Topology Engine.

Supports sub-millisecond cached topology queries and fast incremental scans
by caching per-file extraction results indexed by modification time and file size.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .models import (
    NormalizedEntity,
    NormalizedRelationship,
    ScanDiagnostic,
    HttpRoute,
    ProtoRpc,
    MessageTopic,
    DeploymentUnit,
    ServiceTopology,
)


@dataclass
class FileCacheEntry:
    """Cached extraction state for a single source file."""
    rel_path: str
    mtime: float
    size: int
    language: str
    service: str
    entities: list[NormalizedEntity] = field(default_factory=list)
    relationships: list[NormalizedRelationship] = field(default_factory=list)
    diagnostics: list[ScanDiagnostic] = field(default_factory=list)
    http_routes: list[HttpRoute] = field(default_factory=list)
    proto_rpcs: list[ProtoRpc] = field(default_factory=list)
    topics: list[MessageTopic] = field(default_factory=list)
    deployments: list[DeploymentUnit] = field(default_factory=list)


class IncrementalTopologyCache:
    """Maintains file-level extraction state and aggregated topology snapshots."""

    def __init__(self, root: str):
        self.root = root
        self._entries: dict[str, FileCacheEntry] = {}
        self._cached_topology: ServiceTopology | None = None

    def is_file_current(self, rel_path: str, mtime: float, size: int) -> bool:
        """Checks if the cached entry matches current filesystem mtime and size."""
        entry = self._entries.get(rel_path)
        if entry is None:
            return False
        return entry.mtime == mtime and entry.size == size

    def get_file_entry(self, rel_path: str) -> FileCacheEntry | None:
        """Retrieves cached results for a single file."""
        return self._entries.get(rel_path)

    def store_file_entry(self, rel_path: str, entry: FileCacheEntry) -> None:
        """Stores or updates cached extraction results for a file."""
        self._entries[rel_path] = entry
        self._cached_topology = None  # Invalidate aggregated snapshot

    def prune_missing(self, current_rel_paths: set[str]) -> bool:
        """Removes entries for deleted files. Returns True if any entries were removed."""
        cached_paths = set(self._entries.keys())
        deleted = cached_paths - current_rel_paths
        if not deleted:
            return False
        for path in deleted:
            self._entries.pop(path, None)
        self._cached_topology = None
        return True

    def get_cached_topology(self) -> ServiceTopology | None:
        """Returns the in-memory aggregated topology snapshot if valid."""
        return self._cached_topology

    def set_cached_topology(self, topology: ServiceTopology) -> None:
        """Stores the aggregated topology snapshot."""
        self._cached_topology = topology

    def all_entries(self) -> list[FileCacheEntry]:
        """Returns all cached file entries."""
        return list(self._entries.values())

    def clear(self) -> None:
        """Clears all cached state."""
        self._entries.clear()
        self._cached_topology = None


# Global registry of per-root caches
_CACHES: dict[str, IncrementalTopologyCache] = {}


def get_cache_for_root(root: str) -> IncrementalTopologyCache:
    """Returns or creates the cache instance for a given workspace root."""
    canon = str(Path(root).resolve())
    if canon not in _CACHES:
        _CACHES[canon] = IncrementalTopologyCache(canon)
    return _CACHES[canon]

