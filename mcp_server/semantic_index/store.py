"""store.py: Transactional Writer, Lifecycle State Machine, Pinned Reader, and Prototype Store (Phase 12B.1).

Strictly isolated from CBM SQLite databases and disconnected from production impact read routing.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import fcntl
import hashlib
import json
import logging
import os
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any, Callable, Generator, Iterable, Mapping, Optional, Sequence
import uuid

from ..impact.models import (
    ConfidenceTier,
    ImpactSeverity,
    ImpactedEntity,
    ResolutionEvidence,
    UnifiedImpactEdge,
)
from .errors import (
    GenerationConflictError,
    GenerationIntegrityError,
    GenerationNotFoundError,
    GenerationPinnedError,
    GenerationStateError,
    IndexCorruptionError,
    SchemaMismatchError,
    SemanticIndexError,
    WriterBusyError,
)
from .fingerprint import (
    ConfigFingerprint,
    SourceSnapshot,
    canonical_workspace_id,
    capture_config_fingerprint,
    capture_source_snapshot,
    compute_generation_id,
)
from .quarantine import (
    QuarantineRecord,
    RecoveryReport,
    quarantine_database,
    recover_incomplete_building_generations,
    verify_schema_and_integrity,
)
from .schema import (
    SEMANTIC_INDEX_SCHEMA_VERSION,
    apply_sqlite_pragmas,
    create_schema,
)

logger = logging.getLogger("pi_lite.semantic_index.store")

_UNSET = object()


class GenerationState(str, Enum):
    """Canonical lifecycle states for an isolated semantic index generation."""

    BUILDING = "BUILDING"
    VALIDATED = "VALIDATED"
    ACTIVE = "ACTIVE"
    RETIRED = "RETIRED"
    INVALID = "INVALID"
    QUARANTINED = "QUARANTINED"


ALLOWED_STATE_TRANSITIONS: dict[GenerationState, set[GenerationState]] = {
    GenerationState.BUILDING: {GenerationState.VALIDATED, GenerationState.INVALID, GenerationState.QUARANTINED},
    GenerationState.VALIDATED: {GenerationState.ACTIVE, GenerationState.INVALID, GenerationState.QUARANTINED},
    GenerationState.ACTIVE: {GenerationState.RETIRED, GenerationState.INVALID, GenerationState.QUARANTINED},
    GenerationState.RETIRED: {GenerationState.INVALID, GenerationState.QUARANTINED},
    GenerationState.INVALID: {GenerationState.QUARANTINED},
    GenerationState.QUARANTINED: set(),
}


def assert_legal_transition(current: GenerationState | str, target: GenerationState | str) -> None:
    """Enforce legal state transitions in the generation lifecycle state machine."""
    cur_s = GenerationState(current)
    tgt_s = GenerationState(target)
    if tgt_s not in ALLOWED_STATE_TRANSITIONS[cur_s]:
        raise GenerationStateError(f"Illegal generation state transition: {cur_s.value} -> {tgt_s.value}")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


# ---------------------------------------------------------------------------
# In-process + Cross-process Reader Pin Leases
# ---------------------------------------------------------------------------

_PROCESS_PIN_LOCK = threading.Lock()
_PROCESS_PIN_COUNTS: dict[tuple[str, str], int] = {}


class GenerationPinLease:
    """Cross-thread and cross-process shared reader pin on a generation_id."""

    def __init__(self, leases_dir: Path, generation_id: str) -> None:
        self.leases_dir = Path(leases_dir).resolve()
        self.generation_id = generation_id
        self.lock_path = self.leases_dir / f"{generation_id}.pin.lock"
        self._key = (str(self.leases_dir), generation_id)
        self._fd: Optional[int] = None
        self._acquired = False

    def acquire(self) -> bool:
        """Acquire shared reader pin (process refcount + OS shared flock)."""
        self.leases_dir.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(str(self.lock_path), os.O_CREAT | os.O_RDWR, 0o644)
        except OSError:
            return False

        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except (OSError, BlockingIOError):
            os.close(fd)
            return False

        self._fd = fd
        with _PROCESS_PIN_LOCK:
            _PROCESS_PIN_COUNTS[self._key] = _PROCESS_PIN_COUNTS.get(self._key, 0) + 1
        self._acquired = True
        return True

    def release(self) -> None:
        if not self._acquired and self._fd is None:
            return
        if self._acquired:
            with _PROCESS_PIN_LOCK:
                cur = _PROCESS_PIN_COUNTS.get(self._key, 0)
                if cur <= 1:
                    _PROCESS_PIN_COUNTS.pop(self._key, None)
                else:
                    _PROCESS_PIN_COUNTS[self._key] = cur - 1
            self._acquired = False
        if self._fd is not None:
            try:
                fcntl.flock(self._fd, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None

    def __enter__(self) -> GenerationPinLease:
        if not self.acquire():
            raise GenerationPinnedError(f"Failed acquiring reader pin lease on generation {self.generation_id}")
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.release()


def is_generation_pinned(leases_dir: Path, generation_id: str) -> bool:
    """Return True if any active thread or process holds a reader pin on `generation_id`."""
    l_dir = Path(leases_dir).resolve()
    key = (str(l_dir), generation_id)
    with _PROCESS_PIN_LOCK:
        if _PROCESS_PIN_COUNTS.get(key, 0) > 0:
            return True

    lock_path = l_dir / f"{generation_id}.pin.lock"
    if not lock_path.exists():
        return False

    try:
        fd = os.open(str(lock_path), os.O_RDWR)
    except OSError:
        return False

    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    except (OSError, BlockingIOError):
        return True
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def has_any_active_pin(leases_dir: Path) -> bool:
    """Return True if any generation in `leases_dir` currently holds an active reader pin."""
    l_dir = Path(leases_dir).resolve()
    with _PROCESS_PIN_LOCK:
        for (ldir_key, _gid), cnt in _PROCESS_PIN_COUNTS.items():
            if ldir_key == str(l_dir) and cnt > 0:
                return True
    if not l_dir.is_dir():
        return False
    for p in l_dir.glob("*.pin.lock"):
        gid = p.name[:-len(".pin.lock")]
        if is_generation_pinned(l_dir, gid):
            return True
    return False


# ---------------------------------------------------------------------------
# Writer Serialization Lock
# ---------------------------------------------------------------------------


class _WriterLock:
    """Exclusive cross-thread & cross-process writer serialization lock."""

    _thread_locks_guard = threading.Lock()
    _thread_locks: dict[str, threading.Lock] = {}

    def __init__(self, lock_path: Path, timeout_sec: float = 5.0) -> None:
        self.lock_path = Path(lock_path).resolve()
        self.timeout_sec = max(0.0, float(timeout_sec))
        self._fd: Optional[int] = None
        self._tlock: Optional[threading.Lock] = None
        self._tlock_acquired = False

    @classmethod
    def _get_thread_lock(cls, key: str) -> threading.Lock:
        with cls._thread_locks_guard:
            if key not in cls._thread_locks:
                cls._thread_locks[key] = threading.Lock()
            return cls._thread_locks[key]

    def acquire(self) -> None:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        key = str(self.lock_path)
        tlock = self._get_thread_lock(key)
        deadline = time.monotonic() + self.timeout_sec

        if not tlock.acquire(timeout=self.timeout_sec):
            raise WriterBusyError(f"Timed out waiting for in-process writer lock {self.lock_path}")
        self._tlock = tlock
        self._tlock_acquired = True

        try:
            fd = os.open(str(self.lock_path), os.O_CREAT | os.O_RDWR, 0o644)
        except OSError as e:
            self.release()
            raise WriterBusyError(f"Could not open writer lock {self.lock_path}: {e}") from e

        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self._fd = fd
                return
            except (OSError, BlockingIOError):
                if time.monotonic() >= deadline:
                    os.close(fd)
                    self.release()
                    raise WriterBusyError(
                        f"Concurrent semantic index writer active on {self.lock_path} (timeout={self.timeout_sec}s)"
                    )
                time.sleep(0.01)

    def release(self) -> None:
        if self._fd is not None:
            try:
                fcntl.flock(self._fd, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None
        if self._tlock_acquired and self._tlock is not None:
            try:
                self._tlock.release()
            except RuntimeError:
                pass
            self._tlock_acquired = False

    def __enter__(self) -> _WriterLock:
        self.acquire()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.release()


# ---------------------------------------------------------------------------
# Record Models
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class IndexedFileRecord:
    rel_path: str
    content_sha256: str
    language: str
    is_test: bool = False
    parse_status: str = "OK"


@dataclass(frozen=True)
class IndexedSymbolRecord:
    symbol_uid: str
    rel_path: str
    name: str
    kind: str
    container: Optional[str] = None
    line_start: int = 1
    is_exported: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class IndexedDependencyRecord:
    dependent_path: str
    dependency_target: str
    dependency_kind: str
    is_conservative: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ShadowQuerySnapshotRecord:
    """Query-level production shadow snapshot tied to an immutable semantic index generation."""

    query_key: str
    target_files: tuple[str, ...]
    target_symbols: tuple[str, ...]
    provider_status: str
    answerability: str
    is_partial: bool = False
    truncated: bool = False
    risk_score: float = 0.0
    risk_level: str = "low"
    entities: tuple[dict[str, Any], ...] = ()
    impacted_code: dict[str, Any] = field(default_factory=dict)
    unresolved_callsites: tuple[dict[str, Any], ...] = ()
    warnings: tuple[dict[str, Any], ...] = ()
    resolution_distribution: dict[str, int] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)


class IndexCompletenessLevel(str, Enum):
    """Explicit generation graph completeness level preventing vacuous reconstruction."""

    UNKNOWN = "UNKNOWN"
    QUERY_SCOPED = "QUERY_SCOPED"
    FILE_SCOPED = "FILE_SCOPED"
    REPOSITORY_COMPLETE = "REPOSITORY_COMPLETE"


@dataclass(frozen=True)
class IndexCoverageRecord:
    """Explicit graph coverage boundary stored per generation independently of query snapshots."""

    completeness_level: str
    covered_files: tuple[str, ...] = ()
    covered_targets: tuple[tuple[tuple[str, ...], tuple[str, ...], Optional[str]], ...] = ()
    languages_covered: tuple[str, ...] = ()
    is_truncated: bool = False
    has_partial_provider: bool = False
    dynamic_gap_files: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class GenerationInfo:
    generation_id: str
    workspace_id: str
    source_snapshot_hash: str
    config_fingerprint: str
    schema_version: str
    is_ephemeral: bool
    status: GenerationState
    file_count: int
    symbol_count: int
    edge_count: int
    dependency_count: int
    created_at: str
    validated_at: Optional[str] = None
    published_at: Optional[str] = None
    retired_at: Optional[str] = None
    status_reason: Optional[str] = None


# ---------------------------------------------------------------------------
# Build & Publication Session
# ---------------------------------------------------------------------------


class GenerationBuildSession:
    """Staged transactional writer for creating, validating, and atomically publishing a generation.

    Stages rows under status='BUILDING' (invisible to readers). Only a single atomic
    `BEGIN IMMEDIATE ... COMMIT` in `publish()` updates `active_generation`.
    """

    def __init__(
        self,
        store: SemanticIndexStore,
        *,
        generation_id: str,
        workspace_id: str,
        source_snapshot_hash: str,
        config_fingerprint: str,
        is_ephemeral: bool = False,
        expected_active_generation_id: Optional[str] | object = _UNSET,
        strict_referential_integrity: bool = True,
        writer_timeout_sec: float = 5.0,
        replace_retired: bool = False,
        build_reason: Optional[str] = None,
    ) -> None:
        self._store = store
        self.generation_id = generation_id
        self.workspace_id = workspace_id
        self.source_snapshot_hash = source_snapshot_hash
        self.config_fingerprint = config_fingerprint
        self.is_ephemeral = is_ephemeral
        self._expected_active_arg = expected_active_generation_id
        self.strict_referential_integrity = strict_referential_integrity
        self.writer_timeout_sec = writer_timeout_sec
        self.replace_retired = replace_retired
        self.build_reason = build_reason

        self._writer_lock: Optional[_WriterLock] = None
        self._conn: Optional[sqlite3.Connection] = None
        self._expected_active: Optional[str] = None
        self._in_tx = False
        self._committed_building = False
        self._validated = False
        self._published = False
        self._closed = False
        self._files_staged = 0
        self._symbols_staged = 0
        self._edges_staged = 0
        self._deps_staged = 0
        self._edge_occurrence_counts: dict[str, int] = {}

    def open(self) -> GenerationBuildSession:
        self._writer_lock = _WriterLock(
            self._store.writer_lock_path,
            timeout_sec=self.writer_timeout_sec,
        )
        self._writer_lock.acquire()
        try:
            self._store._enforce_storage_budget_before_write()
            conn = sqlite3.connect(
                str(self._store.db_path),
                timeout=max(0.5, self._store.busy_timeout_ms / 1000.0),
                isolation_level=None,
                check_same_thread=False,
            )
            apply_sqlite_pragmas(
                conn,
                read_only=False,
                busy_timeout_ms=self._store.busy_timeout_ms,
                synchronous_mode=self._store.synchronous_mode,
            )
            self._conn = conn

            conn.execute("BEGIN IMMEDIATE;")
            self._in_tx = True

            # Capture active generation baseline for optimistic conflict detection
            row = conn.execute(
                "SELECT generation_id FROM active_generation WHERE workspace_id = ?",
                (self.workspace_id,),
            ).fetchone()
            current_active = row[0] if row else None
            if self._expected_active_arg is _UNSET:
                self._expected_active = current_active
            else:
                self._expected_active = self._expected_active_arg  # type: ignore[assignment]

            # Fail closed if immutable generation_id already exists in non-reusable state
            existing = conn.execute(
                "SELECT status FROM generations WHERE generation_id = ?",
                (self.generation_id,),
            ).fetchone()
            if existing is not None:
                if self.replace_retired and existing[0] in ("RETIRED", "INVALID"):
                    if is_generation_pinned(self._store.leases_dir, self.generation_id):
                        raise GenerationPinnedError(
                            f"Cannot replace pinned generation {self.generation_id} (status={existing[0]})"
                        )
                    conn.execute("DELETE FROM generations WHERE generation_id = ?", (self.generation_id,))
                else:
                    raise GenerationConflictError(
                        f"Generation {self.generation_id} already exists with status={existing[0]}"
                    )

            conn.execute(
                """
                INSERT INTO generations (
                    generation_id, workspace_id, source_snapshot_hash, config_fingerprint,
                    schema_version, is_ephemeral, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'BUILDING', ?)
                """,
                (
                    self.generation_id,
                    self.workspace_id,
                    self.source_snapshot_hash,
                    self.config_fingerprint,
                    SEMANTIC_INDEX_SCHEMA_VERSION,
                    1 if self.is_ephemeral else 0,
                    _utc_now_iso(),
                ),
            )
            return self
        except Exception:
            self.abort("BUILD_OPEN_FAILED")
            raise

    def _require_conn(self) -> sqlite3.Connection:
        if self._closed or self._conn is None:
            raise SemanticIndexError("Build session is closed")
        return self._conn

    def stage_file(self, record: IndexedFileRecord) -> None:
        conn = self._require_conn()
        conn.execute(
            """
            INSERT INTO file_records (generation_id, rel_path, content_sha256, language, is_test, parse_status)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                self.generation_id,
                record.rel_path,
                record.content_sha256,
                record.language,
                1 if record.is_test else 0,
                record.parse_status,
            ),
        )
        self._files_staged += 1

    def stage_symbol(self, record: IndexedSymbolRecord) -> None:
        conn = self._require_conn()
        try:
            conn.execute(
                """
                INSERT INTO symbol_declarations (
                    generation_id, symbol_uid, rel_path, name, container, kind, line_start, is_exported, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    self.generation_id,
                    record.symbol_uid,
                    record.rel_path,
                    record.name,
                    record.container,
                    record.kind,
                    int(record.line_start),
                    1 if record.is_exported else 0,
                    json.dumps(record.metadata, sort_keys=True),
                ),
            )
        except sqlite3.IntegrityError as e:
            raise GenerationIntegrityError(
                f"Cannot stage symbol {record.symbol_uid}: {e}"
            ) from e
        self._symbols_staged += 1

    def stage_edge(
        self,
        edge: UnifiedImpactEdge,
        *,
        edge_id: Optional[str] = None,
        condition_expr: Optional[str] = None,
        provenance: Optional[Mapping[str, Any]] = None,
    ) -> str:
        conn = self._require_conn()
        line_num = edge.attributes.get("line_number")
        attrs = dict(edge.attributes or {})
        if edge.is_conditional:
            attrs["is_conditional"] = True
        cond_expr = condition_expr if condition_expr is not None else attrs.get("condition_expr") or attrs.get("conditional_reason")

        prov = dict(provenance or {})
        prov.setdefault("resolution_evidence", edge.resolution_evidence)
        prov.setdefault("tier", edge.tier)

        if edge_id is not None:
            eid = edge_id
        else:
            content_sig = (
                f"{edge.source}|{edge.target}|{edge.relationship}|{edge.classification}|"
                f"{edge.tier}|{edge.severity}|{round(float(edge.confidence), 6)}|"
                f"{edge.resolution_evidence}|{edge.hop_distance}|{line_num}|{edge.evidence}|"
                f"{json.dumps(attrs, sort_keys=True)}|{json.dumps(prov, sort_keys=True)}"
            )
            occ = self._edge_occurrence_counts.get(content_sig, 0)
            self._edge_occurrence_counts[content_sig] = occ + 1
            eid = hashlib.sha256(f"{content_sig}|{occ}".encode("utf-8")).hexdigest()[:32]

        conn.execute(
            """
            INSERT INTO call_edges (
                generation_id, edge_id, source_uid, target_uid, relationship,
                classification, tier, severity, confidence, evidence, hop_distance,
                resolution_evidence, is_conditional, condition_expr, line_number,
                provenance_json, attributes_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                self.generation_id,
                eid,
                edge.source,
                edge.target,
                edge.relationship,
                edge.classification,
                edge.tier,
                edge.severity,
                float(edge.confidence),
                edge.evidence,
                int(edge.hop_distance),
                edge.resolution_evidence,
                1 if edge.is_conditional else 0,
                cond_expr,
                int(line_num) if line_num is not None else None,
                json.dumps(prov, sort_keys=True),
                json.dumps(attrs, sort_keys=True),
            ),
        )
        self._edges_staged += 1
        return eid

    def stage_dependency(self, dep: IndexedDependencyRecord) -> None:
        conn = self._require_conn()
        try:
            conn.execute(
                """
                INSERT INTO semantic_dependencies (
                    generation_id, dependent_path, dependency_target, dependency_kind, is_conservative, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    self.generation_id,
                    dep.dependent_path,
                    dep.dependency_target,
                    dep.dependency_kind,
                    1 if dep.is_conservative else 0,
                    json.dumps(dep.metadata, sort_keys=True),
                ),
            )
        except sqlite3.IntegrityError as e:
            raise GenerationIntegrityError(
                f"Cannot stage dependency for {dep.dependent_path}: {e}"
            ) from e
        self._deps_staged += 1

    def stage_shadow_query(self, record: ShadowQuerySnapshotRecord) -> None:
        conn = self._require_conn()
        try:
            conn.execute(
                """
                INSERT INTO shadow_query_snapshots (
                    generation_id, query_key, target_files_json, target_symbols_json,
                    provider_status, answerability, is_partial, truncated,
                    risk_score, risk_level, entities_json, impacted_code_json,
                    unresolved_callsites_json, warnings_json, resolution_distribution_json,
                    metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    self.generation_id,
                    record.query_key,
                    json.dumps(list(record.target_files), sort_keys=True),
                    json.dumps(list(record.target_symbols), sort_keys=True),
                    record.provider_status,
                    record.answerability,
                    1 if record.is_partial else 0,
                    1 if record.truncated else 0,
                    float(record.risk_score),
                    record.risk_level,
                    json.dumps(list(record.entities), sort_keys=True),
                    json.dumps(record.impacted_code, sort_keys=True),
                    json.dumps(list(record.unresolved_callsites), sort_keys=True),
                    json.dumps(list(record.warnings), sort_keys=True),
                    json.dumps(record.resolution_distribution, sort_keys=True),
                    json.dumps(record.metadata, sort_keys=True),
                ),
            )
        except sqlite3.IntegrityError as e:
            raise GenerationIntegrityError(
                f"Cannot stage shadow query snapshot {record.query_key}: {e}"
            ) from e

    def stage_coverage(self, record: IndexCoverageRecord) -> None:
        conn = self._require_conn()
        level_val = IndexCompletenessLevel(record.completeness_level).value
        targets_payload = [
            [list(tf), list(ts), af] for tf, ts, af in record.covered_targets
        ]
        try:
            conn.execute(
                """
                INSERT OR REPLACE INTO index_coverage (
                    generation_id, completeness_level, covered_files_json, covered_targets_json,
                    languages_covered_json, is_truncated, has_partial_provider,
                    dynamic_gap_files_json, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    self.generation_id,
                    level_val,
                    json.dumps(sorted(set(record.covered_files))),
                    json.dumps(targets_payload, sort_keys=True),
                    json.dumps(sorted(set(record.languages_covered))),
                    1 if record.is_truncated else 0,
                    1 if record.has_partial_provider else 0,
                    json.dumps(sorted(set(record.dynamic_gap_files))),
                    json.dumps(record.metadata, sort_keys=True),
                ),
            )
        except sqlite3.IntegrityError as e:
            raise GenerationIntegrityError(
                f"Cannot stage index coverage for {self.generation_id}: {e}"
            ) from e

    def checkpoint_building(self) -> None:
        """Persist `BUILDING` rows to disk cleanly before final validation/publication.

        Useful for separating long build ingestion from atomic publication while remaining
        completely invisible to readers via status='BUILDING'.
        """
        conn = self._require_conn()
        if not self._in_tx:
            return
        conn.execute(
            """
            UPDATE generations
            SET file_count = ?, symbol_count = ?, edge_count = ?, dependency_count = ?
            WHERE generation_id = ? AND status = 'BUILDING'
            """,
            (self._files_staged, self._symbols_staged, self._edges_staged, self._deps_staged, self.generation_id),
        )
        conn.execute("COMMIT;")
        self._in_tx = False
        self._committed_building = True

    def validate(self) -> None:
        """Validate completeness & referential integrity and transition BUILDING -> VALIDATED."""
        conn = self._require_conn()
        if not self._in_tx:
            conn.execute("BEGIN IMMEDIATE;")
            self._in_tx = True

        row = conn.execute(
            "SELECT status FROM generations WHERE generation_id = ?",
            (self.generation_id,),
        ).fetchone()
        if row is None:
            raise GenerationNotFoundError(f"Generation {self.generation_id} missing")
        assert_legal_transition(row[0], GenerationState.VALIDATED)

        f_cnt = conn.execute("SELECT COUNT(*) FROM file_records WHERE generation_id = ?", (self.generation_id,)).fetchone()[0]
        s_cnt = conn.execute("SELECT COUNT(*) FROM symbol_declarations WHERE generation_id = ?", (self.generation_id,)).fetchone()[0]
        e_cnt = conn.execute("SELECT COUNT(*) FROM call_edges WHERE generation_id = ?", (self.generation_id,)).fetchone()[0]
        d_cnt = conn.execute("SELECT COUNT(*) FROM semantic_dependencies WHERE generation_id = ?", (self.generation_id,)).fetchone()[0]

        if (f_cnt, s_cnt, e_cnt, d_cnt) != (self._files_staged, self._symbols_staged, self._edges_staged, self._deps_staged):
            raise GenerationIntegrityError(
                f"Staged count mismatch for {self.generation_id}: expected "
                f"{(self._files_staged, self._symbols_staged, self._edges_staged, self._deps_staged)}, "
                f"observed {(f_cnt, s_cnt, e_cnt, d_cnt)}"
            )

        fk_errs = conn.execute("PRAGMA foreign_key_check;").fetchall()
        if fk_errs:
            raise GenerationIntegrityError(f"Foreign key violations in {self.generation_id}: {fk_errs[:5]}")

        if self.strict_referential_integrity:
            known_files = {
                r[0]
                for r in conn.execute(
                    "SELECT rel_path FROM file_records WHERE generation_id = ?",
                    (self.generation_id,),
                ).fetchall()
            }
            known_symbols = {
                r[0]
                for r in conn.execute(
                    "SELECT symbol_uid FROM symbol_declarations WHERE generation_id = ?",
                    (self.generation_id,),
                ).fetchall()
            }
            edge_rows = conn.execute(
                "SELECT edge_id, source_uid, target_uid FROM call_edges WHERE generation_id = ?",
                (self.generation_id,),
            ).fetchall()
            for edge_id, src_uid, tgt_uid in edge_rows:
                for endpoint in (src_uid, tgt_uid):
                    if endpoint in known_symbols:
                        continue
                    if endpoint.startswith("file:"):
                        fpath = endpoint[len("file:"):]
                        if fpath in known_files:
                            continue
                    elif endpoint.startswith("symbol:") and "@" in endpoint:
                        fpath = endpoint.rsplit("@", 1)[-1]
                        if fpath in known_files:
                            continue
                    raise GenerationIntegrityError(
                        f"Orphaned edge endpoint {endpoint!r} in edge {edge_id} of generation {self.generation_id}"
                    )

        conn.execute(
            """
            UPDATE generations
            SET status = 'VALIDATED',
                file_count = ?, symbol_count = ?, edge_count = ?, dependency_count = ?,
                validated_at = ?
            WHERE generation_id = ?
            """,
            (f_cnt, s_cnt, e_cnt, d_cnt, _utc_now_iso(), self.generation_id),
        )
        self._validated = True

    def publish(self, *, pause_before_commit_hook: Optional[Callable[[], None]] = None) -> str:
        """Atomically publish this generation by updating `active_generation` in one transaction."""
        conn = self._require_conn()
        if not self._validated:
            self.validate()
        if not self._in_tx:
            conn.execute("BEGIN IMMEDIATE;")
            self._in_tx = True

        row = conn.execute(
            "SELECT status FROM generations WHERE generation_id = ?",
            (self.generation_id,),
        ).fetchone()
        if row is None:
            raise GenerationNotFoundError(f"Generation {self.generation_id} missing prior to publish")
        assert_legal_transition(row[0], GenerationState.ACTIVE)

        # Optimistic concurrency guard: concurrent writer cannot silently overwrite publication state
        cur_active_row = conn.execute(
            "SELECT generation_id FROM active_generation WHERE workspace_id = ?",
            (self.workspace_id,),
        ).fetchone()
        cur_active = cur_active_row[0] if cur_active_row else None
        if cur_active != self._expected_active:
            raise GenerationConflictError(
                f"Concurrent publication detected on workspace {self.workspace_id}: "
                f"expected active={self._expected_active!r}, actual={cur_active!r}"
            )

        now_iso = _utc_now_iso()
        if cur_active is not None:
            prev_status_row = conn.execute(
                "SELECT status FROM generations WHERE generation_id = ?",
                (cur_active,),
            ).fetchone()
            if prev_status_row:
                assert_legal_transition(prev_status_row[0], GenerationState.RETIRED)
            conn.execute(
                "UPDATE generations SET status = 'RETIRED', retired_at = ? WHERE generation_id = ?",
                (now_iso, cur_active),
            )

        if pause_before_commit_hook is not None:
            pause_before_commit_hook()

        conn.execute(
            "UPDATE generations SET status = 'ACTIVE', published_at = ?, status_reason = COALESCE(?, status_reason) WHERE generation_id = ?",
            (now_iso, self.build_reason, self.generation_id),
        )
        conn.execute(
            """
            INSERT OR REPLACE INTO active_generation (
                workspace_id, generation_id, source_snapshot_hash, config_fingerprint, published_at
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (
                self.workspace_id,
                self.generation_id,
                self.source_snapshot_hash,
                self.config_fingerprint,
                now_iso,
            ),
        )
        conn.execute("COMMIT;")
        self._in_tx = False
        self._published = True
        return self.generation_id

    def abort(self, reason: str = "ABORTED") -> None:
        """Roll back any active staging transaction and mark persisted BUILDING rows INVALID."""
        if self._closed:
            return
        try:
            if self._conn is not None:
                if self._in_tx:
                    try:
                        self._conn.execute("ROLLBACK;")
                    except Exception:
                        pass
                    self._in_tx = False
                if self._committed_building and not self._published:
                    try:
                        self._conn.execute("BEGIN IMMEDIATE;")
                        self._conn.execute(
                            "UPDATE generations SET status = 'INVALID', status_reason = ? "
                            "WHERE generation_id = ? AND status IN ('BUILDING', 'VALIDATED')",
                            (reason, self.generation_id),
                        )
                        self._conn.execute("COMMIT;")
                    except Exception:
                        try:
                            self._conn.execute("ROLLBACK;")
                        except Exception:
                            pass
                try:
                    self._conn.close()
                except Exception:
                    pass
                self._conn = None
        finally:
            self._closed = True
            if self._writer_lock is not None:
                self._writer_lock.release()
                self._writer_lock = None

    def close(self) -> None:
        if self._closed:
            return
        if not self._published:
            self.abort("CLOSED_WITHOUT_PUBLISH")
            return
        try:
            if self._conn is not None:
                try:
                    self._conn.close()
                except Exception:
                    pass
                self._conn = None
        finally:
            self._closed = True
            if self._writer_lock is not None:
                self._writer_lock.release()
                self._writer_lock = None

    def __enter__(self) -> GenerationBuildSession:
        if self._closed:
            raise SemanticIndexError("Cannot enter closed GenerationBuildSession")
        if self._conn is None:
            return self.open()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        if exc_type is not None:
            self.abort(f"EXCEPTION:{exc_type.__name__}")
        else:
            self.close()


# ---------------------------------------------------------------------------
# Pinned Snapshot Reader
# ---------------------------------------------------------------------------


class PinnedGenerationReader:
    """Read-only SQLite reader pinned to an exact generation snapshot via DEFERRED transaction + lease."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        lease: GenerationPinLease,
        generation: GenerationInfo,
    ) -> None:
        self._conn = conn
        self._lease = lease
        self.generation = generation
        self._closed = False

    def _require_open(self) -> sqlite3.Connection:
        if self._closed:
            raise SemanticIndexError("PinnedGenerationReader is already closed")
        return self._conn

    def get_files(self) -> list[IndexedFileRecord]:
        conn = self._require_open()
        rows = conn.execute(
            """
            SELECT rel_path, content_sha256, language, is_test, parse_status
            FROM file_records
            WHERE generation_id = ?
            ORDER BY rel_path
            """,
            (self.generation.generation_id,),
        ).fetchall()
        return [
            IndexedFileRecord(
                rel_path=r[0],
                content_sha256=r[1],
                language=r[2],
                is_test=bool(r[3]),
                parse_status=r[4],
            )
            for r in rows
        ]

    def get_symbols(self, rel_path: Optional[str] = None) -> list[IndexedSymbolRecord]:
        conn = self._require_open()
        if rel_path is not None:
            rows = conn.execute(
                """
                SELECT symbol_uid, rel_path, name, container, kind, line_start, is_exported, metadata_json
                FROM symbol_declarations
                WHERE generation_id = ? AND rel_path = ?
                ORDER BY line_start, symbol_uid
                """,
                (self.generation.generation_id, rel_path),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT symbol_uid, rel_path, name, container, kind, line_start, is_exported, metadata_json
                FROM symbol_declarations
                WHERE generation_id = ?
                ORDER BY rel_path, line_start, symbol_uid
                """,
                (self.generation.generation_id,),
            ).fetchall()
        return [
            IndexedSymbolRecord(
                symbol_uid=r[0],
                rel_path=r[1],
                name=r[2],
                container=r[3],
                kind=r[4],
                line_start=int(r[5]),
                is_exported=bool(r[6]),
                metadata=json.loads(r[7]) if r[7] else {},
            )
            for r in rows
        ]

    def get_edges(self, *, target_uid: Optional[str] = None) -> list[UnifiedImpactEdge]:
        """Reconstruct typed `UnifiedImpactEdge` records with full metadata & `is_conditional` fidelity."""
        conn = self._require_open()
        if target_uid is not None:
            rows = conn.execute(
                """
                SELECT source_uid, target_uid, relationship, confidence, tier, severity,
                       evidence, classification, hop_distance, resolution_evidence,
                       is_conditional, condition_expr, line_number, attributes_json
                FROM call_edges
                WHERE generation_id = ? AND target_uid = ?
                ORDER BY source_uid, line_number, edge_id
                """,
                (self.generation.generation_id, target_uid),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT source_uid, target_uid, relationship, confidence, tier, severity,
                       evidence, classification, hop_distance, resolution_evidence,
                       is_conditional, condition_expr, line_number, attributes_json
                FROM call_edges
                WHERE generation_id = ?
                ORDER BY source_uid, target_uid, line_number, edge_id
                """,
                (self.generation.generation_id,),
            ).fetchall()

        edges: list[UnifiedImpactEdge] = []
        for r in rows:
            attrs = json.loads(r[13]) if r[13] else {}
            if r[10]:
                attrs["is_conditional"] = True
            if r[11] is not None and "condition_expr" not in attrs and "conditional_reason" not in attrs:
                attrs["condition_expr"] = r[11]
            if r[12] is not None and "line_number" not in attrs:
                attrs["line_number"] = int(r[12])
            edges.append(
                UnifiedImpactEdge(
                    source=r[0],
                    target=r[1],
                    relationship=r[2],
                    confidence=float(r[3]),
                    tier=r[4],
                    severity=r[5],
                    evidence=r[6],
                    classification=r[7],
                    hop_distance=int(r[8]),
                    resolution_evidence=r[9],
                    attributes=attrs,
                )
            )
        return edges

    def get_edge_records(self) -> list[tuple[str, UnifiedImpactEdge, dict[str, Any]]]:
        """Return (edge_id, UnifiedImpactEdge, provenance_dict) ordered deterministically for carry-forward."""
        conn = self._require_open()
        rows = conn.execute(
            """
            SELECT edge_id, source_uid, target_uid, relationship, confidence, tier, severity,
                   evidence, classification, hop_distance, resolution_evidence,
                   is_conditional, condition_expr, line_number, provenance_json, attributes_json
            FROM call_edges
            WHERE generation_id = ?
            ORDER BY source_uid, target_uid, relationship, line_number, edge_id
            """,
            (self.generation.generation_id,),
        ).fetchall()
        records: list[tuple[str, UnifiedImpactEdge, dict[str, Any]]] = []
        for r in rows:
            attrs = json.loads(r[15]) if r[15] else {}
            if r[11]:
                attrs["is_conditional"] = True
            if r[12] is not None and "condition_expr" not in attrs and "conditional_reason" not in attrs:
                attrs["condition_expr"] = r[12]
            if r[13] is not None and "line_number" not in attrs:
                attrs["line_number"] = int(r[13])
            prov = json.loads(r[14]) if r[14] else {}
            records.append(
                (
                    r[0],
                    UnifiedImpactEdge(
                        source=r[1],
                        target=r[2],
                        relationship=r[3],
                        confidence=float(r[4]),
                        tier=r[5],
                        severity=r[6],
                        evidence=r[7],
                        classification=r[8],
                        hop_distance=int(r[9]),
                        resolution_evidence=r[10],
                        attributes=attrs,
                    ),
                    prov,
                )
            )
        return records

    def get_dependencies(self, dependent_path: Optional[str] = None) -> list[IndexedDependencyRecord]:
        conn = self._require_open()
        if dependent_path is not None:
            rows = conn.execute(
                """
                SELECT dependent_path, dependency_target, dependency_kind, is_conservative, metadata_json
                FROM semantic_dependencies
                WHERE generation_id = ? AND dependent_path = ?
                ORDER BY dependency_target, dependency_kind
                """,
                (self.generation.generation_id, dependent_path),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT dependent_path, dependency_target, dependency_kind, is_conservative, metadata_json
                FROM semantic_dependencies
                WHERE generation_id = ?
                ORDER BY dependent_path, dependency_target, dependency_kind
                """,
                (self.generation.generation_id,),
            ).fetchall()
        return [
            IndexedDependencyRecord(
                dependent_path=r[0],
                dependency_target=r[1],
                dependency_kind=r[2],
                is_conservative=bool(r[3]),
                metadata=json.loads(r[4]) if r[4] else {},
            )
            for r in rows
        ]

    def get_shadow_queries(self) -> list[ShadowQuerySnapshotRecord]:
        conn = self._require_open()
        rows = conn.execute(
            """
            SELECT query_key, target_files_json, target_symbols_json, provider_status,
                   answerability, is_partial, truncated, risk_score, risk_level,
                   entities_json, impacted_code_json, unresolved_callsites_json,
                   warnings_json, resolution_distribution_json, metadata_json
            FROM shadow_query_snapshots
            WHERE generation_id = ?
            ORDER BY query_key
            """,
            (self.generation.generation_id,),
        ).fetchall()
        return [self._row_to_shadow_query(r) for r in rows]

    def get_shadow_query(self, query_key: str) -> Optional[ShadowQuerySnapshotRecord]:
        conn = self._require_open()
        row = conn.execute(
            """
            SELECT query_key, target_files_json, target_symbols_json, provider_status,
                   answerability, is_partial, truncated, risk_score, risk_level,
                   entities_json, impacted_code_json, unresolved_callsites_json,
                   warnings_json, resolution_distribution_json, metadata_json
            FROM shadow_query_snapshots
            WHERE generation_id = ? AND query_key = ?
            """,
            (self.generation.generation_id, query_key),
        ).fetchone()
        return self._row_to_shadow_query(row) if row else None

    def get_coverage(self) -> Optional[IndexCoverageRecord]:
        conn = self._require_open()
        row = conn.execute(
            """
            SELECT completeness_level, covered_files_json, covered_targets_json,
                   languages_covered_json, is_truncated, has_partial_provider,
                   dynamic_gap_files_json, metadata_json
            FROM index_coverage
            WHERE generation_id = ?
            """,
            (self.generation.generation_id,),
        ).fetchone()
        if row is None:
            return None
        targets_raw = json.loads(row[2]) if row[2] else []
        covered_targets = tuple(
            (tuple(t[0]), tuple(t[1]), t[2] if len(t) > 2 else None)
            for t in targets_raw
        )
        return IndexCoverageRecord(
            completeness_level=row[0],
            covered_files=tuple(json.loads(row[1]) if row[1] else []),
            covered_targets=covered_targets,
            languages_covered=tuple(json.loads(row[3]) if row[3] else []),
            is_truncated=bool(row[4]),
            has_partial_provider=bool(row[5]),
            dynamic_gap_files=tuple(json.loads(row[6]) if row[6] else []),
            metadata=json.loads(row[7]) if row[7] else {},
        )

    @staticmethod
    def _row_to_shadow_query(r: tuple[Any, ...]) -> ShadowQuerySnapshotRecord:
        return ShadowQuerySnapshotRecord(
            query_key=r[0],
            target_files=tuple(json.loads(r[1]) if r[1] else []),
            target_symbols=tuple(json.loads(r[2]) if r[2] else []),
            provider_status=r[3],
            answerability=r[4],
            is_partial=bool(r[5]),
            truncated=bool(r[6]),
            risk_score=float(r[7]),
            risk_level=r[8],
            entities=tuple(json.loads(r[9]) if r[9] else []),
            impacted_code=json.loads(r[10]) if r[10] else {},
            unresolved_callsites=tuple(json.loads(r[11]) if r[11] else []),
            warnings=tuple(json.loads(r[12]) if r[12] else []),
            resolution_distribution=json.loads(r[13]) if r[13] else {},
            metadata=json.loads(r[14]) if r[14] else {},
        )

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            try:
                self._conn.execute("ROLLBACK;")
            except Exception:
                pass
            try:
                self._conn.close()
            except Exception:
                pass
        finally:
            self._lease.release()


# ---------------------------------------------------------------------------
# SemanticIndexStore Coordinator
# ---------------------------------------------------------------------------


class SemanticIndexStore:
    """Isolated SQLite storage coordinator for generation-safe semantic indexing (Phase 12B.1).

    Does NOT alter CBM persistence or route production impact queries through this store.
    """

    DEFAULT_MAX_RETAINED_GENERATIONS = 3
    DEFAULT_MAX_DB_BYTES = 500 * 1024 * 1024  # 500 MiB

    def __init__(
        self,
        db_path: Path | str,
        *,
        max_retained_generations: int = DEFAULT_MAX_RETAINED_GENERATIONS,
        max_db_bytes: int = DEFAULT_MAX_DB_BYTES,
        max_quarantine_snapshots: int = 2,
        busy_timeout_ms: int = 5000,
        synchronous_mode: str = "NORMAL",
    ) -> None:
        self.db_path = Path(db_path).resolve()
        self.store_dir = self.db_path.parent
        self.leases_dir = self.store_dir / "leases"
        self.quarantine_dir = self.store_dir / "quarantine"
        self.writer_lock_path = self.store_dir / f"{self.db_path.name}.writer.lock"

        self.max_retained_generations = max(1, int(max_retained_generations))
        self.max_db_bytes = max(4096, int(max_db_bytes))
        self.max_quarantine_snapshots = max(1, int(max_quarantine_snapshots))
        self.busy_timeout_ms = max(200, int(busy_timeout_ms))
        self.synchronous_mode = synchronous_mode.upper()

    def initialize(self, *, quarantine_and_reset_on_corruption: bool = False) -> RecoveryReport:
        """Initialize isolated SQLite DB or recover incomplete `BUILDING` rows on startup.

        On schema mismatch or SQLite corruption:
        - Preserves non-destructive diagnostic quarantine artifact.
        - If `quarantine_and_reset_on_corruption=False` (default): fails closed raising
          `SchemaMismatchError` / `IndexCorruptionError`.
        - If `quarantine_and_reset_on_corruption=True`: acquires writer lock, refuses destructive
          replacement while readers hold active pin leases (`GenerationPinnedError`), moves the
          corrupt DB ONLY AFTER verified quarantine snapshot creation, initializes a fresh store,
          and signals cold fallback.
        """
        self.store_dir.mkdir(parents=True, exist_ok=True)
        self.leases_dir.mkdir(parents=True, exist_ok=True)
        self.quarantine_dir.mkdir(parents=True, exist_ok=True)

        if self.db_path.exists():
            try:
                verify_schema_and_integrity(
                    self.db_path,
                    quarantine_dir=self.quarantine_dir,
                    max_quarantine_snapshots=self.max_quarantine_snapshots,
                    auto_quarantine=not quarantine_and_reset_on_corruption,
                )
            except (SchemaMismatchError, IndexCorruptionError) as exc:
                if not quarantine_and_reset_on_corruption:
                    raise
                with _WriterLock(self.writer_lock_path, timeout_sec=self.busy_timeout_ms / 1000.0):
                    # Preserve non-destructive diagnostic evidence first
                    if has_any_active_pin(self.leases_dir):
                        quarantine_database(
                            self.db_path,
                            reason=f"PINNED_READERS_BLOCK_RESET:{type(exc).__name__}:{exc}",
                            quarantine_dir=self.quarantine_dir,
                            max_snapshots=self.max_quarantine_snapshots,
                            move_corrupt_source=False,
                        )
                        raise GenerationPinnedError(
                            f"Cannot replace database {self.db_path} while active pinned readers exist; diagnostic snapshot preserved"
                        ) from exc
                    qrec = quarantine_database(
                        self.db_path,
                        reason=f"AUTO_RECOVERED:{type(exc).__name__}:{exc}",
                        quarantine_dir=self.quarantine_dir,
                        max_snapshots=self.max_quarantine_snapshots,
                        move_corrupt_source=True,
                    )
                    self._create_fresh_db()
                return RecoveryReport(
                    healthy=True,
                    fallback_to_cold=True,
                    quarantine_record=qrec,
                    reason=f"Quarantined corrupted/incompatible index and initialized fresh store ({type(exc).__name__})",
                    warnings=("SEMANTIC_INDEX_QUARANTINED_COLD_FALLBACK",),
                )

            with _WriterLock(self.writer_lock_path, timeout_sec=self.busy_timeout_ms / 1000.0):
                conn = sqlite3.connect(
                    str(self.db_path),
                    timeout=self.busy_timeout_ms / 1000.0,
                    isolation_level=None,
                )
                try:
                    apply_sqlite_pragmas(
                        conn,
                        read_only=False,
                        busy_timeout_ms=self.busy_timeout_ms,
                        synchronous_mode=self.synchronous_mode,
                    )
                    recovered = recover_incomplete_building_generations(conn)
                finally:
                    conn.close()
            return RecoveryReport(
                healthy=True,
                fallback_to_cold=False,
                recovered_building_generations=recovered,
            )

        with _WriterLock(self.writer_lock_path, timeout_sec=self.busy_timeout_ms / 1000.0):
            if not self.db_path.exists():
                self._create_fresh_db()
        return RecoveryReport(healthy=True, fallback_to_cold=False)

    def _create_fresh_db(self) -> None:
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=self.busy_timeout_ms / 1000.0,
            isolation_level=None,
        )
        try:
            apply_sqlite_pragmas(
                conn,
                read_only=False,
                busy_timeout_ms=self.busy_timeout_ms,
                synchronous_mode=self.synchronous_mode,
            )
            create_schema(conn)
        finally:
            conn.close()

    def db_footprint_bytes(self) -> int:
        """Return total on-disk bytes across .db, -wal, and -shm files."""
        total = 0
        for suffix in ("", "-wal", "-shm"):
            p = Path(f"{self.db_path}{suffix}")
            if p.exists() and p.is_file():
                total += p.stat().st_size
        return total

    def _enforce_storage_budget_before_write(self) -> None:
        if not self.db_path.exists():
            return
        if self.db_footprint_bytes() > self.max_db_bytes:
            # Attempt pruning unpinned non-active generations first
            conn = sqlite3.connect(str(self.db_path), isolation_level=None)
            try:
                apply_sqlite_pragmas(
                conn,
                read_only=False,
                busy_timeout_ms=self.busy_timeout_ms,
                synchronous_mode=self.synchronous_mode,
            )
                ws_rows = conn.execute("SELECT DISTINCT workspace_id FROM generations").fetchall()
            finally:
                conn.close()
            for (ws_id,) in ws_rows:
                self._prune_unlocked(ws_id, max_retained=1)
            if self.db_footprint_bytes() > self.max_db_bytes:
                raise SemanticIndexError(
                    f"Semantic index storage budget exceeded ({self.db_footprint_bytes()} > {self.max_db_bytes} bytes)"
                )

    def open_build_session(
        self,
        *,
        generation_id: str,
        workspace_id: str,
        source_snapshot_hash: str,
        config_fingerprint: str,
        is_ephemeral: bool = False,
        expected_active_generation_id: Optional[str] | object = _UNSET,
        strict_referential_integrity: bool = True,
        writer_timeout_sec: float = 5.0,
        replace_retired: bool = False,
        build_reason: Optional[str] = None,
    ) -> GenerationBuildSession:
        """Open a staged transactional write session for a new generation."""
        if not self.db_path.exists():
            self.initialize()
        session = GenerationBuildSession(
            self,
            generation_id=generation_id,
            workspace_id=workspace_id,
            source_snapshot_hash=source_snapshot_hash,
            config_fingerprint=config_fingerprint,
            is_ephemeral=is_ephemeral,
            expected_active_generation_id=expected_active_generation_id,
            strict_referential_integrity=strict_referential_integrity,
            writer_timeout_sec=writer_timeout_sec,
            replace_retired=replace_retired,
            build_reason=build_reason,
        )
        return session.open()

    @staticmethod
    def _row_to_generation_info(row: tuple[Any, ...]) -> GenerationInfo:
        return GenerationInfo(
            generation_id=row[0],
            workspace_id=row[1],
            source_snapshot_hash=row[2],
            config_fingerprint=row[3],
            schema_version=row[4],
            is_ephemeral=bool(row[5]),
            status=GenerationState(row[6]),
            file_count=int(row[7]),
            symbol_count=int(row[8]),
            edge_count=int(row[9]),
            dependency_count=int(row[10]),
            created_at=row[11],
            validated_at=row[12],
            published_at=row[13],
            retired_at=row[14],
            status_reason=row[15],
        )

    def get_active_generation_id(self, workspace_id: str) -> Optional[str]:
        if not self.db_path.exists():
            return None
        verify_schema_and_integrity(
            self.db_path,
            quarantine_dir=self.quarantine_dir,
            max_quarantine_snapshots=self.max_quarantine_snapshots,
        )
        conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True, isolation_level=None)
        try:
            apply_sqlite_pragmas(conn, read_only=True, busy_timeout_ms=self.busy_timeout_ms)
            row = conn.execute(
                "SELECT generation_id FROM active_generation WHERE workspace_id = ?",
                (workspace_id,),
            ).fetchone()
            return row[0] if row else None
        finally:
            conn.close()

    def list_generations(self, workspace_id: Optional[str] = None) -> list[GenerationInfo]:
        if not self.db_path.exists():
            return []
        conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True, isolation_level=None)
        try:
            apply_sqlite_pragmas(conn, read_only=True, busy_timeout_ms=self.busy_timeout_ms)
            cols = (
                "generation_id, workspace_id, source_snapshot_hash, config_fingerprint, "
                "schema_version, is_ephemeral, status, file_count, symbol_count, edge_count, "
                "dependency_count, created_at, validated_at, published_at, retired_at, status_reason"
            )
            if workspace_id is not None:
                rows = conn.execute(
                    f"SELECT {cols} FROM generations WHERE workspace_id = ? ORDER BY created_at DESC",
                    (workspace_id,),
                ).fetchall()
            else:
                rows = conn.execute(f"SELECT {cols} FROM generations ORDER BY created_at DESC").fetchall()
            return [self._row_to_generation_info(r) for r in rows]
        finally:
            conn.close()

    @contextmanager
    def open_pinned_read_session(
        self,
        workspace_id: str,
        *,
        expected_source_snapshot_hash: Optional[str] = None,
        expected_config_fingerprint: Optional[str] = None,
        pinned_generation_id: Optional[str] = None,
        max_retries: int = 8,
        pause_after_resolve_hook: Optional[Callable[[str], None]] = None,
    ) -> Generator[PinnedGenerationReader, None, None]:
        """Open a generation-pinned read-only SQLite session using double-checked leases.

        Ensures:
        - Readers hold a WAL snapshot transaction (`BEGIN DEFERRED` + initial `SELECT`) AND a shared lease.
        - Concurrent `publish()` updates never alter data observed inside an active pinned reader.
        - Unknown/mismatched source or config fingerprints fail closed with `GenerationIntegrityError`.
        """
        if not self.db_path.exists():
            raise GenerationNotFoundError(f"Semantic index DB does not exist at {self.db_path}")

        verify_schema_and_integrity(
            self.db_path,
            quarantine_dir=self.quarantine_dir,
            max_quarantine_snapshots=self.max_quarantine_snapshots,
        )

        cols = (
            "generation_id, workspace_id, source_snapshot_hash, config_fingerprint, "
            "schema_version, is_ephemeral, status, file_count, symbol_count, edge_count, "
            "dependency_count, created_at, validated_at, published_at, retired_at, status_reason"
        )

        for attempt in range(max_retries):
            target_gen_id = pinned_generation_id or self.get_active_generation_id(workspace_id)
            if not target_gen_id:
                raise GenerationNotFoundError(f"No active generation for workspace {workspace_id}")

            if pause_after_resolve_hook is not None and attempt == 0:
                pause_after_resolve_hook(target_gen_id)

            lease = GenerationPinLease(self.leases_dir, target_gen_id)
            if not lease.acquire():
                time.sleep(0.005)
                continue

            conn: Optional[sqlite3.Connection] = None
            try:
                conn = sqlite3.connect(
                    f"file:{self.db_path}?mode=ro",
                    uri=True,
                    timeout=self.busy_timeout_ms / 1000.0,
                    isolation_level=None,
                    check_same_thread=False,
                )
                apply_sqlite_pragmas(conn, read_only=True, busy_timeout_ms=self.busy_timeout_ms)
                conn.execute("BEGIN DEFERRED;")

                if pinned_generation_id is None:
                    ag_row = conn.execute(
                        "SELECT generation_id FROM active_generation WHERE workspace_id = ?",
                        (workspace_id,),
                    ).fetchone()
                    rechecked_id = ag_row[0] if ag_row else None
                    if rechecked_id != target_gen_id:
                        conn.execute("ROLLBACK;")
                        conn.close()
                        conn = None
                        lease.release()
                        continue

                gen_row = conn.execute(
                    f"SELECT {cols} FROM generations WHERE generation_id = ?",
                    (target_gen_id,),
                ).fetchone()
                if gen_row is None:
                    raise GenerationNotFoundError(f"Generation {target_gen_id} no longer present")

                gen_info = self._row_to_generation_info(gen_row)
                if gen_info.status in (GenerationState.BUILDING, GenerationState.INVALID, GenerationState.QUARANTINED):
                    raise GenerationIntegrityError(
                        f"Refusing read from non-queryable generation {gen_info.generation_id} (status={gen_info.status.value})"
                    )
                if pinned_generation_id is None and gen_info.status != GenerationState.ACTIVE:
                    conn.execute("ROLLBACK;")
                    conn.close()
                    conn = None
                    lease.release()
                    continue

                if expected_source_snapshot_hash is not None and gen_info.source_snapshot_hash != expected_source_snapshot_hash:
                    raise GenerationIntegrityError(
                        f"Source snapshot mismatch for generation {gen_info.generation_id}: "
                        f"indexed={gen_info.source_snapshot_hash}, expected={expected_source_snapshot_hash}"
                    )
                if expected_config_fingerprint is not None and gen_info.config_fingerprint != expected_config_fingerprint:
                    raise GenerationIntegrityError(
                        f"Config fingerprint mismatch for generation {gen_info.generation_id}: "
                        f"indexed={gen_info.config_fingerprint}, expected={expected_config_fingerprint}"
                    )

                reader = PinnedGenerationReader(conn, lease, gen_info)
                try:
                    yield reader
                    return
                finally:
                    reader.close()
            except Exception:
                if conn is not None:
                    try:
                        conn.execute("ROLLBACK;")
                    except Exception:
                        pass
                    try:
                        conn.close()
                    except Exception:
                        pass
                lease.release()
                raise

        raise SemanticIndexError(
            f"Failed acquiring stable pinned read session for workspace {workspace_id} after {max_retries} retries"
        )

    def _prune_unlocked(self, workspace_id: str, max_retained: int) -> dict[str, list[str]]:
        conn = sqlite3.connect(str(self.db_path), isolation_level=None)
        deleted: list[str] = []
        skipped_pinned: list[str] = []
        try:
            apply_sqlite_pragmas(
                conn,
                read_only=False,
                busy_timeout_ms=self.busy_timeout_ms,
                synchronous_mode=self.synchronous_mode,
            )
            conn.execute("BEGIN IMMEDIATE;")

            active_row = conn.execute(
                "SELECT generation_id FROM active_generation WHERE workspace_id = ?",
                (workspace_id,),
            ).fetchone()
            active_id = active_row[0] if active_row else None

            # Delete INVALID first if unpinned
            invalid_rows = conn.execute(
                "SELECT generation_id FROM generations WHERE workspace_id = ? AND status = 'INVALID' ORDER BY created_at ASC",
                (workspace_id,),
            ).fetchall()
            for (gid,) in invalid_rows:
                if gid == active_id:
                    continue
                if is_generation_pinned(self.leases_dir, gid):
                    skipped_pinned.append(gid)
                    continue
                conn.execute("DELETE FROM generations WHERE generation_id = ?", (gid,))
                deleted.append(gid)

            # Prune oldest RETIRED beyond retention cap (keep ACTIVE + (max_retained - 1) retired)
            keep_retired = max(0, max_retained - (1 if active_id else 0))
            retired_rows = conn.execute(
                """
                SELECT generation_id FROM generations
                WHERE workspace_id = ? AND status = 'RETIRED'
                ORDER BY COALESCE(retired_at, created_at) DESC
                """,
                (workspace_id,),
            ).fetchall()
            for (gid,) in retired_rows[keep_retired:]:
                if gid == active_id:
                    continue
                if is_generation_pinned(self.leases_dir, gid):
                    skipped_pinned.append(gid)
                    continue
                conn.execute("DELETE FROM generations WHERE generation_id = ?", (gid,))
                deleted.append(gid)

            conn.execute("COMMIT;")
        except Exception:
            try:
                conn.execute("ROLLBACK;")
            except Exception:
                pass
            raise
        finally:
            conn.close()

        return {"deleted": deleted, "skipped_pinned": skipped_pinned}

    def prune_generations(
        self,
        workspace_id: str,
        *,
        max_retained: Optional[int] = None,
    ) -> dict[str, list[str]]:
        """Prune expired RETIRED and INVALID generations while never deleting ACTIVE or pinned generations."""
        if not self.db_path.exists():
            return {"deleted": [], "skipped_pinned": []}
        cap = self.max_retained_generations if max_retained is None else max(1, int(max_retained))
        with _WriterLock(self.writer_lock_path, timeout_sec=self.busy_timeout_ms / 1000.0):
            return self._prune_unlocked(workspace_id, cap)


# ---------------------------------------------------------------------------
# Read-Only Prototype Integration Facade (Disconnected from Production Engine)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PrototypeLookupResult:
    """Result returned by the Phase 12B.1 read-only prototype facade."""

    cache_hit: bool
    fallback_to_cold: bool
    reason: str
    generation_id: Optional[str] = None
    edges: tuple[UnifiedImpactEdge, ...] = ()
    symbols: tuple[IndexedSymbolRecord, ...] = ()


class SemanticIndexPrototypeReader:
    """Isolated read-only prototype reader demonstrating pinned snapshot consumption.

    Strictly disconnected from `UnifiedImpactEngine` production routing in Phase 12B.1.
    """

    def __init__(self, store: SemanticIndexStore, workspace_root: Path | str) -> None:
        self.store = store
        self.workspace_root = Path(workspace_root).resolve()
        self.workspace_id = canonical_workspace_id(self.workspace_root)

    def try_read_pinned_impact(
        self,
        *,
        source_snapshot: Optional[SourceSnapshot] = None,
        config_fingerprint: Optional[ConfigFingerprint] = None,
        target_uid: Optional[str] = None,
        allow_non_git_walk: bool = False,
    ) -> PrototypeLookupResult:
        """Attempt read-only lookup against the active generation, failing closed to cold fallback."""
        try:
            snap = source_snapshot or capture_source_snapshot(
                self.workspace_root, allow_non_git_walk=allow_non_git_walk
            )
            cfg = config_fingerprint or capture_config_fingerprint(self.workspace_root)
            src_hash = snap.digest()
            cfg_hash = cfg.digest()
        except Exception as e:
            return PrototypeLookupResult(
                cache_hit=False,
                fallback_to_cold=True,
                reason=f"FINGERPRINT_FAIL_CLOSED:{e}",
            )

        try:
            with self.store.open_pinned_read_session(
                self.workspace_id,
                expected_source_snapshot_hash=src_hash,
                expected_config_fingerprint=cfg_hash,
            ) as reader:
                edges = tuple(reader.get_edges(target_uid=target_uid))
                symbols = tuple(reader.get_symbols())
                return PrototypeLookupResult(
                    cache_hit=True,
                    fallback_to_cold=False,
                    reason="OK",
                    generation_id=reader.generation.generation_id,
                    edges=edges,
                    symbols=symbols,
                )
        except (GenerationNotFoundError, GenerationIntegrityError, SchemaMismatchError, IndexCorruptionError) as e:
            return PrototypeLookupResult(
                cache_hit=False,
                fallback_to_cold=True,
                reason=f"STORE_REJECTED_COLD_FALLBACK:{type(e).__name__}:{e}",
            )

