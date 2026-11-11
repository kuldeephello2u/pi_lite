"""Phase R2A: Versioned token-efficient MCP response presentation and generation-safe evidence pagination.

Provides:
- Deterministic offline BPE-proxy token estimation (explicitly labeled as an estimate).
- Versioned compact summary presentation (`r2a.summary.v1`) preserving all mandatory trust,
  provenance, answerability, partial-coverage, conflict, and warning metadata.
- Bounded immutable `EvidenceSnapshotStore` with live source-snapshot freshness checks,
  generation retirement tracking, workspace boundary enforcement, and HMAC-SHA256
  signed opaque cursors (`r2a.evidence.v1`).
- Shared compact presentation helpers for `analyze_unified_impact`, `analyze_impact`,
  and `scan_topology` while keeping default `verbosity="full"` completely unchanged.
"""
from __future__ import annotations

import base64
from collections import OrderedDict
import copy
from dataclasses import dataclass, field
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sys
import threading
import time
from typing import Any, Callable, Optional

from mcp_server.path_translator import is_subpath
from mcp_server.semantic_index.fingerprint import (
    canonical_workspace_id,
    capture_source_snapshot,
)

SUMMARY_SCHEMA_VERSION = "r2a.summary.v1"
EVIDENCE_SCHEMA_VERSION = "r2a.evidence.v1"
SUPPORTED_VERBOSITIES = frozenset({"full", "summary", "evidence"})
MAX_EVIDENCE_PAGE_SIZE = 100
DEFAULT_EVIDENCE_PAGE_SIZE = 25
DEFAULT_SNAPSHOT_TTL_SECONDS = 900.0
DEFAULT_MAX_SNAPSHOTS = 64
DEFAULT_MAX_SNAPSHOT_BYTES = 64 * 1024 * 1024
DEFAULT_MAX_SINGLE_SNAPSHOT_BYTES = 16 * 1024 * 1024

_EVIDENCE_REF_RE = re.compile(r"^ev_[a-f0-9]{24}$")
_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|[0-9]+|[^\sA-Za-z0-9_]|\s+")

_CONFLICT_TOKENS = ("conflict", "drift", "mismatch", "stale", "timeout", "partial")


class PresentationBudgetError(ValueError):
    """Raised when `max_output_tokens` is too small to retain mandatory trust/safety fields."""

    def __init__(self, message: str, minimum_required_tokens: int, requested_tokens: int) -> None:
        super().__init__(message)
        self.code = "BUDGET_TOO_SMALL_FOR_TRUST_METADATA"
        self.minimum_required_tokens = minimum_required_tokens
        self.requested_tokens = requested_tokens


class EvidenceAccessError(ValueError):
    """Fail-closed error raised on invalid, stale, retired, tampered, or cross-workspace evidence access."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def validate_presentation_options(
    verbosity: str,
    max_results: int | None,
    max_output_tokens: int | None,
    *,
    allowed_modes: frozenset[str] = SUPPORTED_VERBOSITIES,
) -> None:
    """Validate verbosity mode and presentation budget bounds fail-closed."""
    if verbosity not in allowed_modes:
        raise ValueError(
            f"Unsupported verbosity '{verbosity}'; expected one of {sorted(allowed_modes)}."
        )
    if max_results is not None and (isinstance(max_results, bool) or not isinstance(max_results, int) or max_results < 1):
        raise ValueError("max_results must be a positive integer (>= 1).")
    if max_output_tokens is not None and (isinstance(max_output_tokens, bool) or not isinstance(max_output_tokens, int) or max_output_tokens < 1):
        raise ValueError("max_output_tokens must be a positive integer (>= 1).")


def estimate_bpe_proxy_tokens(text: str) -> int:
    """Estimate token count using a deterministic BPE-proxy heuristic (best-effort estimate only)."""
    if not text:
        return 0
    total = 0
    for chunk in _TOKEN_RE.findall(text):
        if chunk.isspace():
            total += max(1, (len(chunk) + 7) // 8)
        elif chunk.isalnum() or "_" in chunk:
            total += max(1, (len(chunk) + 5) // 6)
        else:
            total += 1
    return total


def format_compact_json(data: Any) -> str:
    """Serialize JSON without unnecessary whitespace for compact presentation modes."""
    return json.dumps(data, separators=(",", ":"), sort_keys=True)


def _edge_sort_key(edge: dict[str, Any]) -> tuple[str, str, str, int, str, float]:
    attrs = edge.get("attributes") or {}
    line = attrs.get("line_number")
    try:
        line_int = int(line) if line is not None else 0
    except (TypeError, ValueError):
        line_int = 0
    return (
        str(edge.get("relationship", "")),
        str(edge.get("source", "")),
        str(edge.get("target", "")),
        line_int,
        str(edge.get("classification", "")),
        float(edge.get("confidence", 0.0)),
    )


def _infer_edge_provider(edge: dict[str, Any]) -> str:
    cls_name = str(edge.get("classification", "")).lower()
    rel = str(edge.get("relationship", "")).lower()
    if "doc" in cls_name or "doc" in rel:
        return "documentation"
    if "db" in cls_name or "table" in cls_name or "schema" in cls_name:
        return "database"
    if "service" in cls_name or "route" in cls_name or "topic" in cls_name or "rpc" in cls_name:
        return "topology"
    return "code"


def _split_symbol_and_path(raw: str) -> tuple[str, str]:
    """Split strings like 'src/a.py::fn' or 'symbol:Cls::fn@src/a.py' into (rel_path, symbol)."""
    text = raw.strip()
    if text.startswith("symbol:"):
        text = text[len("symbol:") :]
    if "@" in text:
        sym, path_part = text.split("@", 1)
        return path_part, sym
    if "::" in text:
        head, tail = text.split("::", 1)
        if "." in head or "/" in head or "\\" in head:
            return head, tail
    return "", text


def _estimate_deep_bytes(root_obj: Any) -> int:
    """Iteratively estimate retained Python heap bytes for nested snapshot edge structures."""
    seen: set[int] = set()
    stack: list[Any] = [root_obj]
    total = 0
    while stack:
        obj = stack.pop()
        obj_id = id(obj)
        if obj_id in seen:
            continue
        seen.add(obj_id)
        total += sys.getsizeof(obj)
        if isinstance(obj, dict):
            stack.extend(obj.keys())
            stack.extend(obj.values())
        elif isinstance(obj, (list, tuple, set, frozenset)):
            stack.extend(obj)
    return total


@dataclass(frozen=True)
class EvidenceSnapshot:
    """Immutable point-in-time snapshot of ordered impact edges for a single query/generation."""

    evidence_ref: str
    generation_id: str
    workspace_root: str
    workspace_id: str
    source_snapshot_hash: str
    analysis_mode: str
    query_signature: str
    edges: tuple[dict[str, Any], ...]
    providers_completed: tuple[str, ...]
    created_at_monotonic: float
    expires_at_monotonic: float
    estimated_bytes: int = 0
    bound_session_id: str | None = None
    retired: bool = False
    retired_reason: str | None = None


class EvidenceSnapshotStore:
    """Thread-safe count-, byte-, and TTL-bounded LRU snapshot store with live freshness checks."""

    def __init__(
        self,
        *,
        max_snapshots: int = DEFAULT_MAX_SNAPSHOTS,
        max_total_bytes: int = DEFAULT_MAX_SNAPSHOT_BYTES,
        max_single_snapshot_bytes: int = DEFAULT_MAX_SINGLE_SNAPSHOT_BYTES,
        ttl_seconds: float = DEFAULT_SNAPSHOT_TTL_SECONDS,
        signing_key: bytes | None = None,
        time_fn: Callable[[], float] | None = None,
    ) -> None:
        self._max_snapshots = max(1, int(max_snapshots))
        self._max_total_bytes = max(1024, int(max_total_bytes))
        self._max_single_snapshot_bytes = min(self._max_total_bytes, max(512, int(max_single_snapshot_bytes)))
        self._ttl_seconds = max(1.0, float(ttl_seconds))
        self._signing_key = signing_key if signing_key is not None else secrets.token_bytes(32)
        self._time_fn = time_fn if time_fn is not None else time.monotonic
        self._lock = threading.Lock()
        self._snapshots: OrderedDict[str, EvidenceSnapshot] = OrderedDict()
        self._active_by_scope: dict[tuple[str, str], str] = {}
        self._total_bytes = 0
        self._seq = 0
        self._last_reject_reason: str | None = None
        self._rejected_oversized_count = 0
        self._evicted_lru_count = 0
        self._expired_purged_count = 0

    def get_stats(self) -> dict[str, Any]:
        """Return live memory, count, and eviction telemetry for capacity auditing."""
        with self._lock:
            active_cnt = sum(1 for s in self._snapshots.values() if not s.retired)
            tomb_cnt = len(self._snapshots) - active_cnt
            return {
                "snapshot_count": len(self._snapshots),
                "active_count": active_cnt,
                "retired_tombstone_count": tomb_cnt,
                "total_bytes": self._total_bytes,
                "max_snapshots": self._max_snapshots,
                "max_total_bytes": self._max_total_bytes,
                "max_single_snapshot_bytes": self._max_single_snapshot_bytes,
                "ttl_seconds": self._ttl_seconds,
                "rejected_oversized_count": self._rejected_oversized_count,
                "evicted_lru_count": self._evicted_lru_count,
                "expired_purged_count": self._expired_purged_count,
            }

    @property
    def last_reject_reason(self) -> str | None:
        return self._last_reject_reason

    def _purge_expired_locked(self, now: float) -> None:
        expired_refs = [
            ref for ref, s in self._snapshots.items() if now > s.expires_at_monotonic
        ]
        for ref in expired_refs:
            s = self._snapshots.pop(ref)
            self._total_bytes = max(0, self._total_bytes - s.estimated_bytes)
            s_key = (s.workspace_root, s.query_signature)
            if self._active_by_scope.get(s_key) == ref:
                self._active_by_scope.pop(s_key, None)
            self._expired_purged_count += 1

    def _retire_snap_locked(self, ref: str, snap: EvidenceSnapshot, reason: str) -> None:
        # Release retained edge structures immediately on retirement; keep lightweight tombstone only
        freed = snap.estimated_bytes
        self._total_bytes = max(0, self._total_bytes - freed)
        self._snapshots[ref] = EvidenceSnapshot(
            evidence_ref=snap.evidence_ref,
            generation_id=snap.generation_id,
            workspace_root=snap.workspace_root,
            workspace_id=snap.workspace_id,
            source_snapshot_hash=snap.source_snapshot_hash,
            analysis_mode=snap.analysis_mode,
            query_signature=snap.query_signature,
            edges=(),
            providers_completed=snap.providers_completed,
            created_at_monotonic=snap.created_at_monotonic,
            expires_at_monotonic=snap.expires_at_monotonic,
            estimated_bytes=0,
            bound_session_id=snap.bound_session_id,
            retired=True,
            retired_reason=reason,
        )

    def create_snapshot(
        self,
        *,
        workspace_root: str,
        target_files: list[str],
        target_symbols: list[str],
        graph_edges: list[dict[str, Any]],
        analysis_mode: str,
        providers_completed: list[str],
        source_snapshot_hash: str | None,
        session_id: str | None = None,
    ) -> EvidenceSnapshot | None:
        """Register an immutable, memory-bounded snapshot when source verification succeeds; else fail closed."""
        if not source_snapshot_hash:
            self._last_reject_reason = "DURABLE_PAGINATION_UNAVAILABLE_UNVERIFIED_SOURCE"
            return None

        resolved_ws = str(Path(workspace_root).resolve())
        ws_id = canonical_workspace_id(resolved_ws)
        query_sig_obj = {
            "files": sorted(str(f) for f in target_files),
            "symbols": sorted(str(s) for s in target_symbols),
            "mode": analysis_mode,
        }
        query_sig = hashlib.sha256(format_compact_json(query_sig_obj).encode("utf-8")).hexdigest()[:24]

        sorted_edges = tuple(
            sorted(
                (
                    {
                        **copy.deepcopy(e),
                        "provider": e.get("provider") or _infer_edge_provider(e),
                    }
                    for e in graph_edges
                ),
                key=_edge_sort_key,
            )
        )
        snap_bytes = _estimate_deep_bytes(sorted_edges)
        if snap_bytes > self._max_single_snapshot_bytes or snap_bytes > self._max_total_bytes:
            with self._lock:
                self._rejected_oversized_count += 1
                self._last_reject_reason = "EVIDENCE_SNAPSHOT_EXCEEDS_MEMORY_BUDGET"
            return None

        edges_digest = hashlib.sha256(format_compact_json(sorted_edges).encode("utf-8")).hexdigest()
        gen_payload = f"{ws_id}|{source_snapshot_hash}|{query_sig}|{edges_digest}"
        generation_id = hashlib.sha256(gen_payload.encode("utf-8")).hexdigest()[:32]

        now = self._time_fn()
        with self._lock:
            self._last_reject_reason = None
            self._purge_expired_locked(now)
            self._seq += 1
            ref_digest = hashlib.sha256(f"{generation_id}:{self._seq}".encode("utf-8")).hexdigest()[:24]
            evidence_ref = f"ev_{ref_digest}"

            scope_key = (resolved_ws, query_sig)
            prev_ref = self._active_by_scope.get(scope_key)
            if prev_ref and prev_ref in self._snapshots:
                prev_snap = self._snapshots[prev_ref]
                if prev_snap.generation_id != generation_id and not prev_snap.retired:
                    self._retire_snap_locked(prev_ref, prev_snap, "SUPERSEDED_BY_NEWER_GENERATION")

            while self._snapshots and (
                len(self._snapshots) >= self._max_snapshots
                or (self._total_bytes + snap_bytes) > self._max_total_bytes
            ):
                evicted_ref, evicted_snap = self._snapshots.popitem(last=False)
                self._total_bytes = max(0, self._total_bytes - evicted_snap.estimated_bytes)
                s_key = (evicted_snap.workspace_root, evicted_snap.query_signature)
                if self._active_by_scope.get(s_key) == evicted_ref:
                    self._active_by_scope.pop(s_key, None)
                self._evicted_lru_count += 1

            snap = EvidenceSnapshot(
                evidence_ref=evidence_ref,
                generation_id=generation_id,
                workspace_root=resolved_ws,
                workspace_id=ws_id,
                source_snapshot_hash=source_snapshot_hash,
                analysis_mode=analysis_mode,
                query_signature=query_sig,
                edges=sorted_edges,
                providers_completed=tuple(providers_completed),
                created_at_monotonic=now,
                expires_at_monotonic=now + self._ttl_seconds,
                estimated_bytes=snap_bytes,
                bound_session_id=session_id or None,
            )
            self._snapshots[evidence_ref] = snap
            self._snapshots.move_to_end(evidence_ref)
            self._total_bytes += snap_bytes
            self._active_by_scope[scope_key] = evidence_ref

        return snap

    def retire_generation(self, evidence_ref: str, reason: str = "RETIRED_BY_CALLER") -> bool:
        """Explicitly retire a generation and release its retained edge payload."""
        with self._lock:
            snap = self._snapshots.get(evidence_ref)
            if snap is None:
                return False
            self._retire_snap_locked(evidence_ref, snap, reason)
            return True

    def sign_cursor(
        self,
        *,
        evidence_ref: str,
        generation_id: str,
        workspace_id: str,
        offset: int,
        page_size: int,
        filter_key: str,
    ) -> str:
        """Issue an opaque HMAC-SHA256 authenticated pagination cursor."""
        payload = {
            "v": 1,
            "ref": evidence_ref,
            "gen": generation_id,
            "ws": workspace_id,
            "off": offset,
            "ps": page_size,
            "flt": filter_key,
        }
        raw = format_compact_json(payload).encode("utf-8")
        b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
        sig = hmac.new(self._signing_key, b64.encode("ascii"), hashlib.sha256).hexdigest()
        return f"v1.{b64}.{sig}"

    def _verify_and_decode_cursor(self, cursor: str) -> dict[str, Any]:
        if not isinstance(cursor, str) or cursor.count(".") != 2:
            raise EvidenceAccessError("INVALID_OR_TAMPERED_CURSOR", "Malformed cursor format.")
        ver, b64, sig = cursor.split(".", 2)
        if ver != "v1" or not b64 or not sig:
            raise EvidenceAccessError("INVALID_OR_TAMPERED_CURSOR", "Unsupported cursor version or empty payload.")
        expected_sig = hmac.new(self._signing_key, b64.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected_sig):
            raise EvidenceAccessError("INVALID_OR_TAMPERED_CURSOR", "Cursor integrity verification failed.")
        padded = b64 + "=" * (-len(b64) % 4)
        try:
            decoded = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        except Exception as exc:
            raise EvidenceAccessError("INVALID_OR_TAMPERED_CURSOR", f"Cursor decode failure: {exc}") from exc
        if not isinstance(decoded, dict) or decoded.get("v") != 1:
            raise EvidenceAccessError("INVALID_OR_TAMPERED_CURSOR", "Invalid decoded cursor payload.")
        return decoded

    def fetch_page(
        self,
        *,
        evidence_ref: str,
        cursor: str | None = None,
        page_size: int = DEFAULT_EVIDENCE_PAGE_SIZE,
        relationship: str | None = None,
        min_confidence: float | None = None,
        workspace: str | None = None,
        raw_workspace_arg: str | None = None,
        session_id: str | None = None,
        allowed_workspace_roots: tuple[str, ...] | None = None,
    ) -> dict[str, Any]:
        """Validate boundary, freshness, generation, session, and cursor integrity; return deterministic edge page."""
        if not isinstance(evidence_ref, str) or not _EVIDENCE_REF_RE.match(evidence_ref):
            raise EvidenceAccessError(
                "INVALID_EVIDENCE_REF",
                "Invalid evidence_ref format; raw file paths and arbitrary strings are rejected.",
            )

        if not isinstance(page_size, int) or isinstance(page_size, bool) or page_size < 1 or page_size > MAX_EVIDENCE_PAGE_SIZE:
            raise EvidenceAccessError(
                "INVALID_PAGE_SIZE",
                f"page_size must be an integer between 1 and {MAX_EVIDENCE_PAGE_SIZE}.",
            )

        if min_confidence is not None and (min_confidence < 0.0 or min_confidence > 1.0):
            raise EvidenceAccessError("INVALID_FILTER", "min_confidence must be between 0.0 and 1.0.")

        # Validate caller-supplied workspace before store lookup so null/symlink escapes fail closed early
        check_ws = raw_workspace_arg if raw_workspace_arg is not None else workspace
        if check_ws is not None:
            if "\x00" in check_ws:
                raise EvidenceAccessError("WORKSPACE_BOUNDARY_VIOLATION", "Invalid workspace path.")
            ws_norm_abs = os.path.normpath(os.path.abspath(check_ws))
            if raw_workspace_arg is not None and os.path.islink(ws_norm_abs):
                raise EvidenceAccessError(
                    "WORKSPACE_BOUNDARY_VIOLATION",
                    "Symlinked workspace roots are rejected for evidence retrieval.",
                )
            caller_ws_resolved = str(Path(check_ws).resolve())
            if allowed_workspace_roots:
                if not any(
                    is_subpath(os.path.abspath(allowed_root), ws_norm_abs)
                    and is_subpath(str(Path(allowed_root).resolve()), caller_ws_resolved)
                    for allowed_root in allowed_workspace_roots
                ):
                    raise EvidenceAccessError(
                        "WORKSPACE_BOUNDARY_VIOLATION",
                        "Requested workspace is outside authorized workspace boundaries.",
                    )
        else:
            caller_ws_resolved = None

        now = self._time_fn()
        with self._lock:
            snap = self._snapshots.get(evidence_ref)
            if snap is not None and not snap.retired and now <= snap.expires_at_monotonic:
                self._snapshots.move_to_end(evidence_ref)

        if snap is None:
            raise EvidenceAccessError(
                "MISSING_OR_EXPIRED_EVIDENCE",
                f"Evidence snapshot '{evidence_ref}' was not found or has been evicted.",
            )
        if snap.retired:
            raise EvidenceAccessError(
                "RETIRED_GENERATION",
                f"Evidence generation '{snap.generation_id}' is retired ({snap.retired_reason}).",
            )
        if now > snap.expires_at_monotonic:
            with self._lock:
                cur_s = self._snapshots.get(evidence_ref)
                if cur_s is not None and now > cur_s.expires_at_monotonic:
                    self._snapshots.pop(evidence_ref, None)
                    self._total_bytes = max(0, self._total_bytes - cur_s.estimated_bytes)
                    s_key = (cur_s.workspace_root, cur_s.query_signature)
                    if self._active_by_scope.get(s_key) == evidence_ref:
                        self._active_by_scope.pop(s_key, None)
                    self._expired_purged_count += 1
            raise EvidenceAccessError(
                "EXPIRED_EVIDENCE",
                f"Evidence snapshot '{evidence_ref}' exceeded its TTL and expired.",
            )

        if caller_ws_resolved is not None and caller_ws_resolved != snap.workspace_root:
            raise EvidenceAccessError(
                "WORKSPACE_MISMATCH",
                "Requested or active workspace does not match the snapshot's bound workspace.",
            )

        if allowed_workspace_roots:
            if not any(
                is_subpath(str(Path(allowed_root).resolve()), snap.workspace_root)
                for allowed_root in allowed_workspace_roots
            ):
                raise EvidenceAccessError(
                    "WORKSPACE_BOUNDARY_VIOLATION",
                    "Snapshot workspace is outside authorized workspace boundaries.",
                )

        if snap.bound_session_id and session_id != snap.bound_session_id:
            raise EvidenceAccessError(
                "SESSION_MISMATCH",
                "Caller session_id does not match the snapshot's bound session.",
            )

        if not Path(snap.workspace_root).is_dir():
            raise EvidenceAccessError(
                "WORKSPACE_UNAVAILABLE",
                f"Snapshot workspace directory no longer exists: {snap.workspace_root}",
            )

        # Re-verify live source snapshot freshness (fail closed on any edit since snapshot creation)
        live_snap = capture_source_snapshot(snap.workspace_root, allow_non_git_walk=True, git_timeout_sec=1.5)
        if not live_snap.is_valid:
            raise EvidenceAccessError(
                "SOURCE_VERIFICATION_FAILED",
                f"Cannot verify live workspace state: {live_snap.invalid_reason}",
            )
        if live_snap.digest() != snap.source_snapshot_hash:
            self.retire_generation(evidence_ref, reason="SOURCE_MODIFIED")
            raise EvidenceAccessError(
                "STALE_SOURCE_SNAPSHOT",
                "Workspace files changed since summary generation; re-run analyze_unified_impact.",
            )

        filter_obj = {
            "rel": relationship or "",
            "min_conf": round(float(min_confidence), 6) if min_confidence is not None else None,
        }
        filter_key = hashlib.sha256(format_compact_json(filter_obj).encode("utf-8")).hexdigest()[:16]

        filtered: list[dict[str, Any]] = []
        for edge in snap.edges:
            if relationship and edge.get("relationship") != relationship:
                continue
            if min_confidence is not None and float(edge.get("confidence", 0.0)) < min_confidence:
                continue
            filtered.append(copy.deepcopy(edge))

        total_eligible = len(filtered)
        offset = 0
        if cursor is not None:
            cur = self._verify_and_decode_cursor(cursor)
            if cur.get("ref") != evidence_ref:
                raise EvidenceAccessError("CURSOR_EVIDENCE_MISMATCH", "Cursor belongs to a different evidence_ref.")
            if cur.get("gen") != snap.generation_id:
                raise EvidenceAccessError("STALE_CURSOR_GENERATION", "Cursor belongs to a different generation.")
            if cur.get("ws") != snap.workspace_id:
                raise EvidenceAccessError("CURSOR_WORKSPACE_MISMATCH", "Cursor belongs to a different workspace.")
            if cur.get("flt") != filter_key:
                raise EvidenceAccessError("CURSOR_FILTER_MISMATCH", "Cursor filter parameters do not match request.")
            raw_off = cur.get("off")
            if not isinstance(raw_off, int) or isinstance(raw_off, bool) or raw_off < 0 or raw_off > total_eligible:
                raise EvidenceAccessError("CURSOR_OUT_OF_BOUNDS", "Cursor offset is outside eligible edge bounds.")
            offset = raw_off

        page_edges = filtered[offset : offset + page_size]
        next_offset = offset + len(page_edges)
        has_more = next_offset < total_eligible
        next_cursor = (
            self.sign_cursor(
                evidence_ref=evidence_ref,
                generation_id=snap.generation_id,
                workspace_id=snap.workspace_id,
                offset=next_offset,
                page_size=page_size,
                filter_key=filter_key,
            )
            if has_more
            else None
        )

        return {
            "schema_version": EVIDENCE_SCHEMA_VERSION,
            "evidence_ref": snap.evidence_ref,
            "generation_id": snap.generation_id,
            "source_snapshot_hash": snap.source_snapshot_hash,
            "analysis_mode": snap.analysis_mode,
            "freshness": "FRESH_LIVE_SNAPSHOT",
            "page": {
                "offset": offset,
                "page_size": page_size,
                "returned": len(page_edges),
                "total_eligible": total_eligible,
                "has_more": has_more,
                "next_cursor": next_cursor,
            },
            "filters": {
                "relationship": relationship,
                "min_confidence": min_confidence,
            },
            "edges": page_edges,
        }


# Process-scoped bounded LRU store for ephemeral live-analysis evidence pagination
DEFAULT_EVIDENCE_STORE = EvidenceSnapshotStore()


def _group_top_affected(
    report_dict: dict[str, Any],
    top_k: int,
) -> tuple[list[str], dict[str, Any]]:
    """Build path-deduplicated top callers, tests, uncertain samples, and multi-domain highlights."""
    path_index: dict[str, int] = {}
    paths: list[str] = []

    def _pidx(path_str: str) -> int:
        if path_str not in path_index:
            path_index[path_str] = len(paths)
            paths.append(path_str)
        return path_index[path_str]

    if top_k <= 0:
        return paths, {"callers": [], "tests": [], "uncertain": [], "domains": {}}

    impacted_code = report_dict.get("impacted_code") or {}
    edges = report_dict.get("graph_edges") or []

    # Group verified direct calls by (caller_path, caller_symbol) keeping exact line numbers
    caller_groups: dict[tuple[str, str], list[int]] = {}
    for e in sorted(edges, key=_edge_sort_key):
        if e.get("relationship") == "calls" and not e.get("is_conditional") and float(e.get("confidence", 1.0)) >= 0.9:
            p_str, sym = _split_symbol_and_path(str(e.get("source", "")))
            line = (e.get("attributes") or {}).get("line_number")
            lines = caller_groups.setdefault((p_str, sym), [])
            if isinstance(line, int) and line not in lines:
                lines.append(line)

    callers_out: list[dict[str, Any]] = []
    if caller_groups:
        for (p_str, sym), lines in list(caller_groups.items())[:top_k]:
            item: dict[str, Any] = {"p": _pidx(p_str), "sym": sym, "n": max(1, len(lines))}
            if lines:
                item["lines"] = sorted(lines)[:5]
            callers_out.append(item)
    else:
        for c_str in (impacted_code.get("direct_callers") or [])[:top_k]:
            p_str, sym = _split_symbol_and_path(str(c_str))
            callers_out.append({"p": _pidx(p_str), "sym": sym, "n": 1})

    tests_out: list[dict[str, Any]] = []
    for t_str in (impacted_code.get("tests_affected") or [])[:top_k]:
        p_str, sym = _split_symbol_and_path(str(t_str))
        tests_out.append({"p": _pidx(p_str), "sym": sym})

    uncertain_out: list[dict[str, Any]] = []
    for e in sorted(edges, key=_edge_sort_key):
        is_cond = bool(e.get("is_conditional"))
        is_dyn = e.get("relationship") == "dispatches_indirect" or "heuristic" in str(e.get("classification", "")).lower()
        low_conf = float(e.get("confidence", 1.0)) < 0.95
        if is_cond or is_dyn or low_conf:
            p_str, sym = _split_symbol_and_path(str(e.get("source", "")))
            uncertain_out.append(
                {
                    "p": _pidx(p_str),
                    "sym": sym,
                    "rel": e.get("relationship"),
                    "conf": e.get("confidence"),
                    "tier": e.get("tier"),
                    "cond": is_cond,
                }
            )
            if len(uncertain_out) >= top_k:
                break

    domains: dict[str, Any] = {}
    for key in ("impacted_services", "impacted_routes", "impacted_databases", "impacted_docs"):
        vals = report_dict.get(key) or []
        if vals:
            domains[key] = vals[: min(top_k, 5)]

    return paths, {
        k: v
        for k, v in (
            ("callers", callers_out),
            ("tests", tests_out),
            ("uncertain", uncertain_out),
            ("domains", domains),
        )
        if v
    }


def build_unified_impact_summary_payload(
    *,
    report_dict: dict[str, Any],
    summary_text: str,
    workspace_root: str,
    risk_level: str,
    actions: list[str],
    verbosity: str,
    max_results: int | None = None,
    max_output_tokens: int | None = None,
    store: EvidenceSnapshotStore | None = None,
    analysis_mode: str = "LIVE_COLD_AST",
    session_id: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build `r2a.summary.v1` or `r2a.evidence.v1` structured data & metadata for `analyze_unified_impact`.

    Never removes mandatory trust, conflict, provenance, or incomplete-analysis metadata under budget pressure.
    """
    active_store = store or DEFAULT_EVIDENCE_STORE
    edges = report_dict.get("graph_edges") or []
    impacted_code = report_dict.get("impacted_code") or {}
    warnings = report_dict.get("warnings") or []
    unresolved = report_dict.get("unresolved_callsites") or []
    providers_completed = list(report_dict.get("providers_completed") or [])
    providers_failed = list(report_dict.get("providers_failed") or [])

    live_snap = capture_source_snapshot(workspace_root, allow_non_git_walk=True, git_timeout_sec=1.5)
    snap_hash = live_snap.digest() if live_snap.is_valid else None
    ev_snap = active_store.create_snapshot(
        workspace_root=workspace_root,
        target_files=list(report_dict.get("target_files") or []),
        target_symbols=list(report_dict.get("target_symbols") or []),
        graph_edges=edges,
        analysis_mode=analysis_mode,
        providers_completed=providers_completed,
        source_snapshot_hash=snap_hash,
        session_id=session_id,
    )

    rel_counts: dict[str, int] = {}
    tier_counts: dict[str, int] = {}
    dyn_count = 0
    cond_count = 0
    for e in edges:
        rel = str(e.get("relationship", "unknown"))
        tier = str(e.get("tier", "unknown"))
        rel_counts[rel] = rel_counts.get(rel, 0) + 1
        tier_counts[tier] = tier_counts.get(tier, 0) + 1
        if rel == "dispatches_indirect" or "dynamic" in str(e.get("classification", "")).lower():
            dyn_count += 1
        if e.get("is_conditional") or "conditional" in str(e.get("classification", "")).lower():
            cond_count += 1

    warning_codes = [str(w.get("code")) for w in warnings if isinstance(w, dict) and w.get("code")]
    warnings_compact = [
        {
            "code": w.get("code"),
            "severity": w.get("severity", "warning"),
            "msg": str(w.get("message", ""))[:160],
        }
        for w in warnings
        if isinstance(w, dict)
    ]
    conflict_count = sum(
        1
        for wc in warning_codes
        if any(tok in wc.lower() for tok in _CONFLICT_TOKENS)
    ) + (1 if report_dict.get("answerability") == "PARTIAL_DYNAMIC_GAP" else 0)

    if ev_snap is not None:
        provenance_block: dict[str, Any] = {
            "source_snapshot_hash": ev_snap.source_snapshot_hash[:16],
            "generation_id": ev_snap.generation_id,
            "freshness": "FRESH_LIVE_SNAPSHOT",
            "durable_pagination_available": True,
            "ephemeral_snapshot": True,
            "ttl_seconds": int(active_store._ttl_seconds),
        }
        evidence_block: dict[str, Any] = {
            "available": True,
            "evidence_ref": ev_snap.evidence_ref,
            "generation_id": ev_snap.generation_id,
            "total_edges": len(ev_snap.edges),
            "next_step": f"get_impact_evidence(evidence_ref='{ev_snap.evidence_ref}')" if len(ev_snap.edges) > 0 else None,
        }
    else:
        reject_reason = (
            active_store.last_reject_reason
            or live_snap.invalid_reason
            or "SNAPSHOT_UNAVAILABLE"
        )
        is_budget_reject = reject_reason == "EVIDENCE_SNAPSHOT_EXCEEDS_MEMORY_BUDGET"
        provenance_block = {
            "source_snapshot_hash": snap_hash[:16] if snap_hash else None,
            "generation_id": None,
            "freshness": "FRESH_LIVE_SNAPSHOT" if is_budget_reject else "UNVERIFIED",
            "durable_pagination_available": False,
            "unverified_reason": None if is_budget_reject else reject_reason,
        }
        evidence_block = {
            "available": False,
            "evidence_ref": None,
            "total_edges": len(edges),
            "reason": reject_reason if is_budget_reject else "DURABLE_PAGINATION_UNAVAILABLE_UNVERIFIED_SOURCE",
        }

    direct_callers = impacted_code.get("direct_callers") or []
    tests_affected = impacted_code.get("tests_affected") or []
    heuristics = impacted_code.get("heuristic_candidates") or []

    def _assemble(top_k: int) -> tuple[dict[str, Any], bool]:
        if verbosity == "evidence":
            page_k = min(MAX_EVIDENCE_PAGE_SIZE, max(0, top_k))
            shown_edges = (list(ev_snap.edges[:page_k]) if ev_snap else sorted(edges, key=_edge_sort_key)[:page_k])
            next_cur = None
            if ev_snap is not None and page_k < len(ev_snap.edges):
                next_cur = active_store.sign_cursor(
                    evidence_ref=ev_snap.evidence_ref,
                    generation_id=ev_snap.generation_id,
                    workspace_id=ev_snap.workspace_id,
                    offset=page_k,
                    page_size=page_k if page_k > 0 else DEFAULT_EVIDENCE_PAGE_SIZE,
                    filter_key=hashlib.sha256(b'{"min_conf":null,"rel":""}').hexdigest()[:16],
                )
            pres_truncated = len(shown_edges) < len(edges)
            payload_body: dict[str, Any] = {
                "schema_version": EVIDENCE_SCHEMA_VERSION,
                "query": {
                    "files": report_dict.get("target_files", []),
                    "symbols": report_dict.get("target_symbols", []),
                    "workspace": workspace_root,
                },
                "analysis_mode": analysis_mode,
                "provenance": provenance_block,
                "answerability": report_dict.get("answerability", "COMPLETE"),
                "trust": {
                    "is_partial": bool(report_dict.get("is_partial", False)),
                    "semantic_truncated": bool(report_dict.get("truncated", False)),
                    "presentation_truncated": pres_truncated,
                    "providers_completed": providers_completed,
                    "providers_failed": providers_failed,
                    "conflict_count": conflict_count,
                    "warning_codes": warning_codes,
                    "warnings": warnings_compact,
                    "unresolved_callsite_count": len(unresolved),
                },
                "counts": {
                    "verified_callers": len(direct_callers),
                    "tests_affected": len(tests_affected),
                    "dynamic_or_indirect": dyn_count,
                    "conditional_candidates": cond_count,
                    "heuristic_candidates": len(heuristics),
                    "unresolved_callsites": len(unresolved),
                    "edges_total": len(edges),
                    "edges_returned": len(shown_edges),
                    "edges_by_relationship": rel_counts,
                },
                "confidence": {
                    "report_confidence": 0.95,
                    "risk_level": risk_level,
                    "risk_score": report_dict.get("risk_score", 0.0),
                    "resolution_distribution": report_dict.get("resolution_distribution", {}),
                    "tiers": tier_counts,
                },
                "evidence": {
                    **evidence_block,
                    "returned": len(shown_edges),
                    "has_more": pres_truncated,
                    "next_cursor": next_cur,
                },
                "edges": shown_edges,
            }
            return payload_body, pres_truncated

        path_table, top_affected = _group_top_affected(report_dict, top_k)
        shown_total = (
            len(top_affected.get("callers", []))
            + len(top_affected.get("tests", []))
            + len(top_affected.get("uncertain", []))
        )
        total_available = len(direct_callers) + len(tests_affected) + len(edges)
        pres_truncated = total_available > shown_total
        trust_block: dict[str, Any] = {
            "is_partial": bool(report_dict.get("is_partial", False)),
            "semantic_truncated": bool(report_dict.get("truncated", False)),
            "presentation_truncated": pres_truncated,
            "providers_completed": providers_completed,
            "providers_failed": providers_failed,
            "conflict_count": conflict_count,
            "warning_codes": warning_codes,
        }
        if warnings_compact:
            trust_block["warnings"] = warnings_compact
        payload_body = {
            "schema_version": SUMMARY_SCHEMA_VERSION,
            "query": {
                "files": report_dict.get("target_files", []),
                "symbols": report_dict.get("target_symbols", []),
            },
            "analysis_mode": analysis_mode,
            "provenance": provenance_block,
            "answerability": report_dict.get("answerability", "COMPLETE"),
            "trust": trust_block,
            "counts": {
                "verified_callers": len(direct_callers),
                "tests_affected": len(tests_affected),
                "dynamic_or_indirect": dyn_count,
                "conditional_candidates": cond_count,
                "heuristic_candidates": len(heuristics),
                "unresolved_callsites": len(unresolved),
                "edges_total": len(edges),
                "edges_by_relationship": rel_counts,
            },
            "confidence": {
                "report_confidence": 0.95,
                "risk_level": risk_level,
                "risk_score": report_dict.get("risk_score", 0.0),
                "tiers": tier_counts,
            },
            "paths": path_table,
            "top_affected": top_affected,
            "evidence": evidence_block,
        }
        if unresolved and top_k > 0:
            payload_body["unresolved_sample"] = unresolved[: min(top_k, 5)]
        return payload_body, pres_truncated

    default_k = DEFAULT_EVIDENCE_PAGE_SIZE if verbosity == "evidence" else 5
    start_k = max_results if max_results is not None else default_k
    candidate_ks = [start_k]
    if max_output_tokens is not None:
        for fallback_k in (min(start_k, 10), min(start_k, 5), min(start_k, 3), 1, 0):
            if fallback_k not in candidate_ks:
                candidate_ks.append(fallback_k)

    chosen_data: dict[str, Any] | None = None
    chosen_truncated = False
    chosen_est_tokens = 0
    min_required_tokens = 0

    for k in candidate_ks:
        cand_data, pres_trunc = _assemble(k)
        envelope = {
            "summary": summary_text,
            "insight": {"risk": risk_level, "confidence": 0.95, "scope": "repo"},
            "data": cand_data,
            "actions": actions,
            "meta": {
                "tool": "analyze_unified_impact",
                "verbosity": verbosity,
                "presentation_truncated": pres_trunc,
                "token_estimator": "bpe_proxy_v1",
            },
        }
        est = estimate_bpe_proxy_tokens(format_compact_json(envelope))
        min_required_tokens = est
        if max_output_tokens is None or est <= max_output_tokens:
            chosen_data = cand_data
            chosen_truncated = pres_trunc
            chosen_est_tokens = est
            break

    if chosen_data is None:
        assert max_output_tokens is not None
        raise PresentationBudgetError(
            f"max_output_tokens={max_output_tokens} is too small to preserve mandatory trust, provenance, and warning metadata "
            f"(minimum estimated bpe_proxy_v1 tokens required: {min_required_tokens}).",
            minimum_required_tokens=min_required_tokens,
            requested_tokens=max_output_tokens,
        )

    meta_extra: dict[str, Any] = {
        "verbosity": verbosity,
        "presentation_truncated": chosen_truncated,
        "estimated_output_tokens": chosen_est_tokens,
        "token_estimator": "bpe_proxy_v1",
        "budget_enforcement": "best_effort_bpe_proxy" if max_output_tokens is not None else "none",
    }
    if max_output_tokens is not None:
        meta_extra["budget_requested_tokens"] = max_output_tokens
    return chosen_data, meta_extra


def build_compact_file_or_symbol_impact(
    *,
    raw_data: dict[str, Any],
    summary_text: str,
    scope: str,
    risk_level: str,
    actions: list[str],
    max_results: int | None = None,
    max_output_tokens: int | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Shared compact presentation contract (`r2a.summary.v1`) for `analyze_impact`."""
    nodes = list(raw_data.get("impacted_nodes") or raw_data.get("nodes") or raw_data.get("affected") or [])
    warnings = list(raw_data.get("warnings") or [])
    per_sym = raw_data.get("per_symbol_summary") or {}
    top_k = max_results if max_results is not None else 10

    def _assemble(k: int) -> tuple[dict[str, Any], bool]:
        shown = nodes[:k] if k > 0 else []
        compact_nodes = [
            {
                "sym": n.get("symbol") or n.get("name"),
                "file": n.get("file_path") or n.get("file"),
                "rel": n.get("relation"),
                "dist": n.get("distance"),
            }
            for n in shown
            if isinstance(n, dict)
        ]
        pres_trunc = len(shown) < len(nodes)
        payload_body = {
            "schema_version": SUMMARY_SCHEMA_VERSION,
            "input_type": raw_data.get("input_type", scope),
            "normalized_path": raw_data.get("normalized_path"),
            "status": raw_data.get("status", "COMMITTED"),
            "source_layer": raw_data.get("source_layer", "working_tree"),
            "trust": {
                "presentation_truncated": pres_trunc,
                "warnings": warnings,
                "blast_radius": raw_data.get("blast_radius"),
            },
            "counts": {
                "symbols_analyzed": len(raw_data.get("symbols_analyzed") or per_sym),
                "impacted_nodes_total": len(nodes),
                "impacted_nodes_returned": len(compact_nodes),
            },
            "aggregate_risk_score": raw_data.get("aggregate_risk_score", 0.0),
            "top_impacted": compact_nodes,
        }
        return payload_body, pres_trunc

    return _apply_best_effort_budget(
        assemble_fn=_assemble,
        summary_text=summary_text,
        risk_level=risk_level,
        confidence=0.9,
        scope=scope,
        actions=actions,
        tool_name="analyze_impact",
        start_k=top_k,
        max_output_tokens=max_output_tokens,
    )


def build_compact_topology_summary(
    *,
    topo: dict[str, Any],
    summary_text: str,
    actions: list[str],
    max_results: int | None = None,
    max_output_tokens: int | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Shared compact presentation contract (`r2a.summary.v1`) for `scan_topology`."""
    services = list(topo.get("services") or [])
    routes = list(topo.get("http_routes") or [])
    rpcs = list(topo.get("proto_rpcs") or [])
    topics = list(topo.get("topics") or [])
    entities = list(topo.get("entities") or [])
    relationships = list(topo.get("relationships") or [])
    diagnostics = list(topo.get("diagnostics") or [])
    top_k = max_results if max_results is not None else 10

    def _assemble(k: int) -> tuple[dict[str, Any], bool]:
        pres_trunc = any(
            len(lst) > k
            for lst in (services, routes, rpcs, topics, entities, relationships)
        )
        payload_body = {
            "schema_version": SUMMARY_SCHEMA_VERSION,
            "root": topo.get("root"),
            "trust": {
                "semantic_truncated": bool(topo.get("truncated", False)),
                "presentation_truncated": pres_trunc,
                "files_scanned": topo.get("files_scanned", 0),
                "diagnostics_count": len(diagnostics),
                "diagnostics_sample": diagnostics[: min(k, 5)],
            },
            "counts": {
                "services": len(services),
                "http_routes": len(routes),
                "proto_rpcs": len(rpcs),
                "topics": len(topics),
                "deployments": len(topo.get("deployments") or []),
                "entities": topo.get("entities_total", len(entities)),
                "relationships": topo.get("relationships_total", len(relationships)),
            },
            "top_services": services[:k],
            "top_routes": routes[:k],
            "top_topics": topics[:k],
        }
        return payload_body, pres_trunc

    return _apply_best_effort_budget(
        assemble_fn=_assemble,
        summary_text=summary_text,
        risk_level="medium" if topo.get("truncated") else "low",
        confidence=0.95,
        scope="repo",
        actions=actions,
        tool_name="scan_topology",
        start_k=top_k,
        max_output_tokens=max_output_tokens,
    )


def _apply_best_effort_budget(
    *,
    assemble_fn: Callable[[int], tuple[dict[str, Any], bool]],
    summary_text: str,
    risk_level: str,
    confidence: float,
    scope: str,
    actions: list[str],
    tool_name: str,
    start_k: int,
    max_output_tokens: int | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    candidate_ks = [start_k]
    if max_output_tokens is not None:
        for fallback_k in (min(start_k, 5), min(start_k, 3), 1, 0):
            if fallback_k not in candidate_ks:
                candidate_ks.append(fallback_k)

    min_required = 0
    for k in candidate_ks:
        data_body, pres_trunc = assemble_fn(k)
        env = {
            "summary": summary_text,
            "insight": {"risk": risk_level, "confidence": confidence, "scope": scope},
            "data": data_body,
            "actions": actions,
            "meta": {
                "tool": tool_name,
                "verbosity": "summary",
                "presentation_truncated": pres_trunc,
                "token_estimator": "bpe_proxy_v1",
            },
        }
        est = estimate_bpe_proxy_tokens(format_compact_json(env))
        min_required = est
        if max_output_tokens is None or est <= max_output_tokens:
            meta_extra: dict[str, Any] = {
                "verbosity": "summary",
                "presentation_truncated": pres_trunc,
                "estimated_output_tokens": est,
                "token_estimator": "bpe_proxy_v1",
                "budget_enforcement": "best_effort_bpe_proxy" if max_output_tokens is not None else "none",
            }
            if max_output_tokens is not None:
                meta_extra["budget_requested_tokens"] = max_output_tokens
            return data_body, meta_extra

    assert max_output_tokens is not None
    raise PresentationBudgetError(
        f"max_output_tokens={max_output_tokens} is too small to retain mandatory trust/safety fields "
        f"(minimum estimated bpe_proxy_v1 tokens required: {min_required}).",
        minimum_required_tokens=min_required,
        requested_tokens=max_output_tokens,
    )
