"""invalidation.py: Cycle-safe reverse semantic dependency closure & fail-closed planning (Phase 12B.2).

Guarantees:
1. Cycle-safe deterministic BFS over typed `semantic_dependencies` AND incoming `call_edges`.
2. Expands conservatively to full rebuild (`requires_full_rebuild=True`) on any
   `DYNAMIC_AMBIGUOUS_BOUNDARY`, `is_conservative=True`, unknown dependency, or global config change.
3. Handles deletions and renames without leaving orphaned symbols or stale edges behind.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from ..impact.models import UnifiedImpactEdge
from .dependencies import SemanticDependencyKind, SourceDiffReport
from .fingerprint import IncrementalInvalidationHook, InvalidationScope
from .store import IndexedDependencyRecord, IndexedSymbolRecord, SemanticIndexStore


@dataclass(frozen=True)
class ReverseDependencyClosurePlan:
    """Complete invalidation & reuse plan derived from a base generation and source diff."""

    dirty_files: tuple[str, ...]
    transitively_invalidated_files: tuple[str, ...]
    rebuild_files: tuple[str, ...]  # dirty + transitively invalidated (minus deleted)
    reusable_files: tuple[str, ...]  # unchanged files strictly safe to carry forward
    deleted_files: tuple[str, ...]
    renamed_files: tuple[tuple[str, str], ...]
    requires_full_rebuild: bool
    cycle_detected: bool
    reason: str
    traversed_dependencies: tuple[str, ...] = ()


def _extract_edge_file(endpoint: str) -> str | None:
    if endpoint.startswith("file:"):
        return endpoint[len("file:"):]
    if endpoint.startswith("symbol:") and "@" in endpoint:
        return endpoint.rsplit("@", 1)[-1]
    return None


def compute_reverse_invalidation_closure(
    *,
    diff: SourceDiffReport,
    base_files: Sequence[str],
    current_files: Sequence[str],
    base_symbols: Sequence[IndexedSymbolRecord],
    base_dependencies: Sequence[IndexedDependencyRecord],
    base_edges: Sequence[UnifiedImpactEdge],
    require_explicit_config_scope: bool = True,
) -> ReverseDependencyClosurePlan:
    """Compute cycle-safe transitive invalidation closure over base generation artifacts."""
    base_set = set(base_files)
    curr_set = set(current_files)

    if diff.requires_full_rebuild:
        return ReverseDependencyClosurePlan(
            dirty_files=diff.all_dirty_files,
            transitively_invalidated_files=(),
            rebuild_files=tuple(sorted(curr_set)),
            reusable_files=(),
            deleted_files=diff.deleted_files,
            renamed_files=diff.renamed_files,
            requires_full_rebuild=True,
            cycle_detected=False,
            reason=diff.reason,
        )

    # Index symbols & provided target keys by owner file path
    file_to_keys: dict[str, set[str]] = {}
    symbol_to_file: dict[str, str] = {}
    for sym in base_symbols:
        symbol_to_file[sym.symbol_uid] = sym.rel_path
        keys = file_to_keys.setdefault(sym.rel_path, {sym.rel_path})
        keys.add(sym.symbol_uid)
        keys.add(f"file:{sym.rel_path}")
        if sym.container:
            keys.add(f"type:{sym.container}")
        for extra_k in sym.metadata.get("provides_targets", []):
            keys.add(str(extra_k))

    # Build reverse adjacency: dependency_target -> set of (dependent_path, dependency_kind, is_conservative)
    reverse_adj: dict[str, list[IndexedDependencyRecord]] = {}
    ambiguous_nodes: set[str] = set()
    config_dependents_map: dict[str, set[str]] = {}

    for dep in base_dependencies:
        reverse_adj.setdefault(dep.dependency_target, []).append(dep)
        if dep.dependency_kind == SemanticDependencyKind.DYNAMIC_AMBIGUOUS_BOUNDARY.value or dep.is_conservative:
            ambiguous_nodes.add(dep.dependent_path)
            if dep.dependency_target in ("*", "ambiguous:*"):
                ambiguous_nodes.add("*")
        if dep.dependency_kind == SemanticDependencyKind.CONFIGURATION_DEPENDENCY.value:
            config_dependents_map.setdefault(dep.dependency_target, set()).add(dep.dependent_path)

    # Also build reverse call-edge map so no incoming edge ever stays dangling toward dirty/deleted targets
    incoming_edge_owners: dict[str, set[str]] = {}
    for edge in base_edges:
        src_file = symbol_to_file.get(edge.source) or _extract_edge_file(edge.source)
        tgt_file = symbol_to_file.get(edge.target) or _extract_edge_file(edge.target)
        if src_file and tgt_file and src_file != tgt_file:
            incoming_edge_owners.setdefault(tgt_file, set()).add(src_file)
            if tgt_file in base_set:
                incoming_edge_owners.setdefault(edge.target, set()).add(src_file)

    # Handle project configuration file changes (e.g. composer.json, tsconfig.json)
    cfg_invalidated: set[str] = set()
    if diff.config_changed and diff.changed_config_files:
        for cfg_rel in diff.changed_config_files:
            cfg_key = f"config_file:{cfg_rel}"
            matched_deps = config_dependents_map.get(cfg_key, set()) | config_dependents_map.get(cfg_rel, set())
            if matched_deps:
                cfg_invalidated.update(matched_deps)
            elif require_explicit_config_scope:
                # Unknown config dependency mapping -> fail closed conservatively to full rebuild
                return ReverseDependencyClosurePlan(
                    dirty_files=diff.all_dirty_files,
                    transitively_invalidated_files=(),
                    rebuild_files=tuple(sorted(curr_set)),
                    reusable_files=(),
                    deleted_files=diff.deleted_files,
                    renamed_files=diff.renamed_files,
                    requires_full_rebuild=True,
                    cycle_detected=False,
                    reason=f"UNSCOPED_CONFIG_CHANGE:{cfg_rel}",
                )

    seed_dirty = set(diff.all_dirty_files) | set(diff.deleted_files) | cfg_invalidated
    for old_p, new_p in diff.renamed_files:
        seed_dirty.add(old_p)
        seed_dirty.add(new_p)

    # Initial queue of target keys whose dependents must be invalidated
    queue: deque[str] = deque()
    seen_keys: set[str] = set()
    invalidated_all: set[str] = set(seed_dirty)
    traversed_edges: list[str] = []
    cycle_detected = False

    def _enqueue_file(fpath: str) -> None:
        for k in file_to_keys.get(fpath, {fpath, f"file:{fpath}"}):
            if k not in seen_keys:
                seen_keys.add(k)
                queue.append(k)
        # Also include file path itself & generated key alias
        for alias in (fpath, f"generated:{fpath}", f"file:{fpath}"):
            if alias not in seen_keys:
                seen_keys.add(alias)
                queue.append(alias)

    for df in sorted(seed_dirty):
        _enqueue_file(df)
    for cfg_rel in diff.changed_config_files:
        for alias in (cfg_rel, f"config_file:{cfg_rel}"):
            if alias not in seen_keys:
                seen_keys.add(alias)
                queue.append(alias)

    # Check if workspace contains global wildcard ambiguous boundary when anything is dirty
    if "*" in ambiguous_nodes and seed_dirty:
        return ReverseDependencyClosurePlan(
            dirty_files=diff.all_dirty_files,
            transitively_invalidated_files=(),
            rebuild_files=tuple(sorted(curr_set)),
            reusable_files=(),
            deleted_files=diff.deleted_files,
            renamed_files=diff.renamed_files,
            requires_full_rebuild=True,
            cycle_detected=False,
            reason="AMBIGUOUS_WILDCARD_BOUNDARY_CONSERVATIVE_REBUILD",
        )

    while queue:
        key = queue.popleft()

        # 1. Explicit typed semantic dependencies referencing `key`
        for dep in reverse_adj.get(key, ()):
            dep_path = dep.dependent_path
            traversed_edges.append(f"{dep_path} -[{dep.dependency_kind}]-> {key}")
            if dep.dependency_kind == SemanticDependencyKind.DYNAMIC_AMBIGUOUS_BOUNDARY.value or dep.is_conservative:
                # Ambiguous boundary affected -> fail closed to conservative full rebuild
                return ReverseDependencyClosurePlan(
                    dirty_files=diff.all_dirty_files,
                    transitively_invalidated_files=(),
                    rebuild_files=tuple(sorted(curr_set)),
                    reusable_files=(),
                    deleted_files=diff.deleted_files,
                    renamed_files=diff.renamed_files,
                    requires_full_rebuild=True,
                    cycle_detected=cycle_detected,
                    reason=f"DYNAMIC_AMBIGUOUS_BOUNDARY_AFFECTED:{dep_path}->{key}",
                    traversed_dependencies=tuple(sorted(set(traversed_edges))),
                )
            if dep_path in invalidated_all:
                if dep_path in seed_dirty or len(traversed_edges) > 1:
                    cycle_detected = True
                continue
            invalidated_all.add(dep_path)
            _enqueue_file(dep_path)

        # 2. Implicit call-edge owners referencing `key` directly
        for owner_path in sorted(incoming_edge_owners.get(key, ())):
            if owner_path not in invalidated_all:
                traversed_edges.append(f"{owner_path} -[CALL_EDGE_REVERSE]-> {key}")
                invalidated_all.add(owner_path)
                _enqueue_file(owner_path)

    # Also verify that if any ambiguous_nodes were themselves directly dirty (not via dependency target), expand safely
    if any(p in ambiguous_nodes for p in invalidated_all):
        return ReverseDependencyClosurePlan(
            dirty_files=diff.all_dirty_files,
            transitively_invalidated_files=(),
            rebuild_files=tuple(sorted(curr_set)),
            reusable_files=(),
            deleted_files=diff.deleted_files,
            renamed_files=diff.renamed_files,
            requires_full_rebuild=True,
            cycle_detected=cycle_detected,
            reason="AMBIGUOUS_FILE_IN_DIRTY_CLOSURE",
            traversed_dependencies=tuple(sorted(set(traversed_edges))),
        )

    rebuild_files = sorted(f for f in invalidated_all if f in curr_set)
    reusable_files = sorted(f for f in (curr_set & base_set) if f not in invalidated_all and f not in diff.deleted_files)
    transitively_inv = sorted(f for f in rebuild_files if f not in set(diff.all_dirty_files))

    return ReverseDependencyClosurePlan(
        dirty_files=diff.all_dirty_files,
        transitively_invalidated_files=tuple(transitively_inv),
        rebuild_files=tuple(rebuild_files),
        reusable_files=tuple(reusable_files),
        deleted_files=diff.deleted_files,
        renamed_files=diff.renamed_files,
        requires_full_rebuild=False,
        cycle_detected=cycle_detected,
        reason="INCREMENTAL_CLOSURE_COMPUTED",
        traversed_dependencies=tuple(sorted(set(traversed_edges))),
    )


class Phase12B2InvalidationEngine(IncrementalInvalidationHook):
    """Concrete Phase 12B.2 implementation of `IncrementalInvalidationHook` backed by SemanticIndexStore."""

    def __init__(self, store: SemanticIndexStore, workspace_id: str) -> None:
        self.store = store
        self.workspace_id = workspace_id

    def compute_invalidation_scope(
        self,
        base_generation_id: str,
        changed_paths: Sequence[str],
    ) -> InvalidationScope:
        with self.store.open_pinned_read_session(
            self.workspace_id,
            pinned_generation_id=base_generation_id,
        ) as reader:
            base_files = [f.rel_path for f in reader.get_files()]
            base_syms = reader.get_symbols()
            base_deps = reader.get_dependencies()
            base_edges = reader.get_edges()

        synthetic_diff = SourceDiffReport(
            modified_files=tuple(sorted(set(changed_paths))),
        )
        plan = compute_reverse_invalidation_closure(
            diff=synthetic_diff,
            base_files=base_files,
            current_files=base_files,
            base_symbols=base_syms,
            base_dependencies=base_deps,
            base_edges=base_edges,
        )
        return InvalidationScope(
            changed_paths=tuple(sorted(set(changed_paths))),
            dirty_closure_paths=plan.rebuild_files,
            requires_full_rebuild=plan.requires_full_rebuild,
            reason=plan.reason,
        )

