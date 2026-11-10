"""dependencies.py: Typed semantic dependency model & deterministic dirty-source diffing (Phase 12B.2).

Guarantees:
1. Content-hash-driven dirty-source comparison across tracked, staged, untracked, deleted,
   renamed, overlay-buffered, and generated files — NEVER relying on file mtime or Git HEAD alone.
2. Conservative fail-closed invalidation when snapshot or configuration state is unknown.
3. Explicit separation of global build configuration diffs from per-file source mutations.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import hashlib
import os
from pathlib import Path
from typing import Mapping, Optional, Sequence

from .fingerprint import ConfigFingerprint, SourceSnapshot


class SemanticDependencyKind(str, Enum):
    """Supported semantic dependency relationships tracked for reverse invalidation."""

    MODULE_IMPORT = "MODULE_IMPORT"
    BARREL_REEXPORT = "BARREL_REEXPORT"
    TYPE_INHERITANCE = "TYPE_INHERITANCE"
    TRAIT_MIXIN_COMPOSITION = "TRAIT_MIXIN_COMPOSITION"
    MACRO_PREPROCESSOR = "MACRO_PREPROCESSOR"
    CONFIGURATION_DEPENDENCY = "CONFIGURATION_DEPENDENCY"
    GENERATED_SOURCE_DEPENDENCY = "GENERATED_SOURCE_DEPENDENCY"
    DYNAMIC_AMBIGUOUS_BOUNDARY = "DYNAMIC_AMBIGUOUS_BOUNDARY"


@dataclass(frozen=True)
class SourceDiffReport:
    """Deterministic delta between an indexed base generation and current workspace state."""

    added_files: tuple[str, ...] = ()
    modified_files: tuple[str, ...] = ()
    deleted_files: tuple[str, ...] = ()
    renamed_files: tuple[tuple[str, str], ...] = ()  # (old_path, new_path)
    dirty_overlays: tuple[str, ...] = ()
    dirty_generated_files: tuple[str, ...] = ()
    config_changed: bool = False
    changed_config_files: tuple[str, ...] = ()
    global_config_flags_changed: bool = False
    requires_full_rebuild: bool = False
    reason: str = "OK"

    @property
    def all_dirty_files(self) -> tuple[str, ...]:
        """Sorted union of added, modified, overlay-edited, renamed targets, and generated files."""
        dirty: set[str] = (
            set(self.added_files)
            | set(self.modified_files)
            | set(self.dirty_overlays)
            | set(self.dirty_generated_files)
        )
        for old_p, new_p in self.renamed_files:
            dirty.add(new_p)
        return tuple(sorted(dirty))


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file_safe(path: Path) -> Optional[str]:
    try:
        if path.is_symlink():
            return _sha256_bytes(f"SYMLINK:{os.readlink(path)}".encode("utf-8"))
        h = hashlib.sha256()
        with open(path, "rb") as f:
            while True:
                chunk = f.read(65536)
                if not chunk:
                    break
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def compute_effective_file_hashes(
    workspace_root: Path | str,
    rel_paths: Sequence[str],
    *,
    overlay_buffers: Optional[Mapping[str, str | bytes]] = None,
) -> tuple[dict[str, str], Optional[str]]:
    """Compute effective content SHA-256 map (editor overlay overrides disk content).

    Returns `(hashes_map, error_reason)`. If any listed file cannot be read, returns an error
    so callers fail closed rather than assuming the file is unchanged.
    """
    root = Path(workspace_root).resolve()
    overlays: dict[str, bytes] = {}
    for k, v in (overlay_buffers or {}).items():
        norm_k = Path(k).as_posix().lstrip("./")
        overlays[norm_k] = v.encode("utf-8") if isinstance(v, str) else v

    result: dict[str, str] = {}
    all_paths = sorted({Path(p).as_posix().lstrip("./") for p in rel_paths})
    for rel in all_paths:
        if rel in overlays:
            result[rel] = _sha256_bytes(overlays[rel])
            continue
        abs_p = root / rel
        if not abs_p.exists() and not abs_p.is_symlink():
            continue
        digest = _sha256_file_safe(abs_p)
        if digest is None:
            return {}, f"UNREADABLE_SOURCE_FILE:{rel}"
        result[rel] = digest
    return result, None


def compute_source_diff(
    *,
    base_file_hashes: Mapping[str, str],
    current_file_hashes: Mapping[str, str],
    current_snapshot: SourceSnapshot,
    base_config_fingerprint_hash: str,
    current_config: ConfigFingerprint,
    base_config: Optional[ConfigFingerprint] = None,
    generated_paths: Sequence[str] = (),
) -> SourceDiffReport:
    """Compare base indexed file hashes & config against current effective workspace state.

    Fails closed (`requires_full_rebuild=True`) whenever snapshot/config state is invalid or
    when non-file-scoped compiler/feature configuration changes occur.
    """
    if not current_snapshot.is_valid:
        return SourceDiffReport(
            requires_full_rebuild=True,
            reason=f"UNKNOWN_SOURCE_SNAPSHOT:{current_snapshot.invalid_reason}",
        )
    if not current_config.is_valid:
        return SourceDiffReport(
            config_changed=True,
            global_config_flags_changed=True,
            requires_full_rebuild=True,
            reason=f"UNKNOWN_CONFIG_FINGERPRINT:{current_config.invalid_reason}",
        )

    base_paths = set(base_file_hashes.keys())
    curr_paths = set(current_file_hashes.keys())

    # Detect explicit renames recorded by git status -z (`old_path->new_path`)
    explicit_renames: list[tuple[str, str]] = []
    for entry_path, code, _digest in current_snapshot.working_tree_entries:
        if ("R" in code or "C" in code) and "->" in entry_path:
            old_p, new_p = entry_path.split("->", 1)
            explicit_renames.append((old_p, new_p))

    overlay_paths = {p for p, _ in current_snapshot.editor_overlay_entries}
    gen_set = {Path(p).as_posix().lstrip("./") for p in generated_paths} | {
        p for p, _ in current_snapshot.generated_file_entries
    }

    added = sorted(p for p in (curr_paths - base_paths))
    deleted = sorted(p for p in (base_paths - curr_paths))
    modified = sorted(
        p for p in (base_paths & curr_paths) if base_file_hashes[p] != current_file_hashes[p]
    )

    # Heuristic content-matched rename pairing for non-staged/non-git moves:
    # if a deleted path and an added path carry the exact same content hash (unique match)
    rename_old_seen = {o for o, _ in explicit_renames}
    rename_new_seen = {n for _, n in explicit_renames}
    if deleted and added:
        deleted_by_hash: dict[str, list[str]] = {}
        for d in deleted:
            if d not in rename_old_seen:
                deleted_by_hash.setdefault(base_file_hashes[d], []).append(d)
        added_by_hash: dict[str, list[str]] = {}
        for a in added:
            if a not in rename_new_seen:
                added_by_hash.setdefault(current_file_hashes[a], []).append(a)
        for h, d_list in deleted_by_hash.items():
            a_list = added_by_hash.get(h, [])
            if len(d_list) == 1 and len(a_list) == 1:
                explicit_renames.append((d_list[0], a_list[0]))

    dirty_overlays = sorted(p for p in overlay_paths if (p in added or p in modified or p not in base_paths or base_file_hashes.get(p) != current_file_hashes.get(p)))
    dirty_gen = sorted(p for p in gen_set if (p in added or p in modified or p in deleted))

    curr_cfg_hash = current_config.digest()
    config_changed = curr_cfg_hash != base_config_fingerprint_hash
    changed_cfg_files: list[str] = []
    global_cfg_changed = False

    if config_changed:
        if base_config is None or not base_config.is_valid:
            # Without previous structured ConfigFingerprint we cannot scope config delta safely -> fail closed
            global_cfg_changed = True
        else:
            if (
                base_config.engine_version != current_config.engine_version
                or sorted(base_config.adapter_versions) != sorted(current_config.adapter_versions)
                or sorted(base_config.build_flags) != sorted(current_config.build_flags)
                or sorted(base_config.feature_flags) != sorted(current_config.feature_flags)
                or sorted(base_config.compiler_macros) != sorted(current_config.compiler_macros)
                or sorted(base_config.extra) != sorted(current_config.extra)
            ):
                global_cfg_changed = True

            b_manifests = dict(base_config.manifest_config_hashes)
            c_manifests = dict(current_config.manifest_config_hashes)
            all_cfg_keys = sorted(set(b_manifests.keys()) | set(c_manifests.keys()))
            for k in all_cfg_keys:
                if b_manifests.get(k) != c_manifests.get(k):
                    changed_cfg_files.append(k)

    if global_cfg_changed:
        return SourceDiffReport(
            added_files=tuple(added),
            modified_files=tuple(modified),
            deleted_files=tuple(deleted),
            renamed_files=tuple(sorted(set(explicit_renames))),
            dirty_overlays=tuple(dirty_overlays),
            dirty_generated_files=tuple(dirty_gen),
            config_changed=True,
            changed_config_files=tuple(changed_cfg_files),
            global_config_flags_changed=True,
            requires_full_rebuild=True,
            reason="GLOBAL_CONFIG_OR_FLAG_CHANGE",
        )

    return SourceDiffReport(
        added_files=tuple(added),
        modified_files=tuple(modified),
        deleted_files=tuple(deleted),
        renamed_files=tuple(sorted(set(explicit_renames))),
        dirty_overlays=tuple(dirty_overlays),
        dirty_generated_files=tuple(dirty_gen),
        config_changed=config_changed,
        changed_config_files=tuple(changed_cfg_files),
        global_config_flags_changed=False,
        requires_full_rebuild=False,
        reason="OK",
    )

