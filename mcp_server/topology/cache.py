"""Incremental caching layer for Pi Lite Universal Topology Engine.

Supports sub-millisecond cached topology queries and fast incremental scans
by caching per-file extraction results indexed by modification time, file size,
and cryptographic content fingerprints.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
from pathlib import Path
import threading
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


def compute_content_fingerprint(content: str | bytes | Path) -> str:
    """Computes a full 64-character SHA-256 cryptographic digest of file content."""
    if isinstance(content, Path):
        try:
            return hashlib.sha256(content.read_bytes()).hexdigest()
        except OSError:
            return ""
    if isinstance(content, str):
        return hashlib.sha256(content.encode("utf-8", errors="ignore")).hexdigest()
    return hashlib.sha256(content).hexdigest()


@dataclass
class FileCacheEntry:
    """Cached extraction state for a single source file."""
    rel_path: str
    mtime: float
    size: int
    language: str
    service: str
    content_hash: str = ""
    entities: list[NormalizedEntity] = field(default_factory=list)
    relationships: list[NormalizedRelationship] = field(default_factory=list)
    diagnostics: list[ScanDiagnostic] = field(default_factory=list)
    http_routes: list[HttpRoute] = field(default_factory=list)
    proto_rpcs: list[ProtoRpc] = field(default_factory=list)
    topics: list[MessageTopic] = field(default_factory=list)
    deployments: list[DeploymentUnit] = field(default_factory=list)


class IncrementalTopologyCache:
    """Maintains thread-safe file-level extraction state and immutable published topology snapshots."""

    def __init__(self, root: str):
        self.root = root
        self._entries: dict[str, FileCacheEntry] = {}
        self._cached_topology: ServiceTopology | None = None
        self._lock = threading.RLock()
        self._current_scan_generation: int = 0
        self._published_generation: int = 0

    def allocate_scan_generation(self) -> int:
        """Allocates a monotonically increasing generation counter for an active scan."""
        with self._lock:
            self._current_scan_generation += 1
            return self._current_scan_generation

    @property
    def published_generation(self) -> int:
        """Returns the generation sequence number of the currently published topology."""
        with self._lock:
            return self._published_generation

    def is_file_current(
        self,
        rel_path: str,
        mtime: float,
        size: int,
        content_hash: str | None = None,
    ) -> bool:
        """Checks if the cached entry matches current filesystem state.

        If a content_hash is supplied, verifies cryptographic content fingerprint
        to guarantee detection of same-size content modifications.
        """
        with self._lock:
            entry = self._entries.get(rel_path)
            if entry is None:
                return False
            if entry.size != size or entry.mtime != mtime:
                return False
            if content_hash is not None and entry.content_hash:
                return entry.content_hash == content_hash
            return True

    def get_file_entry(self, rel_path: str) -> FileCacheEntry | None:
        """Retrieves cached results for a single file."""
        with self._lock:
            return self._entries.get(rel_path)

    def store_file_entry(self, rel_path: str, entry: FileCacheEntry) -> None:
        """Stores or updates cached extraction results for a file."""
        with self._lock:
            self._entries[rel_path] = entry
            self._cached_topology = None  # Invalidate aggregated snapshot

    def invalidate_file(self, rel_path: str) -> None:
        """Explicitly invalidates cache for a specific file."""
        with self._lock:
            self._entries.pop(rel_path, None)
            self._cached_topology = None

    def prune_missing(self, current_rel_paths: set[str]) -> bool:
        """Removes entries for deleted files. Returns True if any entries were removed."""
        with self._lock:
            cached_paths = set(self._entries.keys())
            deleted = cached_paths - current_rel_paths
            if not deleted:
                return False
            for path in deleted:
                self._entries.pop(path, None)
            self._cached_topology = None
            return True

    def get_cached_topology(self) -> ServiceTopology | None:
        """Returns the published immutable aggregated topology snapshot if valid."""
        with self._lock:
            return self._cached_topology

    def set_cached_topology(self, topology: ServiceTopology) -> None:
        """Stores the aggregated topology snapshot."""
        with self._lock:
            self._cached_topology = topology

    def publish_snapshot(
        self,
        entries: dict[str, FileCacheEntry],
        current_candidate_paths: set[str],
        topology: ServiceTopology,
        generation: int = 0,
    ) -> bool:
        """Atomically publishes new/updated entries, prunes missing files, and updates snapshot.

        Enforces generation ordering: an older scan finishing after a newer scan has published
        will not overwrite the published topology snapshot.
        """
        with self._lock:
            # Monotonic publication guard
            if generation > 0 and generation < self._published_generation:
                # Still integrate parsed file entries to avoid wasted parse work
                self._entries.update(entries)
                return False

            if generation > 0:
                self._published_generation = generation

            self._entries.update(entries)
            cached_paths = set(self._entries.keys())
            for deleted in cached_paths - current_candidate_paths:
                self._entries.pop(deleted, None)
            self._cached_topology = topology
            return True

    def all_entries(self) -> list[FileCacheEntry]:
        """Returns all cached file entries."""
        with self._lock:
            return list(self._entries.values())

    def clear(self) -> None:
        """Clears all cached state."""
        with self._lock:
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
