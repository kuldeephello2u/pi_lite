"""reconstruction.py: Phase 12B.4a Read-Only Indexed-Query Reconstruction & Completeness Modeling.

Guarantees:
1. Completely isolated prototype (`IndexedQueryReconstructionEngine`) — zero production
   routing changes in `UnifiedImpactEngine`, `CodeImpactProvider`, `cbm_sqlite.py`, or `server.py`.
2. Strictly NEVER reads `shadow_query_snapshots`: every answer is computed solely from
   relational index tables (`index_coverage`, `file_records`, `symbol_declarations`,
   `call_edges`, `semantic_dependencies`) under a lease-pinned read-only SQLite session.
3. Fail-closed completeness & freshness enforcement: verifies live `SourceSnapshot` and
   `ConfigFingerprint`, checks `index_coverage` against requested files/symbols/filters,
   rejects truncated/partial/corrupt/unknown states, and distinguishes genuine `RECONSTRUCTED`
   results from `REJECTED_*` and `COLD_FALLBACK`.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from enum import Enum
import json
import os
from pathlib import Path
import resource
import time
from typing import Any, Callable, Mapping, Optional, Sequence

from ..impact.engine import EVIDENCE_RANKS, SEVERITY_RANKS, TIER_RANKS, UnifiedImpactEngine
from ..impact.models import (
    ConfidenceTier,
    EdgeRelationship,
    ImpactedEntity,
    ImpactSeverity,
    ImpactWarning,
    ResolutionEvidence,
    UnifiedImpactEdge,
    UnifiedImpactQuery,
    UnifiedImpactReport,
)
from .errors import (
    GenerationIntegrityError,
    GenerationNotFoundError,
    IndexCorruptionError,
    SchemaMismatchError,
    SemanticIndexError,
    SnapshotStaleError,
)
from .fingerprint import (
    ConfigFingerprint,
    SourceSnapshot,
    canonical_workspace_id,
    capture_config_fingerprint,
    capture_source_snapshot,
)
from .shadow import (
    PRODUCTION_SHADOW_EXTENSIONS,
    ShadowQuerySpec,
    _ShadowFileDiscoverer,
    _execute_production_query,
    _materialize_overlay_workspace,
    _norm_rel_path,
    _normalize_edge_dict_for_compare,
)
from .incremental import _capture_immutable_buffers, _normalize_overlay_copy
from .dependencies import SemanticDependencyKind
from .store import (
    IndexCompletenessLevel,
    IndexCoverageRecord,
    IndexedDependencyRecord,
    IndexedFileRecord,
    IndexedSymbolRecord,
    PinnedGenerationReader,
    SemanticIndexStore,
)

VALID_TIER_VALUES: frozenset[str] = frozenset(t.value for t in ConfidenceTier)
VALID_EVIDENCE_VALUES: frozenset[str] = frozenset(e.value for e in ResolutionEvidence)
VALID_SEVERITY_VALUES: frozenset[str] = frozenset(s.value for s in ImpactSeverity)


class ReconstructionStatus(str, Enum):
    """Explicit outcome classification distinguishing indexed reconstruction from fallback/rejection."""

    RECONSTRUCTED = "RECONSTRUCTED"
    REJECTED_UNSUPPORTED = "REJECTED_UNSUPPORTED"
    REJECTED_INCOMPLETE_COVERAGE = "REJECTED_INCOMPLETE_COVERAGE"
    REJECTED_STALE_SNAPSHOT = "REJECTED_STALE_SNAPSHOT"
    REJECTED_CORRUPT_INDEX = "REJECTED_CORRUPT_INDEX"
    COLD_FALLBACK = "COLD_FALLBACK"


@dataclass(frozen=True)
class IndexedReconstructionResult:
    """Complete read-only reconstruction outcome with explicit provenance & timings."""

    status: str
    reason: str
    reconstructed_from: str  # "RELATIONAL_GRAPH" | "COLD_FALLBACK" | "NONE"
    completeness_level: str
    fallback_executed: bool
    generation_id: Optional[str] = None
    source_snapshot_hash: str = ""
    config_fingerprint: str = ""
    report: Optional[UnifiedImpactReport] = None
    entities: tuple[ImpactedEntity, ...] = ()
    unsupported_fields: tuple[str, ...] = ()
    diagnostics: tuple[str, ...] = ()
    fingerprint_check_ms: float = 0.0
    coverage_check_ms: float = 0.0
    graph_traversal_ms: float = 0.0
    cold_fallback_ms: float = 0.0
    total_ms: float = 0.0


@dataclass(frozen=True)
class ReconstructionParityReport:
    """Strict independent parity report comparing cold production analysis vs indexed reconstruction."""

    parity_status: str  # "PASS" | "FAIL" | "REJECTED_UNSUPPORTED" | "REJECTED_INCOMPLETE_COVERAGE" | "COLD_FALLBACK_NOT_COUNTED" | "VACUOUS_REJECTED"
    is_genuine_reconstruction_pass: bool
    query_key: str
    generation_id: Optional[str]
    completeness_level: str
    reconstruction: IndexedReconstructionResult
    cold_ms: float
    compare_ms: float
    missing_entities: tuple[str, ...] = ()
    extra_entities: tuple[str, ...] = ()
    entity_mismatches: tuple[str, ...] = ()
    missing_edges: tuple[str, ...] = ()
    extra_edges: tuple[str, ...] = ()
    edge_mismatches: tuple[str, ...] = ()
    impacted_code_diffs: tuple[str, ...] = ()
    metadata_diffs: tuple[str, ...] = ()
    unsupported_fields: tuple[str, ...] = ()
    summary: str = ""


def _parse_symbol_endpoint(endpoint: str) -> tuple[Optional[str], Optional[str]]:
    """Extract `(label, rel_path)` from `symbol:<label>@<rel_path>` or `file:<rel_path>`."""
    if endpoint.startswith("symbol:") and "@" in endpoint:
        raw, rel_p = endpoint[len("symbol:") :].rsplit("@", 1)
        return raw, _norm_rel_path(rel_p)
    if endpoint.startswith("file:"):
        rel_p = _norm_rel_path(endpoint[len("file:") :])
        return rel_p, rel_p
    return None, None


def _reconcile_edge_pair(edge1: UnifiedImpactEdge, edge2: UnifiedImpactEdge) -> UnifiedImpactEdge:
    """Reconcile duplicate `(source, target, relationship)` edges using exact production ranking."""
    evs = sorted({x for x in (edge1.evidence, edge2.evidence) if x})
    s1 = SEVERITY_RANKS.get(edge1.severity, 1)
    s2 = SEVERITY_RANKS.get(edge2.severity, 1)
    ev1 = EVIDENCE_RANKS.get(edge1.resolution_evidence, 1)
    ev2 = EVIDENCE_RANKS.get(edge2.resolution_evidence, 1)
    attrs = dict(edge1.attributes)
    attrs.update(edge2.attributes)
    return UnifiedImpactEdge(
        source=edge1.source,
        target=edge1.target,
        relationship=edge1.relationship,
        confidence=max(edge1.confidence, edge2.confidence),
        tier=edge1.tier if edge1.confidence >= edge2.confidence else edge2.tier,
        severity=edge1.severity if s1 >= s2 else edge2.severity,
        evidence=" | ".join(evs),
        classification=edge1.classification or edge2.classification,
        hop_distance=min(edge1.hop_distance, edge2.hop_distance),
        resolution_evidence=edge1.resolution_evidence if ev1 >= ev2 else edge2.resolution_evidence,
        attributes=attrs,
    )


def _symbol_to_entity(sym: IndexedSymbolRecord, hop_distance: int) -> ImpactedEntity:
    meta = sym.metadata or {}
    ent_meta = dict(meta.get("entity_metadata") or {})
    return ImpactedEntity(
        id=sym.symbol_uid,
        entity_type=sym.kind,
        name=sym.name,
        path=sym.rel_path,
        confidence=float(meta.get("confidence", 1.0)),
        tier=str(meta.get("tier", ConfidenceTier.CONFIRMED_DIRECT.value)),
        severity=str(meta.get("severity", ImpactSeverity.LOW.value)),
        reason=str(meta.get("reason", f"Target symbol defined in {sym.rel_path}")),
        evidence=str(meta.get("evidence", f"Definition in {sym.rel_path}")),
        classification=str(meta.get("classification", "target_definition")),
        direct_or_transitive=str(meta.get("direct_or_transitive", "direct" if hop_distance <= 1 else "transitive")),
        hop_distance=int(meta.get("hop_distance", hop_distance)),
        resolution_evidence=str(meta.get("resolution_evidence", ResolutionEvidence.STATIC_RESOLVED.value)),
        metadata=ent_meta,
    )


def _edge_source_to_entity(
    edge: UnifiedImpactEdge,
    sym_by_uid: Mapping[str, IndexedSymbolRecord],
    file_map: Mapping[str, IndexedFileRecord],
) -> ImpactedEntity:
    src_sym = sym_by_uid.get(edge.source)
    label, rel_p = _parse_symbol_endpoint(edge.source)
    is_file_ent = edge.source.startswith("file:")
    is_test = file_map[rel_p].is_test if rel_p and rel_p in file_map else False
    if src_sym is not None and not src_sym.metadata.get("synthetic_endpoint"):
        ent_name = src_sym.name
        ent_path = src_sym.rel_path
        ent_kind = src_sym.kind
        ent_meta = dict(src_sym.metadata.get("entity_metadata") or {})
        # If source symbol was previously stored as a caller (hop>=1), preserve richer caller reason/type
        was_target_def = src_sym.metadata.get("classification") == "target_definition"
    else:
        ent_name = label or edge.source
        ent_path = rel_p or ""
        ent_kind = "package_export" if edge.relationship == EdgeRelationship.EXPOSES_PACKAGE.value else ("file" if is_file_ent else "symbol")
        ent_meta = {}
        was_target_def = False

    if edge.attributes.get("line_number") is not None and "line" not in ent_meta:
        ent_meta["line"] = edge.attributes["line_number"]

    default_cls = "package_exposure" if edge.relationship == EdgeRelationship.EXPOSES_PACKAGE.value else ("unit_test" if is_test else "direct_call")
    return ImpactedEntity(
        id=edge.source,
        entity_type=ent_kind,
        name=ent_name,
        path=ent_path,
        confidence=float(edge.confidence),
        tier=edge.tier,
        severity=edge.severity,
        reason=(edge.evidence or f"Impacted via {edge.relationship}") if was_target_def or src_sym is None else str(src_sym.metadata.get("reason") or edge.evidence or f"Impacted via {edge.relationship}"),
        evidence=edge.evidence,
        classification=edge.classification or default_cls,
        direct_or_transitive="direct" if (not is_test and edge.hop_distance <= 1 and edge.tier == ConfidenceTier.CONFIRMED_DIRECT.value) else "transitive",
        hop_distance=max(1, int(edge.hop_distance)),
        resolution_evidence=edge.resolution_evidence,
        metadata=ent_meta,
    )


def _edge_source_with_provenance(
    edge: UnifiedImpactEdge,
    prov: Mapping[str, Any],
    sym_by_uid: Mapping[str, IndexedSymbolRecord],
    file_map: Mapping[str, IndexedFileRecord],
) -> Optional[ImpactedEntity]:
    if prov.get("emits_source_entity") is False:
        return None
    src_spec = prov.get("source_entity")
    if prov.get("emits_source_entity") is True and isinstance(src_spec, Mapping):
        return ImpactedEntity(
            id=edge.source,
            entity_type=str(src_spec.get("entity_type", "symbol")),
            name=str(src_spec.get("name", edge.source)),
            path=str(src_spec.get("path", "")),
            confidence=float(src_spec.get("confidence", edge.confidence)),
            tier=str(src_spec.get("tier", edge.tier)),
            severity=str(src_spec.get("severity", edge.severity)),
            reason=str(src_spec.get("reason", edge.evidence)),
            evidence=str(src_spec.get("evidence", edge.evidence)),
            classification=str(src_spec.get("classification", edge.classification)),
            direct_or_transitive=str(src_spec.get("direct_or_transitive", "direct")),
            hop_distance=max(1, int(src_spec.get("hop_distance", edge.hop_distance))),
            resolution_evidence=str(src_spec.get("resolution_evidence", edge.resolution_evidence)),
            metadata=dict(src_spec.get("metadata") or {}),
        )
    return _edge_source_to_entity(edge, sym_by_uid, file_map)


class IndexedQueryReconstructionEngine:
    """Isolated Phase 12B.4a read-only indexed-query reconstruction prototype.

    Never reads `shadow_query_snapshots`; reconstructs impact graphs strictly from
    relational SQLite records and fails closed on stale, corrupt, or incomplete evidence.
    """

    NON_CODE_UNSUPPORTED_FIELDS: tuple[str, ...] = (
        "impacted_services",
        "impacted_routes",
        "impacted_databases",
        "impacted_docs",
        "metrics.ast_cache_stats",
        "metrics.duration_ms",
    )

    def __init__(
        self,
        store: SemanticIndexStore,
        *,
        allow_cold_fallback: bool = False,
        fallback_provider_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.store = store
        self.allow_cold_fallback = allow_cold_fallback
        self._fallback_provider_factory = fallback_provider_factory
        self._discoverer = _ShadowFileDiscoverer()

    def reconstruct(
        self,
        workspace_root: Path | str,
        query: ShadowQuerySpec | UnifiedImpactQuery,
        *,
        overlay_buffers: Optional[Mapping[str, str | bytes]] = None,
        generated_paths: Sequence[str] = (),
        config: Optional[ConfigFingerprint] = None,
        allow_non_git_walk: bool = False,
        pinned_generation_id: Optional[str] = None,
        reject_empty_graph_for_defined_target: bool = False,
    ) -> IndexedReconstructionResult:
        """Reconstruct impact report strictly from relational indexed records, failing closed otherwise."""
        t0 = time.perf_counter()
        root = Path(workspace_root).resolve()
        ws_id = canonical_workspace_id(root)

        if isinstance(query, UnifiedImpactQuery):
            if query.include_db or query.include_topology or query.include_docs:
                return self._reject_or_fallback(
                    root=root,
                    q_spec=ShadowQuerySpec(
                        files=tuple(query.files),
                        symbols=tuple(query.symbols),
                        argument_filter=query.argument_filter,
                        max_depth=query.max_depth,
                        max_entities=query.max_entities,
                        max_edges=query.max_edges,
                    ),
                    status=ReconstructionStatus.REJECTED_UNSUPPORTED.value,
                    reason="CROSS_LAYER_PROVIDERS_NOT_INDEXED",
                    completeness_level=IndexCompletenessLevel.UNKNOWN.value,
                    overlay_buffers=overlay_buffers,
                    t0=t0,
                    fp_ms=0.0,
                    cov_ms=0.0,
                    trav_ms=0.0,
                )
            q_spec = ShadowQuerySpec(
                files=tuple(query.files),
                symbols=tuple(query.symbols),
                argument_filter=query.argument_filter,
                max_depth=query.max_depth,
                max_entities=query.max_entities,
                max_edges=query.max_edges,
            )
        else:
            q_spec = query

        # 1. Validate live source & configuration fingerprints
        t_fp0 = time.perf_counter()
        frozen_overlays = _normalize_overlay_copy(overlay_buffers)
        try:
            snap = capture_source_snapshot(
                root,
                overlay_buffers=frozen_overlays,
                generated_paths=generated_paths,
                allow_non_git_walk=allow_non_git_walk,
            )
            cfg = config or capture_config_fingerprint(root)
            if not snap.is_valid:
                raise SnapshotStaleError(f"Invalid source snapshot: {snap.invalid_reason}")
            if not cfg.is_valid:
                raise SnapshotStaleError(f"Invalid config fingerprint: {cfg.invalid_reason}")
            snap_hash = snap.digest()
            cfg_hash = cfg.digest()
        except Exception as fp_err:
            fp_ms = round((time.perf_counter() - t_fp0) * 1000.0, 3)
            return self._reject_or_fallback(
                root=root,
                q_spec=q_spec,
                status=ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value,
                reason=f"FINGERPRINT_UNAVAILABLE:{fp_err}",
                completeness_level=IndexCompletenessLevel.UNKNOWN.value,
                overlay_buffers=frozen_overlays,
                t0=t0,
                fp_ms=fp_ms,
                cov_ms=0.0,
                trav_ms=0.0,
            )
        fp_ms = round((time.perf_counter() - t_fp0) * 1000.0, 3)

        # 2. Pinned SQLite read & strict schema/freshness verification (NEVER touches shadow_query_snapshots)
        t_cov0 = time.perf_counter()
        if not self.store.db_path.exists():
            cov_ms = round((time.perf_counter() - t_cov0) * 1000.0, 3)
            return self._reject_or_fallback(
                root=root,
                q_spec=q_spec,
                status=ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value,
                reason="INDEX_DATABASE_MISSING",
                completeness_level=IndexCompletenessLevel.UNKNOWN.value,
                overlay_buffers=frozen_overlays,
                snap_hash=snap_hash,
                cfg_hash=cfg_hash,
                t0=t0,
                fp_ms=fp_ms,
                cov_ms=cov_ms,
                trav_ms=0.0,
            )

        try:
            with self.store.open_pinned_read_session(
                ws_id,
                expected_source_snapshot_hash=snap_hash,
                expected_config_fingerprint=cfg_hash,
                pinned_generation_id=pinned_generation_id,
            ) as reader:
                gen_info = reader.generation
                cov = reader.get_coverage()
                files_list = reader.get_files()
                symbols_list = reader.get_symbols()
                edge_records = reader.get_edge_records()
                deps_list = reader.get_dependencies()
                edges_list = [e for _, e, _ in edge_records]
        except (SchemaMismatchError, IndexCorruptionError) as err:
            cov_ms = round((time.perf_counter() - t_cov0) * 1000.0, 3)
            return self._reject_or_fallback(
                root=root,
                q_spec=q_spec,
                status=ReconstructionStatus.REJECTED_CORRUPT_INDEX.value,
                reason=f"{type(err).__name__}:{err}",
                completeness_level=IndexCompletenessLevel.UNKNOWN.value,
                overlay_buffers=frozen_overlays,
                snap_hash=snap_hash,
                cfg_hash=cfg_hash,
                t0=t0,
                fp_ms=fp_ms,
                cov_ms=cov_ms,
                trav_ms=0.0,
            )
        except GenerationNotFoundError as err:
            cov_ms = round((time.perf_counter() - t_cov0) * 1000.0, 3)
            return self._reject_or_fallback(
                root=root,
                q_spec=q_spec,
                status=ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value,
                reason=f"NO_ACTIVE_GENERATION:{err}",
                completeness_level=IndexCompletenessLevel.UNKNOWN.value,
                overlay_buffers=frozen_overlays,
                snap_hash=snap_hash,
                cfg_hash=cfg_hash,
                t0=t0,
                fp_ms=fp_ms,
                cov_ms=cov_ms,
                trav_ms=0.0,
            )
        except GenerationIntegrityError as err:
            cov_ms = round((time.perf_counter() - t_cov0) * 1000.0, 3)
            msg = str(err)
            is_stale = "mismatch" in msg.lower() or "non-queryable" in msg.lower()
            st = (
                ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value
                if is_stale
                else ReconstructionStatus.REJECTED_CORRUPT_INDEX.value
            )
            return self._reject_or_fallback(
                root=root,
                q_spec=q_spec,
                status=st,
                reason=msg,
                completeness_level=IndexCompletenessLevel.UNKNOWN.value,
                overlay_buffers=frozen_overlays,
                snap_hash=snap_hash,
                cfg_hash=cfg_hash,
                t0=t0,
                fp_ms=fp_ms,
                cov_ms=cov_ms,
                trav_ms=0.0,
            )

        # 3. Completeness & Query Scope Gate
        cov_level = cov.completeness_level if cov is not None else IndexCompletenessLevel.UNKNOWN.value
        rej_status, rej_reason = self._validate_coverage_for_query(q_spec, cov, files_list)
        cov_ms = round((time.perf_counter() - t_cov0) * 1000.0, 3)
        if rej_status is not None:
            return self._reject_or_fallback(
                root=root,
                q_spec=q_spec,
                status=rej_status,
                reason=rej_reason,
                completeness_level=cov_level,
                overlay_buffers=frozen_overlays,
                generation_id=gen_info.generation_id,
                snap_hash=snap_hash,
                cfg_hash=cfg_hash,
                t0=t0,
                fp_ms=fp_ms,
                cov_ms=cov_ms,
                trav_ms=0.0,
            )

        # 4. Pure Relational Target Resolution & Graph Traversal
        t_trav0 = time.perf_counter()
        ok, err_status, err_reason, report, ents, unsupported, diags = self._reconstruct_from_graph(
            q_spec=q_spec,
            cov=cov,  # type: ignore[arg-type]
            files_list=files_list,
            symbols_list=symbols_list,
            edge_records=edge_records,
            deps_list=deps_list,
            reject_empty_graph_for_defined_target=reject_empty_graph_for_defined_target,
        )
        trav_ms = round((time.perf_counter() - t_trav0) * 1000.0, 3)
        if not ok:
            return self._reject_or_fallback(
                root=root,
                q_spec=q_spec,
                status=err_status,
                reason=err_reason,
                completeness_level=cov_level,
                overlay_buffers=frozen_overlays,
                generation_id=gen_info.generation_id,
                snap_hash=snap_hash,
                cfg_hash=cfg_hash,
                t0=t0,
                fp_ms=fp_ms,
                cov_ms=cov_ms,
                trav_ms=trav_ms,
                diagnostics=diags,
            )

        return IndexedReconstructionResult(
            status=ReconstructionStatus.RECONSTRUCTED.value,
            reason="RECONSTRUCTED_FROM_RELATIONAL_GRAPH",
            reconstructed_from="RELATIONAL_GRAPH",
            completeness_level=cov_level,
            fallback_executed=False,
            generation_id=gen_info.generation_id,
            source_snapshot_hash=snap_hash,
            config_fingerprint=cfg_hash,
            report=report,
            entities=tuple(ents),
            unsupported_fields=unsupported,
            diagnostics=diags,
            fingerprint_check_ms=fp_ms,
            coverage_check_ms=cov_ms,
            graph_traversal_ms=trav_ms,
            cold_fallback_ms=0.0,
            total_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )

    @staticmethod
    def _validate_coverage_for_query(
        q_spec: ShadowQuerySpec,
        cov: Optional[IndexCoverageRecord],
        files_list: Sequence[IndexedFileRecord],
    ) -> tuple[Optional[str], str]:
        if cov is None or cov.completeness_level == IndexCompletenessLevel.UNKNOWN.value:
            return ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value, "UNKNOWN_INDEX_COVERAGE"
        if cov.is_truncated:
            return ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value, "INDEX_GENERATION_TRUNCATED"
        if cov.has_partial_provider:
            return ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value, "INDEX_PARTIAL_PROVIDER_DEGRADATION"
        dyn_set = set(cov.dynamic_gap_files)
        for tf in q_spec.files:
            if tf in dyn_set:
                return (
                    ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value,
                    f"DYNAMIC_DISPATCH_GAP_BOUNDARY:{tf}",
                )
            for sym in q_spec.symbols:
                sym_gap_key = f"{tf}::{sym}"
                if sym_gap_key in dyn_set:
                    return (
                        ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value,
                        f"DYNAMIC_DISPATCH_GAP_BOUNDARY:{sym_gap_key}",
                    )
        if not q_spec.files and not q_spec.symbols:
            return ReconstructionStatus.REJECTED_UNSUPPORTED.value, "EMPTY_QUERY_TARGET"

        indexed_files = {f.rel_path: f for f in files_list}
        if not q_spec.files:
            # Symbol-only query requires REPOSITORY_COMPLETE
            if cov.completeness_level != IndexCompletenessLevel.REPOSITORY_COMPLETE.value:
                return ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value, "SYMBOL_ONLY_QUERY_REQUIRES_REPOSITORY_COMPLETE"
        else:
            for tf in q_spec.files:
                if tf not in indexed_files:
                    return ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value, f"TARGET_FILE_NOT_INDEXED:{tf}"
                if indexed_files[tf].parse_status != "OK":
                    return ReconstructionStatus.REJECTED_CORRUPT_INDEX.value, f"TARGET_FILE_PARSE_STATUS_NOT_OK:{tf}:{indexed_files[tf].parse_status}"

        if q_spec.argument_filter:
            exact_key = (q_spec.files, q_spec.symbols, q_spec.argument_filter)
            if exact_key not in set(cov.covered_targets):
                return ReconstructionStatus.REJECTED_UNSUPPORTED.value, "ARGUMENT_FILTER_NOT_RECONSTRUCTABLE"

        level = cov.completeness_level
        cert_ver = cov.metadata.get("coverage_certificate_version")
        if level == IndexCompletenessLevel.QUERY_SCOPED.value:
            exact_key = (q_spec.files, q_spec.symbols, q_spec.argument_filter)
            if exact_key not in set(cov.covered_targets):
                return ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value, "UNCOVERED_QUERY_TARGET_IN_QUERY_SCOPED_INDEX"
        elif level in (IndexCompletenessLevel.FILE_SCOPED.value, IndexCompletenessLevel.REPOSITORY_COMPLETE.value):
            cov_file_set = set(cov.covered_files)
            exact_key = (q_spec.files, q_spec.symbols, q_spec.argument_filter)
            if q_spec.files:
                if not set(q_spec.files) <= cov_file_set and exact_key not in set(cov.covered_targets):
                    reason = (
                        "UNCOVERED_FILE_TARGET_IN_FILE_SCOPED_INDEX"
                        if level == IndexCompletenessLevel.FILE_SCOPED.value
                        else "TARGET_FILE_OUTSIDE_COVERED_SET"
                    )
                    return ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value, reason
                if cert_ver:
                    fanout_trunc = set(cov.metadata.get("fanout_truncated_files") or ())
                    analyzed_map = cov.metadata.get("analyzed_symbols_by_file") or {}
                    zero_ref_map = cov.metadata.get("zero_external_ref_symbols_by_file") or {}
                    whole_queried = set(cov.metadata.get("whole_file_queried_files") or ())
                    for tf in q_spec.files:
                        if tf in fanout_trunc and exact_key not in set(cov.covered_targets):
                            return (
                                ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value,
                                f"FILE_FANOUT_TRUNCATED_UNCOVERED:{tf}",
                            )
                        if q_spec.symbols:
                            allowed_syms = set(analyzed_map.get(tf, ())) | set(zero_ref_map.get(tf, ()))
                            allowed_bare = {s.split("::")[-1].split(".")[-1] for s in allowed_syms}
                            for sym in q_spec.symbols:
                                bare = sym.split("::")[-1].split(".")[-1]
                                if sym not in allowed_syms and bare not in allowed_bare:
                                    return (
                                        ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value,
                                        f"TARGET_SYMBOL_NOT_CERTIFIED_IN_FILE_COVERAGE:{tf}::{sym}",
                                    )
                        else:
                            if tf not in whole_queried and not cov.metadata.get("external_callers_enumerated"):
                                return (
                                    ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value,
                                    f"WHOLE_FILE_QUERY_NOT_CERTIFIED:{tf}",
                                )
            else:
                # Symbol-only REPOSITORY_COMPLETE query
                if cert_ver and not cov.metadata.get("external_callers_enumerated"):
                    return (
                        ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value,
                        "REPOSITORY_COMPLETE_EXTERNAL_CALLERS_NOT_ENUMERATED",
                    )
        else:
            return ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value, f"UNRECOGNIZED_COMPLETENESS:{level}"

        return None, "OK"

    def _reconstruct_from_graph(
        self,
        *,
        q_spec: ShadowQuerySpec,
        cov: IndexCoverageRecord,
        files_list: Sequence[IndexedFileRecord],
        symbols_list: Sequence[IndexedSymbolRecord],
        edge_records: Sequence[tuple[str, UnifiedImpactEdge, dict[str, Any]]],
        deps_list: Sequence[IndexedDependencyRecord],
        reject_empty_graph_for_defined_target: bool,
    ) -> tuple[bool, str, str, Optional[UnifiedImpactReport], list[ImpactedEntity], tuple[str, ...], tuple[str, ...]]:
        file_map = {f.rel_path: f for f in files_list}
        sym_by_uid = {s.symbol_uid: s for s in symbols_list}
        edges_list = [e for _, e, _ in edge_records]
        edge_prov_by_key: dict[tuple[str, str, str], dict[str, Any]] = {
            (e.source, e.target, e.relationship): prov for _, e, prov in edge_records
        }

        # Integrity check: verify stored symbols & edges have valid tiers/evidences and valid file refs
        for sym in symbols_list:
            if not sym.metadata.get("synthetic_endpoint"):
                tier_val = sym.metadata.get("tier")
                if tier_val is not None and tier_val not in VALID_TIER_VALUES:
                    return (
                        False,
                        ReconstructionStatus.REJECTED_CORRUPT_INDEX.value,
                        f"UNKNOWN_SYMBOL_TIER:{sym.symbol_uid}:{tier_val}",
                        None,
                        [],
                        (),
                        (f"invalid_tier:{sym.symbol_uid}",),
                    )
                conf_val = sym.metadata.get("confidence", 1.0)
                if not isinstance(conf_val, (int, float)) or conf_val < 0.0 or conf_val > 1.0:
                    return (
                        False,
                        ReconstructionStatus.REJECTED_CORRUPT_INDEX.value,
                        f"INVALID_SYMBOL_CONFIDENCE:{sym.symbol_uid}:{conf_val}",
                        None,
                        [],
                        (),
                        (f"invalid_confidence:{sym.symbol_uid}",),
                    )

        for edge in edges_list:
            if edge.tier not in VALID_TIER_VALUES:
                return (
                    False,
                    ReconstructionStatus.REJECTED_CORRUPT_INDEX.value,
                    f"UNKNOWN_EDGE_TIER:{edge.source}->{edge.target}:{edge.tier}",
                    None,
                    [],
                    (),
                    (f"invalid_edge_tier:{edge.source}->{edge.target}",),
                )
            if edge.resolution_evidence not in VALID_EVIDENCE_VALUES:
                return (
                    False,
                    ReconstructionStatus.REJECTED_CORRUPT_INDEX.value,
                    f"UNKNOWN_RESOLUTION_EVIDENCE:{edge.source}->{edge.target}:{edge.resolution_evidence}",
                    None,
                    [],
                    (),
                    (f"invalid_resolution_evidence:{edge.source}->{edge.target}",),
                )
            for ep in (edge.source, edge.target):
                if ep in sym_by_uid:
                    continue
                if ep.startswith("file:") and ep[len("file:") :] in file_map:
                    continue
                if ep.startswith("symbol:") and "@" in ep:
                    ep_file = ep.rsplit("@", 1)[-1]
                    if ep_file in file_map:
                        continue
                return (
                    False,
                    ReconstructionStatus.REJECTED_CORRUPT_INDEX.value,
                    f"ORPHANED_OR_CORRUPT_EDGE_ENDPOINT:{ep}",
                    None,
                    [],
                    (),
                    (f"orphaned_endpoint:{ep}",),
                )

        # Resolve target symbol declarations
        target_file_set = set(q_spec.files)
        target_decl_candidates = [
            s
            for s in symbols_list
            if not s.metadata.get("synthetic_endpoint")
            and (not target_file_set or s.rel_path in target_file_set)
            and (
                s.metadata.get("hop_distance") == 0
                or s.metadata.get("classification", "target_definition")
                in ("target_definition", "direct_definition", "direct_target")
            )
        ]
        # Fallback within target files if a target symbol appears cleanly even without target_definition tag
        if not target_decl_candidates and target_file_set:
            target_decl_candidates = [
                s
                for s in symbols_list
                if not s.metadata.get("synthetic_endpoint")
                and s.rel_path in target_file_set
                and s.kind == "symbol"
            ]

        matched_target_syms: list[IndexedSymbolRecord] = []
        if q_spec.symbols:
            for req in q_spec.symbols:
                hits = [
                    s
                    for s in target_decl_candidates
                    if s.name == req
                    or s.symbol_uid == req
                    or s.name.endswith(f"::{req}")
                    or s.name.endswith(f".{req}")
                ]
                if not hits:
                    # Also search all non-synthetic symbols in target files matching `req`
                    hits = [
                        s
                        for s in symbols_list
                        if not s.metadata.get("synthetic_endpoint")
                        and (not target_file_set or s.rel_path in target_file_set)
                        and (
                            s.name == req
                            or s.symbol_uid == f"symbol:{req}@{s.rel_path}"
                            or s.name.endswith(f"::{req}")
                            or s.name.endswith(f".{req}")
                        )
                    ]
                if not hits:
                    return (
                        False,
                        ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value,
                        f"TARGET_SYMBOL_NOT_FOUND_IN_INDEX:{req}",
                        None,
                        [],
                        (),
                        (f"missing_target_symbol:{req}",),
                    )
                if not target_file_set and len({h.rel_path for h in hits}) > 1:
                    return (
                        False,
                        ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value,
                        f"AMBIGUOUS_UNQUALIFIED_SYMBOL:{req}",
                        None,
                        [],
                        (),
                        (f"ambiguous_symbol:{req}",),
                    )
                matched_target_syms.extend(hits)
        else:
            if not target_decl_candidates:
                return (
                    False,
                    ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value,
                    "NO_TARGET_SYMBOLS_DECLARED_FOR_FILE_QUERY",
                    None,
                    [],
                    (),
                    ("empty_target_declarations",),
                )
            matched_target_syms.extend(target_decl_candidates)

        # Deduplicate matched targets deterministically & expand container/bare target UIDs
        target_sym_map = {s.symbol_uid: s for s in matched_target_syms}
        effective_target_files = target_file_set or {s.rel_path for s in matched_target_syms}
        target_uids: set[str] = set(target_sym_map.keys())
        req_bare_names: set[str] = set()
        if not q_spec.symbols:
            target_uids.update(f"file:{f}" for f in q_spec.files)
        else:
            for req in q_spec.symbols:
                bare_req = req.split("::")[-1].split(".")[-1]
                if bare_req:
                    req_bare_names.add(bare_req)
                for tf in effective_target_files:
                    target_uids.add(f"symbol:{req}@{tf}")
                    if bare_req:
                        target_uids.add(f"symbol:{bare_req}@{tf}")
            for s in matched_target_syms:
                bare_name = s.name.split("::")[-1].split(".")[-1]
                if bare_name:
                    req_bare_names.add(bare_name)
                    target_uids.add(f"symbol:{bare_name}@{s.rel_path}")

        target_containers: set[str] = set()
        for s in matched_target_syms:
            if s.container:
                target_containers.add(s.container)
            if "::" in s.name:
                target_containers.add(s.name.split("::", 1)[0])

        # Expand target UIDs cleanly for qualified methods (<Container>::<req>@<tf>) and PHP `$this->$var`
        # Keep `exposes_package` targets separate so container exposures never widen the BFS target seed!
        exposes_pkg_edges: list[UnifiedImpactEdge] = []
        synthetic_target_edges: list[UnifiedImpactEdge] = []
        for e in edges_list:
            tgt = e.target
            ek = (e.source, e.target, e.relationship)
            prov = edge_prov_by_key.get(ek, {})
            if e.relationship == EdgeRelationship.EXPOSES_PACKAGE.value:
                matches_file_exposure = False
                if e.source.startswith("file:"):
                    if tgt.startswith("file:") and tgt[len("file:") :] in effective_target_files:
                        matches_file_exposure = True
                    elif tgt.startswith("symbol:") and "@" in tgt:
                        t_lbl, t_path = _parse_symbol_endpoint(tgt)
                        if t_path in effective_target_files and t_lbl:
                            t_bare = t_lbl.split("::")[-1].split(".")[-1]
                            if (
                                not q_spec.symbols
                                or t_bare in req_bare_names
                                or (t_path.endswith(".rs") and e.classification == "package_exposure")
                            ):
                                matches_file_exposure = True
                    else:
                        owners_map = prov.get("target_owners") or {}
                        matched_owners: list[tuple[str, set[str]]] = [
                            (f_k, set(syms_v))
                            for f_k, syms_v in owners_map.items()
                            if f_k in effective_target_files
                        ]
                        if not matched_owners and tgt in sym_by_uid and sym_by_uid[tgt].rel_path in effective_target_files:
                            matched_owners = [(sym_by_uid[tgt].rel_path, set())]
                        t_sym = tgt.split(":", 1)[-1]
                        for f_k, owner_syms in matched_owners:
                            if not q_spec.symbols:
                                matches_file_exposure = True
                            elif owner_syms:
                                if bool(req_bare_names & owner_syms):
                                    matches_file_exposure = True
                            elif t_sym and t_sym in req_bare_names:
                                matches_file_exposure = True
                            elif (
                                e.classification == "package_export_exposure"
                                and f_k.endswith((".c", ".cc", ".cpp", ".cxx", ".h", ".hpp", ".hh", ".hxx"))
                                and t_sym in target_containers
                            ):
                                matches_file_exposure = True
                matches_sym_exposure = False
                if tgt in target_uids:
                    matches_sym_exposure = True
                elif tgt.startswith("symbol:") and "@" in tgt:
                    t_lbl, t_path = _parse_symbol_endpoint(tgt)
                    if t_path in effective_target_files and t_lbl:
                        t_bare = t_lbl.split("::")[-1].split(".")[-1]
                        if not q_spec.symbols or t_bare in req_bare_names:
                            matches_sym_exposure = True
                if matches_file_exposure or matches_sym_exposure:
                    exposes_pkg_edges.append(e)
                continue
            if not ("@" in tgt or tgt.startswith("file:")):
                owners_map = prov.get("target_owners") or {}
                for f_k, syms_v in owners_map.items():
                    if f_k in effective_target_files and (not q_spec.symbols or bool(req_bare_names & set(syms_v))):
                        synthetic_target_edges.append(e)
                        break
                continue
            if tgt in target_uids:
                continue
            if tgt.startswith("symbol:") and "@" in tgt:
                t_lbl, t_path = _parse_symbol_endpoint(tgt)
                if t_path in effective_target_files and t_lbl:
                    t_bare = t_lbl.split("::")[-1].split(".")[-1]
                    if not q_spec.symbols or t_bare in req_bare_names:
                        target_uids.add(tgt)
                    elif "::$" in t_lbl and t_lbl.split("::", 1)[0] in target_containers:
                        target_uids.add(tgt)

        # Include exact target container class UIDs for package exposures if declared via `declares_method`
        method_decl_parents: set[str] = set()
        for e in edges_list:
            if e.relationship == EdgeRelationship.DECLARES_METHOD.value and e.target in target_uids:
                method_decl_parents.add(e.source)

        # Traverse 1-hop incoming adapter edges directly targeting seed `target_uids` (matching CodeImpactProvider)
        incoming_by_target: dict[str, list[UnifiedImpactEdge]] = {}
        for e in edges_list:
            incoming_by_target.setdefault(e.target, []).append(e)

        traversed_edges: list[UnifiedImpactEdge] = []
        traversed_edge_keys: set[tuple[str, str, str]] = set()
        if q_spec.max_depth >= 1:
            for t_uid in sorted(target_uids):
                for edge in incoming_by_target.get(t_uid, ()):
                    ek = (edge.source, edge.target, edge.relationship)
                    prov = edge_prov_by_key.get(ek, {})
                    if q_spec.symbols and prov.get("whole_file_only"):
                        continue
                    # Skip true recursive self-loop edges only
                    if edge.source == edge.target and edge.relationship not in (
                        EdgeRelationship.DECLARES_METHOD.value,
                        EdgeRelationship.EXPOSES_PACKAGE.value,
                    ):
                        continue
                    if ek not in traversed_edge_keys:
                        traversed_edge_keys.add(ek)
                        traversed_edges.append(edge)

            for edge in synthetic_target_edges:
                ek = (edge.source, edge.target, edge.relationship)
                prov = edge_prov_by_key.get(ek, {})
                if q_spec.symbols and prov.get("whole_file_only"):
                    continue
                if ek not in traversed_edge_keys:
                    traversed_edge_keys.add(ek)
                    traversed_edges.append(edge)

            for edge in exposes_pkg_edges:
                ek = (edge.source, edge.target, edge.relationship)
                prov = edge_prov_by_key.get(ek, {})
                if q_spec.symbols and prov.get("whole_file_only"):
                    continue
                if ek not in traversed_edge_keys:
                    traversed_edge_keys.add(ek)
                    traversed_edges.append(edge)

            # Include exposes_package edges for method parent containers (matches code.py Stage 0b)
            for parent_uid in sorted(method_decl_parents):
                for edge in incoming_by_target.get(parent_uid, ()):
                    if edge.relationship == EdgeRelationship.EXPOSES_PACKAGE.value:
                        ek = (edge.source, edge.target, edge.relationship)
                        if ek not in traversed_edge_keys:
                            traversed_edge_keys.add(ek)
                            traversed_edges.append(edge)

        # Reconcile entities deterministically
        entity_map: dict[str, ImpactedEntity] = {}
        for s in sorted(target_sym_map.values(), key=lambda x: x.symbol_uid):
            if s.metadata.get("emits_target_entity") is False:
                continue
            ent = _symbol_to_entity(s, 0)
            entity_map[ent.id] = ent

        for edge in traversed_edges:
            if edge.source in target_sym_map or edge.source in entity_map and edge.source in target_uids:
                continue
            prov = edge_prov_by_key.get((edge.source, edge.target, edge.relationship), {})
            ent = _edge_source_with_provenance(edge, prov, sym_by_uid, file_map)
            if ent is None:
                continue
            if ent.id not in entity_map:
                entity_map[ent.id] = ent
            else:
                entity_map[ent.id] = UnifiedImpactEngine()._reconcile_entities(entity_map[ent.id], ent)

        # Fail closed on vacuous empty-target reconstruction when requested
        if reject_empty_graph_for_defined_target and not entity_map:
            return (
                False,
                ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value,
                "VACUOUS_EMPTY_GRAPH",
                None,
                [],
                (),
                ("empty_graph_rejected",),
            )

        # Build impacted_code categories purely from relational tables
        if q_spec.symbols:
            req_set = set(q_spec.symbols)
            analyzed_set: set[str] = set()
            for s in target_sym_map.values():
                bare = s.name.split("::")[-1].split(".")[-1]
                if s.name in req_set:
                    analyzed_set.add(s.name)
                elif bare in req_set:
                    analyzed_set.add(bare)
                else:
                    analyzed_set.add(s.name)
            symbols_analyzed = sorted(analyzed_set)
        else:
            symbols_analyzed = sorted({s.name for s in target_sym_map.values()})
        direct_callers: set[str] = set()
        tests_affected: set[str] = set()
        heuristic_candidates: set[str] = set()
        invariant_tests: set[str] = set()
        unresolved_callsites: list[dict[str, Any]] = []
        unsupported_fields: list[str] = list(self.NON_CODE_UNSUPPORTED_FIELDS)

        for edge in traversed_edges:
            if edge.relationship in (
                EdgeRelationship.EXPOSES_PACKAGE.value,
                EdgeRelationship.DECLARES_METHOD.value,
                EdgeRelationship.IMPLEMENTS.value,
            ):
                continue
            label, src_path = _parse_symbol_endpoint(edge.source)
            if not src_path:
                continue
            prov = edge_prov_by_key.get((edge.source, edge.target, edge.relationship), {})
            caller_bucket = prov.get("caller_bucket")
            disp_label = prov.get("caller_label")
            if not disp_label:
                disp_label = label.rsplit(".", 1)[-1] if (src_path.endswith(".py") and "." in label) else label
            caller_str = f"{src_path}::{disp_label}"
            src_is_test = file_map[src_path].is_test if src_path in file_map else False

            if caller_bucket == "none":
                continue
            if caller_bucket == "invariant_tests":
                invariant_tests.add(caller_str)
                continue
            if caller_bucket == "tests_affected":
                tests_affected.add(caller_str)
                continue
            if caller_bucket == "direct_caller":
                direct_callers.add(caller_str)
                continue
            if caller_bucket == "heuristic_candidate":
                heuristic_candidates.add(f"{caller_str} (heuristic: {edge.classification}, confidence={edge.confidence:.2f})")
                continue

            if edge.relationship == EdgeRelationship.COVERS_TEST.value:
                test_intent = str(edge.attributes.get("test_intent", ""))
                if (
                    "invariant" in edge.classification
                    or edge.classification == "candidate_test_relationship"
                    or test_intent in ("negative_assertion", "mock_assertion")
                ):
                    invariant_tests.add(caller_str)
                else:
                    tests_affected.add(caller_str)
            elif edge.classification == "dynamic_dispatch_edge" or (
                edge.relationship == "may_call" and edge.resolution_evidence == ResolutionEvidence.UNKNOWN.value
            ):
                heuristic_candidates.add(f"{caller_str} (dynamic_dispatch, confidence={edge.confidence:.2f})")
                # Recover structured unresolved callsite if line/symbol attributes were stored relationally
                tgt_label, _ = _parse_symbol_endpoint(edge.target)
                unresolved_callsites.append(
                    {
                        "file": src_path,
                        "caller": label,
                        "target_symbol": tgt_label,
                        "line": edge.attributes.get("line_number"),
                        "reason": edge.evidence,
                    }
                )
            elif (
                edge.relationship == "may_call"
                or (
                    edge.relationship == EdgeRelationship.CONNECTS_TO.value
                    and edge.classification != "trait_implementation"
                )
                or "heuristic" in edge.classification
                or edge.classification in ("macro_definition_candidate", "dynamic_reflection_candidate")
            ):
                heuristic_candidates.add(f"{caller_str} (heuristic: {edge.classification}, confidence={edge.confidence:.2f})")
            elif (
                edge.classification in ("indirect_dispatch", "trait_implementation", "conditional_compilation_candidate")
                or edge.relationship == EdgeRelationship.DISPATCHES_INDIRECT.value
            ):
                # Emits entity & edge without adding to direct_callers
                continue
            else:
                if src_is_test:
                    tests_affected.add(caller_str)
                else:
                    direct_callers.add(caller_str)

        # Recover conservative unedged heuristic dependencies stored in `semantic_dependencies`
        req_sym_set = set(q_spec.symbols)
        for dep in deps_list:
            if dep.dependency_kind != SemanticDependencyKind.DYNAMIC_AMBIGUOUS_BOUNDARY.value:
                continue
            if dep.dependency_target not in effective_target_files:
                continue
            for item in dep.metadata.get("unedged_heuristics") or ():
                if not isinstance(item, Mapping):
                    continue
                item_syms = set(item.get("target_symbols") or ())
                if q_spec.symbols and item_syms == {"*"}:
                    continue
                if not req_sym_set or "*" in item_syms or bool(req_sym_set & item_syms):
                    entry = item.get("entry")
                    if entry:
                        heuristic_candidates.add(str(entry))

        # Reconcile edges & apply max_entities / max_edges budgets matching UnifiedImpactEngine
        edge_map: dict[tuple[str, str, str], UnifiedImpactEdge] = {}
        for edge in traversed_edges:
            ek = (edge.source, edge.target, edge.relationship)
            if ek not in edge_map:
                edge_map[ek] = edge
            else:
                edge_map[ek] = _reconcile_edge_pair(edge_map[ek], edge)

        all_entities = list(entity_map.values())
        truncated = False
        is_partial = False
        warnings: list[ImpactWarning] = []
        if len(all_entities) > q_spec.max_entities:
            truncated = True
            is_partial = True
            all_entities.sort(
                key=lambda e: (
                    0 if e.hop_distance == 0 else 1 if e.hop_distance == 1 else 2,
                    -SEVERITY_RANKS.get(e.severity, 1),
                    -e.confidence,
                    e.hop_distance,
                    e.id,
                )
            )
            omitted_entities = all_entities[q_spec.max_entities :]
            all_entities = all_entities[: q_spec.max_entities]
            entity_map = {e.id: e for e in all_entities}
            omitted_direct = [e for e in omitted_entities if e.hop_distance == 1]
            if omitted_direct:
                warnings.append(
                    ImpactWarning(
                        code="DIRECT_DEPENDENCIES_TRUNCATED",
                        message=f"Direct dependencies omitted by entity budget: {len(omitted_direct)}.",
                        severity="warning",
                    )
                )
            warnings.append(
                ImpactWarning(
                    code="RESOURCE_BUDGET_EXCEEDED",
                    message=f"Impacted entities truncated to budget limit of {q_spec.max_entities}.",
                    severity="warning",
                )
            )

        retained_ids = set(entity_map.keys())
        filtered_edges = [
            e
            for e in edge_map.values()
            if e.source in retained_ids or e.target in retained_ids or e.source.startswith("file:")
        ]
        if len(filtered_edges) > q_spec.max_edges:
            truncated = True
            filtered_edges.sort(
                key=lambda edge: (
                    0 if (edge.source in retained_ids and edge.target in retained_ids) else 1,
                    -SEVERITY_RANKS.get(edge.severity, 1),
                    -edge.confidence,
                    edge.hop_distance,
                    edge.source,
                    edge.target,
                )
            )
            filtered_edges = filtered_edges[: q_spec.max_edges]
            warnings.append(
                ImpactWarning(
                    code="EDGES_BUDGET_EXCEEDED",
                    message=f"Impacted relationships truncated to budget limit of {q_spec.max_edges}.",
                    severity="warning",
                )
            )

        graph_edges = sorted(
            [e.to_dict() for e in filtered_edges],
            key=lambda x: (x["source"], x["target"], x["relationship"]),
        )
        impacted_code_meta = {
            "symbols_analyzed": symbols_analyzed,
            "direct_callers": sorted(direct_callers),
            "tests_affected": sorted(tests_affected),
            "heuristic_candidates": sorted(heuristic_candidates),
            "invariant_tests": sorted(invariant_tests),
        }

        resolution_distribution = {
            ResolutionEvidence.STATIC_RESOLVED.value: 0,
            ResolutionEvidence.RUNTIME_TRACED.value: 0,
            ResolutionEvidence.HEURISTIC_TEXTUAL.value: 0,
            ResolutionEvidence.UNKNOWN.value: 0,
        }
        for ent in entity_map.values():
            ev = ent.resolution_evidence
            resolution_distribution[ev] = resolution_distribution.get(ev, 0) + 1

        if unresolved_callsites:
            answerability = "PARTIAL_DYNAMIC_GAP"
            is_partial = True
            warnings.append(
                ImpactWarning(
                    code="DYNAMIC_DISPATCH_GAP",
                    message=f"{len(unresolved_callsites)} dynamic dispatch callsite(s) could not be statically verified.",
                    severity="warning",
                )
            )
        else:
            answerability = "COMPLETE"

        sorted_warnings = sorted(
            [w.to_dict() for w in warnings],
            key=lambda x: (x["severity"], x["code"], x["message"]),
        )

        risk_score, risk_level, risk_basis = UnifiedImpactEngine()._calculate_risk_and_assessment(
            callers_count=len(impacted_code_meta["direct_callers"]),
            tests_count=len(impacted_code_meta["tests_affected"]),
            routes_count=0,
            databases_count=0,
            critical_count=len([e for e in entity_map.values() if e.severity == ImpactSeverity.CRITICAL.value]),
            high_count=len([e for e in entity_map.values() if e.severity == ImpactSeverity.HIGH.value]),
            warnings_count=len([w for w in warnings if w.severity in ("warning", "error")]),
            is_partial=is_partial,
            truncated=truncated,
        )

        # Heuristic string suffixes vary slightly across 11 adapters; disclose if dynamic/heuristic present
        if heuristic_candidates:
            unsupported_fields.append("impacted_code.heuristic_candidates_exact_phrasing")
        if cov.dynamic_gap_files and not unresolved_callsites and (set(cov.dynamic_gap_files) & set(q_spec.files)):
            unsupported_fields.append("unresolved_callsites_raw_ast")

        summary = (
            f"Unified impact analysis: "
            f"0 service(s), 0 API route(s)/topic(s), 0 database entity(ies), "
            f"{len(impacted_code_meta['direct_callers'])} code caller(s), and "
            f"0 documentation file(s) affected."
            f"{' (Partial results due to provider degradation)' if is_partial else ''}"
            f"{' (Truncated to resource budget)' if truncated else ''}"
        )

        report = UnifiedImpactReport(
            target_files=sorted(q_spec.files),
            target_symbols=sorted(q_spec.symbols),
            impacted_services=[],
            impacted_routes=[],
            impacted_databases=[],
            impacted_code=impacted_code_meta,
            impacted_docs=[],
            graph_edges=graph_edges,
            warnings=sorted_warnings,
            risk_score=risk_score,
            risk_level=risk_level,
            risk_assessment=risk_basis,
            summary=summary,
            is_partial=is_partial,
            truncated=truncated,
            answerability=answerability,
            unresolved_callsites=unresolved_callsites,
            resolution_distribution=resolution_distribution,
            providers_completed=["code_indexed_reconstructed"],
            providers_failed=[],
            metrics={
                "reconstructed_from": "RELATIONAL_GRAPH",
                "completeness_level": cov.completeness_level,
                "total_entities": len(entity_map),
                "total_edges": len(filtered_edges),
                "is_partial": is_partial,
                "truncated": truncated,
            },
        )
        diags = (
            f"completeness={cov.completeness_level}",
            f"entities={len(entity_map)}",
            f"edges={len(filtered_edges)}",
        )
        return (
            True,
            ReconstructionStatus.RECONSTRUCTED.value,
            "OK",
            report,
            sorted(entity_map.values(), key=lambda e: e.id),
            tuple(sorted(set(unsupported_fields))),
            diags,
        )

    def _reject_or_fallback(
        self,
        *,
        root: Path,
        q_spec: ShadowQuerySpec,
        status: str,
        reason: str,
        completeness_level: str,
        overlay_buffers: Optional[Mapping[str, bytes]],
        t0: float,
        fp_ms: float,
        cov_ms: float,
        trav_ms: float,
        generation_id: Optional[str] = None,
        snap_hash: str = "",
        cfg_hash: str = "",
        diagnostics: tuple[str, ...] = (),
    ) -> IndexedReconstructionResult:
        if not self.allow_cold_fallback:
            return IndexedReconstructionResult(
                status=status,
                reason=reason,
                reconstructed_from="NONE",
                completeness_level=completeness_level,
                fallback_executed=False,
                generation_id=generation_id,
                source_snapshot_hash=snap_hash,
                config_fingerprint=cfg_hash,
                report=None,
                entities=(),
                unsupported_fields=(),
                diagnostics=diagnostics,
                fingerprint_check_ms=fp_ms,
                coverage_check_ms=cov_ms,
                graph_traversal_ms=trav_ms,
                cold_fallback_ms=0.0,
                total_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            )

        # Execute authoritative cold fallback (NEVER reported as indexed reconstruction!)
        t_cold0 = time.perf_counter()
        prov = self._fallback_provider_factory() if self._fallback_provider_factory else None
        if overlay_buffers:
            all_files = self._discoverer.discover_workspace_files(root, overlay_buffers=overlay_buffers)
            bufs, _ = _capture_immutable_buffers(root, all_files, overlay_buffers)
            from tempfile import TemporaryDirectory
            with TemporaryDirectory(prefix="pi_reconstruct_fallback_") as tmp_dir:
                aroot = _materialize_overlay_workspace(root, bufs, Path(tmp_dir))
                _, cold_rep, cold_ents = _execute_production_query(aroot, q_spec, code_provider=prov)
        else:
            _, cold_rep, cold_ents = _execute_production_query(root, q_spec, code_provider=prov)
        cold_ms = round((time.perf_counter() - t_cold0) * 1000.0, 3)

        return IndexedReconstructionResult(
            status=ReconstructionStatus.COLD_FALLBACK.value,
            reason=f"COLD_FALLBACK_AFTER:{status}:{reason}",
            reconstructed_from="COLD_FALLBACK",
            completeness_level=completeness_level,
            fallback_executed=True,
            generation_id=generation_id,
            source_snapshot_hash=snap_hash,
            config_fingerprint=cfg_hash,
            report=cold_rep,
            entities=tuple(cold_ents),
            unsupported_fields=(),
            diagnostics=(*diagnostics, f"fallback_trigger={status}:{reason}"),
            fingerprint_check_ms=fp_ms,
            coverage_check_ms=cov_ms,
            graph_traversal_ms=trav_ms,
            cold_fallback_ms=cold_ms,
            total_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )


# ---------------------------------------------------------------------------
# Independent Reconstruction Parity Comparator
# ---------------------------------------------------------------------------


class ReconstructionParityComparator:
    """Compares genuine relational indexed reconstruction vs fresh authoritative cold execution."""

    def __init__(self, store: SemanticIndexStore) -> None:
        self.store = store

    def compare(
        self,
        workspace_root: Path | str,
        query: ShadowQuerySpec,
        *,
        overlay_buffers: Optional[Mapping[str, str | bytes]] = None,
        generated_paths: Sequence[str] = (),
        config: Optional[ConfigFingerprint] = None,
        allow_non_git_walk: bool = False,
        pinned_generation_id: Optional[str] = None,
        reject_vacuous_empty: bool = True,
    ) -> ReconstructionParityReport:
        """Independently run fresh cold engine and indexed reconstruction (fallback disabled), then compare."""
        root = Path(workspace_root).resolve()

        # 1. Independent fresh cold run
        t_cold0 = time.perf_counter()
        frozen_overlays = _normalize_overlay_copy(overlay_buffers)
        if frozen_overlays:
            all_files = _ShadowFileDiscoverer().discover_workspace_files(
                root, overlay_buffers=frozen_overlays, generated_paths=generated_paths
            )
            bufs, _ = _capture_immutable_buffers(root, all_files, frozen_overlays)
            from tempfile import TemporaryDirectory
            with TemporaryDirectory(prefix="pi_recon_cold_") as tmp_dir:
                aroot = _materialize_overlay_workspace(root, bufs, Path(tmp_dir))
                _cold_prov, cold_report, cold_entities = _execute_production_query(aroot, query)
        else:
            _cold_prov, cold_report, cold_entities = _execute_production_query(root, query)
        cold_ms = round((time.perf_counter() - t_cold0) * 1000.0, 3)

        # 2. Independent relational reconstruction (allow_cold_fallback=False so rejection cannot masquerade!)
        engine = IndexedQueryReconstructionEngine(self.store, allow_cold_fallback=False)
        rec = engine.reconstruct(
            root,
            query,
            overlay_buffers=frozen_overlays,
            generated_paths=generated_paths,
            config=config,
            allow_non_git_walk=allow_non_git_walk,
            pinned_generation_id=pinned_generation_id,
        )

        t_cmp0 = time.perf_counter()
        if rec.status != ReconstructionStatus.RECONSTRUCTED.value or rec.report is None:
            cmp_ms = round((time.perf_counter() - t_cmp0) * 1000.0, 3)
            return ReconstructionParityReport(
                parity_status=rec.status,
                is_genuine_reconstruction_pass=False,
                query_key=query.canonical_key(),
                generation_id=rec.generation_id,
                completeness_level=rec.completeness_level,
                reconstruction=rec,
                cold_ms=cold_ms,
                compare_ms=cmp_ms,
                summary=f"{rec.status}: {rec.reason}",
            )

        if rec.reconstructed_from != "RELATIONAL_GRAPH" or rec.fallback_executed:
            cmp_ms = round((time.perf_counter() - t_cmp0) * 1000.0, 3)
            return ReconstructionParityReport(
                parity_status="COLD_FALLBACK_NOT_COUNTED",
                is_genuine_reconstruction_pass=False,
                query_key=query.canonical_key(),
                generation_id=rec.generation_id,
                completeness_level=rec.completeness_level,
                reconstruction=rec,
                cold_ms=cold_ms,
                compare_ms=cmp_ms,
                summary="Fallback/replay is never counted as indexed reconstruction parity pass",
            )

        # Guard against vacuous comparison when cold has graph/entities and indexed is empty
        if reject_vacuous_empty and not cold_report.graph_edges and not cold_entities:
            cmp_ms = round((time.perf_counter() - t_cmp0) * 1000.0, 3)
            return ReconstructionParityReport(
                parity_status="VACUOUS_REJECTED",
                is_genuine_reconstruction_pass=False,
                query_key=query.canonical_key(),
                generation_id=rec.generation_id,
                completeness_level=rec.completeness_level,
                reconstruction=rec,
                cold_ms=cold_ms,
                compare_ms=cmp_ms,
                summary="Vacuous empty cold & indexed graph rejected",
            )

        idx_rep = rec.report
        missing_entities: list[str] = []
        extra_entities: list[str] = []
        entity_mismatches: list[str] = []
        missing_edges: list[str] = []
        extra_edges: list[str] = []
        edge_mismatches: list[str] = []
        impacted_code_diffs: list[str] = []
        metadata_diffs: list[str] = []

        # Compare reconstructed edges 1:1 against cold_report.graph_edges
        cold_edges = {
            (d["source"], d["target"], d["relationship"]): _normalize_edge_dict_for_compare(d)
            for d in cold_report.graph_edges
        }
        idx_edges = {
            (d["source"], d["target"], d["relationship"]): _normalize_edge_dict_for_compare(d)
            for d in idx_rep.graph_edges
        }
        for ek in sorted(set(cold_edges.keys()) - set(idx_edges.keys())):
            missing_edges.append(f"{ek[0]}->{ek[1]}[{ek[2]}]")
        for ek in sorted(set(idx_edges.keys()) - set(cold_edges.keys())):
            extra_edges.append(f"{ek[0]}->{ek[1]}[{ek[2]}]")
        for ek in sorted(set(cold_edges.keys()) & set(idx_edges.keys())):
            if json.dumps(cold_edges[ek], sort_keys=True) != json.dumps(idx_edges[ek], sort_keys=True):
                edge_mismatches.append(
                    f"{ek[0]}->{ek[1]}[{ek[2]}]: cold={json.dumps(cold_edges[ek], sort_keys=True)} indexed={json.dumps(idx_edges[ek], sort_keys=True)}"
                )

        # Compare core entity attributes & IDs
        cold_ent_map = {e.id: e.to_dict() for e in cold_entities}
        idx_ent_map = {e.id: e.to_dict() for e in rec.entities}
        for eid in sorted(set(cold_ent_map.keys()) - set(idx_ent_map.keys())):
            missing_entities.append(eid)
        for eid in sorted(set(idx_ent_map.keys()) - set(cold_ent_map.keys())):
            extra_entities.append(eid)
        for eid in sorted(set(cold_ent_map.keys()) & set(idx_ent_map.keys())):
            ce = cold_ent_map[eid]
            ie = idx_ent_map[eid]
            # Core semantic attributes must agree cleanly
            c_core = {
                "id": ce["id"],
                "entity_type": ce["entity_type"],
                "path": ce["path"],
                "confidence": round(float(ce["confidence"]), 6),
                "tier": ce["tier"],
                "severity": ce["severity"],
                "resolution_evidence": ce["resolution_evidence"],
            }
            i_core = {
                "id": ie["id"],
                "entity_type": ie["entity_type"],
                "path": ie["path"],
                "confidence": round(float(ie["confidence"]), 6),
                "tier": ie["tier"],
                "severity": ie["severity"],
                "resolution_evidence": ie["resolution_evidence"],
            }
            if json.dumps(c_core, sort_keys=True) != json.dumps(i_core, sort_keys=True):
                entity_mismatches.append(
                    f"{eid}: cold={json.dumps(c_core, sort_keys=True)} indexed={json.dumps(i_core, sort_keys=True)}"
                )

        # Compare supported impacted_code buckets
        for bucket in ("symbols_analyzed", "direct_callers", "tests_affected", "invariant_tests"):
            c_val = list(cold_report.impacted_code.get(bucket, []))
            i_val = list(idx_rep.impacted_code.get(bucket, []))
            if c_val != i_val:
                impacted_code_diffs.append(f"{bucket}: cold={c_val} indexed={i_val}")
        # Heuristic candidates: compare exact list unless exact phrasing flagged unsupported, then verify canonical caller IDs match
        c_heur = list(cold_report.impacted_code.get("heuristic_candidates", []))
        i_heur = list(idx_rep.impacted_code.get("heuristic_candidates", []))
        if c_heur != i_heur:
            c_ids = sorted(x.split(" (", 1)[0] for x in c_heur)
            i_ids = sorted(x.split(" (", 1)[0] for x in i_heur)
            if c_ids != i_ids:
                impacted_code_diffs.append(f"heuristic_candidates_ids: cold={c_ids} indexed={i_ids}")

        # Report-level core metadata parity
        for label, c_val, i_val in (
            ("answerability", cold_report.answerability, idx_rep.answerability),
            ("is_partial", cold_report.is_partial, idx_rep.is_partial),
            ("truncated", cold_report.truncated, idx_rep.truncated),
            ("risk_score", round(float(cold_report.risk_score), 6), round(float(idx_rep.risk_score), 6)),
            ("risk_level", cold_report.risk_level, idx_rep.risk_level),
            ("resolution_distribution", cold_report.resolution_distribution, idx_rep.resolution_distribution),
        ):
            if json.dumps(c_val, sort_keys=True) != json.dumps(i_val, sort_keys=True):
                metadata_diffs.append(
                    f"{label}: cold={json.dumps(c_val, sort_keys=True)} indexed={json.dumps(i_val, sort_keys=True)}"
                )

        cmp_ms = round((time.perf_counter() - t_cmp0) * 1000.0, 3)
        is_pass = not any(
            (
                missing_entities,
                extra_entities,
                entity_mismatches,
                missing_edges,
                extra_edges,
                edge_mismatches,
                impacted_code_diffs,
                metadata_diffs,
            )
        )
        return ReconstructionParityReport(
            parity_status="PASS" if is_pass else "FAIL",
            is_genuine_reconstruction_pass=is_pass,
            query_key=query.canonical_key(),
            generation_id=rec.generation_id,
            completeness_level=rec.completeness_level,
            reconstruction=rec,
            cold_ms=cold_ms,
            compare_ms=cmp_ms,
            missing_entities=tuple(missing_entities),
            extra_entities=tuple(extra_entities),
            entity_mismatches=tuple(entity_mismatches),
            missing_edges=tuple(missing_edges),
            extra_edges=tuple(extra_edges),
            edge_mismatches=tuple(edge_mismatches),
            impacted_code_diffs=tuple(impacted_code_diffs),
            metadata_diffs=tuple(metadata_diffs),
            unsupported_fields=rec.unsupported_fields,
            summary="PASS" if is_pass else (
                f"FAIL: ents=({len(missing_entities)}/{len(extra_entities)}/{len(entity_mismatches)}) "
                f"edges=({len(missing_edges)}/{len(extra_edges)}/{len(edge_mismatches)}) "
                f"code={len(impacted_code_diffs)} meta={len(metadata_diffs)}"
            ),
        )
