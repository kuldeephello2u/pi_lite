"""fingerprint.py: Deterministic source snapshot & configuration fingerprinting (Phase 12B.1).

Guarantees:
1. Generation identity is derived from source tree content (`HEAD^{tree}`), working-tree dirty state,
   editor overlays, generated artifacts, and compiler/build config — NEVER from Git commit SHA alone.
2. Identical effective inputs yield identical `generation_id` digests.
3. Unknown VCS state, unreadable overlay/config inputs, or missing dependency metadata fail closed
   via `FingerprintUnavailableError` (conservative cache rejection).
4. Defines the clean interface boundary for Phase 12B.2 incremental invalidation without implementing
   incremental rebuilds in Phase 12B.1.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
import hashlib
import json
import logging
import os
from pathlib import Path
import subprocess
from typing import Any, Mapping, Optional, Sequence

from .errors import FingerprintUnavailableError
from .schema import SEMANTIC_INDEX_SCHEMA_VERSION

logger = logging.getLogger("pi_lite.semantic_index.fingerprint")

DEFAULT_CONFIG_FILES: tuple[str, ...] = (
    "pyproject.toml",
    "tsconfig.json",
    "package.json",
    "Cargo.toml",
    "go.mod",
    "composer.json",
    "pubspec.yaml",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "CMakeLists.txt",
)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


@dataclass(frozen=True)
class ConfigFingerprint:
    """Canonical build, compiler, and adapter configuration identity."""

    engine_version: str = "1.0.0"
    adapter_versions: tuple[tuple[str, str], ...] = ()
    build_flags: tuple[str, ...] = ()
    feature_flags: tuple[str, ...] = ()
    compiler_macros: tuple[tuple[str, str], ...] = ()
    manifest_config_hashes: tuple[tuple[str, str], ...] = ()
    extra: tuple[tuple[str, str], ...] = ()
    is_valid: bool = True
    invalid_reason: Optional[str] = None

    def digest(self) -> str:
        """Compute deterministic SHA-256 digest of configuration inputs; fails closed if invalid."""
        if not self.is_valid:
            raise FingerprintUnavailableError(
                f"Cannot compute config fingerprint in invalid/unknown state: {self.invalid_reason}"
            )
        payload = {
            "engine_version": self.engine_version,
            "adapter_versions": list(sorted(self.adapter_versions)),
            "build_flags": list(sorted(set(self.build_flags))),
            "feature_flags": list(sorted(set(self.feature_flags))),
            "compiler_macros": list(sorted(self.compiler_macros)),
            "manifest_config_hashes": list(sorted(self.manifest_config_hashes)),
            "extra": list(sorted(self.extra)),
        }
        canonical = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        return _sha256_bytes(canonical)


@dataclass(frozen=True)
class SourceSnapshot:
    """Canonical representation of committed tree + staging index + working-tree diff + overlays + generated outputs."""

    workspace_root: str
    source_mode: str  # "git_tree" | "filesystem_walk" | "unknown"
    git_tree_hash: Optional[str] = None
    git_index_hash: Optional[str] = None
    working_tree_entries: tuple[tuple[str, str, str], ...] = ()  # (rel_path_or_rename, status, content_sha256)
    editor_overlay_entries: tuple[tuple[str, str], ...] = ()  # (rel_path, buffer_sha256)
    generated_file_entries: tuple[tuple[str, str], ...] = ()  # (rel_path, content_sha256)
    is_ephemeral: bool = False
    is_valid: bool = True
    invalid_reason: Optional[str] = None

    def digest(self) -> str:
        """Compute deterministic SHA-256 digest of source snapshot; fails closed if invalid."""
        if not self.is_valid:
            raise FingerprintUnavailableError(
                f"Cannot compute source snapshot digest in invalid/unknown state: {self.invalid_reason}"
            )
        payload = {
            "workspace_root": self.workspace_root,
            "source_mode": self.source_mode,
            "git_tree_hash": self.git_tree_hash or "",
            "git_index_hash": self.git_index_hash or "",
            "working_tree_entries": [list(x) for x in sorted(self.working_tree_entries)],
            "editor_overlay_entries": [list(x) for x in sorted(self.editor_overlay_entries)],
            "generated_file_entries": [list(x) for x in sorted(self.generated_file_entries)],
            "is_ephemeral": self.is_ephemeral,
        }
        canonical = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        return _sha256_bytes(canonical)


def _run_git(workspace: Path, args: Sequence[str], timeout_sec: float = 5.0) -> tuple[bool, bytes, str]:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(workspace),
            capture_output=True,
            timeout=timeout_sec,
            check=False,
        )
        if proc.returncode != 0:
            return False, proc.stdout, proc.stderr.decode("utf-8", errors="replace").strip()
        return True, proc.stdout, ""
    except (OSError, subprocess.SubprocessError) as e:
        return False, b"", str(e)


def capture_config_fingerprint(
    workspace_root: Path | str,
    *,
    engine_version: str = "1.0.0",
    adapter_versions: Optional[Mapping[str, str]] = None,
    build_flags: Sequence[str] = (),
    feature_flags: Sequence[str] = (),
    compiler_macros: Optional[Mapping[str, str]] = None,
    extra: Optional[Mapping[str, str]] = None,
    config_files: Sequence[str] = DEFAULT_CONFIG_FILES,
    unknown_config: bool = False,
) -> ConfigFingerprint:
    """Capture canonical configuration fingerprint for a workspace."""
    if unknown_config:
        return ConfigFingerprint(
            engine_version=engine_version,
            is_valid=False,
            invalid_reason="CONFIG_STATE_UNKNOWN",
        )

    root = Path(workspace_root).resolve()
    manifest_hashes: list[tuple[str, str]] = []
    for rel in sorted(set(config_files)):
        cfg_path = root / rel
        if cfg_path.is_file():
            try:
                manifest_hashes.append((rel, _sha256_file(cfg_path)))
            except OSError as e:
                return ConfigFingerprint(
                    engine_version=engine_version,
                    is_valid=False,
                    invalid_reason=f"CONFIG_UNREADABLE:{rel}:{e}",
                )

    return ConfigFingerprint(
        engine_version=engine_version,
        adapter_versions=tuple(sorted((adapter_versions or {}).items())),
        build_flags=tuple(sorted(set(build_flags))),
        feature_flags=tuple(sorted(set(feature_flags))),
        compiler_macros=tuple(sorted((compiler_macros or {}).items())),
        manifest_config_hashes=tuple(manifest_hashes),
        extra=tuple(sorted((extra or {}).items())),
        is_valid=True,
    )


def capture_source_snapshot(
    workspace_root: Path | str,
    *,
    overlay_buffers: Optional[Mapping[str, str | bytes]] = None,
    generated_paths: Sequence[str] = (),
    allow_non_git_walk: bool = False,
    git_timeout_sec: float = 5.0,
) -> SourceSnapshot:
    """Capture deterministic content-addressed source snapshot.

    - Uses `git rev-parse HEAD^{tree}` (NOT commit SHA) + `git status --porcelain -z -u`.
    - Fails closed (`is_valid=False`) when Git status fails or directory is non-git unless
      `allow_non_git_walk=True` is explicitly provided.
    """
    root = Path(workspace_root).resolve()
    if not root.is_dir():
        return SourceSnapshot(
            workspace_root=str(root),
            source_mode="unknown",
            is_valid=False,
            invalid_reason=f"WORKSPACE_NOT_FOUND:{root}",
        )

    overlay_entries: list[tuple[str, str]] = []
    for rel_path, content in sorted((overlay_buffers or {}).items()):
        norm_rel = Path(rel_path).as_posix().lstrip("./")
        raw = content.encode("utf-8") if isinstance(content, str) else content
        overlay_entries.append((norm_rel, _sha256_bytes(raw)))

    generated_entries: list[tuple[str, str]] = []
    for rel_path in sorted(set(generated_paths)):
        norm_rel = Path(rel_path).as_posix().lstrip("./")
        abs_gen = root / norm_rel
        if abs_gen.is_file():
            try:
                generated_entries.append((norm_rel, _sha256_file(abs_gen)))
            except OSError as e:
                return SourceSnapshot(
                    workspace_root=str(root),
                    source_mode="unknown",
                    is_valid=False,
                    invalid_reason=f"GENERATED_FILE_UNREADABLE:{norm_rel}:{e}",
                )
        else:
            generated_entries.append((norm_rel, "MISSING"))

    # Inspect Git repository tree & working-tree state
    ok_top, _, err_top = _run_git(root, ("rev-parse", "--is-inside-work-tree"), timeout_sec=git_timeout_sec)
    if ok_top:
        ok_tree, tree_out, err_tree = _run_git(root, ("rev-parse", "HEAD^{tree}"), timeout_sec=git_timeout_sec)
        if not ok_tree:
            # Unborn HEAD (empty git repo without commits) is distinct from general git error
            ok_verify, _, _ = _run_git(root, ("rev-parse", "--verify", "HEAD"), timeout_sec=git_timeout_sec)
            if ok_verify:
                return SourceSnapshot(
                    workspace_root=str(root),
                    source_mode="unknown",
                    is_valid=False,
                    invalid_reason=f"GIT_TREE_ERROR:{err_tree}",
                )
            git_tree_hash = "UNBORN_TREE"
        else:
            git_tree_hash = tree_out.decode("utf-8", errors="replace").strip()

        ok_idx, idx_out, err_idx = _run_git(root, ("ls-files", "--stage", "-z"), timeout_sec=git_timeout_sec)
        if not ok_idx:
            return SourceSnapshot(
                workspace_root=str(root),
                source_mode="unknown",
                is_valid=False,
                invalid_reason=f"GIT_INDEX_UNAVAILABLE:{err_idx}",
            )
        staged_lines = sorted(
            part.decode("utf-8", errors="replace")
            for part in idx_out.split(b"\x00")
            if part and not part.decode("utf-8", errors="replace").split("\t", 1)[-1].startswith(".pi_lite/")
        )
        git_index_hash = _sha256_bytes("\n".join(staged_lines).encode("utf-8"))

        ok_st, st_out, err_st = _run_git(root, ("status", "--porcelain", "-z", "-u"), timeout_sec=git_timeout_sec)
        if not ok_st:
            return SourceSnapshot(
                workspace_root=str(root),
                source_mode="unknown",
                is_valid=False,
                invalid_reason=f"GIT_STATUS_UNAVAILABLE:{err_st}",
            )

        wt_entries: list[tuple[str, str, str]] = []
        raw_parts = [p for p in st_out.split(b"\x00") if p]
        idx = 0
        while idx < len(raw_parts):
            entry = raw_parts[idx].decode("utf-8", errors="replace")
            if len(entry) >= 4:
                code = entry[:2]
                rel_p = entry[3:]
                orig_p: Optional[str] = None
                if ("R" in code or "C" in code) and (idx + 1) < len(raw_parts):
                    orig_p = raw_parts[idx + 1].decode("utf-8", errors="replace")
                key_path = f"{orig_p}->{rel_p}" if orig_p else rel_p

                # Skip internal index/quarantine directory
                if rel_p.startswith(".pi_lite/") or rel_p == ".pi_lite":
                    idx += 2 if ("R" in code or "C" in code) else 1
                    continue
                abs_f = root / rel_p
                if abs_f.is_symlink():
                    try:
                        wt_entries.append((key_path, code.strip() or "L", f"SYMLINK:{os.readlink(abs_f)}"))
                    except OSError as e:
                        return SourceSnapshot(
                            workspace_root=str(root),
                            source_mode="unknown",
                            is_valid=False,
                            invalid_reason=f"WORKTREE_SYMLINK_UNREADABLE:{rel_p}:{e}",
                        )
                elif code[1] == "D" or not abs_f.exists():
                    wt_entries.append((key_path, code.strip() or "D", "DELETED"))
                elif abs_f.is_file():
                    try:
                        wt_entries.append((key_path, code.strip() or "M", _sha256_file(abs_f)))
                    except OSError as e:
                        return SourceSnapshot(
                            workspace_root=str(root),
                            source_mode="unknown",
                            is_valid=False,
                            invalid_reason=f"WORKTREE_FILE_UNREADABLE:{rel_p}:{e}",
                        )
                elif abs_f.is_dir():
                    wt_entries.append((key_path, code.strip() or "DIR", "DIRECTORY"))
                if "R" in code or "C" in code:
                    idx += 1  # consume rename source path
            idx += 1

        is_eph = bool(wt_entries or overlay_entries)
        return SourceSnapshot(
            workspace_root=str(root),
            source_mode="git_tree",
            git_tree_hash=git_tree_hash,
            git_index_hash=git_index_hash,
            working_tree_entries=tuple(sorted(wt_entries)),
            editor_overlay_entries=tuple(sorted(overlay_entries)),
            generated_file_entries=tuple(sorted(generated_entries)),
            is_ephemeral=is_eph,
            is_valid=True,
        )

    if not allow_non_git_walk:
        return SourceSnapshot(
            workspace_root=str(root),
            source_mode="unknown",
            is_valid=False,
            invalid_reason=f"VCS_UNAVAILABLE:{err_top or 'NOT_A_GIT_REPO'}",
        )

    # Deterministic filesystem walk fallback (when explicitly permitted for synthetic workspaces)
    excluded = {".git", ".pi_lite", "__pycache__", "node_modules", ".venv", "venv"}
    walk_entries: list[tuple[str, str, str]] = []
    for p in sorted(root.rglob("*")):
        rel_parts = p.relative_to(root).parts
        if any(part in excluded for part in rel_parts):
            continue
        if p.is_file():
            try:
                walk_entries.append((p.relative_to(root).as_posix(), "FILE", _sha256_file(p)))
            except OSError as e:
                return SourceSnapshot(
                    workspace_root=str(root),
                    source_mode="unknown",
                    is_valid=False,
                    invalid_reason=f"FILE_UNREADABLE:{p}:{e}",
                )

    return SourceSnapshot(
        workspace_root=str(root),
        source_mode="filesystem_walk",
        git_tree_hash="NON_GIT_WALK",
        working_tree_entries=tuple(walk_entries),
        editor_overlay_entries=tuple(sorted(overlay_entries)),
        generated_file_entries=tuple(sorted(generated_entries)),
        is_ephemeral=bool(overlay_entries),
        is_valid=True,
    )


def canonical_workspace_id(workspace_root: Path | str) -> str:
    """Compute canonical workspace identifier from resolved path."""
    resolved = str(Path(workspace_root).resolve())
    return _sha256_bytes(resolved.encode("utf-8"))[:24]


def compute_generation_id(
    workspace_id: str,
    source_snapshot: SourceSnapshot,
    config_fingerprint: ConfigFingerprint,
    schema_version: str = SEMANTIC_INDEX_SCHEMA_VERSION,
) -> str:
    """Compute immutable composite generation_id.

    Fails closed if either source_snapshot or config_fingerprint is invalid/unknown.
    """
    src_digest = source_snapshot.digest()
    cfg_digest = config_fingerprint.digest()
    payload = "|".join([
        workspace_id,
        src_digest,
        cfg_digest,
        schema_version,
        "1" if source_snapshot.is_ephemeral else "0",
    ])
    return _sha256_bytes(payload.encode("utf-8"))


# ---------------------------------------------------------------------------
# Phase 12B.2 Interface Contract (Not Implemented in Phase 12B.1)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class InvalidationScope:
    """Computed dirty file closure for future Phase 12B.2 incremental rebuilds."""

    changed_paths: tuple[str, ...]
    dirty_closure_paths: tuple[str, ...]
    requires_full_rebuild: bool = False
    reason: str = "phase12b1_full_generation_only"


class IncrementalInvalidationHook(ABC):
    """Contract interface reserved for Phase 12B.2 dependency-driven incremental invalidation.

    Phase 12B.1 does NOT implement partial incremental reuse across generations; callers must
    conservatively invalidate or build a fresh generation when any fingerprint changes.
    """

    @abstractmethod
    def compute_invalidation_scope(
        self,
        base_generation_id: str,
        changed_paths: Sequence[str],
    ) -> InvalidationScope:
        """Compute affected files requiring re-analysis given a committed base generation."""

