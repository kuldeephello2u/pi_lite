"""quarantine.py: Non-destructive diagnostic quarantine, schema validation, and crash recovery.

Design Invariants:
1. Never automatically delete the only recoverable copy of diagnostic / corrupted index data.
2. Schema mismatches and SQLite corruption trigger structured quarantine diagnostics + cold fallback.
3. Interrupted `BUILDING` generations discovered on startup are transitioned to `INVALID` without
   disturbing `active_generation`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
import shutil
import sqlite3
import struct
from typing import Any, Optional
import uuid

from .errors import IndexCorruptionError, QuarantineError, SchemaMismatchError
from .schema import SEMANTIC_INDEX_SCHEMA_VERSION, get_missing_tables

logger = logging.getLogger("pi_lite.semantic_index.quarantine")


@dataclass(frozen=True)
class QuarantineRecord:
    """Metadata describing a preserved non-destructive diagnostic quarantine artifact."""

    diagnostic_path: Path
    snapshot_dir: Optional[Path]
    reason: str
    db_path: Path
    observed_schema_version: Optional[str]
    expected_schema_version: str
    integrity_errors: tuple[str, ...] = ()
    preserved_files: tuple[str, ...] = ()
    created_at: str = ""


@dataclass(frozen=True)
class RecoveryReport:
    """Outcome of store health inspection and startup crash recovery."""

    healthy: bool
    fallback_to_cold: bool
    recovered_building_generations: tuple[str, ...] = ()
    quarantine_record: Optional[QuarantineRecord] = None
    reason: Optional[str] = None
    warnings: tuple[str, ...] = ()


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _sha256_file_safe(path: Path) -> Optional[str]:
    try:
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


def _prune_old_quarantine_snapshots(quarantine_dir: Path, max_snapshots: int) -> None:
    """Retain at most `max_snapshots` newest quarantine snapshots (never below 1)."""
    cap = max(1, int(max_snapshots))
    snaps = sorted(
        [p for p in quarantine_dir.iterdir() if p.is_dir() and p.name.startswith("snap_")],
        key=lambda p: p.stat().st_mtime_ns,
    )
    while len(snaps) > cap:
        oldest = snaps.pop(0)
        try:
            shutil.rmtree(oldest)
        except OSError as e:
            logger.warning("Failed removing expired quarantine snapshot %s: %s", oldest, e)


def quarantine_database(
    db_path: Path,
    reason: str,
    *,
    quarantine_dir: Optional[Path] = None,
    observed_schema_version: Optional[str] = None,
    integrity_errors: tuple[str, ...] = (),
    extra_metadata: Optional[dict[str, Any]] = None,
    max_snapshots: int = 2,
    move_corrupt_source: bool = False,
) -> QuarantineRecord:
    """Preserve non-destructive diagnostic JSON and raw DB/WAL/SHM snapshot before recovery.

    Never deletes the only recoverable copy of diagnostic data.
    """
    src_db = Path(db_path).resolve()
    q_root = Path(quarantine_dir or (src_db.parent / "quarantine")).resolve()
    q_root.mkdir(parents=True, exist_ok=True)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    nonce = uuid.uuid4().hex[:8]
    snap_dir = q_root / f"snap_{stamp}_{nonce}"
    snap_dir.mkdir(parents=True, exist_ok=True)

    preserved: list[str] = []
    file_hashes: dict[str, str] = {}
    sidecars = (src_db, Path(f"{src_db}-wal"), Path(f"{src_db}-shm"))
    try:
        for candidate in sidecars:
            if candidate.exists() and candidate.is_file():
                digest = _sha256_file_safe(candidate)
                if digest:
                    file_hashes[candidate.name] = digest
                dest = snap_dir / candidate.name
                shutil.copy2(candidate, dest)
                preserved.append(str(dest))
    except OSError as e:
        raise QuarantineError(f"Failed preserving quarantine snapshot for {src_db}: {e}") from e

    created_at = _utc_now_iso()
    diag_path = q_root / f"diag_{stamp}_{nonce}.json"
    diag_payload = {
        "created_at": created_at,
        "reason": reason,
        "db_path": str(src_db),
        "expected_schema_version": SEMANTIC_INDEX_SCHEMA_VERSION,
        "observed_schema_version": observed_schema_version,
        "integrity_errors": list(integrity_errors),
        "preserved_files": preserved,
        "file_sha256": file_hashes,
        "extra": extra_metadata or {},
    }
    try:
        diag_path.write_text(json.dumps(diag_payload, indent=2, sort_keys=True), encoding="utf-8")
    except OSError as e:
        raise QuarantineError(f"Failed writing quarantine diagnostic {diag_path}: {e}") from e

    # Only move source DB out of active slot AFTER verified snapshot + diagnostic JSON are durable on disk.
    if move_corrupt_source and preserved:
        for candidate in sidecars:
            if candidate.exists() and candidate.is_file():
                try:
                    candidate.unlink()
                except OSError:
                    pass

    _prune_old_quarantine_snapshots(q_root, max_snapshots=max_snapshots)

    return QuarantineRecord(
        diagnostic_path=diag_path,
        snapshot_dir=snap_dir if preserved else None,
        reason=reason,
        db_path=src_db,
        observed_schema_version=observed_schema_version,
        expected_schema_version=SEMANTIC_INDEX_SCHEMA_VERSION,
        integrity_errors=integrity_errors,
        preserved_files=tuple(preserved),
        created_at=created_at,
    )


def _inspect_wal_sidecars(db_path: Path) -> Optional[str]:
    """Validate SQLite WAL sidecar when non-empty and stable across a brief recheck.

    Note: `-shm` is a disposable shared-memory cache regenerated by SQLite (and transiently
    resized during `shmOpen`), so only persistent invalid `-wal` headers are flagged.
    """
    wal_path = Path(f"{db_path}-wal")
    for attempt in range(2):
        if not (wal_path.exists() and wal_path.is_file()):
            return None
        try:
            wal_size = wal_path.stat().st_size
        except OSError:
            return None
        if wal_size == 0:
            return None

        err: Optional[str] = None
        if wal_size < 32:
            err = f"TRUNCATED_WAL_HEADER:size={wal_size}"
        else:
            try:
                with open(wal_path, "rb") as f:
                    hdr = f.read(32)
            except OSError:
                return None
            if len(hdr) < 32:
                err = f"TRUNCATED_WAL_HEADER:size={len(hdr)}"
            else:
                magic, fmt_ver, page_size, _chk, _s1, _s2, _hc1, _hc2 = struct.unpack(">8I", hdr)
                if magic not in (0x377F0682, 0x377F0683):
                    err = f"INVALID_WAL_MAGIC:{hex(magic)}"
                elif fmt_ver != 3007000:
                    err = f"INVALID_WAL_FORMAT_VERSION:{fmt_ver}"
                elif page_size < 512 or page_size > 65536 or (page_size & (page_size - 1)) != 0:
                    err = f"INVALID_WAL_PAGE_SIZE:{page_size}"

        if err is None:
            return None
        if attempt == 0:
            import time
            time.sleep(0.01)
            continue
        return err
    return None


def verify_schema_and_integrity(
    db_path: Path,
    *,
    quarantine_dir: Optional[Path] = None,
    max_quarantine_snapshots: int = 2,
    auto_quarantine: bool = True,
) -> tuple[Optional[str], list[str]]:
    """Inspect existing SQLite store for schema compatibility and structural integrity.

    Raises SchemaMismatchError or IndexCorruptionError on invalid stores after preserving
    diagnostic quarantine evidence (when `auto_quarantine=True`).
    """
    p = Path(db_path).resolve()
    if not p.exists():
        return None, []

    if p.stat().st_size == 0:
        if auto_quarantine:
            quarantine_database(
                p,
                reason="ZERO_BYTE_DATABASE_FILE",
                quarantine_dir=quarantine_dir,
                max_snapshots=max_quarantine_snapshots,
            )
        raise IndexCorruptionError(f"Semantic index database at {p} is empty (0 bytes)")

    sidecar_err = _inspect_wal_sidecars(p)
    if sidecar_err is not None:
        if auto_quarantine:
            quarantine_database(
                p,
                reason=f"WAL_SIDECAR_CORRUPTION:{sidecar_err}",
                quarantine_dir=quarantine_dir,
                integrity_errors=(sidecar_err,),
                max_snapshots=max_quarantine_snapshots,
            )
        raise IndexCorruptionError(f"WAL/SHM sidecar error for {p}: {sidecar_err}")

    conn: Optional[sqlite3.Connection] = None
    try:
        conn = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=2.0, isolation_level=None)
        qc_rows = conn.execute("PRAGMA quick_check(10);").fetchall()
        qc_vals = [str(r[0]) for r in qc_rows]
        if qc_vals != ["ok"]:
            if auto_quarantine:
                quarantine_database(
                    p,
                    reason="SQLITE_QUICK_CHECK_FAILED",
                    quarantine_dir=quarantine_dir,
                    integrity_errors=tuple(qc_vals),
                    max_snapshots=max_quarantine_snapshots,
                )
            raise IndexCorruptionError(f"SQLite integrity check failed for {p}: {qc_vals}")

        observed_ver: Optional[str] = None
        try:
            row = conn.execute(
                "SELECT value FROM schema_info WHERE key = 'schema_version'"
            ).fetchone()
            observed_ver = row[0] if row else None
        except sqlite3.DatabaseError:
            observed_ver = None

        missing = get_missing_tables(conn)
        if missing:
            if auto_quarantine:
                quarantine_database(
                    p,
                    reason="MISSING_REQUIRED_SCHEMA_TABLES",
                    quarantine_dir=quarantine_dir,
                    observed_schema_version=observed_ver,
                    integrity_errors=tuple(f"missing_table:{t}" for t in missing),
                    max_snapshots=max_quarantine_snapshots,
                )
            raise SchemaMismatchError(
                f"Missing required tables in {p} (observed={observed_ver!r}, "
                f"expected={SEMANTIC_INDEX_SCHEMA_VERSION!r}): {missing}"
            )

        if observed_ver != SEMANTIC_INDEX_SCHEMA_VERSION:
            if auto_quarantine:
                quarantine_database(
                    p,
                    reason="SCHEMA_VERSION_MISMATCH",
                    quarantine_dir=quarantine_dir,
                    observed_schema_version=observed_ver,
                    max_snapshots=max_quarantine_snapshots,
                )
            raise SchemaMismatchError(
                f"Schema version mismatch in {p}: observed={observed_ver!r}, expected={SEMANTIC_INDEX_SCHEMA_VERSION!r}"
            )

        # Check foreign-key integrity
        fk_rows = conn.execute("PRAGMA foreign_key_check;").fetchall()
        if fk_rows:
            errs = tuple(str(r) for r in fk_rows[:10])
            if auto_quarantine:
                quarantine_database(
                    p,
                    reason="FOREIGN_KEY_CHECK_FAILED",
                    quarantine_dir=quarantine_dir,
                    observed_schema_version=observed_ver,
                    integrity_errors=errs,
                    max_snapshots=max_quarantine_snapshots,
                )
            raise IndexCorruptionError(f"Foreign key integrity violations in {p}: {errs}")

        return observed_ver, []
    except sqlite3.DatabaseError as e:
        if auto_quarantine:
            quarantine_database(
                p,
                reason=f"SQLITE_DATABASE_ERROR:{e}",
                quarantine_dir=quarantine_dir,
                integrity_errors=(str(e),),
                max_snapshots=max_quarantine_snapshots,
            )
        raise IndexCorruptionError(f"SQLite database error inspecting {p}: {e}") from e
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def recover_incomplete_building_generations(
    conn: sqlite3.Connection,
    *,
    reason: str = "INTERRUPTED_BUILD_RECOVERY",
) -> tuple[str, ...]:
    """Transition incomplete `BUILDING` rows to `INVALID` inside an immediate transaction."""
    recovered: list[str] = []
    conn.execute("BEGIN IMMEDIATE;")
    try:
        rows = conn.execute(
            "SELECT generation_id FROM generations WHERE status = 'BUILDING' ORDER BY created_at"
        ).fetchall()
        for (gen_id,) in rows:
            conn.execute(
                "UPDATE generations SET status = 'INVALID', status_reason = ? WHERE generation_id = ? AND status = 'BUILDING'",
                (reason, gen_id),
            )
            recovered.append(gen_id)
        conn.execute("COMMIT;")
    except Exception:
        try:
            conn.execute("ROLLBACK;")
        except Exception:
            pass
        raise
    return tuple(recovered)

