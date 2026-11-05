"""Universal Topology Engine orchestrating traversal, adapter dispatch, and relationship synthesis.
"""
from __future__ import annotations

import os
from pathlib import Path
import time
from typing import Any, Iterable

from .context import ScanContext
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
from .registry import TopologyAdapterRegistry, get_default_registry
from .language_detection import detect_language, is_candidate_topology_file
from .service_identity import ServiceIdentityResolver, SUPPORT_DIRS
from .relationships import synthesize_relationships
from .cache import (
    IncrementalTopologyCache,
    FileCacheEntry,
    get_cache_for_root,
    compute_content_fingerprint,
)

IGNORE_DIRS = {
    ".git", "target", "node_modules", ".pi_lite", "venv", ".venv",
    "__pycache__", "dist", "build", ".pytest_cache", "coverage", "tmp", "logs",
    ".worktrees",
}

DEFAULT_MAX_FILE_BYTES = 1_000_000      # 1 MB
DEFAULT_MAX_FILES = 10_000              # 10,000 files
DEFAULT_MAX_TOTAL_BYTES = 50_000_000    # 50 MB global byte budget


def is_ignored(root: Path, path: Path) -> bool:
    """Evaluates whether a path is excluded relative to the workspace root."""
    try:
        rel = path.relative_to(root)
    except ValueError:
        rel = path
    return any(part in IGNORE_DIRS for part in rel.parts)


class UniversalTopologyEngine:
    """Core engine executing deterministic repository topology analysis."""

    def __init__(
        self,
        registry: TopologyAdapterRegistry | None = None,
        identity_resolver: ServiceIdentityResolver | None = None,
        max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
        max_files: int = DEFAULT_MAX_FILES,
        max_total_bytes: int = DEFAULT_MAX_TOTAL_BYTES,
    ):
        self.registry = registry or get_default_registry()
        self.identity_resolver = identity_resolver or ServiceIdentityResolver()
        self.max_file_bytes = max_file_bytes
        self.max_files = max_files
        self.max_total_bytes = max_total_bytes

    def scan(
        self,
        root_path: str = ".",
        mode: str = "full",  # "full" | "incremental" | "cached"
        max_files: int | None = None,
        max_file_bytes: int | None = None,
        max_total_bytes: int | None = None,
    ) -> ServiceTopology:
        """Executes repository scan according to chosen mode and resource limits."""
        start_time = time.perf_counter()
        root = Path(root_path).resolve()
        canon_root = str(root)

        limit_files = max_files if max_files is not None else self.max_files
        limit_file_bytes = max_file_bytes if max_file_bytes is not None else self.max_file_bytes
        limit_total_bytes = max_total_bytes if max_total_bytes is not None else self.max_total_bytes

        cache = get_cache_for_root(canon_root)
        scan_generation = cache.allocate_scan_generation()

        # 1. Cached Query Mode (instant return if snapshot exists)
        if mode == "cached":
            cached_topo = cache.get_cached_topology()
            if cached_topo is not None:
                return cached_topo

        metrics = ScanMetrics()
        diagnostics: list[ScanDiagnostic] = []
        services: set[str] = set()

        all_candidate_paths: set[str] = set()
        file_entries: list[FileCacheEntry] = []
        working_entries: dict[str, FileCacheEntry] = {}
        service_resolutions: dict[str, Any] = {}
        truncated = False
        files_scanned = 0
        total_bytes_read = 0

        # Traversal using os.walk(followlinks=False)
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dp = Path(dirpath)
            # In-place directory pruning
            filtered_dirs = []
            for d in dirnames:
                sub = dp / d
                if sub.is_symlink():
                    continue
                if not is_ignored(root, sub):
                    filtered_dirs.append(d)
            dirnames[:] = filtered_dirs

            for fname in sorted(filenames):
                if files_scanned >= limit_files:
                    truncated = True
                    break

                file_path = dp / fname

                # Enforce symlink safety policy
                if file_path.is_symlink():
                    try:
                        resolved = file_path.resolve(strict=True)
                    except (OSError, RuntimeError):
                        metrics.skipped_files += 1
                        continue
                    try:
                        resolved.relative_to(root)
                    except ValueError:
                        # Target outside workspace boundary
                        metrics.skipped_files += 1
                        continue
                    if not resolved.is_file():
                        metrics.skipped_files += 1
                        continue
                elif not file_path.is_file():
                    metrics.skipped_files += 1
                    continue

                if is_ignored(root, file_path):
                    metrics.skipped_files += 1
                    continue

                if not is_candidate_topology_file(file_path):
                    continue

                try:
                    rel_path = file_path.relative_to(root).as_posix()
                except ValueError:
                    rel_path = file_path.as_posix()

                all_candidate_paths.add(rel_path)
                metrics.discovered_files += 1

                try:
                    stat_res = file_path.stat()
                    file_size = stat_res.st_size
                    mtime = stat_res.st_mtime
                except OSError as exc:
                    metrics.failed_files += 1
                    diagnostics.append(
                        ScanDiagnostic(
                            file=rel_path,
                            severity="error",
                            code="STAT_FAILED",
                            message=f"Failed to stat file: {exc}",
                        )
                    )
                    continue

                # Global byte budget check
                if total_bytes_read + file_size > limit_total_bytes:
                    truncated = True
                    diagnostics.append(
                        ScanDiagnostic(
                            file=rel_path,
                            severity="warning",
                            code="RESOURCE_LIMIT",
                            message=f"Global byte budget exceeded ({total_bytes_read + file_size} > {limit_total_bytes} bytes); stopping scan.",
                        )
                    )
                    break

                files_scanned += 1
                svc_res = self.identity_resolver.resolve_detailed(root, file_path)
                svc_name = svc_res.service
                services.add(svc_name)
                if svc_name not in service_resolutions or svc_res.confidence > service_resolutions[svc_name].confidence:
                    service_resolutions[svc_name] = svc_res

                language = detect_language(file_path)

                # Incremental mode: check cache with cryptographic content fingerprint
                if mode == "incremental":
                    cached_entry = cache.get_file_entry(rel_path)
                    if cached_entry is not None and cached_entry.size == file_size:
                        curr_hash = compute_content_fingerprint(file_path)
                        if cached_entry.content_hash and cached_entry.content_hash == curr_hash:
                            cached_entry.mtime = mtime
                            file_entries.append(cached_entry)
                            metrics.analyzed_files += 1
                            continue

                # Execute File Analysis
                entry = self._analyze_file(
                    root=root,
                    file_path=file_path,
                    rel_path=rel_path,
                    file_size=file_size,
                    mtime=mtime,
                    svc_name=svc_name,
                    language=language,
                    limit_file_bytes=limit_file_bytes,
                    metrics=metrics,
                )
                file_entries.append(entry)
                working_entries[rel_path] = entry
                total_bytes_read += file_size

            if truncated:
                break

        # Aggregate across all entries
        all_http_routes: list[HttpRoute] = []
        all_proto_rpcs: list[ProtoRpc] = []
        all_topics: list[MessageTopic] = []
        all_deployments: list[DeploymentUnit] = []
        all_entities: list[NormalizedEntity] = []
        all_relationships: list[NormalizedRelationship] = []

        # Register Service Entities with Confidence and Tiering
        for svc in sorted(services):
            res = service_resolutions.get(svc)
            tier = res.tier if res else "unresolved"
            conf = res.confidence if res else 0.5
            src = res.source if res else "heuristic"
            ev = res.evidence if res else f"Service boundary: {svc}"
            dep = res.deployable if res else False

            all_entities.append(
                NormalizedEntity(
                    entity_id=NormalizedEntity.make_id(svc, "service", svc),
                    entity_type="service",
                    service=svc,
                    identifier=svc,
                    file=".",
                    language="multi",
                    source=src,
                    confidence=conf,
                    evidence=ev,
                    attributes={
                        "service": svc,
                        "service_tier": tier,
                        "deployable": dep,
                    },
                )
            )

        for entry in file_entries:
            all_http_routes.extend(entry.http_routes)
            all_proto_rpcs.extend(entry.proto_rpcs)
            all_topics.extend(entry.topics)
            all_deployments.extend(entry.deployments)
            all_entities.extend(entry.entities)
            all_relationships.extend(entry.relationships)
            diagnostics.extend(entry.diagnostics)

        # High-level relationship synthesis (exposes, pub/sub calls)
        synthesized_rels = synthesize_relationships(all_entities, all_relationships)

        metrics.total_bytes_read = total_bytes_read
        metrics.duration_ms = round((time.perf_counter() - start_time) * 1000, 2)

        # Filter deployable and confirmed services for the public service inventory
        confirmed_services = {
            svc for svc, res in service_resolutions.items()
            if (res.deployable or res.tier in ("confirmed_service", "probable_service"))
            and res.tier != "repository_package" and svc != "root"
        }
        if not confirmed_services:
            confirmed_services = {
                svc for svc, res in service_resolutions.items()
                if res.tier != "repository_package" and svc != "root"
            }
        if not confirmed_services and services:
            confirmed_services = {s for s in services if s not in SUPPORT_DIRS} or {"root"}

        topology = ServiceTopology(
            root=str(root),
            services=sorted(confirmed_services),
            http_routes=sorted(all_http_routes, key=lambda x: (x.file, x.method, x.path)),
            proto_rpcs=sorted(all_proto_rpcs, key=lambda x: (x.file, x.service, x.rpc)),
            topics=sorted(all_topics, key=lambda x: (x.file, x.topic, x.role)),
            deployments=sorted(all_deployments, key=lambda x: (x.file, x.kind, x.name)),
            entities=sorted(all_entities, key=lambda x: (x.entity_id, x.file)),
            relationships=sorted(synthesized_rels, key=lambda x: (x.source_id, x.rel_type, x.target_id)),
            diagnostics=diagnostics,
            metrics=metrics,
            files_scanned=files_scanned,
            truncated=truncated,
        )

        # Atomically publish snapshot and prune deleted files inside lock with generation guard
        cache.publish_snapshot(working_entries, all_candidate_paths, topology, generation=scan_generation)
        return topology

    def _analyze_file(
        self,
        root: Path,
        file_path: Path,
        rel_path: str,
        file_size: int,
        mtime: float,
        svc_name: str,
        language: str,
        limit_file_bytes: int,
        metrics: ScanMetrics,
    ) -> FileCacheEntry:
        """Analyzes a single file by passing shared ScanContext to all applicable adapters."""
        ctx = ScanContext(
            file_path=file_path,
            rel_path=rel_path,
            root=root,
            language=language,
            stat_size=file_size,
            service=svc_name,
            max_file_bytes=limit_file_bytes,
        )

        # Look up applicable adapters
        adapters = self.registry.get_adapters_for_context(ctx)

        if not adapters:
            # Language recognized but no active adapter installed
            metrics.unsupported_files += 1
            if language not in metrics.unsupported_languages_detected and language != "unknown":
                metrics.unsupported_languages_detected.append(language)

            diag = ScanDiagnostic(
                file=rel_path,
                severity="info",
                code="UNSUPPORTED_LANGUAGE",
                message=f"Language '{language}' detected without active topology adapter.",
            )
            return FileCacheEntry(
                rel_path=rel_path,
                mtime=mtime,
                size=file_size,
                language=language,
                service=svc_name,
                diagnostics=[diag],
            )

        metrics.analyzed_files += 1

        entry = FileCacheEntry(
            rel_path=rel_path,
            mtime=mtime,
            size=file_size,
            language=language,
            service=svc_name,
            content_hash=compute_content_fingerprint(ctx.get_text()),
        )

        # Execute each matching adapter with shared ScanContext (Read Once, Parse Once)
        for adapter in adapters:
            try:
                res = adapter.scan(ctx)
                entry.entities.extend(res.entities)
                entry.relationships.extend(res.relationships)
                entry.diagnostics.extend(res.diagnostics)
                entry.http_routes.extend(res.http_routes)
                entry.proto_rpcs.extend(res.proto_rpcs)
                entry.topics.extend(res.topics)
                entry.deployments.extend(res.deployments)
            except Exception as exc:
                metrics.partial_files += 1
                entry.diagnostics.append(
                    ScanDiagnostic(
                        file=rel_path,
                        severity="error",
                        code="ADAPTER_ERROR",
                        message=f"Adapter {adapter.descriptor.adapter_id} failed: {exc}",
                    )
                )

        entry.diagnostics.extend(ctx.diagnostics)
        return entry

